#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🔗 One discovered instrument, three links: its spec, its status, its GUI.

The spec is the model's (`/api/instrument/api?model=&family=`). Status and GUI
are the ONE box in the rack, named the way its container is labelled:

    GET  /api/instrument/status?protocol=visa&resource=ASRL/dev/ttyUSB0::INSTR
    GET  /api/instrument/gui?protocol=…&resource=…&model=…&family=…
    GET  /api/instrument/panel?model=33210A -> the panels presented for that model
    POST /api/instrument/send   {protocol, resource, command}
    POST /api/instrument/certify {protocol, resource, model, family, verb, command}
                                -> one try of the GUI certificate's test of that command
    GET  /api/instrument/certify?protocol=…&resource=…&model=…
                                -> the unit's record: every command's latest verdict and counts,
                                   its last answer and the MIN … MAX it was found to take
    POST /api/instrument/certify/log {protocol, resource, model, id?, entries, summary…}
    GET  /api/instrument/certify/log?protocol=…&resource=…&model=…[&id=]
                                -> CERTIFY ALL's shmoo logs: the list, or one run whole
    POST /api/instrument/recover {protocol, resource, model}
    POST /api/instrument/certify/clear {protocol, resource, model} -> {cleared: n}
                                -> one round of *CLS, *RST, *OPC?, *CLS and an in-step *IDN?

GENERIC ON PURPOSE. Nothing here knows a model. The box is found by the one
retained document under `APK.audio/System/Protocols/<protocol>/Device/#` that
carries this resource, its `Write`/`Read` topics hang off that same prefix, and
the GUI is a bare page drawn from the model's api.json — no panel template, no
styling, and no edit to any GUI definition.

NOT FOUND IS AN ANSWER. A box whose retained document is absent is reported as
`found: false` with the reason, never as a guessed prefix.
"""

import html
import itertools
import re
import json
import os
import threading
import time
import uuid

import bim_part
import bus
import os_topics

import configparser

# Tunables live in config.ini beside this file, never here; an environment
# variable APKOS_INSTRUMENT_<KEY> wins over the file.
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.ini'))


def _tunable(key):
    raw = os.environ.get(f'APKOS_INSTRUMENT_{key.upper()}') or _CONFIG.get('instrument', key)
    return float(raw)


BROKER_HOST = bus.BROKER_HOST
BROKER_PORT = bus.BROKER_PORT
PROTOCOLS_ROOT = os_topics.PROTOCOLS_ROOT
PANELS_ROOT = os_topics.PANELS_ROOT
RETAINED_WAIT_S = _tunable('retained_wait_s')
BROKER_ACK_S = _tunable('broker_ack_s')


def _client(tag):
    return bus.client(f'apk-os-api-{tag}-{uuid.uuid4().hex[:8]}')


def _collect(topic_filter, seconds):
    """Every retained message under one filter, as {topic: text}."""
    got = {}
    client = _client('inst')
    client.on_connect = lambda c, *_a: c.subscribe(topic_filter, 0)

    def on_message(_c, _u, msg):
        if msg.retain:
            got[msg.topic] = msg.payload.decode('utf-8', 'replace')
    client.on_message = on_message
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=5)
    client.loop_start()
    time.sleep(seconds)
    client.disconnect()      # first: it wakes the network thread loop_stop joins
    client.loop_stop()
    return got


def same_resource(a, b):
    """Two spellings of one VISA resource: board 0 is the default, so
    `TCPIP0::host::INSTR` and `TCPIP::host::INSTR` are the same box, and VISA
    resource strings are case-insensitive."""
    norm = lambda r: re.sub(r'^([A-Za-z]+)0::', r'\1::', str(r).strip()).upper()
    return norm(a) == norm(b)


def own_lan_host(resource):
    """The host of a TCPIP resource that is the instrument's OWN LAN port, else ''.

    `TCPIP0::host::5025::SOCKET` and `TCPIP::host::INSTR` are one box spoken to
    two ways — the Discovery tab names the first, the agent files the second.
    A GPIB address behind a gateway (`TCPIP::gw::gpib7,6::INSTR`) is NOT: every
    instrument on that bus shares the gateway's host, so it never matches here.
    A bare host (`44.44.44.162`, what a link from the Discovery tab may carry)
    is that host's own LAN port.
    """
    text = str(resource).strip()
    if text and '::' not in text and re.match(r'^[A-Za-z0-9.-]+$', text):
        return text.lower()
    parts = text.split('::')
    if len(parts) < 2 or not re.match(r'^TCPIP\d*$', parts[0], re.I):
        return ''
    if any(re.match(r'^(g|h)pib', p, re.I) for p in parts[2:]):
        return ''
    return parts[1].lower()


def find(protocol, resource, model='', serial=''):
    """(prefix, fields) of the device document carrying `resource`, or (None, why).

    A `serial` is the box's identity: a document carrying that serial wins over
    any resource match (an IP moves, a serial does not).

    ONE PORT CAN CARRY TWO DOCUMENTS: the meter identified on it, and the bare
    `Serial_Port` the VISA agent files when a later pass found the port busy.
    So among the exact matches, the one naming the model asked about wins, then
    one that is not marked stale, then the first in topic order.
    """
    if not bus.available():
        return None, bus.MISSING
    if not protocol or not (resource or serial):
        return None, 'protocol and resource (or serial) are both needed'
    try:
        seen = _collect(os_topics.protocol_devices(protocol), RETAINED_WAIT_S)
    except Exception as err:                         # noqa: BLE001 — any broker fault
        return None, f'broker unreachable: {err}'
    exact, loose, same_host, by_serial = [], None, [], []
    host = own_lan_host(resource)
    want_serial = str(serial or '').strip().upper()
    for topic, text in sorted(seen.items()):
        try:
            fields = json.loads(text)
        except ValueError:
            continue
        if not isinstance(fields, dict):
            continue
        if want_serial and str(fields.get('serial') or '').strip().upper() == want_serial:
            by_serial.append((topic, fields))
        if not resource:
            continue
        if same_resource(fields.get('resource') or '', resource):
            exact.append((topic, fields))
        elif host and own_lan_host(fields.get('resource') or '') == host:
            same_host.append((topic, fields))
        elif loose is None and any(same_resource(v, resource) for v in fields.values()
                                   if isinstance(v, str)):
            loose = (topic, fields)
    want = str(model or '').strip().upper()
    for found in (by_serial, exact, same_host):
        if not found:
            continue
        return min(found, key=lambda tf: (
            not (want and str(tf[1].get('model') or '').upper() == want),
            str(tf[1].get('status') or '') == 'stale'))
    if loose:
        return loose
    return None, (f'no retained document under {PROTOCOLS_ROOT}/{protocol}/Device/ '
                  f'carries resource {resource}' + (f' or serial {serial}' if serial else ''))


def panels(model):
    """Every panel presented for one model, as the devices present it.

    The retained `Gui/Panels/<key>` documents (instruments/present.rs) whose
    `device.model` is `model`, unchanged. A softapp opened outside the OS shell
    has no broker of its own on the portal (:8080 carries no `/mqtt`), so the
    Touch Panel Builder asks here for the panel to start from; which of the
    boxes is the one it was linked from it decides itself (serial, then
    resource — never the IP alone). None presented is an empty list, not an error.
    """
    model = str(model or '').strip()
    if not model:
        return {'error': 'model is required', 'panels': []}, 400
    found = []
    for topic, text in sorted(_collect(f'{PANELS_ROOT}/+', RETAINED_WAIT_S).items()):
        try:
            doc = json.loads(text) if text.strip() else None
        except ValueError:
            continue
        if isinstance(doc, dict) and (doc.get('device') or {}).get('model') == model:
            found.append(doc)
    # each panel names its BIM part (device.part); its roles and protocols, fetched from BIM,
    # ride beside the panels so the Touch Panel Builder need not ask again (ROAD-3565)
    parts = {}
    for doc in found:
        pid = (doc.get('device') or {}).get('part')
        if pid and pid not in parts:
            parts[pid] = bim_part.summary(pid)
    return {'model': model, 'topic': f'{PANELS_ROOT}/+', 'panels': found,
            'parts': {k: v for k, v in parts.items() if v}}, 200


def status(protocol, resource, model='', serial=''):
    prefix, fields = find(protocol, resource, model, serial)
    if prefix is None:
        return {'found': False, 'protocol': protocol, 'resource': resource,
                'why': fields, 'at': int(time.time())}
    verified = fields.get('verified_at')
    age = None
    try:
        age = int(time.time() - float(verified)) if verified else None
    except (TypeError, ValueError):
        pass
    return {'found': True, 'protocol': protocol, 'resource': resource,
            'topic': prefix, 'write_topic': prefix + '/Write',
            'read_topic': prefix + '/Read', 'verified_age_s': age,
            'fields': fields, 'part': presented_part(resource, model), 'at': int(time.time())}


def presented_part(resource, model=''):
    """The BIM part the box's presented panel names (device.part), summarised from BIM —
    its roles and protocols (ROAD-3565). None when no panel names one or BIM is down."""
    try:
        import device_panels
        devices = device_panels.PANELS.boxes()
    except Exception:  # noqa: BLE001 — no panel mirror in this process
        return None
    for dev in devices.values():
        if dev.get('part') and same_resource(dev.get('resource'), resource) \
                and (not model or str(dev.get('model') or '') == str(model)):
            return bim_part.summary(dev['part'])
    return None


# Where a box was found, for a few seconds: a Loop asks the same box many times
# a second, and re-reading every retained device document for each ask would
# make the rate it reports the lookup's rather than the instrument's. Only a
# box that WAS found is remembered, and not for long.
FOUND_TTL_S = _tunable('found_ttl_s')
_found = {}


def _find_recent(protocol, resource, model=''):
    key = (protocol, resource, model)
    hit = _found.get(key)
    if hit and time.time() - hit[0] < FOUND_TTL_S:
        return hit[1], None
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        _found.pop(key, None)
        return None, fields
    _found[key] = (time.time(), prefix)
    return prefix, None


# The Certify button: ONE TRY of the GUI certificate's own test of one command
# (gui_certificate.certify_command), on this unit. The page asks again and again
# until it is stopped; every try is kept in the certificate book.
_devices = {}


def certify(payload, api_of):
    """{verdict, why, test, tries, reply|error} for one try; `api_of(model, family)` -> (api, code)."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    verb, command = str(payload.get('verb') or '').strip(), str(payload.get('command') or '').strip()
    if not command or not verb:
        return {'error': 'verb and command are both needed'}, 400
    try:
        import gui_certificate
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    key = (protocol, resource, model)
    hit = _devices.get(key)
    if hit and time.time() - hit[0] < FOUND_TTL_S:
        prefix, fields = hit[1], hit[2]
    else:
        prefix, fields = find(protocol, resource, model)
        if prefix is None:
            _devices.pop(key, None)
            return {'error': fields}, 404
        _devices[key] = (time.time(), prefix, fields)
    api, code = api_of(model or fields.get('model'), payload.get('family') or fields.get('type'))
    if code != 200 or not isinstance(api, dict) or not api.get('endpoints'):
        return {'error': (api or {}).get('error') or f'no SDK for {model}'}, 404
    device = {**fields, 'resource': fields.get('resource') or resource, 'model': fields.get('model') or model}
    # the family is the topic's: …/Device/<family>/<model>/Dev<n>
    if not device.get('type'):
        device['type'] = prefix.split('/Device/', 1)[-1].split('/')[0]
    try:
        import os_roots
        library = os_roots.komand_library()
    except Exception:                                # noqa: BLE001
        library = None
    declared = gui_certificate.is_declared(device, library)
    try:
        link = gui_certificate.BusLink(prefix + '/Write').open()
    except Exception as err:                         # noqa: BLE001
        return {'error': f'broker: {err}'}, 502
    try:
        result = gui_certificate.certify_command(link, device, api, verb, command,
                                                 allow_outputs=bool(payload.get('allow_outputs')),
                                                 reply_s=_tunable('certify_reply_s'),
                                                 try_s=_tunable('certify_try_s'),
                                                 putback_s=_tunable('certify_putback_s'),
                                                 slow=_CONFIG.get('instrument', 'certify_slow_keywords',
                                                                  fallback='').split(','),
                                                 slow_reply_s=_tunable('certify_slow_reply_s'),
                                                 slow_try_s=_tunable('certify_slow_try_s'),
                                                 declared=declared)
    except Exception as err:                         # noqa: BLE001 — a try that could not finish says so
        _ticket(prefix, device.get('resource') or resource, command, 'failed', 'gui_certificate_aborted',
                f'Certify {verb} {command} aborted: {type(err).__name__}: {err}')
        return {'error': f'aborted: {type(err).__name__}: {err}', 'verdict': 'aborted'}, 500
    finally:
        link.close()                                 # hung or not, this try's link is closed
    result['allow_outputs'] = bool(payload.get('allow_outputs'))   # kept with the try in the book
    # the SDK this try was judged against: a try unlocks the panel only while it is the same (ROAD-3608)
    result['sdk_hash'] = gui_certificate.sdk_hash_of(library, device)
    if result.get('disconnected'):
        _devices.pop(key, None)                      # found again from the bus on the next try
    try:
        book = gui_certificate.book()
        if not result.get('not_sent'):                # the unit never heard it: not the command's try
            book.save_try(result)
        result['tries'] = book.tries(device.get('serial'), command, device.get('model'), device.get('resource'))
    except Exception as err:                         # noqa: BLE001 — the try stands; only the record failed
        result['tries_error'] = str(err)
    t = result['test']
    said = [result['verdict']]
    # THE RESPONSE BACK, first after the verdict: what the unit said, or each value sent → read.
    if result.get('answer') is not None:
        said.append(f"answered {str(result['answer'])[:200]}")
    if result.get('tried'):
        said.append('sent ' + ', '.join(f"{x['sent']} → {x['read']}" + ('' if x.get('agreed') else ' ✗')
                                        for x in result['tried']))
    if t.get('range') and any(x is not None for x in t['range']):
        # an end neither the unit nor the SDK names is None (*ESE has no MIN|MAX and no SDK range)
        lo, hi = (('?' if x is None else f'{x:g}') for x in t['range'])
        said.append(f"range {lo} … {hi} ({t.get('range_from')})")
    said.append(f"{len(t['steps'])} steps")
    if result.get('why'):
        said.append(result['why'])
    result['steps'] = [f"{s.get('send')} → {s.get('got', s.get('error'))}" for s in t['steps']]
    if result['verdict'] in ('fail', 'timeout', 'desync'):
        # Logged as an error every time (owner, 2026-11-11), whether or not the plugin flagged the reply:
        # a readback that disagreed or a -222 found in the error queue is a failure the wire never saw.
        _ticket(prefix, device.get('resource') or resource, t.get('scpi') or command, 'failed', 'gui_certificate_failed',
                f"Certify {verb} {command}: {result['verdict']} — {result.get('why') or ''}",
                sum(int(st.get('ms') or 0) for st in t.get('steps') or []))
        return {**result, 'error': ' · '.join([result['verdict'] + ' · ' + str(result.get('why') or '')]
                                              + said[1:-1 if result.get('why') else None])}, 422
    return {**result, 'reply': ' · '.join(said)}, 200


def certified(protocol, resource, model=''):
    """{serial, commands: {command: {last, why, ts, counts}}} — this unit's record of Certify tries."""
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    try:
        import gui_certificate
        book = gui_certificate.book()
        record = book.record(fields.get('serial'), fields.get('model') or model or None,
                             fields.get('resource') or resource)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    # WHICH RULE UNLOCKED THE PANEL (ROAD-3608): the whole-GUI certificate, or every command's own try.
    panel = None
    try:
        slug = book.slug_of(fields.get('model') or model, fields.get('serial'), fields.get('resource') or resource)
        if slug:
            s = book.status(slug)
            panel = {k: s.get(k) for k in ('slug', 'valid', 'unlocked_by', 'rule', 'why', 'tries_why',
                                            'certificate_why', 'verdict', 'running')}
    except Exception as err:                         # noqa: BLE001 — the record stands; only the panel line is lost
        panel = {'error': str(err)}
    return {'serial': fields.get('serial'), 'model': fields.get('model') or model, 'commands': record,
            'panel': panel}, 200


def clear_failures(payload):
    """{cleared} — CLEAR FAILURES: this unit's failed Certify tries so far are set aside
    (kept in the book, no longer its record), so its commands read as before they failed."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    try:
        import gui_certificate
        n = gui_certificate.book().clear_failures(fields.get('serial'), fields.get('model') or model or None,
                                                  fields.get('resource') or resource)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    return {'cleared': n}, 200


def certify_log_save(payload):
    """{id} — the page's CERTIFY ALL log (every try, value and reset), saved in the
    certificate book; sent again with its `id` as the run goes, and once more at the end."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    entries = payload.get('entries')
    if not isinstance(entries, list):
        return {'error': 'entries (a list) is needed'}, 400
    run = {'serial': fields.get('serial'), 'model': fields.get('model') or model,
           'resource': fields.get('resource') or resource, 'protocol': protocol,
           'label': str(payload.get('label') or '')[:80], 'summary': str(payload.get('summary') or '')[:2000],
           'started': payload.get('started'), 'finished': payload.get('finished'), 'entries': entries[:20000]}
    try:
        import gui_certificate
        rid = payload.get('id')
        rid = gui_certificate.book().save_run(run, int(rid) if str(rid or '').isdigit() else None)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    return {'id': rid}, 200


def certify_logs(protocol, resource, model='', run_id=''):
    """One log (`id`), or this unit's list of them, newest first."""
    try:
        import gui_certificate
        book = gui_certificate.book()
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    if str(run_id).isdigit():
        run = book.run_log(int(run_id))
        return (run, 200) if run else ({'error': f'no log {run_id}'}, 404)
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    return {'serial': fields.get('serial'),
            'runs': book.shmoo_runs(fields.get('serial'), model=fields.get('model') or model or None,
                                    resource=fields.get('resource') or resource)}, 200


def recover(payload):
    """{ok, why, steps} — one round of putting a stuck unit back (gui_certificate.recover):
    *CLS, *RST, *OPC?, *CLS, then *IDN? until it answers as itself. The page's CERTIFY ALL
    asks it between tries — RESET AS NEEDED — and asks again, waiting longer, until ok."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    try:
        import gui_certificate
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    _devices.pop((protocol, resource, model), None)  # found afresh: it may have reconnected
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'ok': False, 'error': fields}, 404
    device = {**fields, 'resource': fields.get('resource') or resource, 'model': fields.get('model') or model}
    try:
        link = gui_certificate.BusLink(prefix + '/Write').open()
    except Exception as err:                         # noqa: BLE001
        return {'ok': False, 'error': f'broker: {err}'}, 502
    try:
        out = gui_certificate.recover(link, device, reply_s=_tunable('certify_reply_s'),
                                      try_s=_tunable('certify_try_s'), gentle=bool(payload.get('gentle')))
    except Exception as err:                         # noqa: BLE001
        return {'ok': False, 'error': f'aborted: {type(err).__name__}: {err}'}, 500
    finally:
        link.close()
    return out, 200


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


def _ticket(prefix, resource, command, kind, code, why, elapsed_ms=0):
    """A failure the plugin did not flag itself still gets a red-flag ticket (and so an
    error log line): filed under the same device key the plugin's own tickets use."""
    try:
        import red_flags
        device = red_flags.device_of(prefix + '/Reply') or prefix.split('/Device/', 1)[-1]
        return red_flags.TICKETS.flag(device, resource, command or 'unknown',
                                      {'kind': kind, 'code': code, 'why': why, 'elapsed_ms': int(elapsed_ms or 0)})
    except Exception:                                # noqa: BLE001 — the answer stands; only the ticket is lost
        return None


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


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>%(title)s</title>
<style>
/* APPROVED = the unit's panel is unlocked (a whole-GUI certificate, every command's own
   passing try, or its declaration — ROAD-3608): the whole page goes light green
   (owner, 2026-11-11), so an approved unit is told apart at a glance. */
body.approved { background: #e6f6e6; }
body.approved tr:nth-child(odd) { background: #f4fbf4; }
body.approved tr:nth-child(even) { background: #dff0df; }
table { border-collapse: collapse; }
tr:nth-child(odd) { background: #fff; }
tr:nth-child(even) { background: #eee; }
td { padding: 2px 6px; }
td.buttons { white-space: nowrap; }
/* A command wider than 300 characters wraps rather than widening the table;
   the break falls after a `;` (see commandRow) where it can. */
td.cmd { max-width: 300ch; overflow-wrap: anywhere; }
pre.shmoo { max-height: 40em; overflow: auto; font-size: 12px; background: #f6f6f6; padding: 6px; white-space: pre-wrap; }
td.cmd span { white-space: pre-wrap; }
td.cmd span.again { font-style: italic; color: #666; }
/* The breakout: hovering the long command shows every piece of it, the
   short form beside each long mnemonic, what each query answers, the args
   and the notes. Below the cell, over the rows under it; it never takes the
   pointer, so the fields in the cell stay usable. */
td.cmd { position: relative; }
td.cmd .breakout { display: none; position: absolute; left: 0; top: 100%%; z-index: 10;
  min-width: 40ch; max-width: 110ch; padding: 6px 10px; margin: 0;
  background: #ffffe8; border: 1px solid #aa9; box-shadow: 2px 2px 6px #0004;
  font-size: 12px; white-space: pre-wrap; pointer-events: none; }
td.cmd:hover .breakout { display: block; }
button.stop { background: #d00; color: #fff; border-color: #900; }
/* The certificate status of each command on THIS unit, from its Certify tries. */
output.cert { white-space: nowrap; font-weight: bold; }
.cert.pass { color: #080; } .cert.fail { color: #c00; } .cert.timeout, .cert.desync { color: #b60; }
.cert.withheld, .cert.not-exercised, .cert.never, .cert.expected, .cert.absent { color: #777; font-weight: normal; }
.cert.never button { color: #555; font-weight: normal; }
.cert.inherited { font-style: italic; }   /* the same model's result, not tried on this unit yet */
#cert-summary { margin: 4px 0 10px; }
#cert-summary label.outputs { margin-left: 8px; }
#cert-summary .panel-rule { margin-top: 4px; font-size: 12px; opacity: .85; }
#cert-summary .panel-rule.unlocked { color: #4ade80; }
</style></head>
<body>
<h1>%(title)s</h1>
<p>protocol <code>%(protocol)s</code> · resource <code>%(resource)s</code> ·
<a href="%(spec)s">specification</a> · <a href="%(status)s">status (json)</a></p>

<h2>Status</h2>
<pre id="status">…</pre>

<h2>Send</h2>
<form id="raw"><input id="cmd" size="60" placeholder="*IDN?"> <button>Send</button>
<button type="button" id="raw-loop">Loop</button> <output id="reply"></output> <output id="raw-rate"></output></form>

<h2>Commands</h2>
<p id="cert-summary"></p>
<p id="cert-failures"><button type="button" id="failures-dl" title="Every failure on this unit: each command whose last Certify try failed, and every red-flag ticket (Send, Loop, Certify, the bench) — .txt and .csv">⬇ Failures report</button> <output id="failures-note"></output></p>
<p id="cert-logs"></p>
<div id="commands">…</div>

<script>
const Q = %(query)s;
const qs = new URLSearchParams(Q).toString();
async function refresh() {
  try {
    const r = await fetch('/api/instrument/status?' + qs);
    document.getElementById('status').textContent = JSON.stringify(await r.json(), null, 2);
  } catch (e) { document.getElementById('status').textContent = String(e); }
}
/* Every answer carries its HTTP status and how long it took, so an error can
   be told apart: a 504 after 3 s is the instrument silent, a 404 in 1 s is the
   box missing from the bus, a 502 is the broker, a non-JSON page the gateway. */
async function post(command) {
  const t = performance.now();
  let body, status = 0;
  try {
    const r = await fetch('/api/instrument/send', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, command})});
    status = r.status;
    /* Not JSON is the gateway's own error page: the OS API behind it is down
       or restarting. Say that, with the status, rather than a parse error. */
    const text = await r.text();
    try { body = JSON.parse(text); }
    catch (_) { body = {error: 'the OS API did not answer (restarting?)'}; }
  } catch (e) { body = {error: String(e)}; }
  body.status = status;
  body.ms = Math.round(performance.now() - t);
  return body;
}
/* A failure the VISA agent diagnosed says how many in a row: the reason is in
   the error text itself (the instrument's own error queue), the streak is not,
   so the loop's tally keeps one row per cause. */
const streak = body => body.failures_in_row > 1 ? ' · ' + body.failures_in_row + ' in a row' : '';
const shown = body => body.error
  ? 'ERROR ' + body.error + ' (HTTP ' + body.status + ', ' + body.ms + ' ms)' + streak(body)
  : body.block
    ? body.block.format + (IMAGES[body.block.format] ? ' image' : '') + ' · '
      + body.block.bytes.toLocaleString() + ' bytes · ' + (body.ms / 1000).toFixed(1) + ' s'
    : (body.reply ?? 'sent');
/* A binary block the browser can draw is drawn: a screen dump is a picture. */
const IMAGES = {bmp: 'image/bmp', png: 'image/png', jpeg: 'image/jpeg', gif: 'image/gif'};
/* The answer is written into `out`, the cell right beside the button pressed.
   Blocking: nothing else is sent from this page's button until it answers. */
async function send(command, out) {
  out.textContent = '…';
  const body = await post(command);
  out.textContent = shown(body);
  out.title = command;
  const type = body.block && IMAGES[body.block.format];
  if (type) {
    const img = document.createElement('img');
    img.src = 'data:' + type + ';base64,' + body.block.base64;
    img.style.display = 'block'; img.style.maxWidth = '640px';
    out.append(img);
  }
}
/* ONE LOOP AT A TIME. Pressing Loop anywhere stops whichever loop is running
   and waits for its last ask to come back before starting, so two loops never
   share the instrument; pressing the running loop's own button just stops it.
   The rate is completed round trips per second since the loop started.

   ERRORS ARE KEPT, NOT JUST COUNTED: tallied by message (with HTTP status),
   each with how many, when last, and how long it took — listed under the rate
   and still there after Stop, until that row loops again. */
let LOOP = null;
async function loop(build, button, out, rate, ask = post, label = 'Loop') {
  const was = LOOP;
  if (was) { was.stop = true; await was.done; if (was.button === button) return; }
  const me = {stop: false, button};
  let finish; me.done = new Promise(r => { finish = r; });
  LOOP = me; button.textContent = 'Stop'; button.classList.add('stop');
  let n = 0, errors = 0;
  const tally = new Map();
  rate.textContent = '';
  const line = document.createElement('span');
  const details = document.createElement('details');
  const summary = document.createElement('summary');
  const list = document.createElement('ul');
  details.append(summary, list);
  rate.append(line);
  const t0 = performance.now();
  while (!me.stop) {
    const command = build();
    const body = await ask(command);
    n++;
    if (body.error) {
      errors++;
      const key = 'HTTP ' + body.status + ' — ' + body.error;
      const seen = tally.get(key) || {n: 0};
      seen.n++; seen.last = new Date().toLocaleTimeString(); seen.ms = body.ms; seen.command = command;
      tally.set(key, seen);
      if (!details.isConnected) rate.append(details);
      summary.textContent = errors + ' errors — ' + tally.size + ' kind' + (tally.size > 1 ? 's' : '');
      list.textContent = '';
      for (const [k, v] of [...tally].sort((a, b) => b[1].n - a[1].n)) {
        const li = document.createElement('li');
        li.textContent = v.n + ' × ' + k + ' · last ' + v.last + ' after ' + v.ms + ' ms · ' + v.command;
        list.append(li);
      }
    }
    out.textContent = shown(body); out.title = body.title || command;
    if (body.disconnected) { me.stop = true; out.textContent = DISCONNECTED(body); }
    const secs = (performance.now() - t0) / 1000;
    line.textContent = n + ' in ' + secs.toFixed(1) + ' s · ' + (n / secs).toFixed(2) + '/s'
      + ' · last ' + body.ms + ' ms' + (errors ? ' · ' + errors + ' errors' : '');
  }
  button.textContent = label; button.classList.remove('stop');
  if (LOOP === me) LOOP = null;
  finish();
}
document.getElementById('raw').onsubmit = e => {
  e.preventDefault();
  send(document.getElementById('cmd').value, document.getElementById('reply'));
};
document.getElementById('raw-loop').onclick = e => loop(
  () => document.getElementById('cmd').value, e.target,
  document.getElementById('reply'), document.getElementById('raw-rate'));
/* CERTIFY: one try of the GUI certificate's own test of this command, on this
   unit — a get asked alone and parsed as the SDK says, a set taken to the
   unit's own MIN and MAX and read back and put back, a do only if it is on the
   allowlist, the error queue at 0 after. Asked over and over (one loop at a
   time, like Loop) until Stop; a failing try is tallied by its cause, and the
   unit's record of every try it has had shows beside the rate. */
/* OUTPUTS MAY SWITCH ON — the owner's word, ticked by hand, that nothing is connected
   to this unit. Without it certify_command withholds an output/input state's ON values
   (gui_certificate OUTPUT_STATE, ON_WORDS), so OUTPut can only ever be "— withheld".
   Unticked on every page load: never remembered, never defaulted on. */
const OUTPUTS = document.createElement('input');
OUTPUTS.type = 'checkbox'; OUTPUTS.id = 'allow-outputs'; OUTPUTS.checked = false;
const outputsAllowed = () => OUTPUTS.checked;
const OUTPUTS_SAID = a => a ? 'outputs: allowed to switch on (nothing connected)' : 'outputs: kept off — switching on withheld';
async function certifyOnce(verb, name) {
  const t = performance.now();
  const allow = outputsAllowed();
  let body, status = 0;
  try {
    const r = await fetch('/api/instrument/certify', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model,
                            family: Q.family, verb, command: name, allow_outputs: allow})});
    status = r.status;
    const text = await r.text();
    try { body = JSON.parse(text); }
    catch (_) { body = {error: 'the OS API did not answer (restarting?)'}; }
  } catch (e) { body = {error: String(e)}; }
  body.status = status;
  body.ms = Math.round(performance.now() - t);
  if (body.allow_outputs == null) body.allow_outputs = allow;
  return body;
}
/* HUNG IS DISCONNECTED: a try the unit never answered closes its link, and
   whatever was asking it — a Certify loop, a CERTIFY ALL — stops. */
const DISCONNECTED = body => '⏏ disconnected — ' + (body.why || 'no answer') + ' · press Certify to reconnect';
const record = tries => tries ? ' · on record: ' + Object.entries(tries).map(([k, v]) => v + ' ' + k).join(', ') : '';
/* THE CERTIFICATE STATUS. Every command's latest try on this unit and how many
   of each verdict it has had, read once when the page opens and kept current by
   every try after. A command is CERTIFIED while its latest try passed.
   THE SAME MODEL SHARES: a command this unit was never tried on shows the latest
   result of another unit of the same model (rec.inherited), and counts the same;
   this unit's first try of its own replaces it. */
const FROM = rec => rec.inherited ? ' (on ' + (rec.inherited.resource || rec.inherited.serial) + ')' : '';
let CERT = {};
/* WHICH RULE UNLOCKED THE PANEL (ROAD-3608): the whole-GUI certificate, or every command
   the panel drives passing its own Certify try here (same SDK, under valid_days) — or why
   neither does yet. Read from the book again a moment after each try. */
let PANEL = null, panelTimer = null;
/* Light green while approved; anything else (not unlocked, being certified, no panel) is the plain page. */
function paintApproved() {
  const on = !!(PANEL && PANEL.valid && !PANEL.error);
  document.body.classList.toggle('approved', on);
  document.body.title = on ? 'Approved — ' + panelLine() : '';
}
function panelLine() {
  if (!PANEL) return 'Panel: no live panel for this unit';
  if (PANEL.error) return 'Panel: ' + PANEL.error;
  if (PANEL.running) return 'Panel: being certified now';
  if (PANEL.valid) return 'Panel: unlocked by ' + (PANEL.unlocked_by === 'command tries' ? 'the command tries'
    : PANEL.unlocked_by === 'declared' ? 'its declaration' : 'the whole-GUI certificate') + ' — ' + (PANEL.rule || '');
  return 'Panel: not unlocked — certificate: ' + (PANEL.why || '?') + (PANEL.tries_why ? ' · tries: ' + PANEL.tries_why : '');
}
function rereadPanel() {
  clearTimeout(panelTimer);
  panelTimer = setTimeout(async () => {
    try { PANEL = (await (await fetch('/api/instrument/certify?' + qs)).json()).panel || null; } catch (_) { return; }
    refreshSummary();
  }, 1500);
}
const ROWS = [];
const MARK = {pass: '✓ certified', fail: '✗ failed', timeout: '⏱ timed out', withheld: '— withheld',
              'not exercised': '— not exercised', expected: '◌ fails, as declared', desync: '⇄ out of step',
              absent: '⊘ not fitted'};
function paint(tr) {
  const rec = CERT[tr.certName];
  const el = tr.certState;
  /* NEVER CERTIFIED IS A BUTTON (owner, 2026-11-11): one Certify try of this command. */
  if (!rec) {
    el.className = 'cert never'; el.textContent = ''; el.title = '';
    const b = document.createElement('button'); b.type = 'button'; b.textContent = 'never certified';
    b.title = 'certify ' + tr.certName + ' on this unit — one try';
    b.onclick = async () => { b.disabled = true; b.textContent = 'certifying…';
      try { await tr.certifyTry(); } finally { if (b.isConnected) { b.disabled = false; b.textContent = 'never certified'; } } };
    el.append(b);
    return;
  }
  el.className = 'cert ' + rec.last.replace(/ /g, '-');
  const n = Object.values(rec.counts || {}).reduce((a, b) => a + b, 0);
  el.textContent = (MARK[rec.last] || rec.last) + ' · ' + (rec.counts.pass || 0) + '/' + n
    + (rec.min != null || rec.max != null
       ? ' · ' + (rec.min ?? '?') + ' … ' + (rec.max ?? '?') + (rec.range_from && rec.range_from !== 'unit' ? ' (' + rec.range_from + ')' : '')
       : '')
    + FROM(rec);
  if (rec.inherited) el.classList.add('inherited');
  el.title = (rec.inherited ? 'not tried on this unit — the result of the same model '
              + (rec.inherited.resource || '') + (rec.inherited.serial && rec.inherited.serial !== '0' ? ' serial ' + rec.inherited.serial : '')
              + '\\n' : '')
    + (rec.answer != null ? 'answered ' + rec.answer + '\\n' : '')
    + (rec.tried ? 'sent ' + rec.tried.map(x => x.sent + ' → ' + x.read + (x.agreed ? '' : ' ✗')).join(', ') + '\\n' : '')
    + (rec.why ? rec.why + '\\n' : '') + 'last tried ' + new Date(rec.ts * 1000).toLocaleString()
    + '\\n' + Object.entries(rec.counts).map(([k, v]) => v + ' ' + k).join(', ')
    + (rec.allow_outputs != null ? '\\nlast try ' + OUTPUTS_SAID(rec.allow_outputs) : '');
}
function summarise() {
  const box = document.getElementById('cert-summary');
  box.textContent = '';
  const outputs = document.createElement('label'); outputs.className = 'outputs';
  outputs.title = 'ticked: every Certify try may switch an output/input state ON (OUTPut ON) — only with nothing'
    + ' connected to this unit · unticked: ON is withheld · never remembered: unticked on every page load'
    + ' · ticked, CERTIFY ALL LEFT also takes the commands last withheld';
  outputs.append(OUTPUTS, ' nothing is connected — outputs may switch on');
  box.append(document.createElement('span'),
             certifyAll(ROWS, 'CERTIFY ALL LEFT', 'every command on the page never tried', 'left'), outputs, ' ',
             certifyAll(ROWS, 'RETRY FAILED', 'every command on the page whose last try failed', 'failed'),
             ' ', clearFailures());
  const rule = document.createElement('div'); rule.className = 'panel-rule';
  box.append(rule);
  refreshSummary();
}
/* CLEAR FAILURES (owner, 2026-11-11): this unit's failed tries so far are set aside on the
   server — kept in the book, gone from the record — and the page reads the record again:
   a command that only ever failed reads "never certified", one that passed before reads its pass. */
function clearFailures() {
  const wrap = document.createElement('span');
  const button = document.createElement('button'); button.type = 'button'; button.textContent = 'CLEAR FAILURES';
  button.title = 'set aside every failed try on this unit (kept in the book, no longer shown or counted)';
  const note = document.createElement('output');
  wrap.append(button, ' ', note);
  button.onclick = async () => {
    button.disabled = true; note.textContent = 'clearing…';
    try {
      const r = await fetch('/api/instrument/certify/clear', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, family: Q.family})});
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || ('HTTP ' + r.status));
      const c = await (await fetch('/api/instrument/certify?' + qs)).json();
      CERT = c.commands || {};
      PANEL = c.panel || PANEL;
      for (const tr of ROWS) paint(tr);
      refreshSummary();
      note.textContent = body.cleared + ' failed tr' + (body.cleared === 1 ? 'y' : 'ies') + ' cleared';
    } catch (e) { note.textContent = 'not cleared — ' + e.message; }
    button.disabled = false;
  };
  return wrap;
}
function learn(name, body) {
  if (!body.verdict || body.verdict === 'aborted') return;
  const was = (CERT[name] && !CERT[name].inherited) ? CERT[name] : {};
  const rng = body.range && body.range.some(x => x != null) ? body.range : null;
  CERT[name] = {last: body.verdict, why: body.why, ts: body.finished || Date.now() / 1000,
                min: rng ? rng[0] : was.min, max: rng ? rng[1] : was.max,
                range_from: rng ? body.range_from : was.range_from,
                answer: body.answer ?? was.answer, tried: body.tried || was.tried,
                allow_outputs: body.allow_outputs,
                counts: body.tries || Object.assign({}, was.counts, {[body.verdict]: (was.counts || {})[body.verdict] + 1 || 1})};
  for (const tr of ROWS) if (tr.certName === name) paint(tr);
  refreshSummary();
  rereadPanel();
}
function refreshSummary() {
  const line = document.getElementById('cert-summary').firstChild;
  if (!line) return;
  const tally = {};
  for (const tr of ROWS) { const k = (CERT[tr.certName] || {}).last || 'never'; tally[k] = (tally[k] || 0) + 1; }
  const order = ['pass', 'fail', 'timeout', 'desync', 'expected', 'absent', 'withheld', 'not exercised', 'never'];
  const text = 'Certificate on this unit: ' + order.filter(k => tally[k])
    .map(k => tally[k] + ' ' + (k === 'pass' ? 'certified' : k === 'never' ? 'never tried'
        : k === 'expected' ? 'failing as declared' : k === 'absent' ? 'not fitted' : k)).join(' · ')
    + ' — of ' + ROWS.length + ' commands ';
  line.textContent = text;
  const rule = document.querySelector('#cert-summary .panel-rule');
  if (rule) { rule.textContent = panelLine(); rule.classList.toggle('unlocked', !!(PANEL && PANEL.valid)); }
  paintApproved();
}
/* CERTIFY ALL — TIRELESS. Pass after pass, ONE COMMAND AT A TIME, over every
   command whose latest try did not pass (Shift-click: the certified ones too, on
   the first pass). A try that fails, times out, comes back out of step or hangs
   the unit is followed by RESET AS NEEDED — /api/instrument/recover: *CLS, *RST,
   *OPC?, *CLS and an *IDN? that answers as this unit — asked again, each wait
   longer (RECOVER_WAITS_S, then the last one for ever), until the unit is back;
   then the command is tried again, up to RETRIES times a pass. A verdict no
   retry can change (withheld, failing as declared, not exercised, not fitted) is settled.
   The run ends when everything is settled or certified, or after IDLE_PASSES
   passes in a row that won nothing; pressing it again stops after the try in
   flight, or cuts a wait short. */
const SETTLED = new Set(['pass', 'withheld', 'expected', 'not exercised', 'absent']);
const RETRIES = 3;
const IDLE_PASSES = 2;
const RECOVER_WAITS_S = [0, 5, 15, 30, 60, 120];
async function recoverUnit(me, say) {
  for (let round = 0; !me.stop; round++) {
    const wait = RECOVER_WAITS_S[Math.min(round, RECOVER_WAITS_S.length - 1)];
    for (let s = wait; s > 0 && !me.stop; s--) {
      say('resetting the unit — round ' + (round + 1) + ' in ' + s + ' s…');
      await new Promise(r => { me.wake = r; setTimeout(r, 1000); });
    }
    if (me.stop) return false;
    // Gentle first (*CLS, *IDN?): a unit that only waited behind other askers keeps its setup.
    const gentle = round < 2;
    say((gentle ? 'clearing the unit' : 'resetting the unit') + ' — round ' + (round + 1)
        + (gentle ? ' (*CLS, *IDN?)…' : ' (*CLS, *RST, *OPC?, *CLS, *IDN?)…'));
    let body;
    try {
      const r = await fetch('/api/instrument/recover', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, family: Q.family, gentle})});
      /* An OS API that is restarting answers with the gateway's HTML error page, not
         JSON: say that, rather than a SyntaxError about '<' (owner's 33220A run, 2026-11-11). */
      const text = await r.text();
      try { body = JSON.parse(text); }
      catch (_) { body = {ok: false, why: 'the OS API did not answer (HTTP ' + r.status + ', restarting?)'}; }
    } catch (e) { body = {ok: false, why: 'the OS API did not answer (restarting?)'}; }
    me.resets++;
    me.log.push({at: Date.now() / 1000, pass: me.pass, reset: round + 1, gentle, ok: !!body.ok,
                 why: body.why || body.error || '', steps: body.steps || [], flushed: body.flushed || []});
    /* A clear that worked settles the note: "last reset" is only a reset that never came back. */
    if (body.ok) { me.lastReset = ''; return true; }
    me.lastReset = body.why || body.error || 'no answer';
  }
  return false;
}
/* TWO RUNS, NOT ONE (owner, 2026-11-07). CERTIFY ALL (LEFT) takes only what was NEVER
   TRIED — a failed command is skipped, not ground through again on every press; RETRY
   FAILED takes only what last failed (fail, timeout, desync, error, aborted), tirelessly,
   with the resets. Shift-click either: every command, certified ones too, on its first pass. */
/* WITHHELD IS LEFT ONLY WITH THE BOX TICKED: a command withheld for want of "outputs may
   switch on" is still left to win once it is ticked; unticked it stays settled, never retried. */
const UNTRIED = tr => { const v = (CERT[tr.certName] || {}).last; return !v || (v === 'withheld' && outputsAllowed()); };
const FAILED = tr => { const v = (CERT[tr.certName] || {}).last; return !!v && !SETTLED.has(v); };
function certifyAll(rows, label, what, mode) {
  const wanted = mode === 'failed' ? FAILED : UNTRIED;
  const wrap = document.createElement('span'); wrap.className = 'certify-all';
  const button = document.createElement('button'); button.textContent = label;
  button.title = 'certify ' + what + ' tirelessly — retried, the unit reset as needed, pass after pass'
    + ' until nothing is left to win · Shift-click to try the certified ones again too';
  const progress = document.createElement('output');
  wrap.append(button, ' ', progress);
  let run = null;
  button.onclick = async e => {
    if (run) { run.stop = true; if (run.wake) run.wake(); return; }
    const me = run = {stop: false, resets: 0, log: [], pass: 0, started: Date.now() / 1000, label};
    logBox.textContent = '';
    button.textContent = 'Stop'; button.classList.add('stop');
    const t0 = performance.now();
    const secs = () => ((performance.now() - t0) / 1000).toFixed(0) + ' s';
    let tried = 0, passed = 0, pass = 0, idle = 0, everyone = e.shiftKey;
    // A never-tried command that fails in this run is FAILED now: it drops out of a
    // CERTIFY ALL on the next pass, and waits for RETRY FAILED.
    // A command that came back withheld in THIS run is done for the run, ticked or not
    // (a do off the allowlist is withheld too): one try a press, not one a pass.
    const done = new Set();
    const open = () => rows.filter(tr => !done.has(tr) && (everyone || wanted(tr)));
    while (!me.stop) {
      const todo = open();
      everyone = false;
      if (!todo.length) break;
      pass++; me.pass = pass;
      let won = 0, n = 0;
      for (const tr of todo) {
        if (me.stop) break;
        n++;
        for (let k = 1; k <= RETRIES && !me.stop; k++) {
          const say = msg => progress.textContent = 'pass ' + pass + ' · ' + n + ' of ' + todo.length
            + ' — ' + tr.certName + (k > 1 ? ' (try ' + k + ')' : '') + ' · ' + msg;
          say('certifying…');
          tr.scrollIntoView({block: 'nearest'});
          const body = await tr.certifyTry();
          tried++;
          me.log.push({at: Date.now() / 1000, pass, n, of: todo.length, command: tr.certName, try: k,
                       verdict: body.verdict || 'error', why: body.why || (body.verdict ? '' : body.error || ''),
                       answer: body.answer, tried: body.tried, range: body.range, range_from: body.range_from,
                       needs: body.needs, ms: body.ms, steps: body.steps});
          if (me.log.length %% 10 === 0) saveLog(me);
          if (body.verdict === 'pass') { passed++; won++; break; }
          if (body.verdict === 'withheld') done.add(tr);
          if (SETTLED.has(body.verdict)) break;
          // Anything else — fail, timeout, desync, hung, aborted, no answer: reset, try again.
          if (!await recoverUnit(me, say)) break;
        }
      }
      idle = won ? 0 : idle + 1;
      if (idle >= IDLE_PASSES) break;
    }
    const left = open();
    progress.textContent = (me.stop ? 'stopped' : left.length ? 'nothing more to win' : 'all settled')
      + ' after ' + pass + ' pass' + (pass === 1 ? '' : 'es') + ' · ' + tried + ' tries · ' + passed
      + ' certified · ' + me.resets + ' reset' + (me.resets === 1 ? '' : 's') + ' · ' + secs()
      + (left.length ? ' · ' + left.length + ' left: ' + left.slice(0, 8).map(tr => tr.certName).join(', ')
         + (left.length > 8 ? '…' : '') : '')
      + (me.lastReset ? ' · last reset: ' + me.lastReset : '');
    me.finished = Date.now() / 1000;
    me.summary = progress.textContent;
    await saveLog(me);
    showLog(logBox, me);
    button.textContent = label; button.classList.remove('stop');
    run = null;
  };
  const logBox = document.createElement('div');
  wrap.append(logBox);
  return wrap;
}
/* THE SHMOO LOG. Every try of a CERTIFY ALL — which pass, which command, which try,
   the verdict, what the unit answered, every value sent and what came back, the
   MIN … MAX, the mode it needed — and every reset, in order. Saved in the
   certificate book as the run goes (every 10 entries, and at the end), shown under
   the button when it ends, and downloadable as text; earlier runs are listed by
   the summary at the top (GET /api/instrument/certify/log). */
async function saveLog(me) {
  try {
    const r = await fetch('/api/instrument/certify/log', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({protocol: Q.protocol, resource: Q.resource, model: Q.model, id: me.id,
                            label: me.label, summary: me.summary || '', started: me.started,
                            finished: me.finished || null, entries: me.log})});
    const b = await r.json();
    if (b.id) me.id = b.id;
  } catch (_) { /* the run goes on; the next save carries everything */ }
}
const clock = t => new Date(t * 1000).toLocaleTimeString();
/* A FAILED ENTRY: a try whose verdict is not a pass and not a deliberate hold, or a
   reset that did not come back (owner, 2026-11-11: "focus more on failures"). */
const NOT_FAILED = new Set(['pass', 'certified', 'qualified', 'withheld', 'not exercised', 'expected', 'absent']);
const isFailure = e => e.reset ? !e.ok : !NOT_FAILED.has(e.verdict);
function logText(run, onlyFailures) {
  const all = run.entries || run.log || [];
  const shown = onlyFailures ? all.filter(isFailure) : all;
  const L = [(onlyFailures ? 'FAILURES · ' : '') + (run.label || 'CERTIFY ALL') + ' · ' + Q.model + ' · ' + Q.resource,
             'started ' + new Date(run.started * 1000).toLocaleString()
             + (run.finished ? ' · finished ' + new Date(run.finished * 1000).toLocaleString() : ' · (still running or cut short)'),
             run.summary || '', onlyFailures ? shown.length + ' failed entr' + (shown.length === 1 ? 'y' : 'ies') + ' of ' + all.length : '', ''];
  for (const e of shown) {
    if (e.reset) {
      L.push(clock(e.at) + '  pass ' + e.pass + '  ⟲ ' + (e.gentle ? 'CLEAR' : 'RESET') + ' round ' + e.reset + ' — ' + (e.ok ? 'back in step' : 'not back: ' + e.why)
             + (e.steps.length ? '  [' + e.steps.join(' · ') + ']' : '')
             + (e.flushed && e.flushed.length ? '  flushed ' + e.flushed.join(', ') : ''));
      continue;
    }
    const bits = [MARK[e.verdict] || e.verdict];
    if (e.answer != null) bits.push('answered ' + e.answer);
    if (e.range && e.range.some(x => x != null)) bits.push('range ' + (e.range[0] ?? '?') + ' … ' + (e.range[1] ?? '?') + ' (' + e.range_from + ')');
    if (e.tried) bits.push('sent ' + e.tried.map(x => x.sent + ' → ' + x.read + (x.agreed ? '' : ' ✗')).join(', '));
    if (e.needs) bits.push('needs ' + e.needs.map(x => x.value + ' under ' + x.setting).join(', '));
    if (e.why) bits.push(e.why);
    if (e.ms != null) bits.push((e.ms / 1000).toFixed(1) + ' s');
    L.push(clock(e.at) + '  pass ' + e.pass + '  ' + e.n + '/' + e.of + '  ' + e.command
           + (e.try > 1 ? ' (try ' + e.try + ')' : '') + '  ' + bits.join(' · '));
  }
  return L.join('\\n');
}
function showLog(box, run) {
  box.textContent = '';
  const d = document.createElement('details'); d.open = true;
  const sum = document.createElement('summary');
  const n = (run.entries || run.log || []).length;
  sum.textContent = 'log of this run — ' + n + ' entr' + (n === 1 ? 'y' : 'ies') + (run.id ? ' · saved as #' + run.id : '') + ' ';
  const text = logText(run);
  const dl = document.createElement('a'); dl.textContent = 'download .txt';
  dl.href = URL.createObjectURL(new Blob([text], {type: 'text/plain'}));
  dl.download = 'certify-' + Q.model + '-' + (run.id || 'run') + '.txt';
  const bad = (run.entries || run.log || []).filter(isFailure).length;
  const fdl = document.createElement('a'); fdl.textContent = 'download failures (' + bad + ')';
  fdl.href = URL.createObjectURL(new Blob([logText(run, true)], {type: 'text/plain'}));
  fdl.download = 'certify-' + Q.model + '-' + (run.id || 'run') + '-failures.txt';
  fdl.style.marginLeft = '1em'; if (bad) fdl.style.color = '#c33';
  sum.append(dl, fdl);
  const pre = document.createElement('pre'); pre.className = 'shmoo'; pre.textContent = text;
  d.append(sum, pre); box.append(d);
}
/* ⬇ FAILURES REPORT: everything that failed on this unit, in one download —
   the commands whose LAST Certify try failed (with why and when), and every red-flag
   ticket the bench holds for this resource (Send, Loop, Certify, recorder, plugin). */
const csvCell = v => { const t = String(v == null ? '' : v); return /[",\\n]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; };
async function failuresReport() {
  const note = document.getElementById('failures-note');
  note.textContent = 'gathering…';
  let tickets = [];
  try {
    const b = await (await fetch('/api/os/captures/red-flags?limit=5000&resource=' + encodeURIComponent(Q.resource))).json();
    tickets = b.tickets || [];
  } catch (_) { note.textContent = 'the red-flag book did not answer — the report has the Certify failures only'; }
  const tries = Object.entries(CERT).filter(([, r]) => r && r.last && !NOT_FAILED.has(r.last))
    .map(([name, r]) => ({name, verdict: r.last, why: r.why || '', ts: r.ts || 0}))
    .sort((a, b) => a.name.localeCompare(b.name));
  const when = t => t ? new Date(t * 1000).toLocaleString() : '';
  const L = ['FAILURES REPORT · ' + Q.model + ' · ' + Q.resource, 'made ' + new Date().toLocaleString(), '',
             'COMMANDS WHOSE LAST CERTIFY TRY FAILED — ' + tries.length, ''];
  for (const t of tries) L.push(when(t.ts) + '  ' + t.name + '  ' + (MARK[t.verdict] || t.verdict) + '  ' + t.why);
  L.push('', 'RED-FLAG TICKETS FOR THIS RESOURCE — ' + tickets.length + ' (open first)', '');
  tickets.sort((a, b) => (a.status === 'open' ? 0 : 1) - (b.status === 'open' ? 0 : 1) || (b.last || 0) - (a.last || 0));
  for (const k of tickets) L.push('#' + k.id + '  ' + (k.status || '') + '  ' + when(k.last) + '  ' + k.kind + '  ' + k.command
                                  + '  ' + (k.count || 1) + 'x  ' + (k.elapsed_ms || 0) + ' ms  ' + (k.code || '') + '  ' + (k.why || ''));
  const csv = [['source', 'when', 'command', 'verdict_or_kind', 'count', 'elapsed_ms', 'code', 'status', 'why'].join(',')]
    .concat(tries.map(t => ['certify', when(t.ts), t.name, t.verdict, '', '', '', '', t.why].map(csvCell).join(',')))
    .concat(tickets.map(k => ['red-flag #' + k.id, when(k.last), k.command, k.kind, k.count || 1, k.elapsed_ms || 0,
                              k.code || '', k.status || '', k.why || ''].map(csvCell).join(','))).join('\\n');
  const stem = 'failures-' + Q.model + '-' + new Date().toISOString().slice(0, 19).replace(/[:T]/g, '');
  for (const [text, ext, type] of [[L.join('\\n'), '.txt', 'text/plain'], [csv, '.csv', 'text/csv']]) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], {type}));
    a.download = stem + ext; document.body.append(a); a.click(); a.remove();
  }
  note.textContent = tries.length + ' failed command' + (tries.length === 1 ? '' : 's') + ', ' + tickets.length + ' red-flag ticket' + (tickets.length === 1 ? '' : 's') + ' — downloaded .txt and .csv';
}
document.getElementById('failures-dl').onclick = failuresReport;
async function pastLogs() {
  const box = document.getElementById('cert-logs');
  if (!box) return;
  let b;
  try { b = await (await fetch('/api/instrument/certify/log?' + qs)).json(); } catch (_) { return; }
  box.textContent = '';
  if (!b.runs || !b.runs.length) return;
  box.append('Earlier runs on this unit: ');
  for (const r of b.runs) {
    const a = document.createElement('a'); a.href = '#';
    a.textContent = '#' + r.id + ' ' + new Date(r.started * 1000).toLocaleString();
    a.title = r.summary || '';
    const view = document.createElement('div');
    a.onclick = async ev => {
      ev.preventDefault();
      const run = await (await fetch('/api/instrument/certify/log?id=' + r.id)).json();
      run.id = r.id; showLog(view, run);
    };
    box.append(a, ' ', view);
  }
}
/* THE BREAKOUT of one command, as text: what it is, both spellings, then
   statement by statement — each mnemonic's long form beside its short form
   (the capitals are the short form, SCPI's rule), its parameters, and for a
   query what that answer is called — then the args, the returns and the
   notes. Everything the table knows about the command, on one hover. */
function mnemonic(node) {
  const m = node.match(/^([A-Za-z]+)(.*)$/);
  if (!m) return [node, ''];
  const [, letters, suffix] = m;
  const short = letters.replace(/[a-z]/g, '');
  /* All capitals (`STOP`, `SPAN`) is its own short form; no capitals is a
     spelling that does not say which letters are the short form. */
  if (!short) return [letters + suffix, '(no short form marked)'];
  return [letters + suffix, short === letters ? short + suffix + '  (same)' : short + suffix];
}
function statements(template) {
  return template.split(';').map(s => s.trim()).filter(Boolean);
}
function breakout(name, def) {
  const L = [];
  const long = def.scpi || def.command || name;
  const fast = def.scpi_fast || def.scpiFast;
  L.push(name + (def.verb ? '  ·  ' + def.verb.toUpperCase() : '')
    + (def.unverified ? '  ·  UNVERIFIED' : ''));
  if (def.description) L.push(def.description);
  L.push('');
  L.push('Long  ' + long);
  L.push('Fast  ' + (fast || '(same as long)'));
  const where = [def.subsystem && 'subsystem ' + def.subsystem,
                 def.group && def.group !== def.subsystem && 'group ' + def.group].filter(Boolean);
  if (where.length) L.push(where.join('  ·  '));

  const said = statements(long);
  const queries = said.filter(s => s.split(' ')[0].endsWith('?'));
  const r = def.returns || {};
  const named = Array.isArray(r.fields) && r.fields.length === queries.length ? r.fields : null;
  const answer = f => f.name + (f.type ? ' ' + f.type : '') + (f.unit ? ' ' + f.unit : '');
  L.push('');
  L.push(said.length + ' statement' + (said.length > 1 ? 's' : '') + ':');
  let q = 0;
  said.forEach((s, i) => {
    const gap = s.indexOf(' ');
    const header = gap < 0 ? s : s.slice(0, gap);
    const params = gap < 0 ? '' : s.slice(gap + 1).trim();
    const query = header.endsWith('?');
    let tail = '';
    if (query) {
      if (named) tail = '  ->  ' + answer(named[q]);
      else if (queries.length === 1 && r.type) tail = '  ->  ' + [r.type, r.unit].filter(Boolean).join(' ');
      q++;
    }
    L.push('  ' + (i + 1) + '. ' + s + (query ? '   (query)' : '   (command)') + tail);
    if (header.startsWith('*')) {
      L.push('       ' + header + '   IEEE 488.2 common command');
    } else {
      const nodes = header.replace(/^:/, '').replace(/[?]$/, '').split(':');
      const width = Math.max(...nodes.map(n => n.length));
      for (const n of nodes) {
        const [longForm, shortForm] = mnemonic(n);
        L.push('       ' + longForm.padEnd(width) + '   ' + shortForm);
      }
    }
    if (params) L.push('       parameters: ' + params.split(',').map(p => p.trim()).join(', '));
  });

  const args = def.args || [];
  const arg = def.arg || {};
  if (args.length || (arg.kind && arg.kind !== 'none')) {
    L.push('');
    L.push('Args: ' + (args.length ? args.join(', ') : '(none named)'));
    const about = [arg.kind && 'kind ' + arg.kind, arg.unit && 'unit ' + arg.unit,
                   arg.min !== undefined && 'min ' + arg.min, arg.max !== undefined && 'max ' + arg.max,
                   Array.isArray(arg.values) && 'values ' + arg.values.join(' | ')].filter(Boolean);
    if (about.length) L.push('      ' + about.join('  ·  '));
  }
  if (def.returns) {
    L.push('');
    L.push('Returns: ' + [r.count !== undefined && r.count + ' value' + (r.count === 1 ? '' : 's'),
                          r.type, r.unit, r.separator && 'separated by "' + r.separator + '"']
                         .filter(Boolean).join('  ·  '));
    if (Array.isArray(r.fields)) r.fields.forEach((f, i) => L.push('  ' + (i + 1) + '. ' + answer(f)));
  }
  if (def.mqtt && def.mqtt.topic) {
    L.push('');
    L.push('MQTT  ' + def.mqtt.topic);
    if (def.mqtt.reading_topic) L.push('Reads ' + def.mqtt.reading_topic);
  }
  if (def.notes) { L.push(''); L.push('Notes: ' + def.notes); }
  const box = document.createElement('pre');
  box.className = 'breakout';
  box.textContent = L.join('\\n');
  return box;
}
/* A command's variable inputs are its <placeholders>: `:CONF:VOLT:AC <range>,<resolution>`
   is the fixed text around two fields of their own. ONE field per NAME: a
   placeholder written twice (`TRACe<n>:COUNt …;TRACe<n>:STATe …`) is one
   value, and the fast spelling is filled from the same fields as the long. */
function commandRow(table, verb, name, def) {
  const template = def.scpi || def.command || name;
  const fastTemplate = def.scpi_fast || def.scpiFast || template;
  const tr = table.insertRow();
  tr.insertCell().textContent = def.description || name;
  const cell = tr.insertCell();
  cell.className = 'cmd';
  const fields = new Map();
  for (const piece of template.split(/(<[^>]+>)/)) {
    if (!piece) continue;
    const m = piece.match(/^<([^>]+)>$/);
    if (m && !fields.has(m[1])) {
      const input = document.createElement('input');
      input.placeholder = m[1] + (def.arg && def.arg.unit ? ' (' + def.arg.unit + ')' : '');
      input.size = Math.max(8, input.placeholder.length);
      cell.append(input); fields.set(m[1], input);
    } else if (m) {
      /* The same value again — shown by name, filled from the first field. */
      const text = document.createElement('span');
      text.className = 'again'; text.textContent = '<' + m[1] + '>';
      cell.append(text);
    } else {
      /* pre-wrap (td.cmd span), so the space SCPI puts between a header and
         its value is visible and not mistaken for a missing separator. */
      const text = document.createElement('span');
      /* `;` gets a break opportunity after it (a zero-width space in the
         DISPLAY only — the command is built from the template as written). */
      text.textContent = piece.replace(/;/g, ';​');
      cell.append(text);
    }
  }
  cell.append(breakout(name, def));
  /* A SCPI string is quoted on the wire: `:DISP:TEXT yo` is -148 "Character
     data not allowed", `:DISP:TEXT "yo"` is what the meter takes. Quote it
     here unless whoever typed it already did. */
  const quoted = def.arg && def.arg.kind === 'string';
  const value = input => {
    const v = input ? input.value.trim() : '';
    return quoted && v && !/^(".*"|'.*')$/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  };
  const fill = t => t.split(/(<[^>]+>)/).map(piece => {
    const m = piece.match(/^<([^>]+)>$/);
    return m ? value(fields.get(m[1])) : piece;
  }).join('');
  const buildLong = () => fill(template);
  const buildFast = () => fill(fastTemplate);
  const sendFast = document.createElement('button'); sendFast.textContent = 'Send Fast';
  sendFast.title = fastTemplate === template ? 'no short spelling declared — sends the long form'
                                             : fastTemplate;
  const sendLong = document.createElement('button'); sendLong.textContent = 'Send Long';
  sendLong.title = template;
  const again = document.createElement('button'); again.textContent = 'Loop';
  const out = document.createElement('output');
  const rate = document.createElement('output');
  sendFast.onclick = () => send(buildFast(), out);
  sendLong.onclick = () => send(buildLong(), out);
  /* For the group's Send All: a row with a field left empty is skipped, not
     sent half-built — `:ACQ:COUNT ` with no value is an error on the box. */
  tr.fire = () => [...fields.values()].some(input => !input.value.trim())
    ? (out.textContent = 'skipped — fill in its value', Promise.resolve())
    : send(buildLong(), out);
  again.onclick = () => loop(buildLong, again, out, rate);
  const certify = document.createElement('button'); certify.textContent = 'Certify';
  certify.title = 'test ' + name + ' on this unit the GUI certificate\\'s way, over and over until Stop';
  tr.certName = name;
  tr.certState = document.createElement('output');
  tr.certifyTry = async () => {
    out.textContent = 'certifying…';
    const body = await certifyOnce(verb, name);
    if (body.steps) body.title = body.steps.join('\\n');
    if (body.tries) body.reply = (body.reply || '') + record(body.tries);
    if (!body.not_sent) learn(name, body);       // the unit went silent before the command: its mark stands
    out.textContent = body.disconnected ? DISCONNECTED(body) : shown(body); out.title = body.title || name;
    return body;
  };
  certify.onclick = () => loop(() => name, certify, out, rate, tr.certifyTry, 'Certify');
  ROWS.push(tr); table.certRows.push(tr);
  paint(tr);
  const buttons = tr.insertCell(); buttons.className = 'buttons';
  buttons.append(sendFast, ' ', sendLong, ' ', again, ' ', certify);
  tr.insertCell().append(tr.certState);
  tr.insertCell().append(out);
  tr.insertCell().append(rate);
}
/* SEND ALL, ONE GROUP. Every row in order, ONE AT A TIME — one instrument
   answers one ask at a time, and a burst would read as a page of timeouts.
   Each reply lands in its own row. Pressing it again while it runs stops it
   after the ask in flight. */
function sendAll(table) {
  const button = document.createElement('button'); button.textContent = 'SEND ALL';
  const progress = document.createElement('output');
  const bar = document.createElement('p'); bar.append(button, ' ', progress);
  let run = null;
  button.onclick = async () => {
    if (run) { run.stop = true; return; }
    const me = run = {stop: false};
    button.textContent = 'Stop'; button.classList.add('stop');
    const rows = [...table.rows];
    const t0 = performance.now();
    let n = 0;
    for (const tr of rows) {
      if (me.stop) break;
      progress.textContent = (n + 1) + ' of ' + rows.length + '…';
      await tr.fire();
      n++;
    }
    progress.textContent = (me.stop ? 'stopped after ' : 'sent ') + n + ' of ' + rows.length
      + ' in ' + ((performance.now() - t0) / 1000).toFixed(1) + ' s';
    button.textContent = 'SEND ALL'; button.classList.remove('stop');
    run = null;
  };
  return bar;
}
async function commands() {
  const box = document.getElementById('commands');
  if (!Q.model) { box.textContent = 'no model named'; return; }
  const r = await fetch('/api/instrument/api?model=' + encodeURIComponent(Q.model) +
                        '&family=' + encodeURIComponent(Q.family || ''));
  const api = await r.json();
  if (!api.endpoints) { box.textContent = api.error || 'no endpoints'; return; }
  try {
    const c = await (await fetch('/api/instrument/certify?' + qs)).json();
    CERT = c.commands || {};
    PANEL = c.panel || null;
    paintApproved();
  } catch (_) { CERT = {}; }
  box.textContent = '';
  for (const verb of Object.keys(api.endpoints)) {
    const h = document.createElement('h3'); h.textContent = verb; box.append(h);
    const table = document.createElement('table');
    table.certRows = [];
    for (const [name, def] of Object.entries(api.endpoints[verb])) commandRow(table, verb, name, def);
    const bar = sendAll(table);
    bar.append(' ', certifyAll(table.certRows, 'CERTIFY ALL', 'this group never tried', 'left'),
               ' ', certifyAll(table.certRows, 'RETRY FAILED', 'this group whose last try failed', 'failed'));
    box.append(bar, table);
  }
  summarise();
  pastLogs();
}
refresh(); setInterval(refresh, %(refresh_ms)d); commands();
</script>
</body></html>
"""


def gui_html(q):
    """The bare GUI page for one box. Everything it shows it fetches live."""
    query = {k: (q.get(k) or [''])[0] for k in ('protocol', 'resource', 'model', 'family')}
    from urllib.parse import urlencode
    esc = {k: html.escape(v) for k, v in query.items()}
    return PAGE % {
        'title': html.escape(' '.join(v for v in (query['family'], query['model'],
                                                   query['resource']) if v) or 'instrument'),
        'protocol': esc['protocol'], 'resource': esc['resource'],
        'spec': html.escape('/api/instrument/api?' + urlencode(
            {'model': query['model'], 'family': query['family']})),
        'status': html.escape('/api/instrument/status?' + urlencode(
            {'protocol': query['protocol'], 'resource': query['resource']})),
        'query': json.dumps(query).replace('</', '<\\/'),
        'refresh_ms': int(_tunable('status_refresh_s') * 1000),
    }
