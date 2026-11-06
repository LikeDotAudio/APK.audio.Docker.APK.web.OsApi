# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The Big Picture model — 06a's document of record, read and saved with a digest.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4); server.py re-exports
what other scripts read. Since 2026-11-06 the record is IFC (big-picture@2,
IFC-CORE-DELTAS cad-6): `big-picture.ifc`, the CAD's schematic IFC as STEP text,
on `/api/v2/big-picture`. big-picture@1 — the JSON sheet on `/api/v1/big-picture`
— is READ-ONLY for one release and removed on BIG_PICTURE_V1_REMOVAL below.
"""

import os
import tempfile
from datetime import datetime

from osapi.announce import announce_write
from osapi.big_picture_ifc import read_ifc
from osapi.context import OS_ROOT, file_digest, load_json_file


# --------------------------------------------------------------------------
# The Big Picture model — 06a's document of record
# --------------------------------------------------------------------------
#
# `system/documents.json` has declared a `big-picture` document since the type
# graph was written: stage 06a, consuming the flowchart, producing the
# simulation verdict and the drawing. Nothing on disk WAS one. The CAD.LIKE.AUDIO
# Big Picture entrance held its sheet in the browser's IndexedDB and nowhere
# else, so the one artefact the pipeline names between the flowchart and the
# bench lived in one laptop's browser profile and could not be read by anything
# — not the simulation, not a builder, not another machine.
#
# So the sheet gets a file, and this is the pair of routes that reads and writes
# it. The rules are the same three `save_program` established, for the same
# reasons, and one more that is this document's own:
#
#   validate     the group tree is checked HERE, not only in the browser. A
#                cycle or a placement in two groups makes `groupBounds`
#                non-terminating or double-drawn, and the file is the record —
#                a reader that is not the app it came from has no chance of
#                repairing it.
#   compare-and-swap  two windows on two benches both have the sheet open. The
#                second save must refuse rather than take the first one's work,
#                because a drawing is not re-drawable with one keypress.
#   read back    what the FILE says, not what the dict in memory says.
#
# WHAT IS NOT VALIDATED, ON PURPOSE: block DEFINITIONS. The catalogue is code
# (`src/flow/catalog.ts`), a saved sheet holds placements referencing it by id,
# and a placement whose definition has since left the catalogue is skipped by
# every reader rather than crashing one. Freezing the catalogue into the
# document would make last week's symbols outlive this week's.

# APKOS_BIG_PICTURE_FILE puts the sheet on the os-artifacts volume in the image:
# under system/ it sat in the image layer and a rebuild erased the drawing
# (ROAD-3511, the same fault as the documents ledger). That name is the v1 JSON
# file, now only ever read; the IFC record sits beside it unless
# APKOS_BIG_PICTURE_IFC_FILE names it.
BIG_PICTURE_FILE = (os.environ.get('APKOS_BIG_PICTURE_FILE')
                    or os.path.join(OS_ROOT, 'system', 'big-picture.json'))
BIG_PICTURE_IFC_FILE = (os.environ.get('APKOS_BIG_PICTURE_IFC_FILE')
                        or os.path.splitext(BIG_PICTURE_FILE)[0] + '.ifc')

#: A sheet larger than this is a runaway rather than a drawing. 4 MB of STEP is
#: roughly ten thousand placements; the bench has ninety-four devices.
MAX_BIG_PICTURE_BYTES = 4 * 1024 * 1024

BIG_PICTURE_SCHEMA = 'cad.like.audio/big-picture@2'
BIG_PICTURE_V2 = '/api/v2/big-picture'

# --- big-picture@1: read-only for one release, then removed -------------------
#
# From 2026-11-06 (big-picture@2) v1 GET answers the IFC record projected back to
# the v1 JSON sheet (or, before anything is filed as IFC, the old JSON file, so
# the CAD can open it and file it as IFC), with Deprecation / Sunset / Link
# headers; v1 POST answers 410. ON BIG_PICTURE_V1_REMOVAL delete the v1 routes in
# routes_documents.py, save_big_picture_v1, the legacy-file branch of
# read_big_picture, the CAD's V1_ENDPOINT read, and contract/big-picture@1.
BIG_PICTURE_V1_REMOVAL = '2027-01-01'
BIG_PICTURE_V1_SUNSET = 'Fri, 01 Jan 2027 00:00:00 GMT'


def validate_big_picture(sheet):
    """Everything wrong with this sheet, in the order a person would fix it."""
    problems = []
    if not isinstance(sheet, dict):
        return ['a big picture must be an object']

    for field in ('placements', 'connectors', 'groups'):
        if not isinstance(sheet.get(field), list):
            problems.append(f'{field} must be a list')
    if problems:
        return problems

    placement_ids = set()
    for placement in sheet['placements']:
        if not isinstance(placement, dict):
            problems.append('every placement must be an object')
            break
        pid = placement.get('id')
        if not isinstance(pid, int):
            problems.append('every placement needs an integer id')
        elif pid in placement_ids:
            problems.append(f'two placements share the id {pid}')
        else:
            placement_ids.add(pid)
        if not isinstance(placement.get('definitionId'), str):
            problems.append(f'placement {pid} does not say which definition it is')

    # --- the two group invariants, restated from `src/core/types.ts` ---------
    #
    # One owner per placement, one parent per group, and no cycles. They are
    # what makes the box a group is drawn as computable at all: a placement in
    # two groups is drawn inside two boxes, and a group inside itself has no
    # bounds and no bottom.
    group_ids = set()
    owner_of_placement = {}
    parent_of_group = {}
    for group in sheet['groups']:
        if not isinstance(group, dict):
            problems.append('every group must be an object')
            break
        gid = group.get('id')
        if not isinstance(gid, int):
            problems.append('every group needs an integer id')
            continue
        if gid in group_ids:
            problems.append(f'two groups share the id {gid}')
            continue
        group_ids.add(gid)
        if not str(group.get('name') or '').strip():
            problems.append(f'group {gid} has no name')

        members = group.get('members')
        children = group.get('children')
        if not isinstance(members, list) or not isinstance(children, list):
            problems.append(f'group {gid} needs a members list and a children list')
            continue

        for member in members:
            if member not in placement_ids:
                problems.append(f'group {gid} holds placement {member}, '
                                'which is not on the sheet')
            elif member in owner_of_placement:
                problems.append(f'placement {member} is in group '
                                f'{owner_of_placement[member]} and group {gid} — '
                                'a placement belongs to at most one group')
            else:
                owner_of_placement[member] = gid

        for child in children:
            if child in parent_of_group:
                problems.append(f'group {child} is inside group '
                                f'{parent_of_group[child]} and group {gid} — '
                                'a group has at most one parent')
            else:
                parent_of_group[child] = gid

    for child, parent in parent_of_group.items():
        if child not in group_ids:
            problems.append(f'group {parent} holds group {child}, '
                            'which is not on the sheet')

    # Walk each group up to a root. A chain longer than the number of groups
    # has re-entered itself, which is exactly the cycle test — and it needs no
    # recursion and no visited set per group.
    for gid in group_ids:
        seen = 0
        walk = gid
        while walk in parent_of_group:
            walk = parent_of_group[walk]
            seen += 1
            if seen > len(group_ids):
                problems.append(f'group {gid} is inside itself, '
                                'by way of its own children')
                break

    for connector in sheet['connectors']:
        if not isinstance(connector, dict):
            problems.append('every connector must be an object')
            break
        for end in ('from', 'to'):
            side = connector.get(end)
            if not isinstance(side, dict) or side.get('placementId') not in placement_ids:
                problems.append(f"connector {connector.get('id')} has a "
                                f'{end} end that is not a placement on this sheet')

    return problems


def _mtime(path):
    try:
        return datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec='seconds')
    except OSError:
        return None


def _read_text(path):
    try:
        with open(path, 'r', encoding='utf-8', newline='') as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _empty_sheet():
    return {'placements': [], 'connectors': [], 'groups': [],
            'nextPlacementId': 1, 'nextConnectorId': 1, 'nextGroupId': 1,
            'saved_at': None, 'exists': False}


def validate_big_picture_ifc(text):
    """(sheet, problems) for a filed sheet's STEP text.

    The group tree is checked on the IFC itself (big_picture_ifc: one
    IfcRelAssignsToGroup / IfcRelAggregates owner per occurrence, one parent per
    group, no cycles); only when that holds is its projection held to the sheet
    rules above (ids, definitions, connector ends) — a tree already known broken
    would only be reported twice in other words."""
    sheet, problems = read_ifc(text)
    if sheet is None or problems:
        return sheet, problems
    return sheet, validate_big_picture(sheet)


def read_big_picture():
    """The sheet in big-picture@1's JSON shape — v1's read-only route and the work orders.

    The IFC record when there is one, projected (big_picture_ifc.sheet_from_ifc);
    before anything was filed as IFC, the old JSON file; else an empty sheet that
    is still a sheet. An absent file is NOT an error: the first person to open
    06a has not drawn anything yet, and answering 404 would make the app choose
    between 'the server is broken' and 'the drawing is empty' with no way to tell.
    """
    text = _read_text(BIG_PICTURE_IFC_FILE)
    if text is not None:
        sheet, _problems = read_ifc(text)
        if sheet is None:
            sheet = _empty_sheet()
            sheet['unreadable'] = (_problems or ['the IFC record cannot be read'])[0]
        sheet['saved_at'] = _mtime(BIG_PICTURE_IFC_FILE)
        sheet['exists'] = True
        return sheet
    sheet = load_json_file(BIG_PICTURE_FILE, None)
    if not isinstance(sheet, dict):
        return _empty_sheet()
    sheet['exists'] = True
    return sheet


def big_picture_digest():
    """The digest v1's read quotes: the IFC record's, else the old JSON file's."""
    return file_digest(BIG_PICTURE_IFC_FILE) or file_digest(BIG_PICTURE_FILE)


def read_big_picture_v2():
    """The big-picture@2 `read` body: the filed STEP text as it sits on disk, and its digest."""
    text = _read_text(BIG_PICTURE_IFC_FILE)
    if text is None:
        return {'schema': BIG_PICTURE_SCHEMA, 'ifc': None, 'digest': None,
                'exists': False, 'saved_at': None}
    return {'schema': BIG_PICTURE_SCHEMA, 'ifc': text, 'digest': file_digest(BIG_PICTURE_IFC_FILE),
            'exists': True, 'saved_at': _mtime(BIG_PICTURE_IFC_FILE),
            'bytes': len(text.encode('utf-8'))}


def save_big_picture_v1(payload):
    """big-picture@1 is read-only: every v1 write is refused, nothing is touched."""
    return {'error': 'big-picture@1 is read-only since 2026-11-06 and is removed on '
                     f'{BIG_PICTURE_V1_REMOVAL}: the Big Picture is filed as IFC — '
                     f'POST {BIG_PICTURE_V2} with schema {BIG_PICTURE_SCHEMA} '
                     '(the CAD does this from File ▸ Save to Big Picture). Nothing was written.',
            'successor': BIG_PICTURE_V2}, 410


def save_big_picture(payload):
    """Write the whole sheet's IFC, refusing a save that would land on somebody else's.

    Returns (body, status). The STEP text is written WHOLE and byte for byte as
    the CAD wrote it — never merged, never re-serialised: a drawing is one
    statement about one bench, a server that merged two people's group trees
    would be inventing a third drawing neither of them made, and the bytes are
    what the digest is of. The compare-and-swap below is what makes writing it
    whole safe.
    """
    if not isinstance(payload, dict):
        return {'error': 'a big picture write must be an object'}, 400
    schema = payload.get('schema')
    if schema is not None and schema != BIG_PICTURE_SCHEMA:
        return {'error': f'{BIG_PICTURE_V2} takes {BIG_PICTURE_SCHEMA}, not {schema}'}, 400

    text = payload.get('ifc')
    if isinstance(text, str) and len(text.encode('utf-8')) > MAX_BIG_PICTURE_BYTES:
        return {'error': f'that sheet is larger than '
                         f'{MAX_BIG_PICTURE_BYTES // (1024 * 1024)} MB'}, 413
    sheet, problems = validate_big_picture_ifc(text)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    # --- compare-and-swap ---------------------------------------------------
    #
    # `base` is the digest the client read. Absent means "I did not read one",
    # which is only honest for a first save, so it is accepted only when there
    # is no file. Every other save states what it is replacing.
    before = file_digest(BIG_PICTURE_IFC_FILE)
    base = payload.get('base')
    if before is not None and base != before:
        return {'error': 'big-picture.ifc changed while this sheet was being '
                         'edited — another window saved first. Nothing was '
                         'written, so their drawing is intact. Re-open the '
                         'sheet, put your groups back on top of theirs, and '
                         'save again.',
                'digest': before}, 409

    data = text.encode('utf-8')
    folder = os.path.dirname(BIG_PICTURE_IFC_FILE)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.big-picture.', suffix='.ifc', dir=folder)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, BIG_PICTURE_IFC_FILE)
    except OSError as err:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return {'error': f'big-picture.ifc could not be written: {err}'}, 500

    # --- read-back ----------------------------------------------------------
    try:
        with open(BIG_PICTURE_IFC_FILE, 'rb') as fh:
            landed = fh.read()
    except OSError:
        landed = None
    if landed != data:
        return {'error': 'big-picture.ifc does not read back as what was just '
                         'written — something replaced the file between the '
                         'write and the read-back. Check it before saving '
                         'again.'}, 500

    announce_write(BIG_PICTURE_IFC_FILE, 'big_picture')

    return {'saved': True,
            'digest': file_digest(BIG_PICTURE_IFC_FILE),
            'saved_at': _mtime(BIG_PICTURE_IFC_FILE) or datetime.now().isoformat(timespec='seconds'),
            'placements': len(sheet['placements']),
            'connectors': len(sheet['connectors']),
            'groups': len(sheet['groups']),
            'bytes': len(data)}, 200
