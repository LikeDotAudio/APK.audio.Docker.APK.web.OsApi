# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""😀 Decorations — the operator's own emoji and note on any piece of text.

Anything the site prints can be right-clicked and decorated (apk-decorate.js,
the shared browser module): "that SpaceNavigator is 🕹️, it lives on the CAD
desk". The decoration is keyed by the TEXT ITSELF, normalised (trimmed, inner
whitespace collapsed, case kept), so the same words wear the same emoji in
every window that prints them — the Discovery Engine's USB row, its icon tile,
a console tab.

ONE WRITER: this server. One JSON file, rewritten whole under a lock, in its
own volume (APKOS_DECORATIONS_FILE, compose: os-decorations). Every page reads
GET /api/decorations; a POST sets one, and a POST with neither emoji nor note
removes it. Nothing here interprets the text — it is a label, not an identity.
"""

import json
import os
import threading
import time

DEFAULT_FILE = '/data/decorations/decorations.json'
FALLBACK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.decorations.json')

MAX_KEY = 200      # longer than any one label the site prints; a paragraph is not a label
MAX_EMOJI = 16     # a flag or a ZWJ family is several code points
MAX_NOTE = 2000

_LOCK = threading.Lock()


def path():
    chosen = os.environ.get('APKOS_DECORATIONS_FILE') or DEFAULT_FILE
    if os.path.isdir(os.path.dirname(chosen)):
        return chosen
    return os.path.abspath(FALLBACK_FILE)


def normalise(text):
    return ' '.join(str(text or '').split())[:MAX_KEY]


def _read():
    try:
        with open(path(), encoding='utf-8') as f:
            doc = json.load(f)
        items = doc.get('items') if isinstance(doc, dict) else None
        return items if isinstance(items, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(items):
    target = path()
    tmp = f'{target}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'items': items}, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, target)


def all_items():
    return {'items': _read(), 'file': path()}


def put(payload):
    """Set (or, with neither emoji nor note, remove) one decoration.
    Returns (body, status)."""
    if not isinstance(payload, dict):
        return {'error': 'expected a JSON object {text, emoji?, note?}'}, 400
    key = normalise(payload.get('text'))
    if not key:
        return {'error': 'text is required: the words being decorated'}, 400
    emoji = str(payload.get('emoji') or '').strip()
    note = str(payload.get('note') or '').strip()
    if len(emoji) > MAX_EMOJI:
        return {'error': f'emoji is longer than {MAX_EMOJI} characters'}, 400
    if len(note) > MAX_NOTE:
        return {'error': f'note is longer than {MAX_NOTE} characters'}, 400
    with _LOCK:
        items = _read()
        if emoji or note:
            items[key] = {'emoji': emoji, 'note': note, 'at': int(time.time())}
        else:
            items.pop(key, None)
        _write(items)
    return {'ok': True, 'text': key, 'decoration': items.get(key)}, 200
