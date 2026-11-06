# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""`variants` in a display.json: one icon per way an application can be run.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/display_variants_test.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from osapi.displays import expand_variants  # noqa: E402

BASE = {
    'id': 'Chorus', 'name': 'Chorus & Flanger', 'folder': 'Chorus', 'icon': '🌊',
    'group': 'Audio & DSP', 'subGroup': 'Instruments', 'kind': 'dsp', 'plugin': 'chorus',
    'description': 'the desk window', 'app': '', 'url': '', 'route': '', 'site': '',
    'frames': 3, 'panels': 'x', 'generated': True, 'autostart': True,
}

SAMPLER = 'APK:Softapps/AUDIO/AUDIO.Sampler/index.html#/chorus'


class Variants(unittest.TestCase):
    def test_no_variants_adds_nothing(self):
        self.assertEqual(expand_variants(BASE, {}), [])
        self.assertEqual(expand_variants(BASE, {'variants': 'nope'}), [])

    def test_a_variant_is_a_display_beside_its_owner(self):
        [v] = expand_variants(BASE, {'variants': [
            {'id': 'sampler', 'flag': '#/chorus', 'icon': '🎶', 'app': SAMPLER}]})
        self.assertEqual(v['id'], 'Chorus_sampler')
        self.assertEqual(v['variantOf'], 'Chorus')
        self.assertEqual(v['flag'], '#/chorus')
        self.assertEqual((v['group'], v['subGroup']), ('Audio & DSP', 'Instruments'))
        self.assertEqual(v['icon'], '🎶')
        self.assertEqual(v['name'], 'Chorus & Flanger #/chorus')
        self.assertEqual(v['kind'], 'web')
        self.assertEqual(v['app'], SAMPLER)
        self.assertTrue(v['url'].endswith('index.html#/chorus'))
        # The owner's engine and frames are not the variant's.
        self.assertEqual(v['plugin'], '')
        self.assertEqual((v['frames'], v['panels'], v['generated'], v['autostart']),
                         (0, '', False, False))

    def test_defaults_and_overrides(self):
        [v] = expand_variants(BASE, {'variants': [
            {'id': 'desk', 'flag': '?fx=chorus', 'name': 'Desk', 'kind': 'dsp',
             'plugin': 'chorus', 'route': '#/x'}]})
        self.assertEqual((v['name'], v['icon'], v['kind'], v['plugin'], v['route']),
                         ('Desk', '🌊', 'dsp', 'chorus', '#/x'))

    def test_a_variant_may_sit_in_another_sub_group_of_the_same_group(self):
        # Ingest & Capture › Audio Files: Transcribe on audio only (2026-11-06).
        [v] = expand_variants(BASE, {'variants': [
            {'id': 'files', 'flag': '?media=audio', 'app': SAMPLER, 'subGroup': 'Audio Files'}]})
        self.assertEqual((v['group'], v['subGroup']), ('Audio & DSP', 'Audio Files'))
        [w] = expand_variants(BASE, {'variants': [
            {'id': 'files', 'flag': '?media=audio', 'app': SAMPLER, 'subGroup': '  '}]})
        self.assertEqual(w['subGroup'], 'Instruments')

    def test_a_variant_that_opens_nothing_or_names_no_flag_is_dropped(self):
        self.assertEqual(expand_variants(BASE, {'variants': [
            {'id': 'a', 'flag': '-x'},              # opens nothing
            {'id': 'b', 'app': SAMPLER},            # no flag to show
            {'flag': '-c', 'app': SAMPLER},         # no id
            'junk']}), [])


if __name__ == '__main__':
    unittest.main()
