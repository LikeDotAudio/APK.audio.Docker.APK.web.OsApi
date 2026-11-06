# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/captures/recording + setup* — what each recording device is, set to, and reads in (capture_setups.py).

    GET  /api/os/captures/recording            every device recording data now: its name, what it is
                                               set to (its NAB ALL snapshot), its readings with units,
                                               and how NAB ALL is going for it. Nothing to answer.
    GET  /api/os/captures/setups?device=       one device's setups, newest first (no device: the latest of each)
    GET  /api/os/captures/setup?device=&ts=    the setup in force at ts
    POST /api/os/captures/setup                {device, name?, purpose?, units?, aliases?} — what only a
                                               person knows; a field left out keeps its value

"Recording now" is a rig with data made within the trust window (5 minutes:
nothing older is recording now). `/api/os/captures/asks` is the same answer
under its first name.
"""

import time

import capture_setups
from osapi.context import capture_store
from osapi.routing import GET, POST

WINDOW_S = 300   # owner rule: nothing unverified for 5 minutes is trusted — or "recording now"


def _arg(qs, name, default=''):
    return (qs.get(name) or [default])[0]


def _recorder():
    return capture_store.STORE if capture_store is not None else None


def _store():
    return capture_setups.store(_recorder())


def _library():
    try:
        import os_roots
        return os_roots.komand_library()
    except Exception:  # noqa: BLE001 — no library: units only from what the device said
        return None


def describe(device, rig, setup=None, library=None, settable=None):
    """One device as the page shows it: name, settings (Nab/), readings (Reading/), units.

    `settable` is the endpoint names NAB ALL asks this unit — the recorder agent says
    them in its status (capture_store.Store.settable); None = none known."""
    endpoints = capture_store.model_endpoints(library, device) if capture_store is not None else {}
    given = (setup or {}).get('units') or {}
    aliases = (setup or {}).get('aliases') or {}
    unit = capture_setups.units(rig, endpoints, given)
    # what counts as a setting: anything NAB ALL would ask this model (by its rule), else by name
    settable = set(settable or ())
    settings, readings = [], []
    for leaf in sorted(rig):
        if leaf in capture_setups.TRANSPORT_LEAVES:
            continue
        command = leaf.split('/', 1)[-1]
        value = capture_setups.leaf_doc(rig[leaf])[0]
        row = {'leaf': leaf, 'name': command.replace('_', ' '), 'value': value, 'unit': unit.get(leaf, ''),
               'alias': aliases.get(leaf) or capture_setups.auto_alias(leaf), 'aliased': leaf in aliases}
        if leaf.startswith('Nab/'):
            settings.append(row)
        elif leaf.startswith('Reading/'):
            if 'Nab/' + command in rig:
                continue                  # NAB ALL has it: said once
            is_setting = command in settable if settable else command.startswith(('Get_', 'Read_IDN'))
            (settings if is_setting else readings).append(row)
    auto = capture_setups.auto_name(device)
    return {'device': device, 'name': (setup or {}).get('name') or auto, 'auto_name': auto,
            'purpose': (setup or {}).get('purpose') or '', 'settings': settings, 'readings': readings,
            'units': unit, 'aliases': aliases,
            # a scope's shown channels as the data to redraw them (the recorder agent's tracer)
            'traces': {leaf: rig[leaf] for leaf in rig if leaf.startswith('Trace/')}}


def recording(rec, store, now=None, library=None):
    now = time.time() if now is None else now
    latest = store.latest()
    nabs = rec.nabs() if hasattr(rec, 'nabs') else {}
    out = []
    for device, last in rec.query('SELECT device, MAX(ts) FROM rigs WHERE readings > 0 GROUP BY device ORDER BY device'):
        if now - last > WINDOW_S:
            continue
        state = rec.query('SELECT state FROM rigs WHERE device=? ORDER BY ts DESC LIMIT 1', (device,))[0][0]
        settable = (nabs.get(device) or {}).get('settings')
        d = describe(device, capture_store.unpack(state), latest.get(device), library, settable)
        d['ts'] = last
        d['nab'] = nabs.get(device)
        out.append(d)
    return out


@GET.route('/api/os/captures/recording', '/api/captures/recording', '/api/os/captures/asks', '/api/captures/asks')
def get_capture_recording(self, path, qs):
    rec = _recorder()
    if rec is None:
        return self.send_json({'error': 'the capture recorder is not available'}, 501)
    return self.send_json({'now': time.time(), 'window_s': WINDOW_S,
                           'devices': recording(rec, _store(), library=_library())})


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
    rec = _recorder()
    if rec is not None:
        rec.fill('Setup', setup)             # Captures/Setup/<device>: the bus has it too, not only setups.sqlite
        #                                      (the recorder agent restates it on every reconnect)
    return self.send_json(setup)
