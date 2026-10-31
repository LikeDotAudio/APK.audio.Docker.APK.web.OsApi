# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""build_os_manifests.py — the snapshot writer that lives beside server.py.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/build_os_manifests_test.py
"""

import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, 'build_os_manifests.py')


class BuildOsManifests(unittest.TestCase):
    def test_help_writes_nothing_and_exits_0(self):
        done = subprocess.run([sys.executable, SCRIPT, '--help'], capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('--check', done.stdout)

    def test_an_unknown_flag_is_refused_before_anything_loads(self):
        done = subprocess.run([sys.executable, SCRIPT, '--nope'], capture_output=True, text=True,
                              timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn('Writing', done.stdout)

    def test_it_reads_server_from_this_folder(self):
        sys.path.insert(0, HERE)
        import build_os_manifests
        self.assertEqual(build_os_manifests.SERVER_PY, os.path.join(HERE, 'server.py'))
        self.assertEqual(os.path.dirname(build_os_manifests.SYSTEM_DIRECTORY),
                         build_os_manifests.OS_ROOT)


if __name__ == '__main__':
    unittest.main()
