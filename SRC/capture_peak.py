# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📼➔🌌 The recordings as a Scanalyzer corpus — one `.PEAK`-shaped record per recorded leaf.

The Scanalyzer (SCANALYZER.Like.audio) reads a corpus of `.PEAK` records: one
per audio file, grouped `metadata` / `classification` / `ucs` / … . The capture
recorder (the CAPTURE.Recorder agent, ROAD-3532) keeps every device's data as rows. This turns
those rows into records the Scanalyzer opens as they are, so every tab — the
cloud, 2D, 4D, the scope bar, search — reads the recordings beside (or instead
of) a sample library:

  one record per (device, leaf) that was ever recorded — readings, NAB ALL
  settings (`Nab/<command>`, expanded from the one snapshot row), every other
  leaf the rigs hold (retained documents that never arrive as a live read),
  plus one `Screen` record per device that sent screen shots.

  metadata        name `<device> › <leaf>`, folder = device, sub = leaf,
                  length_seconds = how long it was recorded for. No audio file:
                  `path` is the recorder's own `captures/<device>/<leaf>`.
  classification  group = protocol (visa, dante, …), subgroup = device.
  ucs             category RECORDING, subcategory = the device — the scope bar
                  narrows to one device with one chip.
  recording       the data itself: count, first/last time, the value now, and
                  for a numeric leaf min/max/mean/std/first/last + `series`, the
                  whole span cut into `points` buckets of [ts, mean, min, max];
                  for a text leaf the distinct values and its `changes` [ts, text];
                  the attention it raised; for Screen, the pictures with their URLs.

Nothing is invented to fill an audio field: a recording has no pitch, so it has
no `musicality`, and the axes read it as absent.

Reads the database on its own read-only connection (WAL lets it read while the
recorder writes), so a big export never holds the recorder's lock.
"""

import json
import math
import sqlite3
import struct
import zlib

import capture_store

ANALYZER = 'capture-recorder/peak-1'
CATEGORY = 'RECORDING'
SEP = ' › '
MAX_CHANGES = 200       # a text leaf's newest changes kept on the record
MAX_DISTINCT = 50       # distinct text values listed (the count is always exact)
MAX_PICTURES = 200      # a device's newest screen shots listed
SCREEN_URL = '/api/os/captures/screen?sha={sha}&as=png'


def value_of(text):
    """(number or None, the value as text, unit or None) of one stored payload.

    `{"value": "+1.5E-03", "unit": "s"}` (NAB ALL), `{"origin":…, "value": "1"}`
    (a reading envelope), `+1.00000000E+00`, `"VOLT"`, `IMM`, `42`.
    """
    if text is None:
        return None, None, None
    raw, unit = text, None
    stripped = text.strip()
    if stripped[:1] in '{["' or stripped[:1].isdigit() or stripped[:1] in '+-.':
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        else:
            if isinstance(parsed, dict):
                if 'value' in parsed:
                    unit = parsed.get('unit') or None
                    parsed = parsed['value']
                elif 'raw' in parsed:           # a /Reply envelope: what the device said
                    parsed = parsed['raw']
            if isinstance(parsed, bool):
                return float(parsed), str(parsed).lower(), unit
            if isinstance(parsed, (int, float)):
                return (float(parsed) if math.isfinite(parsed) else None), str(parsed), unit
            if isinstance(parsed, str):
                raw = parsed
            elif parsed is not None:
                return None, json.dumps(parsed, sort_keys=True)[:400], unit
    s = str(raw).strip().strip('"')
    try:
        n = float(s)
    except ValueError:
        return None, s, unit
    return (n if math.isfinite(n) else None), s, unit


class Leaf:
    """One (device, leaf)'s running summary; nothing per-sample is kept but the buckets."""

    __slots__ = ('n', 'first_ts', 'last_ts', 'last_text', 'unit', 'nn', 'mn', 'mx', 'sum', 'sq',
                 'first', 'last', 'buckets', 'distinct', 'changes', 'attention')

    def __init__(self):
        self.n = 0
        self.first_ts = self.last_ts = None
        self.last_text = self.unit = None
        self.nn, self.mn, self.mx, self.sum, self.sq = 0, math.inf, -math.inf, 0.0, 0.0
        self.first = self.last = None
        self.buckets = {}
        self.distinct = {}
        self.changes = []
        self.attention = []

    def add(self, ts, text, grid):
        number, shown, unit = value_of(text)
        self.n += 1
        if self.first_ts is None or ts < self.first_ts:
            self.first_ts = ts
        if self.last_ts is None or ts >= self.last_ts:
            self.last_ts = ts
            changed = shown != self.last_text
            self.last_text = shown
            if unit:
                self.unit = unit
            if number is None and changed:
                self.changes.append([ts, shown])
                if len(self.changes) > MAX_CHANGES * 2:
                    del self.changes[:-MAX_CHANGES]
            if number is not None:
                self.last = number
        if shown is not None and (shown in self.distinct or len(self.distinct) < 10000):
            self.distinct[shown] = self.distinct.get(shown, 0) + 1
        if number is None:
            return
        self.nn += 1
        if self.first is None:
            self.first = number
        self.mn, self.mx = min(self.mn, number), max(self.mx, number)
        self.sum += number
        self.sq += number * number
        b = grid(ts)
        cell = self.buckets.get(b)
        if cell is None:
            self.buckets[b] = [ts, 1, number, number, number]
        else:
            cell[0] += ts
            cell[1] += 1
            cell[2] += number
            cell[3] = min(cell[3], number)
            cell[4] = max(cell[4], number)


def build(reads, rigs, attention, screens, points=48, span=None):
    """The corpus from row iterables.

    reads      (ts, device, leaf, value)
    rigs       (ts, device, state)   state as stored (capture_store.unpack reads every form)
    attention  (ts, device, leaf, word, was)
    screens    (ts, device, sha, format, bytes)
    span       (first, last) of the whole window, for the shared time grid; None = 0..1
    """
    t0, t1 = span if span else (0.0, 1.0)
    width = max((t1 - t0) / max(1, points), 1e-9)

    def grid(ts):
        return min(points - 1, max(0, int((ts - t0) / width)))

    leaves = {}

    def leaf(device, name):
        key = (device, name)
        found = leaves.get(key)
        if found is None:
            found = leaves[key] = Leaf()
        return found

    for ts, device, name, value in reads:
        if name == 'Nab' and value:
            try:
                snap = json.loads(value)
            except ValueError:
                snap = None
            if isinstance(snap, dict) and isinstance(snap.get('leaves'), dict):
                for sub, text in snap['leaves'].items():
                    leaf(device, sub).add(ts, text, grid)
                continue
        leaf(device, name).add(ts, value, grid)

    rig_only = set()
    # a rig holds every leaf the device has, retained ones too — those never arrive
    # as a live read. A leaf a read already covers is not counted twice.
    for ts, device, state in rigs:
        try:
            rig = capture_store.unpack(state)     # protobuf snapshot, or the JSON rows from before ROAD-3532
        except (ValueError, zlib.error, IndexError, struct.error):
            continue
        if not isinstance(rig, dict):
            continue
        for name, text in rig.items():
            key = (device, name)
            known = leaves.get(key)
            if known is not None and key not in rig_only:
                continue
            if known is None:
                known = leaf(device, name)
                rig_only.add(key)
            if known.n == 0 or known.last_text != value_of(text)[1]:
                known.add(ts, text, grid)

    for ts, device, name, word, was in attention:
        leaf(device, name).attention.append({'ts': ts, 'word': word, 'was': was})

    pictures = {}
    for ts, device, sha, fmt, size in screens:
        pictures.setdefault(device, []).append({'ts': ts, 'sha': sha, 'format': fmt, 'bytes': size,
                                                'url': SCREEN_URL.format(sha=sha)})

    records = [record(device, name, lf, t0, width) for (device, name), lf in leaves.items() if lf.n or lf.attention]
    for device, shots in pictures.items():
        records.append(screen_record(device, shots))
    records.sort(key=lambda r: r['metadata']['name'])
    return records


def _base(device, name, first_ts, last_ts, kind):
    protocol = device.split('/', 1)[0]
    length = (last_ts - first_ts) if first_ts is not None and last_ts is not None else 0.0
    return {
        'metadata': {
            'analyzer_version': ANALYZER,
            'name': f'{device}{SEP}{name}',
            'folder': device,
            'sub': name,
            'path': f'captures/{device}/{name}',
            'length_seconds': round(length, 3),
            'source': 'recording',
        },
        'classification': {
            'group': protocol,
            'subgroup': device,
            'timbre': kind,
            'reason': [f'recorded by the capture recorder ({kind})'],
        },
        'ucs': {'category': CATEGORY, 'subcategory': device, 'confidence': 1.0},
    }


def record(device, name, lf, t0, width):
    numeric = lf.nn > 0 and lf.nn >= lf.n / 2
    kind = 'numeric' if numeric else 'text'
    out = _base(device, name, lf.first_ts, lf.last_ts, kind)
    rec = {
        'device': device, 'leaf': name, 'kind': kind, 'unit': lf.unit,
        'count': lf.n, 'first_ts': lf.first_ts, 'last_ts': lf.last_ts,
        'now': lf.last_text,
        'rate_per_min': round(lf.n / ((lf.last_ts - lf.first_ts) / 60), 3)
        if lf.n > 1 and lf.last_ts > lf.first_ts else None,
        'distinct': len(lf.distinct),
        'attention': lf.attention,
    }
    if lf.nn:
        mean = lf.sum / lf.nn
        var = max(0.0, lf.sq / lf.nn - mean * mean)
        rec.update({
            'numeric_count': lf.nn, 'min': lf.mn, 'max': lf.mx, 'mean': mean, 'std': math.sqrt(var),
            'first': lf.first, 'last': lf.last, 'drift': (lf.last - lf.first) if lf.first is not None else None,
            'bucket_seconds': width,
            'series': [[c[0] / c[1], c[2] / c[1], c[3], c[4]] for _, c in sorted(lf.buckets.items())],
        })
    if not numeric or not lf.nn:
        top = sorted(lf.distinct.items(), key=lambda kv: -kv[1])[:MAX_DISTINCT]
        rec['values'] = [{'text': t, 'count': n} for t, n in top]
        rec['changes'] = lf.changes[-MAX_CHANGES:]
    out['recording'] = rec
    return out


def screen_record(device, shots):
    shots.sort(key=lambda s: s['ts'])
    out = _base(device, 'Screen', shots[0]['ts'], shots[-1]['ts'], 'pictures')
    out['recording'] = {
        'device': device, 'leaf': 'Screen', 'kind': 'pictures', 'count': len(shots),
        'first_ts': shots[0]['ts'], 'last_ts': shots[-1]['ts'],
        'now': shots[-1]['url'], 'distinct': len({s['sha'] for s in shots}),
        'pictures': shots[-MAX_PICTURES:], 'attention': [],
    }
    return out


def export(database, since=0.0, until=None, device='', points=48, readings_only=True):
    """The corpus straight from the recorder's SQLite file, read-only."""
    db = sqlite3.connect(f'file:{database}?mode=ro', uri=True, timeout=10)
    try:
        until = until if until is not None else 4e9
        where, args = 'ts>=? AND ts<=?', [since, until]
        if device:
            where += ' AND (device=? OR device LIKE ?)'
            args += [device, device.rstrip('/') + '/%']
        if readings_only:
            where += (" AND device IN (SELECT DISTINCT device FROM rigs WHERE readings>0)")
        lo, hi = db.execute(f'SELECT MIN(ts), MAX(ts) FROM rigs WHERE {where}', args).fetchone()
        rlo, rhi = db.execute(f'SELECT MIN(ts), MAX(ts) FROM reads WHERE {where}', args).fetchone()
        ends = [t for t in (lo, rlo) if t is not None], [t for t in (hi, rhi) if t is not None]
        span = (min(ends[0]), max(ends[1])) if ends[0] and ends[1] else None
        records = build(
            db.execute(f'SELECT ts, device, leaf, value FROM reads WHERE {where}', args),
            db.execute(f'SELECT ts, device, state FROM rigs WHERE {where} ORDER BY ts', args),
            db.execute(f'SELECT ts, device, leaf, word, was FROM attention WHERE {where}', args),
            db.execute(f'SELECT ts, device, sha, format, bytes FROM screens WHERE {where}', args),
            points=points, span=span)
        return {'analyzer_version': ANALYZER, 'span': span, 'points': points, 'records': records}
    finally:
        db.close()
