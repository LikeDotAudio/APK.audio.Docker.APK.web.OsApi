# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""gui_certificate: string settings, the NEVER_RUN lookalikes, and coupled settings (the 4263A)."""

import json
import unittest

import gui_certificate as gc

from gui_certificate_fakes_test import API, DEVICE, FakeUnit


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
