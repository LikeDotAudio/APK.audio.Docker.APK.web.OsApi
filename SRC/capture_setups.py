# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🏷 Capture setups — what a recording device is, set to and for (ROAD-3508).

The recorder (the CAPTURE.Recorder agent, ROAD-3532) keeps every read a device makes, and NAB ALL
puts every setting it can read into the same snapshot (`Nab/<command>`). So
nothing here has to be ASKED: what a meter was set to is in its rig, and the
unit of each reading is worked out —

  1. the unit the device said with the reading,
  2. else the unit its model's library file gives that command (`returns.unit`),
  3. else the unit of the function it was set to (`Nab/Get_Func` = VOLT -> V).

What a person MAY add, and is kept here timestamped, is what only a person
knows:

  name      what they call it             ("Stage-left DMM"; default: family,
                                           model and port — never two the same)
  purpose   what they are doing with it   ("checking the PSU ripple")
  units     a unit they correct           {"Reading/Value": "V AC"}
  aliases   what each value IS measuring  {"Reading/RoundRobin/VOLT": "Rail +12 V"}
            (default: auto_alias of the leaf — the Capture Timeline lanes)

A save carries forward every field it does not send: renaming the device keeps
its aliases and units, naming one value keeps the device's name. `aliases`
merges into the ones in force ('' forgets one), so lanes are named one by one.

A setup is in force from its `ts` until the next one for that device. A later
answer never rewrites an earlier one; the history is the record.

The store is one SQLite file BESIDE the recorder's own database (its
directory, `setups.sqlite`). Read and written by /api/os/captures/setup* and
/api/os/captures/recording (osapi/routes_capture_setups.py).
"""

import json
import os
import sqlite3
import threading
import time

FILE_NAME = 'setups.sqlite'
MAX_TEXT = 500           # a name or purpose is a sentence, not a document
MAX_ENTRIES = 500        # settings / units per setup


def _text(value, limit=MAX_TEXT):
    return str(value if value is not None else '').strip()[:limit]


def _mapping(value):
    """A {key: text} object from what the page sent; anything else is empty."""
    if not isinstance(value, dict):
        return {}
    out = {}
    for k, v in list(value.items())[:MAX_ENTRIES]:
        key = _text(k, 300)
        if key:
            out[key] = _text(v if not isinstance(v, (dict, list)) else json.dumps(v), 2000)
    return out


def clean(doc):
    """A setup as stored, or (None, why) when it cannot be one. Only the device is required."""
    if not isinstance(doc, dict):
        return None, 'the body must be a JSON object'
    device = _text(doc.get('device'), 300)
    if not device:
        return None, 'device is required (the recorder\'s key, e.g. visa/DMM/34401A/DevttyUSB0)'
    test = doc.get('test')
    test = _text(test) or None if test is not None else None
    return {
        'device': device,
        'name': _text(doc.get('name')),
        'purpose': _text(doc.get('purpose')),
        'test': test,
        'settings': _mapping(doc.get('settings')),
        'units': _mapping(doc.get('units')),
        'aliases': _mapping(doc.get('aliases')),
        'by': _text(doc.get('by'), 120),
    }, ''


# SCPI's own function words (wire constants) and the unit a reading has under each.
FUNCTION_UNITS = (
    ('VOLT:AC', 'V AC'), ('VOLT', 'V'), ('CURR:AC', 'A AC'), ('CURR', 'A'),
    ('FRES', 'Ω'), ('RES', 'Ω'), ('FREQ', 'Hz'), ('PER', 's'),
    ('TEMP', '°C'), ('CAP', 'F'), ('CONT', 'Ω'), ('DIOD', 'V'),
)
TRANSPORT_LEAVES = ('Read', 'Write', 'Reply')     # the raw wire, not what the device is
CARRIED = ('name', 'purpose', 'test', 'settings', 'units', 'aliases')   # kept when a save leaves them out


def auto_alias(leaf):
    """What a value is called before a person names it: the leaf's last words.

    `Reading/module_settings/meas_voltage` -> `meas voltage`,
    `Nab/Get_Frequency_Aperture` -> `Frequency Aperture`, `Reading/RoundRobin/VOLT` -> `VOLT`."""
    tail = leaf.rsplit('/', 1)[-1]
    if tail in ('value', 'Value') and leaf.count('/') >= 2:
        tail = leaf.split('/')[-2] + ' ' + tail
    if tail.startswith('Get_'):
        tail = tail[4:]
    return tail.replace('_', ' ').strip() or leaf


def auto_name(device):
    """`visa/DMM/34401A/DevttyUSB3` -> `DMM 34401A · ttyUSB3`: the port or serial
    makes it unique, so two of the same meter are never both "DMM 34401A"."""
    parts = device.split('/')
    if len(parts) >= 4:
        tail = parts[-1][3:] if parts[-1].startswith('Dev') else parts[-1]
        return f'{parts[1]} {parts[2]} · {tail}'
    return '/'.join(parts[1:]) or device


def leaf_doc(text):
    """(value, unit) of a stored leaf: a {value, unit} document, a {raw} reply, or the text."""
    try:
        v = json.loads(text)
    except (TypeError, ValueError):
        return str(text if text is not None else ''), ''
    if isinstance(v, dict) and 'value' in v:
        value = v['value']
        return (value if isinstance(value, str) else json.dumps(value)), str(v.get('unit') or '')
    if isinstance(v, dict) and 'raw' in v:
        return str(v['raw']), ''
    return (v if isinstance(v, str) else json.dumps(v)), ''


def function_unit(word):
    word = str(word or '').strip().strip('"').upper().replace('"', '')
    for prefix, unit in FUNCTION_UNITS:
        if word.startswith(prefix):
            return unit
    return ''


def units(rig, endpoints=None, given=None):
    """{leaf: unit} for every reading and setting in a rig — by the rule in the module text."""
    endpoints = endpoints or {}
    library = {}
    for verb in ('get', 'nab'):
        for name, ep in (endpoints.get(verb) or {}).items():
            unit = (ep.get('returns') or {}).get('unit')
            if unit:
                library.setdefault(name, str(unit))
    func = ''
    for leaf in ('Nab/Get_Func', 'Reading/Get_Func'):
        if leaf in rig:
            func = function_unit(leaf_doc(rig[leaf])[0])
            break
    out = {}
    for leaf, text in rig.items():
        if not (leaf.startswith('Reading/') or leaf.startswith('Nab/')):
            continue
        command = leaf.split('/', 1)[1]
        own = leaf_doc(text)[1]
        unit = (given or {}).get(leaf) or own or library.get(command)
        if not unit and leaf.startswith('Reading/') and not command.startswith(('Get_', 'Read_IDN')):
            unit = func                   # a measured value reads in the function's unit
        if unit:
            out[leaf] = unit
    return out


class Store:
    def __init__(self, path):
        self.path = path
        self._db = None
        self._lock = threading.Lock()

    def _open(self):
        if self._db is None:
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
            self._db = sqlite3.connect(self.path, check_same_thread=False)
            self._db.execute('CREATE TABLE IF NOT EXISTS setups (ts REAL NOT NULL, device TEXT NOT NULL, doc TEXT NOT NULL)')
            self._db.execute('CREATE INDEX IF NOT EXISTS setups_device_ts ON setups (device, ts)')
            self._db.commit()
        return self._db

    def save(self, doc, now=None):
        """Store one answer; returns (setup, '') or (None, why)."""
        setup, why = clean(doc)
        if setup is None:
            return None, why
        setup['ts'] = float(now if now is not None else time.time())
        before = self.at(setup['device'], setup['ts'])
        for key in CARRIED:
            if before and key not in doc and key in before:
                setup[key] = before[key]
        # aliases are named one value at a time: a save adds to the map, '' forgets one
        merged = dict((before or {}).get('aliases') or {}) if 'aliases' in doc else setup['aliases']
        merged.update(setup['aliases'])
        setup['aliases'] = {leaf: alias for leaf, alias in merged.items() if alias}
        with self._lock:
            db = self._open()
            db.execute('INSERT INTO setups (ts, device, doc) VALUES (?, ?, ?)',
                       (setup['ts'], setup['device'], json.dumps(setup)))
            db.commit()
        return setup, ''

    def history(self, device, limit=200):
        with self._lock:
            rows = self._open().execute(
                'SELECT doc FROM setups WHERE device=? ORDER BY ts DESC LIMIT ?', (device, limit)).fetchall()
        return [json.loads(d) for (d,) in rows]

    def at(self, device, ts):
        """The setup in force at `ts` (the last one at or before it), or None."""
        with self._lock:
            row = self._open().execute(
                'SELECT doc FROM setups WHERE device=? AND ts<=? ORDER BY ts DESC LIMIT 1', (device, ts)).fetchone()
        return json.loads(row[0]) if row else None

    def latest(self):
        """{device: its newest setup}."""
        with self._lock:
            rows = self._open().execute(
                'SELECT s.doc FROM setups s JOIN (SELECT device, MAX(ts) AS ts FROM setups GROUP BY device) m '
                'ON s.device = m.device AND s.ts = m.ts').fetchall()
        out = {}
        for (d,) in rows:
            doc = json.loads(d)
            out[doc['device']] = doc
        return out


_STORE = None


def store(recorder=None):
    """The one store, beside the recorder's database (or its fallback)."""
    global _STORE
    if _STORE is None:
        base = getattr(recorder, 'database', None)
        if not base:
            try:
                import capture_store
                base = getattr(capture_store.STORE, 'database', None) or capture_store.DATABASE
            except Exception:  # noqa: BLE001 — no recorder: keep setups in the user's cache
                base = None
        directory = os.path.dirname(base) if base else os.path.join(os.path.expanduser('~'), '.cache', 'apkaudio')
        path = os.path.join(directory, FILE_NAME)
        try:
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, '.write-test'), 'w'):
                pass
            os.remove(os.path.join(directory, '.write-test'))
        except OSError:
            path = os.path.join(os.path.expanduser('~'), '.cache', 'apkaudio', FILE_NAME)
        _STORE = Store(path)
    return _STORE
