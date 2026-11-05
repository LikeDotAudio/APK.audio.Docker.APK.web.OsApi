# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🏷 Capture setups — what a recording device was set to, and why, said by a person (ROAD-3508).

The recorder (capture_recorder.py) keeps every read a device makes. A number
alone is not a measurement: 0.0123 is volts, amps or ohms depending on how the
meter was set, and nobody can tell later what the take was for. So the first
time a device that reports readings is recorded, the Recording display asks:

  name      what would you like to name it            ("Stage-left DMM")
  purpose   what are you doing with it                ("checking the PSU ripple"),
            or that there is no test yet               (test: null)
  settings  what it is set to — the configuration the device reported at that
            moment, confirmed or corrected by the person
  units     the unit of each of its readings          {"Reading/Value": "V DC"}

and keeps the answer here, timestamped. A setup is in force from its `ts`
until the next one for that device, so the rig the recorder kept at any moment
reads with the units and purpose that held then. A later answer never rewrites
an earlier one; the history is the record.

The store is one SQLite file BESIDE the recorder's own database (its
directory, `setups.sqlite`), so a bench that moves the recorder moves these
with it and there is no second path to configure.

Read and written by /api/os/captures/setup* (osapi/routes_capture_setups.py).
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
    """A setup as stored, or (None, why) when it cannot be one."""
    if not isinstance(doc, dict):
        return None, 'the body must be a JSON object'
    device = _text(doc.get('device'), 300)
    if not device:
        return None, 'device is required (the recorder\'s key, e.g. visa/DMM/34401A/DevttyUSB0)'
    name = _text(doc.get('name'))
    if not name:
        return None, 'name is required: what would you like to name it?'
    test = doc.get('test')
    test = _text(test) or None if test is not None else None
    purpose = _text(doc.get('purpose'))
    if not purpose and test is None and not doc.get('no_test'):
        return None, 'purpose is required: what are you doing with it? (or say there is no test yet)'
    return {
        'device': device,
        'name': name,
        'purpose': purpose,
        'test': test,
        'no_test': bool(doc.get('no_test')) and test is None,
        'settings': _mapping(doc.get('settings')),
        'units': _mapping(doc.get('units')),
        'by': _text(doc.get('by'), 120),
    }, ''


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
                import capture_recorder
                base = getattr(capture_recorder.RECORDER, 'database', None) or capture_recorder.DATABASE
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
