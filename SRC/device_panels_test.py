#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""A presented panel becomes a console folder, and leaves with its device.

    python3 "PODS/POD.THIN/WEB.OsApi/SRC/device_panels_test.py"
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import device_panels  # noqa: E402

TOPIC = 'APK.audio/System/Gui/Panels/34401A_GPIB0-22'
METER = {
    'key': '34401A_GPIB0-22', 'folder': '34401A_GPIB0-22',
    'device': {'type': 'DMM', 'model': '34401A'},
    'placements': [
        {'at': 'Device_Consoles', 'frames': [
            {'path': '0_DMM_Instrument/0_DMM_Instrument.json', 'content': {'DMM_Instrument': {}}}]},
        {'at': 'Instruments/4_DMM', 'frames': [
            {'path': 'bench_only.json', 'content': {}}]},
    ],
}


class DevicePanelsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.panels = device_panels.DevicePanels(directory=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def walk(self):
        return sorted(os.path.relpath(os.path.join(b, f), self.tmp.name)
                      for b, _d, files in os.walk(self.tmp.name) for f in files)

    def test_console_placement_is_written_and_nothing_else(self):
        self.panels.feed(TOPIC, json.dumps(METER).encode())
        self.assertEqual(self.walk(), ['34401A_GPIB0-22/0_DMM_Instrument/0_DMM_Instrument.json'])

    def test_an_empty_payload_is_the_device_leaving(self):
        self.panels.feed(TOPIC, json.dumps(METER).encode())
        self.panels.feed(TOPIC, b'')
        self.assertEqual(self.walk(), [])

    def test_a_path_cannot_leave_the_mirror(self):
        evil = dict(METER, folder='..', placements=[
            {'at': 'Device_Consoles', 'frames': [{'path': '../../x.json', 'content': {}}]}])
        self.panels.feed(TOPIC, json.dumps(evil).encode())
        self.assertEqual(self.walk(), [])

    def test_foreign_topics_are_ignored(self):
        self.panels.feed('APK.audio/System/Gui/Discovered/x', json.dumps(METER).encode())
        self.assertEqual(self.walk(), [])


if __name__ == '__main__':
    unittest.main()
