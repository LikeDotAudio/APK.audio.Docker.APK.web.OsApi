# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_reader.py — READ ALWAYS, and NAB ALL for a unit nobody opened yet.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_reader_test.py
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_recorder as cr  # noqa: E402
import capture_reader as rd  # noqa: E402
from capture_recorder_test import recorder  # noqa: E402

P = cr.os_topics.PROTOCOLS_ROOT
PSU_KEY = 'visa/Power/66104A/Dev730-4'
PSU = f'{P}/visa/Device/Power/66104A/Dev730-4'


def ep(scpi, fields=None, unverified=False, args=None):
    out = {'scpi': scpi, 'args': args or [], 'unverified': unverified}
    if fields is not None:
        out['returns'] = {'count': len(fields), 'fields': [{'name': n, 'unit': u} for n, u in fields]}
    return out


def psu_library():
    lib = tempfile.mkdtemp()
    os.makedirs(os.path.join(lib, 'INSTRUMENT.Power', '66104A'))
    api = {'endpoints': {
        'get': {'Get_Volt': ep('VOLT?')},
        'nab': {
            'Get_Values': ep('MEAS:VOLT?;:MEAS:CURR?', [('voltage', 'V'), ('current', 'A')]),
            'module_settings': ep('VOLT?;:OUTP?;:MEAS:VOLT?;:MEAS:CURR?', [('set_voltage', 'V'), ('output', ''), ('meas_voltage', 'V'), ('meas_current', 'A')]),
            'Math_Stats': ep(':MEAS:SOUR FUNC;:MEAS:VPP?', [('vpp', 'V')]),          # SETS the source: never polled
            'Get_Measure_Diode': ep('MEAS:DIOD?', unverified=True),                   # no fields: never polled
            'Old_Way': dict(ep('MEAS:ALL?', [('all', '')]), retired=True),             # retired: never polled
            'Read_Channel': ep('INST:NSEL <chan>;MEAS:VOLT?', [('voltage', 'V')]),    # takes an argument
        },
        'do': {'Do_System_Remote': {'scpi': 'SYSTem:REMote', 'scpi_fast': 'SYST:REM', 'args': []}}}}
    with open(os.path.join(lib, 'INSTRUMENT.Power', '66104A', '66104A.api.json'), 'w', encoding='utf-8') as fh:
        json.dump(api, fh)
    return lib


class ReadAlways(unittest.TestCase):
    def setUp(self):
        self.rec, self.sent, self.clock = recorder()
        self.reader = rd.Reader(self.rec, library=psu_library(), active=5, idle=30, timeout=10)
        self.rec.reader = self.reader
        for q in (':VOLT?', ':OUTP?', ':MEAS:VOLT?', ':MEAS:CURR?'):     # the bench qualified these
            self.rec.db.execute('INSERT INTO nab_known VALUES (?,?,?,?,?)', ('visa/Power/66104A/Dev730-5', q, 1, None, 0))

    def writes(self):
        return [p for t, p, r in self.sent if t.endswith('/Write')]

    def answer(self, raw=None, error=None):
        env = {'command': self.writes()[-1]}
        env.update({'raw': raw} if error is None else {'error': error})
        self.rec.feed(f'{PSU}/Reply', json.dumps(env).encode())

    def test_only_declared_pure_readback_stacks_one_exchange_per_thing_measured(self):
        cmds = rd.reading_commands(cr.model_endpoints(self.reader.library, PSU_KEY))
        self.assertEqual([c[1] for c in cmds], ['VOLT?;:OUTP?;:MEAS:VOLT?;:MEAS:CURR?'],
                         'Get_Values is inside module_settings; a set, a field-less MEAS and an argument are never asked')

    def test_an_unverified_stack_is_a_candidate_the_bench_verifies_it_query_by_query(self):
        cmds = rd.reading_commands({'nab': {'Not_Yet': ep(':OUTP:PROT?;:VOLT:PROT?', [('ocp', ''), ('ovp', 'V')], unverified=True)}})
        self.assertEqual([c[1] for c in cmds], [':OUTP:PROT?;:VOLT:PROT?'])

    def test_a_supply_that_never_sent_a_reading_is_asked_volts_and_amps(self):
        self.rec.feed(f'{PSU}/Status', b'"online"', retained=True)      # seen, silent
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes(), ['VOLT?;:OUTP?;:MEAS:VOLT?;:MEAS:CURR?'])
        self.answer('+5.0;1;+4.998;+0.120')
        rig = cr.unpack(self.rec.query('SELECT state FROM rigs ORDER BY ts DESC')[0][0])
        self.assertEqual(json.loads(rig['Reading/module_settings/meas_voltage'])['value'], '+4.998')
        self.assertEqual(json.loads(rig['Reading/module_settings/meas_current'])['unit'], 'A')
        self.assertNotIn('Reply', rig)
        self.assertIn(PSU_KEY, self.rec.has_readings, 'it now records like any meter')

    def test_active_while_it_changes_idle_while_it_holds_never_stopped(self):
        self.rec.feed(f'{PSU}/Status', b'"online"', retained=True)
        self.reader.tick(self.clock.t)
        self.answer('+5.0;1;+4.998;+0.120')
        self.assertEqual(self.reader.status()[PSU_KEY]['mode'], 'active', 'a first answer is news')
        self.clock.t += 5
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 2, 'asked again 5 s later')
        self.answer('+5.0;1;+4.998;+0.120')
        self.assertEqual(self.reader.status()[PSU_KEY]['mode'], 'idle')
        self.clock.t += 5
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 2, 'idle: not every 5 s')
        self.clock.t += 25
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 3, 'but still asked, every 30 s')
        self.answer('+5.0;1;+4.998;+0.450')                               # the load came on
        self.assertEqual(self.reader.status()[PSU_KEY]['mode'], 'active')

    def test_a_unit_that_answers_a_stack_short_is_asked_its_queries_alone(self):
        self.rec.feed(f'{PSU}/Status', b'"online"', retained=True)
        self.reader.tick(self.clock.t)
        self.answer('+5.0')                                               # 1 of 4: the rest never came
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], ':VOLT?', 'one at a time, from the root')
        for raw in ('+5.0', '1', '+4.998'):
            self.answer(raw)
        self.assertEqual(self.writes()[-1], ':MEAS:CURR?')
        self.answer('+0.120')
        rig = self.rec.rigs[PSU_KEY]
        self.assertEqual(json.loads(rig['Reading/module_settings/meas_current']), {'value': '+0.120', 'unit': 'A', 'command': ':MEAS:CURR?'})
        self.assertEqual(self.reader.status()[PSU_KEY]['mode'], 'active')

    def test_a_unit_that_does_not_answer_backs_off_and_is_asked_again(self):
        self.rec.feed(f'{PSU}/Status', b'"online"', retained=True)
        self.reader.tick(self.clock.t)
        self.clock.t += 11
        self.reader.tick(self.clock.t)                                    # timed out
        self.assertEqual(self.reader.status()[PSU_KEY]['mode'], 'backing off')
        self.clock.t += 10
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 2, 'asked again after its back-off')

    def test_a_unit_with_nothing_connected_waits_the_longest_at_once(self):
        self.rec.feed(f'{PSU}/Status', b'"online"', retained=True)
        self.reader.tick(self.clock.t)
        self.answer(error='bounced: no connected resource for this device right now')
        self.clock.t += 60
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 1, 'not asked again a minute later')
        self.clock.t += rd.NAB_MAX_BACKOFF_S
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 2, 'but asked again after the longest wait')

    def test_model_and_family_keys_are_never_asked(self):
        self.rec.feed(f'{P}/visa/Device/Power/66104A/Status', b'"online"', retained=True)
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes(), [])


class OnlyQualified(unittest.TestCase):
    def setUp(self):
        self.rec, self.sent, self.clock = recorder()
        self.reader = rd.Reader(self.rec, library=psu_library(), active=5, idle=30, timeout=10)
        self.rec.reader = self.reader
        self.rec.feed(f'{PSU}/Status', b'"online"', retained=True)

    def writes(self):
        return [p for t, p, r in self.sent if t.endswith('/Write')]

    def answer(self, raw=None, refused=None, topic=PSU):
        env = {'command': self.writes()[-1]}
        env.update({'raw': raw} if not refused else {'error': 'timeout', 'instrument_errors': refused})
        self.rec.feed(f'{topic}/Reply', json.dumps(env).encode())

    def test_nothing_unqualified_is_stacked_each_query_is_learned_alone_winners_and_losers_kept(self):
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes(), [':VOLT?'], 'a lesson: one query, alone')
        self.answer('+5.0')
        for raw in (None, '+4.998', '+0.120'):
            self.clock.t += 1
            self.reader.tick(self.clock.t)
            if raw is None:
                self.answer(refused=['-113,"Undefined header"'])            # :OUTP? loses
            else:
                self.answer(raw)
        self.assertEqual(self.writes(), [':VOLT?', ':OUTP?', ':MEAS:VOLT?', ':MEAS:CURR?'], 'one lesson a second')
        rows = dict((q, ok) for q, ok in self.rec.query('SELECT command, ok FROM nab_known'))
        self.assertEqual(rows, {':VOLT?': 1, ':OUTP?': 0, ':MEAS:VOLT?': 1, ':MEAS:CURR?': 1}, 'the qualified table shows them')
        self.clock.t += 1
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], ':VOLT?', 'the stack with a loser in it: its winners, one at a time')
        self.answer('+5.0')
        self.assertEqual(self.writes()[-1], ':MEAS:VOLT?', ':OUTP? is never asked again')
        self.answer('+4.998')
        self.answer('+0.120')
        self.assertEqual(json.loads(self.rec.rigs[PSU_KEY]['Reading/module_settings/meas_current'])['value'], '+0.120')
        self.assertNotIn('Reading/module_settings/output', self.rec.rigs[PSU_KEY])

    def test_a_state_error_is_not_a_loser_only_a_command_error_is(self):
        self.reader.tick(self.clock.t)
        self.answer(refused=['-221,"Settings conflict"'])                # the unit's state, not the query
        self.assertEqual(self.rec.query('SELECT COUNT(*) FROM nab_known')[0][0], 0, 'nothing ruled out')
        self.assertEqual(self.reader.status()[PSU_KEY]['mode'], 'backing off')
        self.clock.t += 60
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], ':VOLT?', 'asked again later')
        # a row an older rule wrote for a state error does not count as a loss either
        self.rec.db.execute('INSERT INTO nab_known VALUES (?,?,?,?,?)', (PSU_KEY, ':OUTP?', 0, 'refused: +550,"Command not allowed in local"', 0))
        self.assertNotIn(':OUTP?', self.reader.verdicts(PSU_KEY))
        self.assertTrue(rd.is_loser('refused: -113,"Undefined header"'))
        self.assertFalse(rd.is_loser('refused: +550,"Command not allowed in local"'))

    def test_a_unit_in_local_is_put_in_remote_with_its_own_command_then_asked_again(self):
        self.reader.tick(self.clock.t)
        self.answer(refused=['+550,"Command not allowed in local"'])
        self.assertEqual(self.writes(), [':VOLT?', ':SYST:REM'], "the model's own go-remote, straight away")
        self.rec.feed(f'{PSU}/Reply', json.dumps({'command': ':SYST:REM', 'raw': None}).encode())
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], ':VOLT?', 'and the refused query again')
        self.answer(refused=['+550,"Command not allowed in local"'])   # someone pressed Local at once
        self.assertEqual(self.writes().count(':SYST:REM'), 1, 'not again within a minute: they win for a while')

    def test_a_query_won_on_one_unit_is_qualified_for_its_model(self):
        self.rec.db.execute('INSERT INTO nab_known VALUES (?,?,?,?,?)', ('visa/Power/66104A/Dev730-9', ':VOLT?', 1, None, 0))
        self.reader.tick(self.clock.t)
        self.assertEqual(self.writes(), [':OUTP?'], 'only what no unit of this model answered yet')

    def test_two_units_of_one_model_do_not_learn_at_once(self):
        other = f'{P}/visa/Device/Power/66104A/Dev730-6'
        self.rec.feed(f'{other}/Status', b'"online"', retained=True)
        self.reader.tick(self.clock.t)
        self.assertEqual(len(self.writes()), 1, 'one lesson in flight per model')


class OneAtATime(unittest.TestCase):
    def test_the_reader_waits_while_nab_all_has_an_exchange_in_flight_to_that_unit(self):
        rec, sent, clock = recorder()
        lib = psu_library()
        rec.nabber = cr.Nabber(rec, library=lib, every=10, timeout=10, max_chars=200, skip=cr.NAB_SKIP, overrides={}, unverified=False)
        rec.reader = rd.Reader(rec, library=lib, active=5, idle=30, timeout=10)
        rec.feed(f'{PSU}/Status', b'"online"', retained=True)
        rec.nabber.tick(clock.t)
        rec.reader.tick(clock.t)
        writes = [p for t, p, r in sent if t.endswith('/Write')]
        self.assertEqual(writes, [':VOLT?'], 'NAB ALL asked; the reader waits its turn')
        rec.feed(f'{PSU}/Reply', json.dumps({'command': ':VOLT?', 'raw': '+5.0'}).encode())
        clock.t += 1
        rec.reader.tick(clock.t)
        self.assertEqual(len([p for t, p, r in sent if t.endswith('/Write')]), 2, 'then it goes')
        self.assertTrue(rec.busy(PSU_KEY, rec.nabber), 'and NAB ALL now waits for it')


class GrabWhileIdle(unittest.TestCase):
    def test_nab_all_considers_a_unit_that_never_sent_a_reading(self):
        rec, sent, clock = recorder()
        nab = cr.Nabber(rec, library=psu_library(), every=10, timeout=10, max_chars=200, skip=cr.NAB_SKIP, overrides={}, unverified=False)
        rec.feed(f'{PSU}/Status', b'"online"', retained=True)
        nab.tick(clock.t)
        self.assertEqual([p for t, p, r in sent if t.endswith('/Write')], [':VOLT?'], 'its settings are grabbed though it is idle')


if __name__ == '__main__':
    unittest.main()
