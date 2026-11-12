# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the tunables (config.ini [certificates], [instrument] certify_*) and the small rules read off them."""

import configparser
import os
import re


# config.ini sits beside the package, in SRC/ (it did when this was one gui_certificate.py).
_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
