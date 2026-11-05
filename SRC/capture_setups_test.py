# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_setups.py + osapi/routes_capture_setups.py — a recording device needs no questions:
its settings are its NAB ALL snapshot, its units are worked out, its name never collides.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_setups_test.py
    python3 PODS/POD.THIN/WEB.OsApi/SRC/capture_setups_test.py
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_setups as cs  # noqa: E402

DMM = 'visa/DMM/34401A/DevttyUSB3'
NOW = 1_800_000_000.0


def reading(value, unit=None):
    doc = {'origin': 'visa:34401A', 'value': value}
    if unit:
        doc['unit'] = unit
    return json.dumps(doc)


class FakeRecorder:
    """The recorder's rigs table, as capture_recorder.Recorder.query answers it."""

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE rigs (ts REAL NOT NULL, device TEXT NOT NULL, readings INTEGER NOT NULL, state TEXT NOT NULL)')

    def rig(self, ts, device, state, readings=1):
        self.db.execute('INSERT INTO rigs VALUES (?, ?, ?, ?)', (ts, device, readings, json.dumps(state)))

    def query(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()


def store():
    return cs.Store(os.path.join(tempfile.mkdtemp(), cs.FILE_NAME))


class SetupStore(unittest.TestCase):
    def test_only_the_device_is_required(self):
        s = store()
        self.assertEqual(s.save({'name': 'x', 'purpose': 'y'})[0], None)
        ok, why = s.save({'device': DMM}, now=NOW)
        self.assertEqual((why, ok['name'], ok['purpose']), ('', '', ''))

    def test_the_setup_in_force_is_the_last_at_or_before_the_moment(self):
        s = store()
        s.save({'device': DMM, 'name': 'DMM', 'purpose': 'PSU ripple', 'units': {'Reading/Value': 'V AC'}}, now=NOW)
        s.save({'device': DMM, 'name': 'DMM', 'purpose': 'idle current', 'units': {'Reading/Value': 'A DC'}}, now=NOW + 60)
        self.assertEqual(s.at(DMM, NOW + 30)['units']['Reading/Value'], 'V AC')
        self.assertEqual(s.at(DMM, NOW + 90)['purpose'], 'idle current')
        self.assertIsNone(s.at(DMM, NOW - 1))
        self.assertEqual([x['purpose'] for x in s.history(DMM)], ['idle current', 'PSU ripple'], 'history is kept')
        self.assertEqual(s.latest()[DMM]['units']['Reading/Value'], 'A DC')

    def test_settings_and_units_are_text_maps_never_documents(self):
        s = store()
        ok, _ = s.save({'device': DMM, 'name': 'n', 'purpose': 'p', 'settings': {'Reading/Get_Func': 'VOLT', '': 'x'},
                        'units': 'V'}, now=NOW)
        self.assertEqual(ok['settings'], {'Reading/Get_Func': 'VOLT'})
        self.assertEqual(ok['units'], {})


class Units(unittest.TestCase):
    ENDPOINTS = {'get': {'Get_Period_Aperture': {'returns': {'unit': 's'}}, 'Get_Voltage_Range': {'returns': {'unit': 'V'}}}}

    def test_two_of_the_same_meter_are_never_the_same_name(self):
        self.assertEqual(cs.auto_name('visa/DMM/34401A/DevttyUSB0'), 'DMM 34401A · ttyUSB0')
        self.assertEqual(cs.auto_name('visa/Generator/33210A/DevMY48000299'), 'Generator 33210A · MY48000299')

    def test_own_unit_then_the_library_then_the_function(self):
        rig = {'Nab/Get_Func': json.dumps({'value': 'VOLT:AC', 'unit': ''}),
               'Nab/Get_Voltage_Range': json.dumps({'value': '+1.0E+01', 'unit': ''}),
               'Reading/Get_Period_Aperture': reading('+1.0E-01'),
               'Reading/Read_Next': reading('+1.23E-01'),
               'Reading/Meter': reading('3', 'mV'),
               'Reading/Read_IDN': reading('HP'),
               'Reply': '{"raw": "1"}'}
        u = cs.units(rig, self.ENDPOINTS)
        self.assertEqual(u['Nab/Get_Voltage_Range'], 'V')
        self.assertEqual(u['Reading/Get_Period_Aperture'], 's')
        self.assertEqual(u['Reading/Read_Next'], 'V AC', 'a measured value reads in the function it is set to')
        self.assertEqual(u['Reading/Meter'], 'mV', 'what the device said wins')
        self.assertNotIn('Reading/Read_IDN', u)
        self.assertNotIn('Reply', u)
        self.assertEqual(cs.units(rig, self.ENDPOINTS, {'Reading/Read_Next': 'mV AC'})['Reading/Read_Next'], 'mV AC',
                         'a person may correct one')


class Recording(unittest.TestCase):
    def setUp(self):
        import importlib
        self.routes = importlib.import_module('osapi.routes_capture_setups')

    def rigs(self):
        rec = FakeRecorder()
        rec.rig(NOW - 10, DMM, {'Nab/Get_Func': json.dumps({'value': 'VOLT', 'unit': ''}),
                                'Reading/Get_Func': reading('VOLT'),
                                'Reading/Read_Next': reading('0.0123'),
                                'Reply': json.dumps({'command': 'SYSTem:BEEPer:STATe?', 'raw': '1'}), 'Read': '1'})
        rec.rig(NOW - 8, 'visa/DMM/34401A/DevttyUSB9', {'Reading/Get_Period_Aperture': reading('+1.0E-01'),
                                                        'Reading/Read_Next': reading('1.5')})          # no Nab yet
        rec.rig(NOW - 3600, 'visa/DMM/34401A/DevttyUSB0', {'Reading/Value': reading('1')})   # not recording now
        rec.rig(NOW - 5, 'nic/Device/eth0', {'rx': '9'}, readings=0)                         # no data: not shown
        return rec

    def test_a_recording_device_is_described_not_asked(self):
        out = self.routes.recording(self.rigs(), store(), now=NOW)
        self.assertEqual([d['device'] for d in out], [DMM, 'visa/DMM/34401A/DevttyUSB9'], 'only devices recording data within the trust window')
        early = out[1]
        self.assertEqual(([x['leaf'] for x in early['settings']], [x['leaf'] for x in early['readings']]),
                         (['Reading/Get_Period_Aperture'], ['Reading/Read_Next']), 'a read of a setting is a setting, not a reading')
        d = out[0]
        self.assertEqual(d['name'], 'DMM 34401A · ttyUSB3')
        self.assertEqual(d['traces'], {})
        self.assertEqual([(x['leaf'], x['value']) for x in d['settings']], [('Nab/Get_Func', 'VOLT')],
                         "a panel's read of a setting NAB ALL has is said once")
        self.assertEqual([(x['leaf'], x['unit']) for x in d['readings']], [('Reading/Read_Next', 'V')],
                         'the wire (Reply, Read) is not shown, and a setting NAB ALL has is said once')

    def test_a_name_a_person_gave_wins(self):
        s = store()
        s.save({'device': DMM, 'name': 'Stage-left DMM', 'purpose': 'PSU ripple'}, now=NOW - 20)
        d = self.routes.recording(self.rigs(), s, now=NOW)[0]
        self.assertEqual((d['name'], d['purpose'], d['auto_name']), ('Stage-left DMM', 'PSU ripple', 'DMM 34401A · ttyUSB3'))


if __name__ == '__main__':
    unittest.main()
