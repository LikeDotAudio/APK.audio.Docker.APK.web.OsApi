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


@pytest.fixture
def bench(tmp_path, monkeypatch):
    seed = tmp_path / 'seed.json'
    seed.write_text(json.dumps({'documents': [{'type': 'simulation-verdict', 'subject': 'rc', 'id': 'v1'}]}))
    monkeypatch.setattr(documents, 'LEDGER_SEED_FILE', str(seed))
    monkeypatch.setattr(documents, 'LEDGER_FILE', str(tmp_path / 'volume' / 'ledger.json'))
    monkeypatch.setattr(documents, 'ARTIFACTS_DIR', str(tmp_path / 'artifacts'))
    monkeypatch.setattr(documents, 'announce_write', lambda *_a: None)
    panels = device_panels.DevicePanels(directory=str(tmp_path / 'panels'))
    panels.start = lambda: None
    root = device_panels.PANELS_ROOT
    panels.feed(f'{root}/54641D_MY42000747', panel('54641D', 'MY42000747'))
    panels.feed(f'{root}/66102A_gw', panel('66102A', '0'))
    panels.feed(f'{root}/dnssd', panel('Chromecast', 'ABC123456', at='Device_Consoles'))
    return panels


def test_intake_files_one_order_per_box_by_serial_and_never_twice(bench):
    body, status = work_orders.receive_bench(bench, now='2026-11-05T10:00:00Z')
    assert status == 200 and body['boxes'] == 2, body          # the DNS-SD console is not a box
    assert len(body['filed']) == 1
    assert body['skipped'] == [{'device': '66102A_gw', 'why': 'no serial or MAC — a box is never filed by its address'}]
    ledger = documents.load_ledger()['documents']
    assert ledger[0]['id'] == 'v1', 'the seed is carried onto the volume'
    order = ledger[-1]
    assert (order['type'], order['serial'], order['model'], order['device']) == \
        ('intake-order', 'MY42000747', '54641D', '54641D_MY42000747')
    again, _ = work_orders.receive_bench(bench, now='2026-11-05T11:00:00Z')
    assert again['filed'] == [] and again['already'] == ['54641D_MY42000747']


def test_missions_plan_each_order_once_naming_the_same_box(bench):
    work_orders.receive_bench(bench, now='2026-11-05T10:00:00Z')
    body, status = work_orders.plan_work_orders(now='2026-11-05T10:05:00Z')
    assert status == 200 and len(body['filed']) == 1
    plan = documents.load_ledger()['documents'][-1]
    assert plan['type'] == 'mission-plan' and plan['serial'] == 'MY42000747'
    assert plan['planned_inputs'] == [documents.load_ledger()['documents'][1]['id']]
    assert work_orders.plan_work_orders()[0]['filed'] == []


def test_the_envelope_refuses_a_zero_serial_and_a_bad_mac(bench):
    base = {'type': 'intake-order', 'subject': 'x', 'planned_at': '2026-11-05T10:00:00Z'}
    assert any('names no box' in p for p in documents.validate_document(dict(base, serial='000')))
    assert any('is not a MAC' in p for p in documents.validate_document(dict(base, mac='44.44.44.222')))
    assert documents.validate_document(dict(base, serial='MY1', mac='00:30:d3:05:70:7e', room='Lab', model='m', device='d')) == []
