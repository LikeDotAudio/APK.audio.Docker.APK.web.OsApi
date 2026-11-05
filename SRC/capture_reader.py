# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_reader.py — READ ALWAYS: every online instrument is asked what it measures, all the time.

The owner (2026-11-04): "all the PSU are online and still could have voltage on
the lines… they should always be asking volts and current… GRAB while active…
GRAB while idle… it could miss something." Four 34401As were on the bench and
two recorded nothing: nothing ever asked them, because the recorder only polled
a device that had already sent a reading.

WHAT IS ASKED — the model's own library file says, not a list here: every `nab`
endpoint that is verified (`unverified` false), takes no argument, is a query,
and DECLARES ITS FIELDS (`returns.fields`, one per answer). Those are the
hand-written readback stacks — a supply's `MEAS:VOLT?;:MEAS:CURR?` (V, A), a
meter's `FUNC?;:READ?`, a load's `MODE?;:MEAS:VOLT?;:MEAS:CURR?;:MEAS:POW?`.
A bare `MEAS:DIOD?` declares no fields and is never asked: on a DMM it would
switch the function the person set. Settings stay the Nabber's (NAB ALL / GRAB).

WHEN — always, on two cadences: a round whose answers changed is ACTIVE and the
next comes `read_active_every_s` later; a round that read the same is IDLE and
the next comes `read_idle_every_s` later. Never stopped. A unit that does not
answer backs off, doubling, to `nab_max_backoff_s` — unreachable is dead, and is
asked again later in case it came back.

WHAT IT WRITES — each field as a rig leaf `Reading/<endpoint>/<field>` =
{"value", "unit"}, one `reads` row per answer, the rig written at that moment.
One exchange in flight per device; answers matched by the command echoed on /Reply.
"""

import json

import os_topics

from capture_recorder import READING, _setting, model_endpoints, split_answers, NAB_MAX_BACKOFF_S

READ_ALL = _setting('read_all', 'true').strip().lower() not in ('0', 'false', 'no', 'off')
READ_ACTIVE_EVERY_S = float(_setting('read_active_every_s', '5'))
READ_IDLE_EVERY_S = float(_setting('read_idle_every_s', '30'))
READ_TIMEOUT_S = float(_setting('read_timeout_s', '30'))


def reading_commands(endpoints):
    """[(endpoint name, query, [(field, unit)])] — the readback stacks a model declares."""
    out, seen = [], set()
    for name, ep in ((endpoints or {}).get('nab') or {}).items():
        q = str(ep.get('scpi_fast') or ep.get('scpi') or '').strip()
        fields = (ep.get('returns') or {}).get('fields') or []
        if not q.endswith('?') or '<' in q or ep.get('args') or ep.get('unverified') is not False:
            continue
        if not fields or not all(isinstance(f, dict) and f.get('name') for f in fields):
            continue
        parts = [p.strip() for p in q.split(';')]
        if not all(p.endswith('?') for p in parts):
            continue                      # a stack that SETS something (`:MEAS:SOUR FUNC;…`) changes the unit
        if len(fields) != len(parts):
            continue                      # one field per query, or the answer cannot be named
        if q.upper() in seen:
            continue
        seen.add(q.upper())
        out.append((name, q, [(str(f['name']), str(f.get('unit') or '')) for f in fields]))
    # One exchange per thing measured: a stack whose queries a larger one already asks is dropped
    # (a supply's MEAS:VOLT?;MEAS:CURR? is inside its module_settings).
    norm = lambda q: {p.strip().lstrip(':').upper() for p in q.split(';')}  # noqa: E731
    return [c for c in out if not any(o is not c and norm(c[1]) < norm(o[1]) for o in out)]


def split(name, q, fields):
    """A stack as its single queries, each from the root, each landing on its own field's leaf."""
    parts = [p.strip() for p in q.split(';')]
    return [(name, p if p.startswith(('*', ':')) else ':' + p, [f]) for p, f in zip(parts, fields)]


def is_unit(device):
    """A VISA unit (`visa/<Family>/<Model>/<Dev…>`), not a model-level or family-level key."""
    parts = device.split('/')
    return len(parts) >= 4 and parts[0] == 'visa'


class Reader:
    """Asks every online VISA unit its readings, round after round (see the module docstring)."""

    def __init__(self, recorder, library=None, active=None, idle=None, timeout=None):
        self.rec = recorder
        self.library = library
        self.active = READ_ACTIVE_EVERY_S if active is None else active
        self.idle = READ_IDLE_EVERY_S if idle is None else idle
        self.timeout = READ_TIMEOUT_S if timeout is None else timeout
        self.devices = {}
        self.none = set()

    def consider(self, device, now):
        if device in self.devices or device in self.none or not is_unit(device):
            return
        commands = reading_commands(model_endpoints(self.library, device))
        if not commands:
            self.none.add(device)
            return
        self.devices[device] = {'commands': commands, 'queue': [], 'inflight': None, 'sent': None,
                                'next': now, 'last': {}, 'changed': False, 'rounds': 0, 'reads': 0,
                                'failures': 0, 'in_row': 0, 'when': None, 'why': None, 'mode': 'active', 'split': 0}

    def tick(self, now):
        with self.rec.lock:
            seen = [d for d in self.rec.rigs if is_unit(d)]
        for device in seen:
            self.consider(device, now)
        for device, s in self.devices.items():
            if s['inflight'] is not None and now - s['sent'] > self.timeout:
                self._failed(device, s, now, 'no reply')
            if s['inflight'] is None and now >= s['next']:
                if not s['queue']:
                    s['queue'] = list(s['commands'])
                    s['changed'] = False
                self._send(device, s, now)

    def _send(self, device, s, now):
        if self.rec.publish is None:
            s['next'] = now + self.idle
            return
        s['inflight'], s['sent'] = s['queue'].pop(0), now
        self.rec.publish(f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write", s['inflight'][1], False)

    def reply(self, device, env, now):
        """True when this /Reply answers this device's reading (it is then a Reading, not a Reply leaf)."""
        s = self.devices.get(device)
        if s is None or s['inflight'] is None or str(env.get('command', '')).strip() != s['inflight'][1]:
            return False
        name, q, fields = s['inflight']
        raw, error = env.get('raw'), env.get('error')
        answers = split_answers(raw) if raw is not None and not error else None
        if answers is not None and 0 < len(answers) < len(fields) and len(fields) > 1:
            # Answered SHORT: this unit (a 34401A on RS-232 behind a slow READ?) hands back
            # the stack before its last answers arrive. Ask its queries one at a time from now on.
            s['commands'] = [c for c in s['commands'] if c[1] != q] + split(name, q, fields)
            s['split'] += 1
            s['inflight'], s['queue'], s['why'] = None, [], f'answered {len(answers)} of {len(fields)}: asked alone now'
            s['next'] = now
            return True
        if answers is None or len(answers) != len(fields):
            why = str(error or (f'{len(answers)} answers to {len(fields)} fields' if answers is not None else 'no answer'))
            self._failed(device, s, now, why[:200])
            return True
        s['inflight'] = None
        s['in_row'], s['why'], s['when'] = 0, None, now
        values = [a.strip().strip('"') for a in answers]
        if s['last'].get(q) != values:
            s['changed'] = True
        s['last'][q] = values
        leaves = {f'{READING}/{name}/{field}': json.dumps({'value': v, 'unit': unit, 'command': q})
                  for (field, unit), v in zip(fields, values)}
        self._land(device, leaves, q, now)
        s['reads'] += 1
        if s['queue']:
            self._send(device, s, now)     # the rest of this round, straight away
            return True
        s['rounds'] += 1
        s['mode'] = 'active' if s['changed'] else 'idle'
        s['next'] = now + (self.active if s['changed'] else self.idle)
        return True

    def _failed(self, device, s, now, why):
        s['inflight'], s['queue'] = None, []
        s['failures'] += 1
        s['in_row'] += 1
        s['why'] = why
        s['mode'] = 'backing off'
        s['next'] = now + min(NAB_MAX_BACKOFF_S, self.active * 2 ** s['in_row'])

    def _land(self, device, leaves, command, now):
        rec = self.rec
        with rec.lock:
            rig = rec.rigs.setdefault(device, {})
            rig.update(leaves)
            rec.has_readings.add(device)
            if rec.db is not None:
                rec.db.execute('INSERT INTO reads VALUES (?,?,?,?)',
                               (now, device, 'Read', json.dumps({'command': command, 'leaves': leaves})))
                rec.counts['reads'] += 1
            rec._write_rig(device, now)
            rec.dirty.discard(device)
            if rec.db is not None:
                rec.db.commit()

    def status(self):
        return {d: {'commands': [c[1] for c in s['commands']], 'mode': s['mode'],
                    'every_s': self.active if s['mode'] == 'active' else self.idle if s['mode'] == 'idle'
                    else min(NAB_MAX_BACKOFF_S, self.active * 2 ** s['in_row']),
                    'rounds': s['rounds'], 'reads': s['reads'], 'failures': s['failures'],
                    'last': s['when'], 'why': s['why']}
                for d, s in self.devices.items()}
