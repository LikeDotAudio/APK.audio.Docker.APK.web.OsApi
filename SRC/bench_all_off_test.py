# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""bench_all_off.py — every unit with an output gets its own OFF; nothing else is sent."""

import json
import os
import tempfile
import threading
import unittest

import bench_all_off as b
import capture_store as cs

P = b.os_topics.PROTOCOLS_ROOT


def library():
    lib = tempfile.mkdtemp()
    apis = {
        ('Power', '66102A'): {'set': {'Set_Output': {'scpi': 'OUTP <state>', 'arg': {'values': ['OFF', 'ON']}},
                                      'Set_Output_Status': {'scpi': 'OUTP:STAT <state>', 'arg': {'values': ['OFF', 'ON']}},
                                      'Set_Volt': {'scpi': 'VOLT <value>'}}},
        ('Load', '6060B'): {'set': {'Set_Inp': {'scpi': 'INP <state>', 'arg': {'values': ['0', '1']}}}},
        ('DMM', '34401A'): {'set': {'Set_Func': {'scpi': 'FUNC <value>'}}},
    }
    for (fam, model), eps in apis.items():
        os.makedirs(os.path.join(lib, f'INSTRUMENT.{fam}', model))
        with open(os.path.join(lib, f'INSTRUMENT.{fam}', model, f'{model}.api.json'), 'w') as fh:
            json.dump({'endpoints': eps}, fh)
    return lib


class Rec:
    def __init__(self, keys):
        self.lock = threading.Lock()
        self.rigs = {k: {} for k in keys}


class Panels:
    def __init__(self, topics):
        self.lock = threading.Lock()
        self.devices = {f'p{i}': {'write_topic': t} for i, t in enumerate(topics)}


class AllOffTest(unittest.TestCase):
    def test_with_the_recorder_agent_running_every_off_is_a_request_to_its_gate(self):
        sent = []
        rec = Rec(['visa/Power/66102A/Dev730-1'])
        gated = lambda d, c, by, ttl: cs.write_to(d, c, by, ttl, running=True)  # noqa: E731
        b.all_off(lambda t, c, r: sent.append((t, c, r)), library(), recorder=rec, panels=None, say=lambda *_: None,
                  write_to=gated)
        self.assertEqual(len(sent), 1)
        topic, payload, retain = sent[0]
        self.assertEqual(topic, cs.RELAY_TOPIC)
        self.assertEqual(json.loads(payload), {'device': 'visa/Power/66102A/Dev730-1', 'command': 'OUTP OFF',
                                               'by': 'all-off', 'ttl_s': b.ALL_OFF_TTL_S})
        self.assertIs(retain, False)

    def test_every_module_of_the_frame_and_every_source_gets_its_own_off(self):
        sent = []
        rec = Rec(['visa/Power/66102A/Dev730-1', 'visa/Power/66102A/Dev730-2', 'visa/DMM/34401A/DevttyUSB0'])
        panels = Panels([f'{P}/visa/Device/Load/6060B/Dev723/Write', f'{P}/chromecast/Device/X/Write'])
        direct = lambda d, c, by, ttl: cs.write_to(d, c, by, ttl, running=False)  # noqa: E731 — no agent: straight to the unit
        out = b.all_off(lambda t, c, r: sent.append((t, c, r)), library(), recorder=rec, panels=panels, say=lambda *_: None,
                        write_to=direct)
        self.assertEqual(sorted((t.split('/Device/')[1], c) for t, c, _r in sent), [
            ('Load/6060B/Dev723/Write', 'INP 0'),
            ('Power/66102A/Dev730-1/Write', 'OUTP OFF'),
            ('Power/66102A/Dev730-2/Write', 'OUTP OFF')])
        self.assertTrue(all(r is False for _t, _c, r in sent), 'never retained: a replayed OFF is a surprise')
        self.assertEqual([s['device'] for s in out['skipped']], ['visa/DMM/34401A/DevttyUSB0'])

    def test_only_a_state_switch_is_an_off(self):
        self.assertEqual(b.off_commands({'set': {'Set_Volt': {'scpi': 'VOLT <value>'},
                                                 'Set_Output_Polarity': {'scpi': 'OUTP:POL <value>'}}}), [])


if __name__ == '__main__':
    unittest.main()
