# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""netgear_switches.cli_binary() — an installed netgear-cli, never a sibling's cargo target.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/netgear_cli_test.py
"""

import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import netgear_switches  # noqa: E402


def _tool(directory):
    path = os.path.join(directory, 'netgear-cli')
    with open(path, 'w') as fh:
        fh.write('#!/bin/sh\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


class CliBinary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def env(self, **values):
        base = {'APKOS_NETGEAR_CLI': '', 'PATH': '', 'CARGO_HOME': os.path.join(self.tmp.name, 'none')}
        base.update(values)
        return mock.patch.dict(os.environ, base)

    def test_an_explicit_path_wins(self):
        tool = _tool(self.tmp.name)
        with self.env(APKOS_NETGEAR_CLI=tool):
            self.assertEqual(netgear_switches.cli_binary(), tool)

    def test_an_explicit_path_that_is_not_there_is_not_installed(self):
        with self.env(APKOS_NETGEAR_CLI=os.path.join(self.tmp.name, 'missing')):
            self.assertIsNone(netgear_switches.cli_binary())

    def test_path_then_cargo_home(self):
        tool = _tool(self.tmp.name)
        with self.env(PATH=self.tmp.name):
            self.assertEqual(netgear_switches.cli_binary(), tool)
        os.makedirs(os.path.join(self.tmp.name, 'cargo', 'bin'))
        installed = _tool(os.path.join(self.tmp.name, 'cargo', 'bin'))
        with self.env(CARGO_HOME=os.path.join(self.tmp.name, 'cargo')):
            self.assertEqual(netgear_switches.cli_binary(), installed)

    def test_nothing_installed_says_how_to_install(self):
        with self.env():
            self.assertIsNone(netgear_switches.cli_binary())
            self.assertIn('cargo install --path', netgear_switches.run_cli(['ports', 'h'])['error'])

    def test_no_cargo_subprocess_and_no_target_folder(self):
        with open(netgear_switches.__file__, encoding='utf-8') as fh:
            source = fh.read()
        self.assertNotIn("'cargo', 'metadata'", source)
        self.assertNotIn("'target'", source)


if __name__ == '__main__':
    unittest.main()
