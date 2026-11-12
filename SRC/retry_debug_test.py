# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""retry_debug.py: the ticket's own command, once, through the gate, traced; where it failed."""

import json
import os
import tempfile
import threading
import unittest

import red_flags
import retry_debug

PREFIX = f'{red_flags.os_topics.PROTOCOLS_ROOT}/visa/Device/Switch/3235A/Dev79'


def flagged(command='OPEN 000-999', why='write error 15 — :SYSTem:ERRor? did not answer either (write error 15)'):
    flag = {'kind': 'failed', 'why': why, 'elapsed_ms': 9396, 'code': 'visa_command_failed'}
    return json.dumps({'command': command, 'resource': 'TCPIP::44.44.44.222::gpib7,9::INSTR', 'error': why,
                       'red_flag': flag}).encode()


class FakeTap:
    """The bus, as the plugin would answer: `answer(topic, payload, feed)` runs on publish."""
    sent = []

    def __init__(self, answer):
        self.answer = answer

    def __call__(self, reply_topic, trace_topic, feed):
        self.reply_topic, self.trace_topic, self.feed = reply_topic, trace_topic, feed
        return self

    def open(self):
        return self

    def publish(self, topic, payload):
        FakeTap.sent.append((topic, payload))
        threading.Thread(target=self.answer, args=(self, topic, payload)).start()

    def close(self):
        pass


def plugin_answers_write_error_15(tap, topic, payload):
    env = json.loads(payload)
    rid = env['correlation_id']
    steps = [
        {'seq': 1, 't_ms': 0.0, 'step': 'job', 'resource': 'TCPIP::44.44.44.222::gpib7,9::INSTR'},
        {'seq': 2, 't_ms': 0.4, 'step': 'host_turn', 'ok': True, 'waited_ms': 0.3},
        {'seq': 3, 't_ms': 9000.0, 'step': 'device_write', 'code': 15, 'wire': 'OPEN 000-999\\n',
         'error': 'write error 15', 'meaning': 'I/O timeout — the gateway gave up waiting on the instrument'},
        {'seq': 4, 't_ms': 9100.0, 'step': 'device_clear', 'ok': True},
    ]
    for s in steps[:3]:   # live, as the plugin says them; the rest arrive on the /Reply
        tap.feed(tap.trace_topic, json.dumps(dict(s, correlation_id=rid)).encode())
    tap.feed(f'{PREFIX}/Reply', json.dumps({'command': env['command'], 'correlation_id': 'someone-else',
                                            'error': 'not ours'}).encode())
    tap.feed(f'{PREFIX}/Reply', json.dumps({
        'command': env['command'], 'correlation_id': rid, 'error': 'write error 15 — :SYSTem:ERRor? did not answer either',
        'instrument_errors': None, 'cleared': False, 'failures_in_row': 1,
        'trace': steps + [{'seq': 5, 't_ms': 9200.0, 'step': 'verdict', 'ok': False}]}).encode())


class RetryDebugTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.book = red_flags.Tickets(database=os.path.join(self.dir.name, 'rf.sqlite'), say=lambda *_: None)
        self.book.open()
        FakeTap.sent = []

    def tearDown(self):
        self.dir.cleanup()

    def ticket(self, command='OPEN 000-999'):
        return self.book.feed(f'{PREFIX}/Reply', flagged(command))

    def test_the_book_device_names_its_write_topic(self):
        self.assertEqual(retry_debug.write_topic('visa/Switch/3235A/Dev79'), f'{PREFIX}/Write')
        self.assertIsNone(retry_debug.write_topic('gui'))

    def test_never_run_families_are_refused_and_nothing_is_sent(self):
        self.assertIsNone(retry_debug.refused_why('OPEN 000-999'))
        self.assertIsNone(retry_debug.refused_why(':MEAS:VOLT:DC?'))
        for c in (':SYSTem:SECurity:IMMediate', 'CAL:SEC:STAT OFF', 'MMEM:DEL "x"', '*SAV 1', 'SYST:COMM:LAN:IPAD "1"', ''):
            self.assertTrue(retry_debug.refused_why(c), c)
        t = self.ticket(':SYSTem:SECurity:IMMediate')
        r = retry_debug.Retry(t, tap=FakeTap(lambda *_: self.fail('sent')), book=self.book, running=False)
        doc = r.run()
        self.assertFalse(doc['ok'])
        self.assertIn('not sent', doc['verdict'])
        self.assertEqual(FakeTap.sent, [])

    def test_a_retry_sends_the_tickets_command_once_traced_and_says_where_it_failed(self):
        t = self.ticket()
        r = retry_debug.Retry(t, tap=FakeTap(plugin_answers_write_error_15), book=self.book, running=True,
                              wait_s=5)
        doc = r.run()
        self.assertEqual(len(FakeTap.sent), 1, 'once')
        topic, payload = FakeTap.sent[0]
        self.assertEqual(topic, retry_debug.capture_store.RELAY_TOPIC, 'through the gate (the relay)')
        sent = json.loads(payload)
        self.assertEqual((sent['command'], sent['device'], sent['trace'], sent['correlation_id']),
                         ('OPEN 000-999', 'visa/Switch/3235A/Dev79', True, r.id))
        visa = [s['step'] for s in doc['steps'] if s['source'] == 'visa']
        self.assertEqual(visa, ['job', 'host_turn', 'device_write', 'device_clear', 'verdict'], 'live, then the rest, each once')
        self.assertFalse(doc['ok'])
        self.assertEqual(doc['failed_at']['step'], 'device_write')
        self.assertIn('I/O timeout', doc['hints'][0])
        self.assertIn('failed again at device_write', doc['verdict'])
        self.assertEqual(doc['steps'][-1]['step'], 'verdict')
        # kept on the row
        self.assertEqual(self.book.last_retry(t['id'])['retry'], r.id)
        self.assertEqual(self.book.tickets()[0]['last_retry']['ok'], False)

    def test_direct_when_the_agent_is_down_and_a_bounce_says_the_unit_is_not_found(self):
        t = self.ticket()

        def bounce(tap, topic, payload):
            env = json.loads(payload)
            tap.feed(f'{PREFIX}/Reply', json.dumps({
                'command': env['command'], 'correlation_id': env['correlation_id'],
                'error': 'bounced: no connected resource for this device right now',
                'trace': [{'seq': 1, 'step': 'routed', 'sent': False},
                          {'seq': 2, 'step': 'verdict', 'ok': False}]}).encode())
        r = retry_debug.Retry(t, tap=FakeTap(bounce), book=self.book, running=False, wait_s=5)
        doc = r.run()
        topic, payload = FakeTap.sent[0]
        self.assertEqual(topic, f'{PREFIX}/Write')
        self.assertEqual(json.loads(payload)['trace'], True)
        self.assertIn('no connected resource', ' '.join(doc['hints']))

    def test_no_reply_says_the_relay_dropped_it(self):
        t = self.ticket()
        r = retry_debug.Retry(t, tap=FakeTap(lambda *_: None), book=self.book, running=True, wait_s=0.2,
                              relay_status=lambda: {'units': {'visa/Switch/3235A/Dev79': {'expired': 1, 'queued': 0}}})
        doc = r.run()
        self.assertIn('relay dropped it unsent', doc['verdict'])
        self.assertEqual(doc['steps'][-2]['step'], 'timeout')

    def test_start_runs_one_retry_per_ticket_and_a_missing_ticket_is_404(self):
        self.assertEqual(retry_debug.start(999, book=self.book)[1], 404)
        t = self.ticket()
        gate = threading.Event()
        doc, status = retry_debug.start(t['id'], book=self.book, tap=FakeTap(lambda *_: gate.wait(2)),
                                        running=True, wait_s=0.5)
        self.assertEqual(status, 202)
        again, status2 = retry_debug.start(t['id'], book=self.book)
        self.assertEqual((status2, again['retry']), (409, doc['retry']))
        gate.set()


if __name__ == '__main__':
    unittest.main()
