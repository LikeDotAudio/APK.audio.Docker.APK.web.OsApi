#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/instrument/panel: the panels presented for one model, off the bus, unchanged.

    python3 "PODS/POD.THIN/WEB.OsApi/SRC/instrument_panel_test.py"
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import instrument_page  # noqa: E402

ROOT = instrument_page.PANELS_ROOT


def presented(key, model, resource):
    return json.dumps({'key': key, 'device': {'model': model, 'resource': resource},
                       'placements': [{'at': 'Instruments/5_Power', 'frames': []}]})


RETAINED = {
    f'{ROOT}/6060B_a': presented('6060B_a', '6060B', 'TCPIP::h::gpib7,22::INSTR'),
    f'{ROOT}/6060B_b': presented('6060B_b', '6060B', 'TCPIP::h::gpib7,23::INSTR'),
    f'{ROOT}/34401A_x': presented('34401A_x', '34401A', 'TCPIP::h::gpib7,1::INSTR'),
    f'{ROOT}/gone': '',
    f'{ROOT}/broken': '{not json',
}


class PanelsTest(unittest.TestCase):
    def setUp(self):
        self.asked = []
        # panels() reads _collect from its own module (instrument_page/lookup.py)
        self.real = instrument_page.lookup._collect

        def fake(topic_filter, seconds):
            self.asked.append(topic_filter)
            return dict(RETAINED)
        instrument_page.lookup._collect = fake

    def tearDown(self):
        instrument_page.lookup._collect = self.real

    def test_every_box_of_the_model_comes_back_whole(self):
        body, status = instrument_page.panels('6060B')
        self.assertEqual(status, 200)
        self.assertEqual([p['key'] for p in body['panels']], ['6060B_a', '6060B_b'])
        self.assertEqual(body['panels'][0]['placements'][0]['at'], 'Instruments/5_Power')
        self.assertEqual(self.asked, [f'{ROOT}/+'])

    def test_nothing_presented_is_an_empty_list(self):
        body, status = instrument_page.panels('NOPE')
        self.assertEqual((status, body['panels']), (200, []))

    def test_a_model_is_required(self):
        body, status = instrument_page.panels('  ')
        self.assertEqual(status, 400)
        self.assertEqual(self.asked, [])


if __name__ == '__main__':
    unittest.main()
