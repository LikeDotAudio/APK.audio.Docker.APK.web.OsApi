# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""red_flags.py: a flagged /Reply opens a ticket, the same cause bumps it, a clean one is ignored."""

import json
import os
import tempfile
import unittest

import red_flags

TOPIC = f'{red_flags.os_topics.PROTOCOLS_ROOT}/visa/Device/DMM/34401A/DevttyUSB0/Reply'


def reply(command=':MEAS:VOLT:DC?', kind='failed', elapsed=5012, why='timed out — the instrument is not answering'):
    flag = {'kind': kind, 'why': why, 'elapsed_ms': elapsed, 'limit_ms': 1500,
            'code': f'visa_command_{kind}', 'slow': kind == 'slow'}
    return json.dumps({'command': command, 'resource': 'ASRL/dev/ttyUSB0::INSTR', 'error': why,
                       'elapsed_ms': elapsed, 'red_flag': flag}).encode()


class RedFlagsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.said, self.sent = [], []
        self.book = red_flags.Tickets(database=os.path.join(self.dir.name, 'rf.sqlite'),
                                      publish=lambda t, p, r: self.sent.append((t, json.loads(p), r)),
                                      clock=lambda: self.now[0], say=self.said.append)
        self.book.open()

    def tearDown(self):
        self.dir.cleanup()

    def test_a_gateway_that_drops_every_link_is_one_gateway_ticket(self):
        # ROAD-3732: four units behind one E5810, the plugin blames the gateway
        units = ['Power/66101A/Dev730-0', 'Power/66103A/Dev730-3', 'Oscilloscope/54641D/Dev76', 'LCR/4263A/Dev711']
        for unit in units:
            body = json.loads(reply(why='gateway closed the connection — the gateway 44.44.44.222 failed, not the unit'))
            body['red_flag'].update(scope='gateway', gateway='44.44.44.222')
            t = self.book.feed(f'{red_flags.os_topics.PROTOCOLS_ROOT}/visa/Device/{unit}/Reply', json.dumps(body).encode())
        tickets = self.book.tickets()
        self.assertEqual(len(tickets), 1, [x['device'] for x in tickets])
        self.assertEqual((t['device'], t['command'], t['count']), ('visa/gateway/44.44.44.222', '(the gateway)', 4))
        self.assertIn('LCR/4263A/Dev711', t['why'])
        self.assertNotIn('not answering', t['why'])
        # a unit's own failure still gets its own ticket
        self.book.feed(TOPIC, reply())
        self.assertEqual(len(self.book.tickets()), 2)

    def test_device_is_the_recorders_key(self):
        self.assertEqual(red_flags.device_of(TOPIC), 'visa/DMM/34401A/DevttyUSB0')
        self.assertIsNone(red_flags.device_of(TOPIC[:-len('/Reply')] + '/Read'))

    def test_a_clean_reply_is_no_ticket(self):
        clean = json.dumps({'command': '*IDN?', 'raw': 'HEWLETT', 'elapsed_ms': 40}).encode()
        self.assertIsNone(self.book.feed(TOPIC, clean))
        self.assertEqual(self.book.tickets(), [])

    def test_a_flag_opens_a_ticket_logs_it_and_broadcasts_it(self):
        t = self.book.feed(TOPIC, reply())
        self.assertEqual((t['status'], t['kind'], t['count'], t['code']), ('open', 'failed', 1, 'visa_command_failed'))
        self.assertIn('🚩', self.said[0])
        topic, body, _retain = self.sent[0]
        self.assertIn('RedFlag', topic)
        self.assertEqual(body['id'], t['id'])

    def test_every_flag_is_also_an_error_log_line_on_the_sdk_contract(self):
        if red_flags.contract_report is None:
            self.skipTest('this SDK has no report contract')
        self.book.feed(TOPIC, reply())
        self.book.feed(TOPIC, reply())                      # bumped: logged again
        logs = [(t, b, r) for t, b, r in self.sent if '/System/Log/' in t]
        self.assertEqual(len(logs), 2)
        topic, body, retain = logs[0]
        self.assertTrue(topic.endswith('/System/Log/red-flags/error'))
        self.assertFalse(retain)
        self.assertEqual((body['level'], body['code'], body['subject']), ('error', 'visa_command_failed', 'visa/DMM/34401A/DevttyUSB0'))
        self.assertIn('1×', logs[0][1]['message']); self.assertIn('2×', logs[1][1]['message'])

    def test_slow_flags_are_one_warn_line_per_unit_per_window_and_one_problem_per_unit(self):
        # ROAD-3739: four 34401As, every command slow — not 225 error lines
        if red_flags.contract_report is None:
            self.skipTest('this SDK has no report contract')
        units = [f'{red_flags.os_topics.PROTOCOLS_ROOT}/visa/Device/DMM/34401A/Dev{n}/Reply' for n in (22, 23, 24, 25)]
        for i in range(40):
            for topic in units:
                self.book.feed(topic, reply(command=(':READ?', ':FUNC?', ':VOLT:RANG?')[i % 3], kind='slow',
                                            elapsed=1600 + i, why='took 1600 ms'))
            self.now[0] += 1                                       # 40 s: still inside one window
        logs = [b for t, b, r in self.sent if '/System/Log/' in t]
        self.assertEqual(logs, [], 'no line until the window closes')
        problems = [(t, b) for t, b, r in self.sent if '/System/Problems/' in t]
        self.assertEqual(len({t for t, _ in problems}), 4, 'one ProblemRecord topic per unit')
        self.assertEqual(len(problems), 4, 'raised once each at the window start')
        self.assertTrue(all(r for t, _b, r in self.sent if '/System/Problems/' in t))
        self.now[0] += 30
        self.assertEqual(self.book.flush_slow(), 4)
        logs = [(t, b) for t, b, r in self.sent if '/System/Log/' in t]
        self.assertEqual(len(logs), 4, 'one line per unit for the window')
        topic, body = logs[0]
        self.assertTrue(topic.endswith('/System/Log/red-flags/warn'))
        self.assertEqual((body['level'], body['code']), ('warn', 'visa_command_slow'))
        self.assertIn('40 slow command(s)', body['message'])
        self.assertEqual(json.loads(body['detail'])['commands'], {':READ?': 14, ':FUNC?': 13, ':VOLT:RANG?': 13})
        problems = [(t, b) for t, b, r in self.sent if '/System/Problems/' in t]
        self.assertEqual(len({t for t, _ in problems}), 4)
        self.assertEqual(problems[-1][1]['count'], 2, 'the same record raised again, not a new one')
        self.assertEqual(problems[-1][1]['ttl_s'], red_flags.SLOW_PROBLEM_TTL_S)
        self.assertEqual(self.book.flush_slow(), 0, 'nothing left to say')
        # the tickets are still kept per command: Retry with debug names one command
        self.assertEqual(len(self.book.tickets()), 12)

    def test_a_failure_is_still_an_error_line_every_time_beside_slow_ones(self):
        if red_flags.contract_report is None:
            self.skipTest('this SDK has no report contract')
        self.book.feed(TOPIC, reply(kind='slow', elapsed=2100, why='took 2100 ms'))
        self.book.feed(TOPIC, reply())
        logs = [(t, b) for t, b, r in self.sent if '/System/Log/' in t]
        self.assertEqual([b['level'] for _t, b in logs], ['error'])

    def test_a_resource_finds_its_tickets_in_any_spelling_of_the_same_box(self):
        self.book.flag('visa/Generator/33220A/DevMY1', 'TCPIP::44.44.44.170::INSTR', 'X?', {'kind': 'failed', 'why': 'w'})
        self.book.flag('visa/Power/66102A/Dev730-1', 'TCPIP::44.44.44.222::gpib7,30,1::INSTR', 'Y?', {'kind': 'failed', 'why': 'w'})
        got = self.book.tickets(resource='TCPIP0::44.44.44.170::5025::SOCKET')
        self.assertEqual([t['command'] for t in got], ['X?'])
        # behind a gateway the host is shared by every unit: only the exact box matches
        self.assertEqual([t['command'] for t in self.book.tickets(resource='TCPIP0::44.44.44.222::gpib7,30,1::INSTR')], ['Y?'])
        self.assertEqual(self.book.tickets(resource='TCPIP0::44.44.44.222::gpib7,6::INSTR'), [])

    def test_the_same_cause_bumps_one_ticket_and_keeps_the_worst(self):
        self.book.feed(TOPIC, reply(elapsed=5000))
        self.now[0] += 5
        t = self.book.feed(TOPIC, reply(elapsed=7000))
        self.now[0] += 5
        t = self.book.feed(TOPIC, reply(elapsed=6000))
        self.assertEqual((t['count'], t['worst_ms'], t['elapsed_ms'], t['last']), (3, 7000, 6000, 1010.0))
        self.assertEqual(len(self.book.tickets()), 1)

    def test_slow_and_failed_are_different_tickets(self):
        self.book.feed(TOPIC, reply(kind='failed'))
        self.book.feed(TOPIC, reply(kind='slow', elapsed=2100, why='took 2100 ms'))
        self.assertEqual(sorted(t['kind'] for t in self.book.tickets()), ['failed', 'slow'])

    def test_a_closed_ticket_stays_closed_and_the_next_flag_opens_a_new_one(self):
        first = self.book.feed(TOPIC, reply())
        closed = self.book.close(first['id'], 'recabled the meter')
        self.assertEqual((closed['status'], closed['note']), ('closed', 'recabled the meter'))
        self.assertIsNone(self.book.close(first['id']))
        second = self.book.feed(TOPIC, reply())
        self.assertNotEqual(second['id'], first['id'])
        self.assertEqual([t['id'] for t in self.book.tickets(status='open')], [second['id']])

    def test_a_retained_or_unreadable_reply_is_ignored(self):
        self.assertIsNone(self.book.feed(TOPIC, reply(), retained=True))
        self.assertIsNone(self.book.feed(TOPIC, b'not json'))


    def test_flag_direct_and_resource_filter(self):
        t = self.book.flag('visa/DMM/34401A/DevttyUSB0', 'ASRL/dev/ttyUSB0::INSTR', ':VOLT:DC?',
                           {'kind': 'timeout', 'why': 'no response after action', 'elapsed_ms': 10000})
        self.assertEqual(t['status'], 'open')
        self.assertEqual(t['kind'], 'timeout')
        tickets = self.book.tickets(resource='ASRL/dev/ttyUSB0::INSTR')
        self.assertEqual(len(tickets), 1)
        self.assertEqual(tickets[0]['resource'], 'ASRL/dev/ttyUSB0::INSTR')
        self.assertEqual(self.book.tickets(resource='OTHER::INSTR'), [])


if __name__ == '__main__':
    unittest.main()
