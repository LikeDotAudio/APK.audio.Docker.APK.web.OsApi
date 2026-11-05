# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_recorder.py — every read kept per device, timestamped, without a broker.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_recorder_test.py
    python3 PODS/POD.THIN/WEB.OsApi/SRC/capture_recorder_test.py
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_recorder as cr  # noqa: E402

P = cr.os_topics.PROTOCOLS_ROOT
DMM = f'{P}/visa/Device/DMM/34401A/DevttyUSB3'


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def recorder():
    tmp = tempfile.mkdtemp()
    sent = []
    clock = Clock()
    rec = cr.Recorder(database=os.path.join(tmp, 'c.sqlite'),
                      publish=lambda topic, payload, retain: sent.append((topic, payload if topic.endswith('/Write') else json.loads(payload), retain)),
                      clock=clock)
    rec.open()
    return rec, sent, clock


class Topics(unittest.TestCase):
    def test_a_reading_belongs_to_its_box(self):
        self.assertEqual(cr.split_topic(f'{DMM}/Reading/Measure_Volt'),
                         ('visa/DMM/34401A/DevttyUSB3', 'Reading/Measure_Volt'))

    def test_a_nested_reading_still_belongs_to_its_box(self):
        self.assertEqual(cr.split_topic(f'{P}/visa/Device/Oscilloscope/54641D/Dev716/Reading/trigger_settings/level'),
                         ('visa/Oscilloscope/54641D/Dev716', 'Reading/trigger_settings/level'))

    def test_any_other_leaf_belongs_to_its_parent(self):
        self.assertEqual(cr.split_topic(f'{DMM}/Reply'), ('visa/DMM/34401A/DevttyUSB3', 'Reply'))
        self.assertEqual(cr.split_topic(f'{P}/chromecast/Device/Speaker'), ('chromecast/Speaker', 'document'))

    def test_outside_the_device_tree_is_not_recorded(self):
        self.assertIsNone(cr.split_topic(f'{P}/visa/status'))
        self.assertIsNone(cr.split_topic('APK.audio/System/Gui/Panels/x'))

    def test_capture_level_is_one_legal_segment(self):
        self.assertEqual(cr.capture_segment('visa/DMM/34401A/DevttyUSB3'), 'visa-DMM-34401A-DevttyUSB3')

    def test_state_word(self):
        self.assertEqual(cr.state_word('status', 'Offline'), 'offline')
        self.assertEqual(cr.state_word('presence', '{"status": "online"}'), 'online')
        self.assertIsNone(cr.state_word('Reading/Volt', 'offline'))


class Recording(unittest.TestCase):
    def test_every_live_read_is_kept_with_its_time(self):
        rec, _sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/Measure_Volt', b'{"value": 4.9997}')
        clock.t += 1
        rec.feed(f'{DMM}/Reading/Measure_Volt', b'{"value": 4.9997}')
        rows = rec.query('SELECT ts, device, leaf, value FROM reads ORDER BY ts')
        self.assertEqual(len(rows), 2, 'the same answer twice is two reads, not one')
        self.assertEqual(rows[1][0] - rows[0][0], 1)
        self.assertEqual(rows[0][1:3], ('visa/DMM/34401A/DevttyUSB3', 'Reading/Measure_Volt'))

    def test_a_retained_replay_seeds_the_rig_but_is_not_a_read(self):
        rec, _sent, _ = recorder()
        rec.feed(f'{DMM}/Reading/V', b'1', retained=True)
        rec.feed(f'{DMM}/Reply', b'{"command":"FUNC?"}', retained=True)
        self.assertEqual(rec.query('SELECT COUNT(*) FROM reads')[0][0], 0)
        rec.flush()
        self.assertEqual(cr.unpack(rec.query('SELECT state FROM rigs')[0][0]), {'Reading/V': '1', 'Reply': '{"command":"FUNC?"}'})

    def test_a_rig_is_stored_compressed(self):
        rec, _sent, _ = recorder()
        rec.feed(f'{DMM}/Reading/V', b'1')
        rec.flush()
        stored = rec.query('SELECT state FROM rigs')[0][0]
        self.assertIsInstance(stored, bytes)
        self.assertEqual(cr.unpack(stored), {'Reading/V': '1'})
        self.assertEqual(cr.unpack('{"a": "1"}'), {'a': '1'}, 'a rig kept as text before still reads')

    def test_the_rig_is_the_whole_device_and_written_only_when_it_changed(self):
        rec, sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/Get_Func', b'"VOLT"')
        rec.feed(f'{DMM}/Reading/Measure_Volt', b'{"value": 1.5}')
        rec.flush()
        clock.t += 10
        rec.flush()                                       # nothing changed: no second rig
        rows = rec.query('SELECT ts, readings, state FROM rigs')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], 2)
        self.assertEqual(set(cr.unpack(rows[0][2])), {'Reading/Get_Func', 'Reading/Measure_Volt'})
        topic, body, retain = sent[-1]
        self.assertEqual(topic, 'APK.audio/System/Captures/Rig/visa-DMM-34401A-DevttyUSB3')
        self.assertTrue(retain)
        self.assertEqual(body['rig']['Reading/Get_Func'], '"VOLT"')

    def test_a_data_recorder_keeps_nothing_of_a_device_without_data(self):
        rec, sent, _ = recorder()
        rec.feed(f'{P}/nmos/Device/sender-1/label', b'cam 1')
        rec.feed(f'{P}/playstation/Device/B41F4D477C99/status', b'online')
        rec.feed(f'{P}/playstation/Device/B41F4D477C99/status', b'unresponsive')
        rec.flush()
        for table in ('reads', 'rigs', 'attention'):
            self.assertEqual(rec.query(f'SELECT COUNT(*) FROM {table}')[0][0], 0, f'no {table}: not a logger of the application')
        self.assertEqual(sent, [])

    def test_a_device_without_readings_is_stored_but_not_broadcast(self):
        cr.RECORD_OTHER = True
        self.addCleanup(setattr, cr, 'RECORD_OTHER', False)
        rec, sent, _ = recorder()
        rec.feed(f'{P}/nmos/Device/sender-1/label', b'cam 1')
        rec.flush()
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], 1)
        self.assertEqual(sent, [], 'no retained rig for every NMOS sender')

    def test_an_unchanged_rig_is_not_written_again(self):
        rec, _sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/V', b'1')
        rec.flush()
        clock.t += cr.RIG_EVERY_S
        rec.feed(f'{DMM}/Reading/V', b'1')              # read again, same answer: a read, not a new rig
        rec.flush()
        self.assertEqual(rec.query('SELECT COUNT(*) FROM reads')[0][0], 2)
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], 1)

    def test_a_device_without_readings_is_rigged_on_the_slow_cadence(self):
        cr.RECORD_OTHER = True
        self.addCleanup(setattr, cr, 'RECORD_OTHER', False)
        rec, _sent, clock = recorder()
        rec.feed(f'{P}/nic/Device/eth0/rx_bytes', b'1')
        rec.flush()
        clock.t += cr.RIG_EVERY_S
        rec.feed(f'{P}/nic/Device/eth0/rx_bytes', b'2')
        rec.flush()
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], 1, 'not again after rig_every_s')
        clock.t += cr.RIG_OTHER_EVERY_S
        rec.flush()
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], 2, 'the change lands on the slow cadence')

    def test_an_empty_payload_removes_the_leaf(self):
        rec, _sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/Measure_Volt', b'1')
        rec.flush()
        clock.t += 10
        rec.feed(f'{DMM}/Reading/Measure_Volt', b'')
        rec.flush()
        self.assertEqual(cr.unpack(rec.query('SELECT state FROM rigs ORDER BY ts DESC')[0][0]), {})

    def test_turning_dead_is_attention_once_per_transition(self):
        rec, sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/V', b'1')
        rec.feed(f'{DMM}/status', b'online')
        rec.feed(f'{DMM}/status', b'offline')
        rec.feed(f'{DMM}/status', b'offline')
        clock.t += 1
        rec.feed(f'{DMM}/status', b'fault')               # dead to dead: still one problem
        rec.feed(f'{DMM}/status', b'online')
        rec.feed(f'{DMM}/status', b'failed')               # back to dead: a new one
        rows = rec.query('SELECT device, word, was FROM attention ORDER BY ts')
        self.assertEqual([(r[1], r[2]) for r in rows], [('offline', 'online'), ('failed', 'online')])
        flagged = [s for s in sent if '/Captures/Attention/' in s[0]]
        self.assertEqual(len(flagged), 2)
        self.assertEqual(flagged[0][1]['device'], 'visa/DMM/34401A/DevttyUSB3')

    def test_a_restart_does_not_flag_an_already_dead_device_again(self):
        rec, _sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/V', b'1')
        rec.feed(f'{DMM}/status', b'offline')
        rec.flush()                                        # committed, as the cadence does
        again = cr.Recorder(database=rec.database, publish=None, clock=clock)
        again.open()
        again.feed(f'{DMM}/Reading/V', b'1', retained=True)
        again.feed(f'{DMM}/status', b'offline', retained=True)
        self.assertEqual(again.query('SELECT COUNT(*) FROM attention')[0][0], 1)
        again.feed(f'{DMM}/status', b'online')
        again.feed(f'{DMM}/status', b'offline')
        self.assertEqual(again.query('SELECT COUNT(*) FROM attention')[0][0], 2, 'a new fall is still news')

    def test_old_rows_are_pruned_after_keep_days(self):
        rec, _sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/V', b'1')
        rec.flush()
        clock.t += cr.KEEP_READS_DAYS * 86400 + 4000
        rec.feed(f'{DMM}/Reading/V', b'2')
        rec.flush()
        self.assertEqual(rec.query('SELECT COUNT(*) FROM reads')[0][0], 1, 'reads go after keep_reads_days')
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], 2, 'rigs are kept longer')
        clock.t += cr.KEEP_DAYS * 86400 + 1
        rec.feed(f'{DMM}/Reading/V', b'3')
        rec.flush()
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], 1, 'and go after keep_days')

    def test_a_huge_payload_is_cut(self):
        rec, _sent, _ = recorder()
        rec.feed(f'{DMM}/Reading/Screen', b'x' * (cr.MAX_VALUE_BYTES + 10))
        self.assertEqual(len(rec.query('SELECT value FROM reads')[0][0]), cr.MAX_VALUE_BYTES)


SCOPE = 'visa/Oscilloscope/54641D/DevGPIB7'
SCOPE_T = f'{P}/visa/Device/Oscilloscope/54641D/DevGPIB7'
BMP = b'BM' + bytes(range(256)) * 4


def picture_reply(command, data=BMP):
    import base64
    return json.dumps({'command': command, 'resource': 'GPIB0::7::INSTR',
                       'block': {'bytes': len(data), 'format': 'bmp',
                                 'base64': base64.b64encode(data).decode()}}).encode()


def library():
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, 'INSTRUMENT.Oscilloscope', '54641D'))
    with open(os.path.join(root, 'INSTRUMENT.Oscilloscope', '54641D', '54641D.api.json'), 'w') as fh:
        json.dump({'endpoints': {'nab': {'channel_settings_1': {'scpi': ':CHAN1:SCAL?', 'args': []},
                                         'Get_Display_Data': {'scpi': ':DISPlay:DATA?', 'args': []}},
                                 'set': {'Set_Display_Data': {'scpi': ':DISPlay:DATA <value>', 'args': ['value']}}}}, fh)
    return root


class Screens(unittest.TestCase):
    def setUp(self):
        self.rec, self.sent, self.clock = recorder()
        self.shooter = cr.Shooter(self.rec, library=library(), ladder=(60, 30, 20, 10, 5, 3, 2, 1), timeout=20, overrides={}, models={})
        self.rec.shooter = self.shooter
        self.rec.feed(f'{SCOPE_T}/Reading/Read_IDN', b'"AGILENT,54641D"')

    def writes(self):
        return [p for t, p, r in self.sent if t.endswith('/Write')]

    def test_the_screen_command_comes_from_the_models_library_file(self):
        self.assertEqual(self.shooter.command_for(SCOPE), ':DISPlay:DATA?')
        self.assertIsNone(self.shooter.command_for('visa/DMM/34401A/Dev0'), 'a model with no file shoots nothing')

    def test_a_measured_model_command_wins_over_the_library(self):
        self.shooter.models = {'54641D': ':DISPlay:DATA? TIFF, SCReen'}
        self.assertEqual(self.shooter.command_for(SCOPE), ':DISPlay:DATA? TIFF, SCReen')
        self.shooter.overrides = {SCOPE: 'off'}
        self.assertIsNone(self.shooter.command_for(SCOPE), 'a device override still wins')

    def test_an_override_wins_and_off_turns_a_device_off(self):
        self.shooter.overrides = {SCOPE: ':DISP:DATA? BMP, SCR, GRAY', 'visa/Oscilloscope/54641D/Other': 'off'}
        self.assertEqual(self.shooter.command_for(SCOPE), ':DISP:DATA? BMP, SCR, GRAY')
        self.assertIsNone(self.shooter.command_for('visa/Oscilloscope/54641D/Other'))

    def test_whole_pictures_climb_the_ladder_one_rung_at_a_time(self):
        rec, shooter, clock = self.rec, self.shooter, self.clock
        seen = []
        for _ in range(9):
            shooter.tick(clock.t)
            self.assertEqual(len(self.writes()), len(seen) + 1, 'one shot in flight per device')
            rec.feed(f'{SCOPE_T}/Reply', picture_reply(':DISPlay:DATA?'))
            seen.append(shooter.devices[SCOPE]['next'] - clock.t)
            clock.t = shooter.devices[SCOPE]['next']
        self.assertEqual(seen, [30, 20, 10, 5, 3, 2, 1, 1, 1])

    def test_a_failure_halves_the_rung_a_congestion_window(self):
        rec, shooter, clock = self.rec, self.shooter, self.clock
        shooter.tick(clock.t)
        shooter.devices[SCOPE]['rung'] = 6                       # at 2 s
        rec.feed(f'{SCOPE_T}/Reply', json.dumps({'command': ':DISPlay:DATA?', 'error': 'TCP/IP: connection reset'}).encode())
        s = shooter.devices[SCOPE]
        self.assertEqual((s['rung'], s['next'] - clock.t, s['failures']), (3, 10, 1))
        self.assertIn('TCP/IP', s['why'])

    def test_an_instrument_that_never_answers_backs_off_past_the_ladder(self):
        rec, shooter, clock = self.rec, self.shooter, self.clock
        waits = []
        for _ in range(7):
            clock.t = shooter.devices.get(SCOPE, {}).get('next', clock.t)
            shooter.tick(clock.t)
            rec.feed(f'{SCOPE_T}/Reply', json.dumps({'command': ':DISPlay:DATA?', 'error': '-250,"Mass storage error"'}).encode())
            waits.append(shooter.devices[SCOPE]['next'] - clock.t)
        self.assertEqual(waits, [60, 60, 120, 240, 480, 900, 900])
        shooter.tick(shooter.devices[SCOPE]['next'])
        rec.feed(f'{SCOPE_T}/Reply', picture_reply(':DISPlay:DATA?'))
        self.assertEqual(shooter.devices[SCOPE]['next'] - shooter.devices[SCOPE]['last'], 30, 'one picture and it climbs again')

    def test_silence_is_a_failure_and_the_whole_picture_is_asked_again(self):
        shooter, clock = self.shooter, self.clock
        shooter.tick(clock.t)
        clock.t += 61
        shooter.tick(clock.t)
        self.assertEqual(shooter.devices[SCOPE]['failures'], 1)
        clock.t = shooter.devices[SCOPE]['next']
        shooter.tick(clock.t)
        self.assertEqual(len(self.writes()), 2, 'retried, whole')

    def test_a_text_answer_is_not_a_picture(self):
        self.shooter.tick(self.clock.t)
        self.rec.feed(f'{SCOPE_T}/Reply', json.dumps({'command': ':DISPlay:DATA?', 'raw': '+0'}).encode())
        self.assertEqual(self.shooter.devices[SCOPE]['failures'], 1)

    def test_a_reply_to_another_command_is_not_this_shot(self):
        self.shooter.tick(self.clock.t)
        self.rec.feed(f'{SCOPE_T}/Reply', json.dumps({'command': ':CHAN1:SCAL?', 'raw': '1'}).encode())
        self.assertIsNotNone(self.shooter.devices[SCOPE]['sent'], 'still waiting for its own reply')

    def test_a_picture_is_stored_once_and_referenced(self):
        rec = self.rec
        rec.feed(f'{SCOPE_T}/Reply', picture_reply(':DISPlay:DATA?'))
        self.clock.t += 1
        rec.feed(f'{SCOPE_T}/Reply', picture_reply(':DISPlay:DATA?'))
        self.assertEqual(rec.query('SELECT COUNT(*) FROM screens')[0][0], 2, 'every shot, with its time')
        self.assertEqual(rec.query('SELECT COUNT(*) FROM blobs')[0][0], 1, 'the same image once')
        stored = json.loads(rec.query("SELECT value FROM reads WHERE leaf='Reply' ORDER BY ts DESC")[0][0])
        self.assertNotIn('base64', stored['block'])
        self.assertEqual(stored['block']['bytes'], len(BMP))
        self.assertEqual(bytes(rec.query('SELECT data FROM blobs')[0][0]), BMP)



def dmm_library():
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, 'INSTRUMENT.DMM', '34401A'))
    q = lambda scpi, fast=None, unit=None, **kw: dict({'scpi': scpi, 'scpi_fast': fast, 'args': [],
                                                       'returns': {'count': 1, **({'unit': unit} if unit else {})}}, **kw)
    with open(os.path.join(root, 'INSTRUMENT.DMM', '34401A', '34401A.api.json'), 'w') as fh:
        json.dump({'endpoints': {
            'get': {'Read_IDN': q('*IDN?'),
                    'Get_Func': q('FUNCtion?', 'FUNC?'),
                    'Get_Voltage_Range': q('VOLTage:RANGe?', 'VOLT:RANG?', 'V'),
                    'Get_Average_Average': q(':AVERage:AVERage?', ':AVER:AVER?'),    # the family's, not this model's
                    'MEASure_Voltage_DC': q('MEASure:VOLTage:DC?', unit='V'),       # measures: never nabbed
                    'Read_Error': q(':SYSTem:ERRor?'),                              # pops the queue
                    'Get_Questionable_Event': q(':QUEStionable:EVENt?'),            # clears on read
                    'Get_Unsure': q('UNSure?', unverified=True),
                    'Measure_DC_Voltage': dict(q(':MEASure:VOLTage:DC? <range>'), args=['range'])},
            'nab': {'Get_Func': q('FUNCtion?', 'FUNC?')},
            'set': {'Set_Func': {'scpi': 'FUNC <f>', 'args': ['f']}}}}, fh)
    return root


DMM_KEY = 'visa/DMM/34401A/DevttyUSB3'


class NabAll(unittest.TestCase):
    def setUp(self):
        self.rec, self.sent, self.clock = recorder()
        self.lib = dmm_library()
        self.nab = cr.Nabber(self.rec, library=self.lib, every=10, timeout=10, max_chars=200, skip=cr.NAB_SKIP, overrides={}, unverified=False)
        self.rec.nabber = self.nab

    def writes(self):
        return [p for t, p, r in self.sent if t.endswith('/Write')]

    def answer(self, raw=None, error=None, refused=None):
        env = {'command': self.writes()[-1], 'resource': 'ASRL/dev/ttyUSB3::INSTR'}
        env.update({'raw': raw} if error is None else {'error': error})
        if refused:
            env['instrument_errors'] = refused
        self.rec.feed(f'{DMM}/Reply', json.dumps(env).encode())

    def test_only_safe_reads_from_the_models_library_file_short_and_from_the_root(self):
        self.assertEqual([c[1] for c in self.nab.commands_for(DMM_KEY)], ['*IDN?', ':FUNC?', ':VOLT:RANG?', ':AVER:AVER?'])
        self.nab.unverified = True
        self.assertEqual(self.nab.commands_for(DMM_KEY)[-1][1], ':UNSure?', 'learning verifies an unverified one on the unit')
        self.nab.unverified = False
        self.assertEqual(self.nab.commands_for(DMM_KEY)[2][2], 'V', "the unit is the library's")
        self.nab.overrides = {DMM_KEY: 'off'}
        self.assertEqual(self.nab.commands_for(DMM_KEY), [])

    def test_a_device_that_is_not_recording_is_never_asked(self):
        self.nab.tick(self.clock.t)
        self.assertEqual(self.writes(), [])

    def learn(self):
        self.rec.feed(f'{DMM}/Reading/Read_IDN', b'"HEWLETT-PACKARD,34401A,0,11-5-3"')
        self.nab.tick(self.clock.t)
        for raw in ('HEWLETT-PACKARD,34401A,0,11-5-3', '"VOLT"', '+1.000000E+01'):
            self.answer(raw)
        self.answer(error='timeout', refused=['-113,"Undefined header"'])

    def test_each_command_is_learned_alone_once_then_all_are_one_stacked_query(self):
        self.learn()
        self.assertEqual(self.writes(), ['*IDN?', ':FUNC?', ':VOLT:RANG?', ':AVER:AVER?'], 'alone, one in flight, back to back')
        self.clock.t += 10
        self.nab.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], ':FUNC?;:VOLT:RANG?;*IDN?', 'NAB ALL: one write, the bad one left out, *IDN? (indefinite) last')
        self.answer('"CURR";+1.000000E+00;HEWLETT-PACKARD,34401A,0,11-5-3')
        rig = cr.unpack(self.rec.query('SELECT state FROM rigs ORDER BY ts DESC')[0][0])
        self.assertEqual(json.loads(rig['Nab/Get_Func'])['value'], 'CURR')
        self.assertEqual(json.loads(rig['Nab/Get_Voltage_Range']), {'value': '+1.000000E+00', 'unit': 'V', 'command': ':VOLT:RANG?'})
        self.assertNotIn('Reply', rig, "the nab's raw reply is not a leaf: its answers are")
        self.assertEqual(self.rec.query('SELECT ts FROM rigs ORDER BY ts DESC')[0][0], self.clock.t, 'the snapshot is written at the moment it was asked')
        self.assertEqual(self.nab.status()[DMM_KEY]['not_on_this_unit'], [':AVER:AVER?'])

    def test_a_command_this_unit_does_not_know_is_never_asked_again_even_after_a_restart(self):
        self.learn()
        self.rec.flush()
        again = cr.Nabber(self.rec, library=self.lib, every=10, timeout=10, max_chars=200, skip=cr.NAB_SKIP, overrides={}, unverified=False)
        self.rec.nabber = again
        self.clock.t += 10
        again.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], ':FUNC?;:VOLT:RANG?;*IDN?')

    def test_a_stack_that_fails_is_learned_alone_again(self):
        self.learn()
        self.clock.t += 10
        self.nab.tick(self.clock.t)
        self.answer('HEWLETT-PACKARD,34401A,0,11-5-3;"VOLT"')            # one answer short
        self.clock.t += 10
        self.nab.tick(self.clock.t)
        self.assertEqual(self.writes()[-1], '*IDN?', 'back to one at a time')

    def test_a_meter_that_does_not_answer_rules_nothing_out_and_is_asked_later(self):
        self.rec.feed(f'{DMM}/Reading/Read_IDN', b'"x"')
        self.nab.tick(self.clock.t)
        self.clock.t += 11
        self.nab.tick(self.clock.t)                            # silence: no reply in time
        s = self.nab.devices[DMM_KEY]
        self.assertNotIn('*IDN?', s['known'], 'an unreachable meter knows every command')
        self.assertEqual(len(self.writes()), 1, 'the round stops')
        self.assertEqual(s['next'] - self.clock.t, 20, 'and is tried again later')
        self.clock.t = s['next']
        self.nab.tick(self.clock.t)
        self.answer(error='timeout')                            # a timeout the instrument did not explain
        self.assertNotIn('*IDN?', s['known'])
        self.assertEqual(s['next'] - self.clock.t, 40, 'backing off')

    def test_a_refusal_that_arrives_after_we_stopped_waiting_still_teaches(self):
        self.rec.feed(f'{DMM}/Reading/Read_IDN', b'"x"')
        self.nab.tick(self.clock.t)
        self.clock.t += 11
        self.nab.tick(self.clock.t)
        self.rec.feed(f'{DMM}/Reply', json.dumps({'command': '*IDN?', 'error': 'timed out',
                                                  'instrument_errors': ['-113,"Undefined header"']}).encode())
        self.assertIs(self.nab.devices[DMM_KEY]['known']['*IDN?'], False)
        self.assertNotIn('Reply', self.rec.rigs[DMM_KEY], 'it was ours: not a Reply leaf')

    def test_a_miss_while_it_answers_others_this_round_does_not_stop_the_round(self):
        self.rec.feed(f'{DMM}/Reading/Read_IDN', b'"x"')
        self.nab.tick(self.clock.t)
        self.answer('HP')                                       # *IDN? answers
        self.answer(error='timeout')                            # :FUNC? says nothing
        self.assertEqual(self.writes()[-1], ':VOLT:RANG?', 'on to the next one')
        self.assertNotIn(':FUNC?', self.nab.devices[DMM_KEY]['known'], 'one miss rules nothing out')

    def test_one_command_that_never_answers_while_others_do_is_ruled_out_on_the_third_strike(self):
        self.rec.feed(f'{DMM}/Reading/Read_IDN', b'"x"')
        self.nab.consider(DMM_KEY, self.clock.t)
        s = self.nab.devices[DMM_KEY]
        s['known'][':FUNC?'] = True                              # it answers others
        for _ in range(3):
            self.clock.t = max(self.clock.t, s['next'])
            self.nab.tick(self.clock.t)
            self.assertEqual(self.writes()[-1], '*IDN?')
            self.answer(error='timeout')
        self.assertIs(s['known']['*IDN?'], False)

    def test_a_refusal_learned_before_this_rule_counts_only_if_the_instrument_said_so(self):
        self.rec.db.execute("INSERT INTO nab_known VALUES (?, '*IDN?', 0, 'no reply', 0)", (DMM_KEY,))
        self.rec.db.execute("INSERT INTO nab_known VALUES (?, ':AVER:AVER?', 0, 'refused: -113', 0)", (DMM_KEY,))
        self.nab.consider(DMM_KEY, self.clock.t)
        self.assertEqual(self.nab.devices[DMM_KEY]['known'], {':AVER:AVER?': False})

    def test_a_reply_to_someone_elses_command_is_left_alone(self):
        self.rec.feed(f'{DMM}/Reading/Read_IDN', b'"x"')
        self.nab.tick(self.clock.t)
        self.rec.feed(f'{DMM}/Reply', json.dumps({'command': 'SYSTem:BEEPer:STATe?', 'raw': '1'}).encode())
        self.assertIn('Reply', self.rec.rigs[DMM_KEY])

    def test_stacked_answers_split_outside_quotes(self):
        self.assertEqual(cr.split_answers('"a;b";+1.0E+00; 1\n'), ['"a;b"', '+1.0E+00', '1'])


class Slots(unittest.TestCase):
    """Every kind the recorder keeps is on the bus too — the SDK's capture slots (contracts capture-rule.ts)."""

    def slots(self, sent, kind):
        return [(t.rsplit('/', 1)[1], body) for t, body, retain in sent if f'/Captures/{kind}/' in t and retain]

    def test_qualified_fills_its_slot_when_nab_known_changes_and_only_then(self):
        rec, sent, clock = recorder()
        rec.restate = False
        rec.db.execute('INSERT INTO nab_known VALUES (?,?,?,?,?)', ('visa/LCR/4263A/Dev711', ':FETC?', 1, None, clock.t))
        rec.db.execute('INSERT INTO nab_known VALUES (?,?,?,?,?)', ('visa/LCR/4263A/Dev711', ':MEAS:DIOD?', 0, '-113', clock.t))
        rec.flush()
        got = self.slots(sent, 'Qualified')
        self.assertEqual(got, [('visa-LCR-4263A-Dev711', {'device': 'visa/LCR/4263A/Dev711', 'ts': clock.t,
                                                          'winners': [':FETC?'],
                                                          'losers': [{'command': ':MEAS:DIOD?', 'why': '-113'}]})])
        sent.clear()
        clock.t += 5
        rec.flush()
        self.assertEqual(self.slots(sent, 'Qualified'), [], 'nothing changed: nothing said')

    def test_a_reconnect_says_every_slot_again(self):
        rec, sent, clock = recorder()
        rec.feed(f'{DMM}/Reading/Measure_Volt', b'{"value": 4.9997}')
        rec.db.execute('INSERT INTO nab_known VALUES (?,?,?,?,?)', ('visa/DMM/34401A/DevttyUSB3', ':READ?', 1, None, clock.t))
        clock.t += cr.RIG_EVERY_S
        rec.flush()
        rows = rec.query('SELECT COUNT(*) FROM rigs')[0][0]
        sent.clear()
        rec.restate = True                       # what on_connect does
        clock.t += 1
        rec.flush()
        self.assertEqual([c for c, _ in self.slots(sent, 'Rig')], ['visa-DMM-34401A-DevttyUSB3'])
        self.assertEqual([c for c, _ in self.slots(sent, 'Qualified')], ['visa-DMM-34401A-DevttyUSB3'])
        self.assertEqual(rec.query('SELECT COUNT(*) FROM rigs')[0][0], rows, 'a restate is not a new snapshot')

    def test_a_document_that_does_not_fill_its_slot_is_refused_not_published(self):
        rec, sent, _clock = recorder()
        self.assertIsNone(rec.fill('Qualified', {'device': 'visa/LCR/4263A/Dev711', 'ts': 1.0}))
        self.assertEqual(sent, [])
        self.assertIn('missing winners', rec.note)
        self.assertIsNone(rec.fill('Screenshot', {'device': 'x'}))
        self.assertEqual(sent, [])


if __name__ == '__main__':
    unittest.main(verbosity=1)
