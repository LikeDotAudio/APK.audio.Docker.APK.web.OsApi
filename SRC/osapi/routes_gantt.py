# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Saving a GANTT project back to disk — the one PUT this server answers; `do_PUT`
in server.py hands every PUT here.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import json
import os
import re
import tempfile
import urllib.parse

from osapi.context import PORTAL_ROOT, REPO_ROOT
from osapi.fs import safe_join


# --------------------------------------------------------------------------
# Saving a GANTT project back to disk
# --------------------------------------------------------------------------
# The same PUT the GANTT's own `Softapps/TIME/TIME.gantt/server.py` serves, so
# File > Save writes the project into the folder it was served from on either
# host. Without it the editor autosaves only into localStorage and Save produces
# a download, so no edit can ever become a commit.
#
# Deliberately narrow: one folder, one extension. This server hands out the whole
# repository over /repo/ and /APK:, and a general write endpoint behind that would
# be a very different thing from a Save button.
# The Softapp is `Softapps/TIME/TIME.gantt` since the category regrouping; the
# portal spells its Softapps tree `Softapps` today and `APK:Softapps` before
# the pod split, so the folder is looked up rather than typed (PLAN-3360.01).
GANTT_PROJECTS_ROOT = os.path.join(
    PORTAL_ROOT,
    'Softapps' if os.path.isdir(os.path.join(PORTAL_ROOT, 'Softapps')) else 'APK:Softapps',
    'TIME', 'TIME.gantt')

# A project is a file name in that folder, never a path. `%` is refused because
# it only ever arrives from a double-encoded path, and a leading dot because a
# project is not a hidden file.
PROJECT_FILE_NAME = re.compile(r'^[^/\\%.][^/\\%]*\.json$', re.IGNORECASE)
MAX_PROJECT_BYTES = 32 * 1024 * 1024


def put_project(self):
    """Write one GANTT project back to Softapps/TIME/TIME.gantt/.

    Mirrors the GANTT's own server.py so File > Save lands on disk whichever
    host is serving the editor. Nothing else on this server is writable by
    PUT: the path has to resolve into that one folder.
    """
    path, _ = self.query()
    relative = urllib.parse.unquote(path).lstrip('/')

    target = safe_join(GANTT_PROJECTS_ROOT, os.path.basename(relative))
    # The two URLs the editor can be served from, because `putToServer`
    # fetches a bare file name and so inherits whichever one opened the page.
    # `/APK:Softapps/...` is the web-root spelling REPO_URL_PREFIXES answers
    # portal-first and the live site publishes; `/repo/` is REPO_ROOT, so it
    # needs the portal folder spelled out. A third spelling stood here until
    # 2026-09-05 -- `repo/APK:Softapps/TIME/GANTT`, the shallow one -- and it
    # has been unreachable since PLAN-345.01 moved `APK:Softapps` under the
    # portal: no page is served from it, so no save could arrive claiming it.
    # The `/repo/` spelling is derived, not written: the portal has moved
    # twice (WebPortal, then web-static), and a literal here went stale both
    # times with nothing going red but a Save that answered 400.
    # Both web-root spellings of the Softapps tree reach this server, so
    # both are accepted.
    GANTT_URL_DIRS = (
        'APK:Softapps/TIME/TIME.gantt',
        'Softapps/TIME/TIME.gantt',
        'repo/' + os.path.relpath(GANTT_PROJECTS_ROOT, REPO_ROOT).replace(os.sep, '/'),
    )
    if (not PROJECT_FILE_NAME.match(os.path.basename(relative))
            or os.path.dirname(relative.rstrip('/')) not in GANTT_URL_DIRS
            or target is None):
        return self.send_json(
            {'error': f'not a GANTT project path: {relative!r}'}, 400)

    try:
        length = int(self.headers.get('Content-Length') or 0)
    except ValueError:
        return self.send_json({'error': 'bad Content-Length'}, 400)
    if length <= 0:
        return self.send_json({'error': 'empty body'}, 400)
    if length > MAX_PROJECT_BYTES:
        return self.send_json({'error': 'project too large'}, 413)

    raw = self.rfile.read(length)

    # Refuse to write something that is not a project. A half-sent body or
    # a stringify that threw would otherwise land on disk and take the real
    # file with it.
    try:
        json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as problem:
        return self.send_json(
            {'error': f'body is not valid JSON: {problem}'}, 400)

    # The builder writes a trailing newline and these files are tracked, so
    # end the same way; otherwise every save from the app shows up as a
    # whole-last-line diff against every run of build_timeline_project.py.
    if not raw.endswith(b'\n'):
        raw += b'\n'

    try:
        # Write beside the target and rename over it, so an interrupted
        # write leaves the previous project intact, not a truncated one.
        handle, staging = tempfile.mkstemp(
            dir=GANTT_PROJECTS_ROOT,
            prefix='.' + os.path.basename(target) + '.', suffix='.partial')
        try:
            with os.fdopen(handle, 'wb') as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(staging, target)
        except BaseException:
            if os.path.exists(staging):
                os.unlink(staging)
            raise
    except OSError as problem:
        return self.send_json(
            {'error': f'could not write {os.path.basename(target)}: {problem}'}, 500)

    return self.send_json(
        {'saved': os.path.basename(target), 'bytes': len(raw)})
