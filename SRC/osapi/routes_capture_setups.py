# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/captures/setup* — what a recording device is set to, its name and its purpose (capture_setups.py).

    GET  /api/os/captures/asks                 every device recording readings now, with what it
                                               reports, its setup, and whether to ask: new | changed | ok
    GET  /api/os/captures/setups?device=       one device's setups, newest first (no device: the latest of each)
    GET  /api/os/captures/setup?device=&ts=    the setup in force at ts
    POST /api/os/captures/setup                {device, name, purpose | no_test, test?, settings, units}

A device is asked about when the recorder holds a rig for it with readings,
made within the trust window (5 minutes: nothing older is "recording now"),
and it has no setup yet ("new"), or a setting the person confirmed now reads
differently ("changed"). Each leaf comes with `steady`: true when it read the
same in the device's last two rigs, which is the page's default for "this is a
setting" (a value that moves on its own is a reading, not a configuration).
"""

import json
import time

import capture_setups
from osapi.context import capture_recorder
from osapi.routing import GET, POST

ASK_WINDOW_S = 300   # owner rule: nothing unverified for 5 minutes is trusted — or "recording now"


def _arg(qs, name, default=''):
    return (qs.get(name) or [default])[0]


def _recorder():
    return capture_recorder.RECORDER if capture_recorder is not None else None


def _store():
    return capture_setups.store(_recorder())


def _readable(text):
    """(value, unit) from a stored leaf: a reading document's value and unit, else the text."""
    try:
        v = json.loads(text)
    except (TypeError, ValueError):
        return str(text if text is not None else ''), ''
    if isinstance(v, dict) and 'value' in v:
        value = v['value']
        return (value if isinstance(value, str) else json.dumps(value)), str(v.get('unit') or '')
    return (v if isinstance(v, str) else json.dumps(v)), ''


def asks(rec, store, now=None):
    now = time.time() if now is None else now
    latest = store.latest()
    out = []
    rows = rec.query('SELECT device, MAX(ts) FROM rigs WHERE readings > 0 GROUP BY device ORDER BY device')
    for device, last in rows:
        if now - last > ASK_WINDOW_S:
            continue
        two = rec.query('SELECT ts, state FROM rigs WHERE device=? ORDER BY ts DESC LIMIT 2', (device,))
        rig = json.loads(two[0][1])
        before = json.loads(two[1][1]) if len(two) > 1 else None
        leaves = []
        for leaf in sorted(rig):
            value, unit = _readable(rig[leaf])
            was = _readable(before[leaf])[0] if before and leaf in before else None
            leaves.append({'leaf': leaf, 'value': value, 'unit': unit,
                           'steady': before is not None and was == value})
        setup = latest.get(device)
        if setup is None:
            state, changed = 'new', []
        else:
            now_values = {x['leaf']: x['value'] for x in leaves}
            changed = [k for k, v in setup.get('settings', {}).items() if k in now_values and now_values[k] != v]
            state = 'changed' if changed else 'ok'
        out.append({'device': device, 'ts': two[0][0], 'state': state, 'changed': changed,
                    'leaves': leaves, 'setup': setup})
    return out


@GET.route('/api/os/captures/asks', '/api/captures/asks')
def get_capture_asks(self, path, qs):
    rec = _recorder()
    if rec is None:
        return self.send_json({'error': 'the capture recorder is not available'}, 501)
    return self.send_json({'now': time.time(), 'window_s': ASK_WINDOW_S, 'devices': asks(rec, _store())})


@GET.route('/api/os/captures/setups', '/api/captures/setups')
def get_capture_setups(self, path, qs):
    device = _arg(qs, 'device')
    if device:
        return self.send_json({'device': device, 'setups': _store().history(device)})
    return self.send_json({'setups': _store().latest()})


@GET.route('/api/os/captures/setup', '/api/captures/setup')
def get_capture_setup(self, path, qs):
    device = _arg(qs, 'device')
    try:
        at = float(_arg(qs, 'ts') or time.time() + 1)
    except ValueError:
        at = time.time() + 1
    setup = _store().at(device, at)
    if setup is None:
        return self.send_json({'device': device, 'error': 'no setup at or before that time'}, 404)
    return self.send_json(setup)


@POST.route('/api/os/captures/setup', '/api/captures/setup')
def post_capture_setup(self, path, payload):
    setup, why = _store().save(payload)
    if setup is None:
        return self.send_json({'error': why}, 400)
    return self.send_json(setup)
