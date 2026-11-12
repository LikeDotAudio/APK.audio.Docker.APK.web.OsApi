# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the verdict of a whole GUI, and its score."""

import re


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


# ── roles: derived from the results, never measured ─────────────────────────
_COMMON = re.compile(r'^\s*:?(\*|SYST|STAT|CAL)', re.I)
_MEASURES = re.compile(r'(^|[:;])\s*(MEAS|READ|FETC)', re.I)


def role_backing(tests):
    """{role: [passing commands that prove it]} — one rule for a run and for a certificate
    read back. IEEE common, system, status and calibration commands answer on every
    instrument; they prove the link, not the role (a status register is not a measurement).
    A setting the unit took (set / rig) proves a source, whether or not it named its range."""
    passed = [x for x in tests if x.get('verdict') == 'pass' and x.get('command')
              and not _COMMON.match(x.get('scpi') or '')]
    return {
        'metering': [x['command'] for x in passed if x.get('numeric') or _MEASURES.search(x.get('scpi') or '')],
        'source': [x['command'] for x in passed if x.get('range_from') or x.get('verb') in ('set', 'rig')],
        'monitoring': [x['command'] for x in passed if x.get('verb') in ('get', 'nab')],
    }


def _rederive_roles(cert):
    """An 'SDK roles' test stored by an older rule is judged again from the certificate's own
    results (a 66101A read 31/31 pass and FAILED: the 2026-11-09 rule did not count its
    passing Set_Levels / Set_Output as a source). Only a failed one is lifted; a role still
    unbacked stays failed."""
    t = next((x for x in cert.get('tests') or [] if x.get('name') == 'SDK roles'), None)
    if not t or t.get('verdict') not in ('fail', 'failed') or not isinstance(t.get('roles'), dict):
        return
    backing = role_backing([x for x in cert['tests'] if x is not t])
    roles, missing = {}, []
    for role, said in t['roles'].items():
        if role == 'inputs':
            roles[role] = said
            continue
        proof = backing.get(role)
        if proof:
            roles[role] = 'backed by ' + ', '.join(proof[:6])
        else:
            roles[role] = 'NOT backed by any passing command'
            missing.append(role)
    if not missing:
        t['roles'], t['verdict_was'], t['verdict'] = roles, t['verdict'], 'pass'
        t['why'] = 'every role is backed by a passing command (judged again by today\'s rule)'
        t['help'] = []


def rejudged(cert):
    """A certificate read back from the book, its verdict judged by today's rule."""
    if isinstance(cert, dict) and cert.get('tests'):
        _rederive_roles(cert)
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
