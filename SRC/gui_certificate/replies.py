# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: reading replies the SDK's way, and the help a failure carries."""

import re

from .settings import COUPLED


# ── reading replies the SDK's way ───────────────────────────────────────────
NR1 = re.compile(r'^[+-]?\d+$')
NR = re.compile(r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')
ERROR = re.compile(r'^[+-]?\d+\s*,\s*".*"$', re.S)       # `+0,"No error"` — a code and its text


def unquote(text):
    t = ('' if text is None else str(text)).strip()   # an SDK's `min: 0` is 0, not ''
    return t[1:-1] if len(t) >= 2 and t[0] == t[-1] == '"' else t


def as_number(text):
    try:
        return float(unquote(text))
    except (TypeError, ValueError):
        return None


def split_unquoted(text, sep):
    """`text` cut at each `sep` that is not inside a "quoted string" (IEEE 488.2 string data)."""
    parts, cur, quoted = [], [], False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if ch == sep and not quoted:
            parts.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append(''.join(cur))
    return parts


def query_key(query):
    """One spelling for one SCPI query: `:MEASure:VOLTage?` and `MEAS:VOLT?` are the same
    question. Uses the standard's short form: four letters, three when the fourth is a vowel."""
    head, _, rest = str(query).strip().lstrip(':').partition(' ')
    words = []
    for word in head.rstrip('?').upper().split(':'):
        m = re.match(r'^([A-Z]+)(\d*)$', word)
        if m and len(m.group(1)) > 4:
            stem = m.group(1)[:4]
            word = (stem[:3] if stem[3] in 'AEIOU' else stem) + m.group(2)
        words.append(word)
    return ':'.join(words) + '?' + (' ' + rest.strip().upper() if rest.strip() else '')


def stack_answers(query, answer):
    """{query_key: answer} for the questions in a stack whose answer can be told apart. `{}` when
    the answers do not line up one to one. A relative part (`MEAS:VOLT?;CURR?` asks MEAS:CURR?)
    is left out rather than guessed at."""
    parts = [p.strip() for p in split_unquoted(query, ';') if p.strip()]
    asks = [(i, p) for i, p in enumerate(parts) if '?' in p]
    answers = [a.strip() for a in split_unquoted(str(answer or ''), ';')]
    if not asks or len(asks) != len(answers):
        return {}
    out = {}
    for (i, part), said in zip(asks, answers):
        relative = i > 0 and not part.startswith(':') and not part.startswith('*') \
            and ':' in parts[i - 1].lstrip(':').split(' ')[0]
        if said and not relative:
            out[query_key(part)] = said
    return out


def matches_returns(raw, returns):
    """(ok, why) — does this answer parse as the SDK's `returns` says?"""
    raw = str(raw or '').strip()
    if raw == '':
        return False, 'empty answer'
    if not isinstance(returns, dict):
        return True, ''
    kind = str(returns.get('type') or '').upper()
    count = returns.get('count')
    parts = [p.strip() for p in raw.split(',')] if kind in ('NR1', 'NR2', 'NR3', 'BOOL') else [raw]
    # A stacked query (`FUNC?;FREQ?;VOLT?`) answers its parts separated by `;` — ONE VALUE
    # PER `;`, whatever each part holds: `*IDN?` is four commas' worth of one answer, `APPL?`
    # a quoted "RAMP +1E3,+1E-2,+0", `MEM:STAT:CAT?` a list (33210A GRAB: 41 counted as 50).
    # A single answer's values are its `,`s. Neither is split inside a quoted string.
    stacked = len(split_unquoted(raw, ';')) > 1
    counted = [p for p in split_unquoted(raw, ';' if stacked else ',') if p.strip()]
    if isinstance(count, int) and count > 1 and len(counted) != count:
        return False, f'SDK says {count} values, the unit answered {len(counted)}'
    if stacked:
        return True, ''                          # stacked: its parts are of different kinds; the count is the check
    check = {'NR1': NR1.match, 'NR2': NR.match, 'NR3': NR.match, 'BOOL': lambda p: p in ('0', '1'),
             'ERROR': ERROR.match}.get(kind)
    if check:
        bad = [p for p in parts if not check(p)]
        if bad:
            return False, f'SDK says {kind}, the unit answered {bad[0][:40]!r}'
    return True, ''


def same_value(sent, got, kind):
    """Does a readback agree with what was set?"""
    if kind in ('numeric', 'integer'):
        a, b = as_number(sent), as_number(got)
        return a is not None and b is not None and abs(a - b) <= max(1e-9, 1e-4 * max(abs(a), abs(b)))
    s, g = unquote(sent).upper(), unquote(got).upper()
    if kind == 'bool' or {s, g} <= {'ON', 'OFF', '0', '1'}:
        s, g = {'ON': '1', 'OFF': '0'}.get(s, s), {'ON': '1', 'OFF': '0'}.get(g, g)
        return s == g
    # SCPI answers the short form: VOLTage -> VOLT, "VOLT:AC" for VOLTage:AC.
    short = ''.join(ch for ch in unquote(sent) if not ch.islower()).upper()
    return g in (s, short) or s.startswith(g) and len(g) >= 3


def error_code(raw):
    """The leading code of a `:SYST:ERR?` answer (`-113,"Undefined header"` -> -113), else None."""
    m = re.match(r'^\s*([+-]?\d+)', str(raw or ''))
    return int(m.group(1)) if m else None


# ── help: what a result means, and what to try ──────────────────────────────
def advice(t, cert=None):
    """[sentences] for one test: what went wrong in plain words and what the person can do —
    try it again, edit it (a setting first, its values, its own min/max), or fix the SDK."""
    why, verdict = str(t.get('why') or ''), t.get('verdict')
    code = t.get('code') if t.get('code') is not None else error_code((re.search(r'error queue: (.*)', why) or [None, ''])[1])
    out = []
    for n in t.get('needs') or []:
        out.append(f"Works, but only once {n['setting']} — the unit refuses {n['value']} while {n['refused_in']}. "
                   f"The GUI should make that setting first (or grey this control out until it is).")
    if verdict == 'pass':
        return out
    setups = ', '.join(sorted((cert or {}).get('setups') or {}))
    if verdict == 'fail':
        if code in COUPLED or 'Settings conflict' in why:
            out.append('The unit refuses this in its current state: another setting does not allow it '
                       '(the error text says which). None of the GUI\'s own settings tried one at a time '
                       'made it work. Edit the test: add the settings to make first, then try it again.'
                       + (f' Settings this GUI can make: {setups}.' if setups else ''))
        elif code == -113 or 'Undefined header' in why:
            out.append('The unit does not know this command. The SDK spelling may be wrong for this model or '
                       f"firmware ({(cert or {}).get('firmware') or '?'}): check the manual and fix the SDK.")
        elif code in (-222, -224) or 'out of range' in why.lower():
            out.append('The value is outside what the unit takes right now. Edit the test and try your own '
                       'min and max, or a setting first that opens the range up.')
        elif why.startswith('SDK says it goes'):
            out.append('The SDK promises a wider range than this unit gives. Fix min/max in the model\'s '
                       '.api.json, or edit the test to try your own min and max.')
        elif 'no reply within' in why or 'timed out' in why:
            out.append('The unit did not answer. Check it is on and connected (its resource above), then try again.')
        elif 'has no such command' in why:
            out.append('The GUI drives a command this model\'s SDK does not have: add it to the SDK, or take it off the GUI.')
        elif 'read back' in why:
            out.append('The unit did not keep the value. It may depend on another setting — edit the test, add a '
                       'setting to make first, and try again — or the SDK\'s values may be wrong for this unit.')
        elif 'role' in why:
            out.append('A role the family declares has no passing command behind it. Fix the failed tests above and try again.')
        elif 'setting you asked to make first' in why:
            out.append('One of your edits was refused by the unit. Check its spelling and value, then try again.')
        elif 'not the unit this GUI' in why or 'the GUI is bound to' in why:
            out.append('This is a different unit from the one the panel was bound to. Check the cabling or the address.')
        else:
            out.append('Try it again; if it still fails, edit the test or check the SDK entry. A red-flag ticket is open for it.')
    elif verdict == 'absent':
        out.append('This unit does not carry the hardware this command needs (an option not fitted — '
                   'the unit said so itself). Nothing to fix: the command is settled for this unit.')
    elif verdict == 'withheld':
        if 'energise' in why:
            out.append('Tick "outputs may be switched on — nothing is connected" and try it again.')
        else:
            out.append('Not a failure: this was never sent. ' + (
                'A certificate only takes the actions on its short list, and this is not one of them.'
                if 'action' in why else
                'A certificate never sends this by design, because it could change the unit for good.')
                + ' It cannot be edited in.')
    elif verdict == 'not exercised':
        if 'arguments' in why or 'names no value' in why or 'range' in why:
            out.append('Edit the test and give it the values to try, then try it again.')
    return out
