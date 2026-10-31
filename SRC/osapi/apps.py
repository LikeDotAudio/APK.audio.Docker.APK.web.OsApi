# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Every application in the repository, placed on the pipeline as a folder chain.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import os
import posixpath
import re
import urllib.request

from osapi.context import NON_DISPLAY_DIRS, OS_ROOT, REPO_ROOT
from osapi.displays import normalize_requires, read_manifest, slug
from osapi.pipeline import DEFAULT_ROLE, ROLE_BY_GROUP, load_pipeline, stage_key


# --------------------------------------------------------------------------
# Project applications — every app in the repository, as a folder chain
# --------------------------------------------------------------------------
#
# The Launch Pad shows the repository the way the Folder Navigator shows a
# disk: folders you open and close, and at the end of every chain an app you
# can run. A folder IS an app the moment it holds something runnable, and the
# walk stops there — what lives inside a shipped app belongs to that app, not
# to the menu.

APP_IGNORED_DIRS = {
    'node_modules', 'target', 'dist', 'build', 'venv', '.venv', 'coverage',
    '__pycache__', '.cache', '.idea', '.vscode',
}

# Not walked as project folders. OS's folders are displays and /api/displays
# already reports them; the engine folder is the widget engine itself -- mounted
# at /engine/, and its Gui_Frames folders are displays too, so listing it as one
# more application would put the whole OS back inside a single window. Two
# spellings of each: the image's (`OS`, `FrontEnd` at the portal root) and the
# checkout's pod-root paths. The pre-rename `APK:PODS/…` spellings are gone --
# no checkout or image has them since the POD.task rename.
APP_ROOT_SKIP = {'OS', 'FrontEnd',
                 'PODS/POD.THIN/OS',
                 'PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd'}

APP_MAX_DEPTH = 5

# A folder says what it is by dropping a display.json in — the same contract the
# OS's own displays use. Nothing has to declare itself: an undeclared folder is
# still an app, it is just unfiled, and system/pipeline.json is where those can
# be placed without editing a folder that belongs to another project.
#
# ONE FILENAME, TWO READERS, TWO SCHEMAS. `display.json` means different things
# depending on which tree it sits in, and neither reader errors on the other's
# keys — it drops them silently, so a manifest written for the wrong reader is
# ~80% ignored with nothing going red:
#
#   list_displays()  (:282)  walks OS_ROOT only — APK:OS/*  ->  system/displays.json
#       reads: id name icon group subGroup kind class description app url topic
#              autostart taskStage stage role feeds busDisplays pending
#              pendingNote pluginAlive requires
#
#   walk_project()/place_app()  (:1894, :1840)  walks the repo root, minus
#       APP_ROOT_SKIP                            ->  system/project-apps.json
#       reads: entry tech name icon description stage role feeds route
#              requires, subGroup as a stage fallback, group for the role
#              default
#       and, from an OS display that says `"launcher": "APK:Softapps/..."`,
#       that display's fields as the manifest of a folder with none of its own
#       (launcher_mirrors(), LOOSE-softapps-12-softapp-folders)
#
# So a folder under APK:Softapps/ needs `entry` and `tech`; `app` and `kind` are
# inert there. Write both halves and the file is correct under either reader —
# the union is additive and no key collides.
#
# BEWARE subGroup. place_app() falls back to stage_key(subGroup), which parses
# the LEADING DIGITS off the string: a decorative "1 · Chance" is not decoration,
# it files the folder at pipeline stage 01. A subGroup that is not a pipeline
# stage must not start with a number.
APP_MANIFEST = 'display.json'


def read_app_manifest(folder):
    path = os.path.join(folder, APP_MANIFEST)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_PORTAL_ROOTS = None


def portal_roots():
    """The first path segments the site publishes: every `remote` in
    OS/system/published.set.json's `carries` (`SPOG`, `APK:OS`, ...). Read, not
    listed here, so a tree the deploy starts carrying is a portal path at once."""
    global _PORTAL_ROOTS
    if _PORTAL_ROOTS is None:
        try:
            with open(os.path.join(OS_ROOT, 'system', 'published.set.json'), encoding='utf-8') as fh:
                carries = json.load(fh).get('carries') or []
            _PORTAL_ROOTS = frozenset(c['remote'].split('/', 1)[0] for c in carries if c.get('remote'))
        except (OSError, ValueError, AttributeError, KeyError):
            _PORTAL_ROOTS = frozenset()
    return _PORTAL_ROOTS


def is_portal_path(app):
    """True when `app` names a page under the portal rather than the folder."""
    return app.startswith('APK:') or ('/' in app and app.split('/', 1)[0] in portal_roots())


def place_app(node, manifest, placements):
    """Fill in stage, role and flow. The folder's own word beats the map."""
    placed = placements.get(node['path'], {})

    for field in ('name', 'icon', 'description'):
        value = manifest.get(field) or placed.get(field)
        if value:
            node[field] = value

    stage = stage_key(manifest.get('stage'))
    if stage is None:
        stage = stage_key(manifest.get('subGroup'))
    if stage is None:
        stage = stage_key(placed.get('stage'))
    node['stage'] = stage

    node['role'] = (manifest.get('role') or placed.get('role')
                    or ROLE_BY_GROUP.get(manifest.get('group'), DEFAULT_ROLE))

    feeds = manifest.get('feeds') or placed.get('feeds') or []
    node['feeds'] = [feeds] if isinstance(feeds, str) else list(feeds)

    # A folder that is only a POINTER to an OS window: `"route": "#/<display>"`
    # (or a path this server answers). The Launch Pad opens the route instead
    # of the folder -- Window Manager/launch-app. PLAN-3415.01.
    if manifest.get('route'):
        node['route'] = manifest['route']
    # A folder whose page has to be BUILT: `"app": "SPOG/index.htm"` names
    # the built copy under the portal, as an OS web display's `app` does
    # (list_displays). `entry` stays the source page the walk found -- a Vite
    # index that loads /src/app/main.ts and cannot run statically -- and the
    # Launch Pad frames `app` instead (OS.projectAppUrl), so a TypeScript
    # project opens its build rather than its source.
    # Only a PORTAL path is carried: one under a tree the deploy publishes
    # (`portal_roots()`, e.g. `SPOG/`), or the older `APK:...` spelling. A soft
    # app that wrote its page folder-relative (`"app": "index.html"`) already
    # has it as `entry`, and `../index.html` from the shell would be some other
    # page. LOOSE-web-osapi-the-launch-pads.
    app = manifest.get('app')
    if isinstance(app, str) and is_portal_path(app.strip()):
        node['app'] = app.strip()
    requires =normalize_requires(manifest.get('requires'))
    if requires:
        node['requires'] = requires

    node['declared'] = bool(manifest) or bool(placed)
    return node

# First match wins, so index.html beats a stray sibling page.
APP_ENTRY_MARKERS = [
    ('index.html', 'web', '\N{GLOBE WITH MERIDIANS}'),
    ('index.htm', 'web', '\N{GLOBE WITH MERIDIANS}'),
    ('package.json', 'node', '\N{PACKAGE}'),
    ('Cargo.toml', 'rust', '\N{CRAB}'),
    ('main.py', 'python', '\N{SNAKE}'),
    ('app.py', 'python', '\N{SNAKE}'),
    ('boot.py', 'python', '\N{SNAKE}'),
]


def app_node(name, rel, entry, tech, icon):
    """One end of a chain. `url` is how the shell opens it — the entry file,
    or the folder itself when the application is not a page."""
    rel_entry = posixpath.join(rel, entry) if entry else rel
    return {
        'id': slug(rel_entry),
        'name': name,
        'path': rel,
        'entry': entry,
        'type': 'app',
        'kind': 'project',
        'tech': tech,
        'icon': icon,
        'url': '/repo/' + urllib.parse.quote(rel_entry, safe='/'),
    }


def declared_entry_file(folder, entry):
    """A display.json `"entry"` as a path inside `folder`, or None.

    The entry is a relative path, not just a sibling filename: `dist/index.html`
    (a built page), `Database/schema.html`, `UCS/README.md` all name a file one
    or more folders down, and an app that declares one must open there rather
    than fall back to the root index.html or to the folder itself. Anything that
    climbs out of the folder, is absolute, or names a file that is not there
    (a `dist/` not built yet) is no entry -- the walk carries on as if none were
    declared.
    """
    if not isinstance(entry, str) or not entry.strip():
        return None
    entry = posixpath.normpath(entry.strip().replace('\\', '/'))
    if entry.startswith(('/', '../')) or entry in ('.', '..'):
        return None
    if not os.path.isfile(os.path.join(folder, *entry.split('/'))):
        return None
    return entry


# A LAUNCHER TILE THAT IS AN OS WINDOW (LOOSE-softapps-12-softapp-folders).
#
# Twelve Softapps folders used to carry a display.json that copied an OS
# display's id, name, icon and topic, so the Launch Pad had a tile where people
# look for the subject. Two copies of one description drift, so the OS display
# is now the only one: it names the folder its tile sits in --
#
#     "launcher": "APK:Softapps/DATABASE/DATABASE.Favorites"
#
# -- and the walk reads that display as the folder's manifest, with
# `"route": "#/<display slug>"` so opening the tile opens the OS window itself
# (Window Manager/launch-app). A portal path, not a checkout one, because the
# same OS folder is walked from the checkout (`PODS/POD.THIN/Softapps/...`) and
# from the image (`Softapps/...`); it is matched as a suffix of the walked path.
# A folder's own display.json still wins over a display that points at it.
LAUNCHER_FIELDS = ('name', 'icon', 'description', 'group', 'subGroup',
                   'stage', 'role', 'feeds', 'requires')


def launcher_mirrors():
    """{'Softapps/<group>/<folder>': manifest} for every OS display that names
    a `launcher` folder."""
    mirrors = {}
    try:
        names = sorted(os.listdir(OS_ROOT))
    except OSError:
        return mirrors
    for name in names:
        folder = os.path.join(OS_ROOT, name)
        if (not os.path.isdir(folder) or name.startswith('.')
                or name.lower() in NON_DISPLAY_DIRS):
            continue
        manifest = read_manifest(folder)
        where = manifest.get('launcher')
        if not isinstance(where, str) or not where.strip():
            continue
        where = where.strip().removeprefix('APK:').strip('/')
        display_id = manifest.get('id') or slug(name)
        mirror = {k: manifest[k] for k in LAUNCHER_FIELDS if manifest.get(k)}
        # Spelt as OS.routeSlug spells it (core/route/route.js), so the tile's
        # route is the address bar's: Bare_Metal -> #/bare-metal.
        mirror['route'] = '#/' + re.sub(r'[^a-z0-9]+', '-', display_id.lower()).strip('-')
        mirrors[where] = mirror
    return mirrors


def launcher_mirror(rel, mirrors):
    """The OS display that put its tile at `rel`, as a manifest, or {}."""
    for where, mirror in (mirrors or {}).items():
        if rel == where or rel.endswith('/' + where):
            return mirror
    return {}


def walk_project(folder, rel, depth, placements, mirrors=None):
    """Chain node for one branch, or None when nothing runnable is under it."""
    # Matched on `rel`, not on the top-level name: these two sit three levels
    # down, so a check that only ran in project_apps() would miss them and put
    # the engine and the whole OS back into the application menu.
    if rel in APP_ROOT_SKIP:
        return None
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return None

    files, dirs = [], []
    for entry in entries:
        if entry.startswith('.'):
            continue
        if os.path.isdir(os.path.join(folder, entry)):
            if entry not in APP_IGNORED_DIRS:
                dirs.append(entry)
        else:
            files.append(entry)

    name = os.path.basename(folder) or rel
    manifest = read_app_manifest(folder) or launcher_mirror(rel, mirrors)
    # `"menu": false` IN A FOLDER'S OWN display.json TAKES IT, AND EVERYTHING
    # BELOW IT, OUT OF THE APPLICATION MENU — a retired app whose build marker
    # (Cargo.toml, package.json) would otherwise still list it
    # (VISUALIZER.Graphing). Only `false` itself: absent means listed.
    if manifest.get('menu') is False:
        return None
    pages = sorted(f for f in files if f.lower().endswith(('.html', '.htm')))

    declared = manifest or placements.get(rel)

    declared_entry = declared_entry_file(folder, manifest.get('entry'))
    if declared_entry:
        return place_app(app_node(name, rel, declared_entry,
                                  manifest.get('tech') or 'web',
                                  manifest.get('icon') or '\N{GLOBE WITH MERIDIANS}'),
                         manifest, placements)

    for marker, tech, icon in APP_ENTRY_MARKERS:
        if marker in files:
            return place_app(app_node(name, rel, marker, tech, icon), manifest, placements)

    if len(pages) == 1:
        return place_app(app_node(name, rel, pages[0], 'web', '\N{GLOBE WITH MERIDIANS}'),
                         manifest, placements)

    children = []
    if depth < APP_MAX_DEPTH:
        for child in dirs:
            node = walk_project(os.path.join(folder, child),
                                posixpath.join(rel, child) if rel else child,
                                depth + 1, placements, mirrors)
            if node:
                children.append(node)

    # Named in pipeline.json or carrying its own display.json, but with nothing
    # a browser can open AND no application under it: it is still one — a
    # crate of probes, a folder of scripts — so it ends the chain and opens as
    # itself. A GROUP folder that describes itself (Softapps/GAMES,
    # Softapps/DATABASE) holds applications, and ending the chain there hid
    # every one of them from the menu (LOOSE---podspodthinsoftappsdatabasedisplayjson-root-repo).
    if declared and not children:
        return place_app(app_node(name, rel, '', 'folder', '\N{FILE FOLDER}'),
                         manifest, placements)

    # Several pages and no single entry: each page is its own end of the chain.
    children.extend(
        place_app(app_node(os.path.splitext(page)[0], rel, page, 'web',
                           '\N{PAGE FACING UP}'), {}, placements)
        for page in pages)

    if not children:
        return None

    return {
        'id': slug(rel),
        'name': name,
        'path': rel,
        'type': 'folder',
        'icon': '\N{FILE FOLDER}',
        'children': children,
    }


def count_apps(nodes):
    return sum(1 if n['type'] == 'app' else count_apps(n['children']) for n in nodes)


def project_apps():
    pipeline = load_pipeline()
    placements = pipeline.get('apps', {})
    mirrors = launcher_mirrors()

    roots = []
    for name in sorted(os.listdir(REPO_ROOT)):
        folder = os.path.join(REPO_ROOT, name)
        if not os.path.isdir(folder) or name.startswith('.'):
            continue
        if name in APP_IGNORED_DIRS or name in APP_ROOT_SKIP:
            continue
        node = walk_project(folder, name, 1, placements, mirrors)
        if node:
            roots.append(node)

    return {'roots': roots, 'count': count_apps(roots),
            'stages': pipeline.get('stages', []),
            'roles': pipeline.get('roles', {}),
            'groups': pipeline.get('groups', {})}
