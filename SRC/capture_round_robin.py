# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_round_robin.py — ROUND ROBIN: a meter cycled through every measurement on its front panel.

The owner (2026-11-04): "the grab of the DMM should look at AC DC resistance all the
measurements on the front … then it should round robin them … and store the results
in multiple graphs … the DMM should always display over time." Ditto the LCR, and the
power supplies (a supply's MEAS:VOLT? / MEAS:CURR? only measure — its output is untouched).

THIS SWITCHES THE METER'S FUNCTION, ON PURPOSE. READ ALWAYS (capture_reader.py)
never asks a bare MEAS:…? because it would change the function the person set; the
round robin is the owner asking for exactly that, for the families in
`round_robin_families` (config.ini [captures]). A unit in the round robin shows each
function in turn on its own front panel.

WHAT IS CYCLED — the model's own library file says, not a list here: every get/nab
endpoint whose SCPI is a MEASure query. Its optional parameters (`<range>,<resolution>`)
are dropped — SCPI's MEAS? takes its defaults, autorange — and long and short spellings
of the same header are one measurement. On a 34401A: DC V, AC V, DC I, 2-wire and
4-wire Ω, frequency, period, continuity, diode.

THE GOLDEN RULE OF GPIB holds: one exchange in flight per unit across every asker
(Recorder.busy — NAB ALL, READ ALWAYS, the screen shooter and this wait for each
other); a measurement the unit refuses with an SCPI command error (-1xx, `is_loser`)
is a LOSER, kept in nab_known and never asked again; anything else (+550 'not
allowed in local', a silence) is the unit's state — +550 sends the model's own
go-remote command, a silence backs off.

WHAT IT WRITES — each answer as the rig leaf `Reading/RoundRobin/<FUNC>` =
{"value", "unit", "command"} and one `reads` row, so /api/os/captures/reads?leaf=…
is that function's series over time; /api/os/captures/graphs?device=… draws one
graph per function (osapi/routes_round_robin.py).
"""

import json
import re

import os_topics

from capture_recorder import READING, _setting, model_endpoints
from capture_reader import LOCAL, REMOTE_EVERY_S, is_loser, norm, remote_command

ROUND_ROBIN = _setting('round_robin', 'true').strip().lower() not in ('0', 'false', 'no', 'off')
FAMILIES = {f.strip() for f in _setting('round_robin_families', 'DMM, LCR, Power').split(',') if f.strip()}
EVERY_S = float(_setting('round_robin_every_s', '1'))
TIMEOUT_S = float(_setting('round_robin_timeout_s', '30'))
MAX_BACKOFF_S = float(_setting('round_robin_max_backoff_s', '300'))
LEAF = f'{READING}/RoundRobin'

# A measurement's unit when its endpoint declares none — the SCPI function's own
# (wire vocabulary, not a device list).
FUNCTION_UNITS = {'VOLT': 'V', 'CURR': 'A', 'RES': 'Ω', 'FRES': 'Ω', 'FREQ': 'Hz', 'PER': 's',
                  'CONT': 'Ω', 'DIOD': 'V', 'CAP': 'F', 'TEMP': '°C', 'POW': 'W'}


def short_form(q):
    """`MEASure:VOLTage:DC?` -> `:MEAS:VOLT:DC?` (SCPI's short form: the capitals)."""
    q = q.strip()
    body = ''.join(ch for ch in q.lstrip(':') if not ch.islower()).upper()
    return ':' + body


def measurements(endpoints):
    """[(function, query, unit)] — every MEASure query the model declares, once each."""
    out, seen = [], set()
    for verb in ('get', 'nab'):
        for _name, ep in sorted(((endpoints or {}).get(verb) or {}).items()):
            # Each MEASure part of a stack is a measurement of its own (a supply declares
            # its reads only as `MEAS:VOLT?;:MEAS:CURR?`); a part that needs a value
            # (`INST:NSEL <chan>`) is not one.
            for part in str(ep.get('scpi') or '').split(';'):
                q = part.strip()
                if not re.match(r'^:?MEAS', q, re.I):
                    continue
                q = re.sub(r'\s*<[^>]*>.*$', '', q).strip()  # optional parameters: SCPI's defaults
                if not q.endswith('?'):
                    continue
                short = short_form(q)
                if short in seen:
                    continue
                seen.add(short)
                func = short[len(':MEAS:'):-1] if short.startswith(':MEAS:') else 'ALL'
                parts = str(ep.get('scpi') or '').split(';')
                unit = ((ep.get('returns') or {}).get('unit') if len(parts) == 1 else None) \
                    or FUNCTION_UNITS.get(func.split(':')[0], '')
                out.append((func, short, unit))
    # The front panel's order: volts, amps, ohms, frequency, period, continuity, diode.
    order = list(FUNCTION_UNITS)
    rank = lambda f: order.index(f.split(':')[0]) if f.split(':')[0] in order else len(order)  # noqa: E731
    return sorted(out, key=lambda c: (rank(c[0]), 'AC' in c[0], c[0]))


def leaf_of(func):
    return f"{LEAF}/{func.replace(':', '_')}"


class RoundRobin:
    """One per recorder. `tick()` asks, `reply()` lands; one unit in flight at a time each."""

    def __init__(self, recorder, library=None, families=None, every=None, timeout=None):
        self.rec = recorder
        self.library = library
        self.families = FAMILIES if families is None else set(families)
        self.every = EVERY_S if every is None else every
        self.timeout = TIMEOUT_S if timeout is None else timeout
        self.devices = {}

    def wants(self, device):
        parts = device.split('/')
        return len(parts) >= 4 and parts[0] == 'visa' and parts[1] in self.families

    def losers(self, device):
        return {q for q, ok, _why in self.rec.query('SELECT command, ok, why FROM nab_known WHERE device=?',
                                                       (device,)) if not ok}

    def consider(self, device, now):
        if device in self.devices or not self.wants(device):
            return
        endpoints = model_endpoints(self.library, device)
        cycle = measurements(endpoints)
        lost = self.losers(device)
        self.devices[device] = {
            'cycle': [c for c in cycle if norm(c[1]) not in lost], 'i': 0, 'inflight': None, 'sent': None,
            'next': now, 'backoff': 0.0, 'remote': remote_command(endpoints), 'remote_at': 0.0,
            'rounds': 0, 'last': {}, 'why': None if cycle else 'its library file declares no MEASure query'}

    def tick(self, now):
        with self.rec.lock:
            seen = [d for d in self.rec.rigs if self.wants(d)]
        for device in seen:
            self.consider(device, now)
        for device, s in self.devices.items():
            if s['inflight'] is not None and now - s['sent'] > self.timeout:
                self._quiet(s, now, 'no answer')
            if s['inflight'] is None and s['cycle'] and now >= s['next'] and not self.rec.busy(device, self):
                self._send(device, s, now)

    def _write_topic(self, device):
        return f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write"

    def _send(self, device, s, now):
        if self.rec.publish is None:
            return
        s['i'] %= len(s['cycle'])
        s['inflight'], s['sent'] = s['cycle'][s['i']], now
        self.rec.publish(self._write_topic(device), s['inflight'][1], False)

    def reply(self, device, env, now):
        """True when this answer was the round robin's (it landed as a RoundRobin leaf)."""
        s = self.devices.get(device)
        if s is None or s['inflight'] is None or str(env.get('command', '')).strip() != s['inflight'][1]:
            return False
        func, q, unit = s['inflight']
        refused = env.get('instrument_errors')
        said = ' | '.join(map(str, refused)) if isinstance(refused, list) else ''
        if env.get('raw') is not None and not env.get('error'):
            self._land(device, s, func, q, unit, str(env['raw']).strip(), now)
        elif LOCAL.search(said or str(env.get('error') or '')) and s['remote'] \
                and now - s['remote_at'] > REMOTE_EVERY_S and self.rec.publish is not None:
            s['remote_at'] = now
            self.rec.publish(self._write_topic(device), s['remote'], False)
            s['inflight'], s['next'] = None, now + 1          # the same function again, once it is remote
        elif said and is_loser(said):
            with self.rec.lock:
                if self.rec.db is not None:
                    self.rec.db.execute('INSERT OR REPLACE INTO nab_known VALUES (?,?,?,?,?)',
                                        (device, norm(q), 0, ('refused: ' + said)[:200], now))
                    self.rec.db.commit()
            s['cycle'] = [c for c in s['cycle'] if c[1] != q]
            s['inflight'], s['next'], s['why'] = None, now + self.every, f'{q} lost: {said[:120]}'
        else:
            self._quiet(s, now, said or str(env.get('error') or 'no answer'))
        return True

    def _quiet(self, s, now, why):
        """The unit's state, not the command's fault: back off, doubling, and try the next one."""
        s['backoff'] = min(MAX_BACKOFF_S, max(self.every, s['backoff'] * 2 or self.every * 2))
        s['inflight'], s['next'], s['why'] = None, now + s['backoff'], why[:200]
        s['i'] += 1

    def _land(self, device, s, func, q, unit, raw, now):
        try:
            value = float(raw.split(',')[0].strip('"'))
        except ValueError:
            value = raw
        leaf = leaf_of(func)
        body = json.dumps({'value': value, 'unit': unit, 'command': q})
        rec = self.rec
        with rec.lock:
            rec.rigs.setdefault(device, {})[leaf] = body
            rec.has_readings.add(device)
            if rec.db is not None:
                rec.db.execute('INSERT INTO reads VALUES (?,?,?,?)', (now, device, leaf, body))
                if s['rounds'] == 0 and func not in s['last']:
                    rec.db.execute('INSERT OR IGNORE INTO nab_known VALUES (?,?,?,?,?)', (device, norm(q), 1, None, now))
            rec.counts['round_robin'] = rec.counts.get('round_robin', 0) + 1
            rec._write_rig(device, now)
            if rec.db is not None:
                rec.db.commit()
        s['last'][func] = value
        s['i'] += 1
        if s['i'] >= len(s['cycle']):
            s['i'], s['rounds'] = 0, s['rounds'] + 1
        s['inflight'], s['next'], s['backoff'], s['why'] = None, now + self.every, 0.0, None

    def status(self):
        return {'families': sorted(self.families), 'every_s': self.every, 'units': {
            d: {'cycle': [c[0] for c in s['cycle']], 'rounds': s['rounds'], 'last': s['last'], 'why': s['why']}
            for d, s in self.devices.items()}}
