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

IDENTITY IS SERIAL / MAC, NEVER THE ADDRESS. A box whose panel carries neither
(the 661xx supplies answer serial 0; the 3235 none) is listed as skipped with
the reason, never filed under its VISA resource: DHCP moves an address and the
GPIB gateway puts seven boxes behind one. Filing is idempotent — a box already
on a work order is `already`, not a second revision.
"""

import re
from datetime import datetime, timezone

import device_panels
from osapi.documents import MAC_RE, file_document, load_ledger


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _serial(value):
    """A serial that names one box: not empty, not all zeros."""
    s = str(value or '').strip()
    return '' if not s or re.fullmatch(r'0+', s) else s


def _mac(value):
    s = str(value or '').strip()
    return s.lower().replace('-', ':') if s and MAC_RE.match(s) else ''


def identity(record):
    """('serial', MODEL|SERIAL) or ('mac', mac) — what two records are the same box by — or None."""
    serial = _serial(record.get('serial'))
    if serial:
        return ('serial', f"{str(record.get('model') or '').strip().upper()}|{serial.upper()}")
    mac = _mac(record.get('mac'))
    return ('mac', mac) if mac else None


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
        serial, mac = _serial(dev.get('serial')), _mac(dev.get('mac'))
        if not model:
            skipped.append({'device': key, 'why': 'the panel names no model'})
            continue
        if not (serial or mac):
            skipped.append({'device': key, 'why': 'no serial or MAC — a box is never filed by its address'})
            continue
        doc = {'type': 'intake-order', 'subject': f'{model} {serial or mac}',
               'planned_at': at, 'planned_by': 'Intake · receive the bench',
               'device': key, 'model': model}
        if serial:
            doc['serial'] = serial
        if mac:
            doc['mac'] = mac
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
        for name in ('device', 'model', 'serial', 'mac', 'room'):
            if order.get(name):
                doc[name] = order[name]
        body, status = file_document(doc)
        if status != 200:
            return {'error': f"{order.get('id')}: {body.get('error')}", 'problems': body.get('problems'),
                    'code': 'bad_input', 'filed': filed}, status
        planned.add(identity(doc))
        filed.append(body['filed'])
    return {'filed': filed, 'already': already}, 200
