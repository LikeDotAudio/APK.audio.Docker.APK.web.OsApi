# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""PLUGIN.NETGEAR's serial-keyed tree and the netgear-cli argv contract, no broker.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/netgear_bus_test.py

Since PLUGIN.NETGEAR c5db749 a switch is filed under its device id
(`…/netgear/Device/<serial>/<leaf>`) and the verbatim bodies of `device`, `poe`
and `neighbors` moved to `<leaf>-vendor`. This server keys by the envelope's
`host` and answers netgear-cli's shape from the `-vendor` leaves.
"""

import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bus_readings      # noqa: E402
import netgear_switches  # noqa: E402

DEFAULT_PUSHLOG = netgear_switches.PUSHLOG_FILE        # before any test patches it

TREE = 'APK.audio/System/Protocols/netgear/Device/7FS959530007C'
HOST = '10.201.100.164'
CONTRACT = os.path.join(HERE, '..', '..', '..', 'POD.THICK', 'PLUGINS', 'PLUGIN.NETGEAR', 'SRC',
                        'apkaudio-netgear', 'tests', 'fixtures', 'osapi_cli_contract.json')


def envelope(leaf, data, host=HOST):
    return json.dumps({'host': host, 'device': '7FS959530007C', 'leaf': leaf,
                       'at': '2026-10-30T09:00:00Z', 'atMs': 1, 'source': 'apkaudio-netgear',
                       'data': data}).encode()


class SerialKeyedTree(unittest.TestCase):
    def setUp(self):
        self.clock = [100.0]
        self.readings = bus_readings.BusReadings(clock=lambda: self.clock[0])
        self.readings.start = lambda: None
        patcher = mock.patch.object(bus_readings, 'READINGS', self.readings)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_leaf_is_found_by_the_host_the_envelope_names(self):
        self.readings.feed(f'{TREE}/device-vendor', envelope('device-vendor', {'model': 'M4350'}))
        got, age = self.readings.netgear_leaf(HOST, 'device-vendor')
        self.assertEqual(got['data'], {'model': 'M4350'})
        self.assertEqual(age, 0)

    def test_a_cleared_retained_topic_drops_its_key(self):
        self.readings.feed(f'{TREE}/poe-vendor', envelope('poe-vendor', {'ports': []}))
        self.readings.feed(f'{TREE}/poe-vendor', b'')
        self.assertEqual(self.readings.netgear_leaf(HOST, 'poe-vendor'), (None, None))

    def test_device_info_answers_the_verbatim_body_not_the_apk_document(self):
        self.readings.feed(f'{TREE}/state', json.dumps({'host': HOST, 'reachable': True}).encode())
        self.readings.feed(f'{TREE}/device', envelope('device', {'schema': 'netgear.device/1'}))
        self.readings.feed(f'{TREE}/device-vendor', envelope('device-vendor', {'deviceInfo': 'x'}))
        answer = netgear_switches.read_from_bus(HOST, 'device-info')
        self.assertEqual(answer['deviceInfo'], 'x')
        self.assertEqual(answer['_bus']['leaf'], 'device-vendor')

    def test_every_leaf_read_is_one_the_agent_publishes(self):
        published = {'state', 'device', 'device-vendor', 'ports-vendor', 'ports-config', 'poe',
                     'poe-vendor', 'neighbors', 'neighbors-vendor', 'lag', 'networks',
                     'profile-templates'}            # PLUGIN.NETGEAR src/publish.rs LEAVES
        used = set(netgear_switches.COMMAND_LEAVES.values())
        for _kind, keys in netgear_switches.COMMAND_COMPOSITIONS.values():
            used |= set(keys.values())
        self.assertLessEqual(used, published)


class InventoryKeys(unittest.TestCase):
    """NETWORK.Switch: vendors served, rows keyed by serial / MAC, the push log out of its tree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        rows = {'switches': [
            {'id': 'switch-1', 'host': HOST, 'vendor': 'netgear', 'serial': '7FS959530007C',
             'mac': '28:94:01:7C:04:94'},
            {'id': 'switch-2', 'host': '10.201.100.178', 'vendor': 'netgear', 'mac': '28:94:01:7D:EA:01'},
            {'id': 'switch-3', 'host': '10.201.100.184', 'vendor': 'netgear'}]}
        files = {'SWITCHES_FILE': os.path.join(d, 'switches.json'),
                 'PUSHLOG_SEED': os.path.join(d, 'seed-pushlog.json'),
                 'PUSHLOG_FILE': os.path.join(d, 'state', 'netgear-pushlog.json')}
        with open(files['SWITCHES_FILE'], 'w') as fh:
            json.dump(rows, fh)
        with open(files['PUSHLOG_SEED'], 'w') as fh:
            json.dump({'entries': [{'endpoint': 'seed'}]}, fh)
        for name, value in files.items():
            patcher = mock.patch.object(netgear_switches, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.files = files

    def test_the_inventory_carries_the_vendor_list_and_each_row_s_key(self):
        body, status = netgear_switches.list_inventory()
        self.assertEqual(status, 200)
        self.assertEqual(body['vendors'], list(netgear_switches.VENDORS))
        self.assertEqual([r['key'] for r in body['switches']],
                         ['7FS959530007C', '28:94:01:7D:EA:01', 'switch-3'])

    def test_a_route_key_may_be_serial_mac_or_the_legacy_id(self):
        for key in ('7FS959530007C', '28-94-01-7c-04-94', '2894017C0494', 'switch-1'):
            self.assertEqual(netgear_switches.find_switch(key)['id'], 'switch-1', key)
        self.assertIsNone(netgear_switches.find_switch('nope'))
        body, status = netgear_switches.remove_switch('28:94:01:7D:EA:01')
        self.assertEqual((status, body['id']), (200, 'switch-2'))

    def test_the_push_log_is_written_to_state_and_the_tracked_seed_is_only_read(self):
        self.assertEqual(netgear_switches.pushlog()[0]['entries'], [{'endpoint': 'seed'}])
        switch = netgear_switches.find_switch('switch-1')
        netgear_switches.log_push(switch, '/api/v1/x', {}, {'a': 1}, {'ok': True})
        with open(self.files['PUSHLOG_SEED']) as fh:
            self.assertEqual(json.load(fh), {'entries': [{'endpoint': 'seed'}]})
        with open(self.files['PUSHLOG_FILE']) as fh:
            entries = json.load(fh)['entries']
        self.assertEqual(entries[-1]['switch_key'], '7FS959530007C')
        self.assertEqual(entries[-1]['result'], 'success')

    def test_the_default_log_folder_is_not_inside_the_switch_app(self):
        self.assertFalse(os.path.abspath(DEFAULT_PUSHLOG).startswith(os.path.abspath(netgear_switches.APP_ROOT)))


class CliContract(unittest.TestCase):
    """PLUGIN.NETGEAR's tests/fixtures/osapi_cli_contract.json, held from this side."""

    def setUp(self):
        if not os.path.isfile(CONTRACT):
            self.skipTest('PLUGIN.NETGEAR is not in this checkout')
        with open(CONTRACT, encoding='utf-8') as fh:
            self.contract = json.load(fh)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tool = os.path.join(self.tmp.name, 'netgear-cli')
        with open(self.tool, 'w') as fh:
            fh.write('#!/bin/sh\n')
        os.chmod(self.tool, os.stat(self.tool).st_mode | stat.S_IXUSR)

    def argv(self, args):
        seen = []

        def run(command, **_kw):
            seen.append(command)
            return mock.Mock(returncode=0, stdout='{}', stderr='')
        with mock.patch.dict(os.environ, {'APKOS_NETGEAR_CLI': self.tool,
                                          'NETGEAR_USERNAME': 'u', 'NETGEAR_PASSWORD': 'p'}), \
                mock.patch.object(netgear_switches.subprocess, 'run', run):
            netgear_switches.run_cli(args)
        return seen[0][1:]

    def test_the_read_commands_are_the_contract_s(self):
        self.assertEqual(sorted(netgear_switches.COMMANDS), sorted(self.contract['commands']))

    def test_read_argv_shape(self):
        want = [{'<command>': 'ports', '<host>': 'h', '<user>': 'u', '<secret>': 'p'}.get(x, x)
                for x in self.contract['read_argv']]
        self.assertEqual(self.argv(['ports', 'h']), want)

    def test_set_argv_shape(self):
        sub = {'<host>': 'h', '<user>': 'u', '<secret>': 'p', '<endpoint>': '/api/v1/x',
               '<json>': '{"a": 1}'}
        want = [sub.get(x, x) for x in self.contract['set_argv']]
        self.assertEqual(self.argv(['set', 'h', '--endpoint', '/api/v1/x', '--data', '{"a": 1}']), want)


if __name__ == '__main__':
    unittest.main()
