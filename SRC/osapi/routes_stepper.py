# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/stepper — the tone stepper and the catch-up (tone_stepper.py).

    GET  /api/os/stepper?limit=&device=   armed or not and why, the catch-up's counts, and the
                                          latest landings with every device's answer per rung
    POST /api/os/stepper                  {action: "start", device, fmin?, fmax?} arms it for one
                                          generator (frequency only, never the output switch);
                                          {action: "stop"} disarms it
"""

from osapi.routing import GET, POST
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

try:
    import tone_stepper
except Exception as _err:                        # noqa: BLE001 — reported, never fatal
    tone_stepper = None
    report.log('warn', f'⚠️  [STEPPER] not available: {_err}')


def _stepper():
    return tone_stepper.STEPPER if tone_stepper is not None else None


@GET.route('/api/os/stepper', '/api/stepper')
def get_stepper(self, path, qs):
    s = _stepper()
    if s is None:
        return self.send_json({'error': 'the tone stepper is not running', 'code': 'service_unreachable'}, 503)
    try:
        limit = max(1, min(200, int((qs.get('limit') or ['20'])[0])))
    except ValueError:
        limit = 20
    body = s.status()
    body['landings'] = s.history(limit, (qs.get('device') or [''])[0])
    return self.send_json(body)


@POST.route('/api/os/stepper', '/api/stepper')
def post_stepper(self, path, payload):
    s = _stepper()
    if s is None:
        return self.send_json({'error': 'the tone stepper is not running', 'code': 'service_unreachable'}, 503)
    payload = payload if isinstance(payload, dict) else {}
    action = str(payload.get('action') or '').strip().lower()
    if action == 'stop':
        return self.send_json(s.stop('stopped by request'))
    if action != 'start':
        return self.send_json({'error': 'action must be "start" or "stop"'}, 400)
    state, why = s.start(payload.get('device'), payload.get('fmin'), payload.get('fmax'))
    if state is None:
        return self.send_json({'error': why}, 400)
    return self.send_json(state)
