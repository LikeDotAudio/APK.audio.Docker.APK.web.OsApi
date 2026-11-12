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

# ONE PACKAGE, THE OLD NAMES. This was one gui_certificate.py (ROAD-3754); every name it had is
# re-exported here, so `import gui_certificate` and `from gui_certificate import …` read as before.
# A test that swaps a module global swaps it in the submodule that reads it.
from .settings import (
    ABSENT, ANONYMOUS_SERIALS, BOGUS, COMMON_RANGES, COUPLED, DATABASE, FALLBACK_DATABASE,
    FRESH_SEQUENCE, HELD, HOLD_WAIT_S, HOUR, IGNORED, MAX_EDIT_LINES, MAX_ENUM_VALUES, ON_WORDS,
    REFUSED, REPLY_TIMEOUT_S, RESET_REPLY_S, SETUP_TRIES, STALE, STRING_PROBE, SWEEP_REPLY_S,
    SWEEP_SLOW, SWEEP_SLOW_REPLY_S, SWEEP_SLOW_TRY_S, SWEEP_TRY_S, TEST_POINTS, UNLOCK, VALID_DAYS,
    VERBS, _CONFIG, _HERE, _instrument, _setting, absent_code, anonymous, stale_code, test_points,
    unit_where)
from .guard import NEVER_RUN, OUTPUT_STATE, RECOVER_SAFE, RUN_ACTIONS, _NeverRun
from .plan import (
    api_path, declared_of, find_endpoint, gui_commands, gui_hash, header_of, is_instrument,
    roles_of, sdk_hash_of)
from .replies import (
    ERROR, NR, NR1, advice, as_number, error_code, matches_returns, query_key, same_value,
    split_unquoted, stack_answers, unquote)
from .edits import clean_edits
from .link import BusLink, Deadline, TryTimeout
from .run import Run
from .verdict import TONE, UNTESTED, judge, rejudged, score
from .certify import (
    DECLARED_WHY, RECOVER_GENTLE, RECOVER_SEQUENCE, SYNC_TRIES, _table_before, certify_command,
    in_step, is_declared, recover)
from .book_store import Book, SCHEMA, SETTLED_VERDICTS, _answered, _fold
from .render import _PAGE_JS, _edit_form, render_html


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
