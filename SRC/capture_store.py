# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📼 The capture recorder's file, READ — the recorder itself is an agent of its own (ROAD-3532).

Until ROAD-3532 the recorder was a thread in this server (capture_recorder.py,
capture_reader.py, capture_round_robin.py, capture_trace.py): every OS or
INSTRUMENTS rebuild of this image stopped the recording, and a slow handler
stalled it. It is now PODS/POD.THICK/CAPTURE.Recorder — a Rust agent in its own
container, on the broker — and this module only opens the SQLite file it writes,
read-only, for /api/os/captures* (osapi/routes_captures.py and its siblings).

THE FILE (one writer: the agent; tables as they always were)

  reads, rigs, attention, screens, blobs, nab_known   the recordings
  agent                                               the agent's status, every 10 s
  sessions                                            every RECORD / STOP edge with its time (ROAD-3744)

`rigs.state` is a contracts/proto/capture_rig.proto `RigSnapshot`, zlib'd;
rows the Python recorder wrote before ROAD-3532 are zlib'd JSON (or plain JSON),
and `unpack` reads all three. The decoder is a few lines below rather than a
protobuf runtime in this image: the schema is five scalar fields and a list.

The one thing this server still WRITES beside the file is a person's setups
(capture_setups.py, `setups.sqlite`), and it fills their Setup slot on the bus
itself (`fill`); the agent restates those slots on every reconnect.

Tunables in config.ini [captures]; APKOS_CAPTURES_<KEY> wins.
"""

import configparser
import json
import os
import sqlite3
import struct
import threading
import time
import zlib

import os_topics
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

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
# "Recording now": a unit whose newest rig with readings is younger than this.
RECENT_S = float(_setting('recent_s', '300'))
# The agent's status row older than this says the agent is not running.
STALE_S = float(_setting('stale_s', '60'))
# THE GATE (ROAD-3553): a write to a VISA unit from this server is a REQUEST to the
# recorder agent, which sends it behind its one-exchange-per-unit gate (askers/relay.rs).
RELAY_TOPIC = f'{os_topics.PROTOCOLS_ROOT}/capture-recorder/outgoing/write'


# ---------------------------------------------------------------- the snapshot

def _varint(b, i):
    shift = value = 0
    while True:
        byte = b[i]
        i += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, i
        shift += 7


def _fields(b):
    """(field number, value) of one protobuf message, wire types 0, 1, 2 and 5."""
    i = 0
    while i < len(b):
        key, i = _varint(b, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(b, i)
        elif wire == 1:
            value = struct.unpack_from('<d', b, i)[0]
            i += 8
        elif wire == 2:
            n, i = _varint(b, i)
            value = bytes(b[i:i + n])
            i += n
        elif wire == 5:
            value = struct.unpack_from('<f', b, i)[0]
            i += 4
        else:
            raise ValueError(f'protobuf wire type {wire} at byte {i}')
        yield number, value


def _leaf(b):
    """One `Leaf` as (name, the text the OS has always read)."""
    name = value = unit = command = ''
    kind, number = 0, None
    for n, v in _fields(b):
        if n == 1:
            name = v.decode('utf-8', 'replace')
        elif n == 2:
            value = v.decode('utf-8', 'replace')
        elif n == 3:
            unit = v.decode('utf-8', 'replace')
        elif n == 4:
            command = v.decode('utf-8', 'replace')
        elif n == 5:
            kind = v
        elif n == 6:
            number = v
    if kind == 1:                                   # SCALAR: the {value, unit, command} document
        shown = number if number is not None and number == number and abs(number) != float('inf') else value
        return name, json.dumps({'value': shown, 'unit': unit, 'command': command})
    return name, value                              # TEXT: verbatim


def snapshot(b):
    """A `RigSnapshot` (uncompressed bytes) as {device, ts, readings, rig: {leaf: text}}."""
    out = {'device': '', 'ts': 0.0, 'readings': 0, 'rig': {}}
    for n, v in _fields(b):
        if n == 1:
            out['device'] = v.decode('utf-8', 'replace')
        elif n == 2:
            out['ts'] = v
        elif n == 3:
            out['readings'] = v
        elif n == 4:
            name, text = _leaf(v)
            out['rig'][name] = text
    return out


def unpack(stored):
    """A stored rig back to its {leaf: text}: the agent's protobuf, or the JSON the Python recorder kept."""
    if isinstance(stored, str):
        return json.loads(stored)
    raw = bytes(stored)
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    if raw[:1] == b'{':
        return json.loads(raw.decode('utf-8'))
    return snapshot(raw)['rig']


# ---------------------------------------------------------------- RECORD sessions

def sessions_of(edges, said=None, running=False, now=None):
    """RECORD / STOP edges [(ts, on, why)] (oldest first) into sessions:
    [{from, to, open, why}] — `why` is what ended it.

    An edge that says what was already so adds nothing. A session still on at the
    last edge is OPEN only while the agent is running (its status fresh), and then
    it runs to `now`; with the agent not running it ends at `said`, the agent's last
    status — the last moment it was proven recording — and nothing past it is
    claimed (`unproven: true`): haze until proven."""
    now = time.time() if now is None else now
    out, cur = [], None
    for ts, on, why in edges:
        on = bool(on)
        if on and cur is None:
            cur = {'from': ts, 'to': None, 'open': False, 'why': None}
            out.append(cur)
        elif not on and cur is not None:
            cur.update(to=ts, why=why or 'STOP')
            cur = None
    if cur is not None:
        if running:
            cur.update(to=now, open=True)
        else:
            cur.update(to=max(cur['from'], said or cur['from']), unproven=True,
                       why='the recorder agent has not said it is recording since')
    return out


# ---------------------------------------------------------------- the library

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


# ---------------------------------------------------------------- the file

class Store:
    """The agent's file, read-only. Every query answers `[]` while there is no file yet."""

    def __init__(self, database=None):
        self.database = database or (DATABASE if os.path.exists(os.path.dirname(DATABASE)) else FALLBACK_DATABASE)
        self.lock = threading.RLock()        # re-entrant: bench_all_off holds it while reading `rigs`
        self._db = None

    def _open(self):
        if self._db is None:
            self._db = sqlite3.connect(f'file:{self.database}?mode=ro', uri=True, timeout=10, check_same_thread=False)
        return self._db

    def query(self, sql, args=()):
        with self.lock:
            try:
                return self._open().execute(sql, args).fetchall()
            except sqlite3.Error:
                if self._db is not None:
                    self._db.close()
                self._db = None
                return []

    def status(self, now=None):
        """The agent's own status document, with how old it is."""
        now = time.time() if now is None else now
        rows = self.query("SELECT ts, doc FROM agent WHERE name='recorder'")
        if not rows:
            return {'note': 'the recorder agent (CAPTURE.Recorder) has not written to this file yet',
                    'database': self.database, 'counts': {}, 'running': False}
        ts, doc = rows[0]
        try:
            status = json.loads(doc)
        except ValueError:
            status = {}
        status.update({'database': self.database, 'said': ts, 'age_s': round(now - ts, 1),
                       'running': now - ts <= STALE_S})
        if not status['running']:
            status['note'] = f'the recorder agent last wrote {now - ts:.0f} s ago — is Agent-CAPTURE_RECORDER up?'
        return status

    def sessions(self, since=0.0, until=None, now=None):
        """The RECORD sessions touching [since, until]: the edge in force at `since` and
        every edge after it (sessions_of), with the agent's status. [] before the first edge."""
        now = time.time() if now is None else now
        until = now + 1 if until is None else until
        before = self.query('SELECT ts, recording, why FROM sessions WHERE ts<? ORDER BY ts DESC LIMIT 1', (since,))
        rows = self.query('SELECT ts, recording, why FROM sessions WHERE ts>=? AND ts<=? ORDER BY ts', (since, until))
        st = self.status(now)
        out = sessions_of(before + rows, st.get('said'), bool(st.get('running')), now)
        return {'sessions': [s for s in out if s['to'] >= since],
                'recording': st.get('recording'), 'running': bool(st.get('running')), 'said': st.get('said')}

    def devices(self):
        """Every device the file has a rig of: {device: newest ts}."""
        return dict(self.query('SELECT device, MAX(ts) FROM rigs GROUP BY device'))

    @property
    def rigs(self):
        """{device: {}} — every device the recorder has held (bench_all_off's `units`)."""
        return {d: {} for d in self.devices()}

    @property
    def has_readings(self):
        """The devices recording now: a rig with readings younger than `recent_s`."""
        since = time.time() - RECENT_S
        return {d for d, in self.query('SELECT DISTINCT device FROM rigs WHERE readings > 0 AND ts >= ?', (since,))}

    def latest(self, device, at=None):
        """(ts, readings, {leaf: text}) of the device's rig at or before `at`, or None."""
        at = time.time() + 1 if at is None else at
        rows = self.query('SELECT ts, readings, state FROM rigs WHERE device=? AND ts<=? ORDER BY ts DESC LIMIT 1',
                          (device, at))
        if not rows:
            return None
        ts, readings, state = rows[0]
        return ts, readings, unpack(state)

    def nabs(self):
        """{device: NAB ALL state} from the agent's status (settings asked, good, learning, why)."""
        return self.status().get('nabs') or {}

    def settable(self, device):
        """The endpoint names NAB ALL asks this unit, by the agent's own rule — or None when it has not said."""
        names = (self.nabs().get(device) or {}).get('settings')
        return set(names) if isinstance(names, list) else None

    def fill(self, kind, doc):
        """Fill one capture slot on the bus — the contracts' rule first (capture_rule.publish_slot)."""
        try:
            import bus
            from apkaudio_contracts import capture_rule
            if not bus.available():
                return None
            return capture_rule.publish_slot(
                lambda topic, payload, retain: bus.publish_one(topic, payload, retain=retain, client_id='apkos-captures'),
                kind, doc)
        except Exception as err:                    # noqa: BLE001 — a lost broadcast is not a lost setup
            report.log('warn', f'⚠️  [CAPTURES] {kind} slot not filled: {err}')
            return None


STORE = Store()

_RUNNING = {'at': 0.0, 'running': False}


def agent_running(now=None):
    """Whether the recorder agent wrote its status lately (asked at most every 10 s)."""
    now = time.time() if now is None else now
    if now - _RUNNING['at'] > 10:
        _RUNNING.update(at=now, running=bool(STORE.status(now).get('running')))
    return _RUNNING['running']


def unit_of_write_topic(topic):
    """`visa/<Family>/<Model>/<Dev>` for a VISA unit's `…/Write`, else None (contracts unitOfWriteTopic)."""
    prefix = f'{os_topics.PROTOCOLS_ROOT}/visa/Device/'
    topic = str(topic).lstrip('/')
    if not (topic.startswith(prefix) and topic.endswith('/Write')):
        return None
    rest = topic[len(prefix):-len('/Write')]
    return 'visa/' + rest if rest.count('/') == 2 and all(rest.split('/')) else None


def gate(topic, command, by, ttl_s=None, running=None, correlation_id=None, trace=False):
    """(topic, payload) for a publish to `topic` (contracts gateUnitWrite): a VISA unit's
    `…/Write` goes through the gate; any other topic is returned unchanged."""
    device = unit_of_write_topic(topic)
    if device is None:
        return topic, command
    return write_to(device, command, by, ttl_s, running, correlation_id, trace)


def write_to(device, command, by, ttl_s=None, running=None, correlation_id=None, trace=False):
    """(topic, payload) for a write to a VISA unit, through the GPIB golden rule's one gate.

    The agent running: a request on RELAY_TOPIC, which it queues behind every exchange
    already in flight on that unit, sends first in line, and drops when not sendable
    within `ttl_s` (a catch-up after its moment is a wrong reading). The agent not
    running: the unit's own `…/Write` — no asker is talking to it then, so there is no
    exchange to collide with, and ⏻ ALL OFF must still reach the bench.

    WHO ASKED (ROAD-3616): with `correlation_id`, the unit's `/Reply` carries it back, so
    the asker matches its own answer by id — the relay passes it on, and the plugin's own
    `/Write` takes it as `{"command", "correlation_id"}`.

    DEBUG (🐞 Retry with debug, retry_debug.py): `trace=True` with an id adds `"trace": true`,
    and PLUGIN.VISA says that one exchange step by step on `<unit>/Trace/<id>`. Never by default."""
    trace = bool(trace and correlation_id)
    running = agent_running() if running is None else running
    if running:
        doc = {'device': device, 'command': command, 'by': by}
        if ttl_s is not None:
            doc['ttl_s'] = float(ttl_s)
        if correlation_id:
            doc['correlation_id'] = str(correlation_id)
        if trace:
            doc['trace'] = True
        return RELAY_TOPIC, json.dumps(doc)
    topic = f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write"
    if correlation_id:
        env = {'command': command, 'correlation_id': str(correlation_id)}
        if trace:
            env['trace'] = True
        return topic, json.dumps(env)
    return topic, command
