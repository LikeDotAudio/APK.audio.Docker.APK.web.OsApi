# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📜 GUI certificates — no instrument GUI is used until its unit has passed it.

The owner's rule (2026-11-04): each and every instrument GUI goes through a test
before it can be used. The test sweeps the device and leaves a certificate
showing that every command the GUI drives was tested on THIS unit — its mins and
maxes, its error clearing — and that the bare metal does what the SDK says.

WHAT IS TESTED. The commands the panel actually drives: every `komand_handler`
in the frames the unit presents (Gui/Panels/<slug>, mirrored by device_panels).
Each is looked up in the model's SDK (INSTRUMENTS/<family>/<Model>/<Model>.api.json):

  identity     *IDN? answers, and names the serial the panel was bound to.
  errors       a command no instrument knows is sent; the error queue must report
               it; *CLS must clear it; the queue must then read 0 ("No error").
  get / nab    asked alone; the answer must come, parse as the SDK's `returns`
               (NR1 an integer, NR2/NR3 a number, the declared count), and leave
               the error queue at 0.
  set          numeric/integer: the unit is asked its own MIN and MAX
               (`<header>? MIN|MAX`); each is set and read back; the original is
               put back. The SDK's declared range must fit inside the unit's —
               a range the SDK promises and the metal refuses is a failure.
               enum/bool: every value set and read back, the original put back.
               Anything else readable: its current value written back.
  do           run, then the error queue must be 0. Never run: calibration,
               security, factory, file and memory commands (`never_run`).
  roles        thing.json's roles must each be backed by a passing command:
               metering — a numeric reading; source — a set proven at its MIN and
               MAX; monitoring — a reply (a screen, a trace) answered.

STATE. A setting the unit refuses in its current state (a COUPLED code: the 33220A will
not modulate, sweep or trigger-burst NOISE) is tried again under each of the GUI's own
enum settings in turn; the first that lets it work is written on the test (`needs`), and
every value is put back. Only then is it a failure.

AGAIN, EDITED. A run may name the tests to try again (`only`) and, per test, the person's
edits (`edits`, checked by clean_edits): settings to make first (`before`, only the GUI's
own settings), the values to try, its own min and max. A value outside the unit's own
range is a refusal test. The results are merged into the previous certificate, and the
edits are written on it. Every failure carries `help`: what it means and what to try.

SAFETY. An output/input STATE (OUTP, INP) is switched OFF for the sweep and put
back after. Switching one ON is withheld unless the run says `allow_outputs`
(the person confirmed nothing is connected).

VERDICT. `certified` — every test passed (a test the unit answered -241 "Hardware
missing" is `absent`: an option not fitted, settled, not counted against it). `partial` — nothing failed, but some
command could not be exercised or was withheld (said which, and why). WITHHELD IS NOT
A FAILURE: nothing was sent, so nothing can have gone wrong, and a command a certificate
never sends is out of the score as well. `qualified` — everything a certificate may
send passed, and all that is left is what it never sends: said plainly, because those
commands stay unproven and keep their red X. `failed`
— a test failed; each failure is also a red-flag ticket (red_flags.py). A
certificate is VALID while the unit's serial, the GUI's command list
(`gui_hash`) and the SDK file (`sdk_hash`) are what they were, and for
`valid_days`. The shell locks a VISA instrument's panel until it is.

Tunables in config.ini [certificates]; APKOS_CERTIFICATES_<KEY> wins.
"""

import configparser
import hashlib
import html
import itertools
import json
import os
import re
import sqlite3
import threading
import time

import bim_part
import bus

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_CERTIFICATES_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('certificates', key, fallback=fallback)


DATABASE = _setting('database', '/data/captures/certificates.sqlite')
FALLBACK_DATABASE = os.path.join(os.path.expanduser('~'), '.cache', 'apkaudio', 'certificates.sqlite')
VALID_DAYS = float(_setting('valid_days', '30'))
UNLOCK = tuple(v.strip() for v in _setting('unlock', 'certified, qualified, partial').split(',') if v.strip())
REPLY_TIMEOUT_S = float(_setting('reply_timeout_s', '40'))
MAX_ENUM_VALUES = int(_setting('max_enum_values', '16'))
# NEVER SENT, set or action: anything that changes the unit beyond its measurement
# settings. A blocklist alone missed `:SYSTem:SECurity:IMMediate` (the 33220A's
# memory sanitize) on 2026-11-04 because it spelled SEC(U|URE)?: — so actions are
# an ALLOWLIST (RUN_ACTIONS) and this list guards the sets as well.
NEVER_RUN = re.compile(_setting('never_run',
    r'CAL|SEC|SANIT|ERAS|PURG|DEL|FORM|MMEM|NVOL|MEM(ory)?:STAT|\*SAV|\*RCL|DEB|PASS|LOCK|KLOC|RWL'
    r'|LAN|COMM|IPAD|DHCP|DNS|SMAS|HOST|TELN|MAC|SYST(em)?:(LOC|REM|PRES|DATE|TIME|BEEP:IMM|SHUT|UPD|FIRM)'
    r'|FACT|UPD|FIRM|BOOT|REB|SHUT|LIC'), re.I)


class _NeverRun:
    """NEVER_RUN asked of a command with its measurement lookalikes masked first.

    The guard reads substrings, which is what makes it safe (SEC catches every
    spelling of SECurity); it also caught CALCulate as CAL(ibration), a child
    :FORMat (CALCulate1:FORMat) as the data FORMat root, and DELay as DELete, so the
    4263A's parameter pair and every rig built on it were withheld for ever (owner,
    2026-11-12) — and the command NAME Secondary_Parameter read as SECurity, so its eight
    sets stayed withheld after that (bench 2026-11-12 05:44). Only `never_run_lookalikes` is masked; everything else is asked as is.
    """

    def __init__(self, guard, lookalikes):
        self.guard, self.lookalikes = guard, lookalikes

    def search(self, text):
        return self.guard.search(self.lookalikes.sub(' ', str(text)))


NEVER_RUN = _NeverRun(NEVER_RUN, re.compile(_setting('never_run_lookalikes',
    r'(?<![A-Za-z])CALC(ULATE)?\d*(?![A-Za-z])|(?<=[A-Za-z0-9]):FORM(AT)?(?![A-Za-z])|(?<![A-Za-z])DELAY(?![A-Za-z])'
    r'|(?<![A-Za-z])SECOND(ARY)?(?![A-Za-z])|<[^<>]*>'), re.I))
# The only actions a certificate takes: status, triggering, and *RST (every value is
# put back after it). Matched on the action's whole SCPI, case-insensitive.
RUN_ACTIONS = re.compile(_setting('run_actions',
    r'^\s*(\*(CLS|TRG|WAI|OPC|RST)|:?INIT(IATE)?(:IMM(EDIATE)?)?|:?TRIG(GER)?(:IMM(EDIATE)?)?|:?ABOR(T)?)\s*$'), re.I)
OUTPUT_STATE = re.compile(_setting('output_state', r'(^|:)(OUTP(UT)?|INP(UT)?)(:STAT(E)?)?$'), re.I)
BOGUS = _setting('bogus_command', ':APKCERTIFY:NOSUCHCOMMAND')
HOLD_WAIT_S = float(_setting('hold_wait_s', '600'))
HELD = re.compile(r'^(held|bounced):', re.I)
# THE HOUR is the only hold a sweep waits out (the VISA router's `held: the hour — …`): the
# bench is shut down and reconnecting, and a `bounced:` while it reconnects is part of it.
# A `held:` for one resource that answers nothing (the write worker's) is the unit hung.
HOUR = re.compile(r'^held:\s*the hour', re.I)


def _instrument(key, fallback):
    """The instrument page's Certify tunables ([instrument] certify_*), shared by the sweep."""
    env = os.environ.get(f'APKOS_INSTRUMENT_{key.upper()}')
    return env if env is not None else _CONFIG.get('instrument', key, fallback=fallback)


# THE SWEEP HAS THE SAME DEADLINE AS ONE CERTIFY (ROAD-3606): each ask waits certify_reply_s,
# each test (and each put-back write, and each setup tried) gets certify_try_s — the slow
# commands their slow pair — and no reply is hung: the run ends `aborted`, naming the command.
SWEEP_REPLY_S = float(_instrument('certify_reply_s', '15'))
SWEEP_TRY_S = float(_instrument('certify_try_s', '45'))
SWEEP_SLOW = tuple(k.strip() for k in _instrument('certify_slow_keywords', '').split(',') if k.strip())
SWEEP_SLOW_REPLY_S = float(_instrument('certify_slow_reply_s', str(SWEEP_REPLY_S)))
SWEEP_SLOW_TRY_S = float(_instrument('certify_slow_try_s', str(SWEEP_TRY_S)))
# A -2xx a unit raises while still doing what it was told is not the command's fault.
# COUPLED: at the MIN/MAX the unit itself named, it moved a coupled setting to get there
# (the 33220A's offset at ±4.995 V takes the amplitude down: -221 "Settings conflict") —
# the readback must still agree, and every earlier setting is written again after.
# IGNORED: an allowlisted trigger with nothing armed (-211 "Trigger ignored", -213 "Init
# ignored") — the unit understood it. Either is written on the certificate as a note.
COUPLED = {int(c) for c in re.findall(r'[+-]?\d+', _setting('coupled_codes', '-221'))}
IGNORED = {int(c) for c in re.findall(r'[+-]?\d+', _setting('ignored_codes', '-211, -213'))}
# NO FRESH READING IS NOT A BAD QUERY (ROAD-3741): a fetch hands back the last reading and
# never takes one, so straight after *TST? or *RST the unit has none and says -230 "Data
# corrupt or stale" (the 4263A, 2026-11-12: :FETCh? 200 ms after *TST?). A query that meets
# a STALE code gets a reading taken — `fresh_sequence`, actions a certificate already runs —
# and is asked once more; only the second answer counts. From the code, never a model list.
STALE = {int(c) for c in re.findall(r'[+-]?\d+', _setting('stale_codes', '-230'))}
# INIT FIRST, THEN :TRIGger: a unit whose trigger system is idle (the 4263A after *RST:
# INIT:CONT 0) ignores a bare *TRG (-211) and has nothing to hand back; INIT arms one cycle
# (-213 when it already runs) and :TRIGger takes it whatever the trigger source. Not *TRG:
# under BUS the 4263A answers *TRG with the reading itself, and that unread answer came back
# as *OPC?'s (and as -410 on the next query). Bench 2026-11-12: a clean reading every time.
FRESH_SEQUENCE = tuple(c.strip() for c in _setting('fresh_sequence', ':INIT, :TRIG, *OPC?').split(',') if c.strip())
# A RESET SETTLES BEFORE IT IS JUDGED (ROAD-3741): after *RST the unit is asked *OPC? with
# this long to answer, then its error queue — not the queue straight away, which the 4263A
# left unanswered for 25 s and the run called hung.
RESET_REPLY_S = float(_setting('reset_reply_s', '40'))
# A setting refused IN THIS STATE (a COUPLED code, and it did not take or the queue says
# so) is tried again under each of the GUI's own enum settings, at most this many times.
SETUP_TRIES = int(_setting('setup_tries', '40'))
# A value the person typed outside the unit's own MIN…MAX: the unit must refuse it.
REFUSED = {int(c) for c in re.findall(r'[+-]?\d+', _setting('refused_codes', '-222, -224'))}
# AN OPTION NOT FITTED (-241 "Hardware missing": a 6610xA module without the relay
# connector, asked OUTP:REL?). The command is right and this unit has no such part:
# the test is `absent` — settled, not a failure, and no red flag.
ABSENT = {int(c) for c in re.findall(r'[+-]?\d+', _setting('absent_codes', '-241'))}


def stale_code(why):
    """The STALE code an error text carries (`-230,"Data corrupt"`), else None."""
    for m in re.finditer(r'(?<![\w.])([+-]\d+)\s*,\s*"', str(why or '')):
        if int(m.group(1)) in STALE:
            return int(m.group(1))
    return None


def absent_code(why):
    """The ABSENT code an error text carries (`-241,"Hardware missing"`), else None."""
    for m in re.finditer(r'(?<![\w.])([+-]\d+)\s*,\s*"', str(why or '')):
        if int(m.group(1)) in ABSENT:
            return int(m.group(1))
    return None
MAX_EDIT_LINES = 8
# A serial that names no unit (see config.ini): such a unit is known by model + resource.
ANONYMOUS_SERIALS = {v.strip().upper() for v in _setting('anonymous_serials', '0, 00000000, N/A, NONE').split(',')}
ANONYMOUS_SERIALS.add('')


def anonymous(serial):
    """True when `serial` identifies no unit (blank, `0`, …)."""
    return str(serial or '').strip().upper() in ANONYMOUS_SERIALS


def unit_where(serial, model=None, resource=None):
    """(sql, args) picking ONE unit's rows: by serial, or — a serial naming no unit — by
    model and resource too, so the 66104A's tries are not the 34401A's."""
    if not anonymous(serial):
        return 'serial IS ?', (serial,)
    return 'serial IS ? AND model IS ? AND resource IS ?', (serial, model, resource)
# IEEE 488.2 common registers, which answer no MIN|MAX: (min, max, test values) — wire
# constants of the standard, not a device list. *SRE ignores bit 6 (the summary bit,
# 488.2 §11.3.2.3), so its test values leave it clear: 191 is every other bit.
COMMON_RANGES = {'*ESE': (0, 255, (1, 32, 128)), '*SRE': (0, 191, (16, 32, 128)), '*PSC': (0, 1, ())}
# How many interior values a numeric set is taken to between its MIN and MAX.
TEST_POINTS = int(_setting('test_points', '3'))
STRING_PROBE = _setting('string_probe', 'APK CERTIFY')    # what a string setting is set to, then put back


def test_points(lo, hi, integer=False, n=None):
    """`n` values strictly between lo and hi: evenly spaced, or spaced by ratio when the
    range spans decades (frequency 1 mHz … 10 MHz: 1 Hz, 1 kHz…, not 2.5 MHz, 5 MHz…).
    Rounded to 3 significant figures, so the unit is not asked to take 3.3333333e6 — and
    because the 33210A keeps three below 1 Hz (0.3162 read back 0.316, 2026-11-06)."""
    n = TEST_POINTS if n is None else n
    if lo is None or hi is None or hi <= lo or n <= 0:
        return []
    if lo > 0 and hi / lo >= 1000:
        pts = [lo * (hi / lo) ** (i / (n + 1)) for i in range(1, n + 1)]
    else:
        pts = [lo + (hi - lo) * i / (n + 1) for i in range(1, n + 1)]
    out = []
    for x in pts:
        x = round(x) if integer else float(f'{x:.3g}')
        if lo < x < hi and x not in out:
            out.append(x)
    return out

VERBS = ('get', 'nab', 'set', 'do', 'rig')
ON_WORDS = ('ON', '1')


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


# ── talking to the unit (over the VISA plugin, on the bus) ──────────────────
class BusLink:
    """Publish a command on the unit's /Write and wait for ITS /Reply.

    MATCHED BY THIS ASK'S ID, NOT BY COMMAND TEXT (ROAD-3616): Certify's `*IDN?` beside a page
    Loop's on the same 33210A took the first /Reply whose command was `*IDN?` — the other
    asker's answer, or its timeout. Each ask now carries a `correlation_id`, the VISA plugin
    echoes it, and a /Reply naming another id is never ours. A /Reply with no id is taken by
    command only from a plugin that has never echoed one (from before the id)."""

    _ids = itertools.count(1)
    echoes = False                       # set once any /Reply came back with an id

    def __init__(self, write_topic, client=None):
        self.write_topic = write_topic
        self.reply_topic = write_topic.rsplit('/', 1)[0] + '/Reply'
        self.lock = threading.Condition()
        self.replies = []
        self.client = client
        self.own = client is None

    def open(self):
        if self.client is None:
            if not bus.available():
                raise RuntimeError(bus.MISSING)
            c = bus.client(f'apkos-certify-{os.getpid()}-{id(self)}')
            # READY IS THE SUBACK, not the CONNACK: asked before the broker has the
            # subscription, the first answer (the *IDN?) went past unheard and the run
            # sat out a whole reply timeout on its very first step.
            ready = threading.Event()
            c.on_connect = lambda cl, *_a: cl.subscribe(self.reply_topic, 1)
            c.on_subscribe = lambda *_a: ready.set()
            c.on_message = lambda _c, _u, m: self.feed(m.payload)
            c.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
            c.loop_start()
            if not ready.wait(10):
                raise RuntimeError('the broker did not take the subscription')
            self.client = c
        return self

    def close(self):
        if self.own and self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()

    def feed(self, payload):
        try:
            env = json.loads(payload)
        except (ValueError, TypeError):
            return
        if isinstance(env, dict):
            if env.get('correlation_id'):
                BusLink.echoes = True
            with self.lock:
                self.replies.append(env)
                self.lock.notify_all()

    @staticmethod
    def answers(r, command, asker):
        """Is this /Reply the answer to the ask `asker` of `command`?"""
        theirs = r.get('correlation_id')
        if theirs:
            return str(theirs) == asker
        return not BusLink.echoes and str(r.get('command') or '').strip() == command

    def ask(self, command, timeout=REPLY_TIMEOUT_S):
        """The /Reply envelope for this command, or {'error': 'no reply …'}."""
        # TRIMMED BOTH WAYS: the VISA agent trims what it is sent (router.rs) and answers
        # under that, so `DISP:TEXT ` (an empty value written back) was never matched and
        # its try read as hung after 15 s (33210A, 2026-11-06).
        command = str(command).strip()
        asker = f'gui-certificate-{os.getpid()}-{next(BusLink._ids)}'
        with self.lock:
            self.replies = [r for r in self.replies if str(r.get('command') or '').strip() != command]
        started = time.time()
        # Through the recorder agent's one-exchange-per-unit gate (ROAD-3558): never sent
        # after this ask has given up waiting.
        import capture_store
        topic, payload = capture_store.gate(self.write_topic, command, 'gui-certificate', timeout,
                                            correlation_id=asker)
        self.client.publish(topic, payload, qos=1, retain=False)
        deadline = started + timeout
        with self.lock:
            while True:
                for i, r in enumerate(self.replies):
                    if self.answers(r, command, asker):
                        self.replies.pop(i)
                        r.setdefault('elapsed_ms', int((time.time() - started) * 1000))
                        return r
                left = deadline - time.time()
                if left <= 0:
                    return {'command': command, 'error': f'no reply within {timeout:g} s',
                            'elapsed_ms': int(timeout * 1000)}
                self.lock.wait(left)


# ── one run ─────────────────────────────────────────────────────────────────
class Run:
    """One certification of one unit's GUI. `link` has `.ask(command) -> envelope`."""

    def __init__(self, slug, device, frames, api, roles, link, allow_outputs=False, clock=time.time,
                 api_text='', sleep=time.sleep, only=None, edits=None, previous=None):
        self.slug, self.device, self.api, self.roles, self.link = slug, device, api, roles, link
        self.only = set(only) if only else None    # {'set:Set_Am_State', …}: try just these again
        self.edits = edits or {}                   # key -> clean_edits() of the person's changes
        self.previous = previous                   # the certificate a retry is merged into
        self.setups = []                           # [(header, values)] the GUI's own enum settings
        self.allow_outputs = bool(allow_outputs)
        self.clock = clock
        self.sleep = sleep
        self.is_serial = str((device or {}).get('resource') or '').upper().startswith('ASRL')
        self.commands = gui_commands(frames)
        self.endpoints = (api or {}).get('endpoints') or {}
        self.error_query = str(((self.endpoints.get('get') or {}).get('Get_Error_Queue') or {}).get('scpi')
                               or ':SYSTem:ERRor?')
        self.tests = []
        self.restore = []                       # (header, value) to put back, in order
        self.before = {}                        # header -> its value before any set was swept
        # A string setting's value is written quoted, always — the readback is unquoted, so
        # `DISP:TEXT ""` put back as `DISP:TEXT ` is a missing parameter, not the old text.
        # So is an enum whose template quotes it (`OUTP:TTLT:LINK "<value>"`): the 6610xA's
        # link choices are string data — bare `OFF` is -148, read back as `"OFF"` (2026-11-06).
        # And an enum whose OPTIONS are quoted (the 4263A's `:SENSe:FUNCtion "FADM"`): it reads
        # back `"FADM"`, and a bare `FADM` put back is -148 "Character data not allowed"
        # (bench 2026-11-12) — the put-back silently left the unit in the tried function.
        self.strings = {header_of(ep.get('scpi')).upper()
                        for ep in (self.endpoints.get('set') or {}).values()
                        if isinstance(ep, dict) and (str((ep.get('arg') or {}).get('kind') or '') == 'string'
                                                     or '"<' in str(ep.get('scpi') or '')
                                                     or any(str(x).strip().startswith('"')
                                                            for x in (ep.get('arg') or {}).get('values') or []))}
        self.progress = {'done': 0, 'total': 0, 'now': ''}
        self.stack_proof = {}                 # query_key -> the stack in this run that answered it
        self.cert = {
            'slug': slug, 'device': device, 'model': device.get('model'), 'family': device.get('type'),
            'serial': device.get('serial'), 'resource': device.get('resource'),
            'gui_hash': gui_hash(self.commands),
            'sdk_hash': hashlib.sha256(api_text.encode()).hexdigest()[:16] if api_text else None,
            'gui_commands': [f'{v}:{c}' for v, c in self.commands], 'allow_outputs': self.allow_outputs,
        }

    # -- the steps
    def exchange(self, command, timeout=None):
        """The unit's answer — never the bench's. A write HELD (the hour: every instrument shut
        down and reconnecting) or BOUNCED (no connected resource right now) did not reach the
        unit, so it is waited out and asked again; an answer lost on the way is asked once more.
        Neither is the unit's fault, and neither may land on its certificate as a failure."""
        waited, retried = 0.0, False
        sweep = getattr(self.link, 'per_test', False)
        while True:
            env = self.link.ask(command, timeout) if timeout else self.link.ask(command)
            why = str(env.get('error') or '')
            if sweep and HELD.match(why):
                # Under the sweep's deadline only THE HOUR is waited out (and the bounce of its
                # reconnect): each wait is no time of the unit's, so its clock starts again.
                if (HOUR.match(why) or (waited and why.lower().startswith('bounced'))) and waited < HOLD_WAIT_S:
                    self.progress['held'] = why[:160]
                    self.sleep(5)
                    waited += 5
                    self.link.extend(self.link.last_try_s)
                    continue
                self.progress.pop('held', None)
                raise TryTimeout(f'{command}: {why}' if not HOUR.match(why) else
                                 f'the bench never came back to this unit: {why}')
            if HELD.match(why) and waited < HOLD_WAIT_S:
                self.progress['held'] = why[:160]
                self.sleep(5)
                waited += 5
                continue
            if why.startswith('no reply within') and not retried:
                retried = True
                continue
            self.progress.pop('held', None)
            if HELD.match(why):
                raise RuntimeError(f'the bench never came back to this unit: {why}')
            return env

    def quoted(self, command):
        """`DISP:TEXT hello` -> `DISP:TEXT "hello"` for a string setting; anything else as it is."""
        head, _, value = str(command).strip().partition(' ')
        if head.upper() not in self.strings or ';' in str(command) or \
                (len(value) >= 2 and value[0] == value[-1] == '"'):     # a stacked line is as written
            return str(command).strip()
        return f'{head} "' + value.replace('"', '""') + '"'

    def ask(self, command, timeout=None):
        command = self.quoted(command)
        env = self.exchange(command, timeout)
        step = {'send': command, 'ms': env.get('elapsed_ms')}
        if env.get('error'):
            step['error'] = str(env['error'])
        elif 'raw' in env:
            step['got'] = str(env['raw'])
        elif env.get('block'):
            step['got'] = f"<{env['block'].get('format', 'binary')} block, {env['block'].get('bytes')} bytes>"
        elif env.get('done'):
            step['got'] = 'done'
        if env.get('red_flag'):
            step['red_flag'] = env['red_flag'].get('kind')
        return step

    def queue(self, test, tolerate=(), note=''):
        """(clear, why, code) — the error queue, asked until 0. A code in `tolerate` is
        written on the test as a note (`note`) and the queue asked again, so anything
        behind it still counts."""
        for _ in range(12):
            step = self.ask(self.error_query)
            test['steps'].append(step)
            code = error_code(step.get('got'))
            if code == 0:
                return True, '', 0
            if code in tolerate:
                test.setdefault('notes', []).append(f"{step.get('got')} — {note}")
                test['tolerated'] = True
                continue
            break
        return False, f"error queue: {step.get('got') or step.get('error')}", code

    def errors_clear(self, test, tolerate=(), note=''):
        """Ask the error queue; a non-zero code fails the test. Returns True when it is 0."""
        clear, why, code = self.queue(test, tolerate, note)
        if not clear:
            self.fail(test, why)
            test.setdefault('code', code)
        return clear

    def drain(self):
        """Empty the error queue of what a probe (MIN/MAX, a readback) left there."""
        for _ in range(12):
            if error_code(self.exchange(self.error_query).get('raw')) in (0, None):
                return

    def fail(self, test, why):
        # NOT FITTED IS NOT FAILED: the unit named a part it does not carry. Only while
        # nothing else has failed this test — a real failure is never softened.
        if test.get('verdict') != 'fail' and absent_code(why) is not None:
            test['verdict'] = 'absent'
            test.setdefault('why', f'not fitted on this unit — {why}')
            test.setdefault('code', absent_code(why))
            return
        if test.get('verdict') == 'absent':     # a later real failure replaces "not fitted"
            test.pop('why', None)
            test.pop('code', None)
        test['verdict'] = 'fail'
        test.setdefault('why', why)

    def new_test(self, name, verb='', command='', scpi='', what=''):
        t = {'name': name, 'verb': verb, 'command': command, 'scpi': scpi, 'what': what,
             'steps': [], 'verdict': 'pass'}
        self.tests.append(t)
        self.progress['now'] = name
        self.fresh_try(scpi or command)
        return t

    def fresh_try(self, what=''):
        """Under a sweep's Deadline each test is a try of its own, with its own clock."""
        if getattr(self.link, 'per_test', False):
            self.link.extend(self.link.try_for(what))

    # -- the sweep
    def run(self):
        self.cert['started'] = self.clock()
        picked = [(v, c) for v, c in self.commands if self.only is None or f'{v}:{c}' in self.only]
        gets = [(v, c) for v, c in picked if v in ('get', 'nab')]
        sets = [(v, c) for v, c in picked if v in ('set', 'rig')]
        dos = [(v, c) for v, c in picked if v == 'do']
        # *RST last among the actions: it is the one that moves everything.
        dos.sort(key=lambda vc: '*RST' in str((find_endpoint(self.endpoints, *vc)[1] or {}).get('scpi', '')).upper())
        self.progress['total'] = 3 + len(gets) + len(sets) + len(dos) + 2
        hung = None
        try:
            if getattr(self, 'is_serial', False):
                self.exchange('SYSTem:REMote')
                self.drain()
            self.t_identity()
            self.t_error_clearing()
            self.outputs_off()
            # every setting the GUI drives is read first, not just the ones tried again:
            # whatever a test moves is put back to what it was before this run
            self.snapshot([(v, c) for v, c in self.commands if v in ('set', 'rig')])
            # A stack goes first: what it proves need not be asked again.
            alone = lambda vc: ';' not in str((find_endpoint(self.endpoints, *vc)[1] or {}).get('scpi', ''))
            for v, c in sorted(gets, key=alone):
                self.edited(v, c, self.t_get)
            for v, c in sets:
                self.edited(v, c, self.t_set)
            for v, c in dos:
                self.edited(v, c, self.t_do)
        except TryTimeout as err:
            # NO REPLY IS HUNG: the sweep stops asking at once and says where it stuck.
            t = self.tests[-1] if self.tests else self.new_test('Identity', 'get', 'Read_IDN', '*IDN?')
            t['verdict'], t['why'] = 'timeout', str(err)
            hung = f"{t['name']} hung — {err}"
            self.cert['hung'] = {'test': t['name'], 'command': getattr(self.link, 'last', None), 'why': str(err)}
        finally:
            try:
                self.put_back()
            except TryTimeout as err:
                self.cert['put_back'] = f'not finished — {err}'
                hung = hung or f'the put-back hung — {err}'
        if hung:
            raise TryTimeout(hung)
        self.merge()
        self.t_final()
        self.t_roles()
        self.finish()
        return self.cert

    def step_done(self):
        self.progress['done'] = min(self.progress['total'], self.progress['done'] + 1)

    def t_identity(self):
        t = self.new_test('Identity', 'get', 'Read_IDN', '*IDN?', 'the unit answers *IDN? and is the unit this GUI was bound to')
        s = self.ask('*IDN?')
        t['steps'].append(s)
        idn = s.get('got') or ''
        self.cert['idn'] = idn
        fields = [f.strip() for f in idn.split(',')]
        self.cert['firmware'] = fields[3] if len(fields) > 3 else None
        serial = str(self.device.get('serial') or '')
        if not idn:
            self.fail(t, f"no identity: {s.get('error')}")
        elif serial and len(fields) > 2 and fields[2] not in ('', '0') and fields[2] != serial:
            self.fail(t, f'the unit says serial {fields[2]}, the GUI is bound to {serial}')
        self.step_done()

    def t_error_clearing(self):
        t = self.new_test('Error clearing', 'do', 'Clear_Status', '*CLS',
                          'an unknown command is reported by the error queue, and *CLS clears it')
        self.drain()                             # whatever was there before we came
        t['steps'].append(self.ask(BOGUS))
        s = self.ask(self.error_query)
        t['steps'].append(s)
        if error_code(s.get('got')) in (0, None):
            self.fail(t, f"the unit did not report an unknown command: {s.get('got') or s.get('error')}")
        t['steps'].append(self.ask(BOGUS))
        t['steps'].append(self.ask('*CLS'))
        s = self.ask(self.error_query)
        t['steps'].append(s)
        if error_code(s.get('got')) != 0:
            self.fail(t, f"*CLS did not clear the queue: {s.get('got') or s.get('error')}")
        self.step_done()

    def outputs_off(self):
        t = self.new_test('Outputs off for the sweep', what='every output/input state is switched off while limits are tested')
        for v, c in self.commands:
            _verb, ep = find_endpoint(self.endpoints, v, c)
            head = header_of((ep or {}).get('scpi'))
            if not ep or not OUTPUT_STATE.search(head):
                continue
            s = self.ask(f'{head}?')
            t['steps'].append(s)
            if s.get('got') is not None:
                self.restore.append((head, unquote(s['got'])))
            t['steps'].append(self.ask(f'{head} OFF'))
        if not t['steps']:
            t['verdict'] = 'n/a'
            t['why'] = 'this GUI drives no output state'
        self.step_done()

    def snapshot(self, sets):
        """Every value the sweep may move, read before ANY set: a coupled setting one test moves
        (offset takes amplitude down) is then put back to what it was, not what it became."""
        for v, c in sets:
            _verb, ep = find_endpoint(self.endpoints, v, c)
            scpi = str((ep or {}).get('scpi') or '')
            head = header_of(scpi)
            if not ep or '<' not in scpi or NEVER_RUN.search(scpi) or NEVER_RUN.search(c) or head in self.before:
                continue
            self.fresh_try(head)
            got = self.exchange(f'{head}?').get('raw')
            if got is not None:
                self.before[head] = unquote(got)
                kind = str(((ep or {}).get('arg') or {}).get('kind') or '')
                vals = [str(x) for x in (((ep or {}).get('arg') or {}).get('values') or [])][:MAX_ENUM_VALUES]
                if kind == 'enum' and vals and not OUTPUT_STATE.search(head):
                    self.setups.append((head, vals))
        self.cert['setups'] = {h: vals for h, vals in self.setups}
        self.drain()

    SHAPE = re.compile(r'(^|:)FUNC(tion)?(:SHAP(e)?)?$', re.I)

    def load_setups(self):
        """The modes a refused setting may need, when no GUI sweep read them first.

        ONE COMMAND HAS NO SWEEP: the page's Certify builds its Run with no GUI frames, so
        `setups` stayed empty and a set the unit refuses only in this mode (the 33210A's PWM
        outside FUNC PULS, its AM/FM/sweep/burst under PULS, NOIS or DC — -221 "Settings
        conflict") failed with no mode ever tried. So, on the first such refusal, every enum
        setting the SDK names is read once and offered — the shape first, the mode most
        settings hang off. Each is put back after it is tried (find_setup)."""
        if getattr(self, 'setups_loaded', False):
            return
        self.setups_loaded = True
        sets = sorted(('set', c) for c, ep in (self.endpoints.get('set') or {}).items()
                      if str(((ep or {}).get('arg') or {}).get('kind') or '') == 'enum')
        self.snapshot(sets)
        self.setups.sort(key=lambda hv: 0 if self.SHAPE.search(hv[0]) else 1)

    def edited(self, verb, command, test):
        """One test, with the person's edits around it: their settings made first (and put
        back after, last first), their values and range used by the test itself."""
        ed = self.edits.get(f'{verb}:{command}') or {}
        pre, made = [], []
        for line in ed.get('before') or []:
            head = header_of(line)
            made.append((head, self.before.get(head)))
            pre.append(self.ask(line))
        refused = None
        if pre:
            step = self.ask(self.error_query)
            pre.append(step)
            if error_code(step.get('got')) not in (0, None):
                refused = step.get('got')
                self.drain()
        n = len(self.tests)
        test(verb, command)
        t = self.tests[n] if len(self.tests) > n else None
        for head, was in reversed(made):
            if was is not None:
                s = self.ask(f'{head} {was}')
                if t is not None:
                    t['steps'].append(s)
        if made:
            self.drain()
        if t is None:
            return
        if self.only is not None:
            t['retried'] = True
        if ed:
            t['edits'] = ed
        if pre:
            t['steps'] = pre + t['steps']
        if refused:
            self.fail(t, f'a setting you asked to make first was refused: {refused}')

    def t_get(self, verb, command):
        v, ep = find_endpoint(self.endpoints, verb, command)
        t = self.new_test(command, verb, command, (ep or {}).get('scpi', ''), 'asked alone; parses as the SDK says')
        if ep is None:
            self.fail(t, f'the GUI reads {command}; this model\'s SDK has no such command')
            return self.step_done()
        q = str(ep.get('scpi') or '').strip()
        if '<' in q:
            mine = (self.edits.get(f'{verb}:{command}') or {}).get('values') or []
            default = str(mine[0] if mine else (ep.get('arg') or {}).get('default') or '')
            if not default:
                t['verdict'], t['why'] = 'not exercised', 'takes arguments the SDK gives no default for'
                return self.step_done()
            q = re.sub(r'<[^>]+>', default, q)
        if v in ('set', 'rig', 'do') or '?' not in q:
            t['verdict'], t['why'] = 'not exercised', 'the GUI reads this, but the SDK has it as something other than a query'
            return self.step_done()
        if self.proven_by_stack(t, verb, command, q, ep):
            return self.step_done()
        # FRIENDS: a nab grouped with a rig (Nab_All_C with Rig_All_C, the 4263A) reads what the
        # rig set up — so the rig is made first, with the unit's own values in its placeholders,
        # and every setting it moved is put back after the read.
        rigged = None
        rig_name, rig = self.rig_for(ep) if v == 'nab' else (None, None)
        if rig:
            parts = self.rig_parts(str(rig.get('scpi') or ''))
            if parts:
                rigged = self.make_rig(t, rig.get('scpi'), parts)
                if rigged is not None:
                    clear, why, _code = self.queue(t)
                    if not clear:
                        self.fail(t, f'its rig {rig_name} was refused — {why}')
                    t.setdefault('notes', []).append(
                        f"asked on its rig {rig_name} (the unit's own values in its placeholders), all put back after")
        s = self.ask(q)
        t['steps'].append(s)
        if s.get('error') and stale_code(s['error']) is not None:
            s = self.fresh_reading(t, q, stale_code(s['error']))
        # WHAT THE UNIT SAID, shown on the page — only ever what it said: a try that got no
        # answer (`timed out — instrument says: -230`) has none, and its why already says so
        # (ROAD-3615: the error text was kept as the answer and overwrote the last real one).
        if s.get('got') is not None:
            t['answer'] = s['got']
        if s.get('error'):
            self.fail(t, s['error'])
            self.drain()                       # its error is not the next test's
        else:
            ok, why = matches_returns(s.get('got'), ep.get('returns'))
            if not ok:
                self.fail(t, why)
            t['numeric'] = as_number((s.get('got') or '').split(',')[0]) is not None
            if '*TST' in q.upper():
                self.sleep(1.0)
            # A stack that triggers (`*TRG;*WAI;:FETCh?`) in a state where nothing is armed for
            # it draws -211/-213 and still answers: understood, as for the action alone.
            triggers = any(RUN_ACTIONS.match(p) for p in q.split(';'))
            self.errors_clear(t, IGNORED if triggers else (), 'understood; nothing was armed for it in this state')
            if t['verdict'] == 'pass' and ';' in q:
                self.credit_stack(t, q, s.get('got'))
        if rigged:
            self.give_back(t, rigged)
        self.step_done()

    def rig_for(self, ep):
        """(name, rig) of the rig in this nab's group — its friend — or (None, None)."""
        group = str((ep or {}).get('group') or '')
        if not group:
            return None, None
        for name, rig in sorted((self.endpoints.get('rig') or {}).items()):
            if isinstance(rig, dict) and str(rig.get('group') or '') == group:
                return name, rig
        return None, None

    def fresh_reading(self, t, q, code):
        """STALE (ROAD-3741): take a reading with FRESH_SEQUENCE, then ask `q` once more."""
        self.drain()
        if hasattr(self.link, 'extend'):
            self.link.extend()                 # the first ask spent the budget on an empty buffer
        for c in FRESH_SEQUENCE:
            if RUN_ACTIONS.match(c) or RECOVER_SAFE.match(c):
                t['steps'].append(self.ask(c))
        self.drain()                           # -211 when nothing was armed for the trigger
        s = self.ask(q)
        t['steps'].append(s)
        t.setdefault('notes', []).append(
            f'{code}: there was no fresh reading to hand back, so one was taken '
            f'({"; ".join(FRESH_SEQUENCE)}) and it was asked again — only that answer counts')
        return s

    def credit_stack(self, t, q, answer):
        """A BIG NAB THAT PASSES QUALIFIES ALL THE COMMANDS IN IT (owner, 2026-11-09). The unit
        answered each question with the error queue at 0, so each is proven, here and for every
        SDK command that asks the same thing. A stack that fails proves none of them, and
        they are asked alone."""
        said = stack_answers(q, answer)
        if not said:
            t.setdefault('notes', []).append('its answers do not line up with its questions, so it qualifies nothing else')
            return
        t['what'] = 'asked as one stack; every answer must line up with its question'
        t.setdefault('notes', []).append('answered: ' + '; '.join(f'{k} → {v[:40]}' for k, v in said.items()))
        covers, named = [], set()
        for verb in ('get', 'nab'):
            for name, ep in sorted((self.endpoints.get(verb) or {}).items()):
                scpi = str((ep or {}).get('scpi') or '')
                if name == t.get('command') or name in named or ';' in scpi or '<' in scpi or '?' not in scpi:
                    continue
                got = said.get(query_key(scpi))
                if got is not None and matches_returns(got, ep.get('returns'))[0]:
                    named.add(name)
                    covers.append({'command': name, 'query': scpi, 'answer': got})
                    self.stack_proof.setdefault(query_key(scpi), {'by': t['name'], 'answer': got})
        if covers:
            t['covers'] = covers
            t.setdefault('notes', []).append(
                f"qualifies {len(covers)} more: " + ', '.join(c['command'] for c in covers))

    def proven_by_stack(self, t, verb, command, q, ep):
        """True when a stack in this run already got this question answered. A test the person
        edited is theirs, and is always really asked."""
        proof = self.stack_proof.get(query_key(q)) if ';' not in q else None
        if not proof or self.edits.get(f'{verb}:{command}'):
            return False
        t['what'] = f"qualified by {proof['by']}: answered in that stack, not asked again"
        t['answer'] = proof['answer']
        t['numeric'] = as_number(proof['answer'].split(',')[0]) is not None
        return True

    def rig_parts(self, scpi):
        """[(head, placeholder or None, fixed value or None)] for a rig of plain settings —
        `AM:INT:FUNC <shape>` or `:TRIGger:SOURce BUS` — else None (a query, an action, a part
        with no value, a value only partly a placeholder, or anything a certificate never sets)."""
        if NEVER_RUN.search(scpi):
            return None
        parts = []
        for part in scpi.split(';'):
            head, _, value = part.strip().partition(' ')
            value = value.strip()
            if not head or not value or '?' in head or head.startswith('*'):
                return None
            if value.startswith('<') and value.endswith('>') and value.count('<') == 1:
                parts.append((head, value[1:-1], None))
            elif '<' in value:
                return None
            else:
                if OUTPUT_STATE.search(head) and unquote(value).upper() in ON_WORDS and not self.allow_outputs:
                    return None
                parts.append((head, None, value))
        return parts

    def hold(self, t, heads):
        """Each header read now — once a run, into `before` — so it can be put back. The ones
        read, in order; a header that cannot be read is left out (and so never moved)."""
        held = []
        for head in heads:
            if head not in self.before:
                got = self.ask(f'{head}?')
                t['steps'].append(got)
                if got.get('got') is None:
                    self.drain()
                    continue
                self.before[head] = unquote(got['got'])
            if head not in held:
                held.append(head)
        return held

    def spelled(self, head, value):
        """`value` as `head` takes it: quoted for string data (`:SENS:FUNC "FADM"`)."""
        v = str(value)
        if head.upper() in self.strings and not (len(v) >= 2 and v[0] == v[-1] == '"'):
            return '"' + v.replace('"', '""') + '"'
        return v

    def give_back(self, t, heads, key='restored_heads'):
        """Every held header written back to what it was, in order, and read again. A coupled
        pair (the 4263A's CALC2 IMAG takes CALC1 to REAL) may need a second pass; one that
        still reads otherwise fails the test — a unit left moved is said, never hidden."""
        heads = [h for h in heads if h in self.before]
        t.setdefault(key, [])
        t[key] += [[h, self.before[h]] for h in heads if [h, self.before[h]] not in t[key]]
        for attempt in range(2):
            for head in heads:
                t['steps'].append(self.ask(f'{head} {self.spelled(head, self.before[head])}'))
            moved = []
            for head in heads:
                back = self.ask(f'{head}?')
                t['steps'].append(back)
                kind = 'numeric' if as_number(self.before[head]) is not None else 'enum'
                if not same_value(self.before[head], back.get('got'), kind):
                    moved.append(f"{head} {back.get('got', back.get('error'))} (was {self.before[head]})")
            if not moved:
                return True
            self.drain()
        self.fail(t, 'not put back: ' + '; '.join(moved))
        return False

    def make_rig(self, t, scpi, parts):
        """Send a rig: placeholders take the unit's own present values (read first), fixed parts
        as written. Its headers, held for put-back; None when one could not be read (nothing sent)."""
        heads = self.hold(t, [h for h, _n, _f in parts])
        if len(heads) != len({h for h, _n, _f in parts}):
            t['why'] = 'a setting of the rig cannot be read, so it cannot be put back'
            return None
        t['restored_heads'] = [[h, self.before[h]] for h in heads]   # put back even if the try hangs
        line = ';'.join(f'{h} {self.spelled(h, self.before[h]) if name else fixed}' for h, name, fixed in parts)
        step = self.ask(line)
        t['steps'].append(step)
        if step.get('error') and not str(step['error']).startswith('no reply'):
            self.fail(t, step['error'])
        return heads

    def t_stack(self, t, scpi, arg):
        """A rig of plain settings (`AM:INT:FUNC <shape>;AM:INT:FREQ <freq>`, or with fixed parts
        as the 4263A's `:SENS:FUNC "FADM";:TRIG:SOUR BUS;…;:SOUR:FREQ <freq>`): every setting is
        read, the rig is sent with the unit's own values in its placeholders, each part must
        read what it was given with the error queue at 0, and every setting is put back. No
        output is switched on. False when the rig is not that shape: nothing has been written."""
        parts = self.rig_parts(scpi)
        if not parts:
            return False
        params = arg.get('parameters') or {}
        heads = self.make_rig(t, scpi, parts)
        if heads is None:
            return False
        for head, name, fixed in parts:
            back = self.ask(f'{head}?')
            t['steps'].append(back)
            want = self.before[head] if name else fixed
            kind = str((params.get(name) or {}).get('kind') or '') if name else ''
            kind = kind or ('numeric' if as_number(want) is not None else 'enum')
            if not same_value(want, back.get('got'), kind):
                self.fail(t, f"{head} read {back.get('got', back.get('error'))} after the rig, not {want}")
        self.errors_clear(t)
        self.give_back(t, heads)
        if t['verdict'] == 'pass':
            fixed = [f'{h} {f}' for h, _n, f in parts if f is not None]
            t.setdefault('notes', []).append(
                "its settings' own values, written back through the rig" if not fixed else
                f"set {'; '.join(fixed)} with the unit's own values in its placeholders; each read back, then all put back")
        return True

    def selector_of(self, head, value):
        """The selector a fixed set is one option of — the set with the same header whose
        arg.values names `value` — or None."""
        for ep in (self.endpoints.get('set') or {}).values():
            scpi = str((ep or {}).get('scpi') or '') if isinstance(ep, dict) else ''
            if '<' in scpi and header_of(scpi).upper() == head.upper() and any(
                    unquote(x).upper() == unquote(value).upper() for x in ((ep.get('arg') or {}).get('values') or [])):
                return ep
        return None

    def safe_setting(self, line):
        """One `HEADER VALUE` this SDK sets, never one a certificate withholds, never an output ON."""
        head, _, value = str(line).strip().partition(' ')
        if not value.strip() or re.search(r'[;\r\n]', line) or NEVER_RUN.search(line):
            return False
        if OUTPUT_STATE.search(head) and unquote(value).strip().upper() in ON_WORDS and not self.allow_outputs:
            return False
        return any(header_of((ep or {}).get('scpi')).upper() == head.upper()
                   for v in ('set', 'rig') for ep in (self.endpoints.get(v) or {}).values() if isinstance(ep, dict))

    def t_set(self, verb, command):
        v, ep = find_endpoint(self.endpoints, verb, command)
        arg = (ep or {}).get('arg') or {}
        kind = str(arg.get('kind') or 'unknown')
        scpi = str((ep or {}).get('scpi') or '')
        head = header_of(scpi)
        t = self.new_test(command, verb, command, scpi, kind)
        if ep is None:
            self.fail(t, f'the GUI drives {command}; this model\'s SDK has no such command')
            return self.step_done()
        if NEVER_RUN.search(scpi) or NEVER_RUN.search(command):
            t['verdict'], t['why'] = 'withheld', 'never set by a certificate (calibration, security, comms, files, memory)'
            return self.step_done()
        if ';' in scpi and self.t_stack(t, scpi, arg):
            return self.step_done()
        if ';' in scpi or scpi.count('<') > 1 or kind == 'multi':
            t['verdict'], t['why'] = 'not exercised', t.get('why') or 'sets several values in one command'
            return self.step_done()
        # ONE OPTION, FIXED (`:CALCulate1:FORMat CS`, `:DISPlay:STATe OFF` — a selector's
        # individual, owner 2026-11-11): the same test as its selector, with that one value —
        # read, set, read back, queue at 0, put back — and the selector's own needs/couples.
        _h, _sp, fixed = scpi.strip().partition(' ')
        fixed = fixed.strip()
        if '<' not in scpi and fixed and kind in ('none', 'unknown', 'enum', 'bool'):
            sel = self.selector_of(head, fixed)
            sel_arg = (sel or {}).get('arg') or {}
            arg = {**sel_arg, 'values': [fixed]}
            kind = str(sel_arg.get('kind') or '')
            kind = kind if kind in ('enum', 'bool') else ('numeric' if as_number(fixed) is not None else 'enum')
            if kind == 'numeric':
                kind = 'enum'                    # one value as written, not a range
            t['what'] = f'its one value {fixed}: set, read back and put back'
        elif kind == 'none' or '<' not in scpi:
            t['verdict'], t['why'] = 'not exercised', 'the SDK names no value for it to take'
            return self.step_done()
        rb = self.ask(f'{head}?')
        t['steps'].append(rb)
        original = rb.get('got')
        if original is None:
            if kind in ('numeric', 'integer', 'enum', 'bool'):
                self.fail(t, f"cannot be read back ({head}?): {rb.get('error')}")
            else:
                t['verdict'], t['why'] = 'not exercised', f"{kind}: cannot be read back to write it again"
            self.drain()
            return self.step_done()
        original = self.before.get(head, unquote(original))
        values = []
        if kind in ('numeric', 'integer'):
            limits = {'MIN': None, 'MAX': None}
            # IEEE 488.2 COMMON COMMANDS (*ESE, *SRE, *PSC…) TAKE NO MIN|MAX: the
            # 33210A answers `*ESE? MIN` with -108 "Parameter not allowed" after a
            # 5 s read timeout, and the MAX after it ran the try past its deadline
            # ("hung", the unit marked disconnected), 2026-11-07. Not asked.
            # A refused MIN is the same answer for MAX: not asked either.
            for end in (() if head.startswith('*') else ('MIN', 'MAX')):
                s = self.ask(f'{head}? {end}')
                t['steps'].append(s)
                limits[end] = as_number(s.get('got')) if not s.get('error') else None
                if limits[end] is None:
                    break
            if limits['MIN'] is None or limits['MAX'] is None:
                # The unit will not say; the SDK's own range is what is tried — and for an
                # IEEE 488.2 common command with none, the standard's own (COMMON_RANGES).
                self.drain()
                limits = {'MIN': as_number(arg.get('min')), 'MAX': as_number(arg.get('max'))}
                t['range_from'] = 'sdk'
                common = COMMON_RANGES.get(head.upper())
                if common and (limits['MIN'] is None or limits['MAX'] is None):
                    limits = {'MIN': common[0], 'MAX': common[1]}
                    t['range_from'] = 'ieee 488.2'
            else:
                t['range_from'] = 'unit'
            t['range'] = [limits['MIN'], limits['MAX']]
            sdk_min, sdk_max = as_number(arg.get('min')), as_number(arg.get('max'))
            if t['range_from'] == 'unit':
                if sdk_min is not None and sdk_min < limits['MIN'] - 1e-12:
                    self.fail(t, f"SDK says it goes down to {sdk_min:g}; the unit stops at {limits['MIN']:g}")
                if sdk_max is not None and sdk_max > limits['MAX'] + 1e-12:
                    self.fail(t, f"SDK says it goes up to {sdk_max:g}; the unit stops at {limits['MAX']:g}")
            ends = [limits['MIN'], limits['MAX']]
            ed = self.edits.get(f'{verb}:{command}') or {}
            if ed.get('min') is not None or ed.get('max') is not None:
                ends = [ed['min'] if ed.get('min') is not None else ends[0],
                        ed['max'] if ed.get('max') is not None else ends[1]]
                t['range_tried'] = ends
            values = [x for x in ends if x is not None]
            # A FEW VALUES, NOT TWO: the ends and points between them (test_points), or the
            # standard's own for a 488.2 register — a set that only ever met MIN and MAX
            # never showed it takes an ordinary value.
            common = COMMON_RANGES.get(head.upper())
            if common and t.get('range_from') == 'ieee 488.2':
                values += list(common[2])
            elif [x for x in (as_number(v) for v in arg.get('steps') or []) if x is not None]:
                # THE UNIT'S OWN STEPS, when the SDK names them: a 34401A NPLC takes 0.02, 0.2,
                # 1, 10 or 100 and nothing between — a geometric 12 only tested its rounding.
                values = [x for x in (as_number(v) for v in arg['steps']) if x is not None]
            elif len(values) == 2:
                values[1:1] = test_points(values[0], values[1], kind == 'integer')
            values += [x for x in (as_number(v) for v in ed.get('values') or []) if x is not None]
            seen = set()
            values = [x for x in values if not (x in seen or seen.add(x))]
            if not values:
                t['verdict'], t['why'] = 'not exercised', 'neither the unit nor the SDK gives a range: only written back'
                values = []
            values = [repr(x) if kind == 'numeric' else str(int(x)) for x in values]
        elif kind in ('enum', 'bool'):
            mine = (self.edits.get(f'{verb}:{command}') or {}).get('values')
            values = [str(x) for x in (mine or arg.get('values') or [])][:MAX_ENUM_VALUES]
        elif kind == 'string':
            # One plain text, written and read back — or the person's own — then the old one again.
            mine = (self.edits.get(f'{verb}:{command}') or {}).get('values')
            values = [str(x) for x in (mine or [STRING_PROBE])][:MAX_ENUM_VALUES]
        withheld = []
        if OUTPUT_STATE.search(head) and not self.allow_outputs:
            withheld = [x for x in values if x.upper() in ON_WORDS]
            values = [x for x in values if x.upper() not in ON_WORDS]
        lo, hi = (t.get('range') or [None, None]) if t.get('range_from') == 'unit' else (None, None)
        # COUPLED SETTINGS (arg.couples): headers this one moves when set (the 4263A's CALC2
        # IMAG takes CALC1 to REAL, PHAS to MLIN, and CALC1 moves CALC2 back) — held now, put
        # back after it. NEEDS (arg.needs {option: [settings]}): an option the unit takes
        # only in another state (CS/LS under FIMP, CP/LP under FADM; -141 otherwise, bench
        # 2026-11-12) is tried with those settings made first; they are put back first.
        couples = self.hold(t, [h for h in (arg.get('couples') or []) if h != head])
        t['restored_after'] = [[h, self.before[h]] for h in couples]
        needs = {unquote(k).upper(): v for k, v in (arg.get('needs') or {}).items()}
        moved = []
        for value in values:
            x = as_number(value) if kind in ('numeric', 'integer') else None
            pre = [str(ln).strip() for ln in needs.get(unquote(value).upper()) or [] if str(ln).strip()]
            if pre:
                unsafe = [ln for ln in pre if not self.safe_setting(ln)]
                if unsafe:
                    self.fail(t, f"{value}: its needed setting {unsafe[0]!r} is not one a certificate makes")
                    continue
                moved += [h for h in self.hold(t, [header_of(ln) for ln in pre]) if h not in moved]
                t['restored_first'] = [[h, self.before[h]] for h in moved]
                for ln in pre:
                    t['steps'].append(self.ask(ln))
                clear, why, code = self.queue(t)
                if not clear:
                    self.fail(t, f'{value}: the setting it needs was refused — {why}')
                    self.drain()
                    continue
                t.setdefault('notes', []).append(f"{value}: tried under {'; '.join(pre)} (the SDK's needs)")
            if x is not None and lo is not None and hi is not None and not lo - 1e-12 <= x <= hi + 1e-12:
                self.refusal(t, head, value, kind, lo, hi)
                continue
            at_limit = kind in ('numeric', 'integer') and t.get('range_from') == 'unit'
            ok, why, code = self.try_value(t, head, value, kind, at_limit)
            if not ok and code in COUPLED:
                self.drain()
                self.load_setups()
                found = self.find_setup(t, head, value, kind, original)
                if found:
                    other, needed, was = found
                    t.setdefault('needs', []).append({'value': value, 'setting': f'{other} {needed}',
                                                      'refused_in': f'{other} {was}', 'why': why})
                    t.setdefault('notes', []).append(
                        f'{value}: refused while {other} is {was} ({why}); works once {other} is {needed}')
                    t['tolerated'] = True        # the setup moved: every earlier setting is written again
                    continue
            if not ok:
                self.fail(t, why)
                if code not in (0, None):
                    t.setdefault('code', code)
        # Put it back as it was — what it needed first, then itself, then what it moves —
        # and, when a coupled setting moved, every setting before it.
        if moved:
            self.give_back(t, moved, 'restored_first')
        s = self.ask(f'{head} {self.spelled(head, original)}')
        t['steps'].append(s)
        t['restored'] = original
        if couples:
            self.give_back(t, couples, 'restored_after')
        if t.get('tolerated'):
            for other, value in self.before.items():
                if other != head:
                    t['steps'].append(self.ask(f'{other} {self.spelled(other, value)}'))
            t['steps'].append(self.ask(f'{head} {self.spelled(head, original)}'))
        if not values and t['verdict'] == 'pass':
            t['verdict'], t['why'] = 'not exercised', t.get('why') or f'{kind}: only its own value written back'
        if withheld:
            if t['verdict'] == 'pass':
                t['verdict'] = 'withheld'
            t['why'] = (t.get('why', '') + ' · ' if t.get('why') else '') + \
                f"{', '.join(withheld)} withheld: it would energise the output (run with outputs allowed)"
        self.errors_clear(t)
        self.step_done()

    def try_value(self, t, head, value, kind, at_limit=False):
        """Set one value, read it back, ask the queue: (ok, why, code). Fails nothing itself."""
        s = self.ask(f'{head} {value}')
        t['steps'].append(s)
        if s.get('error'):
            return False, f'{head} {value}: {s["error"]}', None
        if re.search(r'(^|:)(FUNC(tion)?)$', head, re.I) and str(value).upper() in ('VOLT:AC', 'CURR:AC', 'FREQ', 'PER'):
            self.sleep(0.5)
        back = self.ask(f'{head}?')
        t['steps'].append(back)
        agreed = same_value(value, back.get('got'), kind)
        if not agreed and kind == 'string' and back.get('got') is not None:
            # HELD FOR ONE EXCHANGE: the agent opens a link per exchange, and the 33210A clears
            # its DISP:TEXT message when that link closes — `DISP:TEXT?` alone always read "".
            # Set and read in one message; agreeing there, the setting works (2026-11-06).
            one = self.ask(f"{self.quoted(f'{head} {value}')};:{head.lstrip(':')}?")
            t['steps'].append(one)
            if same_value(value, str(one.get('got') or '').split(';')[-1], kind):
                agreed, back = True, one
                note = f'{value}: held only within one exchange — read back in the same message, cleared after'
                if note not in t.setdefault('notes', []):
                    t['notes'].append(note)
        if not agreed and kind in ('numeric', 'integer'):
            # A STEP IS SILENT: a unit that said why it moved the value (-221, a conflict cut
            # back) did not snap to a step — that is the readback disagreeing, still a fail.
            quiet, qwhy, code = self.queue(t)
            if not quiet:
                return False, f"set {value}, read back {back.get('got') or back.get('error')} — {qwhy}", code
            agreed = self.snapped(t, head, value, back.get('got'))
        t.setdefault('tried', []).append({'sent': value, 'read': back.get('got', back.get('error')),
                                          'agreed': agreed})
        clear, qwhy, code = self.queue(t, COUPLED if agreed and at_limit else (),
                                       f'reached {value}; the unit moved a coupled setting to get there')
        if not agreed:
            why = f"set {value}, read back {back.get('got') or back.get('error')}"
            return False, why + (f' — {qwhy}' if not clear else ''), code
        if not clear:
            return False, qwhy, code
        return True, '', 0

    def snapped(self, t, head, value, got):
        """True when the unit took `value` as its own nearest STEP: it read back another number
        within a decade, and that number written reads back itself. A 34401A rounds a range UP
        (3160 Ω -> the 10 kΩ range) and an NPLC to 0.02/0.2/1/10/100 (12 -> 100), 2026-11-07 —
        a working setting, failed as "set 12, read back 100". A wrong scale or a stuck value is
        not a fixed point, or not within a decade, and still fails."""
        sent, read = as_number(value), as_number(got)
        if sent is None or read is None or sent <= 0 or read <= 0 or not 0.1 <= read / sent <= 10:
            return False
        again = self.ask(f'{head} {got.strip()}')
        t['steps'].append(again)
        if again.get('error'):
            return False
        back = self.ask(f'{head}?')
        t['steps'].append(back)
        if not same_value(got.strip(), back.get('got'), 'numeric'):
            return False
        t.setdefault('snaps', []).append({'sent': value, 'step': unquote(got)})
        note = f'{value}: the unit takes its own steps — snapped to {unquote(got)}'
        if note not in t.setdefault('notes', []):
            t['notes'].append(note)
        return True

    def find_setup(self, t, head, value, kind, original):
        """The unit refused `head value` in its current state. Try it under each of the GUI's
        own enum settings in turn — the 33220A modulates SIN, not NOIS — putting both back
        after every try. (other, value it needed, what it was) for the first that works."""
        tries = 0
        for other, vals in self.setups:
            was = self.before.get(other)
            if other == head or was is None:
                continue
            for ov in vals:
                if same_value(ov, was, 'enum'):
                    continue
                if tries >= SETUP_TRIES:
                    return None
                tries += 1
                self.fresh_try(head)
                t['steps'].append(self.ask(f'{other} {ov}'))
                self.drain()
                ok, _why, _code = self.try_value(t, head, value, kind)
                t['steps'].append(self.ask(f'{head} {self.spelled(head, original)}'))
                t['steps'].append(self.ask(f'{other} {self.spelled(other, was)}'))
                self.drain()
                if ok:
                    return other, ov, was
        return None

    def refusal(self, t, head, value, kind, lo, hi):
        """A value the person typed outside the unit's own MIN…MAX: the unit must not take it."""
        s = self.ask(f'{head} {value}')
        t['steps'].append(s)
        back = self.ask(f'{head}?')
        t['steps'].append(back)
        got = as_number(back.get('got'))
        if got is None:
            self.fail(t, f"{value} (outside {lo:g} … {hi:g}): read back {back.get('got') or back.get('error')}")
        elif lo - 1e-12 <= got <= hi + 1e-12:
            t.setdefault('notes', []).append(
                f'{value} is outside the unit\'s range {lo:g} … {hi:g}: it refused it and kept {got:g}')
            self.queue(t, REFUSED | COUPLED, 'the refusal expected')
            self.drain()
            return
        else:
            self.fail(t, f'the unit took {value}, beyond its own range {lo:g} … {hi:g}')
        self.drain()

    def t_do(self, verb, command):
        v, ep = find_endpoint(self.endpoints, verb, command)
        scpi = str((ep or {}).get('scpi') or '')
        t = self.new_test(command, verb, command, scpi, 'run; the error queue must stay at 0')
        if ep is None:
            self.fail(t, f'the GUI runs {command}; this model\'s SDK has no such command')
        elif NEVER_RUN.search(scpi) or NEVER_RUN.search(command):
            t['verdict'], t['why'] = 'withheld', 'never run by a certificate (calibration, security, comms, files, memory)'
        elif not RUN_ACTIONS.match(scpi):
            t['verdict'], t['why'] = 'withheld', 'an action a certificate does not take: only *CLS *TRG *WAI *OPC *RST, INIT, TRIG and ABOR are run'
        elif '<' in scpi:
            t['verdict'], t['why'] = 'not exercised', 'takes arguments'
        else:
            s = self.ask(scpi)
            t['steps'].append(s)
            if s.get('error'):
                self.fail(t, s['error'])
            if '*RST' in scpi.upper():
                self.sleep(1.0)
                if hasattr(self.link, 'extend'):
                    self.link.extend()
                t['steps'].append(self.ask('*OPC?', timeout=RESET_REPLY_S))
            self.errors_clear(t, IGNORED, 'understood; nothing was armed for it in this state')
        self.step_done()

    def put_back(self):
        """After a *RST or a failed test: every value this run read first, written again, outputs last."""
        for t in self.tests:
            for head, value in t.get('restored_first') or []:
                self.fresh_try(head)
                self.exchange(self.quoted(f'{head} {self.spelled(head, value)}'))
            if t.get('restored') is not None:
                self.fresh_try(t['scpi'])
                head = header_of(t['scpi'])
                self.exchange(self.quoted(f"{head} {self.spelled(head, t['restored'])}"))
            for head, value in (t.get('restored_after') or []) + (t.get('restored_heads') or []):
                self.fresh_try(head)
                self.exchange(self.quoted(f'{head} {self.spelled(head, value)}'))
        for head, value in self.restore:
            self.fresh_try(head)
            self.exchange(self.quoted(f'{head} {value}'))
        if getattr(self, 'is_serial', False):
            self.exchange('SYSTem:LOCal')

    def merge(self):
        """A retry: its tests take the place of the same tests on the previous certificate."""
        if not self.previous:
            return
        fresh = {(t.get('verb'), t['name']): t for t in self.tests}
        merged, used = [], set()
        # A COMMAND THE GUI NO LONGER DRIVES LEAVES THE CERTIFICATE: the 4263A's retired
        # Fetch_Existing stayed on it as a failure through every "try again" after the
        # panel moved to Measure_Reading (owner, 2026-11-12).
        driven = {(v, c) for v, c in self.commands}
        for old in self.previous.get('tests') or []:
            key = (old.get('verb'), old['name'])
            if old['name'] in ('Left clean', 'SDK roles'):
                continue
            if old.get('command') and old['name'] == old['command'] and key not in fresh \
                    and (old.get('verb'), old['command']) not in driven:
                continue
            if key in fresh:
                merged.append(fresh[key])
                used.add(key)
            else:
                merged.append(old)
        merged += [t for k, t in fresh.items() if k not in used]
        self.tests = merged
        self.cert['retry'] = {'of': self.previous.get('finished'), 'tests': sorted(self.only or []),
                              'edits': self.edits}

    def t_final(self):
        t = self.new_test('Left clean', what='after the sweep the error queue reads 0')
        self.errors_clear(t)
        self.step_done()

    def t_roles(self):
        t = self.new_test('SDK roles', what="thing.json's roles, each backed by a passing command")
        # IEEE common, system, status and calibration commands answer on every instrument;
        # they prove the link, not the role. A status register is not a measurement.
        common = re.compile(r'^\s*:?(\*|SYST|STAT|CAL)', re.I)
        measures = re.compile(r'(^|[:;])\s*(MEAS|READ|FETC)', re.I)
        passed = [x for x in self.tests if x['verdict'] == 'pass' and x.get('command')
                  and not common.match(x.get('scpi') or '')]
        backing = {
            'metering': [x['command'] for x in passed
                         if x.get('numeric') or measures.search(x.get('scpi') or '')],
            # A setting the unit took and read back is the proof of a source, whether or
            # not the unit could say what its range is.
            'source': [x['command'] for x in passed if x.get('range_from') or x['verb'] in ('set', 'rig')],
            'monitoring': [x['command'] for x in passed if x['verb'] in ('get', 'nab')],
        }
        # A role its command never reached is unproven, not failed.
        now = score(dict(self.cert, tests=self.tests))
        unfinished = now['pending'] or now['by'].get('timeout')
        t['roles'] = {}
        for role in self.roles:
            if role == 'inputs':
                t['roles'][role] = 'connectors: from the BIM part, not testable over SCPI'
                continue
            proof = backing.get(role)
            if proof:
                t['roles'][role] = 'backed by ' + ', '.join(proof[:6])
            else:
                t['roles'][role] = 'NOT backed by any passing command'
                if unfinished:
                    t['verdict'], t['why'] = 'not exercised', f'role {role}: not proven yet, the run is not finished'
                else:
                    self.fail(t, f'role {role}: no passing command backs it')
        if not self.roles:
            t['verdict'], t['why'] = 'n/a', 'the family declares no roles'
        self.step_done()

    def finish(self):
        self.cert['finished'] = self.clock()
        self.cert['tests'] = self.tests
        for t in self.tests:
            t['help'] = advice(t, self.cert)
            if not t['help']:
                t.pop('help')
        counts = {}
        for t in self.tests:
            counts[t['verdict']] = counts.get(t['verdict'], 0) + 1
        self.cert['counts'] = counts
        self.cert['verdict'] = judge(self.cert)


# ── one command, tried again and again ───────────────────────────────────────
class TryTimeout(Exception):
    """A try ran past its deadline: the unit (or the bench) did not answer in time."""


class Deadline:
    """A link with a clock: each ask waits at most `reply_s`, and none starts after `try_s`.

    Without it one try could sit for minutes — 40 s per ask, asked twice, then a bench hold
    waited out for 10 min — and the page showed `…` with nothing to say. `extend()` gives the
    put-back its own fresh `try_s`: a timed-out try still writes back what it moved."""

    def __init__(self, link, reply_s, try_s, clock=time.time, slow=(), slow_reply_s=None,
                 per_test=False, slow_try_s=None):
        self.link, self.reply_s, self.try_s, self.clock = link, reply_s, try_s, clock
        self.end = clock() + try_s
        self.last = None
        # SLOW IS NOT HUNG: a self-test (*TST?) or a trace runs for many seconds before it
        # answers — the VISA agent gives these its bulk timeout — so they get `slow_reply_s`.
        self.slow = tuple(k.strip().upper() for k in slow if k.strip())
        self.slow_reply_s = slow_reply_s or reply_s
        # PER TEST (the whole-GUI sweep): every test, setup tried and put-back write is a try
        # of its own (Run.fresh_try), so the deadline is per step, not for the whole run.
        self.per_test = bool(per_test)
        self.base_try_s, self.slow_try_s = try_s, slow_try_s or try_s
        self.last_try_s = try_s

    def try_for(self, what):
        """The try budget for a test of `what` (its SCPI): the slow one for a slow command."""
        up = str(what or '').upper()
        return self.slow_try_s if any(k in up for k in self.slow) else self.base_try_s

    def limit(self, command):
        """How long an answer to `command` may take before it is hung."""
        up = str(command).upper()
        return self.slow_reply_s if any(k in up for k in self.slow) else self.reply_s

    def extend(self, try_s=None):
        if try_s is not None:
            self.try_s = self.last_try_s = try_s
        self.end = self.clock() + self.try_s

    def close(self):
        if hasattr(self.link, 'close'):
            self.link.close()

    def ask(self, command, timeout=None):
        left = self.end - self.clock()
        if left <= 0:
            raise TryTimeout(f'no answer within {self.try_s:g} s (stuck at {self.last or command})')
        self.last = command
        wait = min(timeout or self.limit(command), left)
        env = self.link.ask(command, wait)
        # NO REPLY IS HUNG: the agent answers every write, an error included; silence
        # means the unit or its link is stuck, and asking again only waits again.
        if str(env.get('error') or '').startswith('no reply within'):
            raise TryTimeout(f"no reply to {command} within {wait:g} s — hung")
        return env


DECLARED_WHY = 'declared on its sheet — it answers nothing, so failing these tests is expected'


def is_declared(device, library=None):
    """A unit its sheet declares (the 3235 router): its document says `status: declared` or
    `always_on`, or its sheet says `listen_only`. It answers nothing, so a test it fails is
    expected, and a try that hears nothing is no reason to disconnect it."""
    d = device or {}
    if str(d.get('status') or '') == 'declared' or str(d.get('always_on') or '').strip() in ('1', 'true'):
        return True
    return bool(library and declared_of(library, d))


SYNC_TRIES = 5


def in_step(run, serial):
    """(True, stale) when `*IDN?` comes back as THIS unit's identity, flushing up to
    SYNC_TRIES-1 answers that arrived late; (False, stale) when it never does.

    OUT OF STEP IS WORSE THAN SILENT: a link that hands back the answer to an earlier question
    (2026-11-06: `*IDN?` → `+0`, then `1`, then the identity — ROAD-3610) would let a try pass
    on someone else's answer. So a try only starts on a link proven in step."""
    stale = []
    # serial 0 is every module of a 66000A: then the model must agree as well
    model = str(((getattr(run, 'device', None) or {}).get('model')) or '').strip().upper()
    for _ in range(SYNC_TRIES):
        got = str(run.exchange('*IDN?').get('raw') or '')
        fields = [f.strip() for f in got.split(',')]
        if len(fields) >= 3 and (not serial or fields[2] == serial) and (
                not anonymous(serial) or not model or fields[1].upper() == model):
            return True, stale
        stale.append(got or '(nothing)')
    return False, stale


def _table_before(run, verb, command, allow_outputs=False):
    """{key: {'before': [...]}} from the SDK arg's own `before`, cleaned like a person's edit,
    with each setting's present value read into run.before for put-back; {} when there is none,
    when the person already edited this test, or when a line is not a setting this GUI makes."""
    key = f'{str(verb).lower()}:{command}'
    if run.edits.get(key):
        return {}
    _v, ep = find_endpoint(run.endpoints, verb, command)
    wanted = ((ep or {}).get('arg') or {}).get('before') or []
    if not wanted:
        return {}
    commands = [(str(verb).lower(), command)] + [(v, c) for v in ('set', 'rig') for c in (run.endpoints.get(v) or {})]
    clean, _why = clean_edits({key: {'before': list(wanted)}}, commands, run.endpoints, allow_outputs)
    if not clean or not clean.get(key, {}).get('before'):
        return {}
    for line in clean[key]['before']:
        head = header_of(line)
        if head in run.before:
            continue
        got = run.exchange(f'{head}?').get('raw')
        if got is None:
            return {}                            # cannot know what to put back: do not move it
        run.before[head] = unquote(got)
    return clean


def certify_command(link, device, api, verb, command, allow_outputs=False, clock=time.time,
                    reply_s=None, try_s=None, putback_s=None, declared=False,
                    slow=(), slow_reply_s=None, slow_try_s=None):
    """ONE command on THIS unit, tested the certificate's own way — the very test a whole-GUI
    sweep runs for it: a get asked alone and parsed as the SDK says; a set taken to the unit's
    own MIN and MAX, read back and put back; a do run only when it is on the allowlist. Every
    test ends with the error queue at 0.

    The instrument page's Certify button asks this again and again, so each call is ONE TRY:
    whatever an earlier try (or anyone) left in the error queue is drained first, so a try is
    judged on what it did, and every value it moved is written back before it answers.

    HUNG IS DISCONNECTED: a try that runs past `try_s` stops asking at once; what it moved gets
    `putback_s` more (a hung unit will not take it either), and the answer says `disconnected`
    so the caller drops its link and stops asking this unit. Not for a DECLARED unit: it answers
    nothing by design, so its failure is `expected` and nothing is disconnected.
    """
    if try_s:
        ep = find_endpoint((api or {}).get('endpoints') or {}, verb, command)[1] or {}
        is_slow = any(k.strip().upper() in str(ep.get('scpi') or command).upper() for k in slow if k.strip())
        link = Deadline(link, reply_s or try_s, (slow_try_s or try_s) if is_slow else try_s, clock,
                        slow=slow, slow_reply_s=slow_reply_s)
    run = Run(str(device.get('slug') or ''), device, [], api or {}, [], link,
              allow_outputs=allow_outputs, clock=clock)
    started = clock()
    # NOT SENT IS NOT THE COMMAND'S FAULT: the *IDN? step check, the drain and the
    # outputs-off all run before the command. A unit that goes silent there (the 4263A
    # behind gateway .222, 2026-11-07: `:READ?` "timed out" on *IDN?) never heard the
    # command — the try says `not_sent`, and the book does not hold it against the command.
    sent = False
    tests = {'get': run.t_get, 'nab': run.t_get, 'set': run.t_set, 'rig': run.t_set, 'do': run.t_do}
    test = tests.get(str(verb or '').lower())
    # SAFETY, as in the sweep: before a set is taken to its MIN and MAX, every output/input
    # state the SDK names is read and switched OFF, and put back after (put_back).
    if str(verb or '').lower() in ('set', 'rig'):
        run.commands = sorted((v, c) for v in ('set', 'rig') for c, ep in (run.endpoints.get(v) or {}).items()
                              if OUTPUT_STATE.search(header_of((ep or {}).get('scpi'))))
    try:
        if getattr(run, 'is_serial', False):
            run.exchange('SYSTem:REMote')
            run.drain()
        if not declared:
            ok, stale = in_step(run, str(device.get('serial') or ''))
            if not ok:
                t = run.new_test(command, verb, command, what='one command')
                t['verdict'] = 'desync'
                t['why'] = (f"answers arrive out of step — *IDN? came back as {', '.join(stale[:3])}; "
                            'disconnected, nothing tested')
                return {'verdict': 'desync', 'why': t['why'], 'test': t, 'started': started,
                        'finished': clock(), 'serial': device.get('serial'), 'model': device.get('model'),
                        'resource': device.get('resource'), 'verb': verb, 'command': command,
                        'disconnected': True}
            if stale:
                run.flushed = stale
        run.drain()
        if run.commands:
            run.outputs_off()
            run.tests.pop()                      # the switch-off is not this try's verdict
        if test is None:
            run.fail(run.new_test(command, verb, command, what='one command'),
                     f'{verb!r} is not a verb a certificate tests ({", ".join(VERBS)})')
        else:
            sent = True
            # THE TABLE'S OWN "SET THIS FIRST" (arg.before, e.g. PWM:DEViation:DCYCle needs
            # FUNCtion PULSe — its MIN/MAX mean nothing in another function; owner's 33220A,
            # 2026-11-11): made first through the same checked path as a person's edit (only
            # this GUI's own settings, never an output switched on), each one read first so
            # put-back returns the unit to what it was.
            prereq = _table_before(run, verb, command, allow_outputs)
            if prereq:
                run.edits = {**run.edits, **prereq}
                run.edited(verb, command, test)
            else:
                test(verb, command)
    except TryTimeout as err:
        t = run.tests[-1] if run.tests else run.new_test(command, verb, command, what='one command')
        t['verdict'], t['why'] = 'timeout', str(err)
        if not sent:
            t['why'] = f'unit went silent before {command} was sent — {err}'
    finally:
        if isinstance(link, Deadline):
            link.try_s = putback_s or link.try_s
            link.extend()
        try:
            run.put_back()
        except TryTimeout:
            pass                                 # said already; the unit is not answering
    if not run.tests or run.tests[-1].get('command') != command:
        run.new_test(command, verb, command, what='one command')['verdict'] = 'timeout'
    t = run.tests[-1]
    if getattr(run, 'flushed', None):
        t.setdefault('notes', []).append(f"flushed {len(run.flushed)} late answer(s) first: {', '.join(run.flushed)}")
    out = {'verdict': t['verdict'], 'why': t.get('why'), 'test': t, 'started': started,
           'finished': clock(), 'serial': device.get('serial'), 'model': device.get('model'),
           'resource': device.get('resource'), 'verb': verb, 'command': command}
    # THE RESPONSE BACK: what the unit answered (a get), every value sent and what it read
    # back (a set), and the MIN … MAX it was taken between — kept with the try in the book.
    for k in ('answer', 'tried', 'range', 'range_from', 'needs'):
        if t.get(k) is not None:
            out[k] = t[k]
    if declared and out['verdict'] in ('fail', 'timeout'):
        out.update(verdict='expected', failed_as=t['verdict'],
                   why=f"{DECLARED_WHY} ({t['verdict']}: {t.get('why') or '—'})")
    elif out['verdict'] == 'timeout':
        out['disconnected'] = True
        if not sent:
            out['not_sent'] = True
    return out


# RESET AS NEEDED: a CERTIFY ALL that meets a hung, out-of-step or failing unit puts it back
# with this — status cleared, reset, waited on, cleared again — and goes on. Only steps a
# certificate may itself take (RUN_ACTIONS, *OPC?, *IDN?): a config line cannot slip
# anything else in.
RECOVER_SEQUENCE = tuple(c.strip() for c in _setting('recover_sequence', '*CLS, *RST, *OPC?, *CLS').split(',')
                         if c.strip())
# GENTLE FIRST: a unit that only sat behind other askers (a scope on a busy GPIB gateway,
# 2026-11-06) needs no *RST — that would wipe the setup others are reading. So round one
# only clears and proves it in step; the full sequence is for a unit that stays stuck.
RECOVER_GENTLE = tuple(c.strip() for c in _setting('recover_gentle', '*CLS').split(',') if c.strip())
RECOVER_SAFE = re.compile(r'^\s*\*(OPC|IDN)\?\s*$', re.I)


def recover(link, device, reply_s=None, try_s=None, clock=time.time, gentle=False):
    """ONE round of putting a stuck unit back: RECOVER_SEQUENCE, then *IDN? until it answers
    as THIS unit (late answers flushed, in_step). {ok, why, steps, flushed}. The caller —
    the page's CERTIFY ALL — waits and asks for another round while `ok` is false.

    *RST IS SAFE HERE: it is on the allowlist a certificate already runs (output OFF, every
    setting at its default), and every try writes back what it read before it moved it."""
    seq = [c for c in (RECOVER_GENTLE if gentle else RECOVER_SEQUENCE)
           if RUN_ACTIONS.match(c) or RECOVER_SAFE.match(c)]
    if try_s:
        link = Deadline(link, reply_s or try_s, try_s, clock)
    run = Run(str(device.get('slug') or ''), device, [], {}, [], link, clock=clock)
    steps, started = [], clock()
    out = {'serial': device.get('serial'), 'resource': device.get('resource'), 'started': started,
           'gentle': bool(gentle)}
    try:
        for c in seq:
            steps.append(run.ask(c))
        ok, stale = in_step(run, str(device.get('serial') or ''))
        if ok:
            run.drain()
        why = '' if ok else f"*IDN? never came back as {device.get('serial')}: {', '.join(stale[:3])}"
    except TryTimeout as err:
        ok, stale, why = False, [], str(err)
    except RuntimeError as err:                  # the bench held it past HOLD_WAIT_S
        ok, stale, why = False, [], str(err)
    out.update(ok=ok, why=why, flushed=stale, finished=clock(),
               steps=[f"{s.get('send')} → {s.get('got', s.get('error', 'done'))}" for s in steps])
    return out


# ── the book of certificates ────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS certificates (
  id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL, ts REAL NOT NULL, verdict TEXT NOT NULL,
  serial TEXT, gui_hash TEXT, sdk_hash TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS certificates_slug ON certificates (slug, ts);
CREATE TABLE IF NOT EXISTS command_tries (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, serial TEXT, model TEXT, resource TEXT,
  verb TEXT, command TEXT NOT NULL, verdict TEXT NOT NULL, why TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS command_tries_unit ON command_tries (serial, command, ts);
CREATE TABLE IF NOT EXISTS certify_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL NOT NULL, finished REAL, serial TEXT, model TEXT,
  resource TEXT, label TEXT, summary TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS certify_runs_unit ON certify_runs (serial, started);
CREATE TABLE IF NOT EXISTS failure_clears (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, serial TEXT, model TEXT, resource TEXT);
CREATE INDEX IF NOT EXISTS failure_clears_unit ON failure_clears (serial, ts);
"""

# A verdict no retry can change: everything else (fail, timeout, desync, error, aborted)
# is a FAILURE, and CLEAR FAILURES sets it aside. The instrument page's SETTLED is the same set.
SETTLED_VERDICTS = frozenset(('pass', 'withheld', 'expected', 'not exercised', 'absent'))


def _answered(verdict, answer, test):
    """True when `answer` is something the unit said: a passing try, or a step that got it."""
    if verdict == 'pass':
        return True
    return any(isinstance(st, dict) and st.get('got') == answer for st in test.get('steps') or [])


def _fold(r, verdict, why, ts, doc):
    """One try, in time order, onto a command's record."""
    r['counts'][verdict] = r['counts'].get(verdict, 0) + 1
    r.update(last=verdict, why=why, ts=ts)
    try:
        d = json.loads(doc)
    except (TypeError, ValueError):
        return
    # MIN AND MAX STORED: the unit's range is the latest try that found one — a
    # timed-out try that never asked does not erase what an earlier one learned.
    rng = d.get('range') or (d.get('test') or {}).get('range')
    if rng and any(x is not None for x in rng):
        r['min'], r['max'] = rng[0], rng[1]
        r['range_from'] = d.get('range_from') or (d.get('test') or {}).get('range_from')
    # THE LAST VALUE THE UNIT REALLY GAVE (ROAD-3615): an answer is kept only from a try the
    # unit answered — a pass, or a fail whose reading came back. A try kept before the fix
    # carries its error text as the answer; it is no answer and never overwrites one.
    answer = d.get('answer', (d.get('test') or {}).get('answer'))
    if answer is not None and _answered(verdict, answer, d.get('test') or {}):
        r['answer'] = answer
    if d.get('tried'):
        r['tried'] = d['tried']
    # THE SDK THE LATEST TRY WAS MADE WITH (ROAD-3608): a try counts toward the panel only
    # while the SDK is the one it was judged against.
    r['sdk_hash'] = d.get('sdk_hash')
    # OUTPUTS, AS THE LATEST TRY HAD THEM: allowed to switch on, or kept off. A try
    # from before the page asked (ROAD-3607) says nothing, so the record does not guess.
    if 'allow_outputs' in d:
        r['allow_outputs'] = bool(d['allow_outputs'])
    else:
        r.pop('allow_outputs', None)


class Book:
    def __init__(self, database=None, panels=None, library=None, link_factory=None, clock=time.time, flags=None,
                 reply_s=None, try_s=None, slow=None, slow_reply_s=None, slow_try_s=None):
        self.database = database or DATABASE
        self.panels = panels                     # device_panels.PANELS
        self.library = library                   # INSTRUMENTS root
        self.link_factory = link_factory or (lambda topic: BusLink(topic).open())
        self.clock = clock
        self.flags = flags                       # red_flags.TICKETS, or None
        # the sweep's Deadline: the per-command Certify's own tunables (ROAD-3606)
        self.reply_s = reply_s or SWEEP_REPLY_S
        self.try_s = try_s or SWEEP_TRY_S
        self.slow = SWEEP_SLOW if slow is None else tuple(slow)
        self.slow_reply_s = slow_reply_s or SWEEP_SLOW_REPLY_S
        self.slow_try_s = slow_try_s or SWEEP_SLOW_TRY_S
        self.lock = threading.Lock()
        self.db = None
        self.runs = {}                           # slug -> Run in progress

    def open(self):
        path = self.database
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False)
        except (OSError, sqlite3.Error):
            path = FALLBACK_DATABASE
            os.makedirs(os.path.dirname(path), exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False)
        db.executescript(SCHEMA)
        self.database, self.db = path, db
        return self

    def latest(self, slug):
        with self.lock:
            row = self.db.execute('SELECT doc FROM certificates WHERE slug=? ORDER BY ts DESC LIMIT 1',
                                  (slug,)).fetchone() if self.db is not None else None
        return rejudged(json.loads(row[0])) if row else None

    def untested(self, slug):
        """The test GUI for a unit with no certificate yet: what a run would test, none of it
        tried. Only ever drawn, never saved, so it proves nothing. None if there is no live panel."""
        try:
            device, frames, api, _text, _roles = self.inputs(slug)
        except ValueError:
            return None
        endpoints = (api or {}).get('endpoints') or {}
        commands = gui_commands(frames)
        tests = []
        for verb, command in commands:
            _verb, ep = find_endpoint(endpoints, verb, command)
            tests.append({'name': command, 'verb': verb, 'command': command,
                          'scpi': (ep or {}).get('scpi'), 'verdict': UNTESTED, 'steps': []})
        return {'slug': slug, 'model': device.get('model'), 'family': device.get('type'),
                'serial': device.get('serial'), 'resource': device.get('resource'),
                'verdict': UNTESTED, 'counts': {UNTESTED: len(tests)}, 'tests': tests,
                'gui_commands': [f'{v}:{c}' for v, c in commands]}

    def scpi_of(self, slug):
        """{verb:command: scpi} for the commands this unit's GUI drives; {} if it is not live."""
        try:
            _device, frames, api, _text, _roles = self.inputs(slug)
        except ValueError:
            return {}
        endpoints = (api or {}).get('endpoints') or {}
        return {f'{v}:{c}': (find_endpoint(endpoints, v, c)[1] or {}).get('scpi') for v, c in gui_commands(frames)}

    def certified(self, slug):
        """[command] whose latest result on this unit is a pass: a Certify try (or the same
        model's, as `record` shares them) or the latest certificate, whichever is newer."""
        console = self.panels.console(slug) if self.panels is not None else None
        if console is None:
            return []
        device = console[0]
        latest = {c: (r.get('ts') or 0, r.get('last')) for c, r in
                  self.record(device.get('serial'), device.get('model'), device.get('resource')).items()}
        cert = self.latest(slug) or {}
        for t in cert.get('tests') or []:
            command = t.get('command')
            if t.get('name') == command and (cert.get('finished') or 0) >= latest.get(command, (0,))[0]:
                latest[command] = (cert.get('finished') or 0, t.get('verdict'))
            # What a passing stack proved, for SDK commands the GUI may not test by name.
            if t.get('verdict') == 'pass':
                for cover in t.get('covers') or []:
                    if (cert.get('finished') or 0) >= latest.get(cover['command'], (0,))[0]:
                        latest[cover['command']] = (cert.get('finished') or 0, 'pass')
        return sorted(c for c, (_ts, verdict) in latest.items() if verdict == 'pass')

    def save(self, cert):
        with self.lock:
            self.db.execute('INSERT INTO certificates (slug, ts, verdict, serial, gui_hash, sdk_hash, doc) '
                            'VALUES (?,?,?,?,?,?,?)',
                            (cert['slug'], cert['finished'], cert['verdict'], cert.get('serial'),
                             cert.get('gui_hash'), cert.get('sdk_hash'), json.dumps(cert)))
            self.db.commit()

    def save_try(self, result):
        """One Certify try from the instrument page, kept: pass or fail, on which unit, when."""
        with self.lock:
            self.db.execute('INSERT INTO command_tries (ts, serial, model, resource, verb, command, verdict, why, doc) '
                            'VALUES (?,?,?,?,?,?,?,?,?)',
                            (result['finished'], result.get('serial'), result.get('model'), result.get('resource'),
                             result.get('verb'), result['command'], result['verdict'], result.get('why'),
                             json.dumps(result)))
            self.db.commit()

    def save_run(self, run, run_id=None):
        """THE SHMOO LOG: one CERTIFY ALL from the instrument page — every try, every value
        sent and read back, every reset — kept under its id. Saved as it goes (the page
        sends it again with the same id), so a closed tab still leaves what it did."""
        row = (run.get('started') or time.time(), run.get('finished'), run.get('serial'), run.get('model'),
               run.get('resource'), run.get('label'), run.get('summary'), json.dumps(run))
        with self.lock:
            if run_id is not None and self.db.execute('SELECT 1 FROM certify_runs WHERE id=?', (run_id,)).fetchone():
                self.db.execute('UPDATE certify_runs SET started=?, finished=?, serial=?, model=?, resource=?, '
                                'label=?, summary=?, doc=? WHERE id=?', row + (run_id,))
            else:
                run_id = self.db.execute('INSERT INTO certify_runs (started, finished, serial, model, resource, '
                                         'label, summary, doc) VALUES (?,?,?,?,?,?,?,?)', row).lastrowid
            self.db.commit()
        return run_id

    def shmoo_runs(self, serial, limit=20, model=None, resource=None):
        """[{id, started, finished, label, summary}] — this unit's CERTIFY ALL logs, newest first."""
        where, args = unit_where(serial, model, resource)
        with self.lock:
            rows = self.db.execute(f'SELECT id, started, finished, label, summary FROM certify_runs WHERE {where} '
                                   'ORDER BY started DESC LIMIT ?', args + (limit,)).fetchall()
        return [dict(zip(('id', 'started', 'finished', 'label', 'summary'), r)) for r in rows]

    def run_log(self, run_id):
        with self.lock:
            row = self.db.execute('SELECT doc FROM certify_runs WHERE id=?', (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def clear_failures(self, serial, model=None, resource=None):
        """CLEAR FAILURES (owner, 2026-11-11): every failed try this unit has had so far is set
        aside — kept in the book, never deleted, but no longer its record: a command whose
        tries were all failures reads "never certified" again, one that passed before its
        failures reads its pass. Returns how many tries were set aside."""
        where, args = unit_where(serial, model, resource)
        settled = tuple(SETTLED_VERDICTS)
        now = self.clock()
        with self.lock:
            hidden = self.db.execute(
                f'SELECT COUNT(*) FROM command_tries WHERE {where} AND ts <= ? '
                f'AND verdict NOT IN ({",".join("?" * len(settled))})', args + (now,) + settled).fetchone()[0]
            self.db.execute('INSERT INTO failure_clears (ts, serial, model, resource) VALUES (?,?,?,?)',
                            (now, serial, model, resource))
            self.db.commit()
        return hidden

    def cleared_at(self, serial, model=None, resource=None):
        """When this unit's failures were last cleared (0: never)."""
        where, args = unit_where(serial, model, resource)
        with self.lock:
            row = self.db.execute(f'SELECT MAX(ts) FROM failure_clears WHERE {where}', args).fetchone()
        return (row and row[0]) or 0

    def tries(self, serial, command, model=None, resource=None):
        """{verdict: n} of every try this unit has had of this command (failures cleared before excepted)."""
        where, args = unit_where(serial, model, resource)
        cleared = self.cleared_at(serial, model, resource)
        with self.lock:
            rows = self.db.execute(f'SELECT verdict, ts FROM command_tries WHERE {where} AND command=?',
                                   args + (command,)).fetchall()
        out = {}
        for verdict, ts in rows:
            if verdict in SETTLED_VERDICTS or ts > cleared:
                out[verdict] = out.get(verdict, 0) + 1
        return out

    def record(self, serial, model=None, resource=None):
        """{command: {last, why, ts, counts, allow_outputs}} — every command this unit has been tried on,
        its latest verdict first: what the instrument page's status column shows.

        THE SAME MODEL SHARES (owner 2026-11-07): a command THIS unit has never been tried on
        takes the latest result of another unit of the same model, marked `inherited`
        ({serial, resource} of that unit) — it counts as certified the same way. This unit's
        own tries always win, and one try of its own replaces the inherited result."""
        if anonymous(serial):
            where, args = unit_where(serial, model, resource)
        else:
            where, args = 'serial IS ? AND (? IS NULL OR model=?)', (serial, model, model)
        # CLEAR FAILURES: a failure from before this unit's last clear is not its record —
        # nor is another unit's, shown here as inherited.
        cleared = self.cleared_at(serial, model, resource)
        kept = lambda verdict, ts: verdict in SETTLED_VERDICTS or ts > cleared  # noqa: E731
        with self.lock:
            rows = self.db.execute(
                f'SELECT command, verdict, why, ts, doc FROM command_tries WHERE {where} '
                'ORDER BY ts', args).fetchall()
            others = self.db.execute(
                f'SELECT command, verdict, why, ts, doc, serial, resource FROM command_tries '
                f'WHERE model IS ? AND NOT ({where}) ORDER BY ts', (model,) + args).fetchall() if model else []
        out = {}
        rows = [r for r in rows if kept(r[1], r[3])]
        others = [r for r in others if kept(r[1], r[3])]
        for command, verdict, why, ts, doc in rows:
            _fold(out.setdefault(command, {'counts': {}}), verdict, why, ts, doc)
        # the other units of this model, each kept apart; the one tried most recently gives the result
        theirs = {}
        for command, verdict, why, ts, doc, unit_serial, unit_resource in others:
            if command in out:
                continue
            per = theirs.setdefault(command, {})
            r = per.setdefault((unit_serial, unit_resource), {'counts': {}})
            _fold(r, verdict, why, ts, doc)
            r['inherited'] = {'serial': unit_serial, 'resource': unit_resource}
        for command, per in theirs.items():
            out[command] = max(per.values(), key=lambda r: r['ts'])
        return out

    def inputs(self, slug):
        """(device, frames, api, api_text, roles) for a live VISA panel, or raises ValueError why not."""
        console = self.panels.console(slug) if self.panels is not None else None
        if console is None:
            raise ValueError(f'no live panel {slug!r}')
        device, frames = console
        if not is_instrument(device):
            raise ValueError(f'{slug} is not a VISA instrument')
        path = api_path(self.library, device)
        if path is None:
            raise ValueError(f"no SDK for {device.get('type')}/{device.get('model')} in the instrument library")
        with open(path, encoding='utf-8') as fh:
            text = fh.read()
        # the roles come from the device's BIM part (device.part, ROAD-3565); the family's
        # thing.json is the fallback for a panel presented before parts were named
        roles = bim_part.roles(device.get('part')) or roles_of(self.library, device.get('type'))
        return device, frames, json.loads(text), text, roles

    def status(self, slug):
        """{verdict, valid, why, ts, running?} — what the shell's gate reads."""
        run = self.runs.get(slug)
        if run is not None:
            return {'slug': slug, 'valid': False, 'running': True, 'progress': dict(run.progress),
                    'tests': [dict(t) for t in run.tests],
                    'why': 'being certified now'}
        cert = self.latest(slug)
        console = self.panels.console(slug) if self.panels is not None else None
        if console is not None and is_instrument(console[0]) and declared_of(self.library, console[0]):
            return {'slug': slug, 'valid': True, 'verdict': 'declared', 'unlocked_by': 'declared',
                    'rule': 'declared listen-only on its sheet',
                    'note': 'listen-only, declared on its sheet — answers nothing, so there is nothing to test'}
        try:
            device, frames, _api, text, _roles = self.inputs(slug)
        except ValueError as err:
            return {'slug': slug, 'valid': False, 'why': str(err), 'verdict': (cert or {}).get('verdict')}
        sdk = hashlib.sha256(text.encode()).hexdigest()[:16]
        if cert is None:
            out, why = {'slug': slug, 'verdict': None}, 'never certified'
        else:
            out = {'slug': slug, 'verdict': cert['verdict'], 'ts': cert.get('finished'), 'counts': cert.get('counts'),
                   'tests': [dict(t) for t in cert.get('tests') or []],
                   'aborted': cert.get('aborted')}
            why = self.certificate_why(cert, device, frames, sdk)
        if why is None:
            out.update(valid=True, unlocked_by='certificate',
                       rule=f"the whole-GUI certificate ({cert['verdict']}) of this unit, this GUI and this SDK, "
                            f'under {VALID_DAYS:g} days old')
            return out
        # EVERY COMMAND CERTIFIED ON THE PAGE COUNTS TOO (ROAD-3608, owner: always do both).
        tries_why = self.tries_why(device, frames, sdk)
        if tries_why is None:
            out.update(valid=True, unlocked_by='command tries', certificate_why=why,
                       rule=f'every command this panel drives passed its own Certify try on this unit, '
                            f'with this SDK, under {VALID_DAYS:g} days old')
            return out
        out.update(valid=False, why=why, tries_why=tries_why)
        return out

    def tries_why(self, device, frames, sdk):
        """None when every command the panel drives (gui_commands) has a passing latest Certify
        try on this unit (or, as `record` shares them, on another unit of the exact same model),
        under VALID_DAYS old, made with this SDK (`sdk_hash` kept on the try); else why not."""
        commands = sorted({c for _v, c in gui_commands(frames)})
        if not commands:
            return 'the panel drives no command'
        record = self.record(device.get('serial'), device.get('model'), device.get('resource'))
        now, short = self.clock(), {}
        for command in commands:
            r = record.get(command)
            if not r:
                short.setdefault('never tried', []).append(command)
            elif r.get('last') == 'withheld' and 'energise' not in str(r.get('why') or ''):
                continue   # withheld by policy (calibration, security, …): nothing it could earn — not a gap
            elif r.get('last') != 'pass':
                short.setdefault(f"last try {r.get('last')}", []).append(command)
            elif now - (r.get('ts') or 0) > VALID_DAYS * 86400:
                short.setdefault(f'older than {VALID_DAYS:g} days', []).append(command)
            elif r.get('sdk_hash') != sdk:
                short.setdefault('tried with another SDK' if r.get('sdk_hash') else 'tried before the SDK was kept',
                                 []).append(command)
        if not short:
            return None
        n = sum(len(v) for v in short.values())
        return (f'{n} of {len(commands)} panel commands not certified by their own try — '
                + '; '.join(f"{k}: {', '.join(v[:4])}{' …' if len(v) > 4 else ''}" for k, v in short.items()))

    def certificate_why(self, cert, device, frames, sdk):
        """None when the latest whole-GUI certificate unlocks the panel; else why not."""
        why = None
        if cert['verdict'] not in UNLOCK:
            why = f"the last certificate {cert['verdict']}"
        elif str(device.get('serial') or '') != str(cert.get('serial') or ''):
            why = 'a different unit than the one certified'
        elif gui_hash(gui_commands(frames)) != cert.get('gui_hash'):
            why = 'the GUI changed since it was certified'
        elif sdk != cert.get('sdk_hash'):
            why = 'the SDK changed since it was certified'
        elif self.clock() - (cert.get('finished') or 0) > VALID_DAYS * 86400:
            why = f'older than {VALID_DAYS:g} days'
        return why

    def slug_of(self, model, serial, resource=None):
        """The live panel's key for this unit, or None."""
        if self.panels is None:
            return None
        with self.panels.lock:
            devices = dict(self.panels.devices)
        for key, d in devices.items():
            if str(d.get('model') or '') != str(model or ''):
                continue
            if resource and d.get('resource'):
                if str(d.get('resource')) == str(resource):
                    return key
            elif str(d.get('serial') or '') == str(serial or '') and not anonymous(serial):
                return key
        return None

    def start(self, slug, allow_outputs=False, retry=None, edits=None):
        """Begin a certification in the background. Returns (status, error).

        `retry` (['set:Set_Am_State', …]) tries just those tests again, with the person's
        `edits` ({key: {before, values, min, max}}), merged into the latest certificate —
        which must still be of this unit, this GUI and this SDK."""
        if slug in self.runs:
            return self.status(slug), None
        try:
            device, frames, api, text, roles = self.inputs(slug)
        except ValueError as err:
            return None, str(err)
        if declared_of(self.library, device):
            return None, f'{slug} is listen-only, declared on its sheet — it answers nothing, so it is not tested'
        previous, only = None, None
        commands = gui_commands(frames)
        clean, err = clean_edits(edits, commands, (api or {}).get('endpoints') or {}, allow_outputs)
        if err:
            return None, err
        if retry or clean:
            previous = self.latest(slug)
            if previous is None:                 # a stopped run's answers stand: it can be finished
                return None, 'there is no certificate to try again: test the whole GUI'
            if str(previous.get('serial') or '') != str(device.get('serial') or '') \
                    or previous.get('gui_hash') != gui_hash(commands) \
                    or previous.get('sdk_hash') != hashlib.sha256(text.encode()).hexdigest()[:16]:
                return None, 'the unit, the GUI or the SDK changed since that certificate: test the whole GUI'
            only = set(str(k) for k in (retry or [])) | set(clean)
            unknown = only - {f'{v}:{c}' for v, c in commands}
            if unknown:
                return None, f"not commands this GUI drives: {', '.join(sorted(unknown))}"

        def work():
            link = None
            try:
                link = self.link_factory(device['write_topic'])
                # NO REPLY IS HUNG, as for one Certify: a unit that stops answering ends the
                # run `aborted` within one reply limit, not 80 s per command left to ask.
                run.link = Deadline(link, self.reply_s, self.try_s, self.clock, slow=self.slow,
                                    slow_reply_s=self.slow_reply_s, per_test=True, slow_try_s=self.slow_try_s)
                cert = run.run()
                self.save(cert)
                self.flag(cert)
            except Exception as err:             # noqa: BLE001 — a run that could not finish says so
                # Not `failed`: nothing about the unit was proven either way.
                run.merge()                      # a stopped retry keeps what was already proven
                run.cert.update({'finished': self.clock(), 'verdict': 'aborted', 'tests': run.tests,
                                 'aborted': f'{type(err).__name__}: {err}'})
                self.save(run.cert)
                self.flag(run.cert)
            finally:
                self.runs.pop(slug, None)
                if link is not None and hasattr(link, 'close'):
                    link.close()

        run = Run(slug, device, frames, api, roles, None, allow_outputs=allow_outputs, clock=self.clock,
                  api_text=text, only=only, edits=clean, previous=previous)
        self.runs[slug] = run
        threading.Thread(target=work, name=f'certify-{slug}', daemon=True).start()
        return self.status(slug), None

    def flag(self, cert):
        if self.flags is None:
            return
        device = f"visa/{cert.get('family')}/{cert.get('model')}/{cert.get('slug')}"
        if cert.get('aborted'):
            self.flags.flag(device, cert.get('resource'), 'CERTIFICATE',
                            {'kind': 'failed', 'code': 'gui_certificate_aborted',
                             'why': f"GUI certificate aborted: {cert['aborted']}",
                             'elapsed_ms': 0})
        for t in cert.get('tests') or []:
            if t.get('verdict') in ('fail', 'failed', 'timeout', 'aborted', 'bad'):
                self.flags.flag(device, cert.get('resource'), t.get('scpi') or t.get('command') or t.get('name') or 'unknown',
                                {'kind': 'failed', 'code': 'gui_certificate_failed',
                                 'why': f"GUI certificate: {t.get('name', 'test')} — {t.get('why', '')}",
                                 'elapsed_ms': sum(int(s.get('ms') or 0) for s in t.get('steps') or [])})


# ── the certificate, as a page ──────────────────────────────────────────────
UNTESTED = 'not tested'                                  # Book.untested: drawn, never a stored verdict
TONE = {'aborted': 'warn', 'pass': 'ok', 'certified': 'ok', 'qualified': 'ok', 'fail': 'bad', 'failed': 'bad', 'partial': 'warn',
        'withheld': 'warn', 'not exercised': 'warn', 'n/a': 'na', 'absent': 'na', UNTESTED: 'warn', 'timeout': 'bad'}


def judge(cert):
    """The whole-GUI verdict, from the tests alone — one rule for a new run and for every
    certificate read back from the book (an older one keeps its tests, not its old word).

    A FULL PASS IS EVERY COMMAND IT RAN PASSING (owner, 2026-11-11: "34 out of 34 is a full
    pass, not a partial pass"): a command withheld BY POLICY — calibration, security, comms,
    files, memory, an action a certificate never takes — has no result it could earn and does
    not hold the verdict back. Still partial: a test not exercised, timed out, never reached
    (pending), or an output left off for want of "nothing is connected" (that one the run CAN
    still prove). A stopped run keeps 'aborted'."""
    if cert.get('aborted'):
        return 'aborted'
    tests = cert.get('tests') or []
    verdicts = [t.get('verdict') for t in tests]
    if any(v in ('fail', 'failed') for v in verdicts):
        return 'failed'
    if any(v in ('not exercised', 'timeout') for v in verdicts) or score(cert)['pending'] \
            or any(t.get('verdict') == 'withheld' and 'energise' in str(t.get('why') or '') for t in tests):
        return 'partial'
    return 'certified'


def rejudged(cert):
    """A certificate read back from the book, its verdict judged by today's rule."""
    if isinstance(cert, dict) and cert.get('tests') and cert.get('verdict') not in (None, UNTESTED, 'declared'):
        was = cert.get('verdict')
        cert['verdict'] = judge(cert)
        if was != cert['verdict']:
            cert['verdict_was'] = was
    return cert


def score(cert):
    """How far a certificate got, counted over the commands the GUI drives: {passed, total, by
    (verdict: n), pending (keys with no result)}. A stopped run has no counts, so it is worked
    out from its tests."""
    live = list(cert.get('gui_commands') or [])
    tests = {f"{t.get('verb')}:{t.get('command')}": t
             for t in (cert.get('tests') or []) if t.get('name') == t.get('command')}
    results = {key: t['verdict'] for key, t in tests.items()}
    by = {}
    settled = 0
    for key in live:
        if key in results:
            by[results[key]] = by.get(results[key], 0) + 1
            # Never sent by design, or not fitted: no result it could have earned. Output-on
            # stays in, because ticking "nothing is connected" lets the run prove it.
            if results[key] == 'absent' or (results[key] == 'withheld'
                                            and 'energise' not in str(tests[key].get('why') or '')):
                settled += 1
    return {'passed': by.get('pass', 0), 'total': len(live) - settled, 'settled': settled, 'by': by,
            'pending': [key for key in live if key not in results]}


def _edit_form(t, key, e):
    """The person's edits for one test: settings first, its values, its own min/max."""
    ed = t.get('edits') or {}
    kind = t.get('what') if t.get('verb') in ('set', 'rig') else ''
    rng = t.get('range') or [None, None]
    suggest = ''.join(
        f'<button type=button class=use data-line="{e(n["setting"])}">use {e(n["setting"])}</button>'
        for n in t.get('needs') or [])
    fields = (f'<label>Settings to make first <small>(one per line: HEADER VALUE — the GUI\'s own settings; '
              f'put back after)</small><textarea name=before rows=2 placeholder="FUNCtion SIN">'
              f'{e(chr(10).join(ed.get("before") or []))}</textarea></label>'
              f'<div class=adder><select name=head><option value="">add a setting…</option></select>'
              f'<select name=value></select><button type=button class=add>add</button>{suggest}</div>')
    if kind in ('numeric', 'integer'):
        fields += (f'<div class=row><label>min <input name=min inputmode=decimal value="{e(ed.get("min", ""))}" '
                   f'placeholder="{e(rng[0])}"></label><label>max <input name=max inputmode=decimal '
                   f'value="{e(ed.get("max", ""))}" placeholder="{e(rng[1])}"></label>'
                   f'<label>more values <input name=values value="{e(", ".join(ed.get("values") or []))}" '
                   f'placeholder="e.g. 0.5, 2"></label></div>'
                   f'<div class=note>Blank = the unit\'s own MIN/MAX. A value outside the unit\'s range is a '
                   f'refusal test: the unit must not take it.</div>')
    elif kind in ('enum', 'bool'):
        fields += (f'<label>values to try <input name=values value="{e(", ".join(ed.get("values") or []))}" '
                   f'placeholder="blank = every value the SDK names"></label>')
    elif t.get('verb') in ('get', 'nab') and '<' in str(t.get('scpi') or ''):
        fields += (f'<label>argument <input name=values value="{e(", ".join(ed.get("values") or []))}"></label>')
    return f'<details class=edit data-key="{e(key)}"><summary>Edit this test</summary>{fields}</details>'


def render_html(cert):
    e = lambda x: html.escape(str(x if x is not None else '—'))   # noqa: E731
    when = lambda ts: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)) if ts else '—'  # noqa: E731
    live = set(cert.get('gui_commands') or [])
    untested = cert.get('verdict') == UNTESTED            # nothing to try again yet: only the whole GUI
    rows, helps = [], []
    for t in cert.get('tests') or []:
        key = f"{t.get('verb')}:{t.get('command')}"
        mine = key in live and t['name'] == t.get('command') and not untested
        steps = ''.join(
            f"<li><code>{e(s.get('send'))}</code> → {e(s.get('got', s.get('error')))}"
            f"<span class=ms>{e(s.get('ms'))} ms</span></li>" for s in t.get('steps') or [])
        extra = ''
        if t.get('range'):
            extra += f"<div class=note>range {e(t['range'][0])} … {e(t['range'][1])} (from the {e(t.get('range_from'))})</div>"
        if t.get('range_tried'):
            extra += f"<div class=note>tried {e(t['range_tried'][0])} … {e(t['range_tried'][1])} (edited)</div>"
        if t.get('edits', {}).get('before'):
            extra += f"<div class=note>made first: <code>{e('; '.join(t['edits']['before']))}</code> (edited)</div>"
        extra += ''.join(f'<div class=note>{e(n)}</div>' for n in t.get('notes') or [])
        if t.get('roles'):
            extra += ''.join(f'<div class=note><b>{e(k)}</b>: {e(v)}</div>' for k, v in t['roles'].items())
        # `or advice`: a certificate kept before help was written
        tips = [] if untested else (t.get('help') or advice(t, cert))
        help_ = ''.join(f'<div class=help>💡 {e(h)}</div>' for h in tips)
        if tips and t['verdict'] != 'pass':
            helps.append(f"<li><a href='#t{len(rows)}'>{e(t['name'])}</a> — {e(tips[0])}</li>")
        tags = (' <span class=tag>tried again</span>' if t.get('retried') else '') + \
               (' <span class=tag>edited</span>' if t.get('edits') else '')
        tick = (f"<label class=tick><input type=checkbox class=pick value='{e(key)}'"
                f"{' checked' if t['verdict'] in ('fail', 'timeout') else ''}> again</label>") if mine else ''
        rows.append(
            f"<tr id=t{len(rows)} class={TONE.get(t['verdict'], 'na')}><td><span class=pill>{e(t['verdict'])}</span>{tick}</td>"
            f"<td><b>{e(t['name'])}</b>{tags}<div class=sub>{e(t.get('verb'))} · <code>{e(t.get('scpi'))}</code></div>"
            f"<div class=sub>{e(t.get('what'))}</div>{extra}"
            f"{'<div class=why>' + e(t['why']) + '</div>' if t.get('why') else ''}{help_}"
            f"{_edit_form(t, key, e) if mine else ''}</td>"
            f"<td><ul>{steps}</ul></td></tr>")
    # What it never reached: a stopped run's remaining commands, ticked to finish them.
    points = score(cert)
    scpis = cert.get('scpi_of') or {}
    for key in points['pending']:
        verb, _, command = key.partition(':')
        rows.append(
            f"<tr id=t{len(rows)} class=warn><td><span class=pill>{e(UNTESTED)}</span><label class=tick>"
            f"<input type=checkbox class=pick value='{e(key)}' checked> run</label></td>"
            f"<td><b>{e(command)}</b><div class=sub>{e(verb)} · <code>{e(scpis.get(key))}</code></div>"
            f"<div class=sub>the run stopped before it got here</div></td><td></td></tr>")
    tally = dict(points['by'])
    if points['pending']:
        tally[UNTESTED] = len(points['pending'])
    counts = ' · '.join(f'{v} {k}' for k, v in sorted(tally.items()))
    percent = round(100 * points['passed'] / points['total']) if points['total'] else 0
    verdict = cert.get('verdict', '—')
    stopped = ''
    if cert.get('aborted'):
        hung = cert.get('hung') or {}
        where = (f"It stopped at <b>{e(hung.get('test'))}</b>: {e(hung.get('why'))}."
                 if hung else f"It stopped: {e(cert['aborted'])}.")
        left = (f"<b>{len(points['pending'])} command(s) were never tested.</b> They are listed at the end and "
                f"ticked; press <b>Finish the test</b> to run only those. " if points['pending'] else '')
        back = (f"<p><b>Its settings may not all be back as they were:</b> {e(cert['put_back'])}</p>"
                if cert.get('put_back') else '')
        stopped = (f"<section class=helpbox><h2>Why it stopped</h2><p>{where} A run stops at the first silence "
                   f"rather than keep asking a unit that may be hung, so this says nothing against the commands "
                   f"it never reached, and the answers before it stand.</p><p>{left}Silence is often a busy bench "
                   f"rather than a faulty unit: another run or panel on the same gateway, or the unit still "
                   f"working. Try it again before suspecting the unit.</p>{back}</section>")
    data = json.dumps({'slug': cert.get('slug'), 'setups': cert.get('setups') or {},
                       'again': 'Finish the test' if points['pending'] else 'Try again',
                       'allow_outputs': bool(cert.get('allow_outputs'))}).replace('</', '<\\/')
    retry = cert.get('retry')
    retried = (f"<dt>Tried again</dt><dd>{e(len(retry.get('tests') or []))} test(s) on {when(cert.get('finished'))}, "
               f"merged into the run of {when(retry.get('of'))}"
               f"{' — with your edits' if retry.get('edits') else ''}</dd>") if retry else ''
    helpbox = (f"<section class=helpbox><h2>Help</h2><ul>{''.join(helps)}</ul>"
               f"<p class=sub>Tick the tests to try again (the failed ones are ticked), edit any of them — a setting "
               f"to make first, the values it tries, your own min and max — and press <b>Try again</b>. Only the "
               f"ticked tests are run; the results replace theirs on this certificate. Every failure is also a "
               f"red-flag ticket.</p></section>") if helps else ''
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>GUI Certificate</title>
<style>
:root {{ --bg:#fbfaf7; --ink:#1d1d1b; --mute:#6b6b66; --line:#dedbd2; --ok:#1f7a3f; --bad:#b3261e; --warn:#9a6a00; --card:#fff; --tip:#eef4fb; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#141413; --ink:#ecebe6; --mute:#a3a29b; --line:#33332f; --ok:#5cc282; --bad:#f2867e; --warn:#e3b341; --card:#1d1d1b; --tip:#1d2733; }} }}
body {{ background:var(--bg); color:var(--ink); font:15px/1.45 system-ui, sans-serif; margin:0; padding:24px 16px; }}
main {{ max-width:1100px; margin:0 auto; }}
header, .helpbox {{ border:2px solid var(--line); border-radius:10px; padding:20px; background:var(--card); }}
.helpbox {{ margin-top:14px; background:var(--tip); }} .helpbox h2 {{ margin:0 0 6px; font-size:17px; }}
h1 {{ margin:0 0 4px; font-size:22px; }} .seal {{ float:right; font-size:20px; font-weight:700; padding:6px 14px; border-radius:8px; border:2px solid; }}
.score {{ float:right; clear:right; margin-top:8px; text-align:right; font-size:13px; color:var(--mute); }} .score b {{ display:block; font-size:24px; color:var(--ink); }}
.seal.ok {{ color:var(--ok); }} .seal.bad {{ color:var(--bad); }} .seal.warn {{ color:var(--warn); }}
dl {{ display:grid; grid-template-columns:max-content 1fr; gap:4px 16px; margin:14px 0 0; }} dt {{ color:var(--mute); }} dd {{ margin:0; overflow-wrap:anywhere; }}
.bar {{ position:sticky; top:0; z-index:2; display:flex; flex-wrap:wrap; gap:8px 14px; align-items:center; margin-top:14px; padding:10px 12px; background:var(--card); border:1px solid var(--line); border-radius:8px; }}
.bar .say {{ color:var(--mute); flex:1 1 220px; }}
button {{ font:inherit; padding:5px 12px; border-radius:6px; border:1px solid var(--line); background:var(--bg); color:var(--ink); cursor:pointer; }}
button.go {{ background:var(--ink); color:var(--bg); font-weight:600; }} button:disabled {{ opacity:.5; cursor:default; }}
table {{ width:100%; border-collapse:collapse; margin-top:14px; background:var(--card); table-layout:fixed; }}
/* Fixed columns: under auto layout the steps column (overflow-wrap:anywhere, so a min-content of one
   character) was squeezed to a letter per line by the long unbreakable SCPI in the command column. */
col.verdict {{ width:110px; }} col.cmd {{ width:38%; }} td {{ overflow-wrap:anywhere; }}
td {{ border-top:1px solid var(--line); padding:8px; vertical-align:top; }}
ul {{ margin:0; padding-left:16px; }} li {{ overflow-wrap:anywhere; }} code {{ font-size:13px; }}
.ms {{ color:var(--mute); margin-left:8px; font-size:12px; }} .sub, .note {{ color:var(--mute); font-size:13px; }}
.why {{ margin-top:4px; font-weight:600; }} .pill {{ font-weight:700; font-size:12px; text-transform:uppercase; display:block; }}
.help {{ margin-top:6px; padding:6px 8px; border-radius:6px; background:var(--tip); font-size:14px; }}
.tag {{ font-size:11px; border:1px solid var(--line); border-radius:4px; padding:0 5px; color:var(--mute); }}
.tick {{ display:block; margin-top:6px; font-size:13px; color:var(--mute); }}
details.edit {{ margin-top:6px; font-size:14px; }} details.edit summary {{ cursor:pointer; color:var(--mute); }}
details.edit label {{ display:block; margin-top:6px; }} details.edit .row {{ display:flex; flex-wrap:wrap; gap:8px; }}
details.edit .row label {{ flex:1 1 120px; }} textarea, input:not([type=checkbox]), select {{ font:13px ui-monospace, monospace; width:100%; box-sizing:border-box; padding:4px; border:1px solid var(--line); border-radius:4px; background:var(--bg); color:var(--ink); }}
.adder {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:4px; }} .adder select {{ width:auto; flex:1 1 140px; }}
tr.ok .pill {{ color:var(--ok); }} tr.bad .pill, tr.bad .why {{ color:var(--bad); }} tr.warn .pill, tr.warn .why {{ color:var(--warn); }}
@media (max-width:700px) {{ table {{ table-layout:auto; }} td {{ display:block; width:auto !important; }} }}
@media print {{ body {{ background:#fff; color:#000; }} .bar, .tick, details.edit, .helpbox p {{ display:none; }} }}
</style></head><body><main>
<header><span class="seal {TONE.get(verdict, 'na')}">{e(verdict).upper()}</span>
<div class=score><b>{points['passed']} / {points['total']}</b>{percent}% of the commands it tested pass{f"<br>{points['settled']} never sent" if points.get('settled') else ''}</div>
<h1>GUI Certificate — {e(cert.get('model'))} <small>{e(cert.get('family'))}</small></h1>
<div class=sub>Every command this unit's GUI drives, tested on this unit.</div>
<dl>
<dt>Unit</dt><dd>{e(cert.get('idn'))}</dd>
<dt>Serial</dt><dd>{e(cert.get('serial'))}</dd><dt>Firmware</dt><dd>{e(cert.get('firmware'))}</dd>
<dt>Resource</dt><dd>{e(cert.get('resource'))}</dd><dt>Panel</dt><dd>{e(cert.get('slug'))}</dd>
<dt>Tested</dt><dd>{when(cert.get('started'))} → {when(cert.get('finished'))}</dd>
{retried}
<dt>Result</dt><dd>{e(counts)}</dd>
<dt>GUI commands</dt><dd>{e(len(cert.get('gui_commands') or []))} (gui {e(cert.get('gui_hash'))}, sdk {e(cert.get('sdk_hash'))})</dd>
<dt>Outputs</dt><dd>{'allowed to switch on' if cert.get('allow_outputs') else 'kept off; switching on withheld'}</dd>
{'<dt>Aborted</dt><dd>' + e(cert['aborted']) + '</dd>' if cert.get('aborted') else ''}
</dl></header>
{stopped}
{helpbox}
<div class=bar>
<button type=button class=go id=again{' hidden' if untested else ''}>Try again</button>
<button type=button id=failed{' hidden' if untested else ''}>Tick the failed</button>
<button type=button id=none{' hidden' if untested else ''}>Untick all</button>
<button type=button{' class=go' if untested else ''} id=whole>{'Test this GUI' if untested else 'Test the whole GUI again'}</button>
<label><input type=checkbox id=outputs{' checked' if cert.get('allow_outputs') else ''}> outputs may be switched on — nothing is connected</label>
<span class=say id=say></span>
</div>
<table><colgroup><col class=verdict><col class=cmd><col class=steps></colgroup>{''.join(rows)}</table>
</main>
<script type=application/json id=cert-data>{data}</script>
<script>{_PAGE_JS}</script>
</body></html>"""


_PAGE_JS = r"""
(() => {
  const D = JSON.parse(document.getElementById('cert-data').textContent);
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const say = (t) => { $('#say').textContent = t; };
  const picks = () => $$('.pick');
  const count = () => { const n = picks().filter(p => p.checked).length; $('#again').textContent = n ? `${D.again} (${n})` : D.again; $('#again').disabled = !n; };
  // the setting adder: the GUI's own enum settings, and their values
  for (const d of $$('details.edit')) {
    const head = $('select[name=head]', d), value = $('select[name=value]', d), box = $('textarea[name=before]', d);
    for (const h of Object.keys(D.setups).sort()) head.add(new Option(h, h));
    head.onchange = () => { value.innerHTML = ''; for (const v of D.setups[head.value] || []) value.add(new Option(v, v)); };
    const add = (line) => { box.value = (box.value.trim() ? box.value.trim() + '\n' : '') + line; mark(d); };
    $('button.add', d).onclick = () => { if (head.value && value.value) add(`${head.value} ${value.value}`); };
    for (const b of $$('button.use', d)) b.onclick = () => add(b.dataset.line);
    d.addEventListener('input', () => mark(d));
  }
  function mark(d) { const p = $(`.pick[value="${CSS.escape(d.dataset.key)}"]`); if (p) { p.checked = true; count(); } }
  function edits(keys) {
    const out = {};
    for (const d of $$('details.edit')) {
      if (!keys.includes(d.dataset.key)) continue;
      const ed = {}, f = (n) => { const el = $(`[name=${n}]`, d); return el ? el.value.trim() : ''; };
      if (f('before')) ed.before = f('before').split('\n').map(s => s.trim()).filter(Boolean);
      if (f('values')) ed.values = f('values').split(/[,\n]/).map(s => s.trim()).filter(Boolean);
      if (f('min') !== '') ed.min = f('min');
      if (f('max') !== '') ed.max = f('max');
      if (Object.keys(ed).length) out[d.dataset.key] = ed;
    }
    return out;
  }
  const buttons = () => $$('.bar button');
  async function go(body) {
    buttons().forEach(b => b.disabled = true);
    say('starting…');
    try {
      const res = await fetch('/api/os/certify', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug: D.slug, allow_outputs: $('#outputs').checked, ...body }) });
      const st = await res.json();
      if (!res.ok) { say(st.error || `HTTP ${res.status}`); buttons().forEach(b => b.disabled = false); count(); return; }
    } catch (err) { say(`the OS API did not answer: ${err.message}`); buttons().forEach(b => b.disabled = false); count(); return; }
    poll();
  }
  async function poll() {
    let st = {};
    try { st = await (await fetch(`/api/os/certify?slug=${encodeURIComponent(D.slug)}`, { cache: 'no-store' })).json(); } catch (err) { /* keep polling */ }
    if (st.running) {
      const p = st.progress || {};
      say(`${p.done || 0} / ${p.total || '?'} — ${p.now || ''}${p.held ? ' (waiting: ' + p.held + ')' : ''}`);
      return setTimeout(poll, 1000);
    }
    say(`done — ${st.verdict || 'no certificate'}${st.why ? ': ' + st.why : ''}. Loading the new certificate…`);
    setTimeout(() => location.reload(), 600);
  }
  $('#again').onclick = () => { const keys = picks().filter(p => p.checked).map(p => p.value); go({ retry: keys, edits: edits(keys) }); };
  $('#failed').onclick = () => { picks().forEach(p => p.checked = !!p.closest('tr.bad')); count(); };
  $('#none').onclick = () => { picks().forEach(p => p.checked = false); count(); };
  $('#whole').onclick = () => go({});
  picks().forEach(p => p.onchange = count);
  count();
  // Opened while this unit is already being tested: follow that run, and reload when it ends.
  fetch(`/api/os/certify?slug=${encodeURIComponent(D.slug)}`, { cache: 'no-store' }).then(r => r.json())
    .then(st => { if (st.running) { buttons().forEach(b => b.disabled = true); poll(); } }).catch(() => {});
})();
"""


BOOK = None


def book():
    """The process's book, opened on first use (needs device_panels and the library)."""
    global BOOK
    if BOOK is None:
        import device_panels
        import os_roots
        try:
            import red_flags
            flags = red_flags.TICKETS
        except Exception:                        # noqa: BLE001
            flags = None
        BOOK = Book(panels=device_panels.PANELS, library=os_roots.komand_library(), flags=flags).open()
    return BOOK
