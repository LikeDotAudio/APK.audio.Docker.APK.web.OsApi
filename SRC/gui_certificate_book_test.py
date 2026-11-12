# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""gui_certificate's Book: the sweep, its deadline and holds, retries merged into a certificate."""

import json
import os
import tempfile
import time
import unittest

import gui_certificate as gc

from gui_certificate_fakes_test import API, DEVICE, FakePanels, FakeUnit, GUI, frames, named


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


if __name__ == '__main__':
    unittest.main()
