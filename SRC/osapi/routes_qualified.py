# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/captures/qualified — which single queries each MODEL answered on the bench.

The evidence a GRAB is compiled from (INSTRUMENTS _komand/compile_grab.py): the
Nabber (the CAPTURE.Recorder agent, ROAD-3532) asks every library query ALONE, once per unit, and
keeps the outcome in `nab_known (device, command, ok, why, ts)`. Read here, per
apk-audio-ee's rules for that table (2026-11-04):

  qualified  ok=1 on ANY unit of the model — the union, because two units of
             one model can disagree only by one being unreachable;
  refused    ok=0 whose `why` starts with "refused" (an instrument_errors
             refusal, or no answer three times while the unit answered others)
             on a unit, and qualified on none;
  unknown    every other ok=0 (early link failures) — not reported as bad.

`command` is the short-form query as sent from the root (`:VOLT:RANG?`); the
model is the third level of the device key `visa/<Family>/<Model>/<box>`.

Each model also carries `per_unit`: {device: {qualified, refused, unknown}} —
how many queries THAT unit answered alone, refused, or never got through —
the "qualified vs not" the Discovery Engine's VISA table shows per row.

    GET /api/os/captures/qualified            every model
    GET /api/os/captures/qualified?model=34401A
"""

from osapi.context import capture_store
from osapi.routing import GET


def qualified(rows, model=None):
    """{model: {family, units, qualified: [{command, units, first}], refused: [{command, why}], per_unit}} from nab_known rows."""
    out = {}
    for device, command, ok, why, ts in rows:
        parts = str(device).split('/')
        if len(parts) < 4:
            continue
        family, name = parts[1], parts[2]
        if model and name != model:
            continue
        m = out.setdefault(name, {'family': family, 'units': set(), 'ok': {}, 'refused': {}, 'per_unit': {}})
        m['units'].add(device)
        u = m['per_unit'].setdefault(device, {'qualified': set(), 'refused': set(), 'unknown': set()})
        u['qualified' if ok else 'refused' if str(why or '').startswith('refused') else 'unknown'].add(command)
        if ok:
            q = m['ok'].setdefault(command, {'command': command, 'units': set(), 'first': ts})
            q['units'].add(device)
            q['first'] = min(q['first'], ts)
        elif str(why or '').startswith('refused'):
            m['refused'].setdefault(command, {'command': command, 'why': why})
    result = {}
    for name, m in sorted(out.items()):
        result[name] = {
            'family': m['family'],
            'units': sorted(m['units']),
            'qualified': [{'command': q['command'], 'units': sorted(q['units']), 'first': q['first']}
                          for q in sorted(m['ok'].values(), key=lambda q: q['command'])],
            'refused': [r for c, r in sorted(m['refused'].items()) if c not in m['ok']],
            'per_unit': {d: {k: len(v - (u['qualified'] if k != 'qualified' else set())) for k, v in u.items()}
                         for d, u in sorted(m['per_unit'].items())},
        }
    return result


@GET.route('/api/os/captures/qualified', '/api/captures/qualified')
def get_qualified(self, path, qs):
    if capture_store is None:
        return self.send_json({'error': 'the capture recorder is not available'}, 501)
    rows = capture_store.STORE.query('SELECT device, command, ok, why, ts FROM nab_known')
    model = (qs.get('model') or [''])[0] or None
    return self.send_json({'models': qualified(rows, model)})
