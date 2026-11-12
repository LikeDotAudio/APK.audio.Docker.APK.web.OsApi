# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the person's edits, checked before anything is sent."""

import re

from .settings import MAX_EDIT_LINES, MAX_ENUM_VALUES, ON_WORDS
from .guard import NEVER_RUN, OUTPUT_STATE
from .plan import find_endpoint, header_of
from .replies import as_number


# ── the person's edits: checked before anything is sent ─────────────────────
def clean_edits(edits, commands, endpoints, allow_outputs=False):
    """({key: edit}, None) or (None, why). An edit may only use the GUI's own settings, never a
    command a certificate would not send, never one line holding two commands."""
    if not edits:
        return {}, None
    if not isinstance(edits, dict):
        return None, 'edits must be {test: {before, values, min, max}}'
    known = {f'{v}:{c}' for v, c in commands}
    heads = {}
    for v, c in commands:
        if v in ('set', 'rig'):
            _v, ep = find_endpoint(endpoints, v, c)
            scpi = str((ep or {}).get('scpi') or '')
            if ep and '<' in scpi and ';' not in scpi and not NEVER_RUN.search(scpi) and not NEVER_RUN.search(c):
                heads[header_of(scpi).upper()] = header_of(scpi)
    bad = re.compile(r'[;\r\n\x00]')
    out = {}
    for key, ed in edits.items():
        if key not in known:
            return None, f'{key}: not a command this GUI drives'
        if not isinstance(ed, dict):
            return None, f'{key}: an edit is {{before, values, min, max}}'
        clean = {}
        before = ed.get('before') or []
        if isinstance(before, str):
            before = before.splitlines()
        before = [str(x).strip() for x in before if str(x).strip()]
        if len(before) > MAX_EDIT_LINES:
            return None, f'{key}: at most {MAX_EDIT_LINES} settings first'
        for line in before:
            head, _, value = line.partition(' ')
            if bad.search(line) or not value.strip() or len(line) > 120:
                return None, f'{key}: "{line}" is not one setting (HEADER VALUE)'
            if head.upper() not in heads:
                return None, f'{key}: "{head}" is not a setting this GUI makes'
            if OUTPUT_STATE.search(head) and value.strip().upper() in ON_WORDS and not allow_outputs:
                return None, f'{key}: "{line}" would energise an output (tick outputs allowed)'
        if before:
            clean['before'] = [f"{heads[ln.partition(' ')[0].upper()]} {ln.partition(' ')[2].strip()}" for ln in before]
        values = ed.get('values') or []
        if isinstance(values, str):
            values = [x for x in re.split(r'[,\n]', values)]
        values = [str(x).strip() for x in values if str(x).strip()]
        if len(values) > MAX_ENUM_VALUES or any(bad.search(x) or len(x) > 64 or ' ' in x for x in values):
            return None, f'{key}: values are up to {MAX_ENUM_VALUES} single words or numbers'
        if values:
            clean['values'] = values
        for end in ('min', 'max'):
            if ed.get(end) not in (None, ''):
                x = as_number(ed[end])
                if x is None:
                    return None, f'{key}: {end} must be a number'
                clean[end] = x
        if clean.get('min') is not None and clean.get('max') is not None and clean['min'] > clean['max']:
            return None, f'{key}: min is above max'
        if clean:
            out[key] = clean
    return out, None
