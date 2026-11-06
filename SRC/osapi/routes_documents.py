# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Documents and the records filed through them — `/api/documents`, `POST
/api/document`, `/api/v2/big-picture` (GET + POST; the IFC record), the
read-only v1 `/api/v1/big-picture` ≡ `/api/big-picture` (until 2027-01-01),
`POST /api/capture`, `POST /api/bench/program`.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import os

from osapi.context import DOCUMENTS_FILE, REPO_ROOT
from osapi.bench import save_program
from osapi.big_picture import (BIG_PICTURE_V1_SUNSET, BIG_PICTURE_V2, big_picture_digest,
                               read_big_picture, read_big_picture_v2, save_big_picture,
                               save_big_picture_v1)
from osapi.documents import document_schema, file_document, load_ledger, save_capture
from osapi.routing import GET, POST, deprecate
from osapi.work_orders import plan_work_orders, receive_bench


@GET.route('/api/documents')
def get_documents(self, path, qs):
    schema = document_schema()
    if schema is None:
        # 503, not 200-with-nothing. A reader cannot tell an empty graph
        # from an absent schema, and the two mean opposite things.
        return self.send_json(
            {'error': 'the document schema is missing or unreadable',
             'file': os.path.relpath(DOCUMENTS_FILE, REPO_ROOT)}, 503)
    ledger = load_ledger()
    return self.send_json({'types': schema.get('types', {}),
                           'envelope': schema.get('envelope', {}),
                           'documents': ledger.get('documents', [])})


@GET.route(BIG_PICTURE_V2)
def get_big_picture_v2(self, path, qs):
    # 06a's document of record as filed — IFC4X3_ADD2 STEP text — and the
    # digest a save has to quote back. Nothing filed yet answers ifc: null and
    # exists: false rather than 404 — see read_big_picture.
    return self.send_json(read_big_picture_v2())


@GET.route('/api/v1/big-picture', '/api/big-picture')
def get_big_picture(self, path, qs):
    # big-picture@1, READ-ONLY until it is removed on 2027-01-01: the IFC record
    # projected to the v1 JSON sheet (or the old JSON file before anything was
    # filed as IFC), marked deprecated with v2 as its successor.
    deprecate(self, BIG_PICTURE_V2, BIG_PICTURE_V1_SUNSET)
    return self.send_json({'sheet': read_big_picture(), 'digest': big_picture_digest()})


@POST.route('/api/bench/program')
def post_bench_program(self, path, payload):
    body, status = save_program(payload)
    return self.send_json(body, status)


@POST.route('/api/document')
def post_document(self, path, payload):
    body, status = file_document(payload)
    return self.send_json(body, status)


@POST.route(BIG_PICTURE_V2)
def post_big_picture_v2(self, path, payload):
    body, status = save_big_picture(payload)
    return self.send_json(body, status)


@POST.route('/api/v1/big-picture', '/api/big-picture')
def post_big_picture(self, path, payload):
    # Read-only since big-picture@2: 410, and nothing written.
    deprecate(self, BIG_PICTURE_V2, BIG_PICTURE_V1_SUNSET)
    body, status = save_big_picture_v1(payload)
    return self.send_json(body, status)


@POST.route('/api/capture')
def post_capture(self, path, payload):
    body, status = save_capture(payload)
    return self.send_json(body, status)


@POST.route('/api/intake/receive')
def post_intake_receive(self, path, payload):
    # No content: one intake-order per box the bench presents (ROAD-3511).
    body, status = receive_bench()
    return self.send_json(body, status)


@POST.route('/api/missions/plan')
def post_missions_plan(self, path, payload):
    # No content: one mission-plan per work order no plan names yet.
    body, status = plan_work_orders()
    return self.send_json(body, status)
