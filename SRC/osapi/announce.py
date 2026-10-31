# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Telling the bus that this server wrote a file — facts, never contents.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import bus
import json
import os
import os_topics
import time

from osapi.context import OS_ROOT


# ---------------------------------------------------------------------------
# What this server writes to disk, and telling the bus about it
#
# THE RULE: everything that databases, databases through the bus.
#
# THE EXCEPTION, which is part of the rule rather than a violation of it
# (PLAN-06.04):
#
#   A store that carries its own consistency machinery - a numbered migration
#   ladder, a schema parity lock, transactional writes - writes DIRECTLY and
#   ANNOUNCES AFTERWARDS. It does not route its writes through a broker.
#
# The distinction that settles it: *routing* puts the broker in the write path,
# which costs transactionality and buys nothing a relational store does not
# already give. *Announcing* leaves the write exactly as it is and adds a message
# saying it happened. The bus does not want to carry the row; it wants to know
# that state changed, and only the second of those delivers it.
#
# So an announcement is FACTS AND NEVER THE PAYLOAD. An announcement carrying the
# row is a replication protocol, which is the thing being declined - and a second
# copy of the row on a public topic is also how a store with access control leaks
# past it.
#
# WHO CLAIMS THIS EXCEPTION TODAY: `APK:Softapps/oneScope/database/` - MySQL, an
# alter ladder under `mySQL/alter_00NN_*.sql`, and `check-schema-parity.js`
# holding it to a lock. Its `writeSidecars` announces through the same topic and
# the same five keys as `announce_write` below, via an injected announcer so the
# `@app/database` library keeps its own dependency surface (see that file, and
# `backend/src/services/busAnnounce.mts` for the transport).
#
# THE INVENTORY. Every `open(..., 'w')` in this file, and which kind it is:
#
#   path                                   builder            kind
#   -------------------------------------  -----------------  ------------------
#   system/bench.programs.json             bench_programs     generated artefact
#   system/os.modules.json      ┐          write_snapshots    generated artefact
#   system/displays.json        ├ SNAPSHOTS
#   system/project-apps.json    ┘
#   Artifacts/<id>.json                    document_intake    generated artefact
#   system/documents.ledger.json           document_intake    generated artefact
#
# **Every one of them is a generated artefact this server owns, and every one is
# under `APK:OS/`.** Nothing in this file opens anything under
# `APK:FrontEnd/Gui_Frames/` for writing: server.py is not what rewrites the
# committed capture-point frames.
#
# WHAT DOES: `discovery_sweep.py`, which this server starts unless `--no-sweep`,
# loads `.apk.scripts/build_capture_points.py` as a module and runs it, and THAT
# rewrites `APK:FrontEnd/Gui_Frames/6_Capture_Points/**` in place -- `checked`,
# `_rtt_ms`, `_row_state` and `snapshot_at` move on every sweep. So committed
# source is being rewritten by a live process one call away from here, not in
# here. See PLAN-01.05 and PLAN-06.05.

WRITE_ANNOUNCE_TOPIC = os_topics.WRITES


def announce_write(path, builder):
    """Say on the bus that a file was written. Facts, never contents.

    Path, builder, size and timestamp - and deliberately NOT the payload. An
    announcement carrying the row is a replication protocol, which is the thing
    being declined: the write happens as it always did, directly, and a message
    says it happened. That is what the bus actually wants out of a store with
    its own consistency rules - knowledge that state changed.

    Best effort and never fatal, for the same reason `poke_publish` is: a
    manifest that was written but not announced is still written, and failing
    the write because the broker was down would be strictly worse than the
    silence this replaces.
    """
    if not bus.available():
        return

    try:
        relative = os.path.relpath(path, os.path.dirname(OS_ROOT))
    except ValueError:
        relative = path
    body = json.dumps({
        'path': relative,
        'builder': builder,
        'bytes': os.path.getsize(path) if os.path.exists(path) else 0,
        'at': time.time(),
        'by': 'APK:OS/server.py',
    })
    try:
        bus.publish_one(WRITE_ANNOUNCE_TOPIC, body, client_id='apkos-writes')
    except Exception:                             # noqa: BLE001 — any broker fault
        pass
