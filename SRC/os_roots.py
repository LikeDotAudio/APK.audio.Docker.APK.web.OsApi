#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🧭 Where server.py and its helpers are, and where the trees they serve are.

THE CODE AND THE TREES LIVE IN TWO REPOSITORIES NOW. Until the pod-repo split
server.py sat INSIDE `APK:OS`, so `dirname(__file__)` was the shell's own
folder and every module here derived the rest from it by counting `..`. The
split put the Python in `PODS/POD.THIN/WEB.OsApi/SRC/` and the trees it hands a
browser in `PODS/POD.THIN/OS`, `PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd` and
`PODS/POD.THIN/Softapps` — separate repos — and a `..` count taken from
this file now names the wrong repository.

So the three roots are resolved ONCE, here, and every module imports them:

  CODE_ROOT        this folder. Imports, and nothing else.
  PORTAL_ROOT      the folder holding APK:OS, APK:FrontEnd and APK:Softapps as
                   siblings. SERVED paths (`APK:OS/…`, `APK:Softapps/…`) are
                   relative to it.
  OS_ROOT          PORTAL_ROOT/APK:OS — the display folders, system/, Artifacts.
  REPOSITORY_ROOT  the checkout. CHECKOUT paths (`APK:PODS/POD:APK/<stack>/SRC/…`)
                   are relative to it. An image has no checkout, and PORTAL_ROOT
                   is the truthful answer there: it is everything this process
                   can see.

PORTAL_ROOT, first that holds an `APK:OS` folder:
  1. `APKOS_PORTAL_ROOT`, when set — the image's way to say where it put them.
  2. `../..` — the CURRENT checkout: the THIN/THICK split (0479a0ee1) put `APK:OS`
     and `APK:Softapps` directly under `POD:APK_THIN`, as siblings of the
     `APK:web:OsApi` stack this file lives in.
  3. `../../APK:web:Frontend-Assets/SRC` — the pre-split checkout, where the two
     trees sat inside the Frontend-Assets stack. Kept for a tree not yet re-cut.
  4. `..` — an image that lands this code inside `<portal>/APK:OS/` or beside it
     in `<portal>/<folder>/`, the layout every image before the split used.
  5. `.` — an image that lands the three trees beside this code.
Nothing found: the checkout spelling, so a missing tree reads as a path that
does not exist rather than as a different folder that does.

CANDIDATE 2 IS WHY THIS LIST IS PROBED RATHER THAN COUNTED. It was missing from
the split until 2026-09-20, so every checkout resolved PORTAL_ROOT onto a
Frontend-Assets path that no longer held `APK:OS` — and because the miss is a
directory that is simply absent, nothing raised. `/api/devices` answered `{"count":
0}`, which reads as a quiet bench rather than as a shell that never found its
trees. An image was unaffected the whole time: it sets APKOS_PORTAL_ROOT.

REPOSITORY_ROOT: `APKOS_REPO_ROOT` when set, else the first directory above this
file that holds `APK:PODS` (hour_chime's marker — found, not counted; see the
note there), else PORTAL_ROOT.
"""

import json
import os

CODE_ROOT = os.path.dirname(os.path.abspath(__file__))

# Where a checkout keeps the portal trees, from this repository's SRC/. The pod
# root first: that is where `APK:OS` is today. The Frontend-Assets spelling is
# the pre-split one and stays as a fallback — see the note in the docstring.
POD_FROM_CODE = ('..', '..')
STATIC_FROM_CODE = ('..', '..', 'WEB.Frontend-Assets', 'SRC')
STATIC_FROM_CODE_LEGACY = ('..', '..', 'APK:web:Frontend-Assets', 'SRC')


def _portal_root():
    override = os.environ.get('APKOS_PORTAL_ROOT', '').strip()
    candidates = [os.path.join(CODE_ROOT, *POD_FROM_CODE),
                  os.path.join(CODE_ROOT, *STATIC_FROM_CODE),
                  os.path.join(CODE_ROOT, *STATIC_FROM_CODE_LEGACY),
                  os.path.join(CODE_ROOT, '..'),
                  CODE_ROOT]
    if override:
        candidates.insert(0, override)
    for candidate in candidates:
        if os.path.isdir(os.path.join(candidate, 'OS')) or os.path.isdir(os.path.join(candidate, 'APK:OS')):
            return os.path.abspath(candidate)
    return os.path.abspath(candidates[0])


PORTAL_ROOT = _portal_root()
OS_ROOT = os.path.join(PORTAL_ROOT, 'OS' if os.path.isdir(os.path.join(PORTAL_ROOT, 'OS')) else 'APK:OS')


def _repository_root():
    override = os.environ.get('APKOS_REPO_ROOT', '').strip()
    if override and os.path.isdir(override):
        return os.path.abspath(override)
    directory = CODE_ROOT
    for _ in range(6):
        if os.path.isdir(os.path.join(directory, 'PODS')) or os.path.isdir(os.path.join(directory, 'APK:PODS')):
            return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
    return PORTAL_ROOT


REPOSITORY_ROOT = _repository_root()

# The pod every APK stack sits in, spelled from the checkout. A path under it
# exists only in a checkout; callers that follow one say what they do without it.
POD_ROOT = os.path.join(REPOSITORY_ROOT, 'PODS') if os.path.isdir(os.path.join(REPOSITORY_ROOT, 'PODS')) else os.path.join(REPOSITORY_ROOT, 'APK:PODS', 'POD:APK')

# The generated GUI frame trees (`Gui_Frames/<n>_<name>`) are WEB.Frontend-Assets'.
# Spelled from the checkout, as a display.json `"source"` is; portal_source()
# re-roots it at `<portal>/FrontEnd/…` in an image, which has no checkout. The
# one spelling every fallback here uses, so a rename is one edit, not three.
GUI_FRAMES_SOURCE = 'PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd/Gui_Frames'


def gui_frames_source(tree):
    """The checkout-spelled `"source"` of one Gui_Frames tree, e.g. `6_Capture_Points`."""
    return GUI_FRAMES_SOURCE + '/' + tree


# The trees the portal holds, by the name a `"source"` or a URL spells.
PORTAL_TREES = ('OS', 'FrontEnd', 'Softapps', 'APK:OS', 'APK:FrontEnd', 'APK:Softapps')


def komand_library():
    """The instrument library — `INSTRUMENTS` — wherever it is.

    A checkout has it in PODS/POD.THICK/INSTRUMENTS. The image lands it at
    `<portal>/Instruments` (Docker/Dockerfile), or a deployment sets
    `APKOS_KOMAND_LIBRARY`. Only those three: the pre-rename `APK:PODS/…`,
    `data:INSTRUMENTS` and `Instruments:VISA` spellings exist in no checkout
    and no image any more, and a probe for them could only ever find a stale
    copy someone left behind.
    """
    override = os.environ.get('APKOS_KOMAND_LIBRARY', '').strip()
    candidates = [override] if override else []
    candidates += [
        os.path.join(PORTAL_ROOT, 'Instruments'),
        os.path.join(REPOSITORY_ROOT, 'PODS', 'POD.THICK', 'INSTRUMENTS'),
    ]
    for candidate in candidates:
        if os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return os.path.join(REPOSITORY_ROOT, 'PODS', 'POD.THICK', 'INSTRUMENTS')


# A bench family's FOLDER is `INSTRUMENT.<Family>`; its NAME is `<Family>`.
# The name is what a skill, an API index row and a URL carry -- the prefix
# never leaves the directory. A bare `<Family>/` folder still reads.
#
# THE RULE IS DATA NOW: `INSTRUMENTS/families.json` (`{version: 1, prefix,
# legacy_prefixes, families: {DMM: "INSTRUMENT.DMM", …}}`, schema
# `_komand/schemas/families.schema.json`) is what every reader looks a family
# up in, and the library's generator --check holds it to the folders. It is
# read from the library this process resolved (the image bakes it with the
# rest of INSTRUMENTS). The two constants below are only the fallback for a
# tree without the file.
FAMILY_PREFIX = 'INSTRUMENT.'
# The spelling before the 2026-10 dot rename, still read so an old tree resolves.
LEGACY_FAMILY_PREFIX = 'INSTRUMENT:'
FAMILIES_FILE = 'families.json'
_FAMILIES = {}


def families(library=None):
    """The library's families.json as {prefix, legacy_prefixes, families}, or the fallback.

    Cached per library path on the file's mtime, so a regenerated file is read
    again without a restart.
    """
    library = library or komand_library()
    path = os.path.join(library, FAMILIES_FILE)
    try:
        stamp = os.stat(path).st_mtime
    except OSError:
        stamp = None
    held = _FAMILIES.get(library)
    if held and held[0] == stamp:
        return held[1]
    table = {'prefix': FAMILY_PREFIX, 'legacy_prefixes': [LEGACY_FAMILY_PREFIX], 'families': {}}
    if stamp is not None:
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                doc = json.load(fh)
            if isinstance(doc, dict) and doc.get('version') == 1:
                table = {'prefix': str(doc.get('prefix') or FAMILY_PREFIX),
                         'legacy_prefixes': [str(p) for p in doc.get('legacy_prefixes') or []],
                         'families': {str(k): str(v) for k, v in (doc.get('families') or {}).items()}}
        except (OSError, ValueError):
            pass
    _FAMILIES[library] = (stamp, table)
    return table


def family_name(directory_name, library=None):
    """`INSTRUMENT.DMM` -> `DMM`; a bare folder name comes back unchanged."""
    table = families(library)
    for name, folder in table['families'].items():
        if folder == directory_name:
            return name
    for prefix in [table['prefix']] + table['legacy_prefixes']:
        if directory_name.startswith(prefix):
            return directory_name[len(prefix):]
    return directory_name


def family_directory(library, family):
    """The folder families.json names for `family`, else `<library>/INSTRUMENT.<family>`
    if it exists, else `<library>/<family>`."""
    table = families(library)
    named = table['families'].get(family)
    if named and os.path.isdir(os.path.join(library, named)):
        return os.path.join(library, named)
    prefixed = os.path.join(library, table['prefix'] + family)
    return prefixed if os.path.isdir(prefixed) else os.path.join(library, family)


def portal_candidates(source):
    """Absolute folders a repository-relative `"source"` may mean, in order."""
    normalized = str(source or '').replace('\\', '/').lstrip('/')
    yield os.path.abspath(os.path.join(REPOSITORY_ROOT, normalized))
    for tree in PORTAL_TREES:
        marker = tree + '/'
        if normalized.startswith(marker):
            rest = normalized[len(marker):]
        elif '/' + marker in normalized:
            rest = normalized.split('/' + marker, 1)[1]
        else:
            continue
        yield os.path.abspath(os.path.join(PORTAL_ROOT, tree, rest))
        return
    if normalized.startswith('FrontEnd/'):
        target_fe = 'FrontEnd' if os.path.isdir(os.path.join(PORTAL_ROOT, 'FrontEnd')) else 'APK:FrontEnd'
        yield os.path.abspath(os.path.join(PORTAL_ROOT, target_fe,
                                           normalized[len('FrontEnd/'):]))


def portal_source(source):
    """The first of portal_candidates() that is a folder, else the first one."""
    first = None
    for candidate in portal_candidates(source):
        first = first or candidate
        if os.path.isdir(candidate):
            return candidate
    return first
