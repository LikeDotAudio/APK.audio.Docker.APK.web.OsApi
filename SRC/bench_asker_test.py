# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""bench_asker.py: a Tests page asks only while open, one plain qualified query at a time, and a press is proven by the units."""

import json
import unittest

import bench_asker as ba
import os_topics
import power_bench as pb

ROOT = ba.DEVICE_ROOT
PAGES = {'Power': [('Power', ['module_settings']), ('Load', ['Measure_All', 'Get_Inp_Stat'])],
         'Multimeter': [('DMM', ['meter_reading'])]}
MODULES = [('66101A', 'Dev730-0'), ('66102A', 'Dev730-1'), ('66102A', 'Dev730-2'), ('66103A', 'Dev730-3'),
           ('66104A', 'Dev730-4'), ('66104A', 'Dev730-5'), ('66104A', 'Dev730-6'), ('66104A', 'Dev730-7')]
# What each model answered ALONE on the bench (nab_known ok=1). STAT:OPER:COND? is
# deliberately missing: the 66101A/66102A never answered it alone, so it is never asked.
SUPPLY_OK = {'VOLT?', 'CURR?', 'OUTP?', 'MEAS:VOLT?', 'MEAS:CURR?'}
QUALIFIED = {m: SUPPLY_OK for m, _ in MODULES}
QUALIFIED['6060B'] = {'MODE?', 'MEAS:VOLT?', 'MEAS:CURR?', 'MEAS:POW?', 'INP:STAT?', 'CURR?'}
QUALIFIED['34401A'] = {'FUNC?', 'READ?'}


class Clock:
    def __init__(self, t=1794446000.0):
        self.t = t

    def __call__(self):
        return self.t


class BenchAskerTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sent = []                      # (device, command, by, ttl, id)
        self.published = []                 # (topic, payload, retain)
        self.refused = {}
        self.qualified = {k: set(v) for k, v in QUALIFIED.items()}
        self.bench = pb.Bench(clock=self.clock)

        def write_to(device, command, by, ttl_s=None, correlation_id=None):
            self.sent.append((device, command, by, ttl_s, correlation_id))
            return 'gate', json.dumps({'device': device, 'command': command, 'correlation_id': correlation_id})

        self.asker = ba.Asker(clock=self.clock, publish=lambda t, p, r: self.published.append((t, p, r)),
                              write_to=write_to, pages=PAGES, refused=lambda m: self.refused.get(m, set()),
                              qualified=lambda m: self.qualified.get(m, set()),
                              on_reading=lambda *a: self.bench.heard(*a))

    # -- helpers
    def present(self, family, model, dev, verified_ago=5, reachable=1, resource=None):
        self.asker.on_message(f'{ROOT}/{family}/{model}/{dev}', json.dumps(
            {'connected': 1, 'reachable': reachable, 'verified_at': self.clock() - verified_ago,
             'resource': resource or f'TCPIP::x::{dev}::INSTR'}), retained=True)

    def open_page(self, page='Power'):
        self.asker.on_message(os_topics.test_bench('incoming', 'open', page), json.dumps({'at': self.clock()}))

    def reply(self, raw=None, error=None, **extra):
        sent = self.asker.inflight
        family, model, dev = sent['key']
        env = {'command': sent['command'], 'correlation_id': sent['id'], **extra}
        if raw is not None:
            env['raw'] = raw
        if error is not None:
            env['error'] = error
        self.asker.on_message(f'{ROOT}/{family}/{model}/{dev}/Reply', json.dumps(env))

    def step(self, seconds=ba.GAP_S, page='Power'):
        self.clock.t += seconds
        self.open_page(page)
        return self.asker.tick()

    def press(self, group, name, value, retained=False):
        self.asker.on_message(os_topics.test_bench('Device', group, 'Control', name),
                              json.dumps({'value': value, 'full_id': 'page'}), retained=retained)

    def usable(self, group):
        return self.asker.usable[group]

    def mainframe(self):
        for model, dev in MODULES:
            self.present('Power', model, dev, resource=f'TCPIP::44.44.44.222::gpib7,30,{dev[-1]}::INSTR')

    def answer_everything(self, answers, rounds):
        """Answer each single by its query until `rounds` exchanges went out."""
        for _ in range(rounds):
            if self.asker.inflight is None:
                self.step()
            if self.asker.inflight is None:
                continue
            self.reply(answers.get(self.asker.inflight['command'], '0'))

    # -- the silent bench
    def test_a_closed_page_asks_nothing(self):
        self.mainframe()
        for _ in range(50):
            self.clock.t += 1
            self.asker.tick()
        self.assertEqual(self.sent, [])

    def test_a_page_not_heard_for_open_fresh_s_stops_asking(self):
        self.present('Power', '66102A', 'Dev730-1')
        self.open_page()
        self.assertIsNotNone(self.asker.tick())
        self.reply('+5.0')
        self.clock.t += ba.OPEN_FRESH_S + 1
        self.assertIsNone(self.asker.tick())
        self.assertEqual(len(self.sent), 1)

    # -- one plain query per exchange, one exchange at a time
    def test_a_stack_is_never_sent_only_its_qualified_parts_alone(self):
        self.present('Power', '66101A', 'Dev730-0')
        self.open_page()
        self.answer_everything({}, 12)
        asked = [s[1] for s in self.sent]
        self.assertFalse([c for c in asked if ';' in c], asked)
        self.assertEqual(set(asked), {'VOLT?', ':CURR?', ':OUTP?', ':MEAS:VOLT?', ':MEAS:CURR?'})
        self.assertNotIn(':STAT:OPER:COND?', asked)            # never answered alone: never asked
        with self.assertRaises(ValueError):
            self.asker._send(('Power', '66101A', 'Dev730-0'), 'VOLT?;:CURR?')

    def test_an_unqualified_model_is_asked_nothing_and_says_why(self):
        self.qualified['66101A'] = set()
        self.present('Power', '66101A', 'Dev730-0')
        self.open_page()
        self.assertIsNone(self.asker.tick())
        self.assertIn('not qualified alone', self.asker.singles('66101A', 'module_settings')[1])

    def test_eight_modules_on_one_address_are_asked_one_at_a_time(self):
        self.mainframe()
        self.open_page()
        self.asker.tick()
        for _ in range(20):                          # no answer yet: nothing else goes out
            self.step(0.5)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][:3], ('visa/Power/66101A/Dev730-0', 'VOLT?', 'test-bench'))
        self.assertTrue(self.sent[0][4].startswith('test-bench-'))
        self.reply('+5.0')
        self.assertIsNone(self.asker.tick())         # the gap after an answer
        self.answer_everything({}, 60)
        self.assertEqual({s[0] for s in self.sent}, {f'visa/Power/{m}/{d}' for m, d in MODULES})

    def test_another_askers_reply_is_not_this_ones_answer(self):
        self.present('Power', '66102A', 'Dev730-1')
        self.open_page()
        self.asker.tick()
        self.asker.on_message(f'{ROOT}/Power/66102A/Dev730-1/Reply', json.dumps(
            {'command': self.asker.inflight['command'], 'correlation_id': 'certify-7', 'raw': '1'}))
        self.assertIsNotNone(self.asker.inflight)

    def test_no_answer_is_given_up_after_patience_and_the_unit_rests(self):
        self.present('Power', '66102A', 'Dev730-1')
        self.open_page()
        self.asker.tick()
        self.clock.t += ba.PATIENCE_S + 1
        self.open_page()
        self.asker.tick()
        self.assertIsNone(self.asker.inflight)
        self.step()
        self.assertEqual(len(self.sent), 1)          # the whole unit rests BACKOFF_S
        self.assertIn('no answer', self.asker.results[('Power', '66102A', 'Dev730-1', 'module_settings')]['error'])

    def test_a_silent_mainframe_rests_all_its_modules_at_once(self):
        self.mainframe()
        self.present('Load', '6060B', 'Dev723', resource='TCPIP::44.44.44.222::gpib7,23::INSTR')
        self.open_page()
        self.asker.tick()
        self.reply(error='write error 15 — the instrument is not answering')
        self.answer_everything({}, 8)
        self.assertEqual([s[0] for s in self.sent if s[0].startswith('visa/Power')], ['visa/Power/66101A/Dev730-0'])
        self.assertTrue(all(s[0] == 'visa/Load/6060B/Dev723' for s in self.sent[1:]))

    # -- what may be asked
    def test_a_dead_unit_is_not_asked(self):
        self.present('Power', '66102A', 'Dev730-1', verified_ago=ba.TRUST_S + 1)
        self.present('Power', '66103A', 'Dev730-3', reachable=0)
        self.open_page()
        self.assertIsNone(self.asker.tick())

    def test_only_pure_verified_unrefused_queries_are_asked(self):
        a = self.asker
        self.assertIsNotNone(a.askable('6060B', 'Measure_All')[0])
        self.assertIsNone(a.askable('54641D', 'Get_Time_Stats_CH1')[0])      # <source> to fill
        self.assertIsNone(a.askable('54641D', 'Get_Waveform_Data')[0])       # a block dump
        self.assertIsNone(a.askable('34401A', 'Read_Error')[0])              # reading clears the queue
        self.assertIsNone(a.askable('66102A', 'Nothing_Such')[0])
        self.refused['6060B'] = {'MODE?'}
        self.assertIn('refused MODE?', a.askable('6060B', 'Measure_All')[1])

    def test_a_command_error_makes_that_query_a_loser_never_asked_again(self):
        self.present('Load', '6060B', 'Dev723')
        self.open_page()
        self.asker.tick()
        self.assertEqual(self.asker.inflight['command'], 'MODE?')
        self.reply(error='-113,"Undefined header"')
        self.assertIn(('6060B', 'MODE?'), self.asker.losers)
        self.answer_everything({}, 10)
        self.assertEqual([s[1] for s in self.sent].count('MODE?'), 1)

    def test_a_meter_in_local_is_told_remote_once_a_minute(self):
        self.present('DMM', '34401A', 'DevttyUSB0')
        self.open_page('Multimeter')
        self.asker.tick()
        self.assertEqual(self.asker.inflight['command'], 'FUNCtion?')
        self.reply('"VOLT"')
        self.step(page='Multimeter')
        self.assertEqual(self.asker.inflight['command'], ':READ?')
        self.reply(error='x', instrument_errors=['+550,"Command not allowed in local"'])
        self.step(page='Multimeter')
        self.assertEqual(self.sent[-1][1], 'SYST:REM')
        self.reply(None, done=True)
        self.step(page='Multimeter')
        self.reply('"VOLT"')
        self.step(page='Multimeter')
        self.assertEqual(self.sent[-1][1], ':READ?')
        self.reply('+1.00199800E-03')
        row = self.asker.table('Multimeter')[0]
        self.assertEqual(row['status'], 'ANSWERED')
        self.assertIn('value +1.00199800E-03', row['answer'])

    # -- the answers fill the Power tables
    def test_the_singles_fill_the_psu_row_and_the_plot(self):
        self.present('Power', '66102A', 'Dev730-1')
        self.bench.feed(f'{ROOT}/Power/66102A/Dev730-1', json.dumps({'verified_at': self.clock(), 'notes': 'Module 20V / 7.5A (150W)'}))
        self.open_page()
        self.answer_everything({'VOLT?': '+1.2E+1', ':CURR?': '+1.0', ':OUTP?': '1',
                                ':MEAS:VOLT?': '+1.19990E+1', ':MEAS:CURR?': '+5.0000E-1'}, 5)
        row = self.bench.tables()[pb.PSU_TABLE][0]
        self.assertEqual((row['measured_v'], row['measured_a'], row['output'], row['_row_state']),
                         ('11.9990 V', '0.50000 A', 'ON', 'online'))
        trend = [json.loads(p) for t, p, r in self.published if t.endswith('/Dev730-1/power_w')]
        self.assertAlmostEqual(trend[-1]['value'], 5.9995)

    def test_the_tables_are_where_a_frame_listens(self):
        # A frame subscribes to Gui/# and System/#; APK.audio/Tests/… reached no page.
        self.assertTrue(pb.PSU_TABLE.startswith('APK.audio/System/'))
        self.assertTrue(pb.LOAD_TABLE.startswith('APK.audio/System/'))

    # -- the controls
    def test_a_retained_or_closed_page_press_sends_nothing(self):
        self.mainframe()
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Output', True)          # page closed
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Output', True, retained=True)
        self.assertFalse(self.asker.jobs)
        self.assertFalse(self.usable(ba.SUPPLY_GROUP)['ok'])

    def test_output_fans_out_to_every_module_and_is_proven_by_read_back(self):
        self.mainframe()
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Output', True)
        self.assertFalse(self.asker.jobs, 'not linked yet: the master drives nothing')
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Output', True)
        self.assertEqual(self.usable(ba.SUPPLY_GROUP)['label'], 'SENDING')
        for i in range(16):
            self.step()
            cmd = self.asker.inflight['command']
            if i % 2 == 0:
                self.assertEqual(cmd, 'OUTP ON')
                self.reply(None, done=True)
            else:
                self.assertEqual(cmd, ':OUTP?')                         # one plain read-back
                self.assertFalse(self.usable(ba.SUPPLY_GROUP)['ok'])     # not until the last
                self.reply('1')
        self.assertEqual([s[1] for s in self.sent[::2]], ['OUTP ON'] * 8)
        self.assertTrue(self.usable(ba.SUPPLY_GROUP)['ok'], self.usable(ba.SUPPLY_GROUP))

    def test_a_read_back_that_disagrees_is_not_proven(self):
        self.present('Power', '66102A', 'Dev730-1')
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Voltage', 5)
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'VOLT 5')
        self.reply(None, done=True)
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'VOLT?')
        self.reply('+0.0')
        self.assertEqual(self.usable(ba.SUPPLY_GROUP)['label'], 'NOT PROVEN')

    def test_a_press_with_no_qualified_read_back_is_not_sent(self):
        self.qualified['66102A'] = {'MEAS:VOLT?'}
        self.present('Power', '66102A', 'Dev730-1')
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Voltage', 5)
        self.assertFalse(self.asker.jobs)
        self.assertIn('qualified alone', self.usable(ba.SUPPLY_GROUP)['why'])

    def test_a_refused_write_stops_the_gang_and_says_who(self):
        self.mainframe()
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Current', 0.5)
        self.step()
        self.reply(error='-222,"Data out of range"')
        self.step()
        self.assertEqual([s[1] for s in self.sent if s[1].startswith('CURR ')], ['CURR 0.5'])   # nobody else got it
        self.assertEqual(self.usable(ba.SUPPLY_GROUP)['label'], 'NO REACTION')
        self.assertIn('Dev730-0', self.usable(ba.SUPPLY_GROUP)['why'])

    def test_a_gang_level_one_module_cannot_take_is_refused_whole(self):
        self.mainframe()
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Voltage', 24)                      # the 66101A stops at 8 V
        self.assertFalse(self.asker.jobs)
        self.assertIn('66101A', self.usable(ba.SUPPLY_GROUP)['why'])

    def test_unlinked_master_controls_drive_nothing(self):
        self.mainframe()
        self.open_page()
        self.press(ba.SUPPLY_GROUP, 'Link', True)
        self.press(ba.SUPPLY_GROUP, 'Link', False)
        self.press(ba.SUPPLY_GROUP, 'Output', True)
        self.assertFalse(self.asker.jobs)
        self.assertEqual(self.usable(ba.SUPPLY_GROUP)['label'], 'INDIVIDUAL')

    def test_a_load_setpoint_follows_its_mode_and_needs_it_known(self):
        self.present('Load', '6060B', 'Dev723')
        self.open_page()
        self.press('Load-1', 'Setpoint', 1.5)
        self.assertFalse(self.asker.jobs)                                 # mode never read
        self.asker.tick()
        self.assertEqual(self.asker.inflight['command'], 'MODE?')
        self.reply('CURR')
        self.press('Load-1', 'Setpoint', 1.5)
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'CURR 1.5')
        self.reply(None, done=True)
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'CURR?')
        self.reply('+1.50000E+0')
        self.assertTrue(self.usable('Load-1')['ok'])

    def test_load_mode_takes_only_the_units_own_modes(self):
        self.present('Load', '6060B', 'Dev723')
        self.open_page()
        self.press('Load-1', 'Mode', 'POW')                              # the 6060B has no CP mode
        self.assertFalse(self.asker.jobs)
        self.press('Load-1', 'Mode', 'RES')
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'MODE:RES')
        self.reply(None, done=True)
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'MODE?')

    def test_a_second_load_with_no_unit_says_so(self):
        self.present('Load', '6060B', 'Dev723')
        self.open_page()
        self.press('Load-2', 'Input', True)
        self.assertEqual(self.usable('Load-2')['label'], 'NOT CONNECTED')

    def test_only_allowed_sets_are_ever_filled(self):
        self.assertIsNone(self.asker._fill('6060B', 'Set_Transient_Freq', 10)[0])
        self.assertIsNone(self.asker._fill('66102A', 'Set_Calibrate_Status', 1)[0])
        self.assertIsNone(self.asker._fill('66102A', 'Set_Voltage', -1)[0])
        self.assertIsNone(self.asker._fill('66102A', 'Set_Voltage', 'nan')[0])
        self.assertEqual(self.asker._fill('66102A', 'Set_Output', 'OFF')[0], 'OUTP OFF')

    def test_a_proof_lapses_when_its_units_stop_answering(self):
        self.present('Load', '6060B', 'Dev723')
        self.open_page()
        self.press('Load-1', 'Input', False)
        self.step()
        self.assertEqual(self.asker.inflight['command'], 'INP OFF')
        self.reply(None, done=True)
        self.step()
        self.reply('0')
        self.assertTrue(self.usable('Load-1')['ok'])
        self.clock.t += ba.TRUST_S + 10
        self.asker.refresh_usable()
        self.assertFalse(self.usable('Load-1')['ok'])

    def test_usable_is_published_where_the_haze_reads_it(self):
        self.asker.refresh_usable()
        topics = {t for t, p, r in self.published if r}
        self.assertIn(os_topics.test_bench('Device', ba.SUPPLY_GROUP, 'usable'), topics)
        self.assertIn(os_topics.test_bench('Tables', 'Multimeter', 'Units'), topics)


class ShortFormTest(unittest.TestCase):
    def test_long_and_short_forms_meet(self):
        self.assertEqual(ba.short_form(':MEASure:VOLTage?'), 'MEAS:VOLT?')
        self.assertEqual(ba.short_form('FUNCtion?'), 'FUNC?')
        self.assertEqual(ba.short_form(':STAT:OPER:COND?'), 'STAT:OPER:COND?')


if __name__ == '__main__':
    unittest.main()
