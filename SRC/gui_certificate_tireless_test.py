# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""gui_certificate: CERTIFY ALL keeps going — recover, tries, a unit put back."""

import json
import os
import tempfile
import unittest

import gui_certificate as gc

from gui_certificate_fakes_test import API, DEVICE, FakeUnit, MOD_API, Modulating


class TirelessTest(unittest.TestCase):
    """CERTIFY ALL keeps going: a mode found for one command, a few values, the answer
    back, the range kept, and the unit reset as needed (2026-11-06)."""

    def test_one_command_refused_in_this_mode_finds_the_mode_itself(self):
        unit = Modulating()
        r = gc.certify_command(unit, DEVICE, MOD_API, 'set', 'Set_Am')
        self.assertEqual(r['verdict'], 'pass', r)
        self.assertTrue(any('FUNC' in n['setting'] for n in r['needs']), r['needs'])
        self.assertEqual(unit.state['FUNC'], 'RES')          # the mode put back after
        self.assertEqual(unit.state['AM'], '0')

    def test_a_set_with_a_value_is_sent_a_few_values_between_its_ends(self):
        unit = FakeUnit()
        r = gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt')
        sent = [x['sent'] for x in r['tried']]
        self.assertEqual(sent, ['0.0', '5.0', '10.0', '15.0', '20.0'])
        self.assertTrue(all(x['agreed'] for x in r['tried']))
        self.assertEqual(r['range'], [0.0, 20.0])

    def test_test_points_span_decades_by_ratio(self):
        self.assertEqual(gc.test_points(1e-3, 1e7, n=3), [0.316, 100.0, 3.16e4])
        self.assertEqual(gc.test_points(0, 255, integer=True, n=3), [64, 128, 191])
        self.assertEqual(gc.test_points(5, 5), [])

    def test_a_488_2_register_with_no_range_is_given_the_standards(self):
        unit = FakeUnit()
        unit.state['*SRE'] = '0'
        api = json.loads(json.dumps(API))
        api['endpoints']['set']['Set_Sre'] = {'scpi': '*SRE <value>', 'arg': {'kind': 'integer'}}
        r = gc.certify_command(unit, DEVICE, api, 'set', 'Set_Sre')
        self.assertEqual(r['range_from'], 'ieee 488.2')
        self.assertEqual([x['sent'] for x in r['tried']], ['0', '191', '16', '32', '128'])
        self.assertNotIn('*SRE? MIN', unit.sent)

    def test_a_get_gives_its_answer_back(self):
        r = gc.certify_command(FakeUnit(), DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['answer'], '1.0')

    def test_the_book_keeps_min_max_and_the_answer(self):
        with tempfile.TemporaryDirectory() as d:
            book = gc.Book(database=os.path.join(d, 'c.sqlite')).open()
            unit = FakeUnit()
            book.save_try(gc.certify_command(unit, DEVICE, API, 'set', 'Set_Volt'))
            book.save_try(gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt'))
            rec = book.record('MY123')
            self.assertEqual((rec['Set_Volt']['min'], rec['Set_Volt']['max']), (0.0, 20.0))
            self.assertEqual(rec['Set_Volt']['range_from'], 'unit')
            self.assertEqual(rec['Get_Volt']['answer'], '1.0')

    def test_a_try_that_got_no_answer_keeps_the_last_real_one(self):
        # ROAD-3615, the 34401A 2026-11-06: hover read "answered timed out — instrument says: -230"
        with tempfile.TemporaryDirectory() as d:
            book = gc.Book(database=os.path.join(d, 'c.sqlite')).open()
            unit = FakeUnit()
            book.save_try(gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt'))
            real = unit.ask
            unit.ask = lambda c, timeout=None: ({'command': c, 'error': 'timed out — instrument says: -230,"Data stale"'}
                                                if c == 'VOLT?' else real(c, timeout))
            r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
            self.assertEqual(r['verdict'], 'fail')
            self.assertNotIn('answer', r)
            r['finished'] += 1
            book.save_try(r)
            # a try kept before the fix: its error text stored as the answer
            old = dict(r, finished=r['finished'] + 1, answer=r['why'])
            book.save_try(old)
            rec = book.record('MY123')['Get_Volt']
            self.assertEqual((rec['last'], rec['answer']), ('fail', '1.0'))
            # a fail whose reading came back is still what the unit said
            unit.state['VOLT'] = 'abc'
            unit.ask = real
            r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
            r['finished'] += 10
            book.save_try(r)
            self.assertEqual(book.record('MY123')['Get_Volt']['answer'], 'abc')

    def test_a_fetch_with_no_fresh_reading_is_triggered_and_asked_again(self):
        # ROAD-3741, the 4263A 2026-11-12: :FETCh? straight after *TST? said -230 | -420
        unit = FakeUnit()
        real, calls = unit.ask, []
        def ask(c, timeout=None):
            calls.append(c)
            if c == 'VOLT?' and calls.count('VOLT?') == 1:
                return {'command': c, 'error': 'read error 15 — instrument says: -230,"Data corrupt" | -420,"Query UNTERMINATED"'}
            return real(c, timeout)
        unit.ask = ask
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'pass', r.get('why'))
        self.assertEqual(r['answer'], '1.0')
        self.assertIn(':TRIG', calls)                     # :INIT, :TRIG, *OPC? — never *TRG
        self.assertLess(calls.index(':TRIG'), len(calls) - 1 - calls[::-1].index('VOLT?'))
        self.assertTrue(any('-230' in n for n in r['test'].get('notes', [])))

    def test_a_fetch_still_stale_after_a_fresh_reading_fails(self):
        unit = FakeUnit()
        real = unit.ask
        unit.ask = lambda c, timeout=None: ({'command': c, 'error': 'timed out — instrument says: -230,"Data stale"'}
                                            if c == 'VOLT?' else real(c, timeout))
        r = gc.certify_command(unit, DEVICE, API, 'get', 'Get_Volt')
        self.assertEqual(r['verdict'], 'fail')
        self.assertEqual(unit.sent.count(':TRIG'), 1)

    def test_a_reset_settles_on_opc_before_its_error_queue_is_asked(self):
        unit = FakeUnit()
        r = gc.certify_command(unit, DEVICE, API, 'do', 'Reset_Device')
        self.assertEqual(r['verdict'], 'pass', r.get('why'))
        i = unit.sent.index('*RST')
        self.assertEqual(unit.sent[i + 1], '*OPC?')

    def test_the_shmoo_log_is_saved_as_it_goes_and_kept_whole(self):
        with tempfile.TemporaryDirectory() as d:
            book = gc.Book(database=os.path.join(d, 'c.sqlite')).open()
            run = {'serial': 'MY123', 'model': 'M1', 'started': 1.0, 'entries': [{'command': 'Set_Volt'}]}
            rid = book.save_run(run)
            run['entries'].append({'reset': 1, 'ok': True})
            run.update(finished=2.0, summary='all settled')
            self.assertEqual(book.save_run(run, rid), rid)
            self.assertEqual([r['id'] for r in book.shmoo_runs('MY123')], [rid])
            self.assertEqual(len(book.run_log(rid)['entries']), 2)
            self.assertEqual(book.shmoo_runs('MY123')[0]['summary'], 'all settled')

    def test_recover_resets_clears_and_proves_the_unit_in_step(self):
        unit = FakeUnit()
        unit.state['VOLT'] = '7.0'
        unit.errors.append('-113,"Undefined header"')
        r = gc.recover(unit, DEVICE)
        self.assertTrue(r['ok'], r)
        self.assertEqual(unit.sent[:4], ['*CLS', '*RST', '*OPC?', '*CLS'])
        self.assertEqual(unit.state['VOLT'], '0.0')
        self.assertEqual(unit.errors, [])

    def test_a_gentle_recover_clears_but_never_resets(self):
        unit = FakeUnit()
        unit.state['VOLT'] = '7.0'
        r = gc.recover(unit, DEVICE, gentle=True)
        self.assertTrue(r['ok'], r)
        self.assertNotIn('*RST', unit.sent)
        self.assertEqual(unit.state['VOLT'], '7.0')

    def test_recover_says_so_when_the_unit_answers_as_someone_else(self):
        r = gc.recover(FakeUnit(serial='OTHER'), DEVICE)
        self.assertFalse(r['ok'])
        self.assertIn('MY123', r['why'])

    def test_recover_never_sends_a_step_off_the_allowlist(self):
        # recover() reads RECOVER_SEQUENCE from its own module (gui_certificate/certify.py)
        old = gc.certify.RECOVER_SEQUENCE
        gc.certify.RECOVER_SEQUENCE = ('*CLS', ':SYSTem:SECurity:IMMediate', '*RST')
        try:
            unit = FakeUnit()
            gc.recover(unit, DEVICE)
            self.assertNotIn(':SYSTem:SECurity:IMMediate', unit.sent)
        finally:
            gc.certify.RECOVER_SEQUENCE = old


if __name__ == '__main__':
    unittest.main()
