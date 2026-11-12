# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/bench/record — ⏺ RECORD / ⏹ STOP, the taskbar button beside ⏻ ALL OFF.

    GET  /api/os/bench/record              {recording, running, said} — what the recorder last said
    POST /api/os/bench/record {on: bool}   retained on the recorder's RECORD_TOPIC: {recording}

Owner, 2026-11-07: "how is that still looping? I don't recall hitting record". The
recorder's own askers (NAB ALL, READ ALWAYS, ROUND ROBIN, screens, traces) run only
while recording; it starts stopped. The gate (relay) serves pages and Certify either way.
"""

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
