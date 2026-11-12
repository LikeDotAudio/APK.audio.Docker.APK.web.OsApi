# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: one command, tried again and again (certify_command), and recover."""

import time

from .settings import VERBS, _setting, anonymous
from .guard import OUTPUT_STATE, RECOVER_SAFE, RUN_ACTIONS
from .plan import declared_of, find_endpoint, header_of
from .replies import unquote
from .edits import clean_edits
from .link import Deadline, TryTimeout
from .run import Run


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
