# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""gui_certificate.py against a simulated instrument: state, MIN/MAX, an error queue, *CLS."""

import json
import os
import tempfile
import time
import unittest

import gui_certificate as gc


class FakeUnit:
    """A tiny SCPI instrument. `limits` per header; anything unknown is -113."""

    def __init__(self, serial='MY123', limits=None, enums=None, reject_cls=False):
        self.state = {'VOLT': '1.0', 'FUNC': 'VOLT', 'OUTP': '0', 'BEEP': '1'}
        self.limits = limits or {'VOLT': (0.0, 20.0)}
        self.enums = enums or {'FUNC': ('VOLT', 'VOLT:AC', 'RES'), 'OUTP': ('0', '1'), 'BEEP': ('0', '1')}
        self.errors, self.serial, self.reject_cls = [], serial, reject_cls
        self.sent = []

    def ask(self, command, timeout=None):
        self.sent.append(command)
        out = None
        for part in command.split(';'):
            out = self.one(part.strip())
        if isinstance(out, dict):
            return {'command': command, **out, 'elapsed_ms': 3}
        return {'command': command, 'raw': out, 'elapsed_ms': 3} if out is not None else \
            {'command': command, 'done': True, 'elapsed_ms': 3}

    def one(self, c):
        u = c.upper()
        if u == '*IDN?':
            return f'ACME,M1,{self.serial},1.2.3'
        if u == ':SYSTEM:ERROR?':
            return self.errors.pop(0) if self.errors else '+0,"No error"'
        if u == '*CLS':
            if not self.reject_cls:
                self.errors.clear()
            return None
        if u == '*RST':
            self.state.update({'VOLT': '0.0', 'OUTP': '0'})
            return None
        if u == '*OPC?':
            return '1'
        if u == '*TRG':
            self.errors.append('-211,"Trigger ignored"')
            return None
        head, _, value = c.partition(' ')
        head_u = head.upper().lstrip(':').rstrip('?')
        if head_u not in self.state:
            self.errors.append('-113,"Undefined header"')
            return {'error': 'timed out'} if head.endswith('?') else None
        if head.endswith('?'):
            if value.upper() in ('MIN', 'MAX'):
                if head_u not in self.limits:
                    self.errors.append('-224,"Illegal parameter value"')
                    return {'error': 'timed out'}
                lo, hi = self.limits[head_u]
                return repr(lo if value.upper() == 'MIN' else hi)
            return self.state[head_u] if head_u != 'FUNC' else f'"{self.state[head_u]}"'
        if head_u in self.limits:
            lo, hi = self.limits[head_u]
            if not lo <= float(value) <= hi:
                self.errors.append('-222,"Data out of range"')
                return None
        if head_u in self.enums:
            v = {'ON': '1', 'OFF': '0'}.get(value.upper(), value)
            v = ''.join(ch for ch in v if not ch.islower()) or v       # SCPI takes the long form too
            if v not in self.enums[head_u]:
                self.errors.append('-224,"Illegal parameter value"')
                return None
            value = v
        self.state[head_u] = value
        return None


API = {'model': 'M1', 'family': 'DMM', 'endpoints': {
    'get': {'Read_IDN': {'scpi': '*IDN?', 'returns': {'type': 'STR'}},
            'Get_Volt': {'scpi': 'VOLT?', 'returns': {'count': 1, 'type': 'NR3'}},
            'Get_Error_Queue': {'scpi': ':SYSTem:ERRor?'}},
    'set': {'Set_Volt': {'scpi': 'VOLT <value>', 'arg': {'kind': 'numeric', 'limits': 'query', 'min': 0, 'max': 20}},
            'Set_Func': {'scpi': ':FUNC <value>', 'arg': {'kind': 'enum', 'values': ['VOLTage', 'VOLTage:AC', 'RESistance']}},
            'Set_Outp': {'scpi': 'OUTP <state>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
            'Set_Beep': {'scpi': 'BEEP <value>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}}},
    'do': {'Reset_Device': {'scpi': '*RST'}, 'Calibrate': {'scpi': ':CAL:ALL'},
           'Sanitize': {'scpi': ':SYSTem:SECurity:IMMediate'}, 'Lan_Restart': {'scpi': ':SYSTem:COMMunicate:LAN:UPDate'},
           'Beep': {'scpi': ':SYSTem:BEEPer'}},
    'set': {}}}
API['endpoints']['set'] = {
    'Set_Volt': {'scpi': 'VOLT <value>', 'arg': {'kind': 'numeric', 'limits': 'query', 'min': 0, 'max': 20}},
    'Set_Func': {'scpi': ':FUNC <value>', 'arg': {'kind': 'enum', 'values': ['VOLTage', 'VOLTage:AC', 'RESistance']}},
    'Set_Outp': {'scpi': 'OUTP <state>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
    'Set_Beep': {'scpi': 'BEEP <value>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
    'Set_Lan_Ip': {'scpi': ':SYSTem:COMMunicate:LAN:IPADdress <value>', 'arg': {'kind': 'string'}}}


def frames(*commands):
    fields = {f'f{i}': {'komand_handler': {'komand_type': v, 'command': c}} for i, (v, c) in enumerate(commands)}
    return [('0_X/0_X.json', {'X': {'blocks': {'B': {'fields': fields}}}})]


GUI = frames(('get', 'Get_Volt'), ('set', 'Set_Volt'), ('set', 'Set_Func'), ('set', 'Set_Outp'), ('do', 'Reset_Device'))
DEVICE = {'type': 'DMM', 'model': 'M1', 'serial': 'MY123', 'write_topic': 'APK.audio/System/Protocols/visa/Device/DMM/M1/DevX/Write'}


def run(unit, gui=GUI, api=API, roles=('metering', 'source'), **kw):
    return gc.Run('M1_MY123', DEVICE, gui, api, list(roles), unit, sleep=lambda s: None, **kw).run()


def named(cert, name):
    return next(t for t in cert['tests'] if t['name'] == name)


class StackingUnit(FakeUnit):
    """Answers a stack the way a real unit does: one answer per question, joined by `;`."""

    def ask(self, command, timeout=None):
        self.sent.append(command)
        answers = []
        for part in command.split(';'):
            out = self.one(part.strip().lstrip(':') if part.strip().startswith(':V') else part.strip())
            if isinstance(out, dict):
                return {'command': command, **out, 'elapsed_ms': 3}
            if out is not None:
                answers.append(out)
        return {'command': command, 'raw': ';'.join(answers), 'elapsed_ms': 3} if answers else \
            {'command': command, 'done': True, 'elapsed_ms': 3}


def stack_api(scpi='VOLT?;:OUTP?'):
    api = json.loads(json.dumps(API))
    api['endpoints']['get']['Get_Outp'] = {'scpi': 'OUTPut?', 'returns': {'type': 'NR1'}}
    api['endpoints']['nab'] = {'All': {'scpi': scpi}}
    return api


class GuiCertificateTest(unittest.TestCase):
    def test_one_spelling_for_one_question(self):
        self.assertEqual(gc.query_key(':MEASure:VOLTage?'), gc.query_key('MEAS:VOLT?'))
        self.assertEqual(gc.query_key('STATus:QUEStionable:NTRansition?'), gc.query_key('STAT:QUES:NTR?'))
        self.assertEqual(gc.query_key('*IDN?'), '*IDN?')
        self.assertNotEqual(gc.query_key('MEAS:VOLT?'), gc.query_key('MEAS:CURR?'))
        self.assertNotEqual(gc.query_key('STAT:OPER?'), gc.query_key('STAT:OPER:EVEN?'))

    def test_a_reading_a_widget_only_listens_to_is_tested_too(self):
        gui = [('f', {'a': {'komand_listen': 'Get_Volt'}, 'b': {'komand_listen': 'All/voltage'},
                      'c': {'komand_listen': 'Set_Thing/x', 'komand_handler': {'komand_type': 'set', 'command': 'Set_Thing'}}})]
        self.assertEqual(gc.gui_commands(gui), [('nab', 'All'), ('nab', 'Get_Volt'), ('set', 'Set_Thing')])

    def test_a_listened_command_the_sdk_has_as_an_action_is_never_sent(self):
        unit = FakeUnit()
        gui = [('f', {'a': {'komand_listen': 'Reset_Device'}})]
        cert = run(unit, gui=gui, roles=())
        self.assertEqual(named(cert, 'Reset_Device')['verdict'], 'not exercised')
        self.assertNotIn('*RST', unit.sent)

    def test_a_big_nab_that_passes_qualifies_every_command_in_it(self):
        unit = StackingUnit()
        gui = frames(('get', 'Get_Volt'), ('nab', 'All'))
        cert = run(unit, gui=gui, api=stack_api(), roles=())
        self.assertEqual(named(cert, 'All')['verdict'], 'pass')
        self.assertEqual(named(cert, 'Get_Volt')['verdict'], 'pass')
        self.assertEqual(named(cert, 'Get_Volt')['answer'], '1.0')
        self.assertIn('qualified by All', named(cert, 'Get_Volt')['what'])
        self.assertNotIn('VOLT?', unit.sent, 'what the stack proved is not asked again')
        self.assertEqual([c['command'] for c in named(cert, 'All')['covers']], ['Get_Outp', 'Get_Volt'],
                         'a command the GUI does not name is qualified as well')

    def test_a_nab_that_fails_qualifies_nothing_and_its_commands_are_asked_alone(self):
        unit = StackingUnit()
        gui = frames(('get', 'Get_Volt'), ('nab', 'All'))
        cert = run(unit, gui=gui, api=stack_api('VOLT?;:NOPE?'), roles=())
        self.assertNotEqual(named(cert, 'All')['verdict'], 'pass')
        self.assertNotIn('covers', named(cert, 'All'))
        self.assertIn('VOLT?', unit.sent)
        self.assertEqual(named(cert, 'Get_Volt')['verdict'], 'pass')

    def test_an_answer_the_sdk_would_refuse_is_not_qualified(self):
        api = stack_api()
        api['endpoints']['get']['Get_Volt']['returns'] = {'type': 'BOOL'}
        unit = StackingUnit()
        cert = run(unit, gui=frames(('get', 'Get_Volt'), ('nab', 'All')), api=api, roles=())
        self.assertIn('VOLT?', unit.sent, 'so it is asked alone')

    def test_a_relative_question_is_not_guessed_at(self):
        self.assertEqual(sorted(gc.stack_answers('MEAS:VOLT?;CURR?', '1;2')), [gc.query_key('MEAS:VOLT?')])
        self.assertEqual(gc.stack_answers('VOLT?;:CURR?', '1'), {}, 'answers that do not line up prove nothing')
        self.assertEqual(sorted(gc.stack_answers(':MEAS:SOUR CHAN1;:MEAS:VPP?', '5')), [gc.query_key('MEAS:VPP?')])

    def test_reads_only_the_commands_the_gui_drives(self):
        self.assertEqual(gc.gui_commands(GUI), [('do', 'Reset_Device'), ('get', 'Get_Volt'), ('set', 'Set_Func'),
                                                ('set', 'Set_Outp'), ('set', 'Set_Volt')])

    def test_a_good_unit_is_partial_only_because_output_on_is_withheld(self):
        unit = FakeUnit()
        cert = run(unit)
        self.assertEqual(named(cert, 'Set_Outp')['verdict'], 'withheld')
        self.assertEqual(cert['verdict'], 'partial', [(t['name'], t['verdict'], t.get('why')) for t in cert['tests']])
        self.assertNotIn('OUTP 1', unit.sent)
        self.assertNotIn('OUTP ON', unit.sent)

    def test_with_outputs_allowed_every_command_passes(self):
        cert = run(FakeUnit(), allow_outputs=True)
        self.assertEqual(cert['verdict'], 'certified', [(t['name'], t['verdict'], t.get('why')) for t in cert['tests']])

    def test_mins_and_maxes_are_the_units_own_set_and_read_back(self):
        unit = FakeUnit()
        cert = run(unit, allow_outputs=True)
        t = named(cert, 'Set_Volt')
        self.assertEqual((t['range'], t['range_from']), ([0.0, 20.0], 'unit'))
        self.assertIn('VOLT 0.0', unit.sent)
        self.assertIn('VOLT 20.0', unit.sent)

    def test_a_common_command_is_never_asked_min_or_max(self):
        unit = FakeUnit(limits={'VOLT': (0.0, 20.0)})
        unit.state['*ESE'] = '+0'
        api = {**API, 'endpoints': {**API['endpoints'], 'set': {
            'Set_Ese': {'scpi': '*ESE <value>', 'arg': {'kind': 'integer', 'min': 0, 'max': 255}}}}}
        cert = run(unit, gui=frames(('set', 'Set_Ese')), api=api)
        t = named(cert, 'Set_Ese')
        self.assertFalse([c for c in unit.sent if c.upper().startswith('*ESE? M')], unit.sent)
        self.assertEqual((t['range'], t['range_from']), ([0.0, 255.0], 'sdk'))

    def test_a_refused_min_is_not_followed_by_a_max(self):
        unit = FakeUnit(limits={'BEEP': (0, 1)})          # VOLT? MIN is refused
        cert = run(unit, gui=frames(('set', 'Set_Volt')))
        self.assertIn('VOLT? MIN', unit.sent)
        self.assertNotIn('VOLT? MAX', unit.sent)
        self.assertEqual(named(cert, 'Set_Volt')['range_from'], 'sdk')

    def test_every_value_is_put_back(self):
        unit = FakeUnit()
        unit.state['VOLT'] = '3.3'
        run(unit, allow_outputs=True)
        self.assertEqual((unit.state['VOLT'], unit.state['FUNC'], unit.state['OUTP']), ('3.3', 'VOLT', '0'))

    def test_an_sdk_range_the_metal_cannot_reach_fails(self):
        cert = run(FakeUnit(limits={'VOLT': (0.0, 10.0)}), allow_outputs=True)
        t = named(cert, 'Set_Volt')
        self.assertEqual(t['verdict'], 'fail')
        self.assertIn('SDK says it goes up to 20', t['why'])
        self.assertEqual(cert['verdict'], 'failed')

    def test_error_clearing_is_tested_and_a_cls_that_does_not_clear_fails(self):
        self.assertEqual(named(run(FakeUnit(), allow_outputs=True), 'Error clearing')['verdict'], 'pass')
        t = named(run(FakeUnit(reject_cls=True), allow_outputs=True), 'Error clearing')
        self.assertEqual(t['verdict'], 'fail')
        self.assertIn('*CLS did not clear', t['why'])

    def test_a_gui_command_the_sdk_does_not_have_fails(self):
        cert = run(FakeUnit(), gui=GUI + frames(('nab', 'Get_Meas_Pow')), allow_outputs=True)
        t = named(cert, 'Get_Meas_Pow')
        self.assertEqual(t['verdict'], 'fail')
        self.assertIn('SDK has no such command', t['why'])

    def test_a_reply_that_is_not_what_the_sdk_says_fails(self):
        api = json.loads(json.dumps(API))
        api['endpoints']['get']['Get_Volt']['returns'] = {'count': 1, 'type': 'NR1'}
        t = named(run(FakeUnit(), api=api, allow_outputs=True), 'Get_Volt')
        self.assertEqual(t['verdict'], 'fail')
        self.assertIn('SDK says NR1', t['why'])

    def test_calibration_is_never_run(self):
        unit = FakeUnit()
        cert = run(unit, gui=GUI + frames(('do', 'Calibrate')), allow_outputs=True)
        self.assertEqual(named(cert, 'Calibrate')['verdict'], 'withheld')
        self.assertNotIn(':CAL:ALL', unit.sent)

    def test_only_never_sent_commands_left_is_a_full_pass_and_valid(self):
        # owner 2026-11-11: "34 out of 34 is a full pass, not a partial pass"
        cert = run(FakeUnit(), gui=GUI + frames(('do', 'Calibrate')), allow_outputs=True)
        self.assertEqual(named(cert, 'Calibrate')['verdict'], 'withheld')
        self.assertEqual(cert['verdict'], 'certified', [(t['name'], t['verdict'], t.get('why')) for t in cert['tests']])
        self.assertIn('qualified', gc.UNLOCK)
        self.assertEqual(gc.TONE['qualified'], 'ok')

    def test_an_output_left_off_is_still_only_partial_beside_never_sent_commands(self):
        cert = run(FakeUnit(), gui=GUI + frames(('do', 'Calibrate')))
        self.assertEqual(cert['verdict'], 'partial')

    def test_only_status_trigger_and_reset_actions_are_ever_run(self):
        unit = FakeUnit()
        gui = GUI + frames(('do', 'Sanitize'), ('do', 'Lan_Restart'), ('do', 'Beep'), ('set', 'Set_Lan_Ip'))
        cert = run(unit, gui=gui, allow_outputs=True)
        for name in ('Sanitize', 'Lan_Restart', 'Beep', 'Set_Lan_Ip'):
            self.assertEqual(named(cert, name)['verdict'], 'withheld', name)
        self.assertFalse([c for c in unit.sent if 'SEC' in c.upper() or 'LAN' in c.upper() or 'BEEP' == c.upper().lstrip(':')[:4] and 'SYST' in c.upper()],
                         'none of them was sent')
        self.assertIn('*RST', unit.sent)

    def test_a_stacked_answer_counts_its_semicolons(self):
        self.assertEqual(gc.matches_returns('SIN;+1.0E+03;+1.0E-01;+0.0E+00;1', {'count': 5, 'type': 'NR3'})[0], True)

    def test_a_stacked_answer_is_one_value_per_semicolon_whatever_it_holds(self):
        # 33210A GRAB part 3: `:PULS:PER?;*IDN?` was counted 5 — the identity's commas
        self.assertTrue(gc.matches_returns('+1.0E-03;Agilent Technologies,33210A,MY48000299,1.04-1.02-22-2',
                                           {'count': 2})[0])
        # a quoted APPL? and a MEM:STAT:CAT? list are one value each
        self.assertTrue(gc.matches_returns('+0;"RAMP +1.0E+03,+1.0E-02,+0.0E+00";"AUTO_RECALL","STATE_1";+5',
                                           {'count': 4})[0])
        self.assertFalse(gc.matches_returns('+0;+1', {'count': 3})[0])

    def test_a_single_answer_counts_commas_outside_quotes(self):
        self.assertTrue(gc.matches_returns('+1.0,+2.0,+3.0', {'count': 3, 'type': 'NR3'})[0])
        self.assertTrue(gc.matches_returns('"a,b",+2', {'count': 2})[0])

    def test_the_wrong_unit_fails_identity(self):
        t = named(run(FakeUnit(serial='OTHER'), allow_outputs=True), 'Identity')
        self.assertEqual(t['verdict'], 'fail')

    def test_a_role_no_passing_command_backs_fails(self):
        gui = frames(('set', 'Set_Func'))
        cert = run(FakeUnit(), gui=gui, roles=('metering',))
        self.assertEqual(named(cert, 'SDK roles')['verdict'], 'fail')

    def test_the_hour_is_waited_out_never_a_failure(self):
        unit = FakeUnit()
        real = unit.ask
        held = {'n': 0}

        def ask(command, timeout=None):
            if command == 'VOLT? MAX' and held['n'] < 3:       # the bench shuts down mid-run
                held['n'] += 1
                return {'command': command, 'error': 'held: the hour — every instrument is shut down'}
            return real(command)
        unit.ask = ask
        cert = run(unit, allow_outputs=True)
        self.assertEqual(held['n'], 3)
        self.assertEqual(named(cert, 'Set_Volt')['verdict'], 'pass')
        self.assertEqual(cert['verdict'], 'certified')

    def test_a_lost_answer_is_asked_once_more(self):
        unit = FakeUnit()
        real, lost = unit.ask, {'n': 0}

        def ask(command, timeout=None):
            if command == 'VOLT?' and not lost['n']:
                lost['n'] = 1
                return {'command': command, 'error': 'no reply within 40 s'}
            return real(command)
        unit.ask = ask
        self.assertEqual(named(run(unit, allow_outputs=True), 'Get_Volt')['verdict'], 'pass')

    def test_withheld_is_not_a_failure_and_is_out_of_the_score(self):
        cert = {'gui_commands': ['get:A', 'do:Cal', 'set:Out', 'get:Opt'], 'tests': [
            {'name': 'A', 'command': 'A', 'verb': 'get', 'verdict': 'pass'},
            {'name': 'Cal', 'command': 'Cal', 'verb': 'do', 'verdict': 'withheld', 'why': 'never run by a certificate'},
            {'name': 'Out', 'command': 'Out', 'verb': 'set', 'verdict': 'withheld', 'why': 'ON withheld: it would energise the output'},
            {'name': 'Opt', 'command': 'Opt', 'verb': 'get', 'verdict': 'absent', 'why': '-241'}]}
        points = gc.score(cert)
        self.assertEqual((points['passed'], points['total'], points['settled']), (1, 2, 2))

    def test_a_setting_that_passed_proves_a_source_and_a_status_register_does_not(self):
        run_ = gc.Run.__new__(gc.Run)
        run_.cert, run_.roles = {}, ['source', 'metering']
        run_.step_done = lambda: None
        run_.progress = {'done': 0, 'total': 0, 'now': ''}
        run_.link = None
        run_.tests = [
            {'name': 'Stat', 'command': 'Stat', 'verb': 'get', 'scpi': 'STAT:OPER?', 'numeric': True, 'verdict': 'pass', 'steps': []},
            {'name': 'Cal', 'command': 'Cal', 'verb': 'get', 'scpi': 'CALibrate:STATe?', 'numeric': True, 'verdict': 'pass', 'steps': []},
            {'name': 'Stat_Set', 'command': 'Stat_Set', 'verb': 'set', 'scpi': 'STAT:OPER:ENAB <v>', 'verdict': 'pass', 'steps': []}]
        run_.t_roles()
        self.assertIn('NOT backed', run_.tests[-1]['roles']['source'])
        self.assertIn('NOT backed', run_.tests[-1]['roles']['metering'])
        run_.tests = run_.tests[:3] + [
            {'name': 'Set_Levels', 'command': 'Set_Levels', 'verb': 'rig', 'scpi': 'VOLT <v>;:CURR <c>', 'verdict': 'pass', 'steps': []},
            {'name': 'module_settings', 'command': 'module_settings', 'verb': 'nab', 'scpi': 'VOLT?;:MEAS:VOLT?', 'verdict': 'pass', 'steps': []}]
        run_.t_roles()
        self.assertEqual(run_.tests[-1]['verdict'], 'pass')
        self.assertIn('Set_Levels', run_.tests[-1]['roles']['source'])
        self.assertIn('module_settings', run_.tests[-1]['roles']['metering'])

    def test_common_commands_do_not_prove_a_role(self):
        api = json.loads(json.dumps(API))
        api['endpoints']['get']['Get_Opc'] = {'scpi': '*OPC?', 'returns': {'type': 'NR1'}}
        cert = run(FakeUnit(), gui=frames(('get', 'Get_Opc')), api=api, roles=('metering',))
        self.assertEqual(named(cert, 'SDK roles')['verdict'], 'fail')

    def test_enum_readback_in_short_form_matches(self):
        self.assertTrue(gc.same_value('VOLTage:AC', '"VOLT:AC"', 'enum'))
        self.assertTrue(gc.same_value('ON', '1', 'bool'))
        self.assertFalse(gc.same_value('RESistance', '"VOLT"', 'enum'))
        self.assertTrue(gc.same_value('20.0', '+2.00000000E+01', 'numeric'))

    def test_an_error_queue_answer_parses_as_error(self):
        self.assertTrue(gc.matches_returns('+0,"No error"', {'count': 1, 'type': 'ERROR'})[0])
        self.assertTrue(gc.matches_returns('-221,"Settings conflict; amplitude changed due to offset"',
                                           {'count': 1, 'type': 'ERROR'})[0])
        self.assertFalse(gc.matches_returns('1.5', {'count': 1, 'type': 'ERROR'})[0])

    def test_a_coupled_setting_moved_at_the_units_own_limit_is_a_note_and_put_back(self):
        class Coupled(FakeUnit):
            """OFFS at its limit takes VOLT down, as the 33220A's offset does its amplitude."""
            def one(self, c):
                head, _, value = c.partition(' ')
                if head.upper() == 'OFFS' and value and abs(float(value)) >= 4.995:
                    self.state['VOLT'] = '0.01'
                    self.errors.append('-221,"Settings conflict; amplitude changed due to offset"')
                return super().one(c)
        unit = Coupled(limits={'VOLT': (0.0, 20.0), 'OFFS': (-4.995, 4.995)})
        unit.state['OFFS'] = '0.0'
        api = json.loads(json.dumps(API))
        api['endpoints']['set']['Set_Offs'] = {'scpi': 'OFFS <value>', 'arg': {'kind': 'numeric', 'limits': 'query'}}
        cert = run(unit, gui=GUI + frames(('set', 'Set_Offs')), api=api, allow_outputs=True)
        t = named(cert, 'Set_Offs')
        self.assertEqual(t['verdict'], 'pass', t.get('why'))
        self.assertTrue(any('-221' in n for n in t['notes']))
        self.assertEqual(unit.state['VOLT'], '1.0', 'the amplitude it moved is put back')

    def test_a_coupled_error_when_the_readback_disagrees_still_fails(self):
        class Wrong(FakeUnit):
            def one(self, c):
                if c.upper() == 'VOLT 20.0':
                    self.errors.append('-221,"Settings conflict"')
                    self.state['VOLT'] = '10.0'
                    return None
                return super().one(c)
        self.assertEqual(named(run(Wrong(), allow_outputs=True), 'Set_Volt')['verdict'], 'fail')

    def test_a_trigger_with_nothing_armed_is_understood_not_failed(self):
        class Idle(FakeUnit):
            def one(self, c):
                if c.upper() == '*TRG':
                    self.errors.append('-211,"Trigger ignored"')
                    return None
                return super().one(c)
        api = json.loads(json.dumps(API))
        api['endpoints']['do']['Trigger_Immediate'] = {'scpi': '*TRG'}
        cert = run(Idle(), gui=GUI + frames(('do', 'Trigger_Immediate')), api=api, allow_outputs=True)
        t = named(cert, 'Trigger_Immediate')
        self.assertEqual(t['verdict'], 'pass', t.get('why'))
        self.assertIn('-211', t['notes'][0])
        self.assertEqual(cert['verdict'], 'certified')

    def test_the_page_renders(self):
        page = gc.render_html(run(FakeUnit(), allow_outputs=True))
        self.assertIn('CERTIFIED', page)
        self.assertIn('VOLT 20.0', page)


class FakePanels:
    def __init__(self):
        self.device = dict(DEVICE)
        self.gui = GUI

    def console(self, key):
        return (self.device, self.gui) if key == 'M1_MY123' else None


class StackedRigTest(unittest.TestCase):
    API = {'endpoints': {'rig': {
        'Setup': {'scpi': 'VOLT <volts>;BEEP <beep>', 'args': ['volts', 'beep'],
                  'arg': {'kind': 'multi', 'parameters': {'volts': {'kind': 'numeric'}, 'beep': {'kind': 'bool'}}}},
        'Apply': {'scpi': 'APPL:SIN <f>, <a>', 'args': ['f', 'a'], 'arg': {'kind': 'multi'}},
        'Bad': {'scpi': 'NOPE <x>;VOLT <volts>', 'args': ['x', 'volts'], 'arg': {'kind': 'multi'}}}}}

    def verdict(self, command):
        unit = FakeUnit()
        unit.limits = {}
        cert = run(unit, gui=frames(('rig', command)), api=self.API, roles=(), allow_outputs=False)
        return named(cert, command), unit

    def test_a_rig_of_settings_writes_their_own_values_back(self):
        t, unit = self.verdict('Setup')
        self.assertEqual(t['verdict'], 'pass', t.get('why'))
        self.assertEqual(unit.state['VOLT'], '1.0')
        self.assertTrue(any(s == 'VOLT 1.0;BEEP 1' for s in unit.sent), unit.sent)

    def test_an_apply_is_not_sent(self):
        t, unit = self.verdict('Apply')
        self.assertEqual(t['verdict'], 'not exercised')
        self.assertFalse(any(s.startswith('APPL') and not s.endswith('?') for s in unit.sent), 'it switches the output on')

    def test_a_setting_that_cannot_be_read_writes_nothing(self):
        t, unit = self.verdict('Bad')
        self.assertEqual(t['verdict'], 'not exercised')
        self.assertIn('cannot be read', t['why'])
        self.assertFalse(any(s.startswith('NOPE ') or s.startswith('VOLT ') for s in unit.sent), unit.sent)


class BookTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        lib = os.path.join(self.dir.name, 'lib')
        os.makedirs(os.path.join(lib, 'INSTRUMENT.DMM', 'M1'))
        with open(os.path.join(lib, 'INSTRUMENT.DMM', 'M1', 'M1.api.json'), 'w') as fh:
            json.dump(API, fh)
        with open(os.path.join(lib, 'INSTRUMENT.DMM', 'thing.json'), 'w') as fh:
            json.dump({'roles': ['metering']}, fh)
        self.panels = FakePanels()
        self.unit = FakeUnit()
        self.book = gc.Book(database=os.path.join(self.dir.name, 'c.sqlite'), panels=self.panels, library=lib,
                            link_factory=lambda topic: self.unit).open()

    def tearDown(self):
        self.dir.cleanup()

    def certify(self, **kw):
        _status, err = self.book.start('M1_MY123', **kw)
        self.assertIsNone(err)
        while 'M1_MY123' in self.book.runs:
            pass

    def test_locked_until_certified_then_unlocked_until_the_gui_changes(self):
        self.assertEqual(self.book.status('M1_MY123')['why'], 'never certified')
        self.certify(allow_outputs=True)
        self.assertTrue(self.book.status('M1_MY123')['valid'])
        self.panels.gui = GUI + frames(('get', 'Read_IDN'))
        self.assertEqual(self.book.status('M1_MY123')['why'], 'the GUI changed since it was certified')

    def test_every_panel_command_certified_by_its_own_try_unlocks_the_panel(self):
        # ROAD-3608 (owner: always do both): the per-command rule, and the status names the rule
        sdk = gc.sdk_hash_of(self.book.library, DEVICE)
        self.assertTrue(sdk)
        commands = sorted({c for _v, c in gc.gui_commands(GUI)})
        now = time.time()
        for c in commands[:-1]:
            self.book.save_try({'finished': now, 'serial': 'MY123', 'model': 'M1', 'verb': 'get', 'command': c,
                                'verdict': 'pass', 'sdk_hash': sdk})
        s = self.book.status('M1_MY123')
        self.assertFalse(s['valid'])
        self.assertEqual(s['why'], 'never certified')
        self.assertIn(f'1 of {len(commands)}', s['tries_why'])
        self.assertIn(f'never tried: {commands[-1]}', s['tries_why'])
        # a try kept before the SDK was recorded does not count
        self.book.save_try({'finished': now, 'serial': 'MY123', 'model': 'M1', 'verb': 'get',
                            'command': commands[-1], 'verdict': 'pass'})
        self.assertIn('tried before the SDK was kept', self.book.status('M1_MY123')['tries_why'])
        self.book.save_try({'finished': now + 1, 'serial': 'MY123', 'model': 'M1', 'verb': 'get',
                            'command': commands[-1], 'verdict': 'pass', 'sdk_hash': sdk})
        s = self.book.status('M1_MY123')
        self.assertTrue(s['valid'], s)
        self.assertEqual((s['unlocked_by'], s['certificate_why']), ('command tries', 'never certified'))
        # another SDK, a failing latest try, or age each lock it again
        self.book.save_try({'finished': now + 2, 'serial': 'MY123', 'model': 'M1', 'verb': 'get',
                            'command': commands[0], 'verdict': 'pass', 'sdk_hash': 'other'})
        self.assertIn('tried with another SDK', self.book.status('M1_MY123')['tries_why'])
        self.book.save_try({'finished': now + 3, 'serial': 'MY123', 'model': 'M1', 'verb': 'get',
                            'command': commands[0], 'verdict': 'fail', 'sdk_hash': sdk})
        self.assertIn('last try fail', self.book.status('M1_MY123')['tries_why'])
        self.book.save_try({'finished': now + 4, 'serial': 'MY123', 'model': 'M1', 'verb': 'get',
                            'command': commands[0], 'verdict': 'pass', 'sdk_hash': sdk})
        self.assertTrue(self.book.status('M1_MY123')['valid'])
        self.book.clock = lambda: now + (gc.VALID_DAYS + 1) * 86400
        self.assertIn('older than', self.book.status('M1_MY123')['tries_why'])

    def test_the_status_names_the_certificate_when_it_unlocks(self):
        self.certify(allow_outputs=True)
        s = self.book.status('M1_MY123')
        self.assertEqual((s['valid'], s['unlocked_by']), (True, 'certificate'))
        self.assertIn('whole-GUI certificate', s['rule'])

    def test_the_test_gui_opens_before_any_certificate_and_proves_nothing(self):
        self.assertIsNone(self.book.latest('M1_MY123'))
        self.assertIsNone(self.book.untested('nobody'))
        cert = self.book.untested('M1_MY123')
        self.assertEqual(len(cert['tests']), len(gc.gui_commands(GUI)))
        page = gc.render_html(cert)
        self.assertIn('>Test this GUI</button>', page)
        self.assertIn('NOT TESTED', page)
        self.assertIn('id=again hidden', page, 'nothing to try again yet')
        self.assertNotIn('class=pick', page)
        self.assertIsNone(self.book.latest('M1_MY123'), 'drawing it stores nothing')
        self.assertEqual(self.book.status('M1_MY123')['why'], 'never certified')
        self.certify(allow_outputs=True)
        self.assertIn('Test the whole GUI again', gc.render_html(self.book.latest('M1_MY123')))

    def stopped_run(self, reach):
        """A run that went silent `reach` commands in, saved as the book saves one."""
        cert = self.book.untested('M1_MY123')
        tests = [dict(t, verdict='pass') for t in cert['tests'][:reach]]
        tests[-1].update(verdict='timeout', why='no reply to X? within 15 s — hung')
        self.certify(allow_outputs=True)
        real = self.book.latest('M1_MY123')
        real.update(verdict='aborted', tests=tests, counts=None,
                    aborted='TryTimeout: hung', hung={'test': tests[-1]['name'], 'why': tests[-1]['why']})
        self.book.db.execute('DELETE FROM certificates')
        self.book.save(real)
        return real

    def test_a_stopped_run_says_why_scores_and_lists_what_it_never_reached(self):
        cert = self.stopped_run(2)
        points = gc.score(cert)
        self.assertEqual((points['passed'], points['total']), (1, len(cert['gui_commands'])))
        self.assertEqual(len(points['pending']), len(cert['gui_commands']) - 2)
        page = gc.render_html(dict(cert, scpi_of=self.book.scpi_of('M1_MY123')))
        self.assertIn('Why it stopped', page)
        self.assertIn('no reply to X? within 15 s', page)
        self.assertIn(f"1 / {points['total']}", page)
        for key in points['pending']:
            self.assertIn(f"value='{key}' checked", page, 'ticked to finish')
        self.assertIn('Finish the test', page)

    def test_finishing_a_stopped_run_runs_only_the_rest_and_keeps_the_answers(self):
        cert = self.stopped_run(2)
        rest = gc.score(cert)['pending']
        self.certify(allow_outputs=True, retry=rest[:1])
        partly = self.book.latest('M1_MY123')
        self.assertEqual(partly['verdict'], 'partial', 'still commands left, and one hung')
        self.assertEqual(len(gc.score(partly)['pending']), len(rest) - 1)
        self.assertEqual(gc.score(partly)['by'].get('timeout'), 1, 'what happened is kept')

    def test_certified_lists_only_what_last_passed(self):
        self.assertEqual(self.book.certified('M1_MY123'), [])
        self.assertEqual(self.book.certified('nobody'), [])
        self.certify(allow_outputs=True)
        done = self.book.certified('M1_MY123')
        self.assertIn('Get_Volt', done)
        cert = self.stopped_run(1)
        self.assertNotIn(cert['tests'][0]['command'], self.book.certified('M1_MY123'), 'hung is not certified')

    def test_another_unit_in_the_same_slot_is_locked(self):
        self.certify(allow_outputs=True)
        self.panels.device = dict(DEVICE, serial='SOMEONE-ELSE')
        self.assertFalse(self.book.status('M1_MY123')['valid'])

    def test_a_failed_certificate_stays_locked_and_raises_red_flags(self):
        flagged = []
        self.book.flags = type('F', (), {'flag': lambda _s, *a: flagged.append(a)})()
        self.unit.limits = {'VOLT': (0.0, 5.0)}
        self.certify(allow_outputs=True)
        st = self.book.status('M1_MY123')
        self.assertFalse(st['valid'])
        self.assertEqual(st['verdict'], 'failed')
        self.assertTrue(any('Set_Volt' in a[3]['why'] for a in flagged))

    def test_a_panel_that_is_not_visa_cannot_be_certified(self):
        self.panels.device = {'type': 'Speaker', 'write_topic': 'APK.audio/System/Protocols/chromecast/Device/X/Write'}
        _s, err = self.book.start('M1_MY123')
        self.assertIn('not a VISA instrument', err)

    def test_a_declared_listen_only_unit_needs_no_certificate(self):
        lib = self.book.library
        with open(os.path.join(lib, 'INSTRUMENT.DMM', 'M1', 'M1.gui'), 'w') as fh:
            json.dump({'declared': {'listen_only': True}}, fh)
        st = self.book.status('M1_MY123')
        self.assertTrue(st['valid'])
        self.assertEqual(st['verdict'], 'declared')
        _s, err = self.book.start('M1_MY123')
        self.assertIn('listen-only', err)


class SweepDeadlineTest(BookTest):
    """ROAD-3606: the whole-GUI sweep has the per-command Certify's Deadline."""

    def hang_on(self, hung, forever=False):
        real, seen = self.unit.ask, {'timeouts': [], 'after': []}

        def ask(command, timeout=None):
            seen['timeouts'].append(timeout)
            if seen.get('hung') and not forever:
                seen['after'].append(command)
            if command == hung and (forever or not seen.get('hung')) or (forever and seen.get('hung')):
                seen['hung'] = True
                return {'command': command, 'error': f'no reply within {timeout:g} s'}
            return real(command, timeout)
        self.unit.ask = ask
        return seen

    def test_a_unit_that_stops_answering_aborts_the_run_naming_the_command_and_is_put_back(self):
        self.book.reply_s = 8
        seen = self.hang_on('VOLT? MAX')
        self.certify(allow_outputs=True)
        cert = self.book.latest('M1_MY123')
        self.assertEqual(cert['verdict'], 'aborted')
        self.assertIn('Set_Volt', cert['aborted'])
        self.assertIn('VOLT? MAX', cert['aborted'])
        self.assertEqual(cert['hung']['command'], 'VOLT? MAX')
        self.assertEqual(named(cert, 'Set_Volt')['verdict'], 'timeout')
        # asked ONCE (no re-ask of a silent command), then only the put-back: nothing else tested
        self.assertEqual(self.unit.sent.count('VOLT? MAX'), 0)
        self.assertTrue(seen['after'])
        self.assertTrue(all(c.split(' ')[0].upper() in ('VOLT', ':FUNC', 'OUTP', 'BEEP') for c in seen['after']),
                        seen['after'])
        self.assertNotIn('*RST', seen['after'])
        self.assertEqual(self.unit.state['VOLT'], '1.0')
        self.assertEqual(self.unit.state['OUTP'], '0')
        self.assertEqual(set(seen['timeouts']), {8})
        self.assertFalse(self.book.status('M1_MY123')['valid'])

    def test_a_put_back_to_a_unit_still_hung_stops_and_says_so(self):
        self.hang_on('VOLT? MAX', forever=True)
        self.certify(allow_outputs=True)
        cert = self.book.latest('M1_MY123')
        self.assertEqual(cert['verdict'], 'aborted')
        self.assertIn('VOLT? MAX', cert['aborted'])
        self.assertIn('not finished', cert['put_back'])

    def test_a_slow_command_gets_its_slow_reply_limit(self):
        self.book.reply_s, self.book.slow, self.book.slow_reply_s = 8, ('VOLT?',), 35
        seen = self.hang_on('nothing hangs')
        self.certify(allow_outputs=True)
        self.assertEqual(self.book.latest('M1_MY123')['verdict'], 'certified')
        # the *OPC? after *RST has its own settle limit (ROAD-3741)
        self.assertEqual(set(seen['timeouts']) - {gc.RESET_REPLY_S}, {8, 35})


class SweepHoldTest(unittest.TestCase):
    """Under the sweep's Deadline only the hour is waited out; any other hold is the unit hung."""

    def sweep(self, why, n=3):
        unit, now, held = FakeUnit(), [0.0], {'n': 0}
        real = unit.ask

        def ask(command, timeout=None):
            if command == 'VOLT? MAX' and held['n'] < n:
                held['n'] += 1
                return {'command': command, 'error': why}
            return real(command)
        unit.ask = ask
        link = gc.Deadline(unit, 8, 45, lambda: now[0], per_test=True)
        r = gc.Run('M1_MY123', DEVICE, GUI, API, ['metering', 'source'], link,
                   sleep=lambda s: now.__setitem__(0, now[0] + s), allow_outputs=True)
        return r, held, unit

    def test_the_hour_is_waited_out_past_the_try_budget(self):
        r, held, _u = self.sweep('held: the hour — every instrument is shut down and reconnecting', n=20)
        cert = r.run()                           # 20 × 5 s = 100 s, more than one 45 s try
        self.assertEqual(held['n'], 20)
        self.assertEqual(cert['verdict'], 'certified')

    def test_the_bounce_of_the_hours_reconnect_is_part_of_the_hour(self):
        r, held, unit = self.sweep('held: the hour — every instrument is shut down', n=1)
        real = unit.ask
        bounced = {'n': 0}

        def ask(command, timeout=None):
            if command == 'VOLT? MAX' and held['n'] >= 1 and bounced['n'] < 2:
                bounced['n'] += 1
                return {'command': command, 'error': 'bounced: no connected resource for this device right now'}
            return real(command, timeout)
        r.link.link.ask = ask
        self.assertEqual(r.run()['verdict'], 'certified')
        self.assertEqual(bounced['n'], 2)

    def test_a_resource_held_for_answering_nothing_is_hung_not_waited(self):
        r, held, unit = self.sweep('held: TCPIP::10.0.0.5::gpib0,16::INSTR is not answering anything')
        with self.assertRaises(gc.TryTimeout) as caught:
            r.run()
        self.assertEqual(held['n'], 1)
        self.assertIn('VOLT? MAX', str(caught.exception))
        self.assertEqual(unit.state['VOLT'], '1.0')

    def test_a_bounce_with_no_hour_is_not_waited(self):
        r, held, _u = self.sweep('bounced: no connected resource for this device right now')
        with self.assertRaises(gc.TryTimeout):
            r.run()
        self.assertEqual(held['n'], 1)


class CertifyOneCommandTest(unittest.TestCase):
    """The instrument page's Certify button: one command, one try, again and again."""

    def test_a_set_is_taken_to_the_units_min_and_max_and_put_back_every_try(self):
        unit = FakeUnit()
        for _ in range(3):
            r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
            self.assertEqual(r['verdict'], 'pass', r)
            self.assertEqual(r['test']['range'], [0.0, 20.0])
            self.assertEqual(unit.state['VOLT'], '1.0')

    def test_a_range_the_metal_refuses_fails_with_why(self):
        unit = FakeUnit(limits={'VOLT': (0.0, 5.0)})
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        self.assertEqual(r['verdict'], 'fail')
        self.assertIn('20', r['why'])

    def test_an_earlier_error_left_in_the_queue_is_not_this_tries_fault(self):
        unit = FakeUnit()
        unit.errors.append('-113,"Undefined header"')
        self.assertEqual(gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')['verdict'], 'pass')

    def test_hardware_missing_is_an_option_not_fitted_not_a_failure(self):
        # The 66102A at gpib7,30,1 asked OUTP:REL? (no relay connector), 2026-11-07.
        class NoRelay(FakeUnit):
            def one(self, c):
                if c.upper() == 'VOLT?':
                    return {'error': 'read error 15 — instrument says: -241,"Hardware missing" | -420,"Query UNTERMINATED"'}
                return super().one(c)
        r = gc.certify_command(NoRelay(), DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'absent', r)
        self.assertNotIn('disconnected', r)
        self.assertIn('not fitted', r['why'])
        self.assertIn('-241', r['why'])

    def test_a_real_failure_is_never_softened_to_not_fitted(self):
        run = gc.Run('x', DEVICE, [], API, [], FakeUnit())
        t = run.new_test('Get_Volt', 'get', 'Get_Volt')
        run.fail(t, 'does not parse as NR3')
        run.fail(t, '-241,"Hardware missing"')
        self.assertEqual((t['verdict'], t['why']), ('fail', 'does not parse as NR3'))
        t2 = run.new_test('Get_Volt', 'get', 'Get_Volt')
        run.fail(t2, '-241,"Hardware missing"')
        run.fail(t2, 'error queue: -113,"Undefined header"')
        self.assertEqual((t2['verdict'], t2['why']), ('fail', 'error queue: -113,"Undefined header"'))

    def test_outputs_are_switched_off_for_a_set_and_put_back(self):
        unit = FakeUnit()
        unit.state['OUTP'] = '1'
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertLess(unit.sent.index('OUTP OFF'), unit.sent.index('VOLT 20.0'))
        self.assertEqual(unit.state['OUTP'], '1')

    def test_an_action_off_the_allowlist_is_never_run(self):
        unit = FakeUnit()
        r = gc.certify_command(unit, DEVICE, API, 'do', 'Sanitize')
        self.assertEqual(r['verdict'], 'withheld')
        self.assertNotIn(':SYSTem:SECurity:IMMediate', unit.sent)

    def test_a_silent_unit_times_out_and_still_gets_its_value_put_back(self):
        unit = FakeUnit()
        now = [0.0]
        real = unit.ask

        def slow(command, timeout=None):
            now[0] += 10                         # every ask costs 10 s of the try's clock
            return real(command, timeout)
        unit.ask = slow
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt', clock=lambda: now[0],
                               reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertIn('45 s', r['why'])
        self.assertEqual(unit.state['VOLT'], '1.0')

    def test_a_hung_try_says_disconnected_and_the_put_back_keeps_to_its_budget(self):
        unit = FakeUnit()
        now = [0.0]
        real = unit.ask
        unit.ask = lambda c, timeout=None: (now.__setitem__(0, now[0] + 10), real(c, timeout))[1]
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt', clock=lambda: now[0],
                               reply_s=8, try_s=45, putback_s=10)
        self.assertTrue(r.get('disconnected'))
        self.assertLessEqual(now[0], 45 + 10 + 10)

    def test_a_declared_unit_failing_is_expected_and_never_disconnected(self):
        unit = FakeUnit(limits={'VOLT': (0.0, 5.0)})
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt', declared=True)
        self.assertEqual((r['verdict'], r['failed_as']), ('expected', 'fail'))
        self.assertNotIn('disconnected', r)
        self.assertTrue(gc.is_declared({'status': 'declared'}))
        self.assertTrue(gc.is_declared({'always_on': '1'}))
        self.assertFalse(gc.is_declared({'status': 'identified'}))

    def test_no_reply_at_all_is_hung_and_disconnects(self):
        unit = FakeUnit()
        unit.ask = lambda c, timeout=None: {'command': c, 'error': f'no reply within {timeout:g} s'}
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Read_IDN', reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertTrue(r['disconnected'])
        self.assertIn('hung', r['why'])

    def test_silent_before_the_command_is_not_sent_and_not_its_fault(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'error': f'no reply within {timeout:g} s'}
                                            if c == '*IDN?' else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertTrue(r['not_sent'] and r['disconnected'])
        self.assertIn('before Get_Volt was sent', r['why'])
        self.assertNotIn('VOLT?', unit.sent)

    def test_a_command_that_hangs_once_sent_is_its_own_timeout(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'error': f'no reply within {timeout:g} s'}
                                            if c == 'VOLT?' else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertNotIn('not_sent', r)

    def test_a_self_test_may_take_30_s_and_is_not_hung(self):
        api = {'endpoints': {**API['endpoints'], 'get': {**API['endpoints']['get'],
               'Get_Tst': {'scpi': '*TST?', 'returns': {'type': 'NR1'}}}}}
        unit = FakeUnit()
        unit.state['*TST'] = '+0'
        now, seen = [0.0], []

        def ask(c, timeout=None):
            seen.append((c, timeout))
            if c == '*TST?':
                now[0] += 30                     # the self-test runs 30 s
                return {'command': c, 'raw': '+0'}
            now[0] += 0.1
            if c == '*IDN?':
                return {'command': c, 'raw': 'ACME,M1,MY123,1.2.3'}
            return {'command': c, 'raw': '+0,"No error"'} if 'ERR' in c.upper() else {'command': c, 'raw': '1'}
        unit.ask = ask
        r = gc.certify_command(unit, DEVICE, api, 'get', 'Get_Tst', clock=lambda: now[0], reply_s=8, try_s=45,
                               slow=':DATA?, WAV, *TST'.split(','), slow_reply_s=35, slow_try_s=55)
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertEqual(dict(seen)['*TST?'], 35)
        self.assertLessEqual(dict(seen)[':SYSTem:ERRor?'], 8)

    def test_late_answers_are_flushed_before_a_try_and_noted(self):
        unit = FakeUnit()
        late = ['+0', '1']
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'raw': late.pop(0)} if late and c == '*IDN?'
                                            else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertIn('flushed 2 late answer(s) first: +0, 1', r['test']['notes'][0])

    def test_a_link_never_in_step_is_not_tested_and_disconnects(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: {'command': c, 'raw': '+0'} if c == '*IDN?' else real(c, timeout)
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        self.assertEqual(r['verdict'], 'desync')
        self.assertTrue(r['disconnected'])
        self.assertNotIn('VOLT? MAX', unit.sent)

    def test_each_ask_waits_no_longer_than_the_reply_limit(self):
        seen = []
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: (seen.append(timeout), real(c))[1]
        gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', reply_s=8, try_s=45)
        self.assertTrue(seen and max(seen) <= 8)

    def test_the_tables_own_before_is_made_first_and_put_back(self):
        # 33220A, 2026-11-11: PWM:DEViation:DCYCle's range means something only under FUNCtion PULSe.
        class Unit(FakeUnit):
            def one(self, c):
                if c.upper().startswith('VOLT ') and self.state['FUNC'] != 'RES':
                    self.errors.append('-221,"Settings conflict"')
                    return None
                return super().one(c)
        api = json.loads(json.dumps(API))
        unit = Unit()
        self.assertEqual(gc.certify_command(unit, DEVICE, api, 'set', 'Set_Volt')['verdict'], 'fail')
        api['endpoints']['set']['Set_Volt']['arg']['before'] = [':FUNC RES']
        unit = Unit()
        out = gc.certify_command(unit, DEVICE, api, 'set', 'Set_Volt')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))
        self.assertIn(':FUNC RES', unit.sent)
        self.assertEqual(unit.state['FUNC'], 'VOLT', 'the function is put back after the try')
        # an output can never be a table's "first"
        api['endpoints']['set']['Set_Volt']['arg']['before'] = ['OUTP ON']
        unit = Unit()
        gc.certify_command(unit, DEVICE, api, 'set', 'Set_Volt')
        self.assertNotIn('OUTP ON', unit.sent)

    def test_a_stored_partial_with_only_policy_withheld_reads_back_as_certified(self):
        cert = run(FakeUnit(), gui=GUI + frames(('do', 'Calibrate')), allow_outputs=True)
        cert['verdict'] = 'partial'                      # what an older rule stored
        self.assertEqual(gc.rejudged(cert)['verdict'], 'certified')
        self.assertEqual(cert['verdict_was'], 'partial')
        off = run(FakeUnit(), gui=GUI + frames(('do', 'Calibrate')), allow_outputs=False)
        self.assertEqual(gc.judge(off), 'partial', 'an output left off can still be proven: still partial')

    def test_a_command_withheld_by_policy_does_not_keep_the_tries_rule_from_unlocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            unit = FakeUnit()
            frames_ = GUI + frames(('do', 'Calibrate'))
            sdk = 'sdkX'
            for v, c in gc.gui_commands(frames_):
                r = gc.certify_command(unit, DEVICE, API, v, c, allow_outputs=True)
                r['sdk_hash'] = sdk
                book.save_try(r)
            self.assertEqual(book.record('MY123')['Calibrate']['last'], 'withheld')
            self.assertIsNone(book.tries_why(DEVICE, frames_, sdk))

    def test_every_try_is_kept_on_the_units_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            unit = FakeUnit()
            for _ in range(2):
                book.save_try(gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt'))
            unit.limits = {'VOLT': (0.0, 5.0)}
            book.save_try(gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt'))
            self.assertEqual(book.tries('MY123', 'Set_Volt'), {'pass': 2, 'fail': 1})
            rec = book.record('MY123')['Set_Volt']
            self.assertEqual((rec['last'], rec['counts']), ('fail', {'pass': 2, 'fail': 1}))

    def test_clear_failures_sets_them_aside_and_keeps_them(self):
        # owner 2026-11-11: CLEAR FAILURES on the instrument page — a command that only ever
        # failed reads never certified again; one that passed before its failures reads the pass
        with tempfile.TemporaryDirectory() as tmp:
            now = [10.0]
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite'), clock=lambda: now[0]).open()
            row = {'verb': 'set', 'serial': 'MY123', 'model': '4263A', 'resource': 'R'}
            book.save_try({**row, 'finished': 1.0, 'command': 'Set_Curr', 'verdict': 'fail'})
            book.save_try({**row, 'finished': 2.0, 'command': 'Set_Curr', 'verdict': 'timeout'})
            book.save_try({**row, 'finished': 3.0, 'command': 'Get_Read', 'verdict': 'pass'})
            book.save_try({**row, 'finished': 4.0, 'command': 'Get_Read', 'verdict': 'fail'})
            book.save_try({**row, 'finished': 5.0, 'command': 'Set_Lim', 'verdict': 'withheld'})
            self.assertEqual(book.clear_failures('MY123', '4263A', 'R'), 3)
            rec = book.record('MY123', '4263A', 'R')
            self.assertNotIn('Set_Curr', rec)
            self.assertEqual((rec['Get_Read']['last'], rec['Get_Read']['counts']), ('pass', {'pass': 1}))
            self.assertEqual(rec['Set_Lim']['last'], 'withheld')
            self.assertEqual(book.tries('MY123', 'Get_Read'), {'pass': 1})
            book.save_try({**row, 'finished': 11.0, 'command': 'Set_Curr', 'verdict': 'fail'})
            self.assertEqual(book.record('MY123', '4263A', 'R')['Set_Curr']['counts'], {'fail': 1})
            with book.lock:
                kept = book.db.execute('SELECT COUNT(*) FROM command_tries').fetchone()[0]
            self.assertEqual(kept, 6)                                   # nothing deleted

    def test_serial_0_is_no_identity_the_units_are_kept_apart(self):
        # 2026-11-07: a 66104A, a 66102A and two 34401As all answer serial 0, and the
        # 66104A's *ESR? showed "2 fail, 3 pass" — the 34401A's fails among them
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            row = {'finished': 1.0, 'verb': 'get', 'command': 'Get_Esr', 'serial': '0'}
            book.save_try({**row, 'model': '34401A', 'resource': 'ASRL/dev/ttyUSB1::INSTR', 'verdict': 'fail'})
            book.save_try({**row, 'model': '66102A', 'resource': 'TCPIP::h::gpib7,30,1::INSTR', 'verdict': 'pass'})
            book.save_try({**row, 'model': '66104A', 'resource': 'TCPIP::h::gpib7,30,5::INSTR', 'verdict': 'pass'})
            self.assertEqual(book.tries('0', 'Get_Esr', '66104A', 'TCPIP::h::gpib7,30,5::INSTR'), {'pass': 1})
            rec = book.record('0', '34401A', 'ASRL/dev/ttyUSB1::INSTR')
            self.assertEqual(rec['Get_Esr']['counts'], {'fail': 1})
            self.assertEqual(book.tries('MY123', 'Get_Esr'), {})       # a real serial is still the key

    def test_the_same_model_shares_what_this_unit_never_tried(self):
        # owner 2026-11-07: the two 66104As on the 66000A mainframe — what one is certified
        # on, the other shows as certified; another model's results never cross over
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            row = {'verb': 'get', 'serial': '0', 'model': '66104A'}
            four, five = 'TCPIP::h::gpib7,30,4::INSTR', 'TCPIP::h::gpib7,30,5::INSTR'
            book.save_try({**row, 'finished': 1.0, 'command': 'Get_Volt', 'resource': four, 'verdict': 'fail'})
            book.save_try({**row, 'finished': 2.0, 'command': 'Get_Volt', 'resource': four, 'verdict': 'pass'})
            book.save_try({**row, 'finished': 3.0, 'command': 'Get_Esr', 'resource': four, 'verdict': 'pass'})
            book.save_try({**row, 'finished': 4.0, 'command': 'Get_Esr', 'resource': five, 'verdict': 'fail'})
            book.save_try({**row, 'finished': 5.0, 'command': 'Get_Curr', 'model': '66102A',
                           'resource': 'TCPIP::h::gpib7,30,1::INSTR', 'verdict': 'pass'})
            rec = book.record('0', '66104A', five)
            self.assertEqual((rec['Get_Volt']['last'], rec['Get_Volt']['counts']), ('pass', {'fail': 1, 'pass': 1}))
            self.assertEqual(rec['Get_Volt']['inherited'], {'serial': '0', 'resource': four})
            self.assertEqual(rec['Get_Esr']['last'], 'fail')              # its own try wins
            self.assertNotIn('inherited', rec['Get_Esr'])
            self.assertNotIn('Get_Curr', rec)                             # another model's never crosses
            self.assertEqual(book.tries('0', 'Get_Volt', '66104A', five), {})   # its own tally stays its own

    def test_serial_0_needs_the_model_to_be_in_step(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'raw': 'HEWLETT-PACKARD,66102A,0,A.00.07'}
                                            if c == '*IDN?' else real(c, timeout))
        r = gc.certify_command(unit, {**DEVICE, 'serial': '0', 'model': '66104A'}, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'desync')
        r = gc.certify_command(unit, {**DEVICE, 'serial': '0', 'model': '66102A'}, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'pass', r)

    def test_the_record_says_whether_the_latest_try_had_outputs_allowed(self):
        # after a reload the page's hover reads this from the book, not from its own tries
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            unit = FakeUnit()
            old = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')   # a try from before ROAD-3607
            book.save_try(old)
            self.assertNotIn('allow_outputs', book.record('MY123')['Get_Volt'])
            for allow in (True, False):
                r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', allow_outputs=allow)
                r['allow_outputs'] = allow                                   # as the page's handler keeps it
                book.save_try(r)
                self.assertIs(book.record('MY123')['Get_Volt']['allow_outputs'], allow)
            old['finished'] += 1000
            book.save_try(old)                                               # latest try says nothing
            self.assertNotIn('allow_outputs', book.record('MY123')['Get_Volt'])


class Modulating(FakeUnit):
    """AM can be switched on only while FUNC is not RES (the 33220A will not modulate NOISE)."""

    def __init__(self, never=False, **kw):
        super().__init__(**kw)
        self.state.update({'FUNC': 'RES', 'AM': '0'})
        self.enums['AM'] = ('0', '1')
        self.never = never

    def one(self, c):
        head, _, value = c.partition(' ')
        if head.upper() == 'AM' and value.upper() in ('ON', '1') and (self.never or self.state['FUNC'] == 'RES'):
            self.errors.append('-221,"Settings conflict; not able to modulate this function"')
            return None
        return super().one(c)


MOD_API = json.loads(json.dumps(API))
MOD_API['endpoints']['set']['Set_Am'] = {'scpi': 'AM <value>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}}
MOD_GUI = frames(('set', 'Set_Func'), ('set', 'Set_Am'), ('set', 'Set_Volt'))


class StateAndHelpTest(unittest.TestCase):
    def test_a_setting_refused_in_this_state_is_found_a_setting_that_lets_it_work(self):
        unit = Modulating()
        cert = run(unit, gui=MOD_GUI, api=MOD_API, roles=())
        t = named(cert, 'Set_Am')
        self.assertEqual(t['verdict'], 'pass', t.get('why'))
        self.assertEqual(t['needs'][0]['setting'], ':FUNC VOLTage')
        self.assertEqual(t['needs'][0]['refused_in'], ':FUNC RES')
        self.assertIn('only once :FUNC VOLTage', t['help'][0])
        self.assertEqual((unit.state['FUNC'], unit.state['AM']), ('RES', '0'))     # every value put back

    def test_refused_in_every_state_fails_with_help(self):
        cert = run(Modulating(never=True), gui=MOD_GUI, api=MOD_API, roles=())
        t = named(cert, 'Set_Am')
        self.assertEqual(t['verdict'], 'fail')
        self.assertIn('-221', t['why'])
        self.assertIn('Edit the test', t['help'][0])
        self.assertIn(':FUNC', t['help'][0])

    def test_a_value_beyond_the_units_range_must_be_refused(self):
        unit = FakeUnit()
        cert = run(unit, gui=MOD_GUI, api=MOD_API, roles=(),
                   edits={'set:Set_Volt': {'min': 2.0, 'max': 25.0, 'values': ['7']}})
        t = named(cert, 'Set_Volt')
        self.assertEqual(t['verdict'], 'pass', t.get('why'))
        self.assertEqual(t['range_tried'], [2.0, 25.0])
        self.assertIn('VOLT 7.0', unit.sent)
        self.assertTrue(any('outside' in n for n in t['notes']))
        self.assertEqual(unit.state['VOLT'], '1.0')

    def test_edits_only_use_the_guis_own_settings(self):
        cmds = gc.gui_commands(MOD_GUI)
        ep = MOD_API['endpoints']
        ok, err = gc.clean_edits({'set:Set_Am': {'before': ':func voltage', 'max': ''}}, cmds, ep)
        self.assertIsNone(err)
        self.assertEqual(ok, {'set:Set_Am': {'before': [':FUNC voltage']}})
        for bad in ({'set:Set_Am': {'before': ':CAL:ALL 1'}}, {'set:Set_Am': {'before': ':FUNC RES;*RST'}},
                    {'set:Set_Am': {'before': 'OUTP ON'}}, {'do:Sanitize': {}},
                    {'set:Set_Volt': {'min': 'a lot'}}, {'set:Set_Volt': {'min': 5, 'max': 1}}):
            self.assertIsNotNone(gc.clean_edits(bad, cmds, ep)[1], bad)

    def test_the_page_offers_try_again_and_edits(self):
        page = gc.render_html(run(Modulating(never=True), gui=MOD_GUI, api=MOD_API, roles=()))
        self.assertIn('id=again', page)
        self.assertIn("value='set:Set_Am' checked", page)
        self.assertIn('Edit this test', page)
        self.assertIn('class=helpbox', page)


class RetryTest(BookTest):
    def test_tried_again_with_edits_and_merged_into_the_certificate(self):
        self.certify(allow_outputs=True)
        first = self.book.latest('M1_MY123')
        self.certify(allow_outputs=True, retry=['set:Set_Volt'], edits={'set:Set_Volt': {'min': 1, 'max': 5}})
        cert = self.book.latest('M1_MY123')
        self.assertEqual(cert['retry']['tests'], ['set:Set_Volt'])
        self.assertEqual(cert['retry']['of'], first['finished'])
        t = named(cert, 'Set_Volt')
        self.assertTrue(t['retried'])
        self.assertEqual(t['range_tried'], [1.0, 5.0])
        self.assertEqual([x['name'] for x in cert['tests']], [x['name'] for x in first['tests']])
        self.assertFalse(named(cert, 'Get_Volt').get('retried'))
        self.assertTrue(self.book.status('M1_MY123')['valid'])

    def test_a_command_the_gui_no_longer_drives_leaves_the_certificate(self):
        # the 4263A, 2026-11-12: Fetch_Existing stayed on as a failure through every retry
        previous = {'tests': [{'name': 'Fetch_Existing', 'verb': 'nab', 'command': 'Fetch_Existing',
                               'verdict': 'fail', 'steps': []},
                              {'name': 'Get_Volt', 'verb': 'get', 'command': 'Get_Volt',
                               'verdict': 'pass', 'steps': []}]}
        cert = gc.Run('M1_MY123', DEVICE, GUI, API, ['metering'], FakeUnit(), sleep=lambda s: None,
                      only=['set:Set_Volt'], previous=previous).run()
        names = [t['name'] for t in cert['tests']]
        self.assertNotIn('Fetch_Existing', names)
        self.assertIn('Get_Volt', names)

    def test_no_retry_without_a_certificate_or_after_the_gui_changed(self):
        _s, err = self.book.start('M1_MY123', retry=['set:Set_Volt'])
        self.assertIn('test the whole GUI', err)
        self.certify(allow_outputs=True)
        self.panels.gui = GUI + frames(('get', 'Read_IDN'))
        _s, err = self.book.start('M1_MY123', retry=['set:Set_Volt'])
        self.assertIn('changed', err)
        _s, err = self.book.start('M1_MY123', edits={'set:Nope': {}})
        self.assertIn('not a command', err)


class TirelessTest(unittest.TestCase):
    """CERTIFY ALL keeps going: a mode found for one command, a few values, the answer
    back, the range kept, and the unit reset as needed (2026-11-06)."""

    def test_one_command_refused_in_this_mode_finds_the_mode_itself(self):
        unit = Modulating()
        r = gc.certify_command(unit, DEVICE, MOD_API, 'set', 'Set_Am')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertTrue(any('FUNC' in n['setting'] for n in r['needs']), r['needs'])
        self.assertEqual(unit.state['FUNC'], 'RES')          # the mode put back after
        self.assertEqual(unit.state['AM'], '0')

    def test_a_set_with_a_value_is_sent_a_few_values_between_its_ends(self):
        unit = FakeUnit()
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        sent = [x['sent'] for x in r['tried']]
        self.assertEqual(sent, ['0.0', '5.0', '10.0', '15.0', '20.0'])
        self.assertTrue(all(x['agreed'] for x in r['tried']))
        self.assertEqual(r['range'], [0.0, 20.0])

    def test_test_points_span_decades_by_ratio(self):
        self.assertEqual(gc.test_points(1e-3, 1e7, n=3), [0.316, 100.0, 3.16e4])
        self.assertEqual(gc.test_points(0, 255, integer=True, n=3), [64, 128, 191])
        self.assertEqual(gc.test_points(5, 5), [])

    def test_a_488_2_register_with_no_range_is_given_the_standards(self):
        unit = FakeUnit()
        unit.state['*SRE'] = '0'
        api = json.loads(json.dumps(API))
        api['endpoints']['set']['Set_Sre'] = {'scpi': '*SRE <value>', 'arg': {'kind': 'integer'}}
        r = gc.certify_command(unit, DEVICE, api, 'set', 'Set_Sre')
        self.assertEqual(r['range_from'], 'ieee 488.2')
        self.assertEqual([x['sent'] for x in r['tried']], ['0', '191', '16', '32', '128'])
        self.assertNotIn('*SRE? MIN', unit.sent)

    def test_a_get_gives_its_answer_back(self):
        r = gc.certify_command(FakeUnit(), DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['answer'], '1.0')

    def test_the_book_keeps_min_max_and_the_answer(self):
        with tempfile.TemporaryDirectory() as d:
            book = gc.Book(database=os.path.join(d, 'c.sqlite')).open()
            unit = FakeUnit()
            book.save_try(gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt'))
            book.save_try(gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt'))
            rec = book.record('MY123')
            self.assertEqual((rec['Set_Volt']['min'], rec['Set_Volt']['max']), (0.0, 20.0))
            self.assertEqual(rec['Set_Volt']['range_from'], 'unit')
            self.assertEqual(rec['Get_Volt']['answer'], '1.0')

    def test_a_try_that_got_no_answer_keeps_the_last_real_one(self):
        # ROAD-3615, the 34401A 2026-11-06: hover read "answered timed out — instrument says: -230"
        with tempfile.TemporaryDirectory() as d:
            book = gc.Book(database=os.path.join(d, 'c.sqlite')).open()
            unit = FakeUnit()
            book.save_try(gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt'))
            real = unit.ask
            unit.ask = lambda c, timeout=None: ({'command': c, 'error': 'timed out — instrument says: -230,"Data stale"'}
                                                if c == 'VOLT?' else real(c, timeout))
            r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
            self.assertEqual(r['verdict'], 'fail')
            self.assertNotIn('answer', r)
            r['finished'] += 1
            book.save_try(r)
            # a try kept before the fix: its error text stored as the answer
            old = dict(r, finished=r['finished'] + 1, answer=r['why'])
            book.save_try(old)
            rec = book.record('MY123')['Get_Volt']
            self.assertEqual((rec['last'], rec['answer']), ('fail', '1.0'))
            # a fail whose reading came back is still what the unit said
            unit.state['VOLT'] = 'abc'
            unit.ask = real
            r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
            r['finished'] += 10
            book.save_try(r)
            self.assertEqual(book.record('MY123')['Get_Volt']['answer'], 'abc')

    def test_a_fetch_with_no_fresh_reading_is_triggered_and_asked_again(self):
        # ROAD-3741, the 4263A 2026-11-12: :FETCh? straight after *TST? said -230 | -420
        unit = FakeUnit()
        real, calls = unit.ask, []
        def ask(c, timeout=None):
            calls.append(c)
            if c == 'VOLT?' and calls.count('VOLT?') == 1:
                return {'command': c, 'error': 'read error 15 — instrument says: -230,"Data corrupt" | -420,"Query UNTERMINATED"'}
            return real(c, timeout)
        unit.ask = ask
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'pass', r.get('why'))
        self.assertEqual(r['answer'], '1.0')
        self.assertIn(':TRIG', calls)                     # :INIT, :TRIG, *OPC? — never *TRG
        self.assertLess(calls.index(':TRIG'), len(calls) - 1 - calls[::-1].index('VOLT?'))
        self.assertTrue(any('-230' in n for n in r['test'].get('notes', [])))

    def test_a_fetch_still_stale_after_a_fresh_reading_fails(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'error': 'timed out — instrument says: -230,"Data stale"'}
                                            if c == 'VOLT?' else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'fail')
        self.assertEqual(unit.sent.count(':TRIG'), 1)

    def test_a_reset_settles_on_opc_before_its_error_queue_is_asked(self):
        unit = FakeUnit()
        r = gc.certify_command(unit, DEVICE, API, 'do', 'Reset_Device')
        self.assertEqual(r['verdict'], 'pass', r.get('why'))
        i = unit.sent.index('*RST')
        self.assertEqual(unit.sent[i + 1], '*OPC?')

    def test_the_shmoo_log_is_saved_as_it_goes_and_kept_whole(self):
        with tempfile.TemporaryDirectory() as d:
            book = gc.Book(database=os.path.join(d, 'c.sqlite')).open()
            run = {'serial': 'MY123', 'model': 'M1', 'started': 1.0, 'entries': [{'command': 'Set_Volt'}]}
            rid = book.save_run(run)
            run['entries'].append({'reset': 1, 'ok': True})
            run.update(finished=2.0, summary='all settled')
            self.assertEqual(book.save_run(run, rid), rid)
            self.assertEqual([r['id'] for r in book.shmoo_runs('MY123')], [rid])
            self.assertEqual(len(book.run_log(rid)['entries']), 2)
            self.assertEqual(book.shmoo_runs('MY123')[0]['summary'], 'all settled')

    def test_recover_resets_clears_and_proves_the_unit_in_step(self):
        unit = FakeUnit()
        unit.state['VOLT'] = '7.0'
        unit.errors.append('-113,"Undefined header"')
        r = gc.recover(unit, DEVICE)
        self.assertTrue(r['ok'], r)
        self.assertEqual(unit.sent[:4], ['*CLS', '*RST', '*OPC?', '*CLS'])
        self.assertEqual(unit.state['VOLT'], '0.0')
        self.assertEqual(unit.errors, [])

    def test_a_gentle_recover_clears_but_never_resets(self):
        unit = FakeUnit()
        unit.state['VOLT'] = '7.0'
        r = gc.recover(unit, DEVICE, gentle=True)
        self.assertTrue(r['ok'], r)
        self.assertNotIn('*RST', unit.sent)
        self.assertEqual(unit.state['VOLT'], '7.0')

    def test_recover_says_so_when_the_unit_answers_as_someone_else(self):
        r = gc.recover(FakeUnit(serial='OTHER'), DEVICE)
        self.assertFalse(r['ok'])
        self.assertIn('MY123', r['why'])

    def test_recover_never_sends_a_step_off_the_allowlist(self):
        old = gc.RECOVER_SEQUENCE
        gc.RECOVER_SEQUENCE = ('*CLS', ':SYSTem:SECurity:IMMediate', '*RST')
        try:
            unit = FakeUnit()
            gc.recover(unit, DEVICE)
            self.assertNotIn(':SYSTem:SECurity:IMMediate', unit.sent)
        finally:
            gc.RECOVER_SEQUENCE = old


class StringSettingTest(unittest.TestCase):
    """DISP:TEXT on the 33210A, 2026-11-06: the old text "" was written back as `DISP:TEXT `,
    the agent trimmed it and answered `DISP:TEXT`, and the try waited 15 s for a reply it
    already had — hung, disconnected."""

    class Unit(FakeUnit):
        def __init__(self):
            super().__init__()
            self.state['DISP:TEXT'] = '""'

        def ask(self, command, timeout=None):
            command = command.strip()                 # what the VISA agent does (router.rs)
            head, _, value = command.partition(' ')
            if head.upper() == 'DISP:TEXT' and not value:
                self.sent.append(command)
                self.errors.append('-109,"Missing parameter"')
                return {'command': command, 'done': True, 'elapsed_ms': 3}
            return super().ask(command, timeout)

    API = {**API, 'endpoints': {**API['endpoints'], 'set': {
        **API['endpoints']['set'], 'Set_Display_Text': {'scpi': 'DISP:TEXT <value>', 'arg': {'kind': 'string'}}}}}

    def test_a_string_is_set_read_back_and_its_old_text_put_back_quoted(self):
        unit = self.Unit()
        r = gc.certify_command(unit, DEVICE, self.API, 'set', 'Set_Display_Text')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertIn(f'DISP:TEXT "{gc.STRING_PROBE}"', unit.sent)
        self.assertIn('DISP:TEXT ""', unit.sent)
        self.assertNotIn('DISP:TEXT', unit.sent)            # never a value-less write
        self.assertEqual(unit.state['DISP:TEXT'], '""')

    def test_a_text_held_only_within_one_exchange_is_read_back_in_the_same_message(self):
        class Unit(self.Unit):                        # the 33210A: the message clears when the link closes
            def ask(self, command, timeout=None):
                out = super().ask(command, timeout)
                self.state['DISP:TEXT'] = '""'
                return out
        unit = Unit()
        r = gc.certify_command(unit, DEVICE, self.API, 'set', 'Set_Display_Text')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertIn(f'DISP:TEXT "{gc.STRING_PROBE}";:DISP:TEXT?', unit.sent)
        self.assertTrue(any('one exchange' in n for n in r['test'].get('notes', [])))

    def test_an_enum_whose_template_quotes_it_is_put_back_quoted(self):
        """The 66102A, 2026-11-06: OUTP:TTLT:LINK takes string data — bare `OFF` is -148
        "Character data not allowed" — and answers `"OFF"`; the put-back must stay quoted."""
        class Unit(FakeUnit):
            def __init__(self):
                super().__init__()
                self.state['OUTP:TTLT:LINK'] = '"OFF"'

            def one(self, c):
                head, _, value = c.partition(' ')
                if head.upper() == 'OUTP:TTLT:LINK':
                    if not (len(value) >= 2 and value[0] == value[-1] == '"'):
                        self.errors.append('-148,"Character data not allowed"')
                        return None
                    if value.strip('"') not in ('OFF', 'CC', 'CV'):
                        self.errors.append('-224,"Illegal parameter value"')
                        return None
                    self.state['OUTP:TTLT:LINK'] = value
                    return None
                return super().one(c)

        api = {**API, 'endpoints': {**API['endpoints'], 'set': {
            **API['endpoints']['set'], 'Set_Link': {'scpi': 'OUTP:TTLT:LINK "<value>"',
                                                    'arg': {'kind': 'enum', 'values': ['OFF', 'CC', 'CV']}}}}}
        unit = Unit()
        r = gc.certify_command(unit, DEVICE, api, 'set', 'Set_Link')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertIn('OUTP:TTLT:LINK "CC"', unit.sent)
        self.assertNotIn('OUTP:TTLT:LINK OFF', unit.sent)
        self.assertEqual(unit.state['OUTP:TTLT:LINK'], '"OFF"')

    def test_a_reply_under_the_trimmed_command_is_matched(self):
        class Client:                                 # the agent: trims, answers under what it ran
            def publish(_c, _topic, payload, **_kw):
                link.feed(json.dumps({'command': payload.strip(), 'done': True}))
        link = gc.BusLink('not/a/visa/unit/Write', client=Client())
        self.assertTrue(link.ask('DISP:TEXT ', timeout=0.5).get('done'))

    def test_an_ask_takes_only_the_reply_with_its_own_id(self):
        # ROAD-3616: Certify's *IDN? beside a page Loop's on the 33210A took the other's answer
        import capture_store
        sent = []

        class Client:                                 # the plugin: another asker's *IDN? answered first
            def publish(_c, topic, payload, **_kw):
                sent.append((topic, payload))
                doc = json.loads(payload)
                link.feed(json.dumps({'command': '*IDN?', 'raw': 'theirs', 'correlation_id': 'page-loop-1'}))
                link.feed(json.dumps({'command': '*IDN?', 'raw': 'no id'}))
                link.feed(json.dumps({'command': '*IDN?', 'raw': 'mine', 'correlation_id': doc['correlation_id']}))
        was, gc.BusLink.echoes = gc.BusLink.echoes, False
        running, capture_store.agent_running = capture_store.agent_running, lambda now=None: False
        try:
            link = gc.BusLink('APK.audio/System/Protocols/visa/Device/Generator/33210A/DevX/Write', client=Client())
            self.assertEqual(link.ask('*IDN?', timeout=0.5).get('raw'), 'mine')
            topic, payload = sent[0]
            self.assertTrue(topic.endswith('/DevX/Write'))
            self.assertEqual(json.loads(payload)['command'], '*IDN?')
            self.assertTrue(gc.BusLink.echoes)
        finally:
            gc.BusLink.echoes, capture_store.agent_running = was, running


STEPS = (0.02, 0.2, 1.0, 10.0, 100.0)


class SteppedUnit(FakeUnit):
    """A 34401A-like NPLC: takes only its own steps, any other value rounded UP to the next."""

    def __init__(self, scale=None, **kw):
        super().__init__(limits={'VOLT': (0.0, 20.0), 'NPLC': (0.02, 100.0)}, **kw)
        self.state['NPLC'] = '10.0'
        self.scale = scale

    def one(self, c):
        head, _, value = c.partition(' ')
        if head.upper().lstrip(':') == 'NPLC' and value:
            x = float(value)
            if self.scale:
                self.state['NPLC'] = repr(x * self.scale)
                return None
            if not STEPS[0] <= x <= STEPS[-1]:
                self.errors.append('-222,"Data out of range"')
                return None
            self.state['NPLC'] = repr(next(s for s in STEPS if s >= x - 1e-12))
            return None
        return super().one(c)


STEPPED_API = {**API, 'endpoints': {**API['endpoints'], 'set': {
    **API['endpoints']['set'],
    'Set_Nplc': {'scpi': 'NPLC <value>', 'arg': {'kind': 'numeric', 'limits': 'query'}},
    'Set_Nplc_Steps': {'scpi': 'NPLC <value>', 'arg': {'kind': 'numeric', 'limits': 'query',
                                                      'steps': list(STEPS)}}}}}


class SnappedStepsTest(unittest.TestCase):
    def test_a_value_rounded_to_the_units_own_step_passes_with_a_note(self):
        unit = SteppedUnit()
        r = gc.certify_command(unit, DEVICE, STEPPED_API, 'set', 'Set_Nplc')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertTrue(r['test'].get('snaps'), r['test'])
        self.assertEqual(unit.state['NPLC'], '10.0', 'put back')

    def test_a_wrong_scale_is_no_step_and_still_fails(self):
        r = gc.certify_command(SteppedUnit(scale=0.5), DEVICE, STEPPED_API, 'set', 'Set_Nplc')
        self.assertEqual(r['verdict'], 'fail', r)

    def test_the_sdks_steps_are_the_values_tried(self):
        unit = SteppedUnit()
        r = gc.certify_command(unit, DEVICE, STEPPED_API, 'set', 'Set_Nplc_Steps')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertEqual([float(x['sent']) for x in r['test']['tried']], list(STEPS))
        self.assertFalse(r['test'].get('snaps'))



class NeverRunLookalikesTest(unittest.TestCase):
    """A measurement header that only looks like a NEVER_RUN family is asked, not withheld
    (the 4263A's CALCulate1:FORMat and every rig on it, 2026-11-12); the families stay shut."""

    def test_measurement_lookalikes_are_not_withheld(self):
        for scpi in (':CALCulate1:FORMat <param>', ':CALCulate2:FORMat D', ':CALCulate1:LIMit:UPPer <limit>',
                     ':TRIGger:DELay <seconds>', 'Trigger_Delay', ':CALC:FUNC?',
                     ':SENSe:FUNCtion "FIMP";:TRIGger:SOURce BUS;:CALCulate1:FORMat LS;:CALCulate2:FORMat Q;'
                     ':SOURce:FREQuency <freq>;:SOURce:VOLTage <level>'):
            self.assertIsNone(gc.NEVER_RUN.search(scpi), scpi)

    def test_the_families_stay_withheld(self):
        for scpi in (':CALibration:SECure:STATe OFF', ':CAL:CABL 1', ':FORMat:DATA ASCii', ':FORM ASC',
                     '*CLS;:FORMat ASCii', ":MMEMory:DELete 'x'", ":DEL 'x'", ':TRIG:DEL 0.5',
                     ':SYSTem:SECurity:IMMediate', ':SYSTem:KLOCk ON', '*SAV 1'):
            self.assertIsNotNone(gc.NEVER_RUN.search(scpi), scpi)


class FakeLCR:
    """The 4263A as the bench showed it (2026-11-12): string-data function ("FADM" quoted,
    bare is -148); CS/LS only under FIMP and CP/LP only under FADM (-141); CALC2 IMAG takes
    CALC1 to REAL and PHAS to MLIN; under FIMP/FADM a primary of the other kind is coerced;
    a fetch answers only when a trigger cycle ran (INIT:CONT ON, or :INIT / *TRG under BUS)."""

    def __init__(self):
        self.s = {'SENS:FUNC': 'FADM', 'CALC1:FORM': 'CP', 'CALC2:FORM': 'D', 'TRIG:SOUR': 'INT',
                  'INIT:CONT': '0', 'SOUR:FREQ': '+1.00000E+03', 'SOUR:VOLT': '+1.00000E+00'}
        self.errors, self.sent, self.fresh = [], [], False

    def ask(self, command, timeout=None):
        self.sent.append(command)
        out = []
        for part in command.split(';'):
            r = self.one(part.strip())
            if isinstance(r, dict):
                return {'command': command, **r}
            if r is not None:
                out.append(r)
        return {'command': command, 'raw': ';'.join(out)} if out else {'command': command, 'done': True}

    def one(self, c):
        u = c.upper()
        if u == '*IDN?':
            return 'HEWLETT-PACKARD,4263A,3145J01840,02.00'
        if u == ':SYSTEM:ERROR?':
            return self.errors.pop(0) if self.errors else '+0,"No error"'
        if u == '*CLS':
            self.errors.clear()
            return None
        if u in ('*OPC?', '*WAI'):
            return '1' if u == '*OPC?' else None
        if u == ':INIT':
            if self.s['INIT:CONT'] == '1':
                self.errors.append('-213,"Init ignored"')
            elif self.s['TRIG:SOUR'] == 'INT':
                self.fresh = True
            return None
        if u == '*TRG':                          # under BUS, armed: measures AND answers
            if self.s['TRIG:SOUR'] == 'BUS' and self.s['INIT:CONT'] == '1':
                self.fresh = True
                return '+0,+4.57E-06,+1.23E-01'
            self.errors.append('-211,"Trigger ignored"')
            return None
        if u == ':TRIG':                         # measures whatever the source
            self.fresh = True
            return None
        if u == ':FETC?':
            if self.fresh or (self.s['INIT:CONT'] == '1' and self.s['TRIG:SOUR'] == 'INT'):
                return '+0,+4.57E-06,+1.23E-01'
            self.errors.append('-230,"Data corrupt or stale"')
            return {'error': 'read error 15 — instrument says: -230,"Data corrupt or stale"'}
        head, _, value = c.partition(' ')
        key = head.upper().lstrip(':').rstrip('?')
        if key not in self.s:
            self.errors.append('-113,"Undefined header"')
            return {'error': 'timed out'} if head.endswith('?') else None
        if head.endswith('?'):
            return f'"{self.s[key]}"' if key == 'SENS:FUNC' else self.s[key]
        v = value.strip().upper()
        if key == 'SENS:FUNC':
            if not (v.startswith('"') and v.endswith('"')):
                self.errors.append('-148,"Character data not allowed"')
                return None
            v = v.strip('"')
            self.s['SENS:FUNC'] = v
            series = {'CP': 'CS', 'LP': 'LS'} if v == 'FIMP' else {'CS': 'CP', 'LS': 'LP'}
            self.s['CALC1:FORM'] = series.get(self.s['CALC1:FORM'], self.s['CALC1:FORM'])
            return None
        if key == 'CALC1:FORM':
            ok = {'FIMP': ('CS', 'LS', 'REAL', 'MLIN'), 'FADM': ('CP', 'LP', 'REAL', 'MLIN')}[self.s['SENS:FUNC']]
            if v not in ok:
                self.errors.append('-141,"Invalid character data"')
                return None
        if key == 'CALC2:FORM':
            if v not in ('D', 'Q', 'REAL', 'IMAG', 'PHAS'):
                self.errors.append('-141,"Invalid character data"')
                return None
            if v in ('IMAG', 'PHAS'):
                self.s['CALC1:FORM'] = 'REAL' if v == 'IMAG' else 'MLIN'
            elif self.s['CALC1:FORM'] in ('REAL', 'MLIN'):
                self.s['CALC1:FORM'] = 'CS' if self.s['SENS:FUNC'] == 'FIMP' else 'CP'
        if key == 'INIT:CONT' or key == 'TRIG:SOUR':
            v = {'ON': '1', 'OFF': '0'}.get(v, v)
        self.s[key] = v
        return None


LCR_API = {'model': '4263A', 'family': 'LCR', 'endpoints': {
    'get': {'Get_Error_Queue': {'scpi': ':SYSTem:ERRor?'}},
    'set': {
        'Measurement_Function': {'scpi': ':SENS:FUNC <function>',
                                 'arg': {'kind': 'enum', 'values': ['"FIMP"', '"FADM"']}},
        'Measurement_Function_FIMP': {'scpi': ':SENS:FUNC "FIMP"'},
        'Primary_Parameter': {'scpi': ':CALC1:FORM <param>', 'arg': {
            'kind': 'enum', 'values': ['CP', 'CS', 'LP', 'LS', 'REAL', 'MLIN'],
            'needs': {'CS': [':SENS:FUNC "FIMP"'], 'LS': [':SENS:FUNC "FIMP"'],
                      'CP': [':SENS:FUNC "FADM"'], 'LP': [':SENS:FUNC "FADM"']},
            'couples': [':CALC2:FORM']}},
        'Primary_Parameter_CS': {'scpi': ':CALC1:FORM CS'},
        'Secondary_Parameter': {'scpi': ':CALC2:FORM <param>', 'arg': {
            'kind': 'enum', 'values': ['D', 'Q', 'REAL', 'IMAG', 'PHAS'], 'couples': [':CALC1:FORM']}},
        'Init_Continuous': {'scpi': ':INIT:CONT <state>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
        'Init_Continuous_ON': {'scpi': ':INIT:CONT ON'},
        'Trigger_Source': {'scpi': ':TRIG:SOUR <source>', 'arg': {'kind': 'enum', 'values': ['BUS', 'INT']}},
        'Frequency': {'scpi': ':SOUR:FREQ <freq>', 'arg': {'kind': 'numeric'}},
        'Level': {'scpi': ':SOUR:VOLT <level>', 'arg': {'kind': 'numeric'}}},
    'rig': {'Rig_All_L': {'scpi': ':SENS:FUNC "FIMP";:TRIG:SOUR BUS;:INIT:CONT ON;:CALC1:FORM LS;'
                                   ':CALC2:FORM Q;:SOUR:FREQ <freq>;:SOUR:VOLT <level>',
                          'arg': {'kind': 'numeric'}, 'args': ['freq', 'level'], 'group': 'All L'}},
    'nab': {'Nab_All_L': {'scpi': ':TRIG;*WAI;:FETC?', 'group': 'All L',
                          'returns': {'count': 3, 'separator': ','}},
            'Measure_Reading': {'scpi': ':TRIG;*WAI;:FETC?', 'returns': {'count': 3, 'separator': ','}},
            'Nab_Bus_Trigger': {'scpi': '*TRG;*WAI;:FETC?', 'group': 'All L',
                                'returns': {'count': 3, 'separator': ','}}}}}
LCR_DEVICE = {'type': 'LCR', 'model': '4263A', 'serial': '3145J01840'}
LCR_START = {'SENS:FUNC': 'FADM', 'CALC1:FORM': 'CP', 'CALC2:FORM': 'D', 'TRIG:SOUR': 'INT', 'INIT:CONT': '0'}


class CoupledSettingsTest(unittest.TestCase):
    """The 4263A, certified completely (owner 2026-11-12: "let's be complete… try it all"):
    one-value sets, options that need another state, coupled pairs, rigs with fixed parts,
    nabs read on their rig, a trigger stack in any state — and the unit left as it was."""

    def one(self, verb, command):
        unit = FakeLCR()
        out = gc.certify_command(unit, LCR_DEVICE, LCR_API, verb, command)
        for k, v in LCR_START.items():
            self.assertEqual(unit.s[k], v, f'{command} left {k} at {unit.s[k]}')
        return out, unit

    def test_a_one_value_set_is_set_read_back_and_put_back(self):
        for name in ('Init_Continuous_ON', 'Measurement_Function_FIMP'):
            out, unit = self.one('set', name)
            self.assertEqual(out['verdict'], 'pass', (name, out.get('why')))
            self.assertIn('ON' if 'Init' in name else '"FIMP"', ' '.join(unit.sent))

    def test_an_option_that_needs_another_function_is_tried_there(self):
        out, unit = self.one('set', 'Primary_Parameter')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))
        self.assertTrue(any('needs' in n for n in out['test'].get('notes', [])))
        out, unit = self.one('set', 'Primary_Parameter_CS')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))

    def test_a_coupled_pair_is_put_back_both_ways(self):
        out, unit = self.one('set', 'Secondary_Parameter')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))

    def test_a_quoted_option_is_put_back_quoted(self):
        out, unit = self.one('set', 'Measurement_Function')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))
        self.assertNotIn(':SENS:FUNC FADM', unit.sent)

    def test_a_rig_with_fixed_parts_is_sent_read_back_and_put_back(self):
        out, unit = self.one('rig', 'Rig_All_L')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))
        self.assertTrue(any(c.startswith(':SENS:FUNC "FIMP";:TRIG:SOUR BUS') and '+1.00000E+03' in c for c in unit.sent))

    def test_a_nab_is_read_on_its_rig(self):
        out, unit = self.one('nab', 'Nab_All_L')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))
        self.assertTrue(any('Rig_All_L' in n for n in out['test'].get('notes', [])))

    def test_a_trigger_stack_reads_in_any_state(self):
        out, unit = self.one('nab', 'Measure_Reading')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))

    def test_a_trigger_that_answers_by_itself_is_caught_as_a_double_reading(self):
        out, unit = self.one('nab', 'Nab_Bus_Trigger')
        self.assertEqual(out['verdict'], 'fail')
        self.assertIn('answered', out.get('why') or '')

    def test_a_stale_fetch_gets_a_trigger_cycle_first(self):
        api = json.loads(json.dumps(LCR_API))
        api['endpoints']['get']['Fetch'] = {'scpi': ':FETC?', 'returns': {'count': 3, 'separator': ','}}
        unit = FakeLCR()
        out = gc.certify_command(unit, LCR_DEVICE, api, 'get', 'Fetch')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))


if __name__ == '__main__':
    unittest.main()
