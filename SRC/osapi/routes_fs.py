# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Filesystem browsing — `/api/fs` and `/api/file`, the Folder Navigator's two reads.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import io
import os

from osapi.context import OS_ROOT, REPO_ROOT
from osapi.fs import list_dir, safe_join
from osapi.routing import GET


@GET.route('/api/fs')
def get_fs(self, path, qs):
    rel = (qs.get('path') or [''])[0]
    root_key = (qs.get('root') or ['repo'])[0]
    root = OS_ROOT if root_key == 'os' else REPO_ROOT
    target = safe_join(root, rel)
    if not target or not os.path.isdir(target):
        return self.send_json({'error': f'not a directory: {rel}'}, 404)
    return self.send_json({'root': root_key, 'path': rel,
                           'items': list_dir(target, rel)})


@GET.route('/api/file')
def get_file(self, path, qs):
    rel = (qs.get('path') or [''])[0]
    root_key = (qs.get('root') or ['repo'])[0]
    root = OS_ROOT if root_key == 'os' else REPO_ROOT
    target = safe_join(root, rel)
    if not target or not os.path.isfile(target):
        return self.send_json({'error': f'no such file: {rel}'}, 404)
    if os.path.getsize(target) > 2_000_000:
        return self.send_json({'path': rel, 'truncated': True,
                               'text': '(file too large to preview)'})
    try:
        with io.open(target, 'r', encoding='utf-8', errors='replace') as fh:
            return self.send_json({'path': rel, 'text': fh.read()})
    except OSError as exc:
        return self.send_json({'error': str(exc)}, 500)
