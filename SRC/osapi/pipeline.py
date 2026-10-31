# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The pipeline stage vocabulary (system/pipeline.json) displays and apps are placed on.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import re

from osapi.context import PIPELINE_FILE


# What a box is in the drawing: orange runs, blue is produced by a run. The
# pipeline stages are the orange spine; the Artifacts group is what they leave
# behind. Either can be overruled by saying "role" out loud in a display.json.
DEFAULT_ROLE = 'execution'
ROLE_BY_GROUP = {'Artifacts': 'document'}


def load_pipeline():
    """The stage vocabulary, and the placements for folders that declared none."""
    try:
        with open(PIPELINE_FILE, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {'stages': [], 'apps': {}}
    data.setdefault('apps', {})
    data.setdefault('stages', [])
    return data


def stage_key(value):
    """The stage a folder names, however it writes it.

    The pipeline displays number themselves — "06a · Big Picture", "12 · Publish" —
    and that numbering is the vocabulary. Anything else placing itself on the
    pipeline quotes a key from it: 6, '6a', '06a' and '06a · Big Picture' are the
    same stage."""
    if isinstance(value, int):
        return f'{value:02d}'
    if isinstance(value, str):
        match = re.match(r'\s*(\d+)([a-z]?)', value.strip())
        if match:
            return f'{int(match.group(1)):02d}{match.group(2)}'
    return None


def task_stage(manifest):
    """The builder task lane this display shows, if it is a builder at all.

    The lane is a name out of builder.tasks.json — "Testing and Service Cycle",
    "Publication". A folder that wrote that name in `stage` meant this field:
    `stage` is a pipeline number, so a name there never resolved to one and
    was silently lost. Declare `taskStage`; a name left in `stage` still
    counts. A builder that names no lane shows the whole table."""
    named = manifest.get('taskStage')
    if isinstance(named, str) and named.strip():
        return named.strip()
    legacy = manifest.get('stage')
    if isinstance(legacy, str) and stage_key(legacy) is None and legacy.strip():
        return legacy.strip()
    return ''
