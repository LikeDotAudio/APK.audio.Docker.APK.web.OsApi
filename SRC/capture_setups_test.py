# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_setups.py + osapi/routes_capture_setups.py — a recording device is asked its name,
purpose, settings and units once, and asked again only when a confirmed setting changes.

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
    def test_a_setup_needs_a_device_a_name_and_a_purpose_or_no_test(self):
        s = store()
        self.assertEqual(s.save({'name': 'x', 'purpose': 'y'})[0], None)
        self.assertIn('name is required', s.save({'device': DMM, 'purpose': 'y'})[1])
        self.assertIn('what are you doing with it', s.save({'device': DMM, 'name': 'Bench DMM'})[1])
        ok, why = s.save({'device': DMM, 'name': 'Bench DMM', 'no_test': True}, now=NOW)
        self.assertEqual(why, '')
        self.assertTrue(ok['no_test'])
        self.assertIsNone(ok['test'])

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


class Asks(unittest.TestCase):
    def setUp(self):
        import importlib
        self.routes = importlib.import_module('osapi.routes_capture_setups')   # asks() takes the recorder and store it is given

    def rigs(self):
        rec = FakeRecorder()
        # the bench's 34401A as the recorder kept it: the function it is set to, and a value that moves
        rec.rig(NOW - 20, DMM, {'Reading/Get_Func': reading('VOLT'), 'Reading/Value': reading('0.0123', 'V')})
        rec.rig(NOW - 10, DMM, {'Reading/Get_Func': reading('VOLT'), 'Reading/Value': reading('0.0131', 'V')})
        rec.rig(NOW - 3600, 'visa/DMM/34401A/DevttyUSB0', {'Reading/Value': reading('1')})   # not recording now
        rec.rig(NOW - 5, 'nic/Device/eth0', {'rx': '9'}, readings=0)                         # no readings: never asked
        return rec

    def test_a_new_device_recording_now_is_asked_with_what_it_reports(self):
        out = self.routes.asks(self.rigs(), store(), now=NOW)
        self.assertEqual([d['device'] for d in out], [DMM], 'only devices recording readings within the trust window')
        d = out[0]
        self.assertEqual(d['state'], 'new')
        leaves = {x['leaf']: x for x in d['leaves']}
        self.assertEqual(leaves['Reading/Get_Func']['value'], 'VOLT')
        self.assertTrue(leaves['Reading/Get_Func']['steady'], 'unchanged between rigs: offered as a setting')
        self.assertFalse(leaves['Reading/Value']['steady'], 'a value that moves is a reading')
        self.assertEqual(leaves['Reading/Value']['unit'], 'V', "the device's own unit, when it says one")

    def test_asked_again_only_when_a_confirmed_setting_reads_differently(self):
        rec, s = self.rigs(), store()
        s.save({'device': DMM, 'name': 'DMM', 'no_test': True, 'settings': {'Reading/Get_Func': 'VOLT'},
                'units': {'Reading/Value': 'V DC'}}, now=NOW - 15)
        self.assertEqual(self.routes.asks(rec, s, now=NOW)[0]['state'], 'ok', 'the reading moving is not a change of setup')
        rec.rig(NOW - 1, DMM, {'Reading/Get_Func': reading('CURR'), 'Reading/Value': reading('0.2')})
        d = self.routes.asks(rec, s, now=NOW)[0]
        self.assertEqual((d['state'], d['changed']), ('changed', ['Reading/Get_Func']))


if __name__ == '__main__':
    unittest.main()
