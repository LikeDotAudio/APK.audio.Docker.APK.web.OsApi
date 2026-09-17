#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🧭 Where server.py and its helpers are, and where the trees they serve are.

THE CODE AND THE TREES LIVE IN TWO REPOSITORIES NOW. Until the pod-repo split
server.py sat INSIDE `APK:OS`, so `dirname(__file__)` was the shell's own
folder and every module here derived the rest from it by counting `..`. The
split put the Python in `APK:PODS/POD:APK/APK:web:OsApi/SRC/` and the trees it
hands a browser in `APK:PODS/POD:APK/APK:web:Static/SRC/{APK:OS, APK:FrontEnd,
APK:Softapps}` — one repo, one container each — and a `..` count taken from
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
  2. `../../APK:web:Static/SRC` — a checkout: OsApi and Static are siblings
     under POD:APK.
  3. `..` — an image that lands this code inside `<portal>/APK:OS/` or beside it
     in `<portal>/<folder>/`, the layout every image before the split used.
  4. `.` — an image that lands the three trees beside this code.
Nothing found: the checkout spelling, so a missing tree reads as a path that
does not exist rather than as a different folder that does.

REPOSITORY_ROOT: `APKOS_REPO_ROOT` when set, else the first directory above this
file that holds `APK:PODS` (hour_chime's marker — found, not counted; see the
note there), else PORTAL_ROOT.
"""

import os

CODE_ROOT = os.path.dirname(os.path.abspath(__file__))

# Where a checkout keeps the web-static trees, from this repository's SRC/.
STATIC_FROM_CODE = ('..', '..', 'APK:web:Static', 'SRC')


def _portal_root():
    override = os.environ.get('APKOS_PORTAL_ROOT', '').strip()
    candidates = [os.path.join(CODE_ROOT, *STATIC_FROM_CODE),
                  os.path.join(CODE_ROOT, '..'),
                  CODE_ROOT]
    if override:
        candidates.insert(0, override)
    for candidate in candidates:
        if os.path.isdir(os.path.join(candidate, 'APK:OS')):
            return os.path.abspath(candidate)
    return os.path.abspath(candidates[0])


PORTAL_ROOT = _portal_root()
OS_ROOT = os.path.join(PORTAL_ROOT, 'APK:OS')


def _repository_root():
    override = os.environ.get('APKOS_REPO_ROOT', '').strip()
    if override and os.path.isdir(override):
        return os.path.abspath(override)
    directory = CODE_ROOT
    for _ in range(6):
        if os.path.isdir(os.path.join(directory, 'APK:PODS')):
            return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
    return PORTAL_ROOT


REPOSITORY_ROOT = _repository_root()

# The pod every APK stack sits in, spelled from the checkout. A path under it
# exists only in a checkout; callers that follow one say what they do without it.
POD_ROOT = os.path.join(REPOSITORY_ROOT, 'APK:PODS', 'POD:APK')

# The three trees the portal holds, by the name a `"source"` or a URL spells.
PORTAL_TREES = ('APK:OS', 'APK:FrontEnd', 'APK:Softapps')


def komand_library():
    """The instrument library — `APK:data:INSTRUMENTS/SRC` — wherever it is.

    A checkout has it in its own stack under POD:APK. An image that wants it
    lands it at `<portal>/../APK:data:INSTRUMENTS/SRC` or sets
    `APKOS_KOMAND_LIBRARY`. The pre-split spellings stay as fallbacks for a tree
    that has not been re-cut. A wrong answer here is not an error anyone sees:
    it is a K menu with no vocabularies and a bench that never chimes.
    """
    override = os.environ.get('APKOS_KOMAND_LIBRARY', '').strip()
    candidates = [override] if override else []
    candidates += [
        os.path.join(POD_ROOT, 'APK:data:INSTRUMENTS', 'SRC'),
        os.path.join(PORTAL_ROOT, '..', 'APK:data:INSTRUMENTS', 'SRC'),
        os.path.join(PORTAL_ROOT, 'APK:data:INSTRUMENTS', 'SRC'),
        os.path.join(REPOSITORY_ROOT, 'APK:PODS', 'APK:BareMetal', 'SRC', 'Instruments:VISA'),
        os.path.join(PORTAL_ROOT, '..', 'APK:BareMetal', 'Instruments:VISA'),
    ]
    for candidate in candidates:
        if os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return os.path.join(POD_ROOT, 'APK:data:INSTRUMENTS', 'SRC')


def portal_candidates(source):
    """Absolute folders a repository-relative `"source"` may mean, in order.

    As written from the checkout first. Then re-anchored at whichever portal is
    really here: a source naming `…/APK:FrontEnd/<rest>`, `…/APK:OS/<rest>` or
    `…/APK:Softapps/<rest>` under ANY prefix — the WebPortal spellings from before
    the split, the web-static one after it, or none — also means
    `PORTAL_ROOT/<tree>/<rest>`. That is what keeps a display.json written for a
    checkout answering in an image, and one written before a move answering after
    it. `FrontEnd/<rest>`, the oldest bare spelling, re-anchors the same way.
    """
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
        yield os.path.abspath(os.path.join(PORTAL_ROOT, 'APK:FrontEnd',
                                           normalized[len('FrontEnd/'):]))


def portal_source(source):
    """The first of portal_candidates() that is a folder, else the first one."""
    first = None
    for candidate in portal_candidates(source):
        first = first or candidate
        if os.path.isdir(candidate):
            return candidate
    return first
