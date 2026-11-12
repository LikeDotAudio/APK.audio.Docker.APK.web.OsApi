#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""
🖥️  APK:OS — Front End Of The Server & Automatic Builder
--------------------------------------------------------
APK:OS is the single front end for the APK.audio server. It serves the OS shell
(desktop, windows, taskbar, data bus monitor) and exposes the APIs the shell
needs to build itself (every `/api/x` below also answers as `/api/os/x`, the
spelling the shell uses so the WebPortal gateway can route it here):

  GET  /                     -> the OS shell (index.html)
  GET  /api/displays         -> the display registry (one entry per display folder)
  GET  /api/os/modules       -> ordered CSS + JS manifest of the shell's own modules
  GET  /api/os/sound-modules -> the same, for the sound site's pages (Midi, Mixer, the sound host)
  GET  /api/apps             -> every application in the repository, as a folder chain
  GET  /api/tree?display=X   -> frame tree for a display, .json inlined (&content=0: listing only)
  GET  /api/frame?display=X  -> one frame by &path=, the body &content=0 leaves out
  GET  /api/search           -> every panel, instance and connection, flattened
                                (&rebuild=1 walks the folders again)
  GET  /api/komands          -> komand vocabularies grouped into skills
  GET  /api/devices          -> every discovered device, folded from its sightings.
                                Each one carries the port it answers on AND the
                                API it answers there — see `instrument_api_for`
  GET  /api/instrument/api   -> one instrument's whole command surface, sorted into
                                Get, Set, Nab, Rig and Do (&model=X [&family=Y]);
                                with no model, the catalogue of every model held
  GET  /api/instrument/status -> one discovered box, by &protocol= &resource=
  GET  /api/instrument/gui   -> a bare page to drive that one box (instrument_page)
  GET  /api/instrument/panel -> the panels presented for one model (&model=), off the bus
  POST /api/instrument/send  -> one command on that box's Write topic, reply off Read
  GET  /api/engine/scripts   -> ordered widget-engine script manifest
  GET  /api/fs?path=X        -> real filesystem listing for the Folder Navigator
  GET  /api/file?path=X      -> read one file (text/json)
  GET  /api/builder/tasks    -> declared build tasks
  GET  /api/mission/cycles   -> the mission's cycle plan, task defaults merged in
  POST /api/builder/run      -> start a build task, returns {job}
  POST /api/bench/program    -> save one bench program (validated against
                                apk.gcode.json), returns {saved, programs}
  GET  /api/builder/job?id=X -> status + accumulated log for a job
  GET  /engine/* · /FrontEnd/* -> the widget engine and its vendor libs, one mount
  GET  /FrontEnd/apkos-frame-host.html -> frame renderer host page for iframes
  GET  /repo/*               -> repository root, read only
  ANY  /manager/*            -> relayed to DockTor; see MANAGER_MOUNT
  ANY  /discovery/*          -> relayed to the Discovery Engine (:8120); see DISCOVERY_MOUNT
  POST /api/poke             -> ping one capture point, report it on the bus
  GET  /api/documents        -> the document type graph and everything filed
  POST /api/machine/command  -> a power / run / deploy for one machine, in two
                                steps (ticket, then confirm), logged and published
                                as apkaudio-operator (machine_command.py)
  POST /api/capture          -> file one still from a bench camera as a `capture`
                                document — bench, position, source, time and unit
  POST /api/document         -> file one document: validate against the declared
                                envelope, stamp an id and revision, write the
                                artifact under APK:OS/Artifacts/
  POST /api/intake/receive   -> an intake-order per box the bench presents that
                                no order names, by serial / MAC (osapi/work_orders.py)
  POST /api/missions/plan    -> a mission-plan per work order no plan names yet
  ANY  /api/netgear/*        -> the Network display's switch inventory and the
                                netgear-cli runs behind it; see netgear_switches
  GET  /api/network/candidates -> one guess per physical interface about what is
                                on the far end of it, with its evidence; no
                                vendor, nothing asked on the wire
  GET  /api/discovery/sweep  -> the discovery sweep's state and its countdown
  POST /api/discovery/sweep  -> sweep now (derive capture points, check them)
  GET  /chime.wav            -> 1s PCM WAV hour chime audio asset (Accept-Ranges: bytes)
  GET  /api/chime            -> the hour chime's roster, state, countdown, and
                                the unarmed NRC signal program for the generators
  POST /api/chime            -> strike the hour now (&hour=N for a named hour)
  GET  /api/device/groups    -> what is tied to what: one instrument's several
                                consoles, and families driven together
  POST /api/device/group/command -> fan one command out to a whole group

Every display folder under APK:OS is a display. The shell asks the server what
displays exist and builds its desktop, start menu and windows from the answer —
the same folders-are-the-UI model APK.audio used for Gui_Frames, moved up to be
the whole OS.
"""

import argparse
import errno
import json
import mimetypes
import os
import ssl
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer

# THIS FILE IS NOT IN APK:OS ANY MORE, AND IT IS NOT THE WHOLE SERVER ANY MORE.
# The pod-repo split put the Python in `PODS/POD.THIN/WEB.OsApi/SRC/`; the 2026-10-30
# audit (IMPROVEMENTS #4) cut the 5,650-line monolith into `osapi/` — one module
# per sub-domain, routes registered in `osapi/routes_*.py`. What stays here is
# the handler, the search index, the snapshots and `main()`. `os_roots` resolves
# the trees once, for a checkout and for the image alike, and osapi.context
# holds the answer.
CODE_ROOT = os.path.dirname(os.path.abspath(__file__))
if CODE_ROOT not in sys.path:
    sys.path.insert(0, CODE_ROOT)

import report  # noqa: E402 — the OS API's voice on the report contract (ROAD-3695)
from osapi.context import (  # noqa: E402
    DEFAULT_PORT, ENGINE_ROOT, OS_ROOT, PORTAL_ROOT, REPO_ROOT,
    capture_store, device_panels, discovery_sweep, env_switched_off, hour_chime)
from osapi.announce import announce_write  # noqa: E402
from osapi.apps import project_apps  # noqa: E402
from osapi.builder import load_tasks  # noqa: E402
from osapi.displays import frame_root, list_displays, walk_tree  # noqa: E402
from osapi.fs import safe_join  # noqa: E402
from osapi.routing import DELETE, GET, POST  # noqa: E402
from osapi.shell_manifests import os_modules, sound_modules  # noqa: E402

# THE ROUTES REGISTER THEMSELVES BY BEING IMPORTED (osapi.routing). One module
# per sub-domain; the order here is the order their PREFIX routes are tried,
# and no two of them claim overlapping prefixes.
from osapi import routes_manager  # noqa: E402,F401 — /manager, /manager/*
from osapi import routes_discovery  # noqa: E402,F401 — /discovery, /discovery/*
from osapi import routes_shell  # noqa: E402,F401 — the shell, displays, frames, manifests
from osapi import routes_documents  # noqa: E402,F401 — documents, big picture, captures, programs
from osapi import routes_builder  # noqa: E402,F401 — builder tasks and jobs, mission cycles
from osapi import routes_fs  # noqa: E402,F401 — /api/fs, /api/file
from osapi import routes_instruments  # noqa: E402,F401 — komands, the instrument API family
from osapi import routes_bench  # noqa: E402,F401 — devices, sweep, chime, groups, poke, machine
from osapi import routes_network  # noqa: E402,F401 — netbox, config, candidates, netgear
from osapi import routes_captures  # noqa: E402,F401 — /api/captures*: what the recorder kept
from osapi import routes_qualified  # noqa: E402,F401 — /api/os/captures/qualified: what a GRAB is compiled from
from osapi import routes_red_flags  # noqa: E402,F401 — /api/os/captures/red-flags: failed/slow VISA tickets
from osapi import routes_certificates  # noqa: E402,F401 — /api/os/certificates: no instrument GUI used until it passes
from osapi import routes_round_robin  # noqa: E402,F401 — /api/os/captures/graphs: a meter over time, one graph per function
from osapi import routes_all_off  # noqa: E402,F401 — /api/os/bench/all-off: ⏻ every output on the bench off, now
from osapi import routes_record  # noqa: E402,F401 — /api/os/bench/record: ⏺ RECORD / ⏹ STOP, the recorder's own askers
from osapi import routes_capture_setups  # noqa: E402,F401 — /api/captures/setup*: what a recording device is set to, named and for
from osapi import routes_decorations  # noqa: E402,F401 — /api/decorations: the operator's emoji + note on any text
from osapi import routes_stepper  # noqa: E402,F401 — /api/os/stepper: the generator sets the tone, the rest catch up
from osapi.routes_gantt import put_project  # noqa: E402
from osapi.routes_manager import MANAGER_MOUNT, proxy_to_manager  # noqa: E402
from osapi.routes_discovery import DISCOVERY_MOUNT, proxy_to_discovery  # noqa: E402
from osapi.routes_network import NETGEAR_MOUNT  # noqa: E402

# READ BY OTHER SCRIPTS BY NAME. `PODS/POD.THIN/WEB.OsApi/SRC/build_os_manifests.py`
# loads this file by path and reads read_manifest, build_tree, display_source,
# ENGINE_ROOT, render_frame_host, engine_scripts, list_displays, os_modules,
# sound_modules, project_apps, komand_skills and mission_cycles off it, so every
# one of them stays importable from here (http_routes_test.py holds the list).
from osapi.displays import build_tree, display_source, read_manifest  # noqa: E402,F401
from osapi.shell_manifests import engine_scripts, render_frame_host  # noqa: E402,F401
from osapi.instruments import komand_skills  # noqa: E402,F401
from osapi.builder import mission_cycles  # noqa: E402,F401
from osapi.pi_node import pi_node  # noqa: E402,F401

# --------------------------------------------------------------------------
# The search index — one answer for "where is the DMM"
#
# A bench thing is never one thing. `DMM` is a panel in `Capture Points`, a
# second panel in `CAD Drawings`, an instrument row in `Discovered`, nine
# capture points with a side and a terminal each, and a generated console in
# `Device Consoles`. Every one of those already exists and none of them names
# the others, so finding the set meant knowing which display to open first --
# which is the knowledge a search box is supposed to remove the need for.
#
# So this flattens every display's frame tree into three kinds of row:
#
#   panel        a frame -- the GUI for something
#   instance     a device the discovery found, by whatever column names it
#   connection   a capture point, a pin, an interface or a link -- the things
#                with a SIDE, which is how inputs and outputs are told apart
#
# and each row carries `where`: the panels that draw it. That is the join the
# shell's footer search follows in both directions -- a discovered instance to
# the GUI that draws it, and a GUI to the inputs, outputs and connections on it.
#
# THE LABEL IS NOT COMPUTED HERE. A panel's name is `OS.frameParts` in
# build-frame-tabs.js -- ordering prefixes off, hardware addresses left alone,
# the folder said once rather than twice -- and that rule has a test beside it
# and a NAMING_GLOSSARY rule behind it. This sends the PATH and the shell reads
# the name off it with the same function the tab strip uses, so the search and
# the strip cannot start disagreeing about what a panel is called.
#
# NOTHING VOLATILE IS CARRIED. A row's `status`, `last_seen`, `checked` and
# `verdict` are what the sweep last found; they change without the bench
# changing, and an index that moved every time a box was pinged would be a
# different answer every minute for the same question. What is indexed is
# identity: the name, the side, the terminal, the topic.
# --------------------------------------------------------------------------

SEARCH_VOLATILE = {'status', 'last_seen', 'checked', 'verdict', '_row_state',
                   '_rtt_ms', 'snapshot_at'}

# Which column names a row, decided by the headers the table declares. First
# match wins, so the specific shapes are listed before the loose ones: a capture
# point table carries `device` as well, and read by the `device` rule it would
# index nine copies of one instrument instead of nine points.
#
# `crosspoint` tables are deliberately absent. 2,676 of the 6,404 table rows in
# this tree are matrix cells named `in_pin -> out_pin`; they are a property of
# the matrix panel rather than things anybody searches for by name, and indexing
# them would treble the file to bury the rows that answer a question.
SEARCH_ROW_RULES = (
    # (headers that must be present, kind, the column that names it,
    #  the columns worth carrying as detail)
    (('point', 'terminal'), 'connection', 'point',
     ('device', 'side', 'signal', 'terminal')),
    (('pin', 'point'), 'connection', 'point',
     ('ref', 'side', 'connector', 'terminal')),
    (('interface', 'side'), 'connection', 'interface',
     ('side', 'terminal', 'domain', 'detail')),
    (('interface',), 'connection', 'interface',
     ('kind', 'family', 'domain', 'carries')),
    (('from', 'to'), 'connection', None, ('binding', 'carries')),
    (('device', 'family'), 'instance', 'device',
     ('family', 'subnet', 'address', 'port')),
    (('instance', 'service_type'), 'instance', 'instance',
     ('vendor', 'hostname', 'port')),
    (('friendly_name',), 'instance', 'friendly_name',
     ('model', 'vendor', 'addresses')),
    (('port', 'model', 'serial'), 'instance', 'model',
     ('manufacturer', 'serial', 'port')),
)

# How many panels one row lists. A device on a bench with a console, a drawing,
# a points table and a discovery row is on four; a hundred is a table that was
# copied, not a thing with a hundred homes.
SEARCH_WHERE_LIMIT = 6


def search_tables(node, found):
    """Every OcaTable with rows in it, anywhere inside one frame's content."""
    if isinstance(node, list):
        for item in node:
            search_tables(item, found)
    elif isinstance(node, dict):
        if node.get('type') == 'OcaTable' and isinstance(node.get('data'), list):
            found.append(node)
        for value in node.values():
            if isinstance(value, (dict, list)):
                search_tables(value, found)
    return found


def search_rule(headers):
    """Which rule reads this table, decided from its headers alone, or None.

    Asked once per table rather than once per row, and that is not only speed:
    the two questions are different. A table nothing can name is a SHAPE this
    does not index -- a crosspoint matrix, a property list -- while a row whose
    name column is empty is one bad row in a table that is otherwise fine. Read
    together, the first blank `device` cell in a 474-row discovery table used to
    end the read of it.
    """
    have = set(headers)
    for rule in SEARCH_ROW_RULES:
        if have.issuperset(rule[0]):
            return rule
    return None


# Which column says what a connection BELONGS TO. A capture point names its
# device, a pin names the node it is on: either way it is the join back to the
# instance, and reading it out of the detail string at the far end would be
# parsing a sentence for a fact that was a field here.
SEARCH_OWNER_COLUMNS = ('device', 'node', 'ref')


def search_row(rule, row):
    """One row as (kind, name, detail, owner, side), or None when nothing names it."""
    _, kind, name_column, detail_columns = rule

    if name_column is None:                # a link: the two ends ARE the name
        left = str(row.get('from') or '').strip()
        right = str(row.get('to') or '').strip()
        name = f'{left} → {right}' if left and right else ''
    else:
        name = str(row.get(name_column) or '').strip()

    if not name or name in ('N/A', '-'):
        return None

    detail = []
    for column in detail_columns:
        if column == name_column or column in SEARCH_VOLATILE:
            continue
        value = str(row.get(column) or '').strip()
        if value and value not in ('N/A', '-') and value not in detail:
            detail.append(value)

    owner = ''
    for column in SEARCH_OWNER_COLUMNS:
        candidate = str(row.get(column) or '').strip()
        if candidate and candidate not in ('N/A', '-') and candidate != name:
            owner = candidate
            break

    # Which way it faces, carried as its own field rather than left inside the
    # sentence. `input` and `output` are how the shell tells the two apart when
    # it lists what is on a panel, and sniffing a joined detail string for the
    # word would find `input` in `Digital inputs 1-2` as readily as in a side.
    return kind, name, ' · '.join(detail), owner, str(row.get('side') or '').strip()


def search_index():
    """Every panel, instance and connection in the tree, as one flat list.

    Built by walking the displays the same way `/api/tree` does, so a display
    that gained a panel this morning is searchable without anything being
    regenerated. Held in `_SEARCH_CACHE` afterwards: the walk reads ~12 MB of
    frame JSON and the answer only changes when the folders do.
    """
    displays = list_displays()
    panels = []
    rows = {}                              # (kind, name) -> entry, so a thing
                                           # on four panels is one row with four

    for display in displays:
        folder_name = display.get('folder') or display.get('name')
        root = frame_root(folder_name)
        if not root or not os.path.isdir(root):
            continue

        # `walk_tree`, not `build_tree`: the search index reads frame CONTENT
        # and never a tab label, so resolving 30 trees' worth of device names
        # here would be work nothing asks for.
        stack = [walk_tree(root, folder_name)]
        while stack:
            node = stack.pop()
            for child in node.get('children') or []:
                if child.get('type') == 'directory':
                    stack.append(child)
                    continue
                if not child.get('name', '').endswith('.json'):
                    continue
                content = child.get('content')
                if content is None:
                    continue

                path = child.get('path') or ''
                panels.append({'kind': 'panel',
                               'display': display['name'],
                               'displayId': display['id'],
                               'path': path})

                for table in search_tables(content, []):
                    rule = search_rule(table.get('headers') or [])
                    if rule is None:
                        continue
                    topic = table.get('topic') or ''
                    for row in table.get('data') or []:
                        if not isinstance(row, dict):
                            continue
                        read = search_row(rule, row)
                        if not read:
                            continue
                        kind, name, detail, owner, side = read
                        entry = rows.get((kind, name))
                        if entry is None:
                            entry = rows[(kind, name)] = {
                                'kind': kind, 'name': name, 'detail': detail,
                                'of': owner, 'side': side,
                                'topic': str(row.get('topic') or topic or ''),
                                # The console this thing opens, when its row
                                # carries one. Same exact string every generated
                                # console binds its widgets to, so the search
                                # result joins to a control surface without a
                                # second identity -- see APK:OS/Apps/Frames/
                                # go-to-device.js, which owns the index.
                                #
                                # `topic` above is where the row's VALUE lives
                                # and is not this: a capture point's topic names
                                # the pin, and the box that pin is on is a
                                # different string. Reading one as the other is
                                # what left search able to find a 34401A and
                                # unable to open it.
                                'prefix': str(row.get('_topic_prefix') or ''),
                                'where': []}
                        if len(entry['where']) < SEARCH_WHERE_LIMIT and not any(
                                w['path'] == path for w in entry['where']):
                            entry['where'].append({'display': display['name'],
                                                   'displayId': display['id'],
                                                   'path': path})

    return {'built': int(time.time()),
            'entries': panels + sorted(rows.values(),
                                       key=lambda e: (e['kind'], e['name']))}


_SEARCH_CACHE = {}


def search_answer(rebuild=False):
    """`search_index()`, built once. `?rebuild=1` is the way to a second walk."""
    if rebuild or not _SEARCH_CACHE.get('index'):
        _SEARCH_CACHE['index'] = search_index()
    return _SEARCH_CACHE['index']


@GET.route('/api/search')
def get_search(self, path, qs):
    # The footer's search box, and the only reader. Built on the first
    # ask and held, because the walk reads every frame in the tree --
    # see search_index. `&rebuild=1` is how a folder added since boot
    # becomes findable without restarting the server.
    rebuild = (qs.get('rebuild') or ['0'])[0] not in ('0', '', 'false')
    return self.send_json(search_answer(rebuild))


# --------------------------------------------------------------------------
# HOW A PATH IS WRITTEN IN THIS TREE, AND THE `'by':` FIELD — PLAN-960.01
# --------------------------------------------------------------------------
#
# TWO KINDS OF PATH APPEAR IN THESE FILES AND THEY ARE NOT THE SAME KIND.
#
#   SERVED — `APK:OS/Artifacts/`, `APK:Softapps/Networking/Switch/index.html`,
#            `APK:OS/Apps/Frames/go-to-device.js`. These are relative to the
#            SHELL ROOT, which is what `OS_ROOT` resolves and what a browser
#            asks for. They are correct as written and must not be expanded:
#            a served path is the thing the reader will type into a URL bar or
#            find with a grep from here, and prefixing it with the container's
#            checkout path would name something no request ever carries.
#
#   CHECKOUT — written IN FULL from the repository root, and today that means
#            starting `APK:PODS/<stack>/SRC/`. `netgear_switches.py` shows
#            both in one docstring: the display and its page are served paths,
#            and the Rust binary behind them is a checkout path with all six
#            segments. That contrast is the rule, not an inconsistency.
#
# A bare `APK:OS/` is therefore not automatically stale. It is stale only when
# it means a checkout location — which is what `discovery_sweep.py`'s own
# `REPOSITORY_ROOT` comment is careful to say out loud.
#
# AND `'by':` IS AN IDENTITY, NOT A PATH. It says which module wrote a job
# entry, it is read in the Executed Tasks log and nowhere else, and nobody
# pastes it at a shell. It is deliberately the module's SERVED name so that it
# stays the same string across a container move — the log's whole value is that
# yesterday's entries and today's agree about who wrote them, and a field that
# changed spelling on 2026-09-06 would have split one writer into two. Every
# `'by':` in this tree is an identity on these terms; a new one does not need
# to re-litigate it.


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

# The site mounts the OS at /APK:OS/; the server IS the OS, so it answers
# with or without that prefix, encoded or not.
OS_URL_PREFIXES = ('/APK:OS/', '/APK%3AOS/', '/APK%3aOS/')

# The shell's API prefix behind the gateway; see `query`.
OS_API_PREFIX = '/api/os/'
OS_API_UNFOLDED = ('/api/os/modules', '/api/os/sound-modules')

# The engine answers to its folder name and to the older /engine/ alias.
#
# `FrontEnd` is what the rest of the repository already calls it: every `"source"`
# in a display.json, the portal's Panel Studio link, the wasm build task.
# `/engine/` is a name only the shell used, and a live site has no mount table,
# only folders. Serving both means one URL, `../FrontEnd/...`, resolves here and
# on apk.audio alike, so the shell does not have to know which it is talking to.
MOUNTS = {
    '/FrontEnd/': ENGINE_ROOT,
    '/engine/': ENGINE_ROOT,
    '/repo/': REPO_ROOT,
}

# The repository's own folder names, answered from the web root -- the same law as
# /APK:OS/ and /FrontEnd/ above.
#
# apk.audio IS the repository: deploy.py uploads an app under its repository path,
# so a page authored for the live site links to
# `/APK:Softapps/SCAN/Web_Front/dist/index.html` and that is correct there. Here
# the web root is APK:OS, so the same link 404s -- which is what the Scanalyzer
# frame drew inside its iframe, and what any frame embedding a built app would
# draw next. Matching on the prefixes the repository's top level actually uses
# keeps this an alias for /repo/ rather than an open door onto the filesystem;
# safe_join below still holds the root.
REPO_URL_PREFIXES = ('/APK:', '/APK%3A', '/APK%3a', '/APK_')



class HeadSink:
    """Holds a response's headers and drops its body, for HEAD.

    BaseHTTPRequestHandler writes the header block through the same `wfile` as
    the body, so a HEAD cannot simply discard every write. It discards the ones
    that come after `end_headers`, which is exactly the body -- and reports the
    byte count back, so a handler that checks what it wrote sees no difference.
    """

    def __init__(self, real):
        self.real = real
        self.headers_open = True

    def write(self, data):
        if self.headers_open:
            return self.real.write(data)
        return len(data)

    def flush(self):
        return self.real.flush()


class ApkOsHandler(BaseHTTPRequestHandler):
    """One request. The routes are not here: they are registered by the
    `osapi/routes_*.py` modules in osapi.routing's GET / POST / DELETE tables,
    and do_GET / do_POST / do_DELETE look the path up there. What stays is the
    transport — JSON and file answers, HEAD, the /APK:OS/ and /api/os/ folds —
    and the fallbacks no table claims (mounts, the repository spellings, the
    OS tree)."""
    server_version = 'APK-OS/1.0'

    # Set by osapi.routing.deprecate() on a response from an alias spelling.
    deprecation_headers = ()

    # -- helpers -----------------------------------------------------------
    def send_json(self, payload, status=200):
        # EVERY ERROR REPLY CARRIES A CATALOGUE CODE (ROAD-3695): a `{'error': …}`
        # that names none gets report.error_code's — the reader looks the words
        # up in contracts/problems/problems.json — and a 5xx is said as an error
        # LogLine on System/Log/osapi/error.
        if status >= 400:
            payload = report.with_code(payload, status)
            report.reply_failed(status, getattr(self, 'path', ''), payload)
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store')
        for name, value in self.deprecation_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    # The Network display's prefix — routes_network owns it; kept here because
    # netgear_route() below is the handler-side half of reading it.
    NETGEAR_MOUNT = NETGEAR_MOUNT

    def netgear_route(self, path):
        """The part of `path` after the netgear prefix, or None if it is not ours.

        Returns '' for the prefix itself, so `/api/netgear/switches` yields
        'switches' and a caller can split on '/' without a length check.
        """
        if not path.startswith(self.NETGEAR_MOUNT):
            return None
        return path[len(self.NETGEAR_MOUNT):].strip('/')

    def send_netgear(self, result):
        """A (payload, status) pair from netgear_switches, as JSON."""
        payload, status = result
        return self.send_json(payload, status)

    def send_file(self, path):
        if not os.path.isfile(path):
            self.send_error(404, f'Not found: {path}')
            return
        ctype, _ = mimetypes.guess_type(path)
        if path.endswith('.jsx'):
            ctype = 'text/plain; charset=utf-8'
        if path.endswith('.wasm'):
            ctype = 'application/wasm'
        # A HEAD wants the length, not the bytes. Reading a 40 MB dist bundle to
        # throw it away is what the probe would cost otherwise, on every window.
        if getattr(self, 'head_sink', None) is not None:
            body = b''
            length = os.path.getsize(path)
        else:
            with open(path, 'rb') as fh:
                body = fh.read()
            length = len(body)
        self.send_response(200)
        self.send_header('Content-Type', ctype or 'application/octet-stream')
        self.send_header('Content-Length', str(length))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store')
        for name, value in self.deprecation_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def query(self):
        """Split the request, with the site's /APK:OS/ mount point folded away.

        apk.audio serves the OS out of its own folder, so links into it carry
        that prefix; here the OS is the root. Stripping it means one set of
        URLs works from either side."""
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        for prefix in OS_URL_PREFIXES:
            if path.startswith(prefix):
                path = '/' + path[len(prefix):]
                break
        # `/api/os/x` IS `/api/x`. The shell asks for its API under /api/os/ so
        # the WebPortal gateway can route it here and route /api/frames/ to the
        # orchestrator, whose /api/tree, /api/frame and /api/config collide with
        # this server's by name and differ by query shape (PLAN-3314.01). Folded
        # HERE, not in the gateway, so a hand-run server answers the same URLs.
        # `/api/os/modules` and `/api/os/sound-modules` are the two routes that
        # already live under the prefix and keep their names, so they are not
        # folded into a `/api/modules` nobody declares. Missing the second one
        # 404'd every sound page's manifest behind the gateway, which only the
        # snapshot fallback hid (PLAN-3315.01).
        if path.startswith(OS_API_PREFIX) and path not in OS_API_UNFOLDED:
            path = '/api/' + path[len(OS_API_PREFIX):]
        return path, urllib.parse.parse_qs(parsed.query)

    def log_message(self, format, *args):
        if os.environ.get('APKOS_QUIET'):
            return
        sys.stderr.write('  %s\n' % (format % args))

    def end_headers(self):
        """Close the header block -- and, on a HEAD, the response with it."""
        BaseHTTPRequestHandler.end_headers(self)
        sink = getattr(self, 'head_sink', None)
        if sink is not None:
            sink.headers_open = False

    # -- routes ------------------------------------------------------------
    def do_HEAD(self):
        """Answer a HEAD the way GET would, minus the body.

        Without this, BaseHTTPRequestHandler answers every HEAD with 501, and
        501 is not a 404: the shell probes a web display's entry file with one
        HEAD before deciding it is unpublished (Apps/Web/mount-web-app), so a
        blanket 501 told every window that the app it was about to show is not
        on this site. It is the same routing, so what a HEAD reports is what a
        GET would answer -- there is no second table to drift.

        Every GET route here reads; none of them build or write. That is what
        makes replaying one safe, and it is a condition on new routes, not an
        observation about the current ones."""
        self.head_sink = HeadSink(self.wfile)
        self.wfile = self.head_sink
        try:
            self.do_GET()
        finally:
            self.wfile = self.head_sink.real
            self.head_sink = None

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_PUT(self):
        """Write one GANTT project back to Softapps/TIME/TIME.gantt/ — see
        osapi.routes_gantt; nothing else on this server is writable by PUT."""
        return put_project(self)

    def do_GET(self):
        self.deprecation_headers = ()
        path, qs = self.query()

        # The route tables first (osapi.routing): exact paths, then prefixes —
        # the manager's `/manager/` among them, so `/manager/api/...` never
        # falls into the `/api/` 404 below.
        route = GET.find(path)
        if route is not None:
            return route(self, path, qs)

        # An /api/ path that matched nothing is a missing endpoint, not a
        # missing file. Answering it with the handler's HTML error page is what
        # made a dead route read as a JSON parse error in the browser; say so in
        # the language the caller is already parsing.
        if path.startswith('/api/'):
            return self.send_json({'ok': False,
                                   'error': f'no such endpoint: {path}'}, 404)

        for prefix, root in MOUNTS.items():
            if path.startswith(prefix):
                rel = urllib.parse.unquote(path[len(prefix):])
                target = safe_join(root, rel)
                if not target:
                    return self.send_error(403, 'Path escapes mount root')
                return self.send_file(target)

        # A repository path asked for the way the live site spells it. See
        # REPO_URL_PREFIXES: the whole path is the path, `APK:` prefix and all,
        # so nothing is stripped before the join.
        if path.startswith(REPO_URL_PREFIXES):
            rel = urllib.parse.unquote(path.lstrip('/'))
            # PORTAL FIRST, repository second, and the order is the contract.
            #
            # The URL is what the LIVE SITE serves -- `/APK:Softapps/SCAN/...`,
            # `/APK:OS/...` -- and deploy.py uploads to exactly those names. The
            # folders behind them sit under APK:PODS/POD:APK_THIN/APK:web:Frontend-Assets/SRC/ and
            # the URLs did not follow, so resolving only against the repository
            # root turns every built app a frame embeds into a 404. Anything the
            # portal does not hold -- /APK:Documentation/, /.apk.scripts/ -- still
            # comes from the repo.
            for root, message in ((PORTAL_ROOT, 'Path escapes portal root'),
                                  (REPO_ROOT, 'Path escapes repository root')):
                target = safe_join(root, rel)
                if not target:
                    return self.send_error(403, message)
                if os.path.exists(target):
                    return self.send_file(target)
            return self.send_file(safe_join(REPO_ROOT, rel))

        # Everything else is served from the APK:OS folder itself.
        rel = urllib.parse.unquote(path.lstrip('/'))
        target = safe_join(OS_ROOT, rel)
        if not target:
            return self.send_error(403, 'Path escapes OS root')
        return self.send_file(target)

    def do_POST(self):
        self.deprecation_headers = ()
        path, _ = self.query()
        length = int(self.headers.get('Content-Length') or 0)

        # Ahead of the JSON parse, not after it: the manager's verbs are its own
        # to validate, and a body decoded and re-encoded here is a body this
        # server has had an opinion about.
        if path.startswith(MANAGER_MOUNT):
            return proxy_to_manager(
                self, path, urllib.parse.urlparse(self.path).query,
                body=self.rfile.read(length) if length else b'')
        if path.startswith(DISCOVERY_MOUNT):
            return proxy_to_discovery(
                self, path, urllib.parse.urlparse(self.path).query,
                body=self.rfile.read(length) if length else b'')

        try:
            payload = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            return self.send_json({'error': 'invalid JSON body'}, 400)

        route = POST.find(path)
        if route is not None:
            return route(self, path, payload)

        return self.send_error(404, 'No such endpoint')

    def do_DELETE(self):
        """Removal, and only the Network display asks for it (routes_network).

        Everything else says 404 rather than becoming a second place where the
        server's URL space is defined."""
        self.deprecation_headers = ()
        path, _ = self.query()
        route = DELETE.find(path)
        if route is None:
            return self.send_error(404, 'No such endpoint')
        return route(self, path)


# --------------------------------------------------------------------------
# Static snapshots
# --------------------------------------------------------------------------

SNAPSHOTS = {
    'system/displays.json': lambda: {'displays': list_displays()},
    'system/os.modules.json': os_modules,
    'system/sound.modules.json': sound_modules,
    'system/project-apps.json': project_apps,
    'system/pi.node.json': pi_node,
}


def write_snapshots():
    """Freeze the three discovery answers to disk.

    index.html falls back to these when there is no server — which is how the OS
    is served from apk.audio, where nothing walks folders at request time. They
    are a build output, so they go stale the moment a display folder is added;
    the `snapshot` build task is what refreshes them, and Publication should run
    it before a deploy.
    """
    written = []
    for rel, builder in SNAPSHOTS.items():
        path = os.path.join(OS_ROOT, *rel.split('/'))
        # `ensure_ascii=False` is load-bearing, not cosmetic. Without it this
        # writer emits `\ud83e\uddf0` where .apk.scripts/build_os_manifests.py --
        # which writes the SAME three files from the same builders -- emits 🧰.
        # Two writers, one file, different bytes, and whichever ran last won: 133
        # changed lines in displays.json and 165 in project-apps.json with nothing
        # in them actually different. See PLAN-06.05.
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(builder(), fh, indent=2, ensure_ascii=False)
            fh.write('\n')
        announce_write(path, 'write_snapshots')
        written.append((rel, os.path.getsize(path)))
    return written


# --------------------------------------------------------------------------
# TLS — a secure context, because the browser withholds too much without one
# --------------------------------------------------------------------------
#
# PLAN-21.02. Not about eavesdropping on a LAN. Browsers gate whole capabilities
# on `window.isSecureContext`, and APK:OS needs several of them:
#
#   crypto.subtle   the obs-websocket auth challenge is sha256, so a deck that
#                   somebody put a password on is UNREACHABLE over plain http
#                   from anywhere but localhost -- and a bench deck is by
#                   definition not localhost
#   getUserMedia    the Multiviewer's whole reason to exist
#   MediaRecorder   and KAY's microphone behind it
#
# `localhost` is exempt from the rule, which is exactly the case that is not a
# bench -- so serving from the shop machine hides the problem, and every machine
# that is not this one gets a degraded shell.
#
# The certificate is not generated here. `.apk.scripts/make_bench_cert.py` makes a
# local CA and a server certificate for the addresses this machine answers on;
# this only loads them. A missing or broken pair is a WARNING and a fall back to
# http, never a refusal to boot: a bench that will not start because a certificate
# expired is worse than a bench without crypto.subtle.

TLS_DIRECTORY = os.path.join(OS_ROOT, 'system', 'tls')
TLS_CERT = os.path.join(TLS_DIRECTORY, 'apkos.crt')
TLS_KEY = os.path.join(TLS_DIRECTORY, 'apkos.key')


def probe_apk_os(host, port, scheme, timeout=1.5):
    """Ask whoever holds the port whether they are an APK:OS.

    Returns the incumbent's `/api/health` payload, or None -- for a refused
    connection, a timeout, a non-APK:OS answering, or anything unparseable.
    Never raises: this runs on the failure path of a bind, and a launcher that
    dies while explaining why it could not launch has explained nothing.

    THE PART THAT IS NOT A COPY OF `manager/serve.py`: this server is normally
    HTTPS, so the probe has to speak TLS, and the certificate is a bench cert
    made by `make_bench_cert.py` -- self-signed, and not in any trust store.
    Verification is therefore off, and that is safe HERE for reasons that do not
    generalise: the request goes to a port on this machine, it sends nothing but
    a path, and the only thing the answer decides is this process's own exit
    code. An attacker positioned to forge it already holds the loopback. Do not
    copy this ssl context to a call that carries data or trusts a reply.
    """
    host = '127.0.0.1' if host in ('0.0.0.0', '::', '') else host
    context = None
    if scheme == 'https':
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(f'{scheme}://{host}:{port}/api/health',
                                    timeout=timeout, context=context) as answer:
            payload = json.loads(answer.read(65536).decode('utf-8', 'replace'))
    except Exception:
        return None
    return payload if isinstance(payload, dict) and payload.get('component') == 'APK:OS' else None


def defer_to_incumbent(host, port, scheme, url, open_browser, err):
    """The port was taken. Decide whether that satisfied the request.

    A TAKEN PORT IS NOT AUTOMATICALLY A FAULT. This server runs as a container
    and as a bench process both, so the port is frequently already held BY THE
    THING THE PERSON WANTED -- and somebody typing `server.py` is asking to use
    APK:OS, not to own a socket. Returns 0 when an APK:OS already answers there
    and 1 when something else holds the port, which is the only case that is a
    fault.

    The probe is tried on the scheme this launch would have served and then on
    the other one, because a running APK:OS with no certificate is plain http
    while the launch that collided with it may have found one. Getting that
    wrong would report a live incumbent as an impostor.
    """
    schemes = (scheme, 'http' if scheme == 'https' else 'https')
    health, served = None, scheme
    for candidate in schemes:
        health = probe_apk_os(host, port, candidate)
        if health:
            served = candidate
            break
    if health is None:
        print(f'⛔ Port {port} on {host} is held by something that is not an APK:OS.')
        print(f'   {err}')
        print(f'   Serve elsewhere:  --port {port + 1}')
        return 1

    root = health.get('repository_root') or '?'
    # The incumbent's OWN url, which is not this launch's when the probe fell
    # through to the other scheme: printing `https://` for a server answering
    # plain http hands the person a TLS error instead of a working address.
    if served != scheme:
        url = f'{served}://{host}:{port}/'
    print(f'🖥️  An APK:OS is already serving — {url}')
    print(f'   Its repository root is {root}.')
    if open_browser:
        # `--no-browser` is honoured on THIS path too. Opening a tab at a URL
        # somebody else is serving is correct; opening one when they asked for
        # no browser is not.
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        print(f'   Raised in a browser. --port {port + 1} runs a second one.')
    else:
        print(f'   Nothing to do. Drop --no-browser to raise it, or --port '
              f'{port + 1} to run a second one.')
    return 0


def tls_context(cert, key):
    """An SSLContext for this pair, or None with a reason printed.

    Returns None rather than raising on every failure mode that is a
    configuration problem — no files, unreadable files, a key that does not
    match its certificate — because the caller's answer to all of them is the
    same: say so loudly and serve http.
    """
    if not os.path.exists(cert) or not os.path.exists(key):
        return None
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=cert, keyfile=key)
        return context
    except (ssl.SSLError, OSError, ValueError) as exc:
        print(f'    TLS         : ✗ {cert} did not load — {exc}')
        print('                  serving http; run .apk.scripts/make_bench_cert.py')
        return None


def main():
    parser = argparse.ArgumentParser(description='APK:OS — server front end & automatic builder')
    parser.add_argument('--port', '-p', type=int, default=DEFAULT_PORT)
    parser.add_argument('--host', default='127.0.0.1',
                        help='Bind address. Defaults to loopback because the '
                             'builder endpoint runs build commands.')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--cert', default=TLS_CERT,
                        help='TLS certificate. Serving over https is what gives '
                             'the shell a secure context, without which a browser '
                             'withholds crypto.subtle, getUserMedia and '
                             'MediaRecorder at any address but localhost.')
    parser.add_argument('--key', default=TLS_KEY,
                        help='TLS private key for --cert.')
    parser.add_argument('--no-tls', action='store_true',
                        help='Serve plain http even if a certificate is present.')
    parser.add_argument('--snapshot', action='store_true',
                        help='Write the static snapshots under system/ and exit.')
    parser.add_argument('--no-sweep', action='store_true',
                        default=env_switched_off('APKOS_NO_SWEEP'),
                        help='Do not run the discovery sweep (or APKOS_NO_SWEEP=1).'
                             ' The capture point '
                             'panels then say whatever they said when they were '
                             'last built, and nothing pings anything.')
    parser.add_argument('--no-captures', action='store_true',
                        default=env_switched_off('APKOS_NO_CAPTURES'),
                        help='Do not start the capture helpers (or APKOS_NO_CAPTURES=1): the tone '
                             'stepper and red flags. Recording itself is the CAPTURE.Recorder agent '
                             '(ROAD-3532); /api/captures reads its file either way.')
    parser.add_argument('--no-chime', action='store_true',
                        default=env_switched_off('APKOS_NO_CHIME'),
                        help='Do not strike the hour on the instruments (or APKOS_NO_CHIME=1).'
                             ' The '
                             'bench then makes no sound of its own; /api/chime '
                             'still strikes one on request.')
    args = parser.parse_args()

    if args.snapshot:
        print('📸 Writing APK:OS static snapshots')
        for rel, size in write_snapshots():
            print(f'    {rel:30} {size:>9,} bytes')
        return

    displays = list_displays()
    print('🖥️  APK:OS')
    print(f'    OS root     : {OS_ROOT}')
    print(f'    Repo root   : {REPO_ROOT}')
    print(f'    Engine      : {ENGINE_ROOT}'
          f'{"" if os.path.isdir(ENGINE_ROOT) else "   (missing)"}')
    print(f'    Displays    : {len(displays)} '
          f'({sum(d["frames"] for d in displays)} frames)')
    print(f'    Build tasks : {len(load_tasks())}')
    context = None if args.no_tls else tls_context(args.cert, args.key)
    scheme = 'https' if context else 'http'
    url = f'{scheme}://{args.host}:{args.port}/'
    print(f'    Serving     : {url}')
    if context:
        print(f'    TLS         : {args.cert}')
    elif args.no_tls:
        print('    TLS         : off (--no-tls) — crypto.subtle, getUserMedia and '
              'MediaRecorder')
        print('                  are withheld at any address but localhost')
    elif not os.path.exists(args.cert):
        # Said every boot, on purpose. This is the single reason a
        # password-protected deck cannot be reached from a bench, and it is
        # invisible from the machine that is serving it.
        print('    TLS         : no certificate — serving plain http')
        print('                  crypto.subtle, getUserMedia and MediaRecorder are '
              'withheld')
        print('                  at any address but localhost, so a password-protected')
        print('                  OBS deck cannot be reached from a bench. Fix with:')
        print('                      python3 ".apk.scripts/make_bench_cert.py"')

    if device_panels is not None:
        device_panels.PANELS.start()
        print(f'    Consoles    : presented by the devices at {device_panels.PANELS_ROOT}/+, '
              f'mirrored to {device_panels.PANELS.directory}')

    if discovery_sweep and not args.no_sweep:
        state = discovery_sweep.start()
        print(f'    Sweep       : every {state["interval_s"]}s, '
              f'watching the discovery tree every {state["watch_interval_s"]}s')
    else:
        print('    Sweep       : off — capture points will not be refreshed or checked')

    if capture_store:
        # Recording is the CAPTURE.Recorder agent's (ROAD-3532): this server only reads its file.
        state = capture_store.STORE.status()
        print(f'    Captures    : read from {capture_store.STORE.database} — recorder '
              f'{"running" if state.get("running") else "not running"} ({state.get("note", "")})')
    else:
        print('    Captures    : off — the recordings cannot be read')

    if routes_stepper.tone_stepper is not None and capture_store and not args.no_captures:
        print(f'    Stepper     : {routes_stepper.tone_stepper.start()}')

    print(f'    Reports     : {report.start()["note"]}')

    if routes_red_flags.red_flags is not None and not args.no_captures:
        state = routes_red_flags.red_flags.start()
        print(f'    Red flags   : {state["note"]} -> {state["database"]} ({state["open"]} open)')

    try:
        import power_bench
        state = power_bench.start()
        print(f'    Power bench : {state["note"]} ({state["power"]} supplies, {state["load"]} loads so far)')
    except Exception as err:                        # noqa: BLE001 — a missing table is not a dead server
        print(f'    Power bench : off — {err}')

    # The Tests pages ask their units only while open (ROAD-3674/3676), through the gate.
    if capture_store and not args.no_captures:
        try:
            import bench_asker
            state = bench_asker.start()
            print(f'    Bench asker : {state["note"]}')
        except Exception as err:                    # noqa: BLE001
            print(f'    Bench asker : off — {err}')

    if hour_chime and not args.no_chime:
        roll = hour_chime.roster()
        state = hour_chime.start()
        print(f'    Hour chime  : {len(roll["struck"])} instruments, '
              f'{state.get("next_strikes", "?")} strikes at the top of the hour'
              + (f' (quiet {hour_chime.QUIET_HOURS})' if hour_chime.QUIET_HOURS else ''))
        if roll['silent']:
            # Said out loud at boot, on purpose: a console with a BEEP button
            # that cannot beep is indistinguishable from one that can until
            # somebody presses it and hears nothing.
            print(f'                  {len(roll["silent"])} console(s) declare a '
                  f'beeper nothing can trigger — GET /api/chime')
    else:
        print('    Hour chime  : off — the bench will not strike the hour')

    try:
        httpd = ThreadingHTTPServer((args.host, args.port), ApkOsHandler)
    except OSError as err:
        # ONLY EADDRINUSE. Every other OSError still raises -- a permission
        # denied on a privileged port is a fault and must not be answered with
        # a friendly note about an incumbent that is not there.
        if err.errno != errno.EADDRINUSE:
            raise
        return defer_to_incumbent(args.host, args.port, scheme, url,
                                  not args.no_browser, err)
    if context:
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\n👋 APK:OS stopped.')
    return 0


if __name__ == '__main__':
    # `main()` returns a code now: 0 when this process served or deferred to an
    # APK:OS that was already serving, 1 when the port is held by something else.
    sys.exit(main())
