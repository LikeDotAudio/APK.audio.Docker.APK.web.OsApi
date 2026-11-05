# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_trace.py — a scope's traces kept as the data to redraw them, not as a picture.

The owner (2026-11-04): "the BMP extract from the scopes is a little much. I
would rather the data to recreate it to be kept … then we have start stop
scale … and all the things needed to make that transfer … and rebuild the
graph … less data … and can be stored in JSON or MQTT."

So for every scope that records, every `trace_every_s`, for each channel it
DISPLAYS (`:CHAN<n>:DISP?`, n up to the model's `channels`):

  1. `:WAV:SOUR CHAN<n>;:WAV:FORM BYTE;:WAV:POIN <trace_points>;<preamble query>`
     — the transfer set up, and its preamble: format, type, points, count,
     x increment / origin / reference, y increment / origin / reference.
  2. `<data query>` — the points, one byte each (a definite-length block).

and the rig gets ONE leaf per channel, `Trace/CHAN<n>`, a JSON document:

  {"source": "CHAN1", "points": [128, 131, …],            # 0..255, one per sample
   "start": -5.0e-4, "stop": 4.99e-4, "x_increment": 1e-6, # seconds
   "y_increment": …, "y_origin": …, "y_reference": …,      # volts = (p - y_reference) * y_increment + y_origin
   "preamble": {…all ten fields…}}

About 3 KB as JSON for 1000 points, against ~300 KB for a BMP. It is
stored with the rest of the snapshot (compressed) and goes out on MQTT with
the rig (`System/Captures/Rig/<device>`). The Recording page draws the graph
from it. A BYTE point spans the screen's vertical (0..255 is the graticule on
the 546xx), so the graph is the screen.

WHICH SCOPES: the model's library file declares both queries, a waveform data
query and a preamble query (`WAV…:DATA?`, `WAV…:PRE…?`), and a channel count;
nothing is listed here. `trace_devices` in config.ini: `<device>=off`.

The transfer settings (`:WAV:SOUR`, `:WAV:FORM`, `:WAV:POIN`) are the only
thing it sets. They choose what the next transfer sends, not what the scope
acquires or shows, and every transfer, a panel's included, sets its own.
"""

import base64
import json
import re

import os_topics

from capture_recorder import _setting, model_endpoints, split_answers, NAB_MAX_BACKOFF_S

TRACES = _setting('traces', 'true').strip().lower() not in ('0', 'false', 'no', 'off')
TRACE_EVERY_S = float(_setting('trace_every_s', '10'))
TRACE_POINTS = int(_setting('trace_points', '1000'))
TRACE_TIMEOUT_S = float(_setting('trace_timeout_s', '30'))
TRACE_OVERRIDES = {k.strip(): v.strip() for k, v in
                   (pair.split('=', 1) for pair in _setting('trace_devices', '').split(';') if '=' in pair)}

DATA = re.compile(r'^:?WAV(eform)?:DATA\?$', re.I)
PREAMBLE = re.compile(r'^:?WAV(eform)?:PRE(amble)?\?$', re.I)
PREAMBLE_FIELDS = ('format', 'type', 'points', 'count', 'x_increment', 'x_origin', 'x_reference',
                   'y_increment', 'y_origin', 'y_reference')


def _root(q):
    return q if q.startswith((':', '*')) else ':' + q


def trace_commands(api):
    """(data query, preamble query, channel count) a model's library file declares, or None."""
    endpoints = (api or {}).get('endpoints') if 'endpoints' in (api or {}) else api
    data = pre = None
    for verb in ('get', 'nab'):
        for ep in ((endpoints or {}).get(verb) or {}).values():
            q = str(ep.get('scpi') or '').strip()
            if ep.get('args'):
                continue
            if data is None and DATA.match(q):
                data = _root(q)
            if pre is None and PREAMBLE.match(q):
                pre = _root(q)
    return (data, pre) if data and pre else None


def _channels(library, device):
    """The model's channel count (its library file's `channels`), or 0."""
    import os
    parts = device.split('/')
    if len(parts) < 4 or library is None:
        return 0
    try:
        import os_roots
        folder = os_roots.families(library).get('families', {}).get(parts[1]) or f'INSTRUMENT.{parts[1]}'
    except Exception:  # noqa: BLE001
        folder = f'INSTRUMENT.{parts[1]}'
    try:
        with open(os.path.join(library, folder, parts[2], f'{parts[2]}.api.json'), encoding='utf-8') as fh:
            n = json.load(fh).get('channels')
        return int(n) if isinstance(n, (int, float, str)) and str(n).isdigit() else 0
    except (OSError, ValueError):
        return 0


def preamble(raw):
    """The ten preamble fields by name, numbers as numbers."""
    out = {}
    for name, text in zip(PREAMBLE_FIELDS, str(raw).strip().split(',')):
        try:
            v = float(text)
            out[name] = int(v) if v.is_integer() and name in ('format', 'type', 'points', 'count') else v
        except ValueError:
            out[name] = text.strip()
    return out


def trace_doc(source, pre, data):
    """The Trace/<source> leaf: the points and everything needed to redraw them."""
    points = list(data)
    xinc = float(pre.get('x_increment') or 0)
    xorg = float(pre.get('x_origin') or 0)
    xref = float(pre.get('x_reference') or 0)
    start = xorg + (0 - xref) * xinc
    return {'source': source, 'points': points,
            'start': start, 'stop': start + max(len(points) - 1, 0) * xinc, 'x_increment': xinc,
            'y_increment': pre.get('y_increment'), 'y_origin': pre.get('y_origin'),
            'y_reference': pre.get('y_reference'), 'preamble': pre}


class Tracer:
    """One scope at a time per device: which channels are shown, then per channel preamble + points."""

    def __init__(self, recorder, library=None, every=None, timeout=None, points=None, overrides=None):
        self.rec = recorder
        self.library = library
        self.every = TRACE_EVERY_S if every is None else every
        self.timeout = TRACE_TIMEOUT_S if timeout is None else timeout
        self.points = TRACE_POINTS if points is None else points
        self.overrides = TRACE_OVERRIDES if overrides is None else overrides
        self.devices = {}
        self.none = set()

    def consider(self, device, now):
        if device in self.devices or device in self.none:
            return
        if self.overrides.get(device, '').lower() in ('off', 'none') or not device.startswith('visa/'):
            self.none.add(device)
            return
        cmds = trace_commands(model_endpoints(self.library, device))
        n = _channels(self.library, device)
        if cmds is None or n <= 0:
            self.none.add(device)
            return
        self.devices[device] = {'data': cmds[0], 'pre': cmds[1], 'channels': n, 'steps': [], 'got': {},
                                'inflight': None, 'sent': None, 'next': now, 'pending': None,
                                'traces': 0, 'failures': 0, 'in_row': 0, 'last': None, 'why': None}

    # -- the clock
    def tick(self, now):
        with self.rec.lock:
            recording = list(self.rec.has_readings)
        for device in recording:
            self.consider(device, now)
        for device, s in self.devices.items():
            if s['inflight'] is not None and now - s['sent'] > self.timeout:
                self._failed(device, s, now, 'no reply')
            if s['inflight'] is None and now >= s['next']:
                show = ';'.join(f':CHAN{i}:DISP?' for i in range(1, s['channels'] + 1))
                s['steps'], s['got'] = [('shown', show)], {}
                self._send(device, s, now)

    def _send(self, device, s, now):
        if not s['steps'] or self.rec.publish is None:
            s['next'] = now + self.every
            return
        kind, command = s['steps'].pop(0)
        s['inflight'], s['sent'] = (kind, command), now
        self.rec.publish(f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write", command, False)

    # -- the answers
    def claims(self, device, payload):
        """True when this /Reply payload answers this device's trace exchange (it is then handled here)."""
        s = self.devices.get(device)
        if s is None or s['inflight'] is None:
            return False
        try:
            env = json.loads(payload)
        except (TypeError, ValueError):
            return False
        if not isinstance(env, dict) or str(env.get('command', '')).strip() != s['inflight'][1]:
            return False
        self._answered(device, s, env, self.rec.clock())
        return True

    def _answered(self, device, s, env, now):
        kind, _command = s['inflight']
        s['inflight'] = None
        if env.get('error'):
            return self._failed(device, s, now, env['error'])
        if kind == 'shown':
            shown = [i + 1 for i, v in enumerate(split_answers(env.get('raw', ''))) if v.strip() in ('1', 'ON', '+1')]
            for i in shown:
                src = f'CHAN{i}'
                s['steps'] += [(f'pre:{src}', f':WAV:SOUR {src};:WAV:FORM BYTE;:WAV:POIN {self.points};{s["pre"]}'),
                               (f'data:{src}', s['data'])]
        elif kind.startswith('pre:'):
            s['pending'] = (kind[4:], preamble(env.get('raw', '')))
        elif kind.startswith('data:'):
            block = env.get('block') or {}
            try:
                data = base64.b64decode(block.get('base64') or '')
            except ValueError:
                data = b''
            src = kind[5:]
            if data and s['pending'] and s['pending'][0] == src:
                s['got'][f'Trace/{src}'] = json.dumps(trace_doc(src, s['pending'][1], data), separators=(',', ':'))
            s['pending'] = None
        if s['steps']:
            return self._send(device, s, now)
        s['in_row'], s['why'] = 0, None
        self.rec.traced(device, s['got'], now)
        if s['got']:
            s['traces'] += 1
            s['last'] = now
        s['next'] = now + self.every

    def _failed(self, device, s, now, why):
        s['inflight'], s['steps'], s['pending'] = None, [], None
        s['failures'] += 1
        s['in_row'] += 1
        s['why'] = str(why)[:200]
        s['next'] = now + min(NAB_MAX_BACKOFF_S, self.every * 2 ** s['in_row'])

    def status(self):
        return {d: {'every_s': self.every if not s['in_row'] else min(NAB_MAX_BACKOFF_S, self.every * 2 ** s['in_row']),
                    'traces': s['traces'], 'failures': s['failures'], 'last': s['last'], 'why': s['why'],
                    'channels': s['channels']}
                for d, s in self.devices.items()}
