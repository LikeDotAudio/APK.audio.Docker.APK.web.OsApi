# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_store.py — the recorder agent's file, read: its protobuf rigs, the old JSON ones, its status.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_store_test.py
"""

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_store as cs  # noqa: E402

VECTORS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..', 'contracts', 'vectors', 'capture_rig.json')


class Snapshot(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(VECTORS), 'no contracts/ in this tree')
    def test_the_agents_bytes_read_as_the_rig_the_os_always_read(self):
        with open(VECTORS, encoding='utf-8') as fh:
            cases = json.load(fh)['cases']
        for case in cases:
            raw = bytes.fromhex(case['snapshot_hex'])
            snap = cs.snapshot(raw)
            self.assertEqual((snap['device'], snap['ts'], snap['readings']), (case['device'], case['ts'], case['readings']))
            self.assertEqual(snap['rig'], case['rig_text'], case['why'])
            self.assertEqual(cs.unpack(zlib.compress(raw)), case['rig_text'])

    def test_rows_from_before_the_agent_still_read(self):
        rig = {'Reading/volts': '1.5', 'status': 'online'}
        self.assertEqual(cs.unpack(zlib.compress(json.dumps(rig).encode())), rig)
        self.assertEqual(cs.unpack(json.dumps(rig)), rig)


GATE = os.path.join(os.path.dirname(VECTORS), 'unit_gate.json')


class Gate(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(GATE), 'no contracts/ in this tree')
    def test_a_write_goes_through_the_gate_as_the_contracts_vectors_say(self):
        with open(GATE, encoding='utf-8') as fh:
            v = json.load(fh)
        self.assertEqual(cs.RELAY_TOPIC, v['gate_topic'])
        for c in v['cases']:
            topic, payload = cs.gate(c['topic'], c['command'], c['by'], c.get('ttl_s'), running=c['online'],
                                     correlation_id=c.get('correlation_id'))
            self.assertEqual(topic, c['out']['topic'], c['why'])
            want = c['out']['payload']
            self.assertEqual(json.loads(payload) if isinstance(want, dict) else payload, want, c['why'])


class Sessions(unittest.TestCase):
    def test_edges_pair_into_sessions_and_a_repeat_adds_nothing(self):
        got = cs.sessions_of([(10, 1, 'RECORD'), (12, 1, 'RECORD'), (20, 0, 'STOP'), (25, 0, 'STOP'), (30, 1, 'RECORD')],
                             said=38, running=True, now=40)
        self.assertEqual(got, [{'from': 10, 'to': 20, 'open': False, 'why': 'STOP'},
                               {'from': 30, 'to': 40, 'open': True, 'why': None}])

    def test_an_open_session_with_the_agent_silent_ends_at_its_last_status(self):
        got = cs.sessions_of([(30, 1, 'RECORD')], said=55, running=False, now=900)
        self.assertEqual((got[0]['to'], got[0]['open'], got[0]['unproven']), (55, False, True))

    def test_a_stop_before_any_record_is_no_session(self):
        self.assertEqual(cs.sessions_of([(5, 0, 'STOP')], now=9), [])


class File(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), 'captures.sqlite')
        db = sqlite3.connect(self.path)
        db.executescript('''
            CREATE TABLE rigs (ts REAL NOT NULL, device TEXT NOT NULL, readings INTEGER NOT NULL, state TEXT NOT NULL);
            CREATE TABLE agent (name TEXT PRIMARY KEY, ts REAL NOT NULL, doc TEXT NOT NULL);
            CREATE TABLE sessions (ts REAL NOT NULL, recording INTEGER NOT NULL, why TEXT);''')
        now = time.time()
        db.execute('INSERT INTO rigs VALUES (?,?,?,?)', (now - 5, 'visa/DMM/34401A/Dev7', 2, zlib.compress(b'{"a": "b"}')))
        db.execute('INSERT INTO rigs VALUES (?,?,?,?)', (now - 9999, 'visa/DMM/34401A/Dev8', 2, '{}'))
        db.execute('INSERT INTO agent VALUES (?,?,?)', ('recorder', now - 3, json.dumps(
            {'nabs': {'visa/DMM/34401A/Dev7': {'settings': ['Get_Function'], 'good': 1}}, 'note': 'recording'})))
        for ts, on, why in ((now - 500, 1, 'RECORD'), (now - 400, 0, 'STOP'), (now - 100, 1, 'RECORD')):
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (ts, on, why))
        db.commit()
        db.close()
        self.store = cs.Store(self.path)
        self.now = now

    def test_the_sessions_in_a_window_start_from_the_edge_in_force_before_it(self):
        got = self.store.sessions(since=self.now - 450, now=self.now)
        self.assertEqual([(round(self.now - s['from']), s['open']) for s in got['sessions']], [(500, False), (100, True)])
        self.assertTrue(got['running'])
        self.assertEqual(self.store.sessions(since=self.now - 300, now=self.now)['sessions'][0]['from'], self.now - 100)

    def test_status_is_the_agents_row_with_its_age(self):
        s = self.store.status()
        self.assertTrue(s['running'])
        self.assertEqual(s['note'], 'recording')
        self.assertEqual(self.store.settable('visa/DMM/34401A/Dev7'), {'Get_Function'})
        self.assertIsNone(self.store.settable('visa/DMM/34401A/Dev8'))

    def test_recording_now_is_a_recent_rig_with_readings_and_every_unit_is_known(self):
        self.assertEqual(self.store.has_readings, {'visa/DMM/34401A/Dev7'})
        with self.store.lock:                       # re-entrant: bench_all_off holds it while reading rigs
            self.assertEqual(set(self.store.rigs), {'visa/DMM/34401A/Dev7', 'visa/DMM/34401A/Dev8'})
        self.assertEqual(self.store.latest('visa/DMM/34401A/Dev7')[2], {'a': 'b'})

    def test_no_file_is_no_rows_and_says_the_agent_has_not_written(self):
        missing = cs.Store(os.path.join(tempfile.mkdtemp(), 'none.sqlite'))
        self.assertEqual(missing.query('SELECT * FROM rigs'), [])
        self.assertFalse(missing.status()['running'])

    def test_the_file_is_opened_read_only(self):
        self.store.query('SELECT 1')
        with self.assertRaises(sqlite3.OperationalError):
            self.store._open().execute("INSERT INTO agent VALUES ('x', 0, '{}')")


if __name__ == '__main__':
    unittest.main()
