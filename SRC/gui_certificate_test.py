# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""gui_certificate against a simulated instrument: the Run — state, MIN/MAX, an error queue, *CLS,
stacked rigs, settings refused in a state, snapped steps."""

import json
import unittest

import gui_certificate as gc

from gui_certificate_fakes_test import (
    API, DEVICE, FakeUnit, GUI, MOD_API, MOD_GUI, Modulating, StackingUnit, frames, named, run,
    stack_api)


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


if __name__ == '__main__':
    unittest.main()
