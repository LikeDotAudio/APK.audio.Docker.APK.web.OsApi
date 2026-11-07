# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""osapi/routes_qualified.py — the evidence a GRAB is compiled from. python3 routes_qualified_test.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from osapi.routes_qualified import qualified  # noqa: E402

A, B = 'visa/DMM/34401A/DevttyUSB0', 'visa/DMM/34401A/DevttyUSB3'
ROWS = [
    (A, ':FUNC?', 1, None, 10.0),
    (B, ':FUNC?', 1, None, 5.0),
    (A, ':VOLT:RANG?', 0, 'no answer', 11.0),          # an early link failure: unknown
    (B, ':VOLT:RANG?', 1, None, 12.0),                 # ...and the other unit answered
    (A, ':CAL:SEC:STAT?', 0, 'refused: -113,"Undefined header"', 13.0),
    (A, ':TRIG:SOUR?', 0, 'timeout', 14.0),            # unknown, not bad
    ('visa/Power/66104A/Dev1', ':VOLT?', 1, None, 1.0),
]


class Qualified(unittest.TestCase):
    def test_a_query_is_qualified_when_any_unit_answered_it_alone(self):
        m = qualified(ROWS)['34401A']
        self.assertEqual([q['command'] for q in m['qualified']], [':FUNC?', ':VOLT:RANG?'])
        self.assertEqual(m['qualified'][0]['units'], [A, B])
        self.assertEqual(m['qualified'][0]['first'], 5.0)

    def test_only_a_refusal_is_bad_and_link_failures_are_unknown(self):
        m = qualified(ROWS)['34401A']
        self.assertEqual([r['command'] for r in m['refused']], [':CAL:SEC:STAT?'])
        self.assertNotIn(':TRIG:SOUR?', [q['command'] for q in m['qualified']])

    def test_each_unit_counts_its_own_qualified_and_not(self):
        pu = qualified(ROWS)['34401A']['per_unit']
        self.assertEqual(pu[A], {'qualified': 1, 'refused': 1, 'unknown': 2})
        self.assertEqual(pu[B], {'qualified': 2, 'refused': 0, 'unknown': 0})

    def test_models_are_kept_apart_and_can_be_asked_for_one(self):
        self.assertEqual(set(qualified(ROWS)), {'34401A', '66104A'})
        self.assertEqual(set(qualified(ROWS, '66104A')), {'66104A'})
        self.assertEqual(qualified(ROWS)['66104A']['family'], 'Power')


if __name__ == '__main__':
    unittest.main(verbosity=1)
