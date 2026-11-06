# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Intake files a work order per box, Missions a plan per order — by serial / MAC (ROAD-3511)."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import device_panels  # noqa: E402
from osapi import documents, work_orders  # noqa: E402


def panel(model, serial, at='Instruments/4_DMM', resource='TCPIP::44.44.44.222::gpib7,2::INSTR'):
    return json.dumps({'key': f'{model}_{serial or "x"}', 'folder': model,
                       'device': {'model': model, 'serial': serial, 'type': 'DMM', 'resource': resource},
                       'placements': [{'at': 'Device_Consoles', 'frames': []}, {'at': at, 'frames': []}]})


SHEET = {'placements': [], 'groups': []}


@pytest.fixture
def bench(tmp_path, monkeypatch):
    seed = tmp_path / 'seed.json'
    seed.write_text(json.dumps({'documents': [{'type': 'simulation-verdict', 'subject': 'rc', 'id': 'v1'}]}))
    monkeypatch.setattr(documents, 'LEDGER_SEED_FILE', str(seed))
    monkeypatch.setattr(documents, 'LEDGER_FILE', str(tmp_path / 'volume' / 'ledger.json'))
    monkeypatch.setattr(documents, 'ARTIFACTS_DIR', str(tmp_path / 'artifacts'))
    monkeypatch.setattr(documents, 'announce_write', lambda *_a: None)
    monkeypatch.setattr(work_orders, 'read_big_picture', lambda: dict(SHEET))
    panels = device_panels.DevicePanels(directory=str(tmp_path / 'panels'))
    panels.start = lambda: None
    root = device_panels.PANELS_ROOT
    panels.feed(f'{root}/54641D_MY42000747', panel('54641D', 'MY42000747'))
    panels.feed(f'{root}/66102A_gw', panel('66102A', '0', resource='TCPIP::44.44.44.222::gpib7,30,1::INSTR'))
    panels.feed(f'{root}/33210A_ip', panel('33210A', '', resource='TCPIP::44.44.44.164::INSTR'))
    panels.feed(f'{root}/dnssd', panel('Chromecast', 'ABC123456', at='Device_Consoles'))
    return panels


def test_intake_files_one_order_per_box_by_serial_and_never_twice(bench):
    body, status = work_orders.receive_bench(bench, now='2026-11-05T10:00:00Z')
    assert status == 200 and body['boxes'] == 3, body          # the DNS-SD console is not a box
    assert len(body['filed']) == 2
    assert body['skipped'] == [{'device': '33210A_ip', 'why': 'no serial, MAC or GPIB address — a box is never filed by its IP'}]
    ledger = documents.load_ledger()['documents']
    assert ledger[0]['id'] == 'v1', 'the seed is carried onto the volume'
    supply = next(d for d in ledger if d.get('model') == '66102A')
    assert supply['resource'] == 'TCPIP::44.44.44.222::GPIB7,30,1::INSTR' and 'serial' not in supply
    order = next(d for d in ledger if d.get('model') == '54641D')
    assert (order['type'], order['serial'], order['model'], order['device']) == \
        ('intake-order', 'MY42000747', '54641D', '54641D_MY42000747')
    again, _ = work_orders.receive_bench(bench, now='2026-11-05T11:00:00Z')
    assert again['filed'] == [] and sorted(again['already']) == ['54641D_MY42000747', '66102A_gw']


def test_missions_plan_each_order_once_naming_the_same_box(bench):
    work_orders.receive_bench(bench, now='2026-11-05T10:00:00Z')
    body, status = work_orders.plan_work_orders(now='2026-11-05T10:05:00Z')
    assert status == 200 and len(body['filed']) == 2
    ledger = documents.load_ledger()['documents']
    plan = next(d for d in ledger if d['type'] == 'mission-plan' and d.get('serial'))
    order = next(d for d in ledger if d['type'] == 'intake-order' and d.get('serial'))
    assert plan['serial'] == 'MY42000747' and plan['planned_inputs'] == [order['id']]
    assert any(d['type'] == 'mission-plan' and d.get('resource') for d in ledger)
    assert work_orders.plan_work_orders()[0]['filed'] == []


def test_the_envelope_refuses_a_zero_serial_and_a_bad_mac(bench):
    base = {'type': 'intake-order', 'subject': 'x', 'planned_at': '2026-11-05T10:00:00Z'}
    assert any('names no box' in p for p in documents.validate_document(dict(base, serial='000')))
    assert any('is not a MAC' in p for p in documents.validate_document(dict(base, mac='44.44.44.222')))
    assert any('bare IP' in p for p in documents.validate_document(dict(base, resource='TCPIP::44.44.44.164::INSTR')))
    assert documents.validate_document(dict(base, resource='GPIB0::28::INSTR')) == []
    assert documents.validate_document(dict(base, serial='MY1', mac='00:30:d3:05:70:7e', room='Lab', model='m', device='d')) == []


def test_the_device_list_takes_serials_from_live_panels_and_drops_moved_addresses():
    from osapi import devices
    rows = [
        {'key': '33210A/Dev0', 'model': '33210A', 'resource': 'TCPIP::44.44.44.171::INSTR', 'status': 'offline',
         'prefix': 'p/1', 'fields': {'serial': 'PLACEHOLDER1'}},
        {'key': '34401A/Dev3', 'model': '34401A', 'resource': 'TCPIP::44.44.44.222::gpib7,11::INSTR',
         'status': 'offline', 'prefix': 'p/2', 'fields': {}},
        {'key': '54641D/Dev1', 'model': '54641D', 'resource': 'TCPIP::44.44.44.222::gpib7,16::INSTR',
         'status': 'offline', 'prefix': 'p/3', 'fields': {}},
        {'key': '8903B/Dev0', 'model': '8903B', 'resource': 'GPIB0::28::INSTR', 'status': 'offline',
         'prefix': 'p/4', 'fields': {'serial': '2940A01234'}}]
    boxes = {'33210A_MY1': {'model': '33210A', 'serial': 'MY1', 'resource': 'TCPIP::44.44.44.164::INSTR'},
             '4263A_31': {'model': '4263A', 'serial': '31', 'resource': 'TCPIP::44.44.44.222::gpib7,11::INSTR'},
             '54641D_MY2': {'model': '54641D', 'serial': 'MY2', 'resource': 'TCPIP0::44.44.44.222::gpib7,16::INSTR'}}
    kept, superseded = devices.join_live_boxes(rows, boxes)
    by = {d['key']: d for d in kept}
    assert by['54641D/Dev1']['serial'] == 'MY2' and by['54641D/Dev1']['status'] == 'online'
    assert by['8903B/Dev0']['serial'] == '', 'the snapshot\'s serial column is never trusted'
    assert sorted(s['key'] for s in superseded) == ['33210A/Dev0', '34401A/Dev3']
    assert by['33210A_MY1']['serial'] == 'MY1' and by['4263A_31']['resource'].endswith('gpib7,11::INSTR')


def test_a_box_placed_in_a_room_on_the_big_picture_gives_its_plan_that_room(bench, monkeypatch):
    work_orders.receive_bench(bench, now='2026-11-05T10:00:00Z')
    work_orders.plan_work_orders(now='2026-11-05T10:05:00Z')
    sheet = {'placements': [{'id': 1, 'definitionId': 'bim.agilent/54641d', 'serial': 'MY42000747'},
                            {'id': 2, 'definitionId': 'bim.agilent/66102a',
                             'resource': 'TCPIP::44.44.44.222::GPIB7,30,1::INSTR'}],
             'groups': [{'id': 1, 'name': 'Bench A', 'members': [1, 2]}]}
    monkeypatch.setattr(work_orders, 'read_big_picture', lambda: sheet)
    body, _ = work_orders.plan_work_orders(now='2026-11-05T11:00:00Z')
    assert len(body['filed']) == 2, 'both newly placed boxes are planned again'
    plans = [d for d in documents.load_ledger()['documents'] if d['type'] == 'mission-plan' and d.get('room')]
    assert sorted(p['room'] for p in plans) == ['Bench A', 'Bench A'] and all(p['revision'] == 2 for p in plans)
    assert work_orders.plan_work_orders()[0]['filed'] == [], 'same room: nothing new'
