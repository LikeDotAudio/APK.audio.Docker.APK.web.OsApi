# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""bus_readings.py — PLUGIN.MACHINE's clock, read off the bus, without a broker.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/bus_readings_test.py
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bus_readings as b  # noqa: E402

DETAIL = 'APK.audio/System/BareMetal/MonitorProbes/LinuxDesktop/bench1/incoming/detail'


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class MachineClockTest(unittest.TestCase):
    def readings(self):
        clock = Clock()
        r = b.BusReadings(clock=clock)
        r.start = lambda: None            # no broker in a unit test
        return r, clock

    def test_the_clock_for_this_kernel_is_found_by_boot_id(self):
        r, _ = self.readings()
        r.feed(DETAIL, json.dumps({'hostname': 'bench1', 'clock': {
            'boot_id': 'k1', 'synchronised': True, 'timezone': 'America/Toronto', 'ntp_service': True}}))
        clock, host, age = r.machine_clock('k1')
        self.assertEqual(clock['synchronised'], True)
        self.assertEqual(host, 'bench1')
        self.assertEqual(age, 0)

    def test_another_kernel_or_no_word_is_unknown(self):
        r, _ = self.readings()
        r.feed(DETAIL, json.dumps({'clock': {'boot_id': 'k1', 'synchronised': True}}))
        self.assertEqual(r.machine_clock('k2'), (None, None, None))
        self.assertEqual(r.machine_clock(None), (None, None, None))

    def test_a_stale_word_is_not_trusted(self):
        r, clock = self.readings()
        r.feed(DETAIL, json.dumps({'clock': {'boot_id': 'k1', 'synchronised': True}}))
        clock.t += b.CLOCK_FRESH_S + 1
        self.assertEqual(r.machine_clock('k1'), (None, None, None))

    def test_a_detail_without_a_clock_is_ignored(self):
        r, _ = self.readings()
        r.feed(DETAIL, json.dumps({'hostname': 'bench1'}))
        r.feed('APK.audio/System/BareMetal/MonitorProbes/LinuxDesktop/bench1/incoming/state',
               json.dumps({'clock': {'boot_id': 'k1'}}))
        self.assertEqual(r.clocks, {})


if __name__ == '__main__':
    unittest.main()
