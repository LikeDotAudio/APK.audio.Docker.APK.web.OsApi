# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The Big Picture model — 06a's document of record, read and saved with a digest.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import os
from datetime import datetime

from osapi.announce import announce_write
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
# (ROAD-3511, the same fault as the documents ledger).
BIG_PICTURE_FILE = (os.environ.get('APKOS_BIG_PICTURE_FILE')
                    or os.path.join(OS_ROOT, 'system', 'big-picture.json'))

#: A sheet larger than this is a runaway rather than a drawing. 4 MB of JSON is
#: roughly forty thousand placements; the bench has ninety-four devices.
MAX_BIG_PICTURE_BYTES = 4 * 1024 * 1024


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


def read_big_picture():
    """The sheet as it sits on disk, or an empty one that is still a sheet.

    An absent file is NOT an error: the first person to open 06a has not drawn
    anything yet, and answering 404 would make the app choose between
    'the server is broken' and 'the drawing is empty' with no way to tell.
    """
    sheet = load_json_file(BIG_PICTURE_FILE, None)
    if not isinstance(sheet, dict):
        return {'placements': [], 'connectors': [], 'groups': [],
                'nextPlacementId': 1, 'nextConnectorId': 1, 'nextGroupId': 1,
                'saved_at': None, 'exists': False}
    sheet['exists'] = True
    return sheet


def save_big_picture(payload):
    """Write the whole sheet, refusing a save that would land on somebody else's.

    Returns (body, status). The sheet is written WHOLE rather than merged: a
    drawing is one statement about one bench, and a server that merged two
    people's group trees would be inventing a third drawing neither of them
    made. The compare-and-swap below is what makes writing it whole safe.
    """
    if not isinstance(payload, dict):
        return {'error': 'a big picture must be an object'}, 400

    sheet = payload.get('sheet')
    problems = validate_big_picture(sheet)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    body = json.dumps(sheet, indent=2, ensure_ascii=False)
    if len(body.encode('utf-8')) > MAX_BIG_PICTURE_BYTES:
        return {'error': f'that sheet is larger than '
                         f'{MAX_BIG_PICTURE_BYTES // (1024 * 1024)} MB'}, 413

    # --- compare-and-swap ---------------------------------------------------
    #
    # `base` is the digest the client read. Absent means "I did not read one",
    # which is only honest for a first save, so it is accepted only when there
    # is no file. Every other save states what it is replacing.
    before = file_digest(BIG_PICTURE_FILE)
    base = payload.get('base')
    if before is not None and base != before:
        return {'error': 'big-picture.json changed while this sheet was being '
                         'edited — another window saved first. Nothing was '
                         'written, so their drawing is intact. Re-open the '
                         'sheet, put your groups back on top of theirs, and '
                         'save again.',
                'digest': before}, 409

    sheet = dict(sheet)
    sheet['saved_at'] = datetime.now().isoformat(timespec='seconds')
    sheet['saved_by'] = str(payload.get('by') or 'CAD.LIKE.AUDIO · 06a')
    sheet.pop('exists', None)

    os.makedirs(os.path.dirname(BIG_PICTURE_FILE), exist_ok=True)
    with open(BIG_PICTURE_FILE, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps(sheet, indent=2, ensure_ascii=False) + '\n')

    # --- read-back ----------------------------------------------------------
    landed = load_json_file(BIG_PICTURE_FILE, None)
    if not isinstance(landed, dict) or \
            len(landed.get('groups', [])) != len(sheet['groups']) or \
            len(landed.get('placements', [])) != len(sheet['placements']):
        return {'error': 'big-picture.json does not read back as what was just '
                         'written — something replaced the file between the '
                         'write and the read-back. Check it before saving '
                         'again.'}, 500

    announce_write(BIG_PICTURE_FILE, 'big_picture')

    return {'saved': True,
            'digest': file_digest(BIG_PICTURE_FILE),
            'saved_at': sheet['saved_at'],
            'placements': len(sheet['placements']),
            'connectors': len(sheet['connectors']),
            'groups': len(sheet['groups'])}, 200
