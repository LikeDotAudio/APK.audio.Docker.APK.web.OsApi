# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_round_robin.py — a meter cycled through every measurement it declares, one in flight.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_round_robin_test.py
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_recorder as cr  # noqa: E402
import capture_round_robin as rr  # noqa: E402
from capture_recorder_test import recorder  # noqa: E402

P = cr.os_topics.PROTOCOLS_ROOT
DMM_KEY = 'visa/DMM/34401A/DevttyUSB0'
DMM = f'{P}/visa/Device/DMM/34401A/DevttyUSB0'


def library():
    lib = tempfile.mkdtemp()
    os.makedirs(os.path.join(lib, 'INSTRUMENT.DMM', '34401A'))
    api = {'endpoints': {
        'get': {'Measure_DC_Voltage': {'scpi': ':MEASure:VOLTage:DC? <range>,<resolution>', 'returns': {'unit': 'V'}},
                'MEASure_Voltage_DC': {'scpi': 'MEASure:VOLTage:DC?'},          # the same measurement, spelled again
                'MEASure_Voltage_AC': {'scpi': 'MEASure:VOLTage:AC?'},
                'Get_Measure_Fresistance': {'scpi': 'MEASure:FRESistance?'},
                'Get_Func': {'scpi': 'FUNC?'}},                                  # not a measurement
        'nab': {'Get_Values': {'scpi': 'FUNC?;:READ?'}},
        'do': {'Do_System_Remote': {'scpi': 'SYSTem:REMote', 'scpi_fast': 'SYST:REM'}}}}
    with open(os.path.join(lib, 'INSTRUMENT.DMM', '34401A', '34401A.api.json'), 'w', encoding='utf-8') as fh:
        json.dump(api, fh)
    return lib


class RoundRobinTest(unittest.TestCase):
    def setUp(self):
        self.rec, self.sent, self.clock = recorder()
        self.rr = rr.RoundRobin(self.rec, library=library(), families={'DMM'}, every=1, timeout=10)
        self.rec.rounder = self.rr
        self.rec.rigs[DMM_KEY] = {}

    def writes(self):
        return [p for t, p, r in self.sent if t.endswith('/Write')]

    def answer(self, raw=None, error=None, refused=None):
        env = {'command': self.writes()[-1]}
        env.update({'raw': raw} if error is None else {'error': error})
        if refused:
            env['instrument_errors'] = refused
        self.rec.feed(f'{DMM}/Reply', json.dumps(env).encode())

    def step(self, s=1):
        self.clock.t += s
        self.rr.tick(self.clock.t)

    def test_every_measurement_once_in_front_panel_order_then_round_again(self):
        self.step(0)
        for raw in ('+1.0E+00', '+2.0E-01', '+1.0E+03'):
            self.answer(raw)
            self.step()
        self.assertEqual(self.writes(), [':MEAS:VOLT:DC?', ':MEAS:VOLT:AC?', ':MEAS:FRES?', ':MEAS:VOLT:DC?'],
                         'DC before AC, one spelling each, and round again')
        rig = self.rec.rigs[DMM_KEY]
        self.assertEqual(json.loads(rig['Reading/RoundRobin/VOLT_DC'])['value'], 1.0)
        self.assertEqual(json.loads(rig['Reading/RoundRobin/FRES'])['unit'], 'Ω')

    def test_each_answer_is_a_point_in_its_own_series(self):
        self.step(0)
        for raw in ('+1.0E+00', '+2.0E-01', '+1.0E+03', '+1.1E+00'):
            self.answer(raw)
            self.step()
        rows = self.rec.query("SELECT leaf, value FROM reads WHERE leaf LIKE 'Reading/RoundRobin/%' ORDER BY ts")
        dc = [json.loads(v)['value'] for leaf, v in rows if leaf.endswith('VOLT_DC')]
        self.assertEqual(dc, [1.0, 1.1])

    def test_one_in_flight_and_it_waits_for_the_other_askers(self):
        self.step(0)
        self.step()
        self.assertEqual(len(self.writes()), 1, 'no second command while the first is unanswered')
        self.answer('+1.0E+00')
        self.rec.reader = type('R', (), {'devices': {DMM_KEY: {'inflight': ('x', 'FUNC?;:READ?', [])}}})()
        self.step()
        self.assertEqual(len(self.writes()), 1, 'READ ALWAYS has the unit: the round robin waits')
        self.rec.reader = None
        self.step()
        self.assertEqual(len(self.writes()), 2)

    def test_a_refused_measurement_leaves_the_cycle_for_good(self):
        self.step(0)
        self.answer(error='timed out', refused=['-113,"Undefined header"'])
        self.step()
        self.assertNotIn(':MEAS:VOLT:DC?', [c[1] for c in self.rr.devices[DMM_KEY]['cycle']])
        known = self.rec.query('SELECT command, ok FROM nab_known WHERE device=?', (DMM_KEY,))
        self.assertIn((':MEAS:VOLT:DC?', 0), known)
        fresh = rr.RoundRobin(self.rec, library=self.rr.library, families={'DMM'})
        fresh.consider(DMM_KEY, self.clock.t)
        self.assertNotIn(':MEAS:VOLT:DC?', [c[1] for c in fresh.devices[DMM_KEY]['cycle']], 'kept across restarts')

    def test_local_puts_it_in_remote_with_its_own_command_and_asks_again(self):
        self.step(0)
        self.answer(error='timed out', refused=['+550,"Command not allowed in local"'])
        self.assertEqual(self.writes()[-1], ':SYST:REM')
        self.step()
        self.assertEqual(self.writes()[-1], ':MEAS:VOLT:DC?', 'the same function again')

    def test_a_silence_backs_off_and_is_not_a_loser(self):
        self.step(0)
        self.step(11)                                  # past the timeout
        self.assertIn(':MEAS:VOLT:DC?', [c[1] for c in self.rr.devices[DMM_KEY]['cycle']])
        n = len(self.writes())
        self.step(1)
        self.assertEqual(len(self.writes()), n, 'backed off')

    def test_only_the_named_families(self):
        self.assertFalse(self.rr.wants('visa/Oscilloscope/54641D/Dev76'))
        self.assertTrue(rr.RoundRobin(self.rec, families={'Power'}).wants('visa/Power/66102A/Dev730-1'))

    def test_a_supplys_stacked_reads_become_its_measurements(self):
        eps = {'nab': {'Get_Values': {'scpi': 'MEAS:VOLT?;:MEAS:CURR?'},
                       'Read_Channel': {'scpi': 'INST:NSEL <chan>;MEAS:VOLT?'}}}
        self.assertEqual(rr.measurements(eps), [('VOLT', ':MEAS:VOLT?', 'V'), ('CURR', ':MEAS:CURR?', 'A')])


if __name__ == '__main__':
    unittest.main()
