# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📼 The capture recorder — every read the bench makes, kept per device and timestamped (ROAD-3508).

A scope trace, a spectrum sweep, a meter reading: until this module each was
drawn on a panel and gone. Nothing kept what a device showed at a given time,
with which settings. The recorder listens whether or not anybody has a panel
open — "no matter what".

It is a DATA recorder, not a logger of the application (owner, 2026-11-04): it
keeps the devices that report data — readings under `…/Reading/…`, a screen —
and nothing else. A NIC's counters, an NMOS sender's label, a games console
going unresponsive are the application's business, not a measurement
(`record_other = true` brings them back).

NAB ALL (the Nabber): every VISA device that records gets, silently and on the
rig cadence, ONE stacked query of every setting its model's library file can
read — `:FUNC?;:VOLT:RANG?;:VOLT:NPLC?;…` — and the answers land in its rig as
`Nab/<command>` = {value, unit} at the same moment. So a rig is the whole
device, settings and readings, in one snapshot in time, and nobody is asked
what the meter was set to.

Three things in one SQLite file:

  reads      every live message under `System/Protocols/<p>/Device/…`, one row
             each: when, which device, which leaf, the payload as sent.
  rigs       the WHOLE RIG of one device at one moment — every leaf it has
             reported (settings, readings, traces, axes, scales), merged from the
             retained documents and the live messages since. Written only when
             it differs from the last one written: at most once per `rig_every_s`
             for a device that reports readings (meters, scopes, supplies), once
             per `rig_other_every_s` for the rest — a NIC's counters change every
             second, and 400 of those every 10 s measured 2.6 GB a day.
  attention  a recording device's state leaf turning `dead` in the contracts' own state
             vocabulary (offline, fault, failed, …) — once per transition, not
             once per message.

And broadcasts two of them on the declared `capture` family
(`System/Captures/{captureKind}/{capture}`, retained):

  Captures/Rig/<device>        the latest rig, for a device that reports
                               readings (`…/Reading/…`): the meters, scopes,
                               supplies. Every device's rigs go to the database,
                               but only these go on the bus, because a retained
                               rig for every NMOS sender would be another 46 MB
                               replay to every `System/#` subscriber.
  Captures/Attention/<device>  the latest attention for that device.

THE DEVICE. `…/Device/<rest>`: a reading `…/<box>/Reading/<name>` belongs to
`<box>`; any other leaf belongs to its parent level. The key is
`<protocol>/<rest…>`, e.g. `visa/DMM/34401A/DevttyUSB0` — the plugin's own
naming, which is the box's serial or port, never an IP it happens to have.

Read by /api/captures* (osapi/routes_captures.py) and the Recording display.
Tunables in config.ini [captures]; APKOS_CAPTURES_<KEY> wins.
"""

import base64
import configparser
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import zlib

import bus
import os_topics
from apkaudio_contracts import capture_rule, families, segments
from apkaudio_contracts import tokens as contract_tokens

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_CAPTURES_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('captures', key, fallback=fallback)


DATABASE = _setting('database', '/data/captures/captures.sqlite')
FALLBACK_DATABASE = os.path.join(os.path.expanduser('~'), '.cache', 'apkaudio', 'captures.sqlite')
KEEP_DAYS = float(_setting('keep_days', '7'))
KEEP_READS_DAYS = float(_setting('keep_reads_days', '2'))
RIG_EVERY_S = float(_setting('rig_every_s', '10'))
RIG_OTHER_EVERY_S = float(_setting('rig_other_every_s', '300'))
MAX_VALUE_BYTES = int(_setting('max_value_bytes', '1048576'))
MAX_RIG_PUBLISH_BYTES = int(_setting('max_rig_publish_bytes', '262144'))
SCREENS_ENABLED = _setting('screens', 'false').strip().lower() not in ('0', 'false', 'no', 'off')
LADDER = tuple(float(x) for x in _setting('screen_ladder', '60,30,20,10,5,3,2,1').split(',') if x.strip())
SCREEN_TIMEOUT_S = float(_setting('screen_timeout_s', '20'))
SCREEN_MAX_BACKOFF_S = float(_setting('screen_max_backoff_s', '900'))
SCREEN_OVERRIDES = {k.strip(): v.strip() for k, v in
                    (pair.split('=', 1) for pair in _setting('screen_devices', '').split(';') if '=' in pair)}
SCREEN_MODELS = {k.strip(): v.strip() for k, v in
                 (pair.split('=', 1) for pair in _setting('screen_models', '').split(';') if '=' in pair)}
RECORD_OTHER = _setting('record_other', 'false').strip().lower() in ('1', 'true', 'yes', 'on')
NAB_ALL = _setting('nab_all', 'true').strip().lower() not in ('0', 'false', 'no', 'off')
NAB_EVERY_S = float(_setting('nab_every_s', '10'))
NAB_TIMEOUT_S = float(_setting('nab_timeout_s', '30'))
NAB_UNVERIFIED = _setting('nab_unverified', 'true').strip().lower() not in ('0', 'false', 'no', 'off')
NAB_MAX_BACKOFF_S = float(_setting('nab_max_backoff_s', '300'))
NAB_MAX_CHARS = int(_setting('nab_max_chars', '200'))
NAB_SKIP = re.compile(_setting('nab_skip', r'MEAS|READ\?|FETC|INIT|\*TST|\*OPC|\*ESR|\*WAI|\*RST|\*LRN|EVEN|ERR|DATA|HCOP|SDUM|IMAG|CURV|TRAC|WAV|CAL'), re.I)
# Queries whose answer is INDEFINITE length (a free string): IEEE 488.2 lets one
# end a compound query only, so each closes its stack. *IDN? in the middle of a
# 19-query stack had the 34401A answer -440 "Query UNTERMINATED after indefinite
# response" every round, 5.5 s each (a red flag, 2026-11-04).
NAB_INDEFINITE = re.compile(_setting('nab_indefinite', r'^\*IDN\?$|:DISP(LAY)?:TEXT|:SYST(EM)?:ERR'), re.I)
NAB_OVERRIDES = {k.strip(): v.strip() for k, v in
                 (pair.split('=', 1) for pair in _setting('nab_devices', '').split(';') if '=' in pair)}
STATE_LEAVES = tuple(s.strip().lower() for s in _setting('state_leaves', 'status,state,presence').split(',') if s.strip())

SOURCE_FILTER = f'{os_topics.PROTOCOLS_ROOT}/+/Device/#'
READING = 'Reading'
SCHEMA = """
CREATE TABLE IF NOT EXISTS reads (ts REAL NOT NULL, device TEXT NOT NULL, leaf TEXT NOT NULL, value TEXT);
CREATE INDEX IF NOT EXISTS reads_device_ts ON reads (device, ts);
CREATE TABLE IF NOT EXISTS rigs (ts REAL NOT NULL, device TEXT NOT NULL, readings INTEGER NOT NULL, state TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS rigs_device_ts ON rigs (device, ts);
CREATE TABLE IF NOT EXISTS attention (ts REAL NOT NULL, device TEXT NOT NULL, leaf TEXT NOT NULL, word TEXT NOT NULL, was TEXT);
CREATE INDEX IF NOT EXISTS attention_ts ON attention (ts);
CREATE TABLE IF NOT EXISTS screens (ts REAL NOT NULL, device TEXT NOT NULL, sha TEXT NOT NULL, format TEXT, bytes INTEGER);
CREATE INDEX IF NOT EXISTS screens_device_ts ON screens (device, ts);
CREATE TABLE IF NOT EXISTS blobs (sha TEXT PRIMARY KEY, format TEXT, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS nab_known (device TEXT NOT NULL, command TEXT NOT NULL, ok INTEGER NOT NULL, why TEXT, ts REAL NOT NULL,
                                      PRIMARY KEY (device, command));
"""


# ---------------------------------------------------------------- pure parts

def split_topic(topic):
    """(device, leaf) for a topic under `System/Protocols/<p>/Device/…`, else None."""
    prefix = os_topics.PROTOCOLS_ROOT + '/'
    if not topic.startswith(prefix):
        return None
    parts = topic[len(prefix):].split('/')
    if len(parts) < 3 or parts[1] != 'Device':
        return None
    proto, rest = parts[0], parts[2:]
    # A device ends where its Reading/ subtree starts, however deep the reading
    # is nested (`…/Dev716/Reading/trigger_settings/level` is Dev716's).
    if READING in rest[1:]:
        at = rest.index(READING, 1)
        return f'{proto}/' + '/'.join(rest[:at]), '/'.join(rest[at:])
    if len(rest) == 1:
        return f'{proto}/{rest[0]}', 'document'
    return f'{proto}/' + '/'.join(rest[:-1]), rest[-1]


def decode(payload):
    """The payload as text, cut to MAX_VALUE_BYTES; None for an empty (deleted) one."""
    if not payload:
        return None
    if len(payload) > MAX_VALUE_BYTES:
        payload = payload[:MAX_VALUE_BYTES]
    return payload.decode('utf-8', errors='replace')


def state_word(leaf, text):
    """The state word a state-like leaf carries, lower-cased, or None.

    A leaf named status/state/presence (config `state_leaves`) whose value is a
    bare word, a JSON string, or a JSON object with `status`/`state`.
    """
    if text is None or leaf.split('/')[-1].lower() not in STATE_LEAVES:
        return None
    value = text.strip()
    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            parsed = parsed.get('status', parsed.get('state'))
        value = parsed if isinstance(parsed, str) else None
    except ValueError:
        pass
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def pack(state):
    """A rig's JSON as stored: zlib-compressed bytes. A rig is the same leaf
    names and much the same values again and again, so it shrinks several times."""
    return zlib.compress(state.encode('utf-8'), 6)


def unpack(stored):
    """A stored rig back to its {leaf: text}: compressed bytes, or the plain
    JSON text rigs were kept as before."""
    if isinstance(stored, (bytes, bytearray, memoryview)):
        stored = zlib.decompress(bytes(stored)).decode('utf-8')
    return json.loads(stored)


def model_endpoints(library, device):
    """The endpoints of a VISA device's model library file
    (INSTRUMENTS/<family folder>/<Model>/<Model>.api.json), or {}."""
    parts = device.split('/')
    if len(parts) < 4 or parts[0] != 'visa' or library is None:
        return {}
    family, model = parts[1], parts[2]
    try:
        import os_roots
        folder = os_roots.families(library).get('families', {}).get(family) or f'INSTRUMENT.{family}'
    except Exception:  # noqa: BLE001 — no families file: the folder by convention
        folder = f'INSTRUMENT.{family}'
    try:
        with open(os.path.join(library, folder, model, f'{model}.api.json'), encoding='utf-8') as fh:
            return json.load(fh).get('endpoints', {}) or {}
    except (OSError, ValueError):
        return {}


def split_answers(raw):
    """A stacked query's reply, `"VOLT";+1.0E+01;1` -> ['"VOLT"', '+1.0E+01', '1'] —
    split on `;` outside double quotes (an *IDN? or a string may hold one)."""
    out, cur, quoted = [], [], False
    for ch in str(raw).strip():
        if ch == '"':
            quoted = not quoted
        if ch == ';' and not quoted:
            out.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append(''.join(cur).strip())
    return out


def capture_segment(device):
    """A device key as one topic level: `visa/DMM/34401A/DevttyUSB0` -> `visa-DMM-34401A-DevttyUSB0`."""
    return segments.sanitize_segment(device.replace('/', '-'))


class Recorder:
    """One bus session, one database. `feed()` is the whole behaviour; the rest is plumbing."""

    def __init__(self, database=None, publish=None, clock=time.time):
        self.database = database or DATABASE
        self.publish = publish          # (topic, payload, retain) -> None; None = no bus
        self.clock = clock
        self.rigs = {}                  # device -> {leaf: text}
        self.dirty = set()
        self.has_readings = set()
        self.states = {}                # (device, leaf) -> word
        self.lock = threading.Lock()
        self.db = None
        self.note = 'not started'
        self.counts = {'reads': 0, 'rigs': 0, 'attention': 0}
        self.written = {}               # device -> (ts, state json) of the last rig written
        self.shooter = None             # Shooter, when screens are on
        self.nabber = None              # Nabber, when nab_all is on
        self.reader = None              # capture_reader.Reader, when read_all is on
        self.rounder = None             # capture_round_robin.RoundRobin, when round_robin is on
        self.tracer = None              # capture_trace.Tracer, when traces are on
        self.last_prune = 0.0
        self.qualified = {}             # device -> (count, newest ts) of nab_known last said on Captures/Qualified
        self.restate = True             # say every slot again at the next flush (start, and every reconnect)

    # -- storage
    def open(self):
        path = self.database
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False)
        except (OSError, sqlite3.Error):
            path = FALLBACK_DATABASE
            os.makedirs(os.path.dirname(path), exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False)
        db.executescript(SCHEMA)
        db.execute('PRAGMA journal_mode=WAL')
        self.database, self.db = path, db
        # What each state leaf last said when it needed attention, so a restart
        # does not flag a device that was already dead before it as new news.
        for device, leaf, word in db.execute(
                'SELECT device, leaf, word FROM attention a WHERE ts = '
                '(SELECT MAX(ts) FROM attention b WHERE b.device = a.device AND b.leaf = a.leaf)'):
            self.states[(device, leaf)] = word
        return db

    # -- the behaviour
    def feed(self, topic, payload, retained=False):
        where = split_topic(topic)
        if where is None:
            return
        device, leaf = where
        now = self.clock()
        reply = None
        if leaf == 'Reply' and payload and not retained:
            if self.tracer is not None and self.tracer.claims(device, payload):
                return                  # a trace transfer: it landed as a Trace/<channel> leaf, not as a picture
            reply, payload = self._picture(now, device, payload)
            if reply is not None and self.nabber is not None and self.nabber.reply(device, reply, now):
                return                  # a NAB ALL answer: it landed as Nab/<command> leaves, not as Reply
            if reply is not None and self.reader is not None and self.reader.reply(device, reply, now):
                return                  # a READ ALWAYS answer: it landed as Reading/<endpoint>/<field> leaves
            if reply is not None and self.rounder is not None and self.rounder.reply(device, reply, now):
                return                  # a ROUND ROBIN answer: it landed as Reading/RoundRobin/<function>
        text = decode(payload)
        with self.lock:
            rig = self.rigs.setdefault(device, {})
            if text is None:
                rig.pop(leaf, None)
            else:
                rig[leaf] = text
            if leaf.startswith(READING + '/'):
                self.has_readings.add(device)
            self.dirty.add(device)
            if self.records(device):
                if not retained and self.db is not None:
                    self.db.execute('INSERT INTO reads VALUES (?,?,?,?)', (now, device, leaf, text))
                    self.counts['reads'] += 1
                self._attend(now, device, leaf, text)
        if reply is not None and self.shooter is not None:
            self.shooter.reply(device, reply, now)

    def busy(self, device, asker=None):
        """True while another of the recorder's askers has an exchange in flight to this unit.
        ONE AT A TIME PER UNIT: a 34401A on RS-232 holds one command — a second sent behind
        it overflowed its buffer (+521 "Input buffer overflow", a beep each), and on the
        shared GPIB gateway three askers per unit queued replies past every timeout."""
        for other, key in ((self.nabber, 'inflight'), (self.reader, 'inflight'), (self.rounder, 'inflight'),
                           (self.shooter, 'sent')):
            if other is None or other is asker:
                continue
            s = getattr(other, 'devices', {}).get(device)
            if s is not None and s.get(key) is not None:
                return True
        return False

    def records(self, device):
        """A data recorder: a device is kept when it reports data (or record_other is on)."""
        return RECORD_OTHER or device in self.has_readings

    def nabbed(self, device, leaves, command, now):
        """One NAB ALL snapshot: every setting it read goes into the rig at once,
        one read row holds the whole snapshot, and the rig is written now — not
        at the next cadence — so its time is the moment the device was asked."""
        with self.lock:
            rig = self.rigs.setdefault(device, {})
            for k in [k for k in rig if k.startswith('Nab/') and k not in leaves]:
                del rig[k]
            rig.update(leaves)
            self.has_readings.add(device)
            if self.db is not None:
                self.db.execute('INSERT INTO reads VALUES (?,?,?,?)',
                                (now, device, 'Nab', json.dumps({'command': command, 'leaves': leaves})))
                self.counts['reads'] += 1
            self.counts['nabs'] = self.counts.get('nabs', 0) + 1
            self._write_rig(device, now)
            self.dirty.discard(device)
            if self.db is not None:
                self.db.commit()

    def _picture(self, now, device, payload):
        """A `/Reply` envelope, with a binary block taken out and kept once by its hash.

        The VISA agent sends a screen dump as `{block: {bytes, format, base64}}`
        — a few hundred KB of text. The picture goes to `blobs` (once per
        distinct image) and `screens` (every shot, with its time); the envelope
        kept in reads and the rig carries `{sha, bytes, format}` instead. Returns
        (envelope or None, payload to store).
        """
        try:
            env = json.loads(payload)
        except ValueError:
            return None, payload
        if not isinstance(env, dict):
            return None, payload
        block = env.get('block')
        if isinstance(block, dict) and block.get('base64'):
            try:
                data = base64.b64decode(block['base64'])
            except ValueError:
                data = b''
            if data:
                sha = hashlib.sha256(data).hexdigest()
                fmt = block.get('format') or 'binary'
                with self.lock:
                    if self.db is not None:
                        self.db.execute('INSERT OR IGNORE INTO blobs VALUES (?,?,?)', (sha, fmt, data))
                        self.db.execute('INSERT INTO screens VALUES (?,?,?,?,?)', (now, device, sha, fmt, len(data)))
                    self.counts['screens'] = self.counts.get('screens', 0) + 1
                env['block'] = {'sha': sha, 'bytes': len(data), 'format': fmt}
                with self.lock:
                    self.has_readings.add(device)       # a picture is a reading
                payload = json.dumps(env).encode()
        return env, payload

    def _attend(self, now, device, leaf, text):
        word = state_word(leaf, text)
        if word is None:
            return
        was = self.states.get((device, leaf))
        self.states[(device, leaf)] = word
        if contract_tokens.state_tone(word) != 'dead' or (was is not None and contract_tokens.state_tone(was) == 'dead'):
            return
        if self.db is not None:
            self.db.execute('INSERT INTO attention VALUES (?,?,?,?,?)', (now, device, leaf, word, was))
        self.counts['attention'] += 1
        self._broadcast('Attention', device, {'device': device, 'leaf': leaf, 'word': word,
                                              'was': was, 'ts': now})

    def traced(self, device, leaves, now):
        """One trace round: every shown channel's Trace/<channel> leaf at once, a
        channel no longer shown taken away, the rig written at that moment."""
        with self.lock:
            rig = self.rigs.setdefault(device, {})
            for k in [k for k in rig if k.startswith('Trace/') and k not in leaves]:
                del rig[k]
            rig.update(leaves)
            if self.db is not None:
                for leaf, text in leaves.items():
                    self.db.execute('INSERT INTO reads VALUES (?,?,?,?)', (now, device, leaf, text))
                    self.counts['reads'] += 1
            self.counts['traces'] = self.counts.get('traces', 0) + len(leaves)
            self._write_rig(device, now)
            self.dirty.discard(device)
            if self.db is not None:
                self.db.commit()

    def _write_rig(self, device, now):
        """Write one device's rig row (the caller holds the lock), unless it is the same as the last."""
        rig = self.rigs.get(device) or {}
        state = json.dumps(rig, sort_keys=True)
        last = self.written.get(device)
        if last is not None and last[1] == state:
            return
        self.written[device] = (now, state)
        readings = sum(1 for leaf in rig if leaf.startswith((READING + '/', 'Nab/', 'Trace/'))) \
            + (1 if '"sha"' in rig.get('Reply', '') else 0)
        if self.db is not None:
            self.db.execute('INSERT INTO rigs VALUES (?,?,?,?)', (now, device, readings, pack(state)))
        self.counts['rigs'] += 1
        if device in self.has_readings and len(state) <= MAX_RIG_PUBLISH_BYTES:
            self._broadcast('Rig', device, {'device': device, 'ts': now, 'rig': rig})

    def flush(self):
        """Write a rig row for every device that changed; broadcast the ones with readings."""
        now = self.clock()
        with self.lock:
            due = set()
            for device in self.dirty:
                every = RIG_EVERY_S if device in self.has_readings else RIG_OTHER_EVERY_S
                last = self.written.get(device)
                if last is None or now - last[0] >= every - 1e-6:
                    due.add(device)
            self.dirty -= due
            for device in sorted(due):
                if self.records(device):
                    self._write_rig(device, now)
            restate, self.restate = self.restate, False
            if restate and self.publish is not None:
                for device, (ts, state) in sorted(self.written.items()):
                    if device in self.has_readings and device not in due and len(state) <= MAX_RIG_PUBLISH_BYTES:
                        self._broadcast('Rig', device, {'device': device, 'ts': ts, 'rig': json.loads(state)})
            self._say_qualified(now, restate)
            if restate and self.publish is not None:
                try:
                    import capture_setups
                    for setup in capture_setups.store(self).latest().values():
                        self.fill('Setup', setup)
                except Exception as err:            # noqa: BLE001 — setups are a person's notes, never fatal
                    self.note = f'Setup slots not restated: {err}'
            if self.db is not None:
                if now - self.last_prune > 3600:
                    self.db.execute('DELETE FROM reads WHERE ts < ?', (now - KEEP_READS_DAYS * 86400,))
                    for table in ('rigs', 'attention', 'screens'):
                        self.db.execute(f'DELETE FROM {table} WHERE ts < ?', (now - KEEP_DAYS * 86400,))
                    self.db.execute('DELETE FROM blobs WHERE sha NOT IN (SELECT DISTINCT sha FROM screens)')
                    self.last_prune = now
                self.db.commit()

    def _broadcast(self, kind, device, body):
        self.fill(kind, body)

    def fill(self, kind, doc):
        """Fill one capture slot on the bus — `System/Captures/<kind>/<device>`, retained.

        The SDK's rule (contracts capture-rule.ts, `capture_rule.publish_slot`) is
        checked first: a document that does not fill its slot is refused and
        said in `note`, never published half-made. Every kind any OsApi producer
        fills goes through here, so the database is never the only copy."""
        if self.publish is None:
            return None
        try:
            return capture_rule.publish_slot(self.publish, kind, doc)
        except Exception as err:                    # noqa: BLE001 — a lost broadcast is not a lost capture
            self.note = f'{kind} slot not filled: {err}'
            return None

    def _say_qualified(self, now, restate=False):
        """`Captures/Qualified/<device>` for each device whose nab_known changed
        (the caller holds the lock): every query it answered alone, and every one
        it refused — the bench's own evidence, on the bus as well as in the file."""
        if self.db is None or self.publish is None:
            return
        try:
            marks = self.db.execute('SELECT device, COUNT(*), MAX(ts) FROM nab_known GROUP BY device').fetchall()
        except sqlite3.Error:
            return
        if restate:
            self.qualified = {}
        for device, count, newest in marks:
            if self.qualified.get(device) == (count, newest):
                continue
            rows = self.db.execute('SELECT command, ok, why FROM nab_known WHERE device=? ORDER BY command',
                                   (device,)).fetchall()
            doc = {'device': device, 'ts': float(newest or now),
                   'winners': [c for c, ok, _w in rows if ok],
                   'losers': [{'command': c, 'why': w} for c, ok, w in rows if not ok]}
            if self.fill('Qualified', doc) is not None:
                self.qualified[device] = (count, newest)

    # -- reading it back (the API)
    def query(self, sql, args=()):
        with self.lock:
            if self.db is None:
                return []
            return self.db.execute(sql, args).fetchall()

    def status(self):
        shooter = self.shooter.status() if self.shooter is not None else None
        nabs = self.nabber.status() if self.nabber is not None else None
        reading = self.reader.status() if self.reader is not None else None
        traces = self.tracer.status() if self.tracer is not None else None
        return {'screens': shooter, 'nabs': nabs, 'reading': reading, 'traces': traces, 'database': self.database, 'note': self.note, 'counts': dict(self.counts),
                'devices': len(self.rigs), 'with_readings': len(self.has_readings),
                'rig_every_s': RIG_EVERY_S, 'rig_other_every_s': RIG_OTHER_EVERY_S,
                'keep_days': KEEP_DAYS, 'keep_reads_days': KEEP_READS_DAYS, 'source': SOURCE_FILTER}


class Shooter:
    """Screen dumps, device by device, on a ladder that climbs while whole pictures arrive.

    The owner's rule (2026-11-04): each device shoots on 60, 30, 20, 10, 5, 3, 2,
    1 s (`screen_ladder`); a whole picture coming back moves it one rung faster;
    a failure — an error reply (TCP/IP, a timeout at the instrument), no reply
    within `screen_timeout_s`, or an answer that is not a picture — halves its
    rung index, a congestion window, so a struggling link is retried for the
    whole picture less often rather than hammered. One shot in flight per device.

    WHICH DEVICES: a VISA device whose model's library file
    (INSTRUMENTS/<family folder>/<Model>/<Model>.api.json) declares a screen read
    — a `nab` or `get` endpoint named for display data / screen / hardcopy data
    that asks (`?`), unless `screen_models` names the model (a command measured
    on the bench). `screen_devices` in config.ini overrides per device:
    `visa/Oscilloscope/54641D/Box=:DISPlay:DATA? BMP;visa/X/Y/Z=off`.
    """

    NAME = re.compile(r'display_?data|screen|hardcopy_?data|sdump|image', re.I)

    def __init__(self, recorder, library=None, ladder=LADDER, timeout=SCREEN_TIMEOUT_S, overrides=None, models=None):
        self.rec = recorder
        self.library = library
        self.ladder = tuple(ladder) or (60.0,)
        self.timeout = timeout
        self.overrides = SCREEN_OVERRIDES if overrides is None else overrides
        self.models = SCREEN_MODELS if models is None else models
        self.devices = {}
        self.unknown = set()

    # -- which command
    def command_for(self, device):
        if device in self.overrides:
            cmd = self.overrides[device]
            return None if cmd.lower() in ('off', 'none', '') else cmd
        parts = device.split('/')
        if len(parts) < 4 or parts[0] != 'visa':
            return None
        family, model = parts[1], parts[2]
        # A command measured on this model wins over its library file: the
        # library's family donor table is shared by every unauthored model, so a
        # fix for one model cannot be written there without changing the rest.
        if model in self.models:
            cmd = self.models[model]
            return None if cmd.lower() in ('off', 'none', '') else cmd
        if self.library is None:
            return None
        try:
            import os_roots
            folder = os_roots.families(self.library).get('families', {}).get(family) or f'INSTRUMENT.{family}'
            with open(os.path.join(self.library, folder, model, f'{model}.api.json'), encoding='utf-8') as fh:
                endpoints = json.load(fh).get('endpoints', {})
        except (OSError, ValueError, ImportError):
            return None
        for verb in ('nab', 'get'):
            for name, ep in (endpoints.get(verb) or {}).items():
                scpi = str(ep.get('scpi') or '')
                if self.NAME.search(name) and '?' in scpi and not ep.get('args'):
                    return scpi
        return None

    def consider(self, device, now):
        if device in self.devices or device in self.unknown:
            return
        cmd = self.command_for(device)
        if cmd is None:
            self.unknown.add(device)
            return
        self.devices[device] = {'command': cmd, 'rung': 0, 'next': now, 'sent': None,
                                'pictures': 0, 'failures': 0, 'in_row': 0, 'last': None, 'why': None}

    # -- the clock
    def tick(self, now):
        with self.rec.lock:
            known = list(self.rec.rigs)
        for device in known:
            self.consider(device, now)
        for device, s in self.devices.items():
            if s['sent'] is not None and now - s['sent'] > max(self.timeout, self.ladder[s['rung']]):
                self._failed(s, now, 'no reply')
            if s['sent'] is None and now >= s['next']:
                if self.rec.busy(device, self):
                    continue                  # one exchange per unit: after the one in flight
                topic = f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write"
                if self.rec.publish is not None:
                    self.rec.publish(topic, s['command'], False)
                    s['sent'] = now

    def reply(self, device, env, now):
        s = self.devices.get(device)
        if s is None or s['sent'] is None:
            return
        if str(env.get('command', '')).strip() != s['command'].strip():
            return
        if isinstance(env.get('block'), dict) and env['block'].get('sha'):
            s['pictures'] += 1
            s['rung'] = min(s['rung'] + 1, len(self.ladder) - 1)
            s['last'], s['why'], s['sent'], s['in_row'] = now, None, None, 0
            s['next'] = now + self.ladder[s['rung']]
        else:
            self._failed(s, now, env.get('error') or 'answered, but not with a picture')

    def _failed(self, s, now, why):
        s['failures'] += 1
        s['in_row'] += 1
        s['why'] = str(why)[:200]
        s['rung'] = s['rung'] // 2
        s['sent'] = None
        s['next'] = now + self.wait(s)

    def wait(self, s):
        """The rung's interval — and past the slowest rung, doubling from the third
        failure in a row up to `screen_max_backoff_s`, so an instrument that cannot
        answer this command (measured: the 54641D's `:DISPlay:DATA?` answers
        -250 "Mass storage error") is asked every 15 minutes, not every minute."""
        base = self.ladder[s['rung']]
        if s['rung'] == 0 and s.get('in_row', 0) >= 3:
            return min(SCREEN_MAX_BACKOFF_S, base * 2 ** (s['in_row'] - 2))
        return base

    def status(self):
        return {d: {'command': s['command'], 'every_s': self.wait(s), 'pictures': s['pictures'],
                    'failures': s['failures'], 'last': s['last'], 'why': s['why']}
                for d, s in self.devices.items()}


def nab_commands(endpoints, skip=None, unverified=None):
    """[(name, query, unit)] — the settings a model can be asked, by NAB ALL's rule (see Nabber)."""
    skip = NAB_SKIP if skip is None else skip
    unverified = NAB_UNVERIFIED if unverified is None else unverified
    out, seen = [], set()
    for verb in ('get', 'nab'):
        for name, ep in (endpoints.get(verb) or {}).items():
            q = str(ep.get('scpi_fast') or ep.get('scpi') or '').strip()
            full = str(ep.get('scpi') or '')
            if not q.endswith('?') or '<' in q or ';' in q or ';' in full or ep.get('args') \
                    or (ep.get('unverified') and not unverified):
                continue
            if skip.search(q) or skip.search(full) or Shooter.NAME.search(name):
                continue
            if not q.startswith(('*', ':')):
                q = ':' + q                   # each query from the root, so a stack does not wander down a path
            if q.upper() in seen:
                continue
            seen.add(q.upper())
            out.append((name, q, str((ep.get('returns') or {}).get('unit') or '')))
    return out


class Nabber:
    """NAB ALL — every setting a recording device can read, in one stacked query, silently.

    The owner's rule (2026-11-04): a recording device should not have to be
    explained. Its model's library file already lists every `get` (each one also
    a `nab`): the Nabber asks all of the safe ones at once —
    `:FUNC?;:VOLT:RANG?;:VOLT:NPLC?;…`, SCPI's own stacking, one write and one
    reply line — every `nab_every_s` while the device records, and hands the
    answers to the recorder as one snapshot (`Recorder.nabbed`).

    WHICH COMMANDS: no-argument queries in their short form — the library's
    `unverified` ones too unless `nab_unverified = false`, since learning (below)
    is what verifies them on the unit — minus `nab_skip` — anything that measures, triggers,
    pops a queue, clears an event register or returns a block (MEAS?, READ?,
    *TST?, SYST:ERR?, …:EVEN?, DATA, screens). Reading is all it does.

    LEARNING, ONCE: a library file is the family's, and one model may not know
    every command in it — and an unknown header in a stack can spoil the whole
    reply (and beeps). So each command is first asked ALONE, once per device
    ever; one the INSTRUMENT refuses (its error queue says why, -113 "Undefined
    header") is never asked again (table `nab_known`, kept across restarts). A
    failure the instrument did not explain — no answer, a link down — rules
    nothing out: the round stops and is tried again later, backing off to
    `nab_max_backoff_s`, because an unreachable meter knows every command. After that only commands known good are stacked, in chunks of at
    most `nab_max_chars`. A stack that fails anyway sends its commands back to
    be learned alone. One exchange in flight per device.
    """

    def __init__(self, recorder, library=None, every=None, timeout=None, max_chars=None, skip=None, overrides=None,
                 unverified=None):
        self.rec = recorder
        self.library = library
        self.every = NAB_EVERY_S if every is None else every
        self.timeout = NAB_TIMEOUT_S if timeout is None else timeout
        self.max_chars = NAB_MAX_CHARS if max_chars is None else max_chars
        self.skip = NAB_SKIP if skip is None else skip
        self.overrides = NAB_OVERRIDES if overrides is None else overrides
        self.unverified = NAB_UNVERIFIED if unverified is None else unverified
        self.devices = {}
        self.none = set()

    # -- which commands
    def commands_for(self, device):
        """[(name, query, unit)] this device is asked, from its model's library file."""
        if self.overrides.get(device, '').lower() in ('off', 'none'):
            return []
        return nab_commands(model_endpoints(self.library, device), self.skip, self.unverified)

    def consider(self, device, now):
        if device in self.devices or device in self.none:
            return
        commands = self.commands_for(device)
        if not commands:
            self.none.add(device)
            return
        known = {q: bool(ok) for q, ok, why in self.rec.query('SELECT command, ok, why FROM nab_known WHERE device=?', (device,))
                 if ok or str(why or '').startswith('refused')}   # only a refusal rules a command out
        self.devices[device] = {'commands': commands, 'known': known, 'chunks': [], 'round': {},
                                'inflight': None, 'sent': None, 'next': now, 'nabs': 0,
                                'failures': 0, 'in_row': 0, 'last': None, 'why': None,
                                'late': {}, 'strikes': {}}

    # -- the clock
    def tick(self, now):
        # Every VISA unit seen, not only those that already sent a reading: a meter
        # nobody has opened yet must be grabbed too, idle or not (owner, 2026-11-04).
        with self.rec.lock:
            recording = list(dict.fromkeys([*self.rec.has_readings,
                                            *(d for d in self.rec.rigs if d.startswith('visa/') and d.count('/') >= 3)]))
        for device in recording:
            self.consider(device, now)
        for device, s in self.devices.items():
            if s['inflight'] is not None and now - s['sent'] > self.timeout:
                s['late'] = {s['inflight'][0]: s['inflight'][1]}
                self._answered(device, s, now, None, 'no reply', None)
            if s['inflight'] is None and now >= s['next']:
                if not s['chunks']:
                    self._plan(s)
                self._send(device, s, now)

    def _plan(self, s):
        """The next round: the commands not yet learned, alone; else the known-good ones, stacked."""
        s['round'] = {}
        unknown = [c for c in s['commands'] if c[1] not in s['known']]
        if unknown:
            s['chunks'] = [[c] for c in unknown]
            return
        chunk, chunks, size = [], [], 0
        good = [c for c in s['commands'] if s['known'].get(c[1])]
        # Indefinite answers LAST: one may only end a compound query.
        good = [c for c in good if not NAB_INDEFINITE.search(c[1])] + [c for c in good if NAB_INDEFINITE.search(c[1])]
        for c in good:
            if chunk and size + len(c[1]) + 1 > self.max_chars:
                chunks.append(chunk)
                chunk, size = [], 0
            chunk.append(c)
            size += len(c[1]) + 1
            if NAB_INDEFINITE.search(c[1]):
                chunks.append(chunk)          # an indefinite answer ends its stack
                chunk, size = [], 0
        if chunk:
            chunks.append(chunk)
        s['chunks'] = chunks

    def _send(self, device, s, now):
        if not s['chunks'] or self.rec.publish is None:
            s['next'] = now + self.every
            return
        if self.rec.busy(device, self):
            s['next'] = now + 1               # one exchange per unit: after the one in flight
            return
        chunk = s['chunks'].pop(0)
        command = ';'.join(c[1] for c in chunk)
        s['inflight'], s['sent'] = (command, chunk), now
        self.rec.publish(f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write", command, False)

    # -- the answer
    def reply(self, device, env, now):
        """True when this /Reply answers this device's NAB ALL (it is then not a Reply leaf)."""
        s = self.devices.get(device)
        if s is None:
            return False
        command = str(env.get('command', '')).strip()
        if s['inflight'] is None or command != s['inflight'][0]:
            chunk = s['late'].pop(command, None)
            if chunk is None:
                return False
            # the answer to one we stopped waiting for: still learn from it (a serial
            # meter's refusal arrives after the agent's own timeout and its error drain)
            if len(chunk) == 1 and chunk[0][1] not in s['known']:
                refused = env.get('instrument_errors')
                if env.get('raw') is not None and not env.get('error'):
                    self._learn(device, s, chunk[0][1], True, None, now)
                elif isinstance(refused, list) and refused:
                    self._learn(device, s, chunk[0][1], False, ('refused: ' + ' | '.join(map(str, refused)))[:200], now)
            return True
        self._answered(device, s, now, env.get('raw'), env.get('error'), env.get('instrument_errors'))
        return True

    def _answered(self, device, s, now, raw, error, refused):
        command, chunk = s['inflight']
        s['inflight'] = None
        answers = split_answers(raw) if raw is not None and not error else None
        if answers is not None and len(answers) == len(chunk):
            s['in_row'] = 0
            for (name, q, unit), value in zip(chunk, answers):
                if len(chunk) == 1 and q not in s['known']:
                    self._learn(device, s, q, True, None, now)
                s['round'][f'Nab/{name}'] = json.dumps({'value': value.strip('"'), 'unit': unit, 'command': q})
        else:
            s['failures'] += 1
            refused = [str(e) for e in refused] if isinstance(refused, list) and refused else None
            why = str(error or (f'{len(answers)} answers to {len(chunk)} queries' if answers is not None else 'no answer'))[:200]
            s['why'] = why
            if refused or answers is not None:
                s['in_row'] = 0
                if len(chunk) == 1:
                    self._learn(device, s, chunk[0][1], False, ('refused: ' + ' | '.join(refused or [why]))[:200], now)
                else:
                    for c in chunk:           # learn them alone next round
                        s['known'].pop(c[1], None)
                        with self.rec.lock:
                            if self.rec.db is not None:
                                self.rec.db.execute('DELETE FROM nab_known WHERE device=? AND command=?', (device, c[1]))
            else:
                # not answering, and not saying why: the link, not the command — unless
                # this one command has now failed so three times while the device answers others
                q = chunk[0][1]
                s['strikes'][q] = s['strikes'].get(q, 0) + 1
                if len(chunk) == 1 and s['strikes'][q] >= 3 and any(s['known'].values()):
                    self._learn(device, s, q, False, 'refused: no answer, three times, while it answers others', now)
                elif len(chunk) == 1 and s['round']:
                    pass                      # it answered others this round: a strike for this one, carry on
                else:
                    s['in_row'] += 1
                    s['chunks'] = []
                    if s['round']:            # what it did answer still lands
                        self.rec.nabbed(device, s['round'], command, now)
                        s['nabs'] += 1
                        s['last'] = now
                    s['round'] = {}
                    s['next'] = now + min(NAB_MAX_BACKOFF_S, self.every * 2 ** s['in_row'])
                    return
        if s['chunks']:
            self._send(device, s, now)        # the rest of this round, straight away
            return
        if s['round']:
            self.rec.nabbed(device, s['round'], command, now)
            s['nabs'] += 1
            s['last'] = now
            if answers is not None:
                s['why'] = None
        s['round'] = {}
        s['next'] = now + self.every

    def _learn(self, device, s, q, ok, why, now):
        s['known'][q] = ok
        with self.rec.lock:
            if self.rec.db is not None:
                self.rec.db.execute('INSERT OR REPLACE INTO nab_known VALUES (?,?,?,?,?)', (device, q, int(ok), why, now))

    def status(self):
        return {d: {'commands': len(s['commands']),
                    'good': sum(1 for v in s['known'].values() if v),
                    'not_on_this_unit': sorted(q for q, v in s['known'].items() if not v),
                    'learning': sum(1 for c in s['commands'] if c[1] not in s['known']),
                    'every_s': self.every if not s['in_row'] else min(NAB_MAX_BACKOFF_S, self.every * 2 ** s['in_row']),
                    'nabs': s['nabs'], 'failures': s['failures'],
                    'last': s['last'], 'why': s['why']}
                for d, s in self.devices.items()}


RECORDER = Recorder()


def start():
    """Open the database, subscribe, and flush rigs on a cadence. Never raises."""
    rec = RECORDER
    try:
        rec.open()
    except Exception as err:                        # noqa: BLE001
        rec.note = f'no database: {err}'
        return rec.status()
    if not bus.available():
        rec.note = 'paho-mqtt is not installed — nothing is recorded'
        return rec.status()
    try:
        client = bus.client(f'apkos-capture-recorder-{os.getpid()}')
        def _connected(c, *_a):
            c.subscribe(SOURCE_FILTER, 0)
            rec.restate = True              # a broker that restarted lost the slots: say them all again

        client.on_connect = _connected
        client.on_message = lambda _c, _u, m: rec.feed(m.topic, m.payload, bool(m.retain))
        client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        client.loop_start()
        rec.publish = lambda topic, payload, retain: client.publish(topic, payload, qos=0, retain=retain)
        rec.note = f'recording {SOURCE_FILTER}'
    except Exception as err:                        # noqa: BLE001
        rec.note = f'broker did not take the subscription: {err}'

    if SCREENS_ENABLED:
        try:
            import os_roots
            rec.shooter = Shooter(rec, library=os_roots.komand_library())
        except Exception as err:                    # noqa: BLE001 — screens are extra, never fatal
            rec.note += f' (no screens: {err})'

    if NAB_ALL:
        try:
            import os_roots
            rec.nabber = Nabber(rec, library=os_roots.komand_library())
        except Exception as err:                    # noqa: BLE001 — NAB ALL is extra, never fatal
            rec.note += f' (no NAB ALL: {err})'

    try:
        import capture_reader
        if capture_reader.READ_ALL:
            import os_roots
            rec.reader = capture_reader.Reader(rec, library=os_roots.komand_library())
    except Exception as err:                        # noqa: BLE001 — READ ALWAYS is extra, never fatal
        rec.note += f' (no READ ALWAYS: {err})'

    try:
        import capture_round_robin
        if capture_round_robin.ROUND_ROBIN:
            import os_roots
            rec.rounder = capture_round_robin.RoundRobin(rec, library=os_roots.komand_library())
    except Exception as err:                        # noqa: BLE001 — the round robin is extra, never fatal
        rec.note += f' (no round robin: {err})'

    try:
        import capture_trace
        if capture_trace.TRACES:
            import os_roots
            rec.tracer = capture_trace.Tracer(rec, library=os_roots.komand_library())
    except Exception as err:                        # noqa: BLE001 — traces are extra, never fatal
        rec.note += f' (no traces: {err})'

    def _loop():
        last_flush = 0.0
        while True:
            time.sleep(1.0)
            now = time.time()
            try:
                if rec.shooter is not None:
                    rec.shooter.tick(now)
                if rec.nabber is not None:
                    rec.nabber.tick(now)
                if rec.reader is not None:
                    rec.reader.tick(now)
                if rec.rounder is not None:
                    rec.rounder.tick(now)
                if rec.tracer is not None:
                    rec.tracer.tick(now)
                if now - last_flush >= RIG_EVERY_S:
                    rec.flush()
                    last_flush = now
            except Exception as err:                # noqa: BLE001 — keep recording
                rec.note = f'loop failed: {err}'

    threading.Thread(target=_loop, name='capture-recorder', daemon=True).start()
    return rec.status()
