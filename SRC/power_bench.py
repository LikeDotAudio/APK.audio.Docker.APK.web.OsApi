# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🔋 The Power test's two tables, filled from the supplies and loads that answered.

Tests → Power drew eight PSUs and two DC loads with numbers typed into the
frame: 12.01 V at 1.42 A on "PSU 1 (Main VCC)", a load sinking 2.5 A off a
supply that only gave 1.42 A, every row `online`. Nothing on the bench had said
any of it (owner, 2026-11-07: "check the PSU that was found and use that data").

What the bench DOES say, on the bus, from PLUGIN.VISA:

    System/Protocols/visa/Device/Power/<model>/<dev>        presence document
    System/Protocols/visa/Device/Power/<model>/<dev>/Reading/<query>[/<leaf>]
    System/Protocols/visa/Device/Load/<model>/<dev>         …the same for loads

Today that is a 66000A mainframe at gpib7-30 holding eight modules of four
kinds (66101A 8 V/16 A, 66102A 20 V/7.5 A, 66103A 35 V/4.5 A, 66104A
60 V/2.5 A) and two 6060B electronic loads. This module listens there and
publishes, retained, the rows the frame's two OcaTables subscribe to:

    System/Protocols/test-bench/Tables/Power/PSU      one row per Power device
    System/Protocols/test-bench/Tables/Power/Loads    one row per Load device

(Until 2026-11-11 they were `APK.audio/Tests/Power/…`, which no frame subscribes
to: a frame hears Gui/# and System/#, so the page said "Waiting for the first
retained message" over two tables that were there all along — ROAD-3674.)

It asks nothing itself. While Tests → Power is OPEN, bench_asker.py asks the
units through the gate, one exchange at a time, and hands each answer here
(`heard`); every other reading arrives from the bus as before.

TRUST DECAYS (owner rule: unreachable is dead; nothing unverified for 5 min is
trusted). A unit whose presence was not restated for FRESH_S is `offline` and
keeps its last readings on show with their age. A reading older than FRESH_S is
shown with its age in the `read` column and the row says `stale` — a
measurement from last night is not this afternoon's measurement.

Several queries answer the same question (output state is both
`Get_Output_Status` and `module_settings/output`); the freshest one wins.
Tunables in config.ini [power_bench]; APKOS_POWER_BENCH_<KEY> wins.
"""

import configparser
import json
import os
import threading
import time
from datetime import datetime

import bus
import os_topics

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_POWER_BENCH_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('power_bench', key, fallback=fallback)


FRESH_S = float(_setting('fresh_s', '300'))
PUBLISH_EVERY_S = float(_setting('publish_every_s', '5'))
# Below this a load is idle: a few mA through a 60 A load is its offset, not a sink.
SINK_A = float(_setting('sink_a', '0.05'))

DEVICE_ROOT = f'{os_topics.PROTOCOLS_ROOT}/visa/Device'
PSU_TABLE = os_topics.test_bench('Tables', 'Power', 'PSU')
LOAD_TABLE = os_topics.test_bench('Tables', 'Power', 'Loads')
KINDS = {'Power': PSU_TABLE, 'Load': LOAD_TABLE}

# Which readings answer which column, freshest first among equals.
PSU_FIELDS = {
    'output': ('Get_Output_Status', 'Get_Output_State', 'module_settings/output'),
    'set_v': ('Get_Source_Voltage_Level_Immediate_Amplitude', 'Get_Voltage', 'module_settings/set_voltage'),
    'set_a': ('Get_Source_Current_Level_Immediate_Amplitude', 'Get_Current', 'module_settings/set_current'),
    'meas_v': ('Measure_Voltage', 'Meas_Voltage', 'module_settings/meas_voltage'),
    'meas_a': ('Measure_Current', 'Meas_Current', 'module_settings/meas_current'),
    'oper': ('Get_Status_Operation_Condition', 'module_settings/oper_condition'),
}
LOAD_FIELDS = {
    'mode': ('Measure_All/mode', 'Get_Mode'),
    'meas_v': ('Measure_All/voltage', 'Measure_Voltage'),
    'meas_a': ('Measure_All/current', 'Measure_Current'),
    'meas_w': ('Measure_All/power', 'Measure_Power'),
    'input': ('Get_Inp_Stat', 'Get_Input_Status', 'Get_Input_State'),
}

# STATus:OPERation:CONDition bits on the 66000 modules (and the 6060B).
OPER_CV = 1 << 8
OPER_CC = 1 << 10


def _num(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _ts(value):
    """A reading's `ts` ("2026-11-07T20:11:39.352Z") as epoch seconds, or None."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def _age(seconds):
    if seconds is None:
        return '—'
    if seconds < 90:
        return f'{int(seconds)} s ago'
    if seconds < 5400:
        return f'{int(seconds // 60)} min ago'
    if seconds < 172800:
        return f'{seconds / 3600:.1f} h ago'
    return f'{seconds / 86400:.1f} d ago'


def _fmt(value, unit, places):
    if value is None:
        return '—'
    return f'{round(value, places) + 0.0:.{places}f} {unit}'     # + 0.0: no "-0.0000" for noise


def _slot(dev):
    """`Dev730-5` → 5, so the mainframe's modules sort by slot."""
    tail = dev.rsplit('-', 1)
    return int(tail[1]) if len(tail) == 2 and tail[1].isdigit() else 0


def parse(topic):
    """(kind, model, dev, reading-or-'' ) for a Power/Load topic, else None."""
    prefix = DEVICE_ROOT + '/'
    if not topic.startswith(prefix):
        return None
    parts = topic[len(prefix):].split('/')
    if len(parts) < 3 or parts[0] not in KINDS:
        return None
    kind, model, dev = parts[:3]
    rest = parts[3:]
    if not rest:
        return kind, model, dev, ''
    if rest[0] == 'Reading' and len(rest) > 1:
        return kind, model, dev, '/'.join(rest[1:])
    return None


class Bench:
    """The last word of every Power and Load unit, and the two tables it makes."""

    def __init__(self, clock=time.time, publish=None):
        self.clock = clock
        self.publish = publish
        self.units = {}            # (kind, model, dev) -> {'presence': {...}, 'heard': t, 'readings': {name: (value, ts)}}
        self.lock = threading.Lock()
        self.sent = {}
        self.note = 'not started'

    def feed(self, topic, payload):
        where = parse(topic)
        if not where:
            return
        kind, model, dev, reading = where
        try:
            body = json.loads(payload)
        except (TypeError, ValueError):
            return
        if not isinstance(body, dict):
            return
        with self.lock:
            unit = self.units.setdefault((kind, model, dev), {'presence': None, 'heard': None, 'readings': {}})
            if not reading:
                unit['presence'] = body
                unit['heard'] = _num(body.get('verified_at')) or self.clock()
            elif 'value' in body:
                unit['readings'][reading] = (body.get('value'), _ts(body.get('ts')))
                unit['units'] = unit.get('units', {})
                unit['units'][reading] = body.get('unit') or ''

    def heard(self, kind, model, dev, reading, value, unit='', ts=None):
        """One answer the open page's asker (bench_asker.py) heard on the unit's `/Reply`."""
        if kind not in KINDS:
            return
        with self.lock:
            entry = self.units.setdefault((kind, model, dev), {'presence': None, 'heard': None, 'readings': {}})
            entry['readings'][reading] = (value, ts if ts is not None else self.clock())
            entry.setdefault('units', {})[reading] = unit or ''

    def _pick(self, unit, names):
        """The freshest of the readings that answer one column: (value, ts)."""
        best = (None, None)
        for name in names:
            got = unit['readings'].get(name)
            if got and got[0] is not None and (best[1] is None or (got[1] or 0) > best[1]):
                best = got
        return best

    def _row_state(self, unit, oldest, now):
        if unit['heard'] is None or now - unit['heard'] > FRESH_S:
            return 'offline'
        if oldest is None or now - oldest > FRESH_S:
            return 'stale'
        return 'online'

    def latest(self, unit, now):
        """The newest thing this unit said, whatever was asked: "Get_Output_Status = 0 · 4 s ago".

        The columns show the readings that answer them; this shows that the unit
        is being read at all, and what was read last (owner, 2026-11-07: "the
        reading that is happening gets displayed")."""
        stamped = [(t, name, value) for name, (value, t) in unit['readings'].items() if t]
        if not stamped:
            return '—'
        t, name, value = max(stamped)
        shown = str(value).strip()
        number = _num(shown)
        if number is not None and ('E' in shown.upper() or '.' in shown):
            shown = f'{number:.6g}'
        suffix = (unit.get('units') or {}).get(name, '')
        return f'{name} = {shown}{(" " + suffix) if suffix else ""} · {_age(now - t)}'

    def _common(self, kind, model, dev, unit):
        presence = unit['presence'] or {}
        return {
            'resource': presence.get('resource') or '—',
            'notes': presence.get('notes') or '',
            '_topic_prefix': f'{DEVICE_ROOT}/{kind}/{model}/{dev}',
        }

    def psu_row(self, model, dev, unit, now):
        got = {k: self._pick(unit, names) for k, names in PSU_FIELDS.items()}
        v, a = _num(got['meas_v'][0]), _num(got['meas_a'][0])
        output = _num(got['output'][0])
        oper = _num(got['oper'][0])
        measured_at = min((t for t in (got['meas_v'][1], got['meas_a'][1]) if t), default=None)
        state = self._row_state(unit, measured_at, now)
        if state == 'offline':
            status = 'NOT ANSWERING'
        elif output is None:
            status = 'OUTPUT ?'
        elif not output:
            status = 'OUTPUT OFF'
        elif oper is not None and int(oper) & OPER_CC:
            status = 'CC'
        elif oper is not None and int(oper) & OPER_CV:
            status = 'CV'
        else:
            status = 'OUTPUT ON'
        common = self._common('Power', model, dev, unit)
        return {
            'psu_id': f'Slot {_slot(dev)} · {model}' + (f' · {common["notes"].replace("Module ", "")}' if common['notes'] else ''),
            'output': '—' if output is None else ('ON' if output else 'OFF'),
            'voltage_set_v': _fmt(_num(got['set_v'][0]), 'V', 3),
            'current_limit_a': _fmt(_num(got['set_a'][0]), 'A', 4),
            'measured_v': _fmt(v, 'V', 4),
            'measured_a': _fmt(a, 'A', 5),
            'calculated_power_w': _fmt(v * a if v is not None and a is not None else None, 'W', 4),
            'status': status,
            'measured_age': _age(now - measured_at if measured_at else None),
            'latest_reading': self.latest(unit, now),
            'resource': common['resource'],
            '_row_state': state,
            '_topic_prefix': common['_topic_prefix'],
        }

    def load_row(self, model, dev, unit, now):
        got = {k: self._pick(unit, names) for k, names in LOAD_FIELDS.items()}
        v, a, w = (_num(got[k][0]) for k in ('meas_v', 'meas_a', 'meas_w'))
        measured_at = min((t for t in (got['meas_v'][1], got['meas_a'][1]) if t), default=None)
        state = self._row_state(unit, measured_at, now)
        modes = {'CURR': 'CC (constant current)', 'VOLT': 'CV (constant voltage)',
                 'RES': 'CR (constant resistance)', 'POW': 'CP (constant power)'}
        mode = str(got['mode'][0] or '').strip().upper()
        common = self._common('Load', model, dev, unit)
        return {
            'load_meter_id': f'{model} · {dev}',
            'mode': modes.get(mode[:4], mode or '—'),
            'input_voltage_v': _fmt(v, 'V', 3),
            'sink_current_a': _fmt(a, 'A', 4),
            'dissipated_power_w': _fmt(w if w is not None else (v * a if v is not None and a is not None else None), 'W', 4),
            # R = V/I only means something once the load is actually sinking.
            'equivalent_res_ohm': _fmt(v / a if v is not None and a is not None and abs(a) >= SINK_A else None, 'Ω', 2),
            'status': 'NOT ANSWERING' if state == 'offline' else ('SINKING' if a is not None and abs(a) >= SINK_A else 'IDLE'),
            'measured_age': _age(now - measured_at if measured_at else None),
            'latest_reading': self.latest(unit, now),
            'resource': common['resource'],
            '_row_state': state,
            '_topic_prefix': common['_topic_prefix'],
        }

    def tables(self):
        now = self.clock()
        with self.lock:
            units = sorted(self.units.items(), key=lambda kv: (kv[0][0], kv[0][2].rsplit('-', 1)[0], _slot(kv[0][2]), kv[0][1]))
            psu = [self.psu_row(model, dev, unit, now) for (kind, model, dev), unit in units if kind == 'Power']
            load = [self.load_row(model, dev, unit, now) for (kind, model, dev), unit in units if kind == 'Load']
        return {PSU_TABLE: psu, LOAD_TABLE: load}

    def flush(self):
        """Publish each table, retained, when its rows changed."""
        if self.publish is None:
            return
        for topic, rows in self.tables().items():
            body = json.dumps(rows, sort_keys=True)
            if self.sent.get(topic) != body:
                self.publish(topic, body, True)
                self.sent[topic] = body

    def status(self):
        with self.lock:
            counts = {k: sum(1 for key in self.units if key[0] == k) for k in KINDS}
        return {'note': self.note, 'power': counts['Power'], 'load': counts['Load']}


BENCH = Bench()
_started = [False]


def start():
    """Listen and keep both tables published. Never raises; idempotent."""
    bench = BENCH
    if _started[0]:
        return bench.status()
    _started[0] = True
    if not bus.available():
        bench.note = 'paho-mqtt is not installed — the Power tables stay empty'
        return bench.status()
    try:
        client = bus.client(f'apkos-power-bench-{os.getpid()}')
        filters = [(f'{DEVICE_ROOT}/{kind}/#', 0) for kind in KINDS]
        client.on_connect = lambda c, *_a: c.subscribe(filters)
        client.on_message = lambda _c, _u, m: bench.feed(m.topic, m.payload)
        client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        client.loop_start()
        bench.publish = lambda topic, payload, retain: client.publish(topic, payload, qos=0, retain=retain)
        bench.note = f'listening on {DEVICE_ROOT}/{{Power,Load}}/#'
    except Exception as err:                        # noqa: BLE001
        bench.note = f'broker did not take the subscription: {err}'
        return bench.status()

    def _loop():
        while True:
            time.sleep(PUBLISH_EVERY_S)
            try:
                bench.flush()
            except Exception as err:                # noqa: BLE001
                bench.note = f'publish failed: {err}'

    threading.Thread(target=_loop, name='power-bench', daemon=True).start()
    return bench.status()
