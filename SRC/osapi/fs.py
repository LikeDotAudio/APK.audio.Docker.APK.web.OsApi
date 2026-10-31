# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Filesystem browsing for the Folder Navigator: safe_join and directory listings.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import os
import posixpath


# --------------------------------------------------------------------------
# Filesystem browsing (real, replacing the shell's in-memory mock)
# --------------------------------------------------------------------------

FILE_ICONS = {
    '.json': '🧩', '.py': '🐍', '.rs': '🦀', '.js': '📜', '.jsx': '⚛️',
    '.html': '🌐', '.htm': '🌐', '.css': '🎨', '.md': '📄', '.wasm': '📦',
    '.png': '🖼️', '.jpg': '🖼️', '.svg': '🖼️', '.toml': '🔧', '.yml': '🔧',
}


def safe_join(root, rel):
    """Resolve rel under root, refusing anything that climbs out."""
    target = os.path.abspath(os.path.join(root, rel.lstrip('/')))
    if target != root and not target.startswith(root + os.sep):
        return None
    return target


def list_dir(abs_path, rel_path):
    """One folder's entries.

    A DANGLING SYMLINK must not take the folder down with it. `os.listdir`
    happily returns a link whose target has been moved or was never checked in,
    and `os.path.getsize` on one raises FileNotFoundError — which, raised from
    inside the request handler, kills the whole response and the client gets an
    empty reply rather than a listing. The folder then looks unreadable, and
    with it everything underneath.

    This repository had two of them — `APK:Softapps/Inputs` and
    `APK_BareMetal/backend/Core/oaRustCore.so`, both pointing at paths outside
    the checkout — and the first sat in one of the largest folders in the tree.
    Any walk of the repository lost that entire subtree, silently. `Inputs` and
    its sibling `Outputs` were deleted under PLAN-102.03 (their `OpenAir/`
    target predates the monorepo reorg and appears nowhere in history). The
    old `check.sh symlinks` lane that failed on a broken tracked link went with
    the old orchestrator (2240c51e5) and nothing replaces it yet, so a broken
    link is again noticed only when a folder goes quiet.

    The defensiveness below stays regardless. A link breaks between commits, an
    untracked one never had a gate, and a listing is not the place to discover
    that the lane has not run yet.

    So the size is asked for defensively and a link that does not resolve is
    listed as what it is: a broken link, named, with a size of zero. Hiding it
    would be the other wrong answer — a broken link is a thing somebody wants
    to know about, and a folder that quietly omits an entry is a folder you
    cannot trust to be complete.
    """
    items = []
    for entry in sorted(os.listdir(abs_path)):
        if entry.startswith('.'):
            continue
        full = os.path.join(abs_path, entry)
        is_dir = os.path.isdir(full)
        extension = os.path.splitext(entry)[1].lower()

        broken = os.path.islink(full) and not os.path.exists(full)
        try:
            size = 0 if is_dir else os.path.getsize(full)
        except OSError:
            # Anything the filesystem will not answer for — a dangling link, a
            # file removed between the listdir and here, a permission wall.
            size = 0
            broken = True

        items.append({
            'name': entry,
            'type': 'folder' if is_dir else 'file',
            'icon': '🔗' if broken else ('📁' if is_dir else FILE_ICONS.get(extension, '📄')),
            'path': posixpath.join(rel_path, entry) if rel_path else entry,
            'size': size,
            'broken': broken,
        })
    return items
