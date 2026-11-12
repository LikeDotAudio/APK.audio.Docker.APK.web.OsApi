# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: Run — one certification of one unit's GUI. Its setup, the sweep and the
steps live here; the reads, the sets and the verdict are its parts (run_reads, run_sets, run_verdict)."""

import hashlib
import re
import time

from .settings import BOGUS, HELD, HOLD_WAIT_S, HOUR, MAX_ENUM_VALUES, absent_code
from .guard import NEVER_RUN, OUTPUT_STATE
from .plan import find_endpoint, gui_commands, gui_hash, header_of
from .replies import error_code, unquote
from .link import TryTimeout
from .run_verdict import RunVerdict
from .run_sets import RunSets
from .run_reads import RunReads


# ── one run ─────────────────────────────────────────────────────────────────
class Run(RunReads, RunSets, RunVerdict):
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
