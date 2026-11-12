# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the verdict of a whole GUI, and its score."""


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
