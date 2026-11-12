# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page's send: one command on the box's own Write topic, blocked on its answer."""

import itertools
import json
import os
import threading
import time

from .settings import BROKER_ACK_S, BROKER_HOST, BROKER_PORT, _tunable
from .lookup import _client, _find_recent, _ticket, own_lan_host, same_resource


# The VISA agent says every outcome of every command on `<device>/Reply`:
# `{command, raw}`, `{command, block: {bytes, format, base64}}`, `{command,
# done}` or `{command, error}`. So a caller BLOCKS on that answer instead of
# putting a clock on it: a big transfer still flowing is not late, and the
# agent's own timeout (the instrument going quiet) arrives as a real error.
#
# The one clock left is a safety net for an agent that is not running at all.
SAFETY_S = _tunable('safety_s')
# A device that has never said `/Reply` (another protocol's agent) is answered
# by its `/Read` for a query, or by the broker's ack for a set. Learned, not
# declared: a prefix joins the moment it is heard on `/Reply`.
_speaks_reply = set()
_SEND_IDS = itertools.count(1)            # each send's correlation_id (ROAD-3616)
READ_GRACE_S = _tunable('read_grace_s')


def send(payload):
    """Publish one command on the box's own Write topic and block on its answer."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    command = str(payload.get('command') or '').strip()
    if not command:
        return {'error': 'no command'}, 400
    prefix, why = _find_recent(protocol, resource, str(payload.get('model') or '').strip())
    if prefix is None:
        return {'error': why}, 404
    where = prefix.split('/Device/', 1)[-1]

    # A query is anything with a `?` in it — the VISA agent's own rule, so a
    # compound `A?;B?` or `MEAS? (@1)` is read back too.
    query = '?' in command
    lock = threading.Condition()
    got = {'reply': None, 'read': None, 'read_at': None}
    ready = threading.Event()
    published = []
    client = _client('send')

    def on_connect(c, *_a):
        c.subscribe([(prefix + '/Reply', 1), (prefix + '/Read', 0)])

    # Through the recorder agent's one-exchange-per-unit gate for a VISA unit (ROAD-3558);
    # any other protocol's /Write is published as it was.
    import capture_store
    # WHO ASKED (ROAD-3616): this send's own id, echoed on /Reply — another asker's same
    # query (Certify's *IDN? beside this page's Loop) is not this send's answer.
    asker = f'instrument-page-{os.getpid()}-{next(_SEND_IDS)}'
    gated_topic, gated_payload = capture_store.gate(prefix + '/Write', command, 'instrument-page', SAFETY_S,
                                                    correlation_id=asker)

    def on_subscribe(c, *_a):
        published.append(c.publish(gated_topic, gated_payload, qos=1, retain=False))
        ready.set()

    def on_message(_c, _u, msg):
        if msg.retain:
            return
        with lock:
            if msg.topic.endswith('/Reply'):
                try:
                    envelope = json.loads(msg.payload)
                except ValueError:
                    return
                theirs = envelope.get('correlation_id') if isinstance(envelope, dict) else None
                if isinstance(envelope, dict) and (str(theirs) == asker if theirs
                                                   else envelope.get('command') == command):
                    _speaks_reply.add(prefix)
                    got['reply'] = envelope
                    lock.notify_all()
            elif query and got['read'] is None:
                got['read'] = msg.payload.decode('utf-8', 'replace').strip()
                got['read_at'] = time.time()
                lock.notify_all()
    client.on_connect, client.on_subscribe, client.on_message = on_connect, on_subscribe, on_message
    try:
        client.connect(BROKER_HOST, BROKER_PORT, keepalive=30)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'broker unreachable: {err}'}, 502
    client.loop_start()
    started = time.time()
    try:
        if not ready.wait(BROKER_ACK_S):
            _ticket(prefix, resource, command, 'failed', 'visa_command_failed', 'broker never took the command')
            return {'error': 'broker never took the command'}, 502
        try:
            published[0].wait_for_publish(BROKER_ACK_S)
        except Exception:                            # noqa: BLE001
            return {'error': 'broker never took the command'}, 502
        # A VISA unit ALWAYS answers on /Reply — known, not learned: after a restart the
        # learned set is empty, and the first /Read heard was taken as this answer, though
        # on a busy unit it is another asker's (54641D 2026-11-06: *IDN? -> '+255', *ESE?'s).
        speaks = prefix in _speaks_reply or '/visa/Device/' in prefix
        with lock:
            while got['reply'] is None:
                now = time.time()
                if now - started > SAFETY_S:
                    why = f'nothing answered in {SAFETY_S:g} s from {where} — is its agent running?'
                    _ticket(prefix, resource, command, 'timeout', 'visa_command_failed', why, SAFETY_S * 1000)
                    return {'error': why, 'topic': prefix + '/Write', 'command': command}, 504
                if not speaks:
                    if not query and now - started > READ_GRACE_S:
                        break                        # a set, to a device with no /Reply
                    if got['read'] is not None and now - got['read_at'] > READ_GRACE_S:
                        break                        # a query answered on /Read alone
                lock.wait(0.1)
    finally:
        client.disconnect()      # first: it wakes the network thread loop_stop joins
        client.loop_stop()

    took = round(time.time() - started, 3)
    base = {'topic': prefix + '/Write', 'command': command, 'seconds': took,
            'at': int(time.time())}
    envelope = got['reply']
    # WHO ACTUALLY ANSWERED. The agent names the resource it ran the command
    # on; if that is not this box, the topic pointed somewhere else at that
    # moment (its `Dev<n>` was renumbered) and the answer is someone else's.
    ran_on = str((envelope or {}).get('resource') or '')
    if ran_on and not (same_resource(ran_on, resource)
                       or (own_lan_host(resource) and own_lan_host(ran_on) == own_lan_host(resource))):
        why = (f'ran on {ran_on}, not {resource} — {where} pointed at another '
               'instrument; nothing from it is shown')
        _ticket(prefix, resource, command, 'failed', 'visa_command_failed', why, took * 1000)
        return {**base, 'sent': True, 'error': why}, 409
    if envelope is None:
        return {**base, 'sent': True, 'reply': got['read']}, 200
    if envelope.get('error'):
        # The agent's diagnosis of a failure rides beside the error: what the
        # instrument's error queue held, how many failures in a row, whether
        # it was sent a clear. Passed through for the page to show.
        diagnosis = {k: envelope[k] for k in
                     ('instrument_errors', 'error_queue_unread', 'failures_in_row', 'cleared')
                     if k in envelope}
        return {**base, **diagnosis, 'sent': True, 'error': f"{envelope['error']} ({where})"}, 502
    if envelope.get('block'):
        return {**base, 'sent': True, 'block': envelope['block']}, 200
    return {**base, 'sent': True, 'reply': envelope.get('raw')}, 200
