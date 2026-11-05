# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📼 The capture recorder — every read the bench makes, kept per device and timestamped (ROAD-3508).

A scope trace, a spectrum sweep, a meter reading: until this module each was
drawn on a panel and gone. Nothing kept what a device showed at a given time,
with which settings. The recorder listens whether or not anybody has a panel
open — "no matter what" — and keeps three things in one SQLite file:

  reads      every live message under `System/Protocols/<p>/Device/…`, one row
             each: when, which device, which leaf, the payload as sent.
  rigs       the WHOLE RIG of one device at one moment — every leaf it has
             reported (settings, readings, traces, axes, scales), merged from the
             retained documents and the live messages since. Written only when
             it differs from the last one written: at most once per `rig_every_s`
             for a device that reports readings (meters, scopes, supplies), once
             per `rig_other_every_s` for the rest — a NIC's counters change every
             second, and 400 of those every 10 s measured 2.6 GB a day.
  attention  a device's state leaf turning `dead` in the contracts' own state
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

import configparser
import json
import os
import sqlite3
import threading
import time

import bus
import os_topics
from apkaudio_contracts import families, segments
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
    if len(rest) >= 3 and rest[-2] == READING:
        return f'{proto}/' + '/'.join(rest[:-2]), f'{READING}/{rest[-1]}'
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
        self.last_prune = 0.0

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
        text = decode(payload)
        now = self.clock()
        with self.lock:
            rig = self.rigs.setdefault(device, {})
            if text is None:
                rig.pop(leaf, None)
            else:
                rig[leaf] = text
            if leaf.startswith(READING + '/'):
                self.has_readings.add(device)
            self.dirty.add(device)
            if not retained and self.db is not None:
                self.db.execute('INSERT INTO reads VALUES (?,?,?,?)', (now, device, leaf, text))
                self.counts['reads'] += 1
            self._attend(now, device, leaf, text)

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
                rig = self.rigs.get(device) or {}
                state = json.dumps(rig, sort_keys=True)
                last = self.written.get(device)
                if last is not None and last[1] == state:
                    continue
                self.written[device] = (now, state)
                readings = sum(1 for leaf in rig if leaf.startswith(READING + '/'))
                if self.db is not None:
                    self.db.execute('INSERT INTO rigs VALUES (?,?,?,?)', (now, device, readings, state))
                self.counts['rigs'] += 1
                if device in self.has_readings and len(state) <= MAX_RIG_PUBLISH_BYTES:
                    self._broadcast('Rig', device, {'device': device, 'ts': now, 'rig': rig})
            if self.db is not None:
                if now - self.last_prune > 3600:
                    self.db.execute('DELETE FROM reads WHERE ts < ?', (now - KEEP_READS_DAYS * 86400,))
                    for table in ('rigs', 'attention'):
                        self.db.execute(f'DELETE FROM {table} WHERE ts < ?', (now - KEEP_DAYS * 86400,))
                    self.last_prune = now
                self.db.commit()

    def _broadcast(self, kind, device, body):
        if self.publish is None:
            return
        try:
            topic = families.topic('capture', captureKind=kind, capture=capture_segment(device))
            self.publish(topic, json.dumps(body), families.retain('capture'))
        except Exception as err:                    # noqa: BLE001 — a lost broadcast is not a lost capture
            self.note = f'broadcast failed: {err}'

    # -- reading it back (the API)
    def query(self, sql, args=()):
        with self.lock:
            if self.db is None:
                return []
            return self.db.execute(sql, args).fetchall()

    def status(self):
        return {'database': self.database, 'note': self.note, 'counts': dict(self.counts),
                'devices': len(self.rigs), 'with_readings': len(self.has_readings),
                'rig_every_s': RIG_EVERY_S, 'rig_other_every_s': RIG_OTHER_EVERY_S,
                'keep_days': KEEP_DAYS, 'keep_reads_days': KEEP_READS_DAYS, 'source': SOURCE_FILTER}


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
        client.on_connect = lambda c, *_a: c.subscribe(SOURCE_FILTER, 0)
        client.on_message = lambda _c, _u, m: rec.feed(m.topic, m.payload, bool(m.retain))
        client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        client.loop_start()
        rec.publish = lambda topic, payload, retain: client.publish(topic, payload, qos=0, retain=retain)
        rec.note = f'recording {SOURCE_FILTER}'
    except Exception as err:                        # noqa: BLE001
        rec.note = f'broker did not take the subscription: {err}'

    def _loop():
        while True:
            time.sleep(RIG_EVERY_S)
            try:
                rec.flush()
            except Exception as err:                # noqa: BLE001 — keep recording
                rec.note = f'flush failed: {err}'

    threading.Thread(target=_loop, name='capture-recorder', daemon=True).start()
    return rec.status()
