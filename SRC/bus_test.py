# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""bus.py and os_topics.py — the one MQTT adapter and the one topic table, no broker.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/bus_test.py
"""

import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bus        # noqa: E402
import os_topics  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEGMENT = re.compile(r'^[A-Za-z0-9_-]+$')


class Credentials(unittest.TestCase):
    def test_anonymous_without_a_username(self):
        with mock.patch.dict(os.environ, {'APK_MQTT_USERNAME': '', 'APK_MQTT_PASSWORD': 'x'}):
            self.assertIsNone(bus.credentials())

    def test_a_half_set_pair_is_anonymous(self):
        with mock.patch.dict(os.environ, {'APK_MQTT_USERNAME': 'u', 'APK_MQTT_PASSWORD': ''}):
            self.assertIsNone(bus.credentials())
            self.assertIn('half set', bus.describe())

    def test_the_pair_when_set(self):
        with mock.patch.dict(os.environ, {'APK_MQTT_USERNAME': 'u', 'APK_MQTT_PASSWORD': 'p'}):
            self.assertEqual(bus.credentials(), ('u', 'p'))


@unittest.skipUnless(bus.available(), 'paho-mqtt is not installed')
class Clients(unittest.TestCase):
    def test_default_identity_is_applied(self):
        with mock.patch.dict(os.environ, {'APK_MQTT_USERNAME': 'u', 'APK_MQTT_PASSWORD': 'p'}):
            client = bus.client('apk-test')
        self.assertEqual(client._username, b'u')

    def test_an_explicit_pair_wins(self):
        with mock.patch.dict(os.environ, {'APK_MQTT_USERNAME': 'u', 'APK_MQTT_PASSWORD': 'p'}):
            client = bus.client('apk-test', auth=('operator', 'secret'), mqtt5=True)
        self.assertEqual(client._username, b'operator')
        self.assertEqual(client._protocol, bus.mqtt.MQTTv5)

    def test_one_shot_publishers_carry_host_port_and_auth(self):
        with mock.patch.dict(os.environ, {'APK_MQTT_USERNAME': 'u', 'APK_MQTT_PASSWORD': 'p'}), \
                mock.patch.object(bus.mqtt_publish, 'single') as single, \
                mock.patch.object(bus.mqtt_publish, 'multiple') as multiple:
            bus.publish_one('t', 'b', retain=True, client_id='c')
            bus.publish_many([{'topic': 't', 'payload': 'b'}], client_id='c')
        kwargs = single.call_args.kwargs
        self.assertEqual((kwargs['hostname'], kwargs['port'], kwargs['retain']),
                         (bus.BROKER_HOST, bus.BROKER_PORT, True))
        self.assertEqual(kwargs['auth'], {'username': 'u', 'password': 'p'})
        self.assertEqual(multiple.call_args.kwargs['auth'], {'username': 'u', 'password': 'p'})


class OneAdapter(unittest.TestCase):
    def test_no_module_but_bus_builds_a_paho_client(self):
        """The audit's finding, held: paho is constructed in bus.py and nowhere else."""
        offenders = []
        for root, _dirs, files in os.walk(HERE):
            for name in files:
                if not name.endswith('.py') or name in ('bus.py', 'bus_test.py'):
                    continue
                with open(os.path.join(root, name), encoding='utf-8') as fh:
                    text = fh.read()
                if re.search(r'import paho|mqtt\.Client\(|mqtt_publish\.', text):
                    offenders.append(os.path.relpath(os.path.join(root, name), HERE))
        self.assertEqual(offenders, [])

    def test_no_module_spells_a_topic_root_literally(self):
        offenders = []
        for root, _dirs, files in os.walk(HERE):
            for name in files:
                if not name.endswith('.py') or name.endswith('_test.py') or name == 'os_topics.py':
                    continue
                with open(os.path.join(root, name), encoding='utf-8') as fh:
                    for number, line in enumerate(fh, 1):
                        code = line.split('#', 1)[0]
                        if re.search(r"""['"]APK\.audio/""", code):
                            offenders.append(f'{name}:{number}')
        self.assertEqual(offenders, [])


class Topics(unittest.TestCase):
    def test_built_on_the_contract_root(self):
        self.assertEqual(os_topics.ROOT, 'APK.audio')
        self.assertEqual(os_topics.MACHINE_FILTER,
                         'APK.audio/System/BareMetal/MonitorProbes/+/+/incoming/detail')
        self.assertEqual(os_topics.PING_FILTER, 'APK.audio/System/Protocols/ping/Device/+')
        self.assertEqual(os_topics.protocol_devices('visa'), 'APK.audio/System/Protocols/visa/Device/#')
        self.assertEqual(os_topics.NETGEAR_FILTER, 'APK.audio/System/Protocols/netgear/Device/+/+')
        self.assertEqual(os_topics.KOMAND_ACTIVITY, 'APK.audio/System/Protocols/komand/Activity')
        self.assertEqual(os_topics.CAPTURE_POINT_POKE, 'APK.audio/System/CapturePoints/Poke')
        self.assertEqual(os_topics.gui_display('Test_Display'), 'APK.audio/Gui/Display/Test_Display')
        # The six that were built on ROOT until the contracts declared them.
        self.assertEqual(os_topics.DEVICE_GROUPS_STATE, 'APK.audio/System/DeviceGroups/State')
        self.assertEqual(os_topics.DEVICE_GROUPS_COMMAND, 'APK.audio/System/DeviceGroups/Command')
        self.assertEqual(os_topics.HOUR_CHIME_STATE, 'APK.audio/System/HourChime/State')
        self.assertEqual(os_topics.HOUR_CHIME_STRUCK, 'APK.audio/System/HourChime/Struck')
        self.assertEqual(os_topics.CAPTURE_FILED, 'APK.audio/System/Capture/Filed')
        self.assertEqual(os_topics.WRITES, 'APK.audio/System/Writes')
        self.assertEqual(os_topics.PANELS_ROOT, 'APK.audio/System/Gui/Panels')
        self.assertEqual(os_topics.candidate_topic('enp12s0-345A60BE6FE8'),
                         'APK.audio/System/BareMetal/NETWORK/enp12s0-345A60BE6FE8/announce')
        with self.assertRaises(os_topics.TopicError):
            os_topics.candidate_topic('bad/name')

    def test_the_contract_is_the_pinned_edition(self):
        self.assertEqual(os_topics.CONTRACT_VERSION, os_topics.PINNED_CONTRACT_VERSION)

    # contracts/rust/tests/sanitize_segment.rs, the same vectors.
    def test_sanitize_segment_matches_the_rust_lock(self):
        s = os_topics.sanitize_segment
        self.assertEqual(s('Garage speaker'), 'Garage_speaker')
        self.assertEqual(s('Studio 2.4'), 'Studio_2_4')
        self.assertEqual(s('  Living Room TV.  '), 'Living_Room_TV')
        self.assertEqual(s('printer._ipp._tcp.local.'), 'printer__ipp__tcp_local')
        self.assertEqual(s('10.201.100.164'), '10_201_100_164')
        for raw in ('a/b+c#d', '', '///', '###', '+', '..:..', '____', 'Ünïcödé nàme',
                    '\t\n mixed \r whitespace \t', 'device:0a1b2c'):
            self.assertRegex(s(raw), SEGMENT)


if __name__ == '__main__':
    unittest.main()
