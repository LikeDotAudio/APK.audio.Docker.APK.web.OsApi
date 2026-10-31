# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/discovery/* maps path for path onto the Discovery Engine (routes_discovery.py)."""
import unittest

from osapi import routes_discovery as rd


class DiscoveryRelay(unittest.TestCase):
    def test_paths_map_onto_the_engine(self):
        self.assertEqual(rd.discovery_target('/discovery/'), rd.DISCOVERY_ORIGIN + '/')
        self.assertEqual(rd.discovery_target('/discovery/api/status'), rd.DISCOVERY_ORIGIN + '/api/status')
        self.assertEqual(rd.discovery_target('/discovery/api/x', 'a=1'), rd.DISCOVERY_ORIGIN + '/api/x?a=1')

    def test_other_paths_are_not_ours(self):
        self.assertIsNone(rd.discovery_target('/manager/api/status'))


if __name__ == '__main__':
    unittest.main()
