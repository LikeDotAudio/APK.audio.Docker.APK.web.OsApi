# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Work orders and plans that name the box they are about (ROAD-3511).

Intake (stage 01) and Missions (stage 02) were declared in system/documents.json
from the start — `intake-order` produces `mission-plan` — and nothing ever filed
one, so the Schematic's DESCRIBED and DECIDED states had a reader and no data.
These two routes are the filers:

  POST /api/intake/receive   one `intake-order` per box on the bench that has
                             not had one: every live panel placed under
                             Instruments (device_panels.PANELS.boxes), named by
                             its serial or MAC.
  POST /api/missions/plan    one `mission-plan` per work order no plan names
                             yet, carrying the same device fields and the order
                             as its planned input.

BOTH TAKE NO CONTENT. The body is ignored: what is filed comes from what the
bench presents and what the ledger holds, so the shell offering the button is
offering a name, not a write of its own (core/api/api.js, OS.API_WRITE_PATHS).

IDENTITY IS SERIAL / MAC, ELSE A FIXED GPIB ADDRESS — NEVER AN IP. A box whose
panel carries no serial (the 661xx supplies answer 0; the 3235 none) is filed
by its GPIB address, which is set on the box (osapi/identity.py, ROAD-3538); a
box at a bare TCPIP::host::INSTR with no serial is listed as skipped, because
DHCP moves an address. Filing is idempotent — a box already on a work order is
`already`, not a second revision.
"""

from datetime import datetime, timezone

import device_panels
from osapi.documents import file_document, load_ledger
from osapi.identity import box_mac, box_serial, fixed_gpib


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def identity(record):
    """What two records are the same box by: ('serial', MODEL|SERIAL), ('mac', mac),
    or ('gpib', the fixed GPIB resource) — or None."""
    serial = box_serial(record.get('serial'))
    if serial:
        return ('serial', f"{str(record.get('model') or '').strip().upper()}|{serial.upper()}")
    mac = box_mac(record.get('mac'))
    if mac:
        return ('mac', mac)
    gpib = fixed_gpib(record.get('resource'))
    return ('gpib', gpib) if gpib else None


def _filed(ledger, doc_type):
    return {identity(d) for d in ledger.get('documents', [])
            if d.get('type') == doc_type and identity(d)}


def receive_bench(panels=None, now=None):
    """File an intake-order per box the bench presents and no order names. Returns (body, status)."""
    panels = panels or device_panels.PANELS
    boxes = panels.boxes()
    if not boxes and panels.error:
        code = 'bus_missing' if 'paho' in str(panels.error).lower() else 'broker_unreachable'
        return {'error': f'the bench presents no boxes — the panel feed is down: {panels.error}',
                'code': code}, 503

    at = now or _now()
    known = _filed(load_ledger(), 'intake-order')
    filed, already, skipped = [], [], []
    for key, dev in sorted(boxes.items()):
        model = str(dev.get('model') or '').strip()
        serial, mac = box_serial(dev.get('serial')), box_mac(dev.get('mac'))
        gpib = '' if serial or mac else fixed_gpib(dev.get('resource'))
        if not model:
            skipped.append({'device': key, 'why': 'the panel names no model'})
            continue
        if not (serial or mac or gpib):
            skipped.append({'device': key, 'why': 'no serial, MAC or GPIB address — a box is never filed by its IP'})
            continue
        doc = {'type': 'intake-order', 'subject': f'{model} {serial or mac or gpib}',
               'planned_at': at, 'planned_by': 'Intake · receive the bench',
               'device': key, 'model': model}
        if serial:
            doc['serial'] = serial
        if mac:
            doc['mac'] = mac
        if gpib:
            doc['resource'] = gpib
        if identity(doc) in known:
            already.append(key)
            continue
        body, status = file_document(doc)
        if status != 200:
            return {'error': f'{key}: {body.get("error")}', 'problems': body.get('problems'),
                    'code': 'bad_input', 'filed': filed}, status
        known.add(identity(doc))
        filed.append(body['filed'])
    return {'filed': filed, 'already': already, 'skipped': skipped, 'boxes': len(boxes)}, 200


def plan_work_orders(now=None):
    """File a mission-plan per work order that no plan names yet. Returns (body, status)."""
    ledger = load_ledger()
    planned = _filed(ledger, 'mission-plan')
    at = now or _now()
    filed, already = [], []
    for order in ledger.get('documents', []):
        if order.get('type') != 'intake-order' or not identity(order):
            continue
        if identity(order) in planned:
            already.append(order.get('id'))
            continue
        doc = {'type': 'mission-plan', 'subject': f"service {order.get('subject')}",
               'planned_at': at, 'planned_by': 'Missions · plan the work orders',
               'planned_inputs': [order.get('id')]}
        for name in ('device', 'model', 'serial', 'mac', 'resource', 'room'):
            if order.get(name):
                doc[name] = order[name]
        body, status = file_document(doc)
        if status != 200:
            return {'error': f"{order.get('id')}: {body.get('error')}", 'problems': body.get('problems'),
                    'code': 'bad_input', 'filed': filed}, status
        planned.add(identity(doc))
        filed.append(body['filed'])
    return {'filed': filed, 'already': already}, 200
