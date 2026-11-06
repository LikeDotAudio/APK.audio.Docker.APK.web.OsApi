# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🏗 A presented panel's BIM part, fetched when a reader needs its protocols or roles.

Owner ruling 2026-11-05 (ROAD-3565): devices keep presenting their own panel on the bus,
and each panel's `device` section names its part (`device.part`, e.g. `keysight/34401a`,
`protocol/sap`). The part (DATABASE.server.BIM `/api/bim/parts/<id>`) is where a device
type's roles and protocols live — the model's KOMAND set, a protocol's verbs and topics,
the protocols it speaks — so a reader asks for them there instead of reading the family
repos' thing.json or .komand.

    part(pid)       the whole part, or None (cached for [bim] cache_s)
    roles(pid)      its roles ([] when unknown)
    summary(pid)    {id, name, roles, protocols: {verbs, speaks, scpi: [verbs present]}} — what a
                    page shows, without the panel's frames or the KOMAND tables

Tunables in config.ini [bim]; APKOS_BIM_<KEY> wins.
"""
import configparser
import json
import os
import re
import threading
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_BIM_{key.upper()}')
    return env if env is not None else _CONFIG.get('bim', key, fallback=fallback)


BIM_URL = _setting('url', 'http://bim:8150').rstrip('/')
CACHE_S = float(_setting('cache_s', '60'))
TIMEOUT_S = float(_setting('timeout_s', '4'))
PART_ID = re.compile(r'^[a-z0-9-]+/[a-z0-9-]+$')

_lock = threading.Lock()
_cache = {}


def _fetch(pid):
    with urllib.request.urlopen(f'{BIM_URL}/api/bim/parts/{pid}', timeout=TIMEOUT_S) as r:
        return json.loads(r.read())


def part(pid):
    pid = str(pid or '')
    if not PART_ID.match(pid):
        return None
    now = time.monotonic()
    with _lock:
        hit = _cache.get(pid)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    try:
        doc = _fetch(pid)
    except Exception:  # noqa: BLE001 — BIM down: the panel still works, it just says less
        doc = None
    with _lock:
        _cache[pid] = (now, doc)
    return doc


def roles(pid):
    return list((part(pid) or {}).get('roles') or [])


def summary(pid):
    p = part(pid)
    if not p:
        return None
    prot = p.get('protocols') or {}
    return {
        'id': p.get('id'), 'name': p.get('name'), 'roles': list(p.get('roles') or []),
        'protocols': {k: v for k, v in (
            ('verbs', prot.get('verbs')),
            ('speaks', [s.get('part') for s in prot.get('speaks') or []]),
            ('scpi', [v for v in ('set', 'do', 'rig', 'nab') if v in (prot.get('scpi') or {})]),
        ) if v},
        'href': f"/api/bim/parts/{p.get('id')}",
    }
