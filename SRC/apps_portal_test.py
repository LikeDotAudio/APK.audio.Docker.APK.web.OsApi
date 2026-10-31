# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""A soft app's `"app"` is carried only when it names a page under the portal.

SPOG moved from APK:SPOG/ to SPOG/ (2026-10-31): the old test was "starts with
APK:", which silently dropped the new spelling and the Launch Pad opened SPOG's
unbuilt source. The portal is whatever published.set.json carries."""
import unittest

from osapi import apps


class PortalPath(unittest.TestCase):
    def test_a_published_tree_is_a_portal_path(self):
        self.assertIn('SPOG', apps.portal_roots())
        self.assertTrue(apps.is_portal_path('SPOG/index.htm'))

    def test_the_older_apk_spelling_still_counts(self):
        self.assertTrue(apps.is_portal_path('APK:OS/index.html'))

    def test_a_folder_relative_page_is_not(self):
        self.assertFalse(apps.is_portal_path('index.html'))
        self.assertFalse(apps.is_portal_path('sub/index.html'))

    def test_place_app_carries_it(self):
        node = {'path': 'PODS/POD.THIN/WEB.SPOG'}
        apps.place_app(node, {'app': 'SPOG/index.htm'}, {})
        self.assertEqual(node.get('app'), 'SPOG/index.htm')


if __name__ == '__main__':
    unittest.main()
