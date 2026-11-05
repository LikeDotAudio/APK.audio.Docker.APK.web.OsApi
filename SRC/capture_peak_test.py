# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_peak.py — the recordings as a Scanalyzer corpus.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_peak_test.py
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_peak as cp  # noqa: E402

DMM = 'visa/DMM/34401A/DevttyUSB3'
SCOPE = 'visa/Oscilloscope/54641D/Dev716'


def by_name(records):
    return {r['metadata']['name']: r for r in records}


class ValueOf(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(cp.value_of('{"value": "+1.5E-03", "unit": "s"}'), (0.0015, '+1.5E-03', 's'))
        self.assertEqual(cp.value_of('{"origin":"visa","value":"1"}')[:2], (1.0, '1'))
        self.assertEqual(cp.value_of('+1.00000000E+00')[0], 1.0)
        self.assertEqual(cp.value_of('"VOLT"'), (None, 'VOLT', None))
        self.assertEqual(cp.value_of('IMM'), (None, 'IMM', None))
        self.assertEqual(cp.value_of('{"raw": "+3.2", "command": "READ?"}')[0], 3.2)
        self.assertEqual(cp.value_of(None), (None, None, None))
        self.assertIsNone(cp.value_of('nan')[0])


class Build(unittest.TestCase):
    def test_every_kind_of_row_becomes_a_record(self):
        reads = [
            (10.0, DMM, 'Reading/Volts', '{"value": "1.0", "unit": "V"}'),
            (20.0, DMM, 'Reading/Volts', '{"value": "3.0", "unit": "V"}'),
            (30.0, DMM, 'Reading/Volts', '{"value": "2.0", "unit": "V"}'),
            (15.0, DMM, 'Nab', json.dumps({'command': ':FUNC?', 'leaves': {
                'Nab/Get_Function': json.dumps({'value': 'VOLT', 'unit': '', 'command': ':FUNC?'})}})),
            (25.0, DMM, 'Nab', json.dumps({'command': ':FUNC?', 'leaves': {
                'Nab/Get_Function': json.dumps({'value': 'CURR', 'unit': '', 'command': ':FUNC?'})}})),
        ]
        rigs = [(12.0, DMM, zlib.compress(json.dumps({'Status': 'online', 'Reading/Volts': '9'}).encode())),
                (22.0, DMM, json.dumps({'Status': 'online'})),
                (28.0, DMM, json.dumps({'Status': 'offline'}))]
        attention = [(28.0, DMM, 'Status', 'offline', 'online')]
        screens = [(14.0, SCOPE, 'ab' * 32, 'tiff', 1000), (24.0, SCOPE, 'cd' * 32, 'tiff', 1001)]
        got = by_name(cp.build(reads, rigs, attention, screens, points=4, span=(10.0, 30.0)))

        volts = got[f'{DMM} › Reading/Volts']
        self.assertEqual(volts['ucs'], {'category': 'RECORDING', 'subcategory': DMM, 'confidence': 1.0})
        self.assertEqual(volts['classification']['group'], 'visa')
        self.assertEqual(volts['metadata']['length_seconds'], 20.0)
        r = volts['recording']
        self.assertEqual((r['kind'], r['unit'], r['count'], r['min'], r['max'], r['mean'], r['last']),
                         ('numeric', 'V', 3, 1.0, 3.0, 2.0, 2.0))
        self.assertEqual(r['drift'], 1.0)
        self.assertEqual([p[1] for p in r['series']], [1.0, 3.0, 2.0])     # the rig's '9' is not counted again

        fn = got[f'{DMM} › Nab/Get_Function']['recording']
        self.assertEqual((fn['kind'], fn['now'], fn['distinct']), ('text', 'CURR', 2))
        self.assertEqual(fn['changes'], [[15.0, 'VOLT'], [25.0, 'CURR']])

        status = got[f'{DMM} › Status']['recording']                       # only ever in the rigs
        self.assertEqual((status['count'], status['now']), (2, 'offline'))
        self.assertEqual(status['attention'], [{'ts': 28.0, 'word': 'offline', 'was': 'online'}])

        screen = got[f'{SCOPE} › Screen']['recording']
        self.assertEqual((screen['kind'], screen['count']), ('pictures', 2))
        self.assertTrue(screen['now'].startswith('/api/os/captures/screen?sha=cdcd'))

        for rec in got.values():                                           # nothing audio is invented
            self.assertNotIn('musicality', rec)
            self.assertEqual(rec['metadata']['analyzer_version'], cp.ANALYZER)

    def test_export_reads_the_file_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'captures.sqlite')
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE reads (ts REAL, device TEXT, leaf TEXT, value TEXT);
                CREATE TABLE rigs (ts REAL, device TEXT, readings INTEGER, state TEXT);
                CREATE TABLE attention (ts REAL, device TEXT, leaf TEXT, word TEXT, was TEXT);
                CREATE TABLE screens (ts REAL, device TEXT, sha TEXT, format TEXT, bytes INTEGER);""")
            db.execute('INSERT INTO reads VALUES (1, ?, ?, ?)', (DMM, 'Reading/Volts', '1.5'))
            db.execute('INSERT INTO rigs VALUES (1, ?, 1, ?)', (DMM, json.dumps({'Reading/Volts': '1.5'})))
            db.execute('INSERT INTO rigs VALUES (1, ?, 0, ?)', ('nic/eth0', json.dumps({'Rx': '5'})))
            db.commit()
            db.close()
            data = cp.export(path)
            self.assertEqual([r['metadata']['name'] for r in data['records']], [f'{DMM} › Reading/Volts'])
            every = cp.export(path, readings_only=False)
            self.assertEqual(len(every['records']), 2)
            self.assertEqual(len(cp.export(path, device='nic', readings_only=False)['records']), 1)


if __name__ == '__main__':
    unittest.main()
