# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_reader.py — READ ALWAYS: every online instrument is asked what it measures, all the time.

The owner (2026-11-04): "all the PSU are online and still could have voltage on
the lines… they should always be asking volts and current… GRAB while active…
GRAB while idle… it could miss something." Four 34401As were on the bench and
two recorded nothing: nothing ever asked them, because the recorder only polled
a device that had already sent a reading.

WHAT IS ASKED — the model's own library file says, not a list here: every `nab`
endpoint that takes no argument, is not retired, is queries only, and DECLARES
ITS FIELDS (`returns.fields`, one per answer) — `unverified` ones too, because the
bench verifies each query alone before any stack is asked (ONLY QUALIFIED, below). Those are the
hand-written readback stacks — a supply's `MEAS:VOLT?;:MEAS:CURR?` (V, A), a
meter's `FUNC?;:READ?`, a load's `MODE?;:MEAS:VOLT?;:MEAS:CURR?;:MEAS:POW?`.
A bare `MEAS:DIOD?` declares no fields and is never asked: on a DMM it would
switch the function the person set. Settings stay the Nabber's (NAB ALL / GRAB).

ONLY QUALIFIED (owner, 2026-11-04 — "this is beeping like nuts… once qualified we
need to include it"): nothing is stacked blind. Each query of a stack is first
asked ALONE, once per MODEL (one unit of a model learns at a time, one lesson a
second), and its outcome kept in `nab_known` beside NAB ALL's — a WINNER (it
answered) or a LOSER (the instrument refused, -113 …) — so
/api/os/captures/qualified shows both. A query won on any unit of the model is
qualified for all of them. Only then is the stack asked; a stack with a loser in
it asks its winners one at a time, and a loser is never asked again. A silence
rules nothing out (unreachable is not a refusal): backed off, asked later.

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
import re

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
        # `unverified` is not a bar: the bench verifies — each query is qualified alone first (below)
        if not q.endswith('?') or '<' in q or ep.get('args') or ep.get('retired'):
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


def norm(query):
    """A query as nab_known keeps it: no spaces, upper-case, from the root (`:MEAS:VOLT?`, `*IDN?`)."""
    q = ''.join(str(query).split()).upper()
    return q if q.startswith(('*', ':')) else ':' + q


# A LOSER is a query the unit does not know: an SCPI COMMAND error (-100…-199, e.g.
# -113 "Undefined header"), or NAB ALL's own "no answer, three times while it answers
# others". Anything else the instrument says is about its STATE, not the query —
# +550 "Command not allowed in local" (a 34401A on RS-232 before SYST:REM), -2xx
# execution, -4xx query errors — and rules nothing out: backed off, asked again.
LOSER = re.compile(r'(?<![\d+])-1\d\d\b|no answer, three times')


def is_loser(why):
    return bool(LOSER.search(str(why or '')))


# A unit that answers it is in LOCAL — a 34401A on RS-232 measures nothing until told
# SYST:REM. Owner (2026-11-04): put them in REMOTE. The command is the model's own
# `do` endpoint that goes remote (its library file), never one written here.
LOCAL = re.compile(r'\+550\b|not allowed in local', re.I)
REMOTE_EVERY_S = 60.0                    # at most once a minute per unit: someone pressing Local wins for a while


def remote_command(endpoints):
    """The model's own go-remote command (`SYST:REM` on a 34401A), or None."""
    for ep in ((endpoints or {}).get('do') or {}).values():
        q = norm(ep.get('scpi_fast') or ep.get('scpi') or '')
        if q in (':SYST:REM', ':SYSTEM:REMOTE') and not ep.get('args'):
            return q
    return None


def model_of(device):
    """`visa/<Family>/<Model>` — the units of one model share what they qualified."""
    return '/'.join(device.split('/')[:3])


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
        self.learning = {}               # model -> the one unit learning for it right now

    # -- what is qualified: the bench's own evidence, the table NAB ALL keeps (nab_known)
    def verdicts(self, device):
        """{query: True (won on any unit of this model) | False (refused, won on none)}."""
        out = {}
        for q, ok, why in self.rec.query('SELECT command, ok, why FROM nab_known WHERE device LIKE ?',
                                         (model_of(device) + '/%',)):
            q = norm(q)
            if ok:
                out[q] = True
            elif is_loser(why) and out.get(q) is not True:
                out[q] = False
        return out

    def _plan(self, device, s, now):
        """The next round: one unqualified query ALONE (learning, once per model), else the
        qualified stacks — a stack with a loser in it asks its winners one at a time."""
        v = self.verdicts(device)
        model = model_of(device)
        unknown = [p for c in s['commands'] for p in split(*c) if norm(p[1]) not in v]
        if unknown:
            holder = self.learning.get(model)
            if holder not in (None, device) and self.devices.get(holder, {}).get('inflight'):
                return []                    # another unit of this model is learning it right now
            self.learning[model] = device
            return [(unknown[0][0], unknown[0][1], None)]
        self.learning.pop(model, None)
        queue = []
        for c in s['commands']:
            singles = split(*c)
            good = [x for x in singles if v.get(norm(x[1]))]
            if len(good) == len(singles):
                queue.append(c)
            else:
                queue.extend(good)           # the losers are never asked again
        return queue

    def consider(self, device, now):
        if device in self.devices or device in self.none or not is_unit(device):
            return
        endpoints = model_endpoints(self.library, device)
        commands = reading_commands(endpoints)
        if not commands:
            self.none.add(device)
            return
        self.devices[device] = {'commands': commands, 'queue': [], 'inflight': None, 'sent': None,
                                'next': now, 'last': {}, 'changed': False, 'rounds': 0, 'reads': 0,
                                'failures': 0, 'in_row': 0, 'when': None, 'why': None, 'mode': 'active', 'split': 0,
                                'learned': 0, 'remote': remote_command(endpoints), 'remote_at': None}

    def tick(self, now):
        with self.rec.lock:
            seen = [d for d in self.rec.rigs if is_unit(d)]
        for device in seen:
            self.consider(device, now)
        for device, s in self.devices.items():
            if s['inflight'] is not None and s['inflight'][2] == 'remote' and now - s['sent'] > 5:
                s['inflight'], s['next'] = None, now           # a command, not a query: no answer is due
            if s['inflight'] is not None and now - s['sent'] > self.timeout:
                self._failed(device, s, now, 'no reply')
            if s['inflight'] is None and now >= s['next']:
                if not s['queue']:
                    s['queue'] = self._plan(device, s, now)
                    s['changed'] = False
                if not s['queue']:
                    s['next'] = now + 1          # waiting on another unit's lesson
                    continue
                self._send(device, s, now)

    def _send(self, device, s, now):
        if self.rec.publish is None:
            s['next'] = now + self.idle
            return
        if self.rec.busy(device, self):
            s['next'] = now + 1               # one exchange per unit: after the one in flight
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
        if fields == 'remote':
            s['inflight'], s['next'] = None, now               # remote now: ask again straight away
            return True
        if self._in_local(device, s, env, now):
            return True
        if fields is None:
            return self._lesson(device, s, q, env, now)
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

    def _in_local(self, device, s, env, now):
        """The unit said it is in LOCAL: send its own go-remote command (once a minute at most)."""
        said = ' | '.join(map(str, env.get('instrument_errors') or [])) + ' ' + str(env.get('error') or '')
        if not LOCAL.search(said) or not s['remote'] or self.rec.publish is None:
            return False
        if s['remote_at'] is not None and now - s['remote_at'] < REMOTE_EVERY_S:
            return False                 # it was put in remote a moment ago and went back: back off
        s['queue'] = [s['inflight']] + s['queue']               # the one it refused, asked again after
        s['inflight'], s['sent'], s['remote_at'] = ('remote', s['remote'], 'remote'), now, now
        s['why'] = 'was in LOCAL: sent ' + s['remote']
        self.rec.publish(f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write", s['remote'], False)
        return True

    def _lesson(self, device, s, q, env, now):
        """One query asked alone: a WINNER (it answered) or a LOSER (the instrument said why),
        kept in nab_known so /api/os/captures/qualified shows it and it is never asked blind again.
        A silence rules nothing out: backed off, asked again later."""
        refused = env.get('instrument_errors')
        if env.get('raw') is not None and not env.get('error'):
            ok, why = True, None
        elif isinstance(refused, list) and refused and is_loser(' | '.join(map(str, refused))):
            ok, why = False, ('refused: ' + ' | '.join(map(str, refused)))[:200]
        elif isinstance(refused, list) and refused:
            self._failed(device, s, now, ('not now: ' + ' | '.join(map(str, refused)))[:200])
            return True
        else:
            self._failed(device, s, now, str(env.get('error') or 'no answer')[:200])
            return True
        with self.rec.lock:
            if self.rec.db is not None:
                self.rec.db.execute('INSERT OR REPLACE INTO nab_known VALUES (?,?,?,?,?)', (device, norm(q), int(ok), why, now))
                self.rec.db.commit()
        s['inflight'], s['in_row'], s['learned'] = None, 0, s['learned'] + 1
        s['why'] = None if ok else f'{q} lost: {why}'
        s['mode'] = 'learning'
        s['next'] = now + 1                  # one lesson a second: a loser beeps once, not in a burst
        return True

    def _failed(self, device, s, now, why):
        s['inflight'], s['queue'] = None, []
        s['failures'] += 1
        s['in_row'] += 1
        s['why'] = why
        s['mode'] = 'backing off'
        s['next'] = now + min(NAB_MAX_BACKOFF_S, self.active * 2 ** s['in_row'])
        if why.startswith('bounced'):
            # The plugin says nothing is connected (a simulated unit, a port gone):
            # unreachable is dead — the longest wait at once, asked again after it.
            s['next'] = now + NAB_MAX_BACKOFF_S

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
                    'rounds': s['rounds'], 'reads': s['reads'], 'failures': s['failures'], 'learned': s['learned'],
                    'last': s['when'], 'why': s['why']}
                for d, s in self.devices.items()}
