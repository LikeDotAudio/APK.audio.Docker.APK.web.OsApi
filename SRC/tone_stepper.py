# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🎚 The tone stepper and the catch-up — the generator sets the tone, everything else catches up.

The owner's idea (2026-11-04): a generator is a slow changer; step it at random,
faster than anyone would by hand, and let every other recording device catch up
on a widening ladder after each place it lands — so the record shows how each
one settles on a new tone.

THE STEPPER (writes; ARMED ONLY). `start(device, fmin, fmax)` arms it for one
VISA generator; nothing is armed after a restart. Each step picks a frequency at
random, evenly spread across octaves (log-uniform) between `fmin` and `fmax`,
and sends it with the model's own `set` command named by `step_set`
(`Set_Frequency` -> `FREQuency <freq>`). It changes the frequency only: it never
turns the output on, and never touches amplitude, offset or shape. The LANDING
is the agent's `done` for that write. An error, or no answer within
`step_timeout_s`, disarms it and says why.

Every landing is announced on the declared `capture` family, retained:
`System/Captures/Landing/<generator>` = {device, freq_hz, at, step, by}, and every
catch-up — an answer, or why there was none — fills
`System/Captures/CatchUp/<device>` = {device, generator, landing, freq_hz, rung_s,
command, asked, answered, value, error}. Both slots are the SDK's
(contracts capture-rule.ts): checked before they are published.

THE CATCH-UP (reads; always on). Hears every landing — the stepper's, or any
other announcing one — and at each rung of `ladder_s` after it (0.1, 0.3, 1,
3, 10 s) asks every device that is recording data (the recorder's own list),
except the one that landed, for a fresh reading: its model's first no-argument
query matching `catch_up_read` (a meter's `:READ?`), or the query named for it
in `catch_up_devices`. One question in flight per device; a rung that finds it
still busy is skipped and counted, never queued. A device with no such query
is left alone (a scope's ready-made measures set a source first, so a scope
needs its query named).

The answers reach the recorder like every other read. Here they are also kept
against their landing — `landings` and `catch_ups` in `stepper.sqlite` beside
the captures database — and read by GET /api/os/stepper
(osapi/routes_stepper.py). Tunables in config.ini [stepper];
APKOS_STEPPER_<KEY> wins.
"""

import configparser
import json
import math
import os
import random
import re
import sqlite3
import threading
import time

import bus
import os_topics

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_STEPPER_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('stepper', key, fallback=fallback)


def _ladder(text):
    out = []
    for part in str(text).replace(',', ' ').split():
        try:
            v = float(part)
        except ValueError:
            continue
        if v >= 0:
            out.append(v)
    return sorted(out) or [0.1, 0.3, 1.0, 3.0, 10.0]


LADDER_S = _ladder(_setting('ladder_s', '0.1 0.3 1 3 10'))
FMIN_HZ = float(_setting('fmin_hz', '20'))
FMAX_HZ = float(_setting('fmax_hz', '20000'))
STEP_GAP_S = float(_setting('step_gap_s', '1'))
STEP_TIMEOUT_S = float(_setting('step_timeout_s', '10'))
STEP_SET = _setting('step_set', 'Set_Frequency').strip()
CATCH_UP_TIMEOUT_S = float(_setting('catch_up_timeout_s', '10'))
# A catch-up the recorder's gate cannot send within this is dropped, never sent late
# (the unit was busy with another asker: the reading would no longer be "after the landing").
CATCH_UP_TTL_S = float(_setting('catch_up_ttl_s', '1'))
CATCH_UP_READ = re.compile(_setting('catch_up_read', r'^:?READ\?$'), re.I)
CATCH_UP_DEVICES = {k.strip(): v.strip() for k, v in
                    (p.split('=', 1) for p in _setting('catch_up_devices', '').split(';') if '=' in p)}
KEEP_DAYS = float(_setting('keep_days', '7'))
FILE_NAME = 'stepper.sqlite'

DEVICE_ROOT = f'{os_topics.PROTOCOLS_ROOT}/visa/Device/'


def _write_to(device, command, by, ttl_s):
    import capture_store
    return capture_store.write_to(device, command, by, ttl_s)


def device_topic(device, leaf):
    """`visa/Generator/33210A/DevX` + `Write` -> `…/System/Protocols/visa/Device/Generator/33210A/DevX/Write`."""
    return DEVICE_ROOT + device.split('/', 1)[1] + '/' + leaf


def device_of(topic):
    """The device key a `…/visa/Device/<F>/<M>/<D>/<leaf>` topic belongs to, else ''."""
    if not topic.startswith(DEVICE_ROOT):
        return ''
    parts = topic[len(DEVICE_ROOT):].split('/')
    return 'visa/' + '/'.join(parts[:3]) if len(parts) >= 4 else ''


def log_uniform(fmin, fmax, rnd=random.random):
    """A frequency spread evenly across octaves between fmin and fmax, rounded to 4 significant figures."""
    lo, hi = math.log10(fmin), math.log10(fmax)
    f = 10 ** (lo + (hi - lo) * rnd())
    return float(f'{f:.4g}')


def fill(template, value):
    """`FREQuency <freq>` + 1234.0 -> `FREQuency 1234` (the one argument a `set` takes)."""
    return re.sub(r'<[^>]+>', f'{value:g}', template, count=1)


def _endpoints(library, device):
    try:
        import capture_store
        return capture_store.model_endpoints(library, device)
    except Exception:  # noqa: BLE001 — no library: no commands
        return {}


def step_command(endpoints, name=None):
    """The `set` template that sets a frequency, by name from the model's library file, else ''."""
    ep = (endpoints.get('set') or {}).get(name or STEP_SET) or {}
    scpi = str(ep.get('scpiFast') or ep.get('scpi_fast') or ep.get('scpi') or '').strip()
    return scpi if scpi.count('<') == 1 else ''


def catch_up_query(endpoints, device='', overrides=None, rule=None):
    """The fresh-reading query a device is asked at each rung, else ''."""
    overrides = CATCH_UP_DEVICES if overrides is None else overrides
    if overrides.get(device):
        return '' if overrides[device].lower() in ('off', 'none') else overrides[device]
    rule = CATCH_UP_READ if rule is None else rule
    for verb in ('get', 'nab'):
        for _name, ep in (endpoints.get(verb) or {}).items():
            q = str(ep.get('scpiFast') or ep.get('scpi_fast') or ep.get('scpi') or '').strip()
            if q.endswith('?') and '<' not in q and ';' not in q and not ep.get('args') and rule.search(q):
                return q
    return ''


class Store:
    """landings + catch_ups, one SQLite file beside the captures database."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = None

    def open(self):
        if self.path != ':memory:':
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS landings (id INTEGER PRIMARY KEY, device TEXT, freq_hz REAL,
                at REAL, step INTEGER, by TEXT);
            CREATE TABLE IF NOT EXISTS catch_ups (landing INTEGER, device TEXT, rung_s REAL, command TEXT,
                asked REAL, answered REAL, value TEXT, error TEXT);
            CREATE INDEX IF NOT EXISTS catch_ups_landing ON catch_ups(landing);
            CREATE INDEX IF NOT EXISTS landings_at ON landings(at);''')
        return self

    def run(self, sql, args=()):
        with self.lock:
            if self.db is None:
                return None
            return self.db.execute(sql, args)

    def rows(self, sql, args=()):
        with self.lock:
            return [] if self.db is None else self.db.execute(sql, args).fetchall()


class Stepper:
    """Sets the tone (armed only) and lets everything else catch up. `on_message` + `tick` are the behaviour."""

    def __init__(self, store=None, publish=None, recording=None, library=None, clock=time.time,
                 ladder=None, rnd=random.random, write_to=None):
        self.store = store
        self.publish = publish                 # (topic, payload, retain) -> None
        self.recording = recording or (lambda: [])
        self.library = library
        self.clock = clock
        self.ladder = list(ladder or LADDER_S)
        self.rnd = rnd
        self.lock = threading.RLock()
        self.armed = None                      # {device, fmin, fmax, template, step, inflight, sent, next, why}
        self.why = None
        self.landings = []                     # [{id, device, freq_hz, at, rungs: [s…]}] still climbing
        self.busy = {}                         # device -> {command, sent, landing, rung}
        self.skipped = 0
        self.asked = 0
        self.answered = 0
        self.queries = {}                      # device -> query ('' = none)
        self.write_to = write_to or _write_to  # (device, command, by, ttl_s) -> (topic, payload)

    # -- arming
    def start(self, device, fmin=None, fmax=None):
        """Arm for one generator. (state, None) or (None, why)."""
        device = str(device or '').strip()
        if not device.startswith('visa/') or len(device.split('/')) != 4:
            return None, 'device must be a VISA device key, visa/<Family>/<Model>/<Dev…>'
        try:
            fmin = float(FMIN_HZ if fmin in (None, '') else fmin)
            fmax = float(FMAX_HZ if fmax in (None, '') else fmax)
        except (TypeError, ValueError):
            return None, 'fmin and fmax must be numbers (Hz)'
        if not (0 < fmin < fmax):
            return None, 'need 0 < fmin < fmax'
        template = step_command(_endpoints(self.library, device))
        if not template:
            return None, f'{device}: its library file has no `set` {STEP_SET} with one argument'
        if self.publish is None:
            return None, 'no bus'
        with self.lock:
            self.armed = {'device': device, 'fmin': fmin, 'fmax': fmax, 'template': template, 'step': 0,
                          'inflight': None, 'sent': None, 'next': self.clock(), 'freq_hz': None}
            self.why = None
        return self.status(), None

    def stop(self, why='stopped'):
        with self.lock:
            self.armed = None
            self.why = why
        return self.status()

    # -- the clock
    def tick(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            a = self.armed
            if a is not None:
                if a['inflight'] is not None and now - a['sent'] > STEP_TIMEOUT_S:
                    self.armed, self.why = None, f'no answer from {a["device"]} to {a["inflight"]} — disarmed'
                elif a['inflight'] is None and now >= a['next']:
                    a['freq_hz'] = log_uniform(a['fmin'], a['fmax'], self.rnd)
                    a['inflight'] = fill(a['template'], a['freq_hz'])
                    a['sent'] = now
                    self._write(a['device'], a['inflight'], STEP_TIMEOUT_S)
            for dev, b in list(self.busy.items()):
                if now - b['sent'] > CATCH_UP_TIMEOUT_S:
                    self._answer(dev, b, now, None, 'no answer')
            for landing in list(self.landings):
                while landing['rungs'] and now >= landing['at'] + landing['rungs'][0]:
                    self._rung(landing, landing['rungs'].pop(0), now)
                if not landing['rungs']:
                    self.landings.remove(landing)

    def _rung(self, landing, rung, now):
        for dev in self.recording():
            if dev == landing['device']:
                continue
            if dev not in self.queries:
                self.queries[dev] = catch_up_query(_endpoints(self.library, dev), dev)
            q = self.queries[dev]
            if not q:
                continue
            if dev in self.busy:
                self.skipped += 1
                continue
            self.busy[dev] = {'command': q, 'sent': now, 'landing': landing['id'], 'rung': rung,
                              'generator': landing['device'], 'freq_hz': landing.get('freq_hz')}
            self.asked += 1
            self._write(dev, q, CATCH_UP_TTL_S)

    def _write(self, dev, command, ttl_s):
        """A write to a unit — through the recorder agent's one-exchange-per-unit gate (ROAD-3553)."""
        topic, payload = self.write_to(dev, command, 'tone-stepper', ttl_s)
        self.publish(topic, payload, False)

    def _answer(self, dev, b, now, value, error):
        self.busy.pop(dev, None)
        if value is not None and not error:
            self.answered += 1
        doc = {'device': dev, 'generator': b.get('generator') or '', 'landing': b['landing'],
               'freq_hz': b.get('freq_hz'), 'rung_s': b['rung'], 'command': b['command'], 'asked': b['sent'],
               'answered': now if value is not None else None,
               'value': None if value is None else str(value)[:2000],
               'error': None if error is None else str(error)}
        if self.store:
            self.store.run('INSERT INTO catch_ups VALUES (?,?,?,?,?,?,?,?)',
                           (doc['landing'], dev, doc['rung_s'], doc['command'], doc['asked'],
                            doc['answered'], doc['value'], error))
        self._fill('CatchUp', doc)

    def _fill(self, kind, doc):
        """Fill `Captures/<kind>/<device>`, retained, held to the SDK's slot rule (capture_rule)."""
        if self.publish is None:
            return
        try:
            from apkaudio_contracts import capture_rule
            capture_rule.publish_slot(self.publish, kind, doc)
        except Exception as err:  # noqa: BLE001 — the store above keeps it; the bus copy is said in status
            self.why = self.why or f'{kind} slot not filled: {err}'

    # -- the bus
    def on_message(self, topic, payload, now=None):
        now = self.clock() if now is None else now
        text = payload.decode('utf-8', 'replace') if isinstance(payload, (bytes, bytearray)) else str(payload)
        if '/Captures/Landing/' in topic:
            return self._heard_landing(text, now)
        if not topic.endswith('/Reply'):
            return
        dev = device_of(topic)
        try:
            env = json.loads(text)
        except ValueError:
            return
        if not isinstance(env, dict):
            return
        command = str(env.get('command', '')).strip()
        with self.lock:
            a = self.armed
            if a is not None and dev == a['device'] and a['inflight'] and command == a['inflight']:
                if env.get('error'):
                    self.armed, self.why = None, f'{a["device"]} refused {command}: {env.get("error")} — disarmed'
                    return
                a['inflight'] = None
                a['step'] += 1
                a['next'] = now + (self.ladder[-1] if self.ladder else 0) + STEP_GAP_S
                self._land(a['device'], a['freq_hz'], now, a['step'], 'stepper')
                return
            b = self.busy.get(dev)
            if b and command == b['command']:
                raw = env.get('raw')
                if raw is None and 'block' in env:
                    raw = '(block)'
                self._answer(dev, b, now, raw, env.get('error'))

    def _land(self, device, freq, at, step, by):
        body = {'device': device, 'freq_hz': freq, 'at': at, 'step': step, 'by': by}
        self._fill('Landing', body)          # the catch-up below runs whether or not the bus took it
        self._remember(body, at)

    def _heard_landing(self, text, now):
        """A landing someone else announced (the stepper's own echo is already climbing)."""
        try:
            body = json.loads(text)
        except ValueError:
            return
        if not isinstance(body, dict) or body.get('by') == 'stepper' or not body.get('device'):
            return
        at = float(body.get('at') or now)
        if now - at > (self.ladder[-1] if self.ladder else 0):
            return                             # a retained landing from before: nothing to catch up on
        with self.lock:
            self._remember(body, at)

    def _remember(self, body, at):
        row = self.store.run('INSERT INTO landings (device, freq_hz, at, step, by) VALUES (?,?,?,?,?)',
                             (body['device'], body.get('freq_hz'), at, body.get('step'), body.get('by'))) \
            if self.store else None
        lid = row.lastrowid if row is not None else len(self.landings) + 1
        self.landings.append({'id': lid, 'device': body['device'], 'freq_hz': body.get('freq_hz'),
                              'at': at, 'rungs': list(self.ladder)})

    # -- reading
    def status(self):
        with self.lock:
            a = self.armed
            return {'armed': None if a is None else {k: a[k] for k in ('device', 'fmin', 'fmax', 'template',
                                                                        'step', 'freq_hz')},
                    'why': self.why, 'ladder_s': self.ladder, 'step_gap_s': STEP_GAP_S,
                    'catch_up': {'asked': self.asked, 'answered': self.answered, 'skipped_busy': self.skipped,
                                 'busy': sorted(self.busy), 'climbing': len(self.landings),
                                 'queries': {d: q for d, q in sorted(self.queries.items())}}}

    def history(self, limit=20, device=''):
        """The latest landings, newest first, each with its catch-ups by rung."""
        if not self.store:
            return []
        args = (device, int(limit)) if device else (int(limit),)
        rows = self.store.rows('SELECT id, device, freq_hz, at, step, by FROM landings '
                               + ('WHERE device=? ' if device else '') + 'ORDER BY at DESC LIMIT ?', args)
        out = []
        for lid, dev, f, at, step, by in rows:
            ups = self.store.rows('SELECT device, rung_s, command, asked, answered, value, error FROM catch_ups '
                                  'WHERE landing=? ORDER BY rung_s, device', (lid,))
            out.append({'id': lid, 'device': dev, 'freq_hz': f, 'at': at, 'step': step, 'by': by,
                        'catch_ups': [{'device': d, 'rung_s': r, 'command': c, 'asked': a,
                                       'answered': w, 'value': v, 'error': e} for d, r, c, a, w, v, e in ups]})
        return out

    def prune(self, now=None):
        now = self.clock() if now is None else now
        cut = now - KEEP_DAYS * 86400
        if self.store:
            self.store.run('DELETE FROM catch_ups WHERE landing IN (SELECT id FROM landings WHERE at < ?)', (cut,))
            self.store.run('DELETE FROM landings WHERE at < ?', (cut,))


STEPPER = None


def start():
    """Open the store, subscribe, and tick. Never raises; returns a one-line note."""
    global STEPPER
    try:
        import capture_store
        rec = capture_store.STORE                  # the recorder agent's file (ROAD-3532), read
        folder = os.path.dirname(rec.database) if rec.database != ':memory:' else _HERE
    except Exception:  # noqa: BLE001
        rec, folder = None, _HERE
    try:
        store = Store(os.path.join(folder, FILE_NAME)).open()
    except Exception as err:  # noqa: BLE001
        store, note = None, f'no database ({err}); '
    else:
        note = ''
    try:
        import os_roots
        library = os_roots.komand_library()
    except Exception:  # noqa: BLE001
        library = None

    def recording():
        if rec is None:
            return []
        with rec.lock:
            return [d for d in rec.has_readings if d.startswith('visa/')]

    STEPPER = Stepper(store, None, recording, library)
    if not bus.available():
        return note + bus.MISSING
    try:
        client = bus.client(f'apkos-tone-stepper-{os.getpid()}')

        def _subscribe(c, *_a):
            c.subscribe(DEVICE_ROOT + '+/+/+/Reply', 0)
            c.subscribe(f'{os_topics.SYSTEM}/Captures/Landing/+', 0)
        client.on_connect = _subscribe
        client.on_message = lambda _c, _u, m: STEPPER.on_message(m.topic, m.payload)
        client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        client.loop_start()
        STEPPER.publish = lambda topic, payload, retain: client.publish(topic, payload, qos=0, retain=retain)
    except Exception as err:  # noqa: BLE001
        return note + f'broker did not take the subscription: {err}'

    def _loop():
        last_prune = 0.0
        while True:
            try:
                STEPPER.tick()
                if time.time() - last_prune > 3600:
                    STEPPER.prune()
                    last_prune = time.time()
            except Exception:  # noqa: BLE001 — the loop never dies
                pass
            time.sleep(0.05)
    threading.Thread(target=_loop, name='tone-stepper', daemon=True).start()
    return note + f'catching up at {", ".join(f"{s:g}" for s in STEPPER.ladder)} s after every landing; stepper disarmed'
