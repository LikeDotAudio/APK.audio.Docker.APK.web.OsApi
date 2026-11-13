# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/bench/record — ⏺ RECORD / ⏹ STOP, the taskbar button beside ⏻ ALL OFF.

    GET  /api/os/bench/record              {recording, running, said} — what the recorder last said
    POST /api/os/bench/record {on: bool}   retained on the recorder's RECORD_TOPIC: {recording}

Owner, 2026-11-07: "how is that still looping? I don't recall hitting record". The
recorder's own askers (NAB ALL, READ ALWAYS, ROUND ROBIN, screens, traces) run only
while recording; it starts stopped. The gate (relay) serves pages and Certify either way.

F (FOCUS) and K (KILL), the two buttons beside a Capture Timeline track (owner 2026-11-12),
each held retained per unit on the recorder's own topic — so every open page and a restarted
recorder agree; the recorder honours them (CAPTURE.Recorder src/bench.rs):

    GET  /api/os/captures/controls                   {focus: [unit], focus_scale: {unit: ×}, killed: [unit],
                                                     running, recording} — what the recorder SAYS it honours
    POST /api/os/captures/focus {device, on: bool,   that unit read `scale` times as often (the track's
                                 scale: 1..10}       height over its normal height; F = 4×, the sash any);
                                                     10× (or no scale) = back to back, one in flight
    POST /api/os/captures/kill  {device, on: bool}   nothing asked of it, nothing it says kept
    POST /api/os/captures/arm {device, on: bool,     Ⓡ RECORD-ARM: the unit (its listed items; none =
                               leaves: [leaf]}       the whole track) asked on its cadence; every
                                                     unarmed unit only while no armed one is in flight
                                                     (best effort when idle). /controls says `armed`

REPEATING READINGS (owner 2026-11-12; CAPTURE.Recorder src/repeats.rs): the recorder says
which readings stored the same value repeat_count times in a row and which a person muted;
this only relays a press and serves what the recorder said — it asks no instrument:

    GET  /api/os/captures/repeats                    {repeating: [...], muted: [...], running, said}
    POST /api/os/captures/mute {device, leaf, on}    MUTE (changes only + an hourly proof row,
                                                     asked alone on a slow cadence) / UNMUTE —
                                                     NOT retained: the recorder's `muted` table holds it

`device` is the recorder's key for the unit (visa/<Family>/<Model>/<Dev…>: its port or GPIB
address, never an IP). On is `{device, on: true, by, ts}` retained; off clears the retained
topic (an empty retained payload), so nothing is left behind for a unit let go.
"""

import json
import time

import os_topics
from osapi.routing import GET, POST

# CAPTURE.Recorder src/topic.rs RECORD_TOPIC, built from the contract (os_topics)
RECORD_TOPIC = os_topics.CAPTURE_RECORD


def _state():
    try:
        import capture_store
        st = capture_store.STORE.status()
    except Exception as err:                        # noqa: BLE001
        return {'recording': None, 'running': False, 'error': str(err)}
    return {'recording': st.get('recording'), 'running': bool(st.get('running')), 'said': st.get('said')}


@GET.route('/api/os/bench/record', '/api/bench/record')
def get_record(self, path, qs):
    return self.send_json(_state())


@POST.route('/api/os/bench/record', '/api/bench/record')
def post_record(self, path, payload):
    try:
        import bus
    except Exception as err:                        # noqa: BLE001
        return self.send_json({'error': f'no bus: {err}', 'code': 'osapi_module_missing'}, 501)
    if not bus.available():
        return self.send_json({'error': 'no bus: the recorder could not be told', 'code': 'broker_unreachable'}, 503)
    on = bool((payload or {}).get('on'))
    try:
        bus.publish_one(RECORD_TOPIC, '1' if on else '0', retain=True, qos=1, client_id='apkos-record')
    except Exception as err:                        # noqa: BLE001
        return self.send_json({'error': f'not sent: {err}'}, 502)
    return self.send_json({**_state(), 'recording': on, 'sent': True})


# ------------------------------------------------------- F (FOCUS) and K (KILL)

CONTROLS = {'focus': os_topics.CAPTURE_FOCUS, 'kill': os_topics.CAPTURE_KILL, 'arm': os_topics.CAPTURE_ARM}


def control_topic(which, device):
    """`…/capture-recorder/incoming/<focus|kill>/<capture segment>` (contracts capture_rule)."""
    from apkaudio_contracts.capture_rule import capture_segment
    return f'{CONTROLS[which]}/{capture_segment(device)}'


def _controls():
    try:
        import capture_store
        st = capture_store.STORE.status()
    except Exception as err:                        # noqa: BLE001
        return {'focus': [], 'killed': [], 'running': False, 'recording': None, 'error': str(err)}
    return {'focus': list(st.get('focus') or []), 'focus_scale': dict(st.get('focus_scale') or {}),
            'killed': list(st.get('killed') or []), 'armed': dict(st.get('armed') or {}),
            'skipped': st.get('skipped') or {}, 'running': bool(st.get('running')),
            'recording': st.get('recording'), 'said': st.get('said')}


@GET.route('/api/os/captures/controls', '/api/captures/controls')
def get_controls(self, path, qs):
    return self.send_json(_controls())


def _post_control(self, which, payload):
    payload = payload if isinstance(payload, dict) else {}
    device = str(payload.get('device') or '').strip()
    if device.count('/') < 3 or not device.startswith('visa/'):
        return self.send_json({'error': 'device is required: the recorder\'s unit key, visa/<Family>/<Model>/<Dev>',
                               'code': 'bad_request'}, 400)
    try:
        import bus
    except Exception as err:                        # noqa: BLE001
        return self.send_json({'error': f'no bus: {err}', 'code': 'osapi_module_missing'}, 501)
    if not bus.available():
        return self.send_json({'error': 'no bus: the recorder could not be told', 'code': 'broker_unreachable'}, 503)
    on = bool(payload.get('on'))
    doc = {'device': device, 'on': True, 'by': str(payload.get('by') or 'capture-timeline')[:64], 'ts': time.time()}
    if which == 'focus' and payload.get('scale') is not None:
        # the track's thickness: read that many times as often (CAPTURE.Recorder src/bench.rs FOCUS_FULL_SCALE)
        try:
            scale = float(payload.get('scale'))
        except (TypeError, ValueError):
            scale = float('nan')
        if not scale == scale:                      # NaN
            return self.send_json({'error': 'scale is a number: the track height over its normal height, 1..10',
                                   'code': 'bad_request'}, 400)
        doc['scale'] = round(min(10.0, max(1.0, scale)), 2)
    if which == 'arm':
        leaves = payload.get('leaves') or []
        if not isinstance(leaves, list) or not all(isinstance(x, str) for x in leaves):
            return self.send_json({'error': 'leaves is a list of the track\'s items (Reading/…, Nab/…)', 'code': 'bad_request'}, 400)
        doc['leaves'] = sorted({x.strip() for x in leaves if x.strip()})[:500]
    body = json.dumps(doc) if on else ''
    try:
        bus.publish_one(control_topic(which, device), body, retain=True, qos=1, client_id=f'apkos-{which}')
    except Exception as err:                        # noqa: BLE001
        return self.send_json({'error': f'not sent: {err}'}, 502)
    # `sent`, not honoured: the page shows it hazed until the recorder's status says so
    return self.send_json({**_controls(), 'device': device, which: on, 'sent': True})


@POST.route('/api/os/captures/focus', '/api/captures/focus')
def post_focus(self, path, payload):
    return _post_control(self, 'focus', payload)


@POST.route('/api/os/captures/arm', '/api/captures/arm')
def post_arm(self, path, payload):
    return _post_control(self, 'arm', payload)


@POST.route('/api/os/captures/kill', '/api/captures/kill')
def post_kill(self, path, payload):
    return _post_control(self, 'kill', payload)


# ------------------------------------------------------- MUTE / UNMUTE a repeating reading

MUTE_TOPIC = os_topics.CAPTURE_MUTE
_DATA_LEAF = ('Reading/', 'Nab/', 'Trace/')


def _repeats():
    try:
        import capture_store
        st = capture_store.STORE.status()
    except Exception as err:                        # noqa: BLE001
        return {'repeating': [], 'muted': [], 'running': False, 'error': str(err)}
    said = st.get('repeats') or {}
    return {'repeating': list(said.get('repeating') or []), 'muted': list(said.get('muted') or []),
            'repeat_count': said.get('repeat_count'), 'proof_every_s': said.get('proof_every_s'),
            'ask_every_s': said.get('ask_every_s'), 'running': bool(st.get('running')), 'said': st.get('said')}


@GET.route('/api/os/captures/repeats', '/api/captures/repeats')
def get_repeats(self, path, qs):
    return self.send_json(_repeats())


@POST.route('/api/os/captures/mute', '/api/captures/mute')
def post_mute(self, path, payload):
    payload = payload if isinstance(payload, dict) else {}
    device = str(payload.get('device') or '').strip()
    leaf = str(payload.get('leaf') or '').strip()
    if device.count('/') < 3 or not device.startswith('visa/') or not leaf.startswith(_DATA_LEAF):
        return self.send_json({'error': "device and leaf are required: the recorder's unit key (visa/<Family>/<Model>/<Dev>) "
                                        'and a reading of it (Reading/…, Nab/…, Trace/…)', 'code': 'bad_request'}, 400)
    try:
        import bus
    except Exception as err:                        # noqa: BLE001
        return self.send_json({'error': f'no bus: {err}', 'code': 'osapi_module_missing'}, 501)
    if not bus.available():
        return self.send_json({'error': 'no bus: the recorder could not be told', 'code': 'broker_unreachable'}, 503)
    on = bool(payload.get('on'))
    body = json.dumps({'device': device, 'leaf': leaf, 'on': on, 'by': str(payload.get('by') or 'os')[:64],
                       'why': str(payload.get('why') or '')[:200], 'ts': time.time()})
    try:
        bus.publish_one(MUTE_TOPIC, body, retain=False, qos=1, client_id='apkos-mute')
    except Exception as err:                        # noqa: BLE001
        return self.send_json({'error': f'not sent: {err}'}, 502)
    # `sent`, not honoured: a page shows it hazed until the recorder's word says so
    return self.send_json({**_repeats(), 'device': device, 'leaf': leaf, 'mute': on, 'sent': True})
