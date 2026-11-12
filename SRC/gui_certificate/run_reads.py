# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: Run's gets, nabs, stacks and rigs (a part of Run, run.py)."""

import re

from .settings import FRESH_SEQUENCE, IGNORED, ON_WORDS, stale_code
from .guard import NEVER_RUN, OUTPUT_STATE, RECOVER_SAFE, RUN_ACTIONS
from .plan import find_endpoint, header_of
from .replies import as_number, matches_returns, query_key, same_value, stack_answers, unquote


class RunReads:
    """Run's reads: each get/nab asked alone, stacked answers credited, rigs made and given
    back. A part of Run (run.py), never used alone."""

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
