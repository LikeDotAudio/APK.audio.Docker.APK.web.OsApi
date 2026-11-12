# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/captures (alias /api/captures) — what the capture recorder kept (ROAD-3508).

The recorder is the CAPTURE.Recorder agent (PODS/POD.THICK/CAPTURE.Recorder, ROAD-3532);
these routes read its SQLite file, read-only, through capture_store.py.

    GET /api/captures                         the recorder's state + every device it holds
    GET /api/captures/rigs?device=&since=      one device's rigs over time: [{ts, readings}]
    GET /api/captures/rig?device=&ts=          the whole rig as it was at ts (the last one at or before it)
    GET /api/captures/reads?device=&since=&leaf=   the live reads themselves
    GET /api/captures/sessions?since=&until=   when RECORD was on: [{from, to, open, why}] (ROAD-3744)
    GET /api/captures/attention?since=         attention items, newest first
    GET /api/captures/selftests?device=&full=1  the unit's hourly self-tests and calibration, newest
                                                 first — never pruned (owner, 2026-11-07); no device: the
                                                 newest of every unit
    GET /api/captures/observations?since=&bucket=   capture counts per time bucket, for the TimeLine
    GET /api/captures/timeline?since=&match=&readings=1   every device's rig times, for the Recording display
    GET /api/captures/screens?device=&since=&until=   a device's screen shots
    GET /api/captures/screen?sha=&as=png         the picture itself (as=png converts a TIFF)
    GET /api/captures/peak?since=&until=&device=&points=&all=1   the recordings as a Scanalyzer
                                                 corpus: one .PEAK record per recorded leaf (capture_peak.py)

Under /api/os/ because the portal (:8080) and the gateway already forward that
prefix to OsApi; /api/captures* answers the same on OsApi itself.

`since` / `until` are epoch seconds, or negative seconds from now (`since=-600`).
`limit` caps a list (default 2000, at most 20000).
"""

import json
import time

from osapi.context import capture_store
from osapi.routing import GET


def _arg(qs, name, default=''):
    return (qs.get(name) or [default])[0]


def _time(qs, name, default):
    raw = _arg(qs, name)
    if raw == '':
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return time.time() + value if value < 0 else value


def _limit(qs):
    try:
        return max(1, min(20000, int(_arg(qs, 'limit', '2000'))))
    except ValueError:
        return 2000


def _recorder(self):
    if capture_store is None:
        self.send_json({'error': 'the capture recorder is not available'}, 501)
        return None
    return capture_store.STORE


@GET.route('/api/os/captures', '/api/captures')
def get_captures(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    rows = rec.query('SELECT device, COUNT(*), MIN(ts), MAX(ts), MAX(readings) FROM rigs GROUP BY device ORDER BY device')
    devices = [{'device': d, 'rigs': n, 'first': first, 'last': last, 'readings': r} for d, n, first, last, r in rows]
    return self.send_json({'recorder': rec.status(), 'devices': devices})


@GET.route('/api/os/captures/rigs', '/api/captures/rigs')
def get_capture_rigs(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    device = _arg(qs, 'device')
    since, until = _time(qs, 'since', 0), _time(qs, 'until', time.time() + 1)
    rows = rec.query('SELECT ts, readings FROM rigs WHERE device=? AND ts>=? AND ts<=? ORDER BY ts DESC LIMIT ?',
                     (device, since, until, _limit(qs)))
    return self.send_json({'device': device, 'rigs': [{'ts': ts, 'readings': r} for ts, r in reversed(rows)]})


@GET.route('/api/os/captures/rig', '/api/captures/rig')
def get_capture_rig(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    device = _arg(qs, 'device')
    at = _time(qs, 'ts', time.time() + 1)
    rows = rec.query('SELECT ts, readings, state FROM rigs WHERE device=? AND ts<=? ORDER BY ts DESC LIMIT 1',
                     (device, at))
    if not rows:
        return self.send_json({'device': device, 'error': 'no rig at or before that time'}, 404)
    ts, readings, state = rows[0]
    rig = capture_store.unpack(state)
    # the same rig as the Recording page reads it: settings, readings, each with its unit,
    # under the name and purpose in force at that moment
    from osapi import routes_capture_setups as setups
    view = setups.describe(device, rig, setups._store().at(device, ts + 1e-3), setups._library(), rec.settable(device))
    return self.send_json({'device': device, 'ts': ts, 'readings': readings, 'rig': rig, 'view': view})


@GET.route('/api/os/captures/reads', '/api/captures/reads')
def get_capture_reads(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    device, leaf = _arg(qs, 'device'), _arg(qs, 'leaf')
    since = _time(qs, 'since', time.time() - 600)
    sql = 'SELECT ts, leaf, value FROM reads WHERE device=? AND ts>=?'
    args = [device, since]
    if leaf:
        sql += ' AND leaf=?'
        args.append(leaf)
    rows = rec.query(sql + ' ORDER BY ts DESC LIMIT ?', (*args, _limit(qs)))
    return self.send_json({'device': device, 'reads': [{'ts': t, 'leaf': lf, 'value': v} for t, lf, v in reversed(rows)]})


@GET.route('/api/os/captures/sessions', '/api/captures/sessions')
def get_capture_sessions(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    return self.send_json(rec.sessions(_time(qs, 'since', time.time() - 86400), _time(qs, 'until', time.time() + 1)))


@GET.route('/api/os/captures/selftests', '/api/captures/selftests')
def get_capture_selftests(self, path, qs):
    """Every hour's self-test verdict and calibration (last calibrated, days since, count)."""
    rec = _recorder(self)
    if rec is None:
        return None
    device, full = _arg(qs, 'device'), _arg(qs, 'full') in ('1', 'true')
    cols = 'hour, device, verdict, calibrated, since_days, cal_count' + (', doc' if full else '')
    if device:
        rows = rec.query(f'SELECT {cols} FROM selftests WHERE device=? ORDER BY hour DESC LIMIT ?',
                         (device, _limit(qs)))
    else:  # the newest of every unit
        rows = rec.query(f'SELECT {cols} FROM selftests s WHERE hour = (SELECT MAX(hour) FROM selftests '
                         f'WHERE device = s.device) ORDER BY device')
    out = []
    for r in rows:
        row = {'hour': r[0], 'device': r[1], 'verdict': r[2], 'calibrated': r[3], 'since_days': r[4], 'count': r[5]}
        if full:
            try:
                row['report'] = json.loads(r[6])
            except ValueError:
                row['report'] = r[6]
        out.append(row)
    return self.send_json({'device': device or None, 'selftests': out})


@GET.route('/api/os/captures/attention', '/api/captures/attention')
def get_capture_attention(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    since = _time(qs, 'since', time.time() - 86400)
    rows = rec.query('SELECT ts, device, leaf, word, was FROM attention WHERE ts>=? ORDER BY ts DESC LIMIT ?',
                     (since, _limit(qs)))
    return self.send_json({'attention': [{'ts': t, 'device': d, 'leaf': lf, 'word': w, 'was': was}
                                         for t, d, lf, w, was in rows]})


@GET.route('/api/os/captures/observations', '/api/captures/observations')
def get_capture_observations(self, path, qs):
    rec = _recorder(self)
    if rec is None:
        return None
    since = _time(qs, 'since', time.time() - 86400)
    try:
        bucket = max(1.0, float(_arg(qs, 'bucket', '300')))
    except ValueError:
        bucket = 300.0
    rows = rec.query('SELECT CAST(ts / ? AS INTEGER) * ?, COUNT(*), COUNT(DISTINCT device) FROM rigs '
                     'WHERE ts>=? GROUP BY 1 ORDER BY 1', (bucket, bucket, since))
    attention = rec.query('SELECT CAST(ts / ? AS INTEGER) * ?, COUNT(*) FROM attention WHERE ts>=? GROUP BY 1',
                          (bucket, bucket, since))
    flagged = {b: n for b, n in attention}
    return self.send_json({'bucket': bucket, 'observations': [
        {'ts': b, 'rigs': n, 'devices': d, 'attention': flagged.get(b, 0)} for b, n, d in rows]})


@GET.route('/api/os/captures/timeline', '/api/captures/timeline')
def get_capture_timeline(self, path, qs):
    """Every device's rig times in one answer, for drawing timelines.

    `match=` keeps devices whose key contains it, or any of a comma list (case-insensitive);
    `readings=1` keeps only devices that report readings (meters, scopes, supplies).
    """
    rec = _recorder(self)
    if rec is None:
        return None
    since = _time(qs, 'since', time.time() - 3600)
    match = [m.strip() for m in _arg(qs, 'match').lower().split(',') if m.strip()]
    only_readings = _arg(qs, 'readings') in ('1', 'true', 'yes')
    rows = rec.query('SELECT device, ts, readings FROM rigs WHERE ts>=? ORDER BY device, ts LIMIT ?',
                     (since, _limit(qs) * 10))
    lanes = {}
    for device, ts, readings in rows:
        if match and not any(m in device.lower() for m in match):
            continue
        if only_readings and not readings:
            continue
        lanes.setdefault(device, []).append(ts)
    flagged = rec.query('SELECT device, ts, word FROM attention WHERE ts>=? ORDER BY ts', (since,))
    attention = {}
    for device, ts, word in flagged:
        if device in lanes or not (match or only_readings):
            attention.setdefault(device, []).append({'ts': ts, 'word': word})
    return self.send_json({'since': since, 'now': time.time(), 'lanes': lanes, 'attention': attention})


@GET.route('/api/os/captures/screens', '/api/captures/screens')
def get_capture_screens(self, path, qs):
    """One device's screen shots: [{ts, sha, format, bytes}], oldest first; `until=` for the one at a moment."""
    rec = _recorder(self)
    if rec is None:
        return None
    device = _arg(qs, 'device')
    since, until = _time(qs, 'since', 0), _time(qs, 'until', time.time() + 1)
    rows = rec.query('SELECT ts, sha, format, bytes FROM screens WHERE device=? AND ts>=? AND ts<=? '
                     'ORDER BY ts DESC LIMIT ?', (device, since, until, _limit(qs)))
    return self.send_json({'device': device, 'screens': [
        {'ts': t, 'sha': sha, 'format': f, 'bytes': n} for t, sha, f, n in reversed(rows)]})


IMAGE_TYPES = {'bmp': 'image/bmp', 'png': 'image/png', 'jpeg': 'image/jpeg', 'gif': 'image/gif', 'tiff': 'image/tiff'}


@GET.route('/api/os/captures/screen', '/api/captures/screen')
def get_capture_screen(self, path, qs):
    """The picture itself, by its sha256, with its own content type."""
    rec = _recorder(self)
    if rec is None:
        return None
    rows = rec.query('SELECT format, data FROM blobs WHERE sha=?', (_arg(qs, 'sha'),))
    if not rows:
        return self.send_json({'error': 'no such picture'}, 404)
    fmt, data = rows[0]
    body = bytes(data)
    # ?as=png: a TIFF (the 54641D's) as a PNG a browser can draw; anything the
    # converter cannot read is served as it was stored.
    if _arg(qs, 'as') == 'png':
        try:
            import screen_image
            body, fmt = screen_image.to_png(body, fmt), 'png'
        except (ValueError, ImportError, KeyError, IndexError):
            pass
    self.send_response(200)
    self.send_header('Content-Type', IMAGE_TYPES.get(fmt, 'application/octet-stream'))
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'max-age=31536000, immutable')
    self.end_headers()
    if getattr(self, 'head_sink', None) is None:
        self.wfile.write(body)
    return None


@GET.route('/api/os/captures/peak', '/api/captures/peak')
def get_capture_peak(self, path, qs):
    """Everything recorded, as `.PEAK` records the Scanalyzer opens as a corpus (capture_peak.py).

    Default: every device that reports data (what the Recording page draws), over all
    that is kept. `all=1` adds every other device the rigs hold; `device=` one device
    (or a key prefix); `points=` buckets per numeric series (default 48, at most 2000).
    """
    rec = _recorder(self)
    if rec is None:
        return None
    import capture_peak
    try:
        points = max(2, min(2000, int(_arg(qs, 'points', '48'))))
    except ValueError:
        points = 48
    try:
        body = capture_peak.export(rec.database, since=_time(qs, 'since', 0), until=_time(qs, 'until', None),
                                   device=_arg(qs, 'device'), points=points,
                                   readings_only=_arg(qs, 'all') not in ('1', 'true', 'yes'))
    except Exception as err:  # noqa: BLE001 — no database yet, or it is being replaced
        return self.send_json({'error': f'the recordings could not be read: {err}', 'records': []}, 503)
    return self.send_json(body)
