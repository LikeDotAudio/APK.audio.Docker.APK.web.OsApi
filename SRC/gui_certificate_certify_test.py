# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""gui_certificate.certify_command: the instrument page's Certify button, one command again and again."""

import json
import os
import tempfile
import unittest

import gui_certificate as gc

from gui_certificate_fakes_test import API, DEVICE, FakeUnit, GUI, frames, run


class CertifyOneCommandTest(unittest.TestCase):
    """The instrument page's Certify button: one command, one try, again and again."""

    def test_a_set_is_taken_to_the_units_min_and_max_and_put_back_every_try(self):
        unit = FakeUnit()
        for _ in range(3):
            r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
            self.assertEqual(r['verdict'], 'pass', r)
            self.assertEqual(r['test']['range'], [0.0, 20.0])
            self.assertEqual(unit.state['VOLT'], '1.0')

    def test_a_range_the_metal_refuses_fails_with_why(self):
        unit = FakeUnit(limits={'VOLT': (0.0, 5.0)})
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        self.assertEqual(r['verdict'], 'fail')
        self.assertIn('20', r['why'])

    def test_an_earlier_error_left_in_the_queue_is_not_this_tries_fault(self):
        unit = FakeUnit()
        unit.errors.append('-113,"Undefined header"')
        self.assertEqual(gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')['verdict'], 'pass')

    def test_hardware_missing_is_an_option_not_fitted_not_a_failure(self):
        # The 66102A at gpib7,30,1 asked OUTP:REL? (no relay connector), 2026-11-07.
        class NoRelay(FakeUnit):
            def one(self, c):
                if c.upper() == 'VOLT?':
                    return {'error': 'read error 15 — instrument says: -241,"Hardware missing" | -420,"Query UNTERMINATED"'}
                return super().one(c)
        r = gc.certify_command(NoRelay(), DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'absent', r)
        self.assertNotIn('disconnected', r)
        self.assertIn('not fitted', r['why'])
        self.assertIn('-241', r['why'])

    def test_a_real_failure_is_never_softened_to_not_fitted(self):
        run = gc.Run('x', DEVICE, [], API, [], FakeUnit())
        t = run.new_test('Get_Volt', 'get', 'Get_Volt')
        run.fail(t, 'does not parse as NR3')
        run.fail(t, '-241,"Hardware missing"')
        self.assertEqual((t['verdict'], t['why']), ('fail', 'does not parse as NR3'))
        t2 = run.new_test('Get_Volt', 'get', 'Get_Volt')
        run.fail(t2, '-241,"Hardware missing"')
        run.fail(t2, 'error queue: -113,"Undefined header"')
        self.assertEqual((t2['verdict'], t2['why']), ('fail', 'error queue: -113,"Undefined header"'))

    def test_outputs_are_switched_off_for_a_set_and_put_back(self):
        unit = FakeUnit()
        unit.state['OUTP'] = '1'
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertLess(unit.sent.index('OUTP OFF'), unit.sent.index('VOLT 20.0'))
        self.assertEqual(unit.state['OUTP'], '1')

    def test_an_action_off_the_allowlist_is_never_run(self):
        unit = FakeUnit()
        r = gc.certify_command(unit, DEVICE, API, 'do', 'Sanitize')
        self.assertEqual(r['verdict'], 'withheld')
        self.assertNotIn(':SYSTem:SECurity:IMMediate', unit.sent)

    def test_a_silent_unit_times_out_and_still_gets_its_value_put_back(self):
        unit = FakeUnit()
        now = [0.0]
        real = unit.ask

        def slow(command, timeout=None):
            now[0] += 10                         # every ask costs 10 s of the try's clock
            return real(command, timeout)
        unit.ask = slow
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt', clock=lambda: now[0],
                               reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertIn('45 s', r['why'])
        self.assertEqual(unit.state['VOLT'], '1.0')

    def test_a_hung_try_says_disconnected_and_the_put_back_keeps_to_its_budget(self):
        unit = FakeUnit()
        now = [0.0]
        real = unit.ask
        unit.ask = lambda c, timeout=None: (now.__setitem__(0, now[0] + 10), real(c, timeout))[1]
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt', clock=lambda: now[0],
                               reply_s=8, try_s=45, putback_s=10)
        self.assertTrue(r.get('disconnected'))
        self.assertLessEqual(now[0], 45 + 10 + 10)

    def test_a_declared_unit_failing_is_expected_and_never_disconnected(self):
        unit = FakeUnit(limits={'VOLT': (0.0, 5.0)})
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt', declared=True)
        self.assertEqual((r['verdict'], r['failed_as']), ('expected', 'fail'))
        self.assertNotIn('disconnected', r)
        self.assertTrue(gc.is_declared({'status': 'declared'}))
        self.assertTrue(gc.is_declared({'always_on': '1'}))
        self.assertFalse(gc.is_declared({'status': 'identified'}))

    def test_no_reply_at_all_is_hung_and_disconnects(self):
        unit = FakeUnit()
        unit.ask = lambda c, timeout=None: {'command': c, 'error': f'no reply within {timeout:g} s'}
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Read_IDN', reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertTrue(r['disconnected'])
        self.assertIn('hung', r['why'])

    def test_silent_before_the_command_is_not_sent_and_not_its_fault(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'error': f'no reply within {timeout:g} s'}
                                            if c == '*IDN?' else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertTrue(r['not_sent'] and r['disconnected'])
        self.assertIn('before Get_Volt was sent', r['why'])
        self.assertNotIn('VOLT?', unit.sent)

    def test_a_command_that_hangs_once_sent_is_its_own_timeout(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'error': f'no reply within {timeout:g} s'}
                                            if c == 'VOLT?' else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', reply_s=8, try_s=45)
        self.assertEqual(r['verdict'], 'timeout')
        self.assertNotIn('not_sent', r)

    def test_a_self_test_may_take_30_s_and_is_not_hung(self):
        api = {'endpoints': {**API['endpoints'], 'get': {**API['endpoints']['get'],
               'Get_Tst': {'scpi': '*TST?', 'returns': {'type': 'NR1'}}}}}
        unit = FakeUnit()
        unit.state['*TST'] = '+0'
        now, seen = [0.0], []

        def ask(c, timeout=None):
            seen.append((c, timeout))
            if c == '*TST?':
                now[0] += 30                     # the self-test runs 30 s
                return {'command': c, 'raw': '+0'}
            now[0] += 0.1
            if c == '*IDN?':
                return {'command': c, 'raw': 'ACME,M1,MY123,1.2.3'}
            return {'command': c, 'raw': '+0,"No error"'} if 'ERR' in c.upper() else {'command': c, 'raw': '1'}
        unit.ask = ask
        r = gc.certify_command(unit, DEVICE, api, 'get', 'Get_Tst', clock=lambda: now[0], reply_s=8, try_s=45,
                               slow=':DATA?, WAV, *TST'.split(','), slow_reply_s=35, slow_try_s=55)
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertEqual(dict(seen)['*TST?'], 35)
        self.assertLessEqual(dict(seen)[':SYSTem:ERRor?'], 8)

    def test_late_answers_are_flushed_before_a_try_and_noted(self):
        unit = FakeUnit()
        late = ['+0', '1']
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'raw': late.pop(0)} if late and c == '*IDN?'
                                            else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertIn('flushed 2 late answer(s) first: +0, 1', r['test']['notes'][0])

    def test_a_link_never_in_step_is_not_tested_and_disconnects(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: {'command': c, 'raw': '+0'} if c == '*IDN?' else real(c, timeout)
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        self.assertEqual(r['verdict'], 'desync')
        self.assertTrue(r['disconnected'])
        self.assertNotIn('VOLT? MAX', unit.sent)

    def test_each_ask_waits_no_longer_than_the_reply_limit(self):
        seen = []
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: (seen.append(timeout), real(c))[1]
        gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', reply_s=8, try_s=45)
        self.assertTrue(seen and max(seen) <= 8)

    def test_the_tables_own_before_is_made_first_and_put_back(self):
        # 33220A, 2026-11-11: PWM:DEViation:DCYCle's range means something only under FUNCtion PULSe.
        class Unit(FakeUnit):
            def one(self, c):
                if c.upper().startswith('VOLT ') and self.state['FUNC'] != 'RES':
                    self.errors.append('-221,"Settings conflict"')
                    return None
                return super().one(c)
        api = json.loads(json.dumps(API))
        unit = Unit()
        self.assertEqual(gc.certify_command(unit, DEVICE, api, 'set', 'Set_Volt')['verdict'], 'fail')
        api['endpoints']['set']['Set_Volt']['arg']['before'] = [':FUNC RES']
        unit = Unit()
        out = gc.certify_command(unit, DEVICE, api, 'set', 'Set_Volt')
        self.assertEqual(out['verdict'], 'pass', out.get('why'))
        self.assertIn(':FUNC RES', unit.sent)
        self.assertEqual(unit.state['FUNC'], 'VOLT', 'the function is put back after the try')
        # an output can never be a table's "first"
        api['endpoints']['set']['Set_Volt']['arg']['before'] = ['OUTP ON']
        unit = Unit()
        gc.certify_command(unit, DEVICE, api, 'set', 'Set_Volt')
        self.assertNotIn('OUTP ON', unit.sent)

    def test_a_stored_partial_with_only_policy_withheld_reads_back_as_certified(self):
        cert = run(FakeUnit(), gui=GUI + frames(('do', 'Calibrate')), allow_outputs=True)
        cert['verdict'] = 'partial'                      # what an older rule stored
        self.assertEqual(gc.rejudged(cert)['verdict'], 'certified')
        self.assertEqual(cert['verdict_was'], 'partial')
        off = run(FakeUnit(), gui=GUI + frames(('do', 'Calibrate')), allow_outputs=False)
        self.assertEqual(gc.judge(off), 'partial', 'an output left off can still be proven: still partial')

    def test_a_command_withheld_by_policy_does_not_keep_the_tries_rule_from_unlocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            unit = FakeUnit()
            frames_ = GUI + frames(('do', 'Calibrate'))
            sdk = 'sdkX'
            for v, c in gc.gui_commands(frames_):
                r = gc.certify_command(unit, DEVICE, API, v, c, allow_outputs=True)
                r['sdk_hash'] = sdk
                book.save_try(r)
            self.assertEqual(book.record('MY123')['Calibrate']['last'], 'withheld')
            self.assertIsNone(book.tries_why(DEVICE, frames_, sdk))

    def test_every_try_is_kept_on_the_units_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            unit = FakeUnit()
            for _ in range(2):
                book.save_try(gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt'))
            unit.limits = {'VOLT': (0.0, 5.0)}
            book.save_try(gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt'))
            self.assertEqual(book.tries('MY123', 'Set_Volt'), {'pass': 2, 'fail': 1})
            rec = book.record('MY123')['Set_Volt']
            self.assertEqual((rec['last'], rec['counts']), ('fail', {'pass': 2, 'fail': 1}))

    def test_clear_failures_sets_them_aside_and_keeps_them(self):
        # owner 2026-11-11: CLEAR FAILURES on the instrument page — a command that only ever
        # failed reads never certified again; one that passed before its failures reads the pass
        with tempfile.TemporaryDirectory() as tmp:
            now = [10.0]
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite'), clock=lambda: now[0]).open()
            row = {'verb': 'set', 'serial': 'MY123', 'model': '4263A', 'resource': 'R'}
            book.save_try({**row, 'finished': 1.0, 'command': 'Set_Curr', 'verdict': 'fail'})
            book.save_try({**row, 'finished': 2.0, 'command': 'Set_Curr', 'verdict': 'timeout'})
            book.save_try({**row, 'finished': 3.0, 'command': 'Get_Read', 'verdict': 'pass'})
            book.save_try({**row, 'finished': 4.0, 'command': 'Get_Read', 'verdict': 'fail'})
            book.save_try({**row, 'finished': 5.0, 'command': 'Set_Lim', 'verdict': 'withheld'})
            self.assertEqual(book.clear_failures('MY123', '4263A', 'R'), 3)
            rec = book.record('MY123', '4263A', 'R')
            self.assertNotIn('Set_Curr', rec)
            self.assertEqual((rec['Get_Read']['last'], rec['Get_Read']['counts']), ('pass', {'pass': 1}))
            self.assertEqual(rec['Set_Lim']['last'], 'withheld')
            self.assertEqual(book.tries('MY123', 'Get_Read'), {'pass': 1})
            book.save_try({**row, 'finished': 11.0, 'command': 'Set_Curr', 'verdict': 'fail'})
            self.assertEqual(book.record('MY123', '4263A', 'R')['Set_Curr']['counts'], {'fail': 1})
            with book.lock:
                kept = book.db.execute('SELECT COUNT(*) FROM command_tries').fetchone()[0]
            self.assertEqual(kept, 6)                                   # nothing deleted

    def test_serial_0_is_no_identity_the_units_are_kept_apart(self):
        # 2026-11-07: a 66104A, a 66102A and two 34401As all answer serial 0, and the
        # 66104A's *ESR? showed "2 fail, 3 pass" — the 34401A's fails among them
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            row = {'finished': 1.0, 'verb': 'get', 'command': 'Get_Esr', 'serial': '0'}
            book.save_try({**row, 'model': '34401A', 'resource': 'ASRL/dev/ttyUSB1::INSTR', 'verdict': 'fail'})
            book.save_try({**row, 'model': '66102A', 'resource': 'TCPIP::h::gpib7,30,1::INSTR', 'verdict': 'pass'})
            book.save_try({**row, 'model': '66104A', 'resource': 'TCPIP::h::gpib7,30,5::INSTR', 'verdict': 'pass'})
            self.assertEqual(book.tries('0', 'Get_Esr', '66104A', 'TCPIP::h::gpib7,30,5::INSTR'), {'pass': 1})
            rec = book.record('0', '34401A', 'ASRL/dev/ttyUSB1::INSTR')
            self.assertEqual(rec['Get_Esr']['counts'], {'fail': 1})
            self.assertEqual(book.tries('MY123', 'Get_Esr'), {})       # a real serial is still the key

    def test_the_same_model_shares_what_this_unit_never_tried(self):
        # owner 2026-11-07: the two 66104As on the 66000A mainframe — what one is certified
        # on, the other shows as certified; another model's results never cross over
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            row = {'verb': 'get', 'serial': '0', 'model': '66104A'}
            four, five = 'TCPIP::h::gpib7,30,4::INSTR', 'TCPIP::h::gpib7,30,5::INSTR'
            book.save_try({**row, 'finished': 1.0, 'command': 'Get_Volt', 'resource': four, 'verdict': 'fail'})
            book.save_try({**row, 'finished': 2.0, 'command': 'Get_Volt', 'resource': four, 'verdict': 'pass'})
            book.save_try({**row, 'finished': 3.0, 'command': 'Get_Esr', 'resource': four, 'verdict': 'pass'})
            book.save_try({**row, 'finished': 4.0, 'command': 'Get_Esr', 'resource': five, 'verdict': 'fail'})
            book.save_try({**row, 'finished': 5.0, 'command': 'Get_Curr', 'model': '66102A',
                           'resource': 'TCPIP::h::gpib7,30,1::INSTR', 'verdict': 'pass'})
            rec = book.record('0', '66104A', five)
            self.assertEqual((rec['Get_Volt']['last'], rec['Get_Volt']['counts']), ('pass', {'fail': 1, 'pass': 1}))
            self.assertEqual(rec['Get_Volt']['inherited'], {'serial': '0', 'resource': four})
            self.assertEqual(rec['Get_Esr']['last'], 'fail')              # its own try wins
            self.assertNotIn('inherited', rec['Get_Esr'])
            self.assertNotIn('Get_Curr', rec)                             # another model's never crosses
            self.assertEqual(book.tries('0', 'Get_Volt', '66104A', five), {})   # its own tally stays its own

    def test_serial_0_needs_the_model_to_be_in_step(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'raw': 'HEWLETT-PACKARD,66102A,0,A.00.07'}
                                            if c == '*IDN?' else real(c, timeout))
        r = gc.certify_command(unit, {**DEVICE, 'serial': '0', 'model': '66104A'}, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'desync')
        r = gc.certify_command(unit, {**DEVICE, 'serial': '0', 'model': '66102A'}, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'pass', r)

    def test_the_record_says_whether_the_latest_try_had_outputs_allowed(self):
        # after a reload the page's hover reads this from the book, not from its own tries
        with tempfile.TemporaryDirectory() as tmp:
            book = gc.Book(database=os.path.join(tmp, 'c.sqlite')).open()
            unit = FakeUnit()
            old = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')   # a try from before ROAD-3607
            book.save_try(old)
            self.assertNotIn('allow_outputs', book.record('MY123')['Get_Volt'])
            for allow in (True, False):
                r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt', allow_outputs=allow)
                r['allow_outputs'] = allow                                   # as the page's handler keeps it
                book.save_try(r)
                self.assertIs(book.record('MY123')['Get_Volt']['allow_outputs'], allow)
            old['finished'] += 1000
            book.save_try(old)                                               # latest try says nothing
            self.assertNotIn('allow_outputs', book.record('MY123')['Get_Volt'])


if __name__ == '__main__':
    unittest.main()
