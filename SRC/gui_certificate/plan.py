# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the plan — what the GUI drives, and what the SDK says about it."""

import hashlib
import json
import os

from .settings import VERBS


# ── the plan: what the GUI drives, and what the SDK says about it ───────────
def is_instrument(device):
    """A VISA instrument's panel: its commands go to the VISA plugin's /Write."""
    return '/Protocols/visa/Device/' in str((device or {}).get('write_topic') or '')


def gui_commands(frames):
    """[(verb, command)] everything the UI wants to use, sorted, unique: every `komand_handler`
    the frames drive, and every reading a widget only listens to. A readout is using its command
    just as a button is, and the driven verb wins when a command is both."""
    out = set()
    heard = set()

    def walk(o):
        if isinstance(o, dict):
            kh = o.get('komand_handler')
            if isinstance(kh, dict) and kh.get('command') and kh.get('enable', True) is not False:
                out.add((str(kh.get('komand_type') or 'set'), str(kh['command'])))
            for key in ('komand_listen', 'komand_awaits'):
                if isinstance(o.get(key), str) and o[key]:
                    heard.add(o[key].split('/')[0])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for _path, content in frames:
        walk(content)
    driven = {command for _verb, command in out}
    out.update(('nab', command) for command in heard - driven)
    return sorted(out)


def gui_hash(commands):
    return hashlib.sha256(json.dumps(sorted(commands)).encode()).hexdigest()[:16]


def sdk_hash_of(library, device):
    """The `sdk_hash` a certificate or a Certify try is judged against, or None."""
    path = api_path(library, device)
    if path is None:
        return None
    try:
        with open(path, encoding='utf-8') as fh:
            return hashlib.sha256(fh.read().encode()).hexdigest()[:16]
    except OSError:
        return None


def api_path(library, device):
    """INSTRUMENTS/INSTRUMENT.<type>/<model>/<model>.api.json, or None."""
    model, family = str(device.get('model') or ''), str(device.get('type') or '')
    if not library or not model or '/' in model or '/' in family:
        return None
    path = os.path.join(library, f'INSTRUMENT.{family}', model, f'{model}.api.json')
    return path if os.path.isfile(path) else None


def declared_of(library, device):
    """The model sheet's `declared` block when it says `listen_only`, else None.

    A listen-only unit (the 3235 router) takes commands and answers none, so
    nothing it does can be read back: there is no test it could pass. Its sheet
    declares it, and the declaration is the certificate (owner, 2026-11-05).
    """
    model, family = str(device.get('model') or ''), str(device.get('type') or '')
    if not library or not model or '/' in model or '/' in family:
        return None
    try:
        with open(os.path.join(library, f'INSTRUMENT.{family}', model, f'{model}.gui'), encoding='utf-8') as fh:
            declared = json.load(fh).get('declared')
    except (OSError, ValueError, AttributeError):
        return None
    return declared if isinstance(declared, dict) and declared.get('listen_only') else None


def roles_of(library, family):
    try:
        with open(os.path.join(library, f'INSTRUMENT.{family}', 'thing.json'), encoding='utf-8') as fh:
            return list(json.load(fh).get('roles') or [])
    except (OSError, ValueError, TypeError):
        return []


def header_of(scpi):
    """`CURR <value>` -> `CURR`; `:SYSTem:BEEPer:STATe <state>` -> `:SYSTem:BEEPer:STATe`."""
    return str(scpi or '').split(' ', 1)[0].strip()


def find_endpoint(endpoints, verb, command):
    """The SDK entry for (verb, command); a GUI's `nab` may name a `get` and back."""
    for v in (verb,) + tuple(x for x in VERBS if x != verb):
        ep = (endpoints.get(v) or {}).get(command)
        if ep:
            return v, ep
    return None, None
