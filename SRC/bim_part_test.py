# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""A panel's BIM part gives its roles and protocols; BIM down gives nothing, never an error."""
import unittest

import bim_part

PART = {"id": "keysight/33220a", "name": "Agilent 33220A", "roles": ["source", "monitoring"],
        "panel": {"frames": {"Generator.json": {}}},
        "protocols": {"scpi": {"set": {}, "do": {}, "hash": "x"}, "speaks": [{"kind": "protocol", "part": "protocol/visa"}]}}


class BimPart(unittest.TestCase):
    def setUp(self):
        bim_part._cache.clear()
        self.real = bim_part._fetch

    def tearDown(self):
        bim_part._fetch = self.real
        bim_part._cache.clear()

    def test_roles_and_a_summary_without_frames(self):
        bim_part._fetch = lambda pid: PART
        self.assertEqual(bim_part.roles("keysight/33220a"), ["source", "monitoring"])
        s = bim_part.summary("keysight/33220a")
        self.assertEqual(s["protocols"], {"speaks": ["protocol/visa"], "scpi": ["set", "do"]})
        self.assertNotIn("panel", s)

    def test_bim_down_or_a_bad_id_is_nothing(self):
        def down(pid):
            raise OSError("refused")
        bim_part._fetch = down
        self.assertEqual(bim_part.roles("keysight/33220a"), [])
        self.assertIsNone(bim_part.summary("keysight/33220a"))
        self.assertIsNone(bim_part.part("../etc"))


if __name__ == "__main__":
    unittest.main()
