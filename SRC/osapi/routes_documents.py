# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Documents and the records filed through them — `/api/documents`, `POST
/api/document`, `/api/big-picture` (GET + POST), `POST /api/capture`, `POST
/api/bench/program`.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import os

from osapi.context import DOCUMENTS_FILE, REPO_ROOT, file_digest
from osapi.bench import save_program
from osapi.big_picture import BIG_PICTURE_FILE, read_big_picture, save_big_picture
from osapi.documents import document_schema, file_document, load_ledger, save_capture
from osapi.routing import GET, POST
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


@GET.route('/api/v1/big-picture', '/api/big-picture')
def get_big_picture(self, path, qs):
    # 06a's document of record, and the digest a save has to quote back.
    # An absent file answers an empty sheet rather than 404 — see
    # read_big_picture.
    sheet = read_big_picture()
    return self.send_json({'sheet': sheet,
                           'digest': file_digest(BIG_PICTURE_FILE)})


@POST.route('/api/bench/program')
def post_bench_program(self, path, payload):
    body, status = save_program(payload)
    return self.send_json(body, status)


@POST.route('/api/document')
def post_document(self, path, payload):
    body, status = file_document(payload)
    return self.send_json(body, status)


@POST.route('/api/v1/big-picture', '/api/big-picture')
def post_big_picture(self, path, payload):
    body, status = save_big_picture(payload)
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
