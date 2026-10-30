# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""machine_command.py — the confirmed write path, without a broker.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/machine_command_test.py
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machine_command as m  # noqa: E402

OS_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'OS'))
WIZARD = {'id': 'APK', 'name': 'Anthony', 'service': 'Wizard'}
RACK = {'id': 'RACK', 'name': 'Rack', 'service': 'Integrator'}
REBOOT = {'probe': 'LinuxDesktop', 'host': 'bench1', 'verb': 'power', 'action': 'cycle'}


class MachineCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['APKAUDIO_LOG_DIR'] = self.tmp.name
        os.environ['APK_MQTT_OPERATOR_USERNAME'] = 'apkaudio-operator'
        os.environ['APK_MQTT_OPERATOR_PASSWORD'] = 'pw'
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()
        for k in ('APKAUDIO_LOG_DIR', 'APK_MQTT_OPERATOR_USERNAME', 'APK_MQTT_OPERATOR_PASSWORD'):
            os.environ.pop(k, None)

    def publish(self, topic, body, user, password):
        self.sent.append((topic, json.loads(body), user))
        return ''

    def ask_and_confirm(self, req, who=WIZARD):
        body, status = m.handle(dict(req, identity=who), OS_ROOT, publish=self.publish)
        self.assertEqual(status, 200, body)
        return m.handle({'ticket': body['ticket'], 'confirm': True, 'identity': who}, OS_ROOT,
                        publish=self.publish), body

    def test_the_roster_is_the_shells_own(self):
        levels, rows = m.read_roster(OS_ROOT)
        self.assertEqual(levels['integrator'], 3)
        self.assertIn({'id': 'RACK', 'name': 'Rack', 'service': 'Integrator'}, rows)

    def test_who_may(self):
        self.assertEqual(m.authorise(WIZARD, OS_ROOT), '')
        self.assertEqual(m.authorise(RACK, OS_ROOT), '')
        self.assertIn('Integrator', m.authorise({'id': 'BOOTH', 'name': 'Booth', 'service': 'Operator'}, OS_ROOT))
        self.assertIn('not above', m.authorise({'id': 'RACK', 'name': 'Rack', 'service': 'Wizard'}, OS_ROOT))
        self.assertIn('roster', m.authorise({'id': 'APK', 'name': 'Mallory', 'service': 'Wizard'}, OS_ROOT))
        self.assertIn('signed in', m.authorise(None, OS_ROOT))

    def test_asking_publishes_nothing(self):
        body, status = m.handle(dict(REBOOT, identity=WIZARD), OS_ROOT, publish=self.publish)
        self.assertEqual(status, 200)
        self.assertIn('REBOOT', body['sentence'])
        self.assertIn('bench1', body['sentence'])
        self.assertEqual(self.sent, [])

    def test_a_confirmed_reboot_is_logged_then_sent_as_the_operator(self):
        (body, status), asked = self.ask_and_confirm(REBOOT)
        self.assertEqual(status, 200, body)
        topic, sent, user = self.sent[0]
        self.assertEqual(topic, 'APK.audio/System/BareMetal/MonitorProbes/LinuxDesktop/bench1/outgoing/command')
        self.assertEqual(user, 'apkaudio-operator')
        self.assertEqual(sent['session'], body['log_id'])
        self.assertEqual((sent['verb'], sent['action'], sent['operator']), ('power', 'cycle', 'APK/Anthony'))
        lines = [json.loads(x) for x in open(os.path.join(self.tmp.name, 'machine-commands.jsonl'))]
        self.assertEqual([x['outcome'] for x in lines], ['sending', 'published'])
        self.assertEqual(lines[0]['sentence'], asked['sentence'])
        self.assertEqual(lines[0]['log_id'], body['log_id'])

    def test_a_ticket_is_good_once_and_only_for_its_asker(self):
        body, _ = m.handle(dict(REBOOT, identity=WIZARD), OS_ROOT, publish=self.publish)
        _, status = m.handle({'ticket': body['ticket'], 'confirm': True, 'identity': RACK}, OS_ROOT, publish=self.publish)
        self.assertEqual(status, 403)
        _, status = m.handle({'ticket': body['ticket'], 'confirm': True, 'identity': WIZARD}, OS_ROOT, publish=self.publish)
        self.assertEqual(status, 410, 'the mismatched try spent it')
        self.assertEqual(self.sent, [])

    def test_an_expired_confirmation_is_asked_again(self):
        body, _ = m.handle(dict(REBOOT, identity=WIZARD), OS_ROOT, now=1000.0, publish=self.publish)
        _, status = m.handle({'ticket': body['ticket'], 'confirm': True, 'identity': WIZARD}, OS_ROOT,
                             now=1000.0 + 121, publish=self.publish)
        self.assertEqual(status, 410)

    def test_no_confirm_no_send(self):
        body, _ = m.handle(dict(REBOOT, identity=WIZARD), OS_ROOT, publish=self.publish)
        _, status = m.handle({'ticket': body['ticket'], 'identity': WIZARD}, OS_ROOT, publish=self.publish)
        self.assertEqual(status, 400)
        self.assertEqual(self.sent, [])

    def test_bad_actions_are_refused_before_a_ticket(self):
        for bad in ({'verb': 'run', 'name': 'rm -rf /'}, {'verb': 'power', 'action': 'hibernate'},
                    {'verb': 'run', 'name': 'uptime', 'argv': 'reboot'}, {'verb': 'power', 'action': 'off', 'mac': 'aa:bb:cc:00:11:22'}):
            body, status = m.handle(dict(REBOOT, **bad, identity=WIZARD) if 'action' in bad or 'name' in bad else bad,
                                    OS_ROOT, publish=self.publish)
            self.assertEqual(status, 400, (bad, body))
        _, status = m.handle(dict(REBOOT, host='a/b', identity=WIZARD), OS_ROOT, publish=self.publish)
        self.assertEqual(status, 400)
        _, status = m.handle(dict(REBOOT, host='+', identity=WIZARD), OS_ROOT, publish=self.publish)
        self.assertEqual(status, 400)

    def test_no_operator_credential_no_send(self):
        os.environ.pop('APK_MQTT_OPERATOR_PASSWORD')
        (body, status), _ = self.ask_and_confirm(REBOOT)
        self.assertEqual(status, 503)
        self.assertEqual(self.sent, [])

    def test_a_broker_refusal_is_said_and_logged(self):
        body, _ = m.handle(dict(REBOOT, identity=WIZARD), OS_ROOT, publish=self.publish)
        body, status = m.handle({'ticket': body['ticket'], 'confirm': True, 'identity': WIZARD}, OS_ROOT,
                                publish=lambda *a: 'the broker refused the publish: Not authorized')
        self.assertEqual(status, 502)
        lines = [json.loads(x) for x in open(os.path.join(self.tmp.name, 'machine-commands.jsonl'))]
        self.assertTrue(lines[-1]['outcome'].startswith('not published'))

    def test_wake_and_run_sentences(self):
        self.assertIn('Wake-on-LAN to aa:bb:cc:00:11:22',
                      m.sentence(dict(REBOOT, action='on', mac='aa:bb:cc:00:11:22')))
        self.assertIn('DRY RUN', m.sentence({'probe': 'P', 'host': 'h', 'verb': 'run', 'name': 'uptime', 'dry_run': True}))


if __name__ == '__main__':
    unittest.main()
