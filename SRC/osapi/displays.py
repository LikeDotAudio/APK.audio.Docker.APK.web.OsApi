# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The display registry and the frame trees — every OS display folder, walked.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import os
import os_roots
import os_topics
import posixpath
import re

from osapi.clock import app_url
from osapi.context import (DEFAULT_ICONS, ENGINE_ROOT, NON_DISPLAY_DIRS, OS_ROOT, REPO_ROOT, STAMP, device_names)
from osapi.fs import safe_join
from osapi.pipeline import DEFAULT_ROLE, ROLE_BY_GROUP, stage_key, task_stage


# --------------------------------------------------------------------------
# Display registry
# --------------------------------------------------------------------------

def read_manifest(folder):
    """A display describes itself in display.json; anything missing is defaulted."""
    path = os.path.join(folder, 'display.json')
    manifest = {}
    if os.path.isfile(path):
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                manifest = json.load(fh)
        except (OSError, ValueError) as exc:
            manifest = {'error': f'invalid display.json: {exc}'}
    return manifest


def display_source(name, manifest):
    """The folder a display's frames actually live in.

    A display is normally just its own folder. `"source"` in display.json lets
    one point at a frame tree that lives elsewhere in the repository — which is
    how the APK.audio Gui_Frames folders became top-level OS displays without
    being moved out from under the engine that also serves them standalone.
    """
    source = manifest.get('source')
    if not source:
        return os.path.join(OS_ROOT, name)
    for candidate in source_candidates(source):
        resolved = safe_join(REPO_ROOT, candidate)
        if resolved and os.path.isdir(resolved):
            return resolved
    return os.path.join(OS_ROOT, name)


def source_candidates(source):
    """`source` as written, then re-rooted at whichever FrontEnd is really here.

    The engine moved and ENGINE_ROOT was taught to follow it; the manifests that
    point INTO the engine were not. Eight displays still said
    `FrontEnd/Gui_Frames/...`, that folder stopped existing, and display_source
    fell back to the display's own folder in APK:OS — which holds nothing but
    display.json. The tab strip then said "has no frames yet", truthfully, about
    a zoo of 240 frames sitting one directory over.

    So a source naming any of the historical FrontEnd roots is re-anchored to
    ENGINE_ROOT rather than trusted literally -- and, since the pod-repo split, a
    source under ANY prefix that names `APK:FrontEnd/`, `APK:OS/` or
    `APK:Softapps/` is re-anchored at PORTAL_ROOT too (os_roots.portal_candidates),
    so the WebPortal spellings and the web-static one both answer in a checkout
    and in the image.
    """
    yield source
    normalized = source.replace('\\', '/').lstrip('/')
    for prefix in ('APK:PODS/APK:audio:WebPortal/SRC/APK:FrontEnd/', 'FrontEnd/',
                   'APK:Softapps/APK.audio/FrontEnd/', 'apps/APK.audio/FrontEnd/'):
        if normalized.startswith(prefix):
            rest = normalized[len(prefix):]
            yield os.path.join(os.path.relpath(ENGINE_ROOT, REPO_ROOT), rest)
            return
    for candidate in os_roots.portal_candidates(normalized):
        yield os.path.relpath(candidate, REPO_ROOT)


# --------------------------------------------------------------------------
# `requires` — WHAT AN APP NEEDS RUNNING TO BE WORTH OPENING (PLAN-3412.01)
# --------------------------------------------------------------------------
#
#   "requires": {"plugins": ["midi"], "services": ["broker"]}
#
#   plugins   plugin tokens exactly as incoming/api spells them -- the <token>
#             in APK.audio/System/Protocols/<token>/incoming/api. The Launch
#             Pad asks OS.pluginAlive(token) of each and marks the app
#             "needs <token> (not running)" when one is not alive.
#   services  the bench's own services by name: `broker` (the MQTT broker the
#             shell is on), `osapi` (this server's /api), `node` (the
#             BareMetal node's /plugins gateway).
#   api       the /api routes an app calls. This is what the older LIST form
#             meant -- three manifests say "requires": ["/api/time"] -- so a
#             list is read as {"api": [...]} and nothing that wrote it breaks.
#
# Written in display.json under OS/ and under Softapps/ alike; both readers
# (list_displays and place_app) carry it normalised, so the shell only ever
# sees the object form. An absent key is an empty object, not a guess.
REQUIRES_KEYS = ('plugins', 'services', 'api')


def normalize_requires(value):
    if isinstance(value, list):
        value = {'api': value}
    if not isinstance(value, dict):
        return {}
    out = {}
    for key in REQUIRES_KEYS:
        items = value.get(key)
        if isinstance(items, str):
            items = [items]
        if isinstance(items, list):
            out[key] = [str(item) for item in items if item]
    return out


def list_displays():
    displays = []
    for name in sorted(os.listdir(OS_ROOT)):
        folder = os.path.join(OS_ROOT, name)
        if not os.path.isdir(folder):
            continue
        if name.lower() in NON_DISPLAY_DIRS or name.startswith('.'):
            continue

        manifest = read_manifest(folder)
        frames = count_frames(display_source(name, manifest))
        display = {
            'id': manifest.get('id') or slug(name),
            'name': manifest.get('name') or name,
            'folder': name,
            'icon': manifest.get('icon') or DEFAULT_ICONS.get(name.lower(), '🪟'),
            'group': manifest.get('group') or 'Displays',
            'subGroup': manifest.get('subGroup') or 'General',
            'kind': manifest.get('kind') or ('frames' if frames else 'empty'),
            # The diagram's colour: 'execution' is something that runs (orange),
            # 'artifact' is something produced and kept (blue). Independent of
            # `kind`, which only says how the window draws itself.
            'class': manifest.get('class') or 'execution',
            'description': manifest.get('description') or '',
            # A display can be an application the portal already holds:
            # kind "web" names its entry page, relative to PORTAL_ROOT, and
            # the window frames whatever is on disk. Nothing is copied in.
            'app': manifest.get('app') or '',
            # `sound` puts a web display on the sound site, in a sandboxed
            # frame behind the watchdog -- see APK:OS/Apps/Web/sound-frame.
            'site': manifest.get('site') or '',
            'url': manifest.get('url') or app_url(manifest.get('app')),
            # A `web` display whose page is a ROUTE THIS SERVER ANSWERS rather
            # than a file in the tree. `app` is resolved against the portal and
            # framed as `../<app>`; a route is already absolute and is framed
            # as it stands. DockTor is the case it exists for --
            # it is a second server relayed at /manager/, and there is no file
            # under the portal that names it. A display declares one or the
            # other, never both.
            'route': manifest.get('route') or '',
            # The floor on the service ladder this display may be opened from,
            # or '' for anything (which is almost everything). The ladder is
            # Header/auth/roster/operator-roster.js and the gate is
            # Window Manager/launch-app; this only carries what the folder said.
            'service': manifest.get('service') or '',
            'topic': manifest.get('topic') or os_topics.gui_display(slug(name)),
            'autostart': bool(manifest.get('autostart')),
            'frames': frames,
            'error': manifest.get('error'),
            # Where this display sits in the pipeline, and whether it runs work
            # or holds what a run produced. Both are read off what the folder
            # already says: "3 · Missions" carries its own number.
            'stage': stage_key(manifest.get('stage'))
                     or stage_key(manifest.get('subGroup')),
            # A builder board narrows the task table to one lane. The lane is
            # named, not numbered -- `stage` above is the pipeline's number --
            # so the two must not share a field, or "11a · The Cycle" becomes
            # the name the board searches for and finds nothing.
            'taskStage': task_stage(manifest),
            'role': manifest.get('role')
                    or ROLE_BY_GROUP.get(manifest.get('group'), DEFAULT_ROLE),
            'feeds': ([manifest['feeds']] if isinstance(manifest.get('feeds'), str)
                      else list(manifest.get('feeds') or [])),
            # THE DISPLAYS THAT READ THIS ONE'S SUBJECT OFF THE BROKER.
            #
            # For the window that comes up empty because its application was
            # withheld from the deploy: the bundle is not on apk.audio, but what
            # the bundle is ABOUT very often is, published by a sweep and drawn
            # by a display that is on the site. Apps/Web/mount-web-app offers
            # them at the foot of that panel.
            #
            # Declared here and not worked out from anything, for the reason
            # that file spells out -- no field in a manifest says what a display
            # is about in a form two of them can be compared on, so a derived
            # answer would be a guess that sends somebody to the wrong window.
            # A string is taken as a list of one, the same as `feeds`.
            'busDisplays': ([manifest['busDisplays']]
                            if isinstance(manifest.get('busDisplays'), str)
                            else list(manifest.get('busDisplays') or [])),
            # A display can declare itself unauthored on purpose and say why
            # (PLAN-103.02). Twelve manifests carry a `pendingNote`: a paragraph
            # of reasoning ending in a plan id, written so the reason travels
            # with the folder it is about.
            #
            # Both keys travel or neither is worth sending. The flag is what a
            # surface switches on; the note is the only thing that makes the flag
            # mean "designed, reasoned, waiting on a named blocker" rather than
            # "broken".
            # THE DEVICES DRAW THIS ONE. A frames display naming `"panels"`
            # grafts in every device panel retained under
            # APK.audio/System/Gui/Panels/ whose placement starts with this
            # value (OS/Apps/Frames/bus-panels). The panels are published by
            # the orchestrator on the thick node, not walked from a folder, so
            # the shell is the only thing that reads them.
            'panels': manifest.get('panels') or '',
            # OFFERED OR NOT. `"listed": false` keeps a display out of the lists people
            # browse while routes, solo links and lookups by id still find it — Device
            # Consoles, the host the Discovery Engine's device card opens a GUI in.
            'listed': manifest.get('listed', True) is not False,
            'pending': bool(manifest.get('pending')),
            'pendingNote': manifest.get('pendingNote') or '',
            # THE PLUGIN THIS WINDOW IS FED BY (PLAN-3414.01). A token, or
            # {"token", "grey", "note"}; OS/core/plugin-alive draws the banner
            # and greys the window while that plugin is not alive. Passed as
            # written -- the shell owns the reading of it.
            'pluginAlive': manifest.get('pluginAlive') or '',
            # THE ENGINE A `dsp` WINDOW DRAWS. render-app-body opens
            # Mixer/index.html?fx=<plugin || id>, and the Sampler registers its
            # engines under lower-case ids (`drumsynth`, `chorus`), so a display
            # whose folder id is not the engine id must say which engine it is.
            # Dropped here, the DrumSynth window asked for `fx=DrumSynth`.
            'plugin': manifest.get('plugin') or '',
            'requires': normalize_requires(manifest.get('requires')),
            # Draws `⟳` on the desktop: a tree a builder owns and has not run.
            # Read off the STAMP the generator drops, NOT the manifest -- none of
            # the 67 display.json files carry a `generated` key, so
            # manifest.get('generated') would be False for every display and the
            # two consumers (mount-frames.js, render-desktop-icons.js) would get
            # nothing. The stamp is what `prune` already trusts: one list to keep
            # in step, not two (PLAN-60.06).
            'generated': os.path.isdir(display_source(name, manifest)) and any(
                STAMP in files
                for _, _, files in os.walk(display_source(name, manifest))),
        }
        # The USB things this window IS the interface for, as the folder
        # declares them: "054c" (a vendor), "046d:c626" (one product),
        # "046d:c6*" (a product prefix), "if:01.03" (any device with an
        # interface of that class.subclass — MIDI streaming). The Discovery
        # Engine's USB rows and icons link to the window that claims them;
        # nothing outside the folder lists devices. Absent unless declared.
        if manifest.get('usb'):
            display['usb'] = [str(c) for c in manifest['usb'] if c]
        # The KINDS OF DEVICE this app works with, as the app declares them:
        # "printers" (a device's `type` on its panel), a BIM part class or
        # category, or a part id. A device window's Associated Apps tab lists
        # every app whose worksWith names that device -- the app says what it
        # serves; no list of devices-to-apps is kept anywhere (2026-11-07).
        if manifest.get('worksWith'):
            display['worksWith'] = [str(c) for c in manifest['worksWith'] if c]
        displays.append(display)
        displays.extend(expand_variants(display, manifest))
    return displays


# --------------------------------------------------------------------------
# `variants` -- ONE APP, MORE THAN ONE WAY TO RUN IT, ONE ICON PER WAY
# --------------------------------------------------------------------------
#
#   "variants": [{"id": "sampler", "name": "Chorus in the Sampler",
#                 "flag": "#/chorus", "icon": "🎶",
#                 "app": "APK:Softapps/AUDIO/AUDIO.Sampler/index.html#/chorus"}]
#
# A display whose application already takes a mode -- a URL parameter, a deep
# link, a CLI flag -- lists each extra way here, and every variant becomes a
# display of its own beside the one that declared it: same group, same
# sub-group, its own icon on the desk and its own line in the Launch Pad, with
# `flag` drawn as a badge on that icon so the two can be told apart at a glance.
#
#   id    required; the variant's display id is `<display id>_<id>`
#   flag  required; the mode as the application spells it, shown on the icon
#   app / route / url   what the variant opens (a portal path, as `app` is for
#         any web display); at least one, or the variant is dropped --
#         a tile that opens nothing is the thing this file keeps refusing
#   name  default "<display name> <flag>"; icon default the display's own
#   kind  default `web` (a variant opens a page); site, description optional
#   subGroup  default the display's own; a variant may sit in another sub-group
#         of the same group (Ingest & Capture › Audio Files, 2026-11-06)
#
# A variant never carries frames: the frame tree belongs to the folder, and
# the folder is drawn once, by the display that owns it.
VARIANT_FIELDS = ('app', 'route', 'url')


def expand_variants(display, manifest):
    variants = manifest.get('variants')
    if not isinstance(variants, list):
        return []
    out = []
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        vid = str(variant.get('id') or '').strip()
        flag = str(variant.get('flag') or '').strip()
        if not vid or not flag or not any(variant.get(k) for k in VARIANT_FIELDS):
            continue
        app = variant.get('app') or ''
        entry = dict(display)
        entry.update({
            'id': f"{display['id']}_{slug(vid)}",
            'name': variant.get('name') or f"{display['name']} {flag}",
            'icon': variant.get('icon') or display['icon'],
            'kind': variant.get('kind') or 'web',
            'description': variant.get('description') or display['description'],
            'app': app,
            'url': variant.get('url') or app_url(app),
            'route': variant.get('route') or '',
            'site': variant.get('site') or '',
            'plugin': variant.get('plugin') or '',
            'topic': os_topics.gui_display(slug(f"{display['folder']} {vid}")),
            'autostart': False,
            'frames': 0,
            'panels': '',
            'generated': False,
            'flag': flag,
            'variantOf': display['id'],
            'subGroup': str(variant.get('subGroup') or '').strip() or display.get('subGroup', ''),
        })
        out.append(entry)
    return out


# A .json under a display folder is a panel for the widget engine to draw, with
# two exceptions -- both of them the folder talking about itself rather than
# drawing anything. `display.json` says what the display IS; `cycles.json` is the
# mission's standing order to Re-Cycle, a table of task ids and cadences that has
# no widgets in it and would render as an empty frame with a tab.
NOT_A_FRAME = {'display.json', 'cycles.json'}


def is_frame_entry(name):
    """Whether a directory entry is something the widget engine would render.

    THE ONE PLACE THAT DECIDES, because `count_frames` and `build_tree` used to
    decide separately and disagreed: `build_tree` skipped a dot-entry and
    `count_frames` walked into it, so a reserved `.schema/` folder was INVISIBLE
    in the tree and still COUNTED as frames. A display that reports N frames and
    serves fewer is the audit's §2.1 shape in the smallest possible form -- the
    number is believed and there is nothing behind it. WP-6's uncarried bullet
    (20260827_AUDIT_HARVEST_PLAN.md §9.2).

    Nothing under APK:OS is dotted today, so folding the rule moves no committed
    count. It is here so that the first reserved folder somebody adds does not
    move one silently."""
    return not name.startswith('.') and name not in NOT_A_FRAME


def count_frames(folder):
    total = 0
    for _root, dirs, files in os.walk(folder, followlinks=True):
        # In place: os.walk reads `dirs` back, so pruning here is what stops the
        # descent rather than merely hiding the folder's own name.
        dirs[:] = [d for d in dirs if is_frame_entry(d)]
        total += sum(1 for f in files if f.endswith('.json') and is_frame_entry(f))
    return total


def slug(name):
    return re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_')


# --------------------------------------------------------------------------
# Frame tree — walk a display's folders and build the tab tree from them
# --------------------------------------------------------------------------

def natural_key(name):
    """Sort `1_Lab_Instruments` before `10_Google and Apple`.

    The numeric prefix on a frame folder IS the author's ordering — it is the
    only thing in the tree that says what comes first. Plain `sorted()` reads
    it as text, so `10_` and `12_` sorted ahead of `1_` and the Discovered tab
    strip opened with Google and Apple before Lab Instruments. Splitting the
    digit runs out and comparing them as numbers makes the prefix mean what it
    was written to mean.
    """
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r'(\d+)', name)]


def build_tree(folder, rel='', inline=True):
    """The walk, with every device directory in it given a readable name.

    The walk itself is `walk_tree`; this is the one entry point both readers of
    a frame tree come through — the live `/api/tree` and the snapshot
    `build_os_manifests.py` commits — so the name a device tab wears is
    resolved once and cannot differ between them. See device_names.py.
    """
    tree = walk_tree(folder, rel, inline)
    if device_names is not None:
        device_names.name_devices(tree)
    return tree


def walk_tree(folder, rel='', inline=True):
    """Recursive {name,type,path,children|content} tree with .json contents inlined.

    Top-level directories become tier 1 tabs and what is inside them becomes
    tier 2; .json files become frames rendered by the widget engine — identical
    in shape to APK.audio's /api/tree so LoaderOrchestrator consumes it
    unchanged.

    `inline=False` drops the `content` key and returns the LISTING alone —
    name, type, path, children. Every frame is then reachable one at a time
    through `/api/frame?path=`, which resolves through THIS function's `path`
    values and the same source folder, so the two answers cannot disagree
    about where a frame lives.

    Inlining stays the default on purpose. It is what the shell's tab layer
    reads today (`WindowManager.jsx` and `TabManager.jsx` take `node.content`
    straight off the tree node) and what the committed `FrontEnd/api/tree.json`
    fallback is a snapshot of, so flipping the default would blank every panel
    before its reader is moved. The caller asks for the listing; the server
    does not decide for it.
    """
    node = {
        'name': os.path.basename(folder) or folder,
        'type': 'directory',
        'path': rel,
        'children': [],
    }
    try:
        entries = sorted(os.listdir(folder), key=natural_key)
    except OSError:
        return node

    for entry in entries:
        if not is_frame_entry(entry):
            continue
        full = os.path.join(folder, entry)
        child_rel = posixpath.join(rel, entry) if rel else entry
        if os.path.isdir(full):
            node['children'].append(walk_tree(full, child_rel, inline))
        elif entry.endswith('.json'):
            child = {'name': entry, 'type': 'file', 'path': child_rel}
            if inline:
                try:
                    with open(full, 'r', encoding='utf-8') as fh:
                        child['content'] = json.load(fh)
                except (OSError, ValueError) as exc:
                    child['error'] = str(exc)
            node['children'].append(child)
        else:
            node['children'].append({
                'name': entry, 'type': 'file', 'path': child_rel,
                'size': os.path.getsize(full) if os.path.exists(full) else 0,
            })
    return node


def frame_root(folder_name):
    """The folder a display's frames live in, or None if there is no such display.

    Split out of the `/api/tree` handler so `/api/frame` resolves a path the
    SAME way the tree that named it did — display folder first, then whatever
    `display.json`'s `source` re-anchors it to. Two copies of this two-step
    were how a frame could be listed at a path the frame route then 404'd on.
    """
    if not folder_name:
        return None
    folder = safe_join(OS_ROOT, folder_name)
    if not folder or not os.path.isdir(folder):
        return None
    return display_source(folder_name, read_manifest(folder))


def frame_relative(folder_name, rel):
    """Strip the display prefix `build_tree` puts on every path it emits.

    `/api/tree?display=X` is called as `build_tree(folder, X)`, so every frame
    in the answer is pathed `X/sub/panel.json` while the folder it is read from
    is the display source itself. A caller handing back a path it was given
    must not have to know that; a caller that already trimmed it must still
    work. Hence: strip the prefix if it is there, and take the rest as-is.
    """
    rel = (rel or '').replace('\\', '/').lstrip('/')
    prefix = folder_name + '/'
    if rel == folder_name:
        return ''
    if rel.startswith(prefix):
        rel = rel[len(prefix):]
    return rel
