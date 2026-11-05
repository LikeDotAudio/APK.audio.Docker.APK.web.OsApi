# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""capture_trace.py — a scope's shown channels kept as the data to redraw them, not a picture.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/capture_trace_test.py
"""

import base64
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_recorder as cr  # noqa: E402
import capture_trace as ct  # noqa: E402

P = cr.os_topics.PROTOCOLS_ROOT
SCOPE = 'visa/Oscilloscope/54641D/DevGPIB7'
SCOPE_T = f'{P}/visa/Device/Oscilloscope/54641D/DevGPIB7'
PRE = '0,0,4,1,+1.00000000E-06,-5.00000000E-04,0,+3.12500000E-02,+0.00000000E+00,128'


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def library():
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, 'INSTRUMENT.Oscilloscope', '54641D'))
    with open(os.path.join(root, 'INSTRUMENT.Oscilloscope', '54641D', '54641D.api.json'), 'w') as fh:
        json.dump({'channels': 2, 'endpoints': {
            'get': {'Get_Waveform_Data': {'scpi': 'WAVeform:DATA?', 'args': []},
                    'Get_Preamble': {'scpi': 'WAVeform:PREamble?', 'args': []}}}}, fh)
    return root


class Traces(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.clock = Clock()
        self.rec = cr.Recorder(database=os.path.join(tempfile.mkdtemp(), 'c.sqlite'),
                               publish=lambda t, p, r: self.sent.append((t, p)), clock=self.clock)
        self.rec.open()
        self.tr = ct.Tracer(self.rec, library=library(), every=10, timeout=30, points=4, overrides={})
        self.rec.tracer = self.tr
        self.rec.feed(f'{SCOPE_T}/Reading/Read_IDN', b'"AGILENT,54641D"')

    def writes(self):
        return [p for t, p in self.sent if t.endswith('/Write')]

    def reply(self, **kw):
        self.rec.feed(f'{SCOPE_T}/Reply', json.dumps({'command': self.writes()[-1], **kw}).encode())

    def test_the_queries_come_from_the_models_library_file(self):
        self.assertEqual(ct.trace_commands(cr.model_endpoints(self.tr.library, SCOPE)), (':WAVeform:DATA?', ':WAVeform:PREamble?'))
        self.assertIsNone(ct.trace_commands({'get': {}}), 'a model without them is never traced')

    def test_each_shown_channel_becomes_one_json_leaf_with_what_redraws_it(self):
        self.tr.tick(self.clock.t)
        self.assertEqual(self.writes(), [':CHAN1:DISP?;:CHAN2:DISP?'])
        self.reply(raw='1;0')                                         # only channel 1 is shown
        self.assertEqual(self.writes()[-1], ':WAV:SOUR CHAN1;:WAV:FORM BYTE;:WAV:POIN 4;:WAVeform:PREamble?')
        self.reply(raw=PRE)
        self.assertEqual(self.writes()[-1], ':WAVeform:DATA?')
        self.reply(block={'bytes': 4, 'format': 'binary', 'base64': base64.b64encode(bytes([0, 128, 255, 128])).decode()})
        rig = cr.unpack(self.rec.query('SELECT state FROM rigs ORDER BY ts DESC')[0][0])
        doc = json.loads(rig['Trace/CHAN1'])
        self.assertEqual(doc['points'], [0, 128, 255, 128])
        self.assertAlmostEqual(doc['start'], -5e-4)
        self.assertAlmostEqual(doc['stop'], -5e-4 + 3e-6)
        self.assertEqual((doc['y_reference'], doc['y_increment']), (128, 0.03125))
        self.assertEqual(doc['preamble']['points'], 4)
        self.assertNotIn('Trace/CHAN2', rig, 'a channel not shown is not traced')
        self.assertEqual(self.rec.query('SELECT COUNT(*) FROM screens')[0][0], 0, 'the data block is not a picture')
        self.assertNotIn('Reply', rig)

    def test_a_channel_turned_off_leaves_the_rig(self):
        self.test_each_shown_channel_becomes_one_json_leaf_with_what_redraws_it()
        self.clock.t += 10
        self.tr.tick(self.clock.t)
        self.reply(raw='0;0')
        self.assertNotIn('Trace/CHAN1', self.rec.rigs[SCOPE])

    def test_a_failure_backs_off(self):
        self.tr.tick(self.clock.t)
        self.reply(error='timed out')
        self.assertEqual(self.tr.devices[SCOPE]['next'] - self.clock.t, 20)

    def test_screens_are_off_by_default(self):
        self.assertFalse(cr.SCREENS_ENABLED)


if __name__ == '__main__':
    unittest.main()
