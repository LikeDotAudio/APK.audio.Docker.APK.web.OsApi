# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""An 'SDK roles' verdict stored by an older rule is judged again on read-back.

The 66101A's certificate (2026-11-09) read 31/31 pass and FAILED: its SDK roles test said
'source: NOT backed by any passing command' although Set_Levels (rig) and Set_Output (set)
had passed. Roles are derived from the results, never measured, so today's rule applies."""
import unittest

from gui_certificate.verdict import rejudged, role_backing


def cert(roles_test, *extra):
    tests = [
        {'name': 'Read_IDN', 'command': 'Read_IDN', 'verb': 'get', 'scpi': '*IDN?', 'verdict': 'pass'},
        {'name': 'Set_Levels', 'command': 'Set_Levels', 'verb': 'rig', 'scpi': 'VOLT <voltage>;:CURR <current>', 'verdict': 'pass'},
        {'name': 'Set_Output', 'command': 'Set_Output', 'verb': 'set', 'scpi': 'OUTP <state>', 'verdict': 'pass'},
        {'name': 'module_settings', 'command': 'module_settings', 'verb': 'nab', 'scpi': 'VOLT?;:MEAS:VOLT?', 'verdict': 'pass', 'numeric': True},
        *extra, roles_test]
    return {'verdict': 'failed', 'gui_commands': [], 'tests': tests}


class RolesTest(unittest.TestCase):
    def test_a_stale_role_failure_is_lifted_when_todays_rule_backs_it(self):
        roles = {'name': 'SDK roles', 'verdict': 'fail', 'why': 'role source: no passing command backs it',
                 'roles': {'source': 'NOT backed by any passing command', 'metering': 'backed by …'}}
        c = rejudged(cert(roles))
        self.assertEqual(roles['verdict'], 'pass')
        self.assertEqual(roles['roles']['source'], 'backed by Set_Levels, Set_Output')
        self.assertEqual(c['verdict'], 'certified')
        self.assertEqual(c['verdict_was'], 'failed')

    def test_a_role_still_unbacked_stays_failed(self):
        roles = {'name': 'SDK roles', 'verdict': 'fail', 'roles': {'monitoring': 'x', 'source': 'x', 'metering': 'x'}}
        c = cert(roles)
        c['tests'] = [t for t in c['tests'] if t.get('verb') not in ('set', 'rig')]   # nothing sources now
        c['tests'].append(roles)
        self.assertEqual(rejudged(c)['verdict'], 'failed')
        self.assertEqual(roles['verdict'], 'fail')

    def test_common_commands_prove_the_link_not_a_role(self):
        b = role_backing([{'command': 'Clear', 'verb': 'set', 'scpi': '*CLS', 'verdict': 'pass'},
                          {'command': 'Err', 'verb': 'get', 'scpi': 'SYST:ERR?', 'verdict': 'pass'}])
        self.assertEqual(b, {'metering': [], 'source': [], 'monitoring': []})


if __name__ == '__main__':
    unittest.main()
