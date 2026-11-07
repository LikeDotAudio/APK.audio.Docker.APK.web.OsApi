# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""power_bench.py: the Power tables are what the units said, aged, never invented."""

import json
import unittest

import power_bench as pb

NOW = 1794082400.0
ROOT = pb.DEVICE_ROOT


def iso(t):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


class PowerBenchTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.bench = pb.Bench(clock=lambda: NOW, publish=lambda t, p, r: self.sent.append((t, json.loads(p), r)))

    def presence(self, kind, model, dev, verified):
        self.bench.feed(f'{ROOT}/{kind}/{model}/{dev}', json.dumps(
            {'verified_at': verified, 'notes': 'Module 20V / 7.5A (150W)', 'resource': f'TCPIP::x::{dev}::INSTR'}))

    def reading(self, kind, model, dev, name, value, at):
        self.bench.feed(f'{ROOT}/{kind}/{model}/{dev}/Reading/{name}', json.dumps({'value': value, 'ts': iso(at)}))

    def test_a_live_supply_in_cv_reads_its_own_numbers(self):
        self.presence('Power', '66102A', 'Dev730-1', NOW - 10)
        self.reading('Power', '66102A', 'Dev730-1', 'Get_Output_Status', '1', NOW - 5)
        self.reading('Power', '66102A', 'Dev730-1', 'module_settings/meas_voltage', '1.20000E+1', NOW - 5)
        self.reading('Power', '66102A', 'Dev730-1', 'module_settings/meas_current', '5.0E-1', NOW - 5)
        self.reading('Power', '66102A', 'Dev730-1', 'module_settings/oper_condition', str(pb.OPER_CV), NOW - 5)
        row = self.bench.tables()[pb.PSU_TABLE][0]
        self.assertEqual(row['psu_id'], 'Slot 1 · 66102A · 20V / 7.5A (150W)')
        self.assertEqual(row['calculated_power_w'], '6.0000 W')
        self.assertEqual((row['status'], row['_row_state']), ('CV', 'online'))

    def test_an_old_measurement_is_stale_and_says_how_old(self):
        self.presence('Power', '66104A', 'Dev730-5', NOW - 10)
        self.reading('Power', '66104A', 'Dev730-5', 'module_settings/meas_voltage', '1.4E-3', NOW - 7200)
        self.reading('Power', '66104A', 'Dev730-5', 'module_settings/meas_current', '-1.0E-5', NOW - 7200)
        row = self.bench.tables()[pb.PSU_TABLE][0]
        self.assertEqual(row['_row_state'], 'stale')
        self.assertEqual(row['measured_age'], '2.0 h ago')
        self.assertEqual(row['calculated_power_w'], '0.0000 W')      # noise, not "-0.0000"

    def test_the_reading_happening_now_is_shown_whatever_it_was(self):
        self.presence('Power', '66104A', 'Dev730-5', NOW)
        self.reading('Power', '66104A', 'Dev730-5', 'module_settings/meas_voltage', '1.4E-3', NOW - 7200)
        self.bench.feed(f'{ROOT}/Power/66104A/Dev730-5/Reading/Get_Current_Trigger',
                        json.dumps({'value': '4.01412E-2', 'unit': 'A', 'ts': iso(NOW - 4)}))
        row = self.bench.tables()[pb.PSU_TABLE][0]
        self.assertEqual(row['latest_reading'], 'Get_Current_Trigger = 0.0401412 A · 4 s ago')
        self.assertEqual(row['measured_age'], '2.0 h ago')

    def test_the_freshest_of_two_answers_wins(self):
        self.presence('Power', '66101A', 'Dev730-0', NOW)
        self.reading('Power', '66101A', 'Dev730-0', 'module_settings/output', '1', NOW - 9000)
        self.reading('Power', '66101A', 'Dev730-0', 'Get_Output_Status', '0', NOW - 3)
        self.assertEqual(self.bench.tables()[pb.PSU_TABLE][0]['output'], 'OFF')

    def test_a_unit_that_stopped_answering_is_offline(self):
        self.reading('Load', '6060B', 'Dev722', 'Measure_All/current', '0.0E-3', NOW - 9)
        row = self.bench.tables()[pb.LOAD_TABLE][0]
        self.assertEqual((row['status'], row['_row_state']), ('NOT ANSWERING', 'offline'))

    def test_a_load_offset_is_idle_with_no_resistance(self):
        self.presence('Load', '6060B', 'Dev723', NOW)
        self.reading('Load', '6060B', 'Dev723', 'Measure_All/voltage', '1.0E-2', NOW - 1)
        self.reading('Load', '6060B', 'Dev723', 'Measure_All/current', '8.0E-3', NOW - 1)
        row = self.bench.tables()[pb.LOAD_TABLE][0]
        self.assertEqual((row['status'], row['equivalent_res_ohm']), ('IDLE', '—'))

    def test_modules_sort_by_slot_and_publish_retained_once_per_change(self):
        for slot in (7, 0, 3):
            self.presence('Power', '66104A', f'Dev730-{slot}', NOW)
        self.bench.flush()
        self.bench.flush()
        psu = [s for s in self.sent if s[0] == pb.PSU_TABLE]
        self.assertEqual(len(psu), 1)
        self.assertTrue(psu[0][2])
        self.assertEqual([r['psu_id'][:6] for r in psu[0][1]], ['Slot 0', 'Slot 3', 'Slot 7'])

    def test_other_families_and_commands_are_ignored(self):
        self.bench.feed(f'{ROOT}/DMM/34401A/Dev722/Reading/Read_IDN', json.dumps({'value': 'x'}))
        self.bench.feed(f'{ROOT}/Power/66104A/Dev730-5/Reply', json.dumps({'raw': '+0'}))
        self.assertEqual(self.bench.tables(), {pb.PSU_TABLE: [], pb.LOAD_TABLE: []})


if __name__ == '__main__':
    unittest.main()
