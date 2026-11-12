# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: Run's actions, put-back, merge, roles and finish (a part of Run, run.py)."""

import re

from .settings import IGNORED, RESET_REPLY_S
from .guard import NEVER_RUN, RUN_ACTIONS
from .plan import find_endpoint, header_of
from .replies import advice
from .verdict import judge, score


class RunVerdict:
    """Run's last steps: the actions (`do`), the put-back, the merge into a previous
    certificate, the roles and the verdict. A part of Run (run.py), never used alone."""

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
