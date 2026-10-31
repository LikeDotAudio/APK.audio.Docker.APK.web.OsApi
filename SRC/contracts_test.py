# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The publisher's halves of two cross-repo contracts, held from this side.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/contracts_test.py

  · DATA.NETWORK's `NETWORK.json` — the interface announcement: its topic and
    its payload keys are what os_topics.candidate_topic and
    network_candidates.candidates() produce.
  · INSTRUMENTS' `families.json` — os_roots resolves a family through it,
    and falls back to the prefix rule for a tree without it.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import network_candidates  # noqa: E402
import os_roots            # noqa: E402
import os_topics           # noqa: E402

PODS = os.path.join(HERE, '..', '..', '..')
NETWORK_JSON = os.path.join(PODS, 'POD.THICK', 'DATA', 'DATA.NETWORK', 'SRC', 'NETWORK.json')
NODE = 'enp12s0-345A60BE6FE8'


class NetworkAnnounce(unittest.TestCase):
    def setUp(self):
        if not os.path.isfile(NETWORK_JSON):
            self.skipTest('DATA.NETWORK is not in this checkout')
        with open(NETWORK_JSON, encoding='utf-8') as fh:
            self.contract = json.load(fh)['NETWORK']

    def test_the_topic_is_the_contract_s(self):
        template = self.contract['blocks']['Identity']['fields']['topic']['lbl']
        self.assertEqual(os_topics.candidate_topic(NODE), template.replace('{node}', NODE))

    def test_a_row_carries_exactly_the_contract_s_payload_keys(self):
        kind = next(iter(network_candidates.CANDIDATE_FOR))
        fake = mock.Mock()
        fake.report_network.return_value = {'Network': {'blocks': {'Physical': {'data': [{
            'kind': kind, 'interface': 'enp12s0', 'mac': '34:5A:60:BE:6F:E8', 'state': 'up',
            'carrier': 'yes', 'speed': '1000Mb/s', 'addresses': '10.0.0.2/24',
            'driver': 'igb'}]}}}}
        with mock.patch.object(network_candidates, '_reporter', lambda: fake):
            rows = network_candidates.candidates()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], NODE)
        self.assertEqual(sorted(rows[0]), sorted(self.contract['payload']['fields']))


class InstrumentFamilies(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = self.tmp.name

    def test_families_json_names_the_folder(self):
        os.makedirs(os.path.join(self.lib, 'Scopes-2026'))
        with open(os.path.join(self.lib, 'families.json'), 'w') as fh:
            json.dump({'version': 1, 'prefix': 'INSTRUMENT.', 'legacy_prefixes': ['INSTRUMENT:'],
                       'families': {'Oscilloscope': 'Scopes-2026'}}, fh)
        self.assertEqual(os_roots.family_directory(self.lib, 'Oscilloscope'),
                         os.path.join(self.lib, 'Scopes-2026'))
        self.assertEqual(os_roots.family_name('Scopes-2026', self.lib), 'Oscilloscope')
        self.assertEqual(os_roots.family_name('INSTRUMENT:DMM', self.lib), 'DMM')

    def test_without_the_file_the_prefix_rule_stands(self):
        os.makedirs(os.path.join(self.lib, 'INSTRUMENT.DMM'))
        self.assertEqual(os_roots.family_directory(self.lib, 'DMM'),
                         os.path.join(self.lib, 'INSTRUMENT.DMM'))
        self.assertEqual(os_roots.family_name('INSTRUMENT.DMM', self.lib), 'DMM')
        self.assertEqual(os_roots.family_name('Bare', self.lib), 'Bare')

    def test_the_real_library_resolves_every_family_it_declares(self):
        library = os_roots.komand_library()
        path = os.path.join(library, 'families.json')
        if not os.path.isfile(path):
            self.skipTest('no INSTRUMENTS/families.json in this checkout')
        with open(path, encoding='utf-8') as fh:
            declared = json.load(fh)['families']
        for name, folder in declared.items():
            self.assertEqual(os_roots.family_directory(library, name), os.path.join(library, folder))
            self.assertEqual(os_roots.family_name(folder, library), name)


if __name__ == '__main__':
    unittest.main()
