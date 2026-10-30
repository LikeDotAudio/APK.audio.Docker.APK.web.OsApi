# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""POST /api/machine/command — the shell's confirmed write path to a machine (PLAN-3394.01).

TRUNK-CASTER DECLARES, THE SHELL SENDS. A frame may not write to hardware, so
the ⏻ ›_ ⤒ buttons only ask the shell (OS/Network/machine-command) to do it;
the shell shows the person the sentence below, and only their confirmation
makes this server publish. Two calls, so the confirmation is the server's
record and not the frame's claim:

  1. {probe, host, verb, action|name, mac?, dry_run?, identity}
     -> {ticket, sentence, expires_ms}       nothing published; checked, held
  2. {ticket, confirm: true, identity}
     -> {published, log_id, command_id, topic}   logged, then published

WHO. `identity` is the shell's three phrases (seat, name, service). They are
matched against the roster the shell itself uses (OS/Header/auth/roster/
operator-roster.js — one table, read here rather than copied), must name a
service at or above `[machine] floor` in config.ini (Integrator), and may not
claim above the seat's own. The gateway's bench credential (Caddyfile
`guard_writes`) is the door in front of this; the roster is the person.

AS WHOM. The broker user `apkaudio-operator`, from APK_MQTT_OPERATOR_USERNAME /
_PASSWORD in the environment — the only identity the broker's ACL lets write
`…/outgoing/command` (DATABUS.Broker.MQTT/SRC/acl.local). Unset, nothing is
published: an anonymous publish would be dropped by the broker and look sent.
MQTT 5 is used so a broker refusal comes back as a reason code, not silence.

THE LOG. One JSON line per confirmed command, in `machine-commands.jsonl`
under APKAUDIO_LOG_DIR (the house log volume) — or the checkout's
Documentation/LOGS/Portal-OsApi when run from the tree — and on stdout. Its
`log_id` is the command's `session`, which the agent refuses to act without.
"""

import configparser
import json
import os
import re
import secrets
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))

try:                                       # the image copies it beside this file
    from apkaudio_contracts import machine_command as mc
except ImportError:                        # run from the checkout
    sys.path.insert(0, os.path.abspath(os.path.join(_HERE, '..', '..', '..', '..', 'contracts', 'python')))
    from apkaudio_contracts import machine_command as mc

_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _tunable(key):
    """[machine] key; APKOS_MACHINE_<KEY> in the environment wins."""
    return os.environ.get(f'APKOS_MACHINE_{key.upper()}') or _CONFIG.get('machine', key)


BROKER_HOST = os.environ.get('APKOS_BROKER_HOST', '127.0.0.1')
BROKER_PORT = int(os.environ.get('APKOS_BROKER_PORT', '1883'))

_TICKETS = {}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ who

def _roster_file(os_root):
    return os.path.join(os_root, 'Header', 'auth', 'roster', 'operator-roster.js')


def read_roster(os_root):
    """(levels {key: rank}, rows [{id, name, service}]) out of the shell's own roster file."""
    with open(_roster_file(os_root), encoding='utf-8') as f:
        text = f.read()
    levels = {m.group(1).lower(): int(m.group(2))
              for m in re.finditer(r"key:\s*'([^']+)',\s*rank:\s*(\d+)", text)}
    rows = [{'id': m.group(1), 'name': m.group(2), 'service': m.group(3)}
            for m in re.finditer(r"\{\s*id:\s*'([^']*)',\s*name:\s*'([^']*)',\s*service:\s*'([^']*)'", text)]
    if not levels or not rows:
        raise ValueError(f'no ladder or roster in {_roster_file(os_root)}')
    return levels, rows


def _same(a, b):
    return str(a or '').strip().lower() == str(b or '').strip().lower()


def authorise(identity, os_root, floor=None):
    """'' when the three phrases name a seat at or above the floor, else why not."""
    floor = floor or _tunable('floor')
    try:
        levels, rows = read_roster(os_root)
    except (OSError, ValueError) as err:
        return f'the roster could not be read: {err}'
    if not isinstance(identity, dict):
        return 'nobody is signed in'
    row = next((r for r in rows if _same(r['id'], identity.get('id'))), None)
    if not row or not _same(row['name'], identity.get('name')):
        return 'the seat and name are not on the roster'
    asked = str(identity.get('service') or '').strip().lower()
    if asked not in levels:
        return f'there is no service level {identity.get("service")!r}'
    if levels[asked] > levels.get(row['service'].lower(), -1):
        return f'{row["id"]} signs in at {row["service"]}, not above it'
    if levels[asked] < levels.get(str(floor).lower(), 99):
        return f'a machine command needs {floor} or above; signed in at {identity.get("service")}'
    return ''


# ------------------------------------------------------------------ what

def sentence(req):
    """What the person is shown and confirms — the whole action, in words."""
    where = f'{req["host"]} ({req["probe"]})'
    dry = ' — as a DRY RUN' if req.get('dry_run') else ''
    if req['verb'] == 'power':
        what = {'on': 'Power ON', 'off': 'Power OFF', 'cycle': 'REBOOT (power cycle)'}[req['action']]
        via = f' by Wake-on-LAN to {req["mac"]}' if req.get('mac') else ''
        return f'{what} {where}{via}{dry}.'
    if req['verb'] == 'run':
        return f'Run the command “{req["name"]}” from {req["host"]}’s own allow-list on {where}{dry}.'
    return f'Deploy “{req["name"]}” from {req["host"]}’s own allow-list on {where}{dry}.'


def _request(payload):
    """The checked action out of a step-1 body, or (None, why)."""
    req = {k: payload.get(k) for k in ('probe', 'host', 'verb', 'action', 'name', 'mac')
           if payload.get(k) not in (None, '')}
    if payload.get('dry_run'):
        req['dry_run'] = True
    try:
        mc.command_topic(str(req.get('probe') or ''), str(req.get('host') or ''))
    except ValueError as err:
        return None, f'no such machine address: {err}'
    probe_body = dict(req, id='cmd-check-0000', session='mlog-check-0000', operator='check', issued_at_ms=0)
    probe_body.pop('probe', None)
    probe_body.pop('host', None)
    try:
        mc.parse(probe_body)
    except mc.Refused as err:
        return None, err.reason
    return req, ''


def log_path():
    base = os.environ.get('APKAUDIO_LOG_DIR')
    if not base:
        from os_roots import REPOSITORY_ROOT          # the checkout, when run from it
        base = os.path.join(REPOSITORY_ROOT or _HERE, 'Documentation', 'LOGS', 'Portal-OsApi')
    return os.path.join(base, _tunable('log_file'))


def _log(entry):
    line = json.dumps(entry, separators=(',', ':'), ensure_ascii=False)
    print(f'🖥 machine command {line}', flush=True)
    path = log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(line + '\n')
    return path


# ------------------------------------------------------------------ how

def _publish(topic, body, user, password, host=None, port=None):
    """Publish QoS 1 over MQTT 5 as `user`; '' on PUBACK success, else why."""
    import paho.mqtt.client as mqtt
    done = threading.Event()
    result = {}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f'apkos-machine-{secrets.token_hex(4)}', protocol=mqtt.MQTTv5)
    client.username_pw_set(user, password)

    def on_connect(_c, _u, _f, reason, _p):
        if reason.is_failure:
            result['why'] = f'the broker refused {user}: {reason}'
            done.set()
            return
        info = client.publish(topic, body, qos=1, retain=False)
        result['mid'] = info.mid

    def on_publish(_c, _u, mid, reason, _p):
        if mid == result.get('mid'):
            result['why'] = '' if not reason.is_failure else f'the broker refused the publish: {reason}'
            done.set()

    client.on_connect = on_connect
    client.on_publish = on_publish
    try:
        client.connect(host or BROKER_HOST, port or BROKER_PORT, keepalive=10)
    except OSError as err:
        return f'broker unreachable: {err}'
    client.loop_start()
    try:
        if not done.wait(float(_tunable('broker_ack_s'))):
            return 'the broker did not acknowledge the command'
        return result.get('why', 'no answer')
    finally:
        client.disconnect()
        client.loop_stop()


def handle(payload, os_root, now=None, publish=None):
    """One POST, as (body, status). `publish` is injectable for the tests."""
    now = now or time.time()
    publish = publish or _publish
    if not isinstance(payload, dict):
        return {'error': 'a JSON object'}, 400
    why = authorise(payload.get('identity'), os_root)
    if why:
        return {'error': why}, 403
    ttl = float(_tunable('confirm_s'))

    with _LOCK:
        for t in [t for t, held in _TICKETS.items() if held['expires'] < now]:
            del _TICKETS[t]

    if not payload.get('ticket'):
        req, why = _request(payload)
        if not req:
            return {'error': why}, 400
        ticket = secrets.token_hex(12)
        text = sentence(req)
        with _LOCK:
            _TICKETS[ticket] = {'req': req, 'sentence': text, 'identity': payload['identity'],
                                'shown': now, 'expires': now + ttl}
        return {'ticket': ticket, 'sentence': text, 'expires_ms': int((now + ttl) * 1000)}, 200

    if payload.get('confirm') is not True:
        return {'error': 'step 2 carries confirm: true — the person said yes'}, 400
    with _LOCK:
        held = _TICKETS.pop(str(payload['ticket']), None)
    if not held:
        return {'error': 'no such confirmation, or it expired — ask again'}, 410
    me = payload['identity']
    if not all(_same(held['identity'].get(k), me.get(k)) for k in ('id', 'name', 'service')):
        return {'error': 'confirmed by a different sign-in than asked'}, 403

    user = os.environ.get('APK_MQTT_OPERATOR_USERNAME') or ''
    password = os.environ.get('APK_MQTT_OPERATOR_PASSWORD') or ''
    if not user or not password:
        return {'error': 'this server holds no operator credential '
                         '(APK_MQTT_OPERATOR_USERNAME / _PASSWORD), so it cannot send a machine command'}, 503

    req = held['req']
    stamp = time.strftime('%Y%m%d%H%M%S', time.gmtime(now))
    log_id = f'mlog-{stamp}-{secrets.token_hex(3)}'
    command = {k: v for k, v in req.items() if k not in ('probe', 'host')}
    command.update(id=f'cmd-{secrets.token_hex(6)}', session=log_id,
                   operator=f'{me.get("id")}/{me.get("name")}', issued_at_ms=int(now * 1000))
    body = mc.to_json(command)
    topic, _retain = mc.command_topic(req['probe'], req['host'])
    entry = {'log_id': log_id, 'command_id': command['id'], 'at_ms': int(now * 1000),
             'operator': command['operator'], 'service': me.get('service'),
             'probe': req['probe'], 'host': req['host'], 'action': mc.describe(command),
             'dry_run': bool(req.get('dry_run')), 'sentence': held['sentence'],
             'shown_at_ms': int(held['shown'] * 1000), 'confirmed_at_ms': int(now * 1000),
             'as': user, 'topic': topic}
    # LOGGED BEFORE IT IS SENT: a command that reached a machine and left no
    # line is the one thing this path exists to make impossible.
    try:
        path = _log(dict(entry, outcome='sending'))
    except OSError as err:
        return {'error': f'the log could not be written, so nothing was sent: {err}'}, 500
    why = publish(topic, body, user, password)
    _log(dict(entry, outcome='published' if not why else f'not published: {why}'))
    if why:
        return {'error': why, 'log_id': log_id}, 502
    return {'published': True, 'log_id': log_id, 'command_id': command['id'], 'topic': topic,
            'sentence': held['sentence'], 'log': os.path.basename(path)}, 200
