# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Documents filed against the identity envelope, and bench captures filed as documents.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import base64
import binascii
import bus
import json
import os
import os_topics
import re
from datetime import datetime

from osapi.announce import announce_write
from osapi.identity import MAC_RE, fixed_gpib
from osapi.context import (ARTIFACTS_DIR, DOCUMENTS_FILE, LEDGER_FILE, LEDGER_SEED_FILE, PIPELINE_FILE,
                            REPO_ROOT, load_json_file)


# --------------------------------------------------------------------------
# Documents — the identity envelope (PLAN-19.03, WP-5/WP-6/WP-7)
# --------------------------------------------------------------------------
#
# A document is what a run PRODUCED, filed so it can be found again. The shape
# is declared in system/documents.json, not here: this module reads that file
# and enforces it, so adding a document type is editing a data file rather than
# editing this server. That is the point of the keystone.
#
# The split that matters is planned_* versus actual_*. A record may carry only
# planned_* — that is an intention, a legitimate state, and NOT an incomplete
# record. It gains actual_* when the thing actually happens. Nothing here ever
# defaults one from the other.


#: Stamped by file_document, refused on input. See validate_document.
DERIVED_FIELDS = ('id', 'revision')


def document_schema():
    """The declared envelope and type graph, re-read per request.

    Deliberately not cached: this file is edited by hand while the server is
    up, and a cached schema means a type someone just declared is invisible
    until a restart, which is exactly the friction the data-file law exists to
    remove.

    RETURNS None WHEN THE FILE IS MISSING OR UNPARSEABLE, and both callers say
    so out loud. This used to fall back to `{'envelope': {}, 'types': {}}`, and
    an empty schema is not a smaller schema -- it is a DIFFERENT and confidently
    wrong one. With no envelope every field of every document is "unknown", so
    `POST /api/document` refused perfectly good records with a list of
    complaints about fields that are in fact declared; and `GET /api/documents`
    answered **200 with an empty graph**, which reads as "nothing has been
    filed" rather than "the schema is gone." That is the audit's own §2.1 law --
    a surface reporting success without a measured consequence -- sitting in the
    keystone of Wave 1 (20260827_AUDIT_HARVEST_PLAN.md §9.2)."""
    schema = load_json_file(DOCUMENTS_FILE, None)
    if not isinstance(schema, dict):
        return None
    return schema


def load_ledger():
    """Everything filed: the writable ledger, else the tracked seed it starts from.

    The writable ledger lives on the artifacts volume in the image
    (APKOS_LEDGER_FILE, see context.py); until the first document is filed
    there it does not exist, and the seed is what has been filed."""
    ledger = load_json_file(LEDGER_FILE, None)
    if not isinstance(ledger, dict) and LEDGER_FILE != LEDGER_SEED_FILE:
        ledger = load_json_file(LEDGER_SEED_FILE, None)
    if not isinstance(ledger, dict):
        ledger = {'documents': []}
    ledger.setdefault('documents', [])
    return ledger


def _device_problems(doc):
    """The optional device fields (`device`, `model`, `serial`, `mac`, `resource`, `room`).

    They are what lets a record name the box it is about, so a reader can join
    it to a discovered one. The join is serial / MAC, never a name or an
    address alone, so a serial that names no box (empty, all zeros — the 661xx
    supplies all answer 0) is refused rather than filed as an identity."""
    problems = []
    for name in ('device', 'model', 'serial', 'mac', 'resource', 'room'):
        value = doc.get(name)
        if value is not None and not isinstance(value, str):
            problems.append(f'{name} must be a string')
    serial = doc.get('serial')
    if isinstance(serial, str) and serial.strip() and re.fullmatch(r'0+', serial.strip()):
        problems.append(f'serial {serial!r} names no box — leave it out rather than file zeros')
    mac = doc.get('mac')
    if isinstance(mac, str) and mac.strip() and not MAC_RE.match(mac.strip()):
        problems.append(f'mac {mac!r} is not a MAC (six hex pairs, : or - between)')
    resource = doc.get('resource')
    if isinstance(resource, str) and resource.strip() and not fixed_gpib(resource):
        problems.append(f'resource {resource!r} is not a GPIB address — a bare IP names no box')
    return problems


def _envelope_fields(schema):
    """Every declared field, flattened, with its group."""
    out = {}
    for group, fields in (schema.get('envelope') or {}).items():
        if isinstance(fields, dict):
            for name, spec in fields.items():
                out[name] = (group, spec if isinstance(spec, dict) else {})
    return out


def validate_document(doc):
    """Everything wrong with this document, in the order a person would fix it."""
    if not isinstance(doc, dict):
        return ['document must be an object']

    schema = document_schema()
    if schema is None:
        return [f'the document schema is missing or unreadable: '
                f'{os.path.relpath(DOCUMENTS_FILE, REPO_ROOT)}. Nothing can be '
                f'filed until it is restored -- every field would read as '
                f'undeclared.']
    types = schema.get('types') or {}
    fields = _envelope_fields(schema)
    problems = []

    for key in doc:
        if key in DERIVED_FIELDS:
            problems.append(f'{key} is derived by the server and must not be sent')
        elif key not in fields:
            problems.append(f'unknown document field: {key}')

    tid = doc.get('type')
    if not tid:
        problems.append('a document needs a type')
    elif tid not in types:
        problems.append(f'unknown document type: {tid} '
                        f'(declared types are in system/documents.json)')

    # `id` and `revision` are DERIVED here, never accepted from the client —
    # the id lands in a filename position and the revision is a fact about what
    # is already filed, not a claim the caller gets to make. So they are
    # declared required in the envelope (every stored record has them) and
    # exempt from the required-on-input check.
    for name, (_group, spec) in fields.items():
        if spec.get('required') and name not in DERIVED_FIELDS and doc.get(name) in (None, '', []):
            problems.append(f'{name} is required')

    if not str(doc.get('subject') or '').strip():
        problems.append('a document needs a subject — what it is about')

    problems.extend(_device_problems(doc))

    verdict = doc.get('verdict')
    allowed = (fields.get('verdict', (None, {}))[1] or {}).get('enum') or []
    if verdict is not None and allowed and verdict not in allowed:
        problems.append(f'verdict must be one of {", ".join(allowed)} (got {verdict!r})')

    # A stage id is REFERENCED from pipeline.json, never restated. If a type
    # names a stage that file does not declare, the graph is already drifting
    # and the document should not be filed against it.
    if tid in types:
        try:
            stages = {st['id'] for st in load_json_file(PIPELINE_FILE, {}).get('stages', [])}
        except Exception:
            stages = set()
        stage = types[tid].get('stage')
        if stages and stage not in stages:
            problems.append(f'type {tid} names stage {stage!r}, which pipeline.json does not declare')

    for edge in ('planned_inputs', 'actual_inputs'):
        value = doc.get(edge)
        if value is not None and not isinstance(value, list):
            problems.append(f'{edge} must be a list of document ids')

    # An actual_* without actual_at is a measurement with no moment. The
    # reverse is fine: actual_at alone says it happened and nothing was read.
    actuals = [k for k in doc if k.startswith('actual_') and k != 'actual_at']
    if (actuals or 'verdict' in doc) and not doc.get('actual_at'):
        problems.append('actual_at is required once anything actual is recorded — '
                        'a measurement with no moment cannot be compared to a plan')

    return problems


def document_id(doc):
    """Derived here, never accepted from the client.

    It lands in a filename position under Artifacts/, so a subject called
    `../../etc` must not survive the trip even though nothing below opens it.
    """
    def slug(value):
        return re.sub(r'[^a-z0-9]+', '-', str(value or '').lower()).strip('-')
    stamp = re.sub(r'[^0-9]', '', str(doc.get('planned_at') or ''))[:14]
    return '-'.join(x for x in (slug(doc.get('type')), slug(doc.get('subject')), stamp) if x) or 'document'


def file_document(doc):
    """Validate, stamp, append to the ledger, and write the artifact.

    Returns (body, status). The ledger is one file rather than one file per
    document on purpose: the question anybody asks first is "what has been
    filed", and that should be one read.
    """
    problems = validate_document(doc)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    doc = dict(doc)
    doc['id'] = document_id(doc)

    ledger = load_ledger()

    # Same (type, subject) filed again is a new REVISION, and the previous one
    # is kept: a superseded verdict is evidence about the one that replaced it.
    prior = [d for d in ledger['documents']
             if d.get('type') == doc['type'] and d.get('subject') == doc['subject']]
    doc['revision'] = max([int(d.get('revision') or 1) for d in prior] or [0]) + 1
    if prior:
        doc['id'] = f"{doc['id']}-r{doc['revision']}"

    os.makedirs(ARTIFACTS_DIR, exist_ok=True)
    artifact_rel = os.path.join('APK:OS', 'Artifacts', doc['id'] + '.json')
    artifact_path = os.path.join(ARTIFACTS_DIR, doc['id'] + '.json')
    with open(artifact_path, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write('\n')
    announce_write(artifact_path, 'document_intake')
    doc.setdefault('artifact', artifact_rel)

    ledger['documents'].append(doc)
    os.makedirs(os.path.dirname(LEDGER_FILE), exist_ok=True)
    with open(LEDGER_FILE, 'w', encoding='utf-8') as fh:
        json.dump(ledger, fh, indent=2, ensure_ascii=False)
        fh.write('\n')
    announce_write(LEDGER_FILE, 'document_intake')

    return {'filed': doc['id'], 'type': doc['type'], 'subject': doc['subject'],
            'revision': doc['revision'], 'artifact': artifact_rel,
            'verdict': doc.get('verdict'),
            'documents': len(ledger['documents'])}, 200


# --------------------------------------------------------------------------
# Bench captures — a still, filed as evidence (PLAN-21.10)
# --------------------------------------------------------------------------
#
# A capture is filed as a `capture` document -- stage 07c, declared in
# documents.json, consuming a capture-point-set and producing a bench-run -- and
# not as a loose PNG. The envelope gives it a server-stamped identity and a
# revision; the five facts that make it evidence ride in `measurements`: which
# bench, which position, which source, at what time, and the unit under test. A
# picture without those records which pixels, not which unit.
#
# SUBJECT is the unit under test when one is declared and the bench when one is
# not. That fallback is visible in the record rather than hidden:
# `measurements.unit` is null and `measurements.unit_declared` is false, so a
# capture taken before the shop can say what is on the bench is filed as an
# honest picture of a POSITION rather than a dishonest one of a device.

CAPTURE_IMAGE_PREFIX = 'data:image/png;base64,'
MAX_CAPTURE_BYTES = 32 * 1024 * 1024


def save_capture(payload):
    """File one still from a bench camera as a `capture` document.

    Returns (body, status). The PNG is written beside the document artifact and
    referenced from it; the document is the record and the image is one of its
    fields, not the other way round.
    """
    if not isinstance(payload, dict):
        return {'error': 'a capture must be an object'}, 400

    problems = []
    bench = str(payload.get('bench') or '').strip()
    source = str(payload.get('source') or '').strip()
    if not bench:
        problems.append('a capture needs the bench it was taken at')
    if not source:
        problems.append('a capture needs the camera source it came from')

    image = payload.get('image') or ''
    if not isinstance(image, str) or not image.startswith(CAPTURE_IMAGE_PREFIX):
        problems.append('image must be a data:image/png;base64 URI — '
                        'that is what GetSourceScreenshot returns')
    elif len(image) > MAX_CAPTURE_BYTES:
        problems.append(f'image is larger than {MAX_CAPTURE_BYTES // (1024 * 1024)} MB')

    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    try:
        blob = base64.b64decode(image[len(CAPTURE_IMAGE_PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        return {'error': 'the image is not valid base64'}, 400
    if not blob.startswith(b'\x89PNG\r\n\x1a\n'):
        return {'error': 'the decoded image is not a PNG'}, 400

    unit = str(payload.get('unit') or '').strip()
    taken = payload.get('captured_at') or datetime.now().isoformat(timespec='seconds')

    document = {
        'type': 'capture',
        # The unit if the shop knows it, the position if it does not. Never a
        # blank: a document with no subject is not addressable.
        'subject': unit or bench,
        'planned_at': taken,
        'planned_by': str(payload.get('operator') or 'the bench'),
        'actual_at': taken,
        'actual_by': source,
        'measurements': {
            'bench': bench,
            'place': str(payload.get('place') or '').strip() or None,
            'position': str(payload.get('position') or '').strip() or None,
            'source': source,
            # The physical camera id from places.json, which owns a camera's
            # identity (PLAN-21.06). The OBS source name is a ROUTE to the lens;
            # this is the lens.
            'camera': str(payload.get('camera') or '').strip() or None,
            'unit': unit or None,
            'unit_declared': bool(unit),
            'captured_at': taken,
            'bytes': len(blob),
        },
    }

    problems = validate_document(document)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    # The image is written under the document's own derived id so the two
    # cannot drift apart, and it is written BEFORE the document so the record
    # never references a picture that is not there.
    os.makedirs(ARTIFACTS_DIR, exist_ok=True)
    image_id = document_id(document)
    image_name = image_id + '.png'
    with open(os.path.join(ARTIFACTS_DIR, image_name), 'wb') as fh:
        fh.write(blob)
    document['artifact'] = os.path.join('APK:OS', 'Artifacts', image_name)

    body, status = file_document(document)
    if status == 200:
        body['image'] = document['artifact']
        body['unit_declared'] = bool(unit)
        body['announced'] = announce_capture(document, body)
    return body, status


# Announcing a filed capture on the bus. `announce_write` says a FILE was written
# -- path, builder, bytes -- which is the right fact for a manifest and the wrong
# one for a capture: a reader wants to know that Bench A's overhead took a
# picture and where it went, not that `Artifacts/<hash>.png` appeared.
#
# FACTS AND NEVER THE PAYLOAD: which lens, which bench, which moment, how big,
# and the path it was filed at -- and emphatically not the image, which would put
# a megabyte of base64 on a topic every reader subscribed to `#` has to carry
# past.
#
# It lives on the SERVER rather than in either surface because filing is the
# event and this is where filing happens. Two callers already file captures and a
# third is a matter of time; an announcement each of them had to remember to make
# is one that eventually gets made two different ways.

CAPTURE_TOPIC = os_topics.CAPTURE_FILED


def announce_capture(document, filed):
    """Say on the bus that a still was filed. Facts, never the picture.

    Best effort and never fatal, for the same reason `announce_write` is: a
    capture that was filed but not announced is still filed, and failing the
    Take because the broker was down would lose the picture to save the
    message. Returns the reason it did not go out, or None.
    """
    if not bus.available():
        return 'paho-mqtt is not installed, so the capture was not announced'

    measured = document.get('measurements') or {}
    body = json.dumps({
        'filed': filed.get('filed'),
        'revision': filed.get('revision'),
        'subject': document.get('subject'),
        'camera': measured.get('camera'),
        'source': measured.get('source'),
        'bench': measured.get('bench'),
        'place': measured.get('place'),
        'position': measured.get('position'),
        'unit': measured.get('unit'),
        'unit_declared': measured.get('unit_declared'),
        'captured_at': measured.get('captured_at'),
        'bytes': measured.get('bytes'),
        'artifact': document.get('artifact'),
        'image': filed.get('image'),
        'by': 'APK:OS/server.py',
    })
    try:
        bus.publish_one(CAPTURE_TOPIC, body, client_id='apkos-capture')
        return None
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return f'broker did not take the announcement: {err}'
