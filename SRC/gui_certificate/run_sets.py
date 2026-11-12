# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: Run's sets — MIN/MAX, every value, setups tried, refusals (a part of Run, run.py)."""

import re

from .settings import (
    COMMON_RANGES, COUPLED, MAX_ENUM_VALUES, ON_WORDS, REFUSED, SETUP_TRIES, STRING_PROBE,
    test_points)
from .guard import NEVER_RUN, OUTPUT_STATE
from .plan import find_endpoint, header_of
from .replies import as_number, same_value, unquote


class RunSets:
    """Run's sets: each setting taken to the unit's own MIN and MAX and back, its values tried,
    the GUI's own setups tried when the state refuses it. A part of Run (run.py), never used alone."""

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
