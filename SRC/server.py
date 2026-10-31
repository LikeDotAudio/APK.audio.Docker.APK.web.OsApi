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
import base64
import binascii
import configparser
import errno
import hashlib
import io
import json
import math
import mimetypes
import os
import struct
import posixpath
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# THIS FILE IS NOT IN APK:OS ANY MORE. The pod-repo split put the Python in
# `PODS/POD.THIN/WEB.OsApi/SRC/` and the trees it serves in `PODS/POD.THIN/OS`
# and `PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd`, so `dirname(__file__)` is where the
# helpers are imported from and nothing else. `os_roots` resolves the rest once,
# for a checkout and for the image alike (APKOS_PORTAL_ROOT / APKOS_REPO_ROOT
# override it), and every helper module reads the same answer.
CODE_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, CODE_ROOT)
import os_roots                                   # noqa: E402 — needs CODE_ROOT on the path

# Two roots, and they are not interchangeable.
#
# PORTAL_ROOT is the folder APK:OS, APK:FrontEnd and APK:Softapps sit under as
# siblings: web-static's SRC/ in a checkout, the three trees the image copies in,
# and what this server hands to a browser. The instrument library is NOT one of
# them -- it is `APK:PODS/POD:APK/APK:data:INSTRUMENTS/SRC`, its own stack.
# KOMAND_LIBRARY is the only thing here that wants it.
#
# REPO_ROOT is the checkout. `/repo/` in MOUNTS, `/api/fs?root=repo`, the job
# runner's `cwd`, git_head() and project_apps() all mean the repository; handed
# PORTAL_ROOT they would silently answer about a three-folder subtree instead.
#
# Use PORTAL_ROOT when the thing is served to the browser, REPO_ROOT when it is
# the checkout.
PORTAL_ROOT = os_roots.PORTAL_ROOT
OS_ROOT = os_roots.OS_ROOT

# Found, not counted -- see os_roots. Inside the image there is no checkout, and
# walking up from /srv would hand `/repo/`, `/api/fs?root=repo` and
# project_apps() the host filesystem. Falling back to the portal is the truthful
# answer in a container, where the portal is everything this server can see.
REPO_ROOT = os_roots.REPOSITORY_ROOT

# HOST TASKS, SWITCHABLE OFF BY THE ENVIRONMENT. The ICMP echo, `ip neigh`, the
# netgear-cli READS and `timedatectl` are no longer here: PLUGIN.PING,
# netgear-agent and PLUGIN.MACHINE (its `detail.clock`, on every node role) do
# that work from their own containers and this process reads their documents
# off the bus (bus_readings.py, PLAN-3316.01 step 6.5; the clock by the owner's
# pick of 2026-10-30, LOOSE-web-osapi-server). What still reaches past HTTP is
# there BY DESIGN, settled by the owner — not debt waiting for a bus path:
#   APKOS_NO_SWEEP=1        the sweep loop — it rebuilds capture-point panels with
#                           .apk.scripts builders, which run where a checkout is
#   APKOS_NO_NETGEAR=1      the one switch WRITE (`netgear-cli set`) and its
#                           `ip -j addr` preflight: a human confirms it in the
#                           shell and it is logged, host-side on purpose (the
#                           plugin API stays read-only); reads keep working off
#                           the bus
#   APKOS_NO_CHIME=1        the hour chime
# In the WebPortal's `os-api` container all three are set, rather than letting
# them answer confidently about the wrong machine.
def env_switched_off(name):
    """True when `name` is set to anything but an empty/0/false/no value."""
    return os.environ.get(name, '').strip().lower() not in ('', '0', 'false', 'no', 'off')


# The discovery sweep: the loop that keeps capture points current and re-checks
# every discovered box. Imported from CODE_ROOT (on sys.path above) so it
# resolves whichever directory the server was launched from, and never fatal --
# without it the OS still serves displays, it just cannot say when a row was
# last verified.
try:
    import discovery_sweep
except Exception as _sweep_error:                 # noqa: BLE001 — reported, never fatal
    discovery_sweep = None
    print(f'⚠️  [SWEEP] not available: {_sweep_error}')

# The hour chime: the loop that strikes the hour on the instruments themselves.
# Imported by path and never fatal, exactly as the sweep is -- without it the OS
# still serves every display, the bench is simply quiet on the hour.
try:
    import hour_chime
except Exception as _chime_error:                 # noqa: BLE001 — reported, never fatal
    hour_chime = None
    print(f'⚠️  [CHIME] not available: {_chime_error}')

# Groups of devices: which consoles are one instrument, and which instruments
# are driven together. Imported the same way and never fatal -- without it the
# Device Groups display says so with a 501 and every other display is unaffected.
try:
    import device_groups
except Exception as _groups_error:                # noqa: BLE001 — reported, never fatal
    device_groups = None
    print(f'⚠️  [GROUPS] not available: {_groups_error}')

# The Network display's back half — the switch inventory, and the switch reads
# netgear-agent publishes on the bus. Imported the same way and for the same
# reason: without it the OS still serves every other display, and the one window
# that needs it says so with a 501 rather than the server failing to start.
# APKOS_NO_NETGEAR no longer removes the module: reads come off the bus in any
# process, and the flag now switches off only the one write that still runs
# `netgear-cli` on the host (netgear_switches.WRITES_ENABLED).
try:
    import netgear_switches
    if not netgear_switches.WRITES_ENABLED:
        print('    [NETGEAR] writes off (APKOS_NO_NETGEAR) — reads come off the bus')
except Exception as _netgear_error:               # noqa: BLE001 — reported, never fatal
    netgear_switches = None
    print(f'⚠️  [NETGEAR] not available: {_netgear_error}')

# What is probably on the far end of each interface, before anything is asked.
# Vendor-neutral and the reason the Network display is never empty: the switch
# inventory can be unreachable, the agents can all be down, and this still
# answers with the host's own ports and what each of them is a candidate for.
try:
    import network_candidates
except Exception as _candidates_error:            # noqa: BLE001 — reported, never fatal
    network_candidates = None
    print(f'⚠️  [CANDIDATES] not available: {_candidates_error}')
# Device folder names, resolved into maker · kind · address for the tab strip.
# Imported the same way and for the same reason: without it every device tab
# reads its folder name, which is what it read before -- a degraded display,
# never a dead one.
try:
    import device_names
except Exception as _names_error:                 # noqa: BLE001 — reported, never fatal
    device_names = None
    print(f'⚠️  [NAMES] not available: {_names_error}')
# Device consoles as the devices present them on the bus, mirrored to a folder
# so the readers below that walk a console tree still have one to walk.
try:
    import device_panels
except Exception as _panels_error:                # noqa: BLE001 — reported, never fatal
    device_panels = None
    print(f'⚠️  [PANELS] not available: {_panels_error}')
# One discovered box's status, a bare GUI for it, and a way to send it one
# command -- the second and third of its three links (the spec is the first).
try:
    import instrument_page
except Exception as _inst_page_error:             # noqa: BLE001 — reported, never fatal
    instrument_page = None
    print(f'⚠️  [INSTRUMENT PAGE] not available: {_inst_page_error}')
# The confirmed write path to a machine (PLAN-3394.01): TRUNK-CASTER declares,
# the shell confirms, this logs and publishes as apkaudio-operator.
try:
    import machine_command
except Exception as _machine_error:                # noqa: BLE001 — reported, never fatal
    machine_command = None
    print(f'⚠️  [MACHINE COMMAND] not available: {_machine_error}')
# The widget engine tree, resolved to the first candidate that exists so a
# checkout of any layout serves /engine/* instead of 503-ing every frame.
# `APK:FrontEnd` under the portal is where it lives; the three below are earlier
# layouts. If every candidate goes stale, ENGINE_ROOT points at nothing and every
# frames display answers "Widget engine not available" -- so verify a path exists
# before adding or removing one here.
# The second candidate is the pod-root checkout: PORTAL_ROOT is PODS/POD.THIN
# there, and the engine is WEB.Frontend-Assets's SRC/FrontEnd (PLAN-3328.01).
# Without it a checkout fell through to a PORTAL_ROOT/APK:FrontEnd that does not
# exist, and the builder wrote an empty engine list. The image still resolves on
# the first candidate, its /srv/portal/APK:FrontEnd symlink.
ENGINE_ROOT = next(
    (c for c in (os.path.join(PORTAL_ROOT, 'APK:FrontEnd'),
                 os.path.join(PORTAL_ROOT, 'WEB.Frontend-Assets', 'SRC', 'FrontEnd'),
                 os.path.join(PORTAL_ROOT, 'FrontEnd'),
                 os.path.join(REPO_ROOT, 'FrontEnd'),
                 os.path.join(PORTAL_ROOT, 'APK:Softapps', 'APK.audio', 'FrontEnd'),
                 os.path.join(REPO_ROOT, 'apps', 'APK.audio', 'FrontEnd'))
     if os.path.isdir(c)),
    os.path.join(PORTAL_ROOT, 'APK:FrontEnd'))
TASKS_FILE = os.path.join(OS_ROOT, 'system', 'builder.tasks.json')
GCODE_FILE = os.path.join(OS_ROOT, 'system', 'apk.gcode.json')
PROGRAMS_FILE = os.path.join(OS_ROOT, 'system', 'bench.programs.json')
DOCUMENTS_FILE = os.path.join(OS_ROOT, 'system', 'documents.json')
PIPELINE_FILE = os.path.join(OS_ROOT, 'system', 'pipeline.json')
LEDGER_FILE = os.path.join(OS_ROOT, 'system', 'documents.ledger.json')
ARTIFACTS_DIR = os.path.join(OS_ROOT, 'Artifacts')

DEFAULT_PORT = 8080

# The marker the orchestrator drops in a tree it generated. `prune` already
# trusts it, so list_displays() keys on it too rather than keeping a second copy
# of the generated-tree list (PLAN-60.06).
STAMP = '.generated-by-apkaudio'

# Folders inside APK:OS that are plumbing, not displays. `vendor` is third-party
# JavaScript the shell loads (mqtt.min.js); enumerated as a display it has no
# manifest, so it invents a `Displays` group -- a tier-1 header tab standing for
# one minified library. Nothing may be added here to hide a real display: a
# folder that renders belongs in the registry with a manifest.
NON_DISPLAY_DIRS = {'system', 'vendor', 'node_modules', '__pycache__', '.git'}

# Fallback identity for a display folder with no manifest, keyed off its name.
# No two displays may wear the same glyph -- check_display_registry.py holds
# collisions at zero and these fallbacks count toward it, so a default that
# duplicates a manifest's icon reads as a bug in whichever display it collides
# with.
DEFAULT_ICONS = {
    'artifacts': '📦', 'databus': '🚌', 'data bus': '🚌',
    'executed tasks': '✅', 'folder navigator': '🗂️', 'footer': '🔻',
    'header': '🔺', 'intake': '📥', 'launch pad': '🚀', 'missions': '🎯',
    'planning': '🗓️', 'publication': '📡', 'testing and service cycle': '🔁',
    'timeline': '📈',
}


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


# ---------------------------------------------------------------- the clock
#
# What the time is according to this machine, at the finest resolution Python
# will give up.
#
# A browser cannot ask NRC directly -- the official time servers speak NTP and a
# page cannot open a UDP socket. So NRC disciplines this machine (chrony, ntpd,
# or a PHC locked to a grandmaster) and this machine answers the browser, which
# makes the server the shell's clock of record.
#
# Three timestamps rather than one, because a single number cannot be corrected
# for the trip it took to arrive. The browser notes when it asked and when the
# answer landed; `received` and `replied` are those same two moments measured
# here. The four together give the offset and the round-trip delay the way NTP
# has since 1985. `replied` is taken as late as it can be -- after the status is
# read, immediately before the dictionary is returned -- so the cost of reading
# the status falls inside the measured window rather than hiding in it.
#
# `sync` comes off the bus: PLUGIN.MACHINE runs on every node role and restates,
# retained, a `clock` block in its `detail` -- the kernel's own adjtimex answer
# (which is the host's even from inside a container), the running NTP/PTP
# daemon and the time zone. This process reads its OWN kernel's boot_id and
# takes the block with the same one: one kernel is one clock, so the match is
# exact in a bridge-networked container that cannot know the host's name. No
# fresh block (no PLUGIN.MACHINE, no broker, or older than CLOCK_FRESH_S) is
# unknown -- reporting an unknown discipline as "synchronised" would defeat the
# panel that reads this, whose job is to say how far the number can be trusted.
#
# No subprocess, no timedatectl: this is answered inside the window the browser
# is measuring its round-trip delay with, and a dictionary lookup costs nothing
# that window would mistake for network delay.
try:
    import bus_readings
except Exception as _readings_error:              # noqa: BLE001 — reported, never fatal
    bus_readings = None
    print(f'⚠️  [CLOCK] bus readings not available: {_readings_error}')


def kernel_boot_id():
    """This kernel's boot id — the same in every container on it."""
    try:
        with open('/proc/sys/kernel/random/boot_id', 'r', encoding='ascii') as handle:
            return handle.read().strip() or None
    except OSError:
        return None


BOOT_ID = kernel_boot_id()


def clock_discipline():
    """Whether this machine's own clock is being steered, and by what —
    as PLUGIN.MACHINE said it on the bus for this kernel."""
    report = {'synchronised': None, 'source': None, 'ntp_service': None,
              'said_by': None, 'age_s': None}
    if bus_readings is None:
        return report
    clock, host, age = bus_readings.READINGS.machine_clock(BOOT_ID)
    if clock is None:
        return report
    report.update(
        synchronised=clock.get('synchronised'),
        source=clock.get('timezone'),
        ntp_service=clock.get('ntp_service'),
        disciplined_by=clock.get('disciplined_by'),
        maxerror_us=(clock.get('kernel') or {}).get('maxerror_us'),
        said_by=f'PLUGIN.MACHINE {host}',
        age_s=round(age, 1),
    )
    return report


# -- What this process is, and what it was started from ---------------------
#
# Python does not reload a module because git moved, so what a server answers is
# fixed at the moment it started. This checkout is shared by many sessions, which
# makes "just restart it" something no single session may do unilaterally, and a
# stale server is otherwise indistinguishable from a current one from the
# outside. These values make that staleness visible instead.
#
# Captured at import, which is process start. STARTED_HEAD is deliberately
# frozen: comparing it against the working tree's HEAD later is the whole
# measurement, and re-reading it per request would make every server report
# itself eternally current (PLAN-156.01).
SERVER_STARTED_NS = time.time_ns()


def git_head(repo_root):
    """The commit a checkout is on, read out of `.git` rather than shelled out.

    No subprocess: this is answered inside `/api/time`, which is the route the
    browser measures its own round-trip delay with. A subprocess there (the
    `timedatectl` clock_discipline used to run, before it read PLUGIN.MACHINE
    off the bus) does not merely cost time but LIES about the network by the
    amount it took -- and `git rev-parse` is the
    same shape of mistake. Reading two small files is not.

    Returns the 40-character sha, or None when this is not a checkout at all
    (a deployed copy, a tarball) -- which is a legitimate answer and not an
    error, so the caller reports 'unknown' rather than treating it as stale.
    """
    git_dir = os.path.join(repo_root, '.git')
    try:
        # A worktree or submodule has `.git` as a FILE naming the real dir.
        if os.path.isfile(git_dir):
            with open(git_dir, 'r', encoding='utf-8') as handle:
                pointer = handle.read().strip()
            if not pointer.startswith('gitdir:'):
                return None
            git_dir = os.path.abspath(
                os.path.join(repo_root, pointer.split(':', 1)[1].strip()))

        with open(os.path.join(git_dir, 'HEAD'), 'r', encoding='utf-8') as handle:
            head = handle.read().strip()

        # Detached HEAD is the sha itself.
        if not head.startswith('ref:'):
            return head or None

        ref = head.split(':', 1)[1].strip()
        loose = os.path.join(git_dir, *ref.split('/'))
        if os.path.exists(loose):
            with open(loose, 'r', encoding='utf-8') as handle:
                return handle.read().strip() or None

        # A ref that has been packed has no loose file. This is the ordinary
        # state of a freshly cloned checkout, not an edge case.
        packed = os.path.join(git_dir, 'packed-refs')
        if os.path.exists(packed):
            with open(packed, 'r', encoding='utf-8') as handle:
                for line in handle:
                    if line.startswith('#') or not line.strip():
                        continue
                    sha, _, name = line.strip().partition(' ')
                    if name == ref:
                        return sha
    except (OSError, ValueError, IndexError):
        return None
    return None


STARTED_HEAD = git_head(REPO_ROOT)

# The tree's HEAD moves while this process runs, so it is re-read -- but cached,
# for the same reason clock_discipline is: this is answered inside the window the
# browser is timing.
HEAD_TTL = 5.0
_HEAD_NOW = {'at': 0.0, 'sha': None}


def current_head():
    now = time.monotonic()
    if now - _HEAD_NOW['at'] < HEAD_TTL:
        return _HEAD_NOW['sha']
    sha = git_head(REPO_ROOT)
    _HEAD_NOW.update(at=now, sha=sha)
    return sha


def server_provenance():
    """Who this process is: when it started, and what it was started from.

    `stale` is None rather than False when either sha is unknown. A deployed
    copy with no `.git` cannot prove it is current, and saying False there
    would be a claim this function has no evidence for -- which is the exact
    class of failure it exists to end.
    """
    started = STARTED_HEAD
    now = current_head()
    stale = None if (started is None or now is None) else (started != now)
    return {
        'started_ms': SERVER_STARTED_NS / 1e6,
        'started_ns': SERVER_STARTED_NS,
        'uptime_s': (time.time_ns() - SERVER_STARTED_NS) / 1e9,
        'pid': os.getpid(),
        'started_head': started,
        'head': now,
        'stale': stale,
    }


def server_time():
    received = time.time_ns()
    discipline = clock_discipline()

    return {
        # Milliseconds, because that is what Date takes, and nanoseconds beside
        # it, because a PHC-disciplined host can honestly offer better and
        # rounding it away here would throw that away for everyone downstream.
        'received_ms': received / 1e6,
        'received_ns': received,
        'replied_ms': time.time_ns() / 1e6,
        'resolution_ns': time.get_clock_info('time').resolution * 1e9,
        'sync': discipline,
        # Rides the route every shell already calls on load, rather than a new
        # one nothing would ask for. See SERVER_STARTED_NS above.
        'server': server_provenance(),
    }


# `app` IS RELATIVE TO THE PORTAL, NOT TO THE REPOSITORY ROOT -- the two roots
# above, and the one place below that block that did not follow it.
#
# This built `/repo/<app>`, and `/repo/` is REPO_ROOT, the checkout.
# `APK:Softapps` sits under PORTAL_ROOT. So all thirteen `web` displays served a
# `url` that answered 404 while the page itself answered 200 one prefix away.
# Nothing broke on screen, because the shell stopped reading the field and
# builds its own `../<app>` (Apps/Web/mount-web-app) -- which is precisely why
# it survived the reorg unseen, and why it cost a later window census an hour
# reporting thirteen present applications as missing from the repository.
#
# The URL is the one the request end already resolves: `/APK:Softapps/...` at
# the web root, which REPO_URL_PREFIXES answers PORTAL FIRST and the repository
# second. Building the same form here means one rule decides, at both ends.
#
# An `app` may name a view inside the application, not just the file:
#
#     "app": "APK:Softapps/SCAN/Web_Front/dist/index.html?solo=1#/cloud"
#
# Everything from the first `?` or `#` is the application's own address for one
# of its screens, so it is left alone; quoting it would turn `#` into %23 and
# ask for a file whose name contains a hash. Only the path is quoted.
def app_url(app):
    if not app:
        return ''
    cut = min([i for i in (app.find('?'), app.find('#')) if i != -1] or [len(app)])
    return '/' + urllib.parse.quote(app[:cut], safe='/') + app[cut:]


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
        displays.append({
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
            'topic': manifest.get('topic') or f'APK.audio/Gui/Display/{slug(name)}',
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
        })
    return displays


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


# --------------------------------------------------------------------------
# Widget engine manifest — the ordered script list the engine loads
# --------------------------------------------------------------------------

SCRIPT_RE = re.compile(
    r'<script\b([^>]*?)\bsrc\s*=\s*"(?P<src>[^"]+)"([^>]*)>', re.IGNORECASE)


# A `src` splits at the first `?`: the path is what normalises, the query is
# what must survive it. `?v=1` is a cache-buster and dropping it would hand the
# reader a URL for the same file with the shell's caching turned back on.
def _script_path(source):
    return source.split('?', 1)[0]


def _script_query(source):
    return '?' + source.split('?', 1)[1] if '?' in source else ''


def engine_scripts(html=None):
    """Ordered script manifest scraped from APK.audio's index.html.

    Keeping the manifest derived (not copied) means the engine can gain a widget
    without APK:OS being edited — the shell asks the server what to load.

    `html`, when given, is scraped instead of the file on disk. Reading disk is
    right for the live API and for this default — a developer running the
    server wants the engine it is actually serving — but wrong for
    build_os_manifests.py, whose two callers write COMMITTED files: reading
    disk there means a peer's mid-edit index.html becomes a committed fact the
    next time anybody's commit_paths.sh names them. That caller passes the
    copy at HEAD instead. PLAN-956.01.
    """
    if html is None:
        index = os.path.join(ENGINE_ROOT, 'index.html')
        if not os.path.isfile(index):
            return []
        with open(index, 'r', encoding='utf-8') as fh:
            html = fh.read()
    scripts = []
    for match in SCRIPT_RE.finditer(html):
        attributes = (match.group(1) or '') + (match.group(3) or '')
        source = match.group('src')
        if source.startswith(('http://', 'https://', '//')):
            continue
        scripts.append({
            # `src` is passed through unchanged. The frame host is served from
            # INSIDE /engine/ precisely so these relative URLs -- and the
            # relative fetches the scripts make for their own assets (panel WASM,
            # splash images) -- resolve the way they do in APK.audio.
            'src': source,
            # The same script, addressed absolutely. Normalised rather than
            # concatenated because a `src` is allowed to climb OUT of the engine
            # folder -- the heartbeat panel loads the kit's own pattern from
            # `../APK:OS/Midi/…` so that the arrangement it draws is the one the
            # shell books, and a naive prefix turned that into the
            # `/engine/APK:OS/…` of no file on this server. Nothing reads this
            # field today; a manifest that publishes a URL nobody can fetch is
            # how it stops being true for the reader that arrives next.
            'url': posixpath.normpath(posixpath.join('/engine/', _script_path(source)))
                   + _script_query(source),
            'babel': 'text/babel' in attributes,
            'module': 'type="module"' in attributes,
        })
    return scripts


# --------------------------------------------------------------------------
# Komand skills — instrument vocabularies, regrouped the way an operator asks
#
# A `.komand` file is one instrument model's whole vocabulary filed under four
# verbs: set, rig, nab, do. That is the right shape for a daemon looking a
# command up by name and the wrong shape for a person, who thinks "spectrum,
# frequency" rather than "the set bucket of the N9340B".
#
# So a SKILL is a family plus a subsystem -- `Spectrum · Frequency`, `DMM ·
# Measure` -- which is the unit KAY listens for and the unit the send form is
# browsed by. The grouping is read from each vocabulary's own `subsystem` field
# rather than invented here, so a command filed into a new subsystem produces a
# new skill with nothing to edit.
# --------------------------------------------------------------------------

KOMAND_VERBS = ('set', 'rig', 'nab', 'do')
def _komand_library():
    """The instrument library, wherever this process is running.

    A checkout has it at `APK:PODS/POD:APK/APK:data:INSTRUMENTS/SRC`, its own
    stack since the pod-repo split; an image has no checkout, and REPO_ROOT falls
    back to PORTAL_ROOT there, so one literal is right in exactly one of the two.
    Resolved rather than written -- by os_roots.komand_library(), which hour_chime
    reads too -- for the reason `library_root()` in the orchestrator is: a wrong
    path here is not an error anyone sees, it is a K menu with no vocabularies.
    """
    return os_roots.komand_library()


KOMAND_LIBRARY = _komand_library()


def komand_phrase(name):
    """`Set_Frequency_Center` -> `set frequency center`, which is what KAY hears.

    The command names ARE English with the spaces taken out, so the spoken form
    is derivable rather than a second table to keep in step with the first. A
    table would drift the moment somebody authored a command without updating
    it, and a skill that silently cannot hear one of its own commands is worse
    than one that mishears it.
    """
    return ' '.join(name.replace('_', ' ').split()).lower()


# A SCPI keyword writes its short form in capitals and the rest in lower case:
# `CALCulate` abbreviates to `CALC`, `BWIDth` to `BWID`. The vocabularies use
# both spellings for one subsystem, so this lifts the short form out of the word
# to fold them into a single group.
#
# Three letters is the floor because that is the shortest SCPI mnemonic. Without
# it `Trace` folds to `T` and `Frequency` to `F` -- title case is not an
# abbreviation, just a capitalised word.
SCPI_SHORT_RE = re.compile(r'^([A-Z]{3,})[a-z]+$')


def subsystem_key(name):
    match = SCPI_SHORT_RE.match(name)
    return (match.group(1) if match else name).upper()


def komand_skills():
    """Walk the vocabularies and group every command into its skill.

    A SKILL is a FAMILY — Spectrum, DMM, Generator. That is the unit an
    operator addresses by name ("KAY, spectrum, set frequency center"), and it
    is the only unit small enough to be addressable: grouping by subsystem
    instead produced 270 skills, which is a list nobody can browse and a
    vocabulary nobody can speak. The subsystem survives as the grouping INSIDE
    a skill, which is what it is good for.

    A command is deduplicated across the models of its family. `Set_Frequency_Center`
    exists on both the 33210A and the 33220A and it is one komand with two
    instruments that can take it, not two komands — the operator picks the
    instrument after picking what to do, which is the order the question is
    actually asked in.
    """
    skills, models, errors = {}, [], []
    if not os.path.isdir(KOMAND_LIBRARY):
        return {'skills': [], 'models': [], 'errors': [f'no library at {KOMAND_LIBRARY}']}

    for folder in sorted(os.listdir(KOMAND_LIBRARY)):
        family_directory = os.path.join(KOMAND_LIBRARY, folder)
        if not os.path.isdir(family_directory) or folder.startswith(('.', '_')):
            continue
        family = os_roots.family_name(folder)
        for model in sorted(os.listdir(family_directory)):
            path = os.path.join(family_directory, model, f'{model}.komand')
            if not os.path.isfile(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    vocab = json.load(fh)
            except (OSError, ValueError) as exc:
                errors.append(f'{family}/{model}: {exc}')
                continue

            skill = skills.setdefault(family, {
                'id': slug(family),
                'family': family,
                'name': family,
                'komands': {},
            })

            count = 0
            for verb in KOMAND_VERBS:
                for name, command in (vocab.get(verb) or {}).items():
                    if not isinstance(command, dict):
                        continue
                    # A command with no subsystem is not homeless — it belongs
                    # to the family at large, and "General" is a group you can
                    # still find it under.
                    raw_sub = command.get('subsystem') or 'General'
                    arg = command.get('arg') or {}
                    entry = skill['komands'].setdefault((verb, name), {
                        'command': name,
                        'phrase': komand_phrase(name),
                        'verb': verb,
                        'family': family,
                        'subsystem': raw_sub,
                        'subsystemKey': subsystem_key(raw_sub),
                        'description': command.get('description') or '',
                        'args': command.get('args') or [],
                        'argKind': arg.get('kind') or 'none',
                        'argValues': arg.get('values') or [],
                        'models': [],
                        # Carried through rather than filtered out. An
                        # unverified command is one nobody has watched an
                        # instrument answer — still sendable, and the operator
                        # is the one who should decide, so the form says so.
                        'unverified': True,
                    })
                    # The most spelled-out spelling wins the label, so the group
                    # reads `CALCulate` rather than whichever file was walked first.
                    if len(raw_sub) > len(entry['subsystem']):
                        entry['subsystem'] = raw_sub
                    entry['models'].append({'model': model, 'scpi': command.get('scpi') or ''})
                    # Verified on ONE instrument is verified: the flag means
                    # somebody watched hardware answer, and that cannot be
                    # undone by a second model nobody has tried it on yet.
                    if not command.get('unverified'):
                        entry['unverified'] = False
                    count += 1
            models.append({'family': family, 'model': model, 'komands': count})

    out = []
    for skill in skills.values():
        komands = list(skill['komands'].values())

        # Fold the spellings of one subsystem together. Three arrive from the
        # vocabularies for the same thing -- `CHAN`, `CHANnel` and `CHANNEL` --
        # and only the mixed-case one carries the abbreviation, so it is the one
        # that teaches the other two.
        #
        # A mixed-case spelling declares BOTH forms at once: `CHANnel` is short
        # `CHAN` and long `CHANNEL`. Each registers both of its forms as aliases
        # of the short one, and nothing else folds. Exact rather than a guess:
        # folding by prefix would put `CAL` (CALibration) inside `CALC`
        # (CALCulate), which are different subsystems on the same meter.
        alias = {}
        for raw in {k['subsystem'] for k in komands}:
            match = SCPI_SHORT_RE.match(raw)
            if match:
                short = match.group(1)
                alias[short] = short
                alias[raw.upper()] = short
        for k in komands:
            k['subsystemKey'] = alias.get(k['subsystem'].upper(), k['subsystem'].upper())

        # The fold gets the most spelled-out label any of its members used, so
        # the group reads `CHANnel` rather than whichever file was walked first.
        labels = {}
        for k in komands:
            if len(k['subsystem']) > len(labels.get(k['subsystemKey'], '')):
                labels[k['subsystemKey']] = k['subsystem']
        for k in komands:
            k['subsystem'] = labels[k['subsystemKey']]

        # Grouped by the KEY, not the label — two labels that upper-case alike
        # would otherwise break one group into three non-adjacent runs.
        komands.sort(key=lambda k: (k['subsystemKey'], k['verb'], k['command']))
        groups = []
        for k in komands:
            if not groups or groups[-1]['key'] != k['subsystemKey']:
                groups.append({'key': k['subsystemKey'], 'subsystem': k['subsystem'], 'count': 0})
            groups[-1]['count'] += 1
        out.append({
            'id': skill['id'],
            'family': skill['family'],
            'name': skill['name'],
            'phrase': skill['family'].lower(),
            'groups': groups,
            'komands': komands,
        })

    return {
        'skills': sorted(out, key=lambda s: s['family']),
        'models': models,
        'errors': errors,
    }


# --------------------------------------------------------------------------
# EVERY INSTRUMENT ANSWERS AN API, AND THE LIBRARY IS WHERE IT IS WRITTEN DOWN.
#
# `<Family>/<Model>/<Model>.api.json` holds the whole command surface of one
# instrument, sorted into KOMAND's verbs -- `set` writes one parameter, `nab`
# (and its `get` alias) reads one back, `rig` configures several at once, `do`
# fires a zero-argument action. A device found on the wire names its MODEL and
# little else, so the model string is the whole of the join: index it once here
# and both halves of the question -- "what can this model do" and "what can
# THIS BOX do" -- are answered off the same table rather than two walks that
# can disagree.
_API_INDEX = {'stamp': None, 'models': None}


def instrument_api_index(rebuild=False):
    """model (upper-cased) -> {'model', 'family', 'path'}, for the whole library.

    Kept on the modification time of the library root rather than a timer: it is
    a checked-in tree that changes when somebody regenerates it, which is an
    event on disk, not a duration.
    """
    if not os.path.isdir(KOMAND_LIBRARY):
        return {}
    try:
        stamp = os.stat(KOMAND_LIBRARY).st_mtime
    except OSError:
        stamp = None
    if not rebuild and _API_INDEX['models'] is not None and _API_INDEX['stamp'] == stamp:
        return _API_INDEX['models']

    models = {}
    for folder in sorted(os.listdir(KOMAND_LIBRARY)):
        if folder.startswith(('.', '_')):
            continue
        family_dir = os.path.join(KOMAND_LIBRARY, folder)
        if not os.path.isdir(family_dir):
            continue
        family = os_roots.family_name(folder)
        for model in sorted(os.listdir(family_dir)):
            path = os.path.join(family_dir, model, f'{model}.api.json')
            if not os.path.isfile(path):
                continue
            found = {'model': model, 'family': family, 'path': path}
            models.setdefault(model.strip().upper(), found)
            # AND UNDER WHATEVER THE BOX CALLS ITSELF. The folder is a catalogue
            # spelling and `*IDN?` is a wire spelling; where the two differ the
            # api.json says so out loud in `aliases` (see IDN_ALIASES in
            # generate_device_apis.py). `setdefault`, so an alias can never
            # displace a real model of the same name -- a catalogue entry
            # outranks something else's nickname for it.
            data = load_json_file(path, None)
            if isinstance(data, dict):
                for alias in data.get('aliases') or []:
                    key = str(alias).strip().upper()
                    if key:
                        models.setdefault(key, found)
    _API_INDEX['stamp'] = stamp
    _API_INDEX['models'] = models
    return models


def instrument_api_url(model, family):
    """The one address this server serves a model's API on."""
    return ('/api/instrument/api?model=' + urllib.parse.quote(model) +
            '&family=' + urllib.parse.quote(family))


def instrument_api_for(model):
    """The API block a discovered box carries, or a refusal that says why not.

    NEVER OMITTED AND NEVER GUESSED AT. A device that named no model, and a
    model the library has never been taught, both come back as `known: false`
    carrying the reason -- because a device list where the API key is sometimes
    absent cannot be read as "this box has no API" or "nobody looked" without
    going and looking, and one that silently substitutes a near-enough model
    would hand out commands the instrument in the rack does not answer.
    """
    name = str(model or '').strip()
    if not name:
        return {'known': False, 'model': '', 'why': 'the row named no model'}
    found = instrument_api_index().get(name.upper())
    if not found:
        return {'known': False, 'model': name,
                'why': f'no {name}.api.json in the instrument library'}

    data = load_json_file(found['path'], None)
    if not isinstance(data, dict):
        return {'known': False, 'model': name,
                'why': f'{os.path.basename(found["path"])} would not parse'}
    return {
        'known': True,
        'model': found['model'],
        'family': found['family'],
        'manufacturer': data.get('manufacturer', ''),
        'notes': data.get('notes', ''),
        'channels': data.get('channels'),
        'verbs': sorted(data.get('endpoints', {})),
        'summary': data.get('summary', {}),
        'url': instrument_api_url(found['model'], found['family']),
    }


def device_api(model=None, family=None):
    """One instrument's whole API, or the index of every instrument that has one.

    With `model`, the `<Model>.api.json` itself -- every Get, Set, Nab, Rig and
    Do the box answers. Without, the catalogue: one line per model, with the
    address its full definition is served on.
    """
    if not os.path.isdir(KOMAND_LIBRARY):
        return {'error': f'no library at {KOMAND_LIBRARY}'}, 404

    models = instrument_api_index()
    if model:
        found = models.get(str(model).strip().upper())
        if found and family:
            fam_str = str(family).strip()
            if fam_str.lower() not in ('visa', 'scpi', 'all', '') and fam_str.upper() != found['family'].upper():
                if os.path.isdir(os_roots.family_directory(KOMAND_LIBRARY, fam_str)):
                    found = None
        if not found:
            where = f' in family {family}' if family else ''
            return {'error': f'device model {model} not found in library{where}'}, 404
        data = load_json_file(found['path'], None)
        if data is None:
            return {'error': f'could not load api for {found["model"]}'}, 500
        return data, 200

    # BY PATH, because the index is keyed by every name a model answers to and
    # an alias is a second key onto one file. The catalogue counts instruments,
    # not spellings: `8903B` and `HP_8903B` are one box in the rack.
    unique = {found['path']: found for found in models.values()}
    index = []
    for found in sorted(unique.values(), key=lambda f: (f['family'], f['model'])):
        data = load_json_file(found['path'], None)
        if not isinstance(data, dict):
            continue
        index.append({
            'model': found['model'],
            'family': found['family'],
            'manufacturer': data.get('manufacturer', ''),
            'notes': data.get('notes', ''),
            'summary': data.get('summary', {}),
            'api_url': instrument_api_url(found['model'], found['family']),
        })
    return {'devices': index, 'count': len(index)}, 200


# --------------------------------------------------------------------------
# Module manifest — the shell discovers its own code by walking folders, the
# same way it discovers displays. Adding a function folder is enough.
# --------------------------------------------------------------------------

# core/namespace creates window.OS and core/state fills it; nothing else can run
# before them. core/boot runs the OS and must therefore be last. Everything in
# between only attaches functions to OS, so its order does not matter.
MODULE_FIRST = ['core/namespace/namespace.js', 'core/state/state.js']
MODULE_LAST = ['core/boot/boot.js']

SKIP_MODULE_DIRS = {'system', 'node_modules', '__pycache__'}

# A `*.test.js` beside the file it tests is a node script, not a shell module: it
# opens with `require`, which the browser does not have. Serving one is worse
# than a single broken script -- a test that names its subject `const OS` at top
# level declares a global lexical binding the instant it is parsed, then throws on
# `require` before that binding is ever initialised. From there an uninitialised
# `OS` shadows `window.OS` for every script loaded after it and every function
# called after it, so one node-only file reports `OS is not defined` in a hundred
# places that are fine. Tests run under node; nothing here serves them.
SKIP_MODULE_SUFFIXES = ('.test.js',)

# THE SOUND SITE'S FOLDERS ARE NOT THE SHELL'S. Midi and Mixer are an audio
# engine — a context, sequencers on timers, the Sampler's DSP — and while they
# were walked into this manifest they ran in the shell's own window, so a
# worklet stuck in `process()` or a busy loop in a pad handler froze the
# desktop with them. They are served to their own pages now (`Midi/index.html`,
# `Mixer/index.html`, and the headless `Midi/site/host.html`), from the sound
# site, in a sandboxed frame that is another renderer process. Top-level names
# only: a folder called `Midi` deeper in the tree is not the engine.
# PLAN-3315.01.
SOUND_SITE_DIRS = ('Midi', 'Mixer')

# The one file the shell still takes back out of them. The heartbeat CLOCK is a
# phase-locked loop over the bench's GO messages and makes no sound — Re-Cycle
# and the check-in light read the hour off it — while the drums that play it
# stay on the sound site. Lent by name rather than moved, because the widget
# engine's script list and nine node tests already address it where it is.
SOUND_SITE_LENT = ['Midi/heartbeat/heartbeat-clock.js',
                   # The .mid READER, not the player: Settings refuses a welcome
                   # file that does not parse at the moment it is picked, and the
                   # shell hands the sound host a parsed song rather than bytes.
                   'Midi/smf/read-midi-file.js']

# What the sound pages borrow from the shell's tree: functions that draw
# nothing, schedule nothing and sound nothing, loaded ahead of the engine so its
# `OS.escapeText` and `OS.readBusEvent` mean what they mean in the shell.
# Named, not walked — a borrowed file is a dependency, and one the engine
# picked up by accident is the coupling this split exists to end.
#
# The rig claim is NOT among them. It holds a broker connection of its own and
# draws the "held silent" bar, both of which are the shell's; the shell claims
# the room and tells the engine `rigHeld` over the port (Midi/site/stand-ins).
SOUND_SITE_SHARED = [
    'core/namespace/namespace.js',
    'core/state/state.js',
    'Header/auth/identity.js',
    'DataBus/errors/read-bus-error.js',
    'DataBus/errors/read-bus-exit.js',
    'DataBus/reading/read-bus-event.js',
    # `recycleReadNumber`, the one reader the desk's bus leaves share with
    # Re-Cycle's. Every other function in the file is inert until called.
    'Apps/Recycle/plan/recycle-bus.js',
]


def os_modules():
    css, js = [], []
    for root, dirs, files in os.walk(OS_ROOT):
        top = root == OS_ROOT
        dirs[:] = [d for d in sorted(dirs)
                   if not d.startswith('.') and d not in SKIP_MODULE_DIRS
                   and not (top and d in SOUND_SITE_DIRS)]
        for name in sorted(files):
            if name.startswith('.') or name.endswith(SKIP_MODULE_SUFFIXES):
                continue
            rel = posixpath.join(
                *os.path.relpath(os.path.join(root, name), OS_ROOT).split(os.sep))
            if name.endswith('.css'):
                css.append(rel)
            elif name.endswith('.js'):
                js.append(rel)

    js += [m for m in SOUND_SITE_LENT
           if os.path.isfile(os.path.join(OS_ROOT, *m.split('/')))]

    ordered = [m for m in MODULE_FIRST if m in js]
    ordered += [m for m in js if m not in MODULE_FIRST and m not in MODULE_LAST]
    ordered += [m for m in MODULE_LAST if m in js]
    # core/theme first so component stylesheets can override the base tokens.
    css.sort(key=lambda p: (0 if p.startswith('core/theme/') else 1, p))
    return {'css': css, 'js': ordered}


# The sound site's own order. The port goes first because every engine file
# that publishes reaches for `OS.busClient`, and the port is what that is on a
# page with no broker of its own; the boot goes last for the reason core/boot
# does. The loader itself is the page's, not a module.
SOUND_SITE_FIRST = ('Midi/site/port/', 'Midi/site/stand-ins/')
SOUND_SITE_LAST = ['Midi/site/boot/boot-sound-site.js']
SOUND_SITE_LOADER = 'Midi/site/load-sound-site.js'
# The watchdog agent for sound pages NOT built on this engine (the Sampler's own
# page loads it on a script tag). The engine's pages have the real port, so a
# second listener for the same hello would be one too many.
SOUND_SITE_AGENT = 'Midi/site/agent/sound-agent.js'

# The Sampler's audio layer and faceplates, as the packages the sound pages load
# with ordinary script tags, BY PAGE. Portal paths, because the Sampler is not
# under APK:OS. `dist/fx.js` is the scope-wrapped bundle of libControl/Effects
# that replaced `load-sampler-dsp.js`'s `new Function` loader.
#
# Three lists because the three pages want three different things and one of
# them conflicts: `dist/app.js` carries the engines as well as the Pads and the
# Sequencer, so a page holding it must not hold `fx.js` too — the second load
# re-registers every plugin and resets the desk's units. The host plays through
# the desk and draws nothing, so it takes the engines alone.
SAMPLER_PORTAL = 'APK:Softapps/AUDIO/AUDIO.Sampler/'
SOUND_SITE_PACKAGES = {
    'host': [SAMPLER_PORTAL + 'dist/fx.js'],
    'mixer': [SAMPLER_PORTAL + 'vendor/react.production.min.js',
              SAMPLER_PORTAL + 'vendor/react-dom.production.min.js',
              SAMPLER_PORTAL + 'dist/fx.js',
              SAMPLER_PORTAL + 'dist/gui.js'],
    'midi': [SAMPLER_PORTAL + 'vendor/react.production.min.js',
             SAMPLER_PORTAL + 'vendor/react-dom.production.min.js',
             SAMPLER_PORTAL + 'dist/app.js'],
}


def sound_modules():
    """What a page on the sound site loads: the engine, never the shell.

    The shell's stylesheets come along — a Midi window drawn without the
    shell's tokens is a different-looking window — but none of its scripts
    except the pure ones SOUND_SITE_SHARED names. PLAN-3315.01.
    """
    css = list(os_modules()['css'])
    js = []
    for folder in SOUND_SITE_DIRS:
        base = os.path.join(OS_ROOT, folder)
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs)
                       if not d.startswith('.') and d not in SKIP_MODULE_DIRS]
            for name in sorted(files):
                if name.startswith('.') or name.endswith(SKIP_MODULE_SUFFIXES):
                    continue
                rel = posixpath.join(
                    *os.path.relpath(os.path.join(root, name), OS_ROOT).split(os.sep))
                if name.endswith('.css'):
                    css.append(rel)
                elif name.endswith('.js') and rel not in (SOUND_SITE_LOADER, SOUND_SITE_AGENT):
                    js.append(rel)

    first = [m for prefix in SOUND_SITE_FIRST for m in js if m.startswith(prefix)]
    middle = [m for m in js if m not in first and m not in SOUND_SITE_LAST]
    ordered = [m for m in SOUND_SITE_SHARED
               if os.path.isfile(os.path.join(OS_ROOT, *m.split('/')))]
    ordered += first + middle + [m for m in SOUND_SITE_LAST if m in js]
    return {'css': css, 'packages': SOUND_SITE_PACKAGES, 'js': ordered}


FRAME_HOST_TEMPLATE = os.path.join(OS_ROOT, 'system', 'frame-host.template.html')


def render_frame_host(html=None, template=None):
    """The frames-display host page, with the engine's script tags injected.

    Served from inside the engine folder — /FrontEnd/apkos-frame-host.html, and
    /engine/... for anything still asking by the old name — so every relative
    URL inside the engine resolves against the engine folder, unchanged.

    `build_os_manifests.py` writes this same page to disk for the published
    site, which has no Python to render it per request.

    `html` and `template` are forwarded to `engine_scripts()` and used in place
    of `FRAME_HOST_TEMPLATE` on disk, respectively — both default to disk, which
    is right for the request this function answers live. build_os_manifests.py
    supplies the HEAD copy of each when writing the committed
    apkos-frame-host.html; see `engine_scripts()`. PLAN-956.01.
    """
    if template is None:
        with open(FRAME_HOST_TEMPLATE, 'r', encoding='utf-8') as fh:
            template = fh.read()
    tags = []
    for script in engine_scripts(html):
        if script['babel']:
            tags.append(f'<script type="text/babel" src="{script["src"]}"></script>')
        elif script['module']:
            tags.append(f'<script type="module" src="{script["src"]}"></script>')
        else:
            tags.append(f'<script src="{script["src"]}"></script>')
    return template.replace('<!--ENGINE_SCRIPTS-->', '\n    '.join(tags))


# --------------------------------------------------------------------------
# Automatic builder
# --------------------------------------------------------------------------

def load_tasks():
    if not os.path.isfile(TASKS_FILE):
        return []
    try:
        with open(TASKS_FILE, 'r', encoding='utf-8') as fh:
            return json.load(fh).get('tasks', [])
    except (OSError, ValueError):
        return []


# --------------------------------------------------------------------------
# The mission's cycle plan — what Re-Cycle asks for, once a second
# --------------------------------------------------------------------------

MISSION_CYCLES_FILE = os.path.join(OS_ROOT, 'Missions', 'Re-Cycle', 'cycles.json')

# What a cycle is when nobody has said otherwise. A lane with no cadence is not
# an error -- it is a lane that has never been given one -- so it defaults to a
# two-minute G38.2 with no window and a five-minute deadline rather than being
# refused a listing.
CYCLE_DEFAULTS = {
    'cycle': 'G38.2',   # the probe word: must pass
    'every': 120,       # seconds between cycles
    'for': 0,           # seconds the soak lasts; 0 is until stopped
    'within': 300,      # seconds one run may take before it is a failure
    'armed': False,     # the mission is not asking for it yet
}

CYCLE_FIELDS = ('cycle', 'every', 'for', 'within', 'armed', 'note')

DEFAULT_FEED = 60       # F60 — one second per second


def mission_cycles():
    """The plan, with the task table folded in underneath it.

    Two of the three things that can define a cycle are files and are merged
    here; the third — the retained MQTT under
    APK.audio/System/Missions/Re-Cycle/ — is the room's live word and is applied
    by the display, because it arrives on the bus and not down this wire.

    Lowest to highest: the CYCLE_DEFAULTS above, then a task's own `recycle`
    block in builder.tasks.json (the factory cadence, wherever that task runs),
    then the entry in Missions/Re-Cycle/cycles.json (the mission overruling it).
    A field left out at one level falls through to the one below, so the mission
    can arm a lane without restating its cadence.

    Only declared task ids survive. An entry naming a task that is not in
    builder.tasks.json comes back as `unknown` rather than being dropped: a
    mission asking for a task that does not exist is a thing the bench needs to
    be shown, not a thing to hide.
    """
    tasks = {t['id']: t for t in load_tasks()}

    plan = {}
    speed = DEFAULT_FEED
    if os.path.isfile(MISSION_CYCLES_FILE):
        try:
            with open(MISSION_CYCLES_FILE, 'r', encoding='utf-8') as fh:
                document = json.load(fh)
            speed = document.get('speed') or DEFAULT_FEED
            for entry in document.get('cycles') or []:
                if entry.get('task'):
                    plan[entry['task']] = entry
        except (OSError, ValueError):
            pass

    cycles = []
    for task_id in list(plan) + [t for t in tasks if t not in plan]:
        task = tasks.get(task_id)
        declared = plan.get(task_id, {})
        # A task with neither a `recycle` block nor a mission entry is not part
        # of the plan at all — it is simply a task, and Re-Cycle lists it as a
        # lane that could be armed rather than one that is.
        factory = (task or {}).get('recycle') or {}
        if not declared and not factory:
            continue

        merged = dict(CYCLE_DEFAULTS)
        for field in CYCLE_FIELDS:
            if field in factory:
                merged[field] = factory[field]
        for field in CYCLE_FIELDS:
            if field in declared:
                merged[field] = declared[field]

        merged['task'] = task_id
        merged['label'] = (task or {}).get('label', task_id)
        merged['icon'] = (task or {}).get('icon', '\u267b\ufe0f')
        merged['stage'] = (task or {}).get('stage', '')
        merged['description'] = (task or {}).get('description', '')
        merged['confirm'] = bool((task or {}).get('confirm'))
        merged['unknown'] = task is None
        merged['source'] = ('mission' if declared and factory else
                            'mission' if declared else 'task')
        cycles.append(merged)

    return {'speed': speed, 'cycles': cycles,
            'file': os.path.relpath(MISSION_CYCLES_FILE, OS_ROOT)}


JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_SEQUENCE = [0]


def start_job(task):
    """Run one DECLARED task. Only tasks named in builder.tasks.json can run —
    the shell never gets to hand the server a command line of its own."""
    with JOBS_LOCK:
        JOB_SEQUENCE[0] += 1
        job_id = f'job-{JOB_SEQUENCE[0]}'
        JOBS[job_id] = {
            'id': job_id,
            'task': task['id'],
            'label': task.get('label', task['id']),
            'state': 'running',
            'started': time.time(),
            'finished': None,
            'exit_code': None,
            'log': [],
        }

    def run():
        job = JOBS[job_id]
        cwd = os.path.join(REPO_ROOT, task.get('cwd', '.'))
        job['log'].append(f'$ {" ".join(task["command"])}   (cwd: {task.get("cwd", ".")})')
        try:
            process = subprocess.Popen(
                task['command'], cwd=cwd, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1)
            for line in process.stdout:
                job['log'].append(line.rstrip('\n'))
                if len(job['log']) > 5000:
                    del job['log'][:1000]
            process.wait()
            job['exit_code'] = process.returncode
            job['state'] = 'ok' if process.returncode == 0 else 'failed'
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI verbatim
            job['log'].append(f'!! {exc}')
            job['state'] = 'failed'
            job['exit_code'] = -1
        job['finished'] = time.time()

    threading.Thread(target=run, daemon=True).start()
    return JOBS[job_id]


# --------------------------------------------------------------------------
# The bench — saving a tape
#
# The deck builds a program by ear: chips off the rack, timecodes retyped in the
# K-code pane. This is the write-back, without which every tape built that way
# dies with the window.
#
# The write is validated against the same two tables the runner obeys. A program
# arriving over HTTP is the one place something undeclared could get into the
# file, and once it is in the file it is a thing the deck will offer to run. So
# every K is checked against apk.gcode.json and every word against the dialect,
# and anything unrecognised comes back as an error naming the line rather than
# being dropped quietly -- a program that half-saves is worse than one that does
# not save.
# --------------------------------------------------------------------------

PROGRAM_WORDS = {'n', 'k', 't', 'g', 'm', 'x', 'u', 'i', 'o', 'p', 'l', 'note'}
PROGRAM_HEAD = {'id', 'name', 'note', 'fps', 'tpf', 'feed', 'scale', 'origin',
                'length', 'lines'}
TIMECODE = re.compile(r'^\d{1,2}(:\d{1,2}){0,4}$')


def load_json_file(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def file_digest(path):
    """A hash of the file as it sits on disk, or None if it is not there yet.

    Deliberately reads the bytes rather than trusting an mtime: two writes
    inside the same filesystem timestamp are exactly the case worth catching.
    """
    try:
        with open(path, 'rb') as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def validate_program(program):
    """Everything wrong with this program, in the order a person would fix it."""
    problems = []
    if not isinstance(program, dict):
        return ['program must be an object']

    for key in program:
        if key not in PROGRAM_HEAD:
            problems.append(f'unknown program field: {key}')

    name = str(program.get('name') or '').strip()
    if not name:
        problems.append('a program needs a name')

    dictionary = load_json_file(GCODE_FILE, {})
    komands = {k['code'] for k in dictionary.get('komands', [])}
    tools = {t['id'] for t in dictionary.get('tools', [])}
    cycles = set(dictionary.get('cycles', {}))
    machine = set(dictionary.get('machine', {}))

    lines = program.get('lines')
    if not isinstance(lines, list) or not lines:
        return problems + ['a program needs at least one line']

    for index, line in enumerate(lines):
        where = f'line {index + 1}'
        if not isinstance(line, dict):
            problems.append(f'{where}: not an object')
            continue
        for key in line:
            if key not in PROGRAM_WORDS:
                problems.append(f'{where}: {key} is not a word in this dialect')
        if 'k' in line and line['k'] not in komands:
            problems.append(f'{where}: {line["k"]} is not a declared komand')
        if 't' in line and line['t'] not in tools:
            problems.append(f'{where}: {line["t"]} is not a declared tool')
        if 'g' in line and line['g'] not in cycles:
            problems.append(f'{where}: {line["g"]} is not a cycle this machine has')
        if 'm' in line and line['m'] not in machine:
            problems.append(f'{where}: {line["m"]} is not a machine word')
        if 'k' not in line and 'm' not in line and 'g' not in line:
            problems.append(f'{where}: says nothing — no K, no G, no M')
        for word in ('x', 'u', 'i', 'o'):
            value = line.get(word)
            if value is not None and not TIMECODE.match(str(value)):
                problems.append(f'{where}: {word.upper()}{value} is not a timecode')
    return problems


def save_program(program):
    """Write one program into bench.programs.json, replacing it by id.

    The id is derived from the name rather than accepted from the client: it
    ends up in a filename-shaped position in the O-word, and a program called
    `../../etc` has no business reaching the file even though nothing here
    would open it."""
    problems = validate_program(program)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    name = str(program['name']).strip()
    pid = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'tape'
    program = dict(program)
    program['id'] = pid

    before_hash = file_digest(PROGRAMS_FILE)
    book = load_json_file(PROGRAMS_FILE, {'programs': []})
    book.setdefault('programs', [])
    existing = next((i for i, p in enumerate(book['programs'])
                     if p.get('id') == pid), None)
    if existing is None:
        book['programs'].append(program)
    else:
        book['programs'][existing] = program

    payload = json.dumps(book, indent=2, ensure_ascii=False) + '\n'

    # --- compare-and-swap ---------------------------------------------------
    #
    # PLAN-20.04. This is a load -> mutate -> write over a document with many
    # writers: two decks saving at once and the second one wins whole, taking the
    # first's program with it. The window is between the read above and the write
    # below. Refuse rather than write -- this deck's program can be saved again
    # with one keypress, a stranger's cannot be recovered.
    if file_digest(PROGRAMS_FILE) != before_hash:
        return {'error': 'bench.programs.json changed while this save was being '
                         'prepared — another deck saved first. Nothing was '
                         'written, so their program is intact. Save again to '
                         'put yours on top of theirs.'}, 409

    with open(PROGRAMS_FILE, 'w', encoding='utf-8') as fh:
        fh.write(payload)

    # --- read-back ----------------------------------------------------------
    #
    # Re-read from disk rather than trusting `book`. The question is what the
    # FILE says, and the object in memory cannot answer it.
    landed = load_json_file(PROGRAMS_FILE, None)
    if not isinstance(landed, dict) or not any(
            p.get('id') == pid for p in landed.get('programs', [])):
        return {'error': f'{pid} is not in bench.programs.json after writing it — '
                         'something replaced the file between the write and the '
                         'read-back. Check the file before saving again.'}, 500
    if len(landed.get('programs', [])) != len(book['programs']):
        return {'error': 'bench.programs.json holds a different number of programs '
                         f'({len(landed.get("programs", []))}) than was just '
                         f'written ({len(book["programs"])}) — this program landed '
                         'but something else was lost.'}, 500

    announce_write(PROGRAMS_FILE, 'bench_programs')

    return {'saved': pid, 'name': name, 'lines': len(program['lines']),
            'replaced': existing is not None,
            'programs': [{'id': p['id'], 'name': p['name']}
                         for p in book['programs']]}, 200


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

BIG_PICTURE_FILE = os.path.join(OS_ROOT, 'system', 'big-picture.json')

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


# --------------------------------------------------------------------------
# Documents — the identity envelope (PLAN-19.03, WP-5/WP-6/WP-7)
# --------------------------------------------------------------------------
#
# A document is what a run PRODUCED, filed so it can be found again. The shape
# is declared in system/documents.json, not here: this module reads that file
# and enforces it, so adding a document type is editing a data file rather than
# editing this server. That is the point of the keystone.
#
# The split that matters is planned_* versus actual_*. A record may carry only
# planned_* — that is an intention, a legitimate state, and NOT an incomplete
# record. It gains actual_* when the thing actually happens. Nothing here ever
# defaults one from the other.


#: Stamped by file_document, refused on input. See validate_document.
DERIVED_FIELDS = ('id', 'revision')


def document_schema():
    """The declared envelope and type graph, re-read per request.

    Deliberately not cached: this file is edited by hand while the server is
    up, and a cached schema means a type someone just declared is invisible
    until a restart, which is exactly the friction the data-file law exists to
    remove.

    RETURNS None WHEN THE FILE IS MISSING OR UNPARSEABLE, and both callers say
    so out loud. This used to fall back to `{'envelope': {}, 'types': {}}`, and
    an empty schema is not a smaller schema -- it is a DIFFERENT and confidently
    wrong one. With no envelope every field of every document is "unknown", so
    `POST /api/document` refused perfectly good records with a list of
    complaints about fields that are in fact declared; and `GET /api/documents`
    answered **200 with an empty graph**, which reads as "nothing has been
    filed" rather than "the schema is gone." That is the audit's own §2.1 law --
    a surface reporting success without a measured consequence -- sitting in the
    keystone of Wave 1 (20260827_AUDIT_HARVEST_PLAN.md §9.2)."""
    schema = load_json_file(DOCUMENTS_FILE, None)
    if not isinstance(schema, dict):
        return None
    return schema


def _envelope_fields(schema):
    """Every declared field, flattened, with its group."""
    out = {}
    for group, fields in (schema.get('envelope') or {}).items():
        if isinstance(fields, dict):
            for name, spec in fields.items():
                out[name] = (group, spec if isinstance(spec, dict) else {})
    return out


def validate_document(doc):
    """Everything wrong with this document, in the order a person would fix it."""
    if not isinstance(doc, dict):
        return ['document must be an object']

    schema = document_schema()
    if schema is None:
        return [f'the document schema is missing or unreadable: '
                f'{os.path.relpath(DOCUMENTS_FILE, REPO_ROOT)}. Nothing can be '
                f'filed until it is restored -- every field would read as '
                f'undeclared.']
    types = schema.get('types') or {}
    fields = _envelope_fields(schema)
    problems = []

    for key in doc:
        if key in DERIVED_FIELDS:
            problems.append(f'{key} is derived by the server and must not be sent')
        elif key not in fields:
            problems.append(f'unknown document field: {key}')

    tid = doc.get('type')
    if not tid:
        problems.append('a document needs a type')
    elif tid not in types:
        problems.append(f'unknown document type: {tid} '
                        f'(declared types are in system/documents.json)')

    # `id` and `revision` are DERIVED here, never accepted from the client —
    # the id lands in a filename position and the revision is a fact about what
    # is already filed, not a claim the caller gets to make. So they are
    # declared required in the envelope (every stored record has them) and
    # exempt from the required-on-input check.
    for name, (_group, spec) in fields.items():
        if spec.get('required') and name not in DERIVED_FIELDS and doc.get(name) in (None, '', []):
            problems.append(f'{name} is required')

    if not str(doc.get('subject') or '').strip():
        problems.append('a document needs a subject — what it is about')

    verdict = doc.get('verdict')
    allowed = (fields.get('verdict', (None, {}))[1] or {}).get('enum') or []
    if verdict is not None and allowed and verdict not in allowed:
        problems.append(f'verdict must be one of {", ".join(allowed)} (got {verdict!r})')

    # A stage id is REFERENCED from pipeline.json, never restated. If a type
    # names a stage that file does not declare, the graph is already drifting
    # and the document should not be filed against it.
    if tid in types:
        try:
            stages = {st['id'] for st in load_json_file(PIPELINE_FILE, {}).get('stages', [])}
        except Exception:
            stages = set()
        stage = types[tid].get('stage')
        if stages and stage not in stages:
            problems.append(f'type {tid} names stage {stage!r}, which pipeline.json does not declare')

    for edge in ('planned_inputs', 'actual_inputs'):
        value = doc.get(edge)
        if value is not None and not isinstance(value, list):
            problems.append(f'{edge} must be a list of document ids')

    # An actual_* without actual_at is a measurement with no moment. The
    # reverse is fine: actual_at alone says it happened and nothing was read.
    actuals = [k for k in doc if k.startswith('actual_') and k != 'actual_at']
    if (actuals or 'verdict' in doc) and not doc.get('actual_at'):
        problems.append('actual_at is required once anything actual is recorded — '
                        'a measurement with no moment cannot be compared to a plan')

    return problems


def document_id(doc):
    """Derived here, never accepted from the client.

    It lands in a filename position under Artifacts/, so a subject called
    `../../etc` must not survive the trip even though nothing below opens it.
    """
    def slug(value):
        return re.sub(r'[^a-z0-9]+', '-', str(value or '').lower()).strip('-')
    stamp = re.sub(r'[^0-9]', '', str(doc.get('planned_at') or ''))[:14]
    return '-'.join(x for x in (slug(doc.get('type')), slug(doc.get('subject')), stamp) if x) or 'document'


def file_document(doc):
    """Validate, stamp, append to the ledger, and write the artifact.

    Returns (body, status). The ledger is one file rather than one file per
    document on purpose: the question anybody asks first is "what has been
    filed", and that should be one read.
    """
    problems = validate_document(doc)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    doc = dict(doc)
    doc['id'] = document_id(doc)

    ledger = load_json_file(LEDGER_FILE, {'documents': []})
    ledger.setdefault('documents', [])

    # Same (type, subject) filed again is a new REVISION, and the previous one
    # is kept: a superseded verdict is evidence about the one that replaced it.
    prior = [d for d in ledger['documents']
             if d.get('type') == doc['type'] and d.get('subject') == doc['subject']]
    doc['revision'] = max([int(d.get('revision') or 1) for d in prior] or [0]) + 1
    if prior:
        doc['id'] = f"{doc['id']}-r{doc['revision']}"

    os.makedirs(ARTIFACTS_DIR, exist_ok=True)
    artifact_rel = os.path.join('APK:OS', 'Artifacts', doc['id'] + '.json')
    artifact_path = os.path.join(ARTIFACTS_DIR, doc['id'] + '.json')
    with open(artifact_path, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write('\n')
    announce_write(artifact_path, 'document_intake')
    doc.setdefault('artifact', artifact_rel)

    ledger['documents'].append(doc)
    with open(LEDGER_FILE, 'w', encoding='utf-8') as fh:
        json.dump(ledger, fh, indent=2, ensure_ascii=False)
        fh.write('\n')
    announce_write(LEDGER_FILE, 'document_intake')

    return {'filed': doc['id'], 'type': doc['type'], 'subject': doc['subject'],
            'revision': doc['revision'], 'artifact': artifact_rel,
            'verdict': doc.get('verdict'),
            'documents': len(ledger['documents'])}, 200


# --------------------------------------------------------------------------
# Bench captures — a still, filed as evidence (PLAN-21.10)
# --------------------------------------------------------------------------
#
# A capture is filed as a `capture` document -- stage 07c, declared in
# documents.json, consuming a capture-point-set and producing a bench-run -- and
# not as a loose PNG. The envelope gives it a server-stamped identity and a
# revision; the five facts that make it evidence ride in `measurements`: which
# bench, which position, which source, at what time, and the unit under test. A
# picture without those records which pixels, not which unit.
#
# SUBJECT is the unit under test when one is declared and the bench when one is
# not. That fallback is visible in the record rather than hidden:
# `measurements.unit` is null and `measurements.unit_declared` is false, so a
# capture taken before the shop can say what is on the bench is filed as an
# honest picture of a POSITION rather than a dishonest one of a device.

CAPTURE_IMAGE_PREFIX = 'data:image/png;base64,'
MAX_CAPTURE_BYTES = 32 * 1024 * 1024


def save_capture(payload):
    """File one still from a bench camera as a `capture` document.

    Returns (body, status). The PNG is written beside the document artifact and
    referenced from it; the document is the record and the image is one of its
    fields, not the other way round.
    """
    if not isinstance(payload, dict):
        return {'error': 'a capture must be an object'}, 400

    problems = []
    bench = str(payload.get('bench') or '').strip()
    source = str(payload.get('source') or '').strip()
    if not bench:
        problems.append('a capture needs the bench it was taken at')
    if not source:
        problems.append('a capture needs the camera source it came from')

    image = payload.get('image') or ''
    if not isinstance(image, str) or not image.startswith(CAPTURE_IMAGE_PREFIX):
        problems.append('image must be a data:image/png;base64 URI — '
                        'that is what GetSourceScreenshot returns')
    elif len(image) > MAX_CAPTURE_BYTES:
        problems.append(f'image is larger than {MAX_CAPTURE_BYTES // (1024 * 1024)} MB')

    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    try:
        blob = base64.b64decode(image[len(CAPTURE_IMAGE_PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        return {'error': 'the image is not valid base64'}, 400
    if not blob.startswith(b'\x89PNG\r\n\x1a\n'):
        return {'error': 'the decoded image is not a PNG'}, 400

    unit = str(payload.get('unit') or '').strip()
    taken = payload.get('captured_at') or datetime.now().isoformat(timespec='seconds')

    document = {
        'type': 'capture',
        # The unit if the shop knows it, the position if it does not. Never a
        # blank: a document with no subject is not addressable.
        'subject': unit or bench,
        'planned_at': taken,
        'planned_by': str(payload.get('operator') or 'the bench'),
        'actual_at': taken,
        'actual_by': source,
        'measurements': {
            'bench': bench,
            'place': str(payload.get('place') or '').strip() or None,
            'position': str(payload.get('position') or '').strip() or None,
            'source': source,
            # The physical camera id from places.json, which owns a camera's
            # identity (PLAN-21.06). The OBS source name is a ROUTE to the lens;
            # this is the lens.
            'camera': str(payload.get('camera') or '').strip() or None,
            'unit': unit or None,
            'unit_declared': bool(unit),
            'captured_at': taken,
            'bytes': len(blob),
        },
    }

    problems = validate_document(document)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    # The image is written under the document's own derived id so the two
    # cannot drift apart, and it is written BEFORE the document so the record
    # never references a picture that is not there.
    os.makedirs(ARTIFACTS_DIR, exist_ok=True)
    image_id = document_id(document)
    image_name = image_id + '.png'
    with open(os.path.join(ARTIFACTS_DIR, image_name), 'wb') as fh:
        fh.write(blob)
    document['artifact'] = os.path.join('APK:OS', 'Artifacts', image_name)

    body, status = file_document(document)
    if status == 200:
        body['image'] = document['artifact']
        body['unit_declared'] = bool(unit)
        body['announced'] = announce_capture(document, body)
    return body, status


# Announcing a filed capture on the bus. `announce_write` says a FILE was written
# -- path, builder, bytes -- which is the right fact for a manifest and the wrong
# one for a capture: a reader wants to know that Bench A's overhead took a
# picture and where it went, not that `Artifacts/<hash>.png` appeared.
#
# FACTS AND NEVER THE PAYLOAD: which lens, which bench, which moment, how big,
# and the path it was filed at -- and emphatically not the image, which would put
# a megabyte of base64 on a topic every reader subscribed to `#` has to carry
# past.
#
# It lives on the SERVER rather than in either surface because filing is the
# event and this is where filing happens. Two callers already file captures and a
# third is a matter of time; an announcement each of them had to remember to make
# is one that eventually gets made two different ways.

CAPTURE_TOPIC = 'APK.audio/System/Capture/Filed'


def announce_capture(document, filed):
    """Say on the bus that a still was filed. Facts, never the picture.

    Best effort and never fatal, for the same reason `announce_write` is: a
    capture that was filed but not announced is still filed, and failing the
    Take because the broker was down would lose the picture to save the
    message. Returns the reason it did not go out, or None.
    """
    try:
        import paho.mqtt.publish as mqtt_publish
    except ImportError:
        return 'paho-mqtt is not installed, so the capture was not announced'

    measured = document.get('measurements') or {}
    body = json.dumps({
        'filed': filed.get('filed'),
        'revision': filed.get('revision'),
        'subject': document.get('subject'),
        'camera': measured.get('camera'),
        'source': measured.get('source'),
        'bench': measured.get('bench'),
        'place': measured.get('place'),
        'position': measured.get('position'),
        'unit': measured.get('unit'),
        'unit_declared': measured.get('unit_declared'),
        'captured_at': measured.get('captured_at'),
        'bytes': measured.get('bytes'),
        'artifact': document.get('artifact'),
        'image': filed.get('image'),
        'by': 'APK:OS/server.py',
    })
    try:
        mqtt_publish.single(CAPTURE_TOPIC, body, hostname=POKE_BROKER_HOST,
                            port=MQTT_DEFAULT_PORT, keepalive=5,
                            client_id='apkos-capture')
        return None
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return f'broker did not take the announcement: {err}'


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
# The poke
# --------------------------------------------------------------------------

"""Ask a capture point whether it is still there.

   A capture point is a row in a table that was true when the scan wrote it. It
   says `offline`, `last seen 2026-08-25`, and the honest reading of that is not
   "this is offline" but "nobody has looked since Tuesday". The whole display was
   a snapshot with no way to ask a question of it.

   The poke is the question. One ICMP echo at the address the point sits on, and
   then the kernel's own neighbour table for the MAC that answered — because a
   reply from the right address off the wrong box is a different fact from a
   reply off the right one, and on a bench where things get re-cabled it is the
   fact that matters.

   It lives in the server rather than in the panel because a browser cannot send
   an ICMP echo, and it publishes what it found on the bus rather than only
   answering the caller because the bus is where this shell keeps its record of
   what happened: one shell pokes, every shell watching the DataBus sees the
   point get poked. The HTTP answer is a convenience for the panel that asked;
   the message is the report.

   Nothing here shells out. The address goes into an argv list and is checked
   against a charset first, because the one thing this endpoint does is take a
   string from a web page and hand it to a program."""

# Where the poke is reported. Every poke goes to the stream — that is the
# DataBus's copy, and what makes a poke an event the room can see — and to the
# point's own topic with `/poke` on the end, which is where a panel watching one
# point looks. Deliberately not retained: a poke is a thing that happened, not a
# state, and a retained one would tell tomorrow's shell that the box was pinged
# now.
POKE_STREAM_TOPIC = 'APK.audio/System/CapturePoints/Poke'
# The same APKOS_BROKER_HOST/PORT discovery_sweep.py and hour_chime.py read: in
# the WebPortal's os-api container the broker is `broker` on the compose
# network, not this container's own loopback.
POKE_BROKER_HOST = os.environ.get('APKOS_BROKER_HOST', '127.0.0.1')
MQTT_DEFAULT_PORT = int(os.environ.get('APKOS_BROKER_PORT', '1883'))

# Where a poke is reported. Every poke goes to the stream -- the DataBus's copy,
# and what makes a poke an event the room can see -- and to the point's own topic
# with `/poke` on the end, which is where a panel watching one point looks.
# Unretained on purpose: a poke is a thing that happened, not a state, and a
# retained one would tell tomorrow's shell that the box was pinged now.

# One echo, one second. A poke is a question asked while somebody is watching the
# row, so it has to answer inside the time a person will wait. The number actually
# used is the sweep's (discovery_sweep.PROBE_TIMEOUT_S); this is the fallback for
# a checkout with no sweep module in it.
POKE_ADDRESS_OK = re.compile(r'^[A-Za-z0-9._:%\[\]-]{1,255}$')

# What may be handed to ping: hostnames, IPv4, IPv6 and the bracketed form, and
# nothing that could be read as anything else. There is no shell in the path
# below, so this is a belt to that pair of braces rather than the only guard.
# `%` is allowed because it is the zone on a scoped link-local, which ping takes.
def poke_host_of(address):
    """The host out of whatever form the point wrote its address in."""
    if discovery_sweep:
        return discovery_sweep.host_of(address)
    text = str(address or '').strip()
    if text.startswith('['):
        return text[1:].split(']')[0]
    # An unbracketed string with more than one colon is IPv6, not host:port.
    if text.count(':') == 1:
        return text.split(':')[0]
    return text


def poke_ping(host):
    """Is it there? PLUGIN.PING's word off the bus (discovery_sweep.ping). Returns (alive, rtt_ms, note)."""
    if discovery_sweep:
        return discovery_sweep.ping(host)
    return None, None, 'the sweep module is not available, so nothing can ping'


def poke_neighbour_mac(host):
    """The MAC the kernel currently has for this address, if any.

    Read rather than asked for: the ping above is what put the entry there, so
    by the time this runs the neighbour table is the answer to the question
    "who replied".

    Only meaningful on the same segment. A box behind a router resolves to the
    router, so a MAC that comes back for a remote address is the gateway's and
    not the device's. That is why the verdict compares this against a MAC the
    scan recorded rather than reporting it as identity on its own: two rows
    behind the same router agreeing on a MAC is the router agreeing with itself,
    and a mismatch against something the scan actually saw is the only reading
    of this worth acting on.
    """
    if discovery_sweep:
        return discovery_sweep.neighbour_mac(host)
    return None


def poke_publish(verdict, point_topic):
    """Report the poke on the bus. Best effort, and never fatal.

    A poke whose result could not be published still happened and is still worth
    answering the caller with — the panel in front of somebody is the urgent
    half. The reason it failed is handed back so the row can say so instead of
    quietly claiming the room was told.
    """
    try:
        import paho.mqtt.publish as mqtt_publish
    except ImportError:
        return 'paho-mqtt is not installed, so the poke was not reported on the bus'

    body = json.dumps(verdict)
    messages = [{'topic': POKE_STREAM_TOPIC, 'payload': body}]
    if point_topic:
        messages.append({'topic': point_topic.rstrip('/') + '/poke', 'payload': body})

    try:
        mqtt_publish.multiple(messages, hostname=POKE_BROKER_HOST,
                              port=MQTT_DEFAULT_PORT, keepalive=5,
                              client_id='apkos-poke')
        return None
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return f'broker did not take the report: {err}'


# ---------------------------------------------------------------------------
# What this server writes to disk, and telling the bus about it
#
# THE RULE: everything that databases, databases through the bus.
#
# THE EXCEPTION, which is part of the rule rather than a violation of it
# (PLAN-06.04):
#
#   A store that carries its own consistency machinery - a numbered migration
#   ladder, a schema parity lock, transactional writes - writes DIRECTLY and
#   ANNOUNCES AFTERWARDS. It does not route its writes through a broker.
#
# The distinction that settles it: *routing* puts the broker in the write path,
# which costs transactionality and buys nothing a relational store does not
# already give. *Announcing* leaves the write exactly as it is and adds a message
# saying it happened. The bus does not want to carry the row; it wants to know
# that state changed, and only the second of those delivers it.
#
# So an announcement is FACTS AND NEVER THE PAYLOAD. An announcement carrying the
# row is a replication protocol, which is the thing being declined - and a second
# copy of the row on a public topic is also how a store with access control leaks
# past it.
#
# WHO CLAIMS THIS EXCEPTION TODAY: `APK:Softapps/oneScope/database/` - MySQL, an
# alter ladder under `mySQL/alter_00NN_*.sql`, and `check-schema-parity.js`
# holding it to a lock. Its `writeSidecars` announces through the same topic and
# the same five keys as `announce_write` below, via an injected announcer so the
# `@app/database` library keeps its own dependency surface (see that file, and
# `backend/src/services/busAnnounce.mts` for the transport).
#
# THE INVENTORY. Every `open(..., 'w')` in this file, and which kind it is:
#
#   path                                   builder            kind
#   -------------------------------------  -----------------  ------------------
#   system/bench.programs.json             bench_programs     generated artefact
#   system/os.modules.json      ┐          write_snapshots    generated artefact
#   system/displays.json        ├ SNAPSHOTS
#   system/project-apps.json    ┘
#   Artifacts/<id>.json                    document_intake    generated artefact
#   system/documents.ledger.json           document_intake    generated artefact
#
# **Every one of them is a generated artefact this server owns, and every one is
# under `APK:OS/`.** Nothing in this file opens anything under
# `APK:FrontEnd/Gui_Frames/` for writing: server.py is not what rewrites the
# committed capture-point frames.
#
# WHAT DOES: `discovery_sweep.py`, which this server starts unless `--no-sweep`,
# loads `.apk.scripts/build_capture_points.py` as a module and runs it, and THAT
# rewrites `APK:FrontEnd/Gui_Frames/6_Capture_Points/**` in place -- `checked`,
# `_rtt_ms`, `_row_state` and `snapshot_at` move on every sweep. So committed
# source is being rewritten by a live process one call away from here, not in
# here. See PLAN-01.05 and PLAN-06.05.

WRITE_ANNOUNCE_TOPIC = 'APK.audio/System/Writes'


def announce_write(path, builder):
    """Say on the bus that a file was written. Facts, never contents.

    Path, builder, size and timestamp - and deliberately NOT the payload. An
    announcement carrying the row is a replication protocol, which is the thing
    being declined: the write happens as it always did, directly, and a message
    says it happened. That is what the bus actually wants out of a store with
    its own consistency rules - knowledge that state changed.

    Best effort and never fatal, for the same reason `poke_publish` is: a
    manifest that was written but not announced is still written, and failing
    the write because the broker was down would be strictly worse than the
    silence this replaces.
    """
    try:
        import paho.mqtt.publish as mqtt_publish
    except ImportError:
        return

    try:
        relative = os.path.relpath(path, os.path.dirname(OS_ROOT))
    except ValueError:
        relative = path
    body = json.dumps({
        'path': relative,
        'builder': builder,
        'bytes': os.path.getsize(path) if os.path.exists(path) else 0,
        'at': time.time(),
        'by': 'APK:OS/server.py',
    })
    try:
        mqtt_publish.single(WRITE_ANNOUNCE_TOPIC, body,
                            hostname=POKE_BROKER_HOST, port=MQTT_DEFAULT_PORT,
                            keepalive=5, client_id='apkos-writes')
    except Exception:                             # noqa: BLE001 — any broker fault
        pass


def poke_capture_point(payload):
    """One poke, as (body, status).

    `mac` is what the point THINKS is there. It is compared, never trusted: a
    scan that recorded no MAC — most of them, over a router — leaves
    `mac_matches` null rather than false, because "we cannot tell" and "it is the
    wrong box" are different answers and only one of them is alarming.
    """
    address = str(payload.get('address') or '').strip()
    host = poke_host_of(address)

    if not host:
        return {'error': 'no address on this capture point — nothing to poke'}, 400
    if not POKE_ADDRESS_OK.match(host):
        return {'error': f'not an address this will hand to ping: {host}'}, 400

    alive, rtt_ms, note = poke_ping(host)
    if alive is None:
        return {'error': note}, 501

    seen = poke_neighbour_mac(host) if alive else None
    expected = str(payload.get('mac') or '').strip().lower()
    if expected in ('', '-', 'n/a', 'none', 'unknown'):
        expected = ''

    verdict = {
        'point': payload.get('point') or '',
        'address': address,
        'host': host,
        'alive': alive,
        'rtt_ms': rtt_ms,
        'mac_expected': expected or None,
        'mac_seen': seen,
        # Null is "no MAC to compare against", not "no". See the docstring.
        'mac_matches': (seen == expected) if (expected and seen) else None,
        'status': 'online' if alive else 'offline',
        'last_seen': time.strftime('%Y-%m-%d %H:%M:%S'),
        'at': int(time.time()),
        'note': note,
        'by': 'server.py',
    }

    verdict['reported'] = poke_publish(verdict, payload.get('topic'))
    return verdict, 200


# ---------------------------------------------------------------------------
# What answered, and which of it will take an instruction
#
# Two generated trees describe the same bench and neither names the other.
# `Discovered` is what answered on the wire: 26 panels of OcaTable rows, each
# row carrying the `_topic_prefix` it speaks on. `Device Consoles` is what can
# be driven: one control surface per device, whose widgets bind topics built
# from that same prefix. The join is an exact string match on the prefix and
# needs no new identity -- `Apps/Frames/go-to-device/go-to-device.js` argues
# that at length and does it in the browser.
#
# This is the same join made on the side that already has the files open,
# because it now has a second reader. The Scanalyzer's DEVICES screen is a
# whole application away from the shell's `OS` globals, and the alternative was
# 2.4 MB of frame tree over the wire and a second copy of the rule inside it.
#
# A ROW WITHOUT A `_topic_prefix` IS NOT A DEVICE HERE. The tree holds three
# roll-up panels that re-list every family with the prefix dropped
# (`0_All_Discovered`, `0_Scan`, `1_Lab_Instruments/All_Discovered`) and a
# handful of agent status tables shaped `property`/`value`. Keying on the
# prefix excludes all of them for one reason rather than by a list of folder
# names that would go stale -- and it is the same line `discovered::ingest`
# draws when it writes the field: a discovered thing that can be addressed can
# have a console. `skipped` is reported so the exclusion is visible.
#
# A CONTROL IS A TOPIC UNDER `/Control/` THAT A CONSOLE BINDS WITHOUT
# `read_only`. Not a convention invented here: the agents on the other end
# match that branch and nothing else (Vendors/Google/Discovery:ChromeCast's
# control.rs takes `["Control", verb]`), so a writable topic outside it reaches
# nobody and would be a button that cannot fail visibly.

DISCOVERED_FOLDER = 'Discovered'
DEVICE_CONSOLES_FOLDER = 'Device Consoles'

# How a control is drawn decides how its value is published, and the console
# JSON is the only thing that says which it is.
#
#   A FADER OR A TEXT FIELD IS STATE  -> retained, so a page opened tomorrow
#   shows where the device was left.
#   A BUTTON IS A PRESS               -> never retained, because a retained `1`
#   on a transport topic is a command left lying on the broker for the next
#   reconnect to replay at three in the morning.
#
# Both halves are already written down elsewhere and this only reads them:
# MqttProvider.jsx's `useMqttTrigger` publishes non-retained for exactly this,
# and control.rs refuses a momentary verb that arrives with the retain flag on.
# An unrecognised widget is treated as a press -- the direction that cannot
# leave a command behind.
CONTROL_KINDS = {
    '_HighVisButton': ('button', False),
    '_CustomFader': ('fader', True),
    '_TextInput': ('text', True),
}

# The identity fields a generated panel uses, best first. Every family names its
# device differently and none of them agree; the prefix's last segment is the
# one that always exists, so it is the floor rather than the answer.
DEVICE_NAME_KEYS = ('friendly_name', 'device', 'instance', 'printer', 'stream',
                    'name', 'model', 'service')
DEVICE_ADDRESS_KEYS = ('addresses', 'address', 'host', 'hostname', 'resource', 'port')

# Rebuilt when the trees change on disk rather than on a timer: the sweep
# rewrites a panel only when something actually moved, so a fingerprint of the
# two folders is both cheaper than a re-walk and more truthful than a TTL.
_DEVICES = {'fingerprint': None, 'report': None}


def device_tree_fingerprint(folders):
    """Size and mtime of every JSON under these folders, as one string."""
    marks = []
    for folder in folders:
        for base, _dirs, files in os.walk(folder):
            for name in sorted(files):
                if not name.endswith('.json'):
                    continue
                path = os.path.join(base, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                marks.append(f'{path}:{stat.st_size}:{stat.st_mtime_ns}')
    return hashlib.sha1('\n'.join(marks).encode('utf-8')).hexdigest()


def control_label(field, name):
    """What to write on the control. The console says it four ways."""
    label = field.get('label')
    if isinstance(label, str):
        return label
    if isinstance(label, dict):
        text = label.get('En')
        if isinstance(text, str):
            return text
        active = label.get('active')
        if isinstance(active, dict):
            text = active.get('text')
            if isinstance(text, str):
                return text
            if isinstance(text, dict) and isinstance(text.get('En'), str):
                return text['En']
    return str(field.get('device_control') or name).strip() or name


def device_controls_in(node, found):
    """Every writable control one console frame binds, keyed by device prefix.

    The control's own topic carries the prefix -- `…/Device/<cat>/<dev>` with
    `/Control/<Verb>` on the end -- so nothing else in the frame has to be read
    to know which device it drives.
    """
    if isinstance(node, list):
        for item in node:
            device_controls_in(item, found)
        return found
    if not isinstance(node, dict):
        return found

    for name, field in node.items():
        if not isinstance(field, dict):
            continue
        topic = field.get('topic')
        kind = str(field.get('type') or '')
        if (kind.startswith('_') and isinstance(topic, str)
                and '/Control/' in topic and not field.get('read_only')):
            prefix, verb = topic.split('/Control/', 1)
            shape, retain = CONTROL_KINDS.get(kind, ('button', False))
            domain = field.get('domain') if isinstance(field.get('domain'), dict) else {}
            value = field.get('value') if isinstance(field.get('value'), dict) else {}
            found.setdefault(prefix, {}).setdefault(topic, {
                'name': name,
                'verb': verb,
                'label': control_label(field, name),
                'kind': shape,
                'widget': kind,
                'topic': topic,
                'retain': retain,
                'min': domain.get('min'),
                'max': domain.get('max'),
                'default': value.get('default_value', field.get('value_default')),
            })
        device_controls_in(field, found)
    return found


def device_console_index(folder):
    """topic prefix -> {topic: control}, over every console frame.

    First frame wins, the same rule and for the same reason as the shell's
    `deviceConsoleIndex`: two consoles binding one device is a fault in the
    generator, not a thing to settle here by guessing.
    """
    index = {}
    for base, _dirs, files in os.walk(folder):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            frame = load_json_file(os.path.join(base, name), None)
            if frame is None:
                continue
            found = device_controls_in(frame, {})
            for prefix, controls in found.items():
                target = index.setdefault(prefix, {'frame': os.path.relpath(
                    os.path.join(base, name), folder), 'controls': {}})
                for topic, control in controls.items():
                    target['controls'].setdefault(topic, control)
    return index


def device_rows_in(node, panel, found):
    """Every addressable row in one discovered panel."""
    if isinstance(node, list):
        for item in node:
            device_rows_in(item, panel, found)
        return found
    if not isinstance(node, dict):
        return found

    if node.get('type') == 'OcaTable' and isinstance(node.get('data'), list):
        for row in node['data']:
            if not isinstance(row, dict):
                continue
            prefix = str(row.get('_topic_prefix') or '')
            if not prefix:
                found['skipped'] = found.get('skipped', 0) + 1
                continue
            # The richest copy of a device wins. A family panel carries the
            # vendor, the MAC and the capabilities; a second table listing the
            # same prefix with four columns is a summary of it, not news.
            kept = found['rows'].get(prefix)
            if kept is None or len(row) > len(kept['row']):
                found['rows'][prefix] = {'row': row, 'panel': panel,
                                         'table': node.get('topic') or ''}
    for value in node.values():
        device_rows_in(value, panel, found)
    return found


def first_field(row, keys):
    """The first of these keys the row actually filled in."""
    for key in keys:
        text = str(row.get(key) or '').strip()
        if text and text.upper() not in ('N/A', '---', 'UNKNOWN'):
            return text
    return ''


def device_identity(prefix):
    """(protocol, category, key) out of a device topic prefix.

    `APK.audio/System/Protocols/<proto>/Device/<category>/<key…>`. Read off the
    topic rather than off the folder the panel sits in, because the folder is a
    presentation choice and the topic is what the device actually answers on.
    """
    segments = prefix.split('/')
    proto = segments[3] if len(segments) > 3 else ''
    try:
        at = segments.index('Device')
    except ValueError:
        return proto, '', segments[-1] if segments else ''
    rest = segments[at + 1:]
    if len(rest) > 1:
        return proto, rest[0], '/'.join(rest[1:])
    return proto, '', rest[0] if rest else ''


# ---------------------------------------------------------------------------
# ONE DEVICE, HOWEVER MANY THINGS HEARD IT.
#
# A device list keyed on the topic prefix is a list of SIGHTINGS, and this bench
# sights several things twice. `Desk preMO` is announced over mDNS/RTSP, which
# `apkaudio-ravenna` files under its hostname, and pushed as raw SDP to
# 239.255.255.255:9875, which `apkaudio-sap` files under the source IP -- one
# stream, two rows. The nmos-bridge re-exports everything on the DataBus as an
# IS-04 node, so twenty more rows are a second view of a device already listed
# under its own protocol.
#
# THE LISTENERS ARE RIGHT TO PUBLISH BOTH. `Discovery:sap/src/lib.rs` says so in
# as many words -- the two topic trees record two different observations, and
# which announcement mechanisms a stream actually uses is the interop question
# somebody standing at the rack is asking. It names the fold as the Device
# Registry's job, and `Discovery:dnssd/src/lib.rs` puts that registry in phase 4.
# This is that fold, done where the list is READ rather than where it is
# published: nothing is suppressed on the bus, and `sightings` carries every row
# that went into a device so the observation survives the merge.
#
# EVERY RULE HERE IS A STATED REFERENCE, NEVER A RESEMBLANCE. Two rows are one
# device because one of them SAYS it is a view of the other, or because they name
# the same multicast group and port -- which cannot carry two sessions. Nothing
# folds on a name, and nothing folds on a MAC: `F0:EF:86:51:1A:FB` belongs to the
# Garage speaker AND to `garagemahall`, the cast group it leads, and those are
# two separately drivable devices. An unresolved reference leaves both rows
# standing and is counted, because a fold nobody can check is worse than a
# duplicate somebody can see.

# What the nmos-bridge writes in `service` for an element it read off the bus:
# `APK:audio:{protocol}:{deviceId}`. See `Server:Discovery:NMOS/bridge/src/element.rs`.
BRIDGE_PROTOCOL = 'nmos'
BRIDGE_LABEL = 'APK:audio:'
# The bridge names the hunter's protocol; the panel folder is occasionally the
# plural. This map is the whole of the difference and is not a fuzzy match.
FOLD_FAMILY_ALIAS = {'printer': 'printers'}
# The fields a family states an identity in, which is what the bridge's deviceId
# is drawn from. Searched only within the protocol the reference already named,
# which is what keeps `mac` in here safe -- a MAC shared by a speaker and its
# cast group is never compared across the two.
FOLD_IDENTITY_FIELDS = ('cast_id', 'serial', 'resource', 'uuid', 'entity_id',
                        'clock_id', 'mac', 'hostname')
# An RTP session is identified by where it is sent. Two rows carrying the same
# multicast group and port are the same stream, because a group and port pair
# cannot carry two of them.
FOLD_STREAM_FIELDS = ('destination', 'rtp_port')
# ONE ROW PER SERVICE, AND SIX SERVICES IS STILL ONE MACHINE. The dnssd hunter
# files a row per announced service; a Brother HL-L2405W announces `_http`,
# `_printer`, `_ipp`, `_ipp-tls`, `_ipps` and `_pdl-datastream` and is six rows.
# mDNS renames a colliding instance, so a hostname is unique on the link by the
# protocol's own rule -- two rows that agree on the host agree because they are
# one machine, which is a stated fact and not a resemblance. `build_capture_
# points.py` already makes this argument for the capture sheets; this is the
# same argument on the read path the Discovered panel uses.
FOLD_HOST_PROTOCOL = 'dnssd'
FOLD_HOST_FIELDS = ('mac', 'hostname')


def fold_normalise(text):
    """One spelling for two spellings of the same identifier.

    The bridge's deviceId and the panel's own key are sanitised by different
    code for different transports: `TCPIP::44.44.44.222::gpib7,4::INSTR` arrives
    as `…gpib7-4…`, and `Living-Room.local` is the folder `Living-Room_local`.
    Every separator is levelled so the two compare equal, and nothing else is
    touched -- this narrows to a comparison, never to a match.
    """
    return re.sub(r'_+', '_', re.sub(r'[^a-z0-9]', '_', str(text or '').strip().casefold())).strip('_')


def fold_bridge_target(device, by_protocol, root_of=None):
    """The device an nmos-bridge row is a re-export of, or None.

    None covers three different answers and the caller reports which: the row is
    not a bridged discovery (`APK:audio:HAL_Fader` is bare metal and the only
    sighting of it), the family is not on this list at all, or the reference is
    AMBIGUOUS.

    `root_of` is the fold in progress -- prefix to the group it has been put in
    so far. Several rows stating one identity are not ambiguous when the fold
    has ALREADY decided they are one device: the bridge names a dnssd host and
    the panel holds one row per service, so a reference to a six-service printer
    states six rows, and once THE HOST has merged those six the reference has
    exactly one device to land on. Without it the answer is still ambiguity,
    because picking one of six unrelated rows would be a guess wearing a fold's
    confidence.
    """
    if device['protocol'] != BRIDGE_PROTOCOL:
        return None, ''
    service = str(device['fields'].get('service') or '')
    if not service.startswith(BRIDGE_LABEL):
        return None, ''
    rest = service[len(BRIDGE_LABEL):]
    family, sep, stated = rest.partition(':')
    if not sep or not stated:
        # `APK:audio:HAL_Fader` is bare metal, not a reference to a hunter's
        # find. Silent rather than unresolved: there is no second row to fold it
        # onto and never was, so counting it as a failed fold would report a
        # backlog that does not exist.
        return None, ''
    family = FOLD_FAMILY_ALIAS.get(family, family)
    if family not in by_protocol:
        return None, 'no {} on this list'.format(family)
    want = fold_normalise(stated)
    if not want:
        return None, 'nothing to resolve'
    hits = []
    for candidate in by_protocol[family]:
        seen = [candidate['key']] + [candidate['fields'].get(f) for f in FOLD_IDENTITY_FIELDS]
        if any(fold_normalise(v) == want for v in seen if v):
            hits.append(candidate)
    if len(hits) == 1:
        return hits[0], ''
    if not hits:
        return None, 'no {} row states {}'.format(family, stated)
    # Several rows, one device: any member names the group, and `union` on it
    # reaches the same root as union on any other.
    if root_of is not None and len({root_of(h['prefix']) for h in hits}) == 1:
        return hits[0], ''
    return None, '{} {} rows state {}'.format(len(hits), family, stated)


def fold_devices(devices):
    """Sightings into devices. Returns (devices, refusals).

    The merged row keeps the PRIMARY sighting's prefix, so a console binding, a
    control topic and anything holding a device address across a reload all still
    resolve -- the fold removes rows from the list and moves nothing on the bus.
    A bridge re-export is never the primary: it is by construction a view of
    something else, and naming the view would hide the thing.
    """
    order = {device['prefix']: i for i, device in enumerate(devices)}
    parent = {device['prefix']: device['prefix'] for device in devices}

    def find(prefix):
        while parent[prefix] != prefix:
            parent[prefix] = parent[parent[prefix]]
            prefix = parent[prefix]
        return prefix

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb, key=lambda p: order[p])] = min(ra, rb, key=lambda p: order[p])

    by_protocol = {}
    for device in devices:
        by_protocol.setdefault(device['protocol'], []).append(device)

    # THE STREAM. Same group, same port, same session.
    streams = {}
    for device in devices:
        mark = tuple(str(device['fields'].get(f) or '').strip() for f in FOLD_STREAM_FIELDS)
        if all(mark):
            streams.setdefault(mark, []).append(device)
    for group in streams.values():
        for other in group[1:]:
            union(group[0]['prefix'], other['prefix'])

    # THE HOST. Same machine, however many services it announced.
    #
    # Restricted to dnssd, which is what keeps `mac` safe in here for the same
    # reason it is safe in FOLD_IDENTITY_FIELDS: `F0:EF:86:51:1A:FB` belongs to
    # the Garage speaker AND to `garagemahall`, the cast group it leads, and
    # those are two protocols and two separately drivable devices. Within one
    # hunter's tree a host is a host.
    #
    # THE SERVICE LIST IS NOT THROWN AWAY. Six announcements are six places to
    # put a probe and the capture sheet draws nine points on that printer; every
    # merged row stays in `sightings` and states its own `category`, which for
    # dnssd IS the service type. This trades a duplication for a fold, never for
    # an absence.
    hosts = {}
    for device in devices:
        if device['protocol'] != FOLD_HOST_PROTOCOL:
            continue
        for field in FOLD_HOST_FIELDS:
            # `first_field` rather than a bare read: `---` and `N/A` are how the
            # generated panels spell "this column was not filled in", and every
            # row that did not fill in a hostname is not one host.
            mark = fold_normalise(first_field(device['fields'], (field,)))
            if mark:
                hosts.setdefault((field, mark), []).append(device)
    for group in hosts.values():
        for other in group[1:]:
            union(group[0]['prefix'], other['prefix'])

    # THE STATED RE-EXPORT. After the host fold, so a reference naming a host
    # that offers several services resolves onto the one device those rows have
    # already become rather than being refused as ambiguous.
    bridged = set()
    refusals = []
    for device in devices:
        if device['protocol'] != BRIDGE_PROTOCOL:
            continue
        target, why = fold_bridge_target(device, by_protocol, find)
        if target is not None:
            bridged.add(device['prefix'])
            union(target['prefix'], device['prefix'])
        elif why:
            refusals.append({'prefix': device['prefix'],
                             'service': str(device['fields'].get('service') or ''),
                             'why': why})

    groups = {}
    for device in devices:
        groups.setdefault(find(device['prefix']), []).append(device)

    def primacy(device):
        # Not a re-export first, then something that can actually drive it, then
        # the richest row. The prefix last, so the answer never depends on the
        # order the walk happened to hand them over in.
        return (device['prefix'] in bridged, not device['console'],
                -len(device['fields']), device['prefix'])

    folded = []
    for root in sorted(groups, key=lambda p: order[p]):
        members = sorted(groups[root], key=primacy)
        primary = dict(members[0])
        primary['sightings'] = [{
            'prefix': m['prefix'], 'protocol': m['protocol'], 'panel': m['panel'],
            'console': m['console'], 'status': m['status'], 'last_seen': m['last_seen'],
            'address': m['address'],
            # WHICH ONE. The category leg of the topic, which for dnssd is the
            # announced service type. Stated rather than left to be parsed back
            # out of the prefix, because after THE HOST this is the only place a
            # reader can see that the six rows behind one printer were six
            # different services and not six sightings of the same one.
            'category': m['category'],
            # WHY this row is here, in the row itself. A sighting a reader
            # cannot get back to the wire from is a claim rather than a record.
            'via': 're-export' if m['prefix'] in bridged else 'announcement',
        } for m in sorted(members, key=lambda m: order[m['prefix']])]
        primary['heard_by'] = sorted({m['protocol'] for m in members if m['protocol']})
        # The union, by topic. A device driven over one protocol keeps its
        # surface when the row it was found on is no longer the row on screen.
        controls = list(primary['controls'])
        held = {c['topic'] for c in controls}
        for member in members[1:]:
            for control in member['controls']:
                if control['topic'] not in held:
                    held.add(control['topic'])
                    controls.append(control)
        primary['controls'] = controls
        primary['console'] = primary['console'] or next(
            (m['console'] for m in members if m['console']), None)
        # THE API SURVIVES THE FOLD, for the reason the controls do. Primacy is
        # decided on whether a row can be driven and how full it is, not on
        # whether it happened to carry a model string: the mDNS sighting of an
        # instrument names a hostname and the VISA sighting of the same box
        # names `34401A`, and which of the two wins primacy is an accident of
        # the walk. If any member resolved to a library API, the device has it.
        if not primary['api'].get('known'):
            for member in members[1:]:
                if member['api'].get('known'):
                    primary['api'] = member['api']
                    primary['model'] = primary['model'] or member['model']
                    break
        # STATUS AND LAST SEEN STAY THE PRIMARY'S and are not reconciled. Two
        # sightings of one device disagreeing about when it was last heard is a
        # fact about the two hunters' cadences; picking the newer would print a
        # freshness the primary's own protocol never observed. Every sighting
        # carries its own pair above.
        folded.append(primary)
    return folded, refusals


def device_consoles_source():
    """The console tree this process may walk.

    A Device Consoles display that names `"panels"` is drawn by the devices
    themselves off the bus (OS/Apps/Frames/bus-panels), so its own walk is empty
    and the consoles are `device_panels`' mirror of what is presented right now.
    """
    manifest = read_manifest(os.path.join(OS_ROOT, DEVICE_CONSOLES_FOLDER))
    if manifest.get('panels') and device_panels is not None:
        return device_panels.PANELS.consoles()
    return display_source(DEVICE_CONSOLES_FOLDER, manifest)


def discovered_devices():
    """Every addressable discovered device, with whatever will drive it.

    Cached on a fingerprint of both trees -- see `_DEVICES`.
    """
    discovered = display_source(DISCOVERED_FOLDER, read_manifest(
        os.path.join(OS_ROOT, DISCOVERED_FOLDER)))
    consoles = device_consoles_source()

    fingerprint = device_tree_fingerprint((discovered, consoles))
    if _DEVICES['fingerprint'] == fingerprint and _DEVICES['report'] is not None:
        return _DEVICES['report']

    index = device_console_index(consoles)
    found = {'rows': {}, 'skipped': 0}
    for base, _dirs, files in os.walk(discovered):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            path = os.path.join(base, name)
            panel = load_json_file(path, None)
            if panel is None:
                continue
            device_rows_in(panel, os.path.relpath(path, discovered), found)

    devices = []
    for prefix in sorted(found['rows']):
        entry = found['rows'][prefix]
        row = entry['row']
        proto, category, key = device_identity(prefix)
        console = index.get(prefix)
        model = str(row.get('model') or '').strip()
        devices.append({
            'prefix': prefix,
            'protocol': proto,
            'category': category,
            'key': key,
            'name': first_field(row, DEVICE_NAME_KEYS) or key,
            'address': first_field(row, DEVICE_ADDRESS_KEYS),
            # THE PORT, AND WHAT ANSWERS ON IT. A box is found at a port --
            # `GPIB #10`, `VXI-11 (:111)`, a serial device node -- and the
            # instant it is found, the command surface it answers there is
            # known, because the model it declared names a file in the library.
            # Carried on every device, every time the list is read, so that
            # "discovered" and "addressable" are never two separate questions.
            'port': str(row.get('port') or '').strip(),
            'resource': str(row.get('resource') or '').strip(),
            'model': model,
            'manufacturer': str(row.get('manufacturer') or '').strip(),
            'api': instrument_api_for(model),
            'status': str(row.get('status') or row.get('_row_state') or '').strip(),
            'last_seen': str(row.get('last_seen') or '').strip(),
            'mac': str(row.get('mac') or '').strip(),
            'panel': entry['panel'],
            'console': console['frame'] if console else None,
            # Ordered as the console declares them, which is the order somebody
            # laid the surface out in -- transport before session, not alphabetical.
            'controls': list(console['controls'].values()) if console else [],
            'fields': {k: v for k, v in row.items() if not k.startswith('_')},
        })

    sightings = len(devices)
    devices, refusals = fold_devices(devices)

    report = {
        'devices': devices,
        'count': len(devices),
        'controllable': sum(1 for d in devices if d['controls']),
        # Rows that named no topic prefix: the roll-up panels and the agent
        # status tables. Reported rather than dropped in silence.
        'skipped': found['skipped'],
        # What the fold did, so the count on screen can be explained without
        # re-deriving it. `sightings` is the number of rows the trees hold;
        # `folded` is how many of them were a second view of a device already
        # on the list. `unresolved` is the reference this could not settle --
        # reported, never guessed at. See `fold_devices`.
        'sightings': sightings,
        'folded': sightings - len(devices),
        'unresolved': refusals,
        # HOW MANY OF THEM CAN BE TOLD WHAT TO DO, and the models that could
        # not be. `unknown_models` is the work list for the instrument library:
        # every name here is a box on the bench answering commands nobody has
        # written down yet. Kept as names rather than a count, because a count
        # cannot be acted on.
        'with_api': sum(1 for d in devices if d['api'].get('known')),
        'unknown_models': sorted({d['model'] for d in devices
                                  if d['model'] and not d['api'].get('known')}),
        'at': int(time.time()),
    }
    _DEVICES['fingerprint'] = fingerprint
    _DEVICES['report'] = report
    return report


def device_control_topics():
    """topic -> the control that declared it. The whitelist for a command."""
    topics = {}
    for device in discovered_devices()['devices']:
        for control in device['controls']:
            topics.setdefault(control['topic'], (device, control))
    return topics


def device_command(payload):
    """Publish one control value on a device's own topic, as (body, status).

    A COMMAND MAY ONLY GO WHERE A CONSOLE ALREADY POINTS. The topic is looked up
    in the index built above rather than taken from the caller, so this endpoint
    cannot be used to publish anywhere on the bus -- the reachable set is
    exactly the controls a generated console declares, and it shrinks when a
    device stops being found. Retention is taken from the same declaration for
    the same reason: which topics may hold a value is not the caller's to decide.
    """
    topic = str(payload.get('topic') or '').strip()
    if not topic:
        return {'error': 'no topic — nothing to publish'}, 400
    if 'value' not in payload:
        return {'error': 'no value — a control publishes a value, even a press'}, 400

    known = device_control_topics().get(topic)
    if not known:
        return {'error': f'no discovered device declares this control: {topic}'}, 404
    device, control = known

    try:
        import paho.mqtt.publish as mqtt_publish
    except ImportError:
        return {'error': 'paho-mqtt is not installed, so nothing can be published'}, 501

    # The envelope the widget engine publishes and the agents already parse
    # (`{"value": …}`); `full_id` marks the origin and is stamped here as this
    # server rather than a browser session, because that is what it was.
    body = json.dumps({'value': payload['value'], 'full_id': 'APKOS_HTTP'})
    try:
        mqtt_publish.single(topic, body, retain=control['retain'],
                            hostname=POKE_BROKER_HOST, port=MQTT_DEFAULT_PORT,
                            keepalive=5, client_id='apkos-device-command')
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return {'error': f'broker did not take the command: {err}',
                'topic': topic}, 502

    return {'published': True, 'topic': topic, 'value': payload['value'],
            'retained': control['retain'], 'control': control['label'],
            'device': device['name'], 'at': int(time.time())}, 200


PIPELINE_FILE = os.path.join(OS_ROOT, 'system', 'pipeline.json')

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
    # A folder whose page has to be BUILT: `"app": "APK:SPOG/index.htm"` names
    # the built copy under the portal, as an OS web display's `app` does
    # (list_displays). `entry` stays the source page the walk found -- a Vite
    # index that loads /src/app/main.ts and cannot run statically -- and the
    # Launch Pad frames `app` instead (OS.projectAppUrl), so a TypeScript
    # project opens its build rather than its source.
    # Only a PORTAL path (`APK:...`) is carried: a soft app that wrote its
    # page folder-relative (`"app": "index.html"`) already has it as `entry`,
    # and `../index.html` from the shell would be some other page.
    # LOOSE-web-osapi-the-launch-pads.
    app = manifest.get('app')
    if isinstance(app, str) and app.strip().startswith('APK:'):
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


# --------------------------------------------------------------------------
# Protocol config.ini
# --------------------------------------------------------------------------

# Every bridge keeps its settings in its own crate. Since the pod-repo split that
# crate is its own stack -- `APK:PODS/POD:APK_THICK/APK:plugin:<NAME>/SRC/config.ini`,
# or `APK:lib:<NAME>/SRC/` for the libraries -- and before it was
# <ComProtocols>/Protocol-<proto>/config.ini. The Protocols window reads them over
# /api/config and republishes them, retained, to APK.audio/System/Config/<proto>.
# Without this route the fetch falls through to the static handler below and comes
# back as the 404 page -- an HTML document the panel then tries to parse as JSON,
# which is why every tab says "Unexpected token '<'" whether or not its protocol
# is running.
#
# This constant is the only thing that names the directory, and the name carries a
# COLON. When it resolves to nothing, `protocol_crate` returns None for all 22
# crates that have a config.ini and every protocol tab gets a 404 that looks like
# an unimplemented bridge. Verify this path exists before trusting a 404 here.
COMPROTOCOLS_ROOT = os_roots.POD_ROOT

# The stack kinds whose SRC/ is a crate with a config.ini: `APK:<kind>:<NAME>`.
# Matched on the folded NAME, exactly as the legacy walk below matches its token.
PROTOCOL_STACK_KINDS = ('plugin', 'lib')

# The token in the panel JSON is lower case (`dnssd`, `smpte2138`); some crate
# folders are not (`Protocol-AVB-Milan`, `Protocol-Dante`). Match on the folded
# name so the panel never has to know how a folder was capitalised.
#
# AND MATCH THE SUFFIX, NOT THE PREFIX. The protocol token after the first
# separator is the half that has never moved; the half in front has been renamed
# three times, and each time a prefix match emptied this route for every crate at
# once with no error -- see the note above `COMPROTOCOLS_ROOT`. This is the same
# rule `orchestrator/src/broker.rs` states at `protocol_token`, and the two are
# read against each other on every bench: a kind one of them knows and the other
# does not is a crate whose tab 404s while its config is on the bus.
#
# BOTH SEPARATORS. The 2026-09-04 flatten moved four kinds onto `:` and left the
# rest on `-`, and this route knew only `-` until 2026-09-07 -- so `Audio:Dante`,
# `CLOCK:PTP` and the five `Discovery:*` crates answered 404 here the whole time
# while the orchestrator published their configs quite happily. The FIRST
# separator, because `Protocol-AVB-Milan` is one module named `AVB-Milan`.
#
# Current spellings win over legacy ones, and that tie-break is DEFENSIVE RATHER
# THAN LOAD-BEARING (PLAN-267.01). `apkaudio-MacLookup/` is gone from disk, but
# `apkaudio-maclookup` bakes its cache path in at compile time
# (`env!("CARGO_MANIFEST_DIR")`) and calls `create_dir_all` before writing, so any
# Rust binary still linked against an old rlib RECREATES the legacy folder the
# next time it learns a vendor. A legacy directory here is a running process's
# droppings, not a crate, and must never be answered with while a current
# spelling exists.
PROTOCOL_KINDS = ('protocol', 'discovery', 'audio', 'clock', 'apkaudio', 'oacom')
LEGACY_PROTOCOL_KINDS = ('apkaudio', 'oacom')

# How deep below the node a crate may sit. The node root is 1; a GROUP folder --
# `Protocol/`, `AUDIO/`, `CLOCK/` -- puts its crates at 2; `Vendors/<vendor>/`
# puts them at 3. A flat listdir was right until 2026-09-04 and wrong twice
# after it, both times SILENTLY: a group move leaves a directory that reads
# exactly like a directory which never held a crate.
PROTOCOL_CRATE_DEPTH = 3


def protocol_token(entry):
    """The protocol a crate folder is for, or (None, None) if it is not one."""
    cut = min((i for i, c in enumerate(entry) if c in '-:'), default=-1)
    if cut < 1 or cut == len(entry) - 1:
        return None, None
    kind = entry[:cut].lower()
    if kind not in PROTOCOL_KINDS:
        return None, None
    return kind, entry[cut + 1:]


def protocol_crate(proto):
    """Absolute path of the bare-metal crate for `proto`, or None."""
    wanted = proto.lower()
    if not os.path.isdir(COMPROTOCOLS_ROOT):
        return None

    # One stack, one crate: `PLUGIN.DANTE/SRC` (or the older `APK:plugin:DANTE`)
    # answers `dante`.
    for entry in sorted(os.listdir(COMPROTOCOLS_ROOT)):
        kind, _, token = entry.removeprefix('APK:').replace(':', '.').partition('.')
        if kind.lower() in PROTOCOL_STACK_KINDS and token.lower() == wanted:
            crate = os.path.join(COMPROTOCOLS_ROOT, entry, 'SRC')
            if os.path.isfile(os.path.join(crate, 'config.ini')):
                return crate

    legacy = None
    frontier = [(COMPROTOCOLS_ROOT, 1)]
    while frontier:
        directory, depth = frontier.pop(0)
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            continue
        for entry in entries:
            folder = os.path.join(directory, entry)
            if not os.path.isdir(folder):
                continue
            kind, token = protocol_token(entry)
            if kind is None:
                # Not a crate: a GROUP, and the crates are inside it.
                if depth < PROTOCOL_CRATE_DEPTH:
                    frontier.append((folder, depth + 1))
                continue
            if token.lower() != wanted:
                continue
            if kind not in LEGACY_PROTOCOL_KINDS:
                return folder
            if legacy is None:
                legacy = folder
    return legacy


def protocol_config(proto):
    """Read one crate's config.ini into {section: {key: value}}."""
    if not proto or not re.match(r'^[a-z0-9][a-z0-9_.-]*$', proto):
        return {'ok': False, 'error': f'not a protocol token: {proto}'}, 400

    folder = protocol_crate(proto)
    if not folder:
        return {'ok': False, 'error': f'no crate for protocol: {proto}'}, 404

    path = os.path.join(folder, 'config.ini')
    rel = os.path.relpath(path, REPO_ROOT)
    if not os.path.isfile(path):
        return {'ok': False, 'error': f'no config.ini in {os.path.basename(folder)}'}, 404

    parser = configparser.ConfigParser()
    # Keys are read by name on the bus (`topic_listen`, not `Topic_Listen`),
    # so keep them exactly as the file spells them.
    parser.optionxform = str
    try:
        with io.open(path, 'r', encoding='utf-8') as fh:
            parser.read_file(fh)
    except (configparser.Error, OSError) as exc:
        return {'ok': False, 'error': f'{rel}: {exc}'}, 500

    config = {name: dict(parser.items(name)) for name in parser.sections()}
    defaults = dict(parser.defaults())
    if defaults:
        config['DEFAULT'] = defaults
    return {'ok': True, 'proto': proto, 'path': rel, 'config': config}, 200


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

# Both spellings of the frame host, for the same reason.
FRAME_HOST_URLS = ('/FrontEnd/apkos-frame-host.html',
                   '/engine/apkos-frame-host.html')


# --------------------------------------------------------------------------
# DockTor, reached through this server rather than beside it
# --------------------------------------------------------------------------
# The manager is a whole second server -- `APK:PODS/POD.manager/MANAGER.Docktor/bin/K8:runner.py`,
# running in the `DockTor` container -- and the shell frames it as a
# `web` display. It is proxied rather than framed at its own address, for three
# reasons, any one of which is on its own enough:
#
#   · IT IS PUBLISHED ON LOOPBACK. `127.0.0.1:8765` is reachable from the
#     machine running docker and from nowhere else. The shell is meant to be
#     opened from a bench, and a bench is a different machine, so an iframe
#     pointed straight at 8765 is blank everywhere except the one desk.
#   · MIXED CONTENT. This server serves https when a certificate is present
#     (TLS_DIRECTORY), and a browser will not load an http frame inside an https
#     page. It fails silently -- no request, no status, an empty rectangle.
#   · ONE ORIGIN IS ONE ORIGIN. Same-origin is what lets the frame keep its
#     cookies, its EventSource and its POSTs without a CORS negotiation that the
#     manager, which sets no CORS header at all, would lose.
#
# WHAT THIS DOES NOT ADD IS AUTHENTICATION. The manager's own `serve()` says it:
# an API with no auth that can stop and rebuild the bench wants an
# authenticating proxy in front of it. This is not that one. It is a transport,
# and the gate in front of it is the shell's service ladder -- client side, on
# the same honour footing as every other privilege in this OS. Binding this
# server anywhere but loopback therefore hands the whole docker bench to
# whoever can reach it, exactly as `--host` already warns.
MANAGER_MOUNT = '/manager/'

# The address the manager answers on, overridable because the port is the
# container's to choose: docker-compose.manager.yml publishes it and
# APK_MANAGER_PORT names it there. Spelled once, here.
MANAGER_ORIGIN = os.environ.get('APK_MANAGER_ORIGIN', 'http://127.0.0.1:8765').rstrip('/')

# Two timeouts, because the manager has two kinds of route. Every /api read and
# every verb answers in one go; `/api/stream` is Server-Sent Events and answers
# for as long as the tab is open, sending a keepalive comment every 15 seconds.
# One timeout covering both would either cut the log stream off mid-rebuild or
# leave a hung read holding a thread for a minute.
MANAGER_TIMEOUT_S = 20
MANAGER_STREAM_TIMEOUT_S = 45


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
    server_version = 'APK-OS/1.0'

    # -- helpers -----------------------------------------------------------
    def send_json(self, payload, status=200):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    # The Network display's prefix, and the one place its absence is answered.
    #
    # `API_BASE` in APK:Softapps/Networking/Switch/js/state.js is the other half
    # of this string. 501 and not 404: the route exists, the module behind it did
    # not import, and the two are different problems for whoever is reading the
    # console.
    NETGEAR_MOUNT = '/api/netgear/'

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
        self.end_headers()
        self.wfile.write(body)

    def send_chime_wav(self):
        sample_rate = 44100
        duration = 1.0
        freq = 880.0
        num_samples = int(sample_rate * duration)
        raw_pcm = bytearray()
        for i in range(num_samples):
            t = i / sample_rate
            env = math.exp(-3.0 * t)
            val = int(32767 * 0.5 * env * math.sin(2.0 * math.pi * freq * t))
            raw_pcm.extend(struct.pack('<h', max(-32768, min(32767, val))))

        header = bytearray()
        header.extend(b'RIFF')
        header.extend(struct.pack('<I', 36 + len(raw_pcm)))
        header.extend(b'WAVEfmt ')
        header.extend(struct.pack('<I', 16))
        header.extend(struct.pack('<H', 1))
        header.extend(struct.pack('<H', 1))
        header.extend(struct.pack('<I', sample_rate))
        header.extend(struct.pack('<I', sample_rate * 2))
        header.extend(struct.pack('<H', 2))
        header.extend(struct.pack('<H', 16))
        header.extend(b'data')
        header.extend(struct.pack('<I', len(raw_pcm)))
        body = bytes(header + raw_pcm)

        total_len = len(body)
        range_header = self.headers.get('Range')
        start, end = 0, total_len - 1
        status_code = 200
        if range_header and range_header.startswith('bytes='):
            try:
                r_spec = range_header.split('=', 1)[1].split('-')
                start = int(r_spec[0]) if r_spec[0] else 0
                end = int(r_spec[1]) if r_spec[1] else total_len - 1
                status_code = 206
            except ValueError:
                pass
        start = max(0, min(start, total_len - 1))
        end = max(start, min(end, total_len - 1))
        chunk = body[start:end+1]
        self.send_response(status_code)
        self.send_header('Content-Type', 'audio/wav')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(len(chunk)))
        if status_code == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{total_len}')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(chunk)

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

    # -- DockTor, relayed ------------------------------------
    #
    # Everything under MANAGER_MOUNT is the manager's, path for path: the client
    # at `/manager/`, its two files beside it, and its whole `/api` under
    # `/manager/api/`. Nothing is rewritten in flight -- the manager's own client
    # asks for its assets and its API RELATIVE to the page it was served from,
    # which is what makes it mountable under a prefix at all. If a request here
    # ever needs its body edited on the way past, the fix belongs in the manager's
    # client, not in a rewriting proxy: a proxy that edits HTML is a second copy
    # of the client that nobody can test.

    def manager_target(self, path):
        """The manager URL for one of our mounted paths, or None.

        The tail is passed through exactly as it arrived, still percent-encoded:
        `/api/container/<name>` carries container names, the manager unquotes
        them itself, and quoting an already-quoted name asks after a container
        called `Storage%2DBroker`."""
        if not path.startswith(MANAGER_MOUNT):
            return None
        return MANAGER_ORIGIN + '/' + path[len(MANAGER_MOUNT):]

    def manager_unreachable(self, path, problem):
        """The manager is not answering -- said in the caller's own language.

        503, never 404. A 404 here would be a claim about a route, and the route
        is fine; what is down is the container behind it. The shell's web display
        only replaces a frame on 404 or 410 (Apps/Web/mount-web-app), so this
        page is what the window shows, which is the point of writing it out."""
        reason = str(problem) or problem.__class__.__name__
        if path.startswith(MANAGER_MOUNT + 'api/'):
            return self.send_json(
                {'ok': False,
                 'error': f'DockTor is not answering on '
                          f'{MANAGER_ORIGIN} — {reason}'}, 503)
        body = (
            '<!doctype html><meta charset="utf-8">'
            '<title>DockTor — not answering</title>'
            '<style>body{margin:0;display:flex;align-items:center;'
            'justify-content:center;height:100vh;background:#121212;color:#888;'
            'font:13px/1.9 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,'
            'sans-serif;text-align:center}div{max-width:44em;padding:2em}'
            'strong{color:#f4902c;display:block;font-size:18px;margin-bottom:1em}'
            'code{color:#f4902c;background:rgba(0,0,0,.4);padding:2px 7px;'
            'border-radius:3px}</style>'
            '<div><strong>DockTor is not answering.</strong>'
            f'This shell relays it from <code>{MANAGER_ORIGIN}</code>, which said: '
            f'<code>{reason}</code>.<br><br>'
            'It runs in the <code>DockTor</code> container. Start it with'
            '<br><br><code>./"APK:PODS/APK:Docktor/SRC/APK.audio:mount.sh"</code>'
            '<br><br>or run it on the host with<br><br>'
            '<code>python3 "APK:PODS/POD.manager/MANAGER.Docktor/bin/K8:runner.py" serve</code>'
            '</div>').encode('utf-8')
        self.send_response(503)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def proxy_to_manager(self, path, query, body=None):
        """Relay one request to the manager and its answer back.

        A HEAD arrives here as the GET it is routed as, and HeadSink drops the
        body on the way out -- so the manager is never sent a method its own
        handler would have to grow a case for."""
        url = self.manager_target(path) + (f'?{query}' if query else '')
        method = 'POST' if body is not None else 'GET'
        request = urllib.request.Request(url, data=body, method=method)
        # Only the headers that change the ANSWER. Hop-by-hop headers, Host and
        # Content-Length are the transport's to set, and forwarding a stale
        # Content-Length onto a body urllib is re-framing is how a POST hangs.
        for header in ('Content-Type', 'Accept'):
            value = self.headers.get(header)
            if value:
                request.add_header(header, value)

        streaming = path == MANAGER_MOUNT + 'api/stream'
        timeout = MANAGER_STREAM_TIMEOUT_S if streaming else MANAGER_TIMEOUT_S
        try:
            upstream = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as answer:
            # The manager's own 4xx is an answer, not a failure: it carries the
            # JSON the client is waiting to parse.
            upstream = answer
        except (urllib.error.URLError, OSError) as problem:
            return self.manager_unreachable(path, problem)

        content_type = upstream.headers.get('Content-Type',
                                            'application/octet-stream')
        with upstream:
            if 'text/event-stream' in content_type:
                return self.relay_manager_stream(upstream, content_type)
            payload = upstream.read()
            self.send_response(upstream.status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(payload)

    def relay_manager_stream(self, upstream, content_type):
        """The log stream, held open and flushed line by line.

        FLUSHED, not buffered. Server-Sent Events are only live if each event
        leaves as it arrives; a buffer here would deliver a rebuild's whole log
        at the end of the rebuild, which is the one moment it stops being worth
        watching. Read small and write straight through.

        The socket timeout is the manager's 15-second keepalive plus room. A
        stream that goes quiet past that is dropped rather than held, and
        EventSource reconnects on its own -- see the client's `openStream`."""
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        # read1, not read: `read(n)` fills its buffer before returning, so it
        # would hold every event until 64 KB of log had accumulated. read1
        # returns what one socket read produced, which is one event.
        read = getattr(upstream, 'read1', None) or (lambda n: upstream.read(1))
        try:
            while True:
                chunk = read(65536)
                if not chunk:
                    return
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            # The tab closed, or the manager went away. Either way there is
            # nobody to tell.
            return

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

    def do_GET(self):
        path, qs = self.query()

        # Ahead of every route below, because the manager owns this whole prefix
        # and `/manager/api/...` must not fall into the `/api/` table above it.
        if path == MANAGER_MOUNT.rstrip('/'):
            # The client asks for its assets relative to the page, so the
            # trailing slash is not cosmetic: without it `manager.css` resolves
            # to `/manager.css` at the OS root and the page loads unstyled.
            self.send_response(301)
            self.send_header('Location', MANAGER_MOUNT)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if path.startswith(MANAGER_MOUNT):
            return self.proxy_to_manager(
                path, urllib.parse.urlparse(self.path).query)

        if path == '/' or path == '/index.html':
            return self.send_file(os.path.join(OS_ROOT, 'index.html'))

        if path == '/api/time':
            return self.send_json(server_time())

        if path == '/api/documents':
            schema = document_schema()
            if schema is None:
                # 503, not 200-with-nothing. A reader cannot tell an empty graph
                # from an absent schema, and the two mean opposite things.
                return self.send_json(
                    {'error': 'the document schema is missing or unreadable',
                     'file': os.path.relpath(DOCUMENTS_FILE, REPO_ROOT)}, 503)
            ledger = load_json_file(LEDGER_FILE, {'documents': []})
            return self.send_json({'types': schema.get('types', {}),
                                   'envelope': schema.get('envelope', {}),
                                   'documents': ledger.get('documents', [])})

        if path == '/api/netbox/config' or path == '/api/netbox':
            # NO TOKEN IS WRITTEN HERE, AND NO WRITE TOKEN LEAVES THIS PROCESS.
            #
            # This route answers anyone who can reach the port, so whatever it
            # returns is handed to every visitor. It used to fall back to a
            # token committed in source and return it as `token`, `readToken`
            # AND as the write token -- a checkout with no `.env` gave every
            # browser write access to NetBox. Now an unset NETBOX_API_TOKEN says so with
            # `null`, and netbox-client.js tells the operator "no token
            # configured" instead of quietly using a key nobody chose.
            #
            # The environment's token is the bench's READ key. A write token is
            # something an operator pastes into their own browser (the prompt in
            # netbox-client.js); there is no server-side write route, and until
            # there is one, writes do not go through this server at all.
            netbox_url = os.environ.get('NETBOX_URL', 'http://127.0.0.1:8082')
            user_token = os.environ.get('NETBOX_API_TOKEN') or None
            return self.send_json({
                'address': netbox_url,
                'token': user_token,
                'status': 'ok' if user_token else 'no token configured'
            })

        if path == '/api/config':
            payload, status = protocol_config(
                (qs.get('proto') or [''])[0].strip().lower())
            return self.send_json(payload, status)

        if path == '/api/health':
            # WHO IS ANSWERING ON THIS PORT, AND OUT OF WHICH CHECKOUT.
            #
            # Exists for the bind guard in `main()`: a second launch asks this
            # of whoever already holds the port, and defers only if the answer
            # is an APK:OS. Deliberately the cheapest route on the server --
            # no disk walk, no display scan -- because it is called on a
            # failure path under a 1.5s timeout by a process about to exit.
            #
            # `repository_root` is the field that earns its place. A root that
            # is not this checkout says the incumbent is the CONTAINER, which
            # is the whole answer to "why is one already up" and stops somebody
            # hunting a stray process on their own bench.
            return self.send_json({
                'component': 'APK:OS',
                'repository_root': REPO_ROOT,
                'portal_root': PORTAL_ROOT,
                'pid': os.getpid(),
            })

        if path == '/api/displays':
            return self.send_json({'displays': list_displays()})

        if path == '/api/network/candidates':
            # DELIBERATELY NOT UNDER /api/netgear/. A candidate has no vendor —
            # it is an interface with a carrier and a guess about the far end,
            # and the far end is as likely to be a TRENDnet, a router or an
            # access point as an M4350 (PLAN-453.01). Putting it behind the one
            # vendor's prefix is how the next vendor ends up with nowhere to be
            # listed, which is that plan's whole fault.
            if not network_candidates:
                return self.send_json(
                    {'error': 'the candidates module is not available'}, 501)
            return self.send_netgear(network_candidates.list_candidates())

        route = self.netgear_route(path)
        if route is not None:
            if not netgear_switches:
                return self.send_json(
                    {'error': 'the netgear module is not available'}, 501)
            if route == 'switches':
                return self.send_netgear(netgear_switches.list_inventory())
            if route == 'pushlog':
                return self.send_netgear(netgear_switches.pushlog())
            return self.send_json({'error': f'no such netgear route: {route}'}, 404)

        if path == '/api/search':
            # The footer's search box, and the only reader. Built on the first
            # ask and held, because the walk reads every frame in the tree --
            # see search_index. `&rebuild=1` is how a folder added since boot
            # becomes findable without restarting the server.
            rebuild = (qs.get('rebuild') or ['0'])[0] not in ('0', '', 'false')
            return self.send_json(search_answer(rebuild))

        if path == '/api/tree':
            folder_name = (qs.get('display') or [''])[0]
            # The display may have said its frames live somewhere else.
            folder = frame_root(folder_name)
            if not folder:
                return self.send_json({'error': f'no such display: {folder_name}'}, 404)
            # `?content=0` asks for the listing alone. Anything else — absent,
            # empty, '1' — keeps the inlined bodies, because every reader that
            # exists today expects them and a default that changes under a
            # cached page is a blank shell with no error in it.
            inline = (qs.get('content') or ['1'])[0] not in ('0', 'false', 'no')
            return self.send_json(build_tree(folder, folder_name, inline))

        if path == '/api/frame':
            # One frame, by the path /api/tree already gave for it. This is the
            # route that lets the tree stop being 2.5 MB: a listing plus this is
            # the same information, paid for a tab at a time.
            #
            # NOT /api/file: that one answers TEXT from a different root, caps
            # at 2 MB and has no idea what a display is. This answers parsed
            # JSON from the display's own frame root, so the caller hands the
            # widget engine what it got.
            folder_name = (qs.get('display') or [''])[0]
            folder = frame_root(folder_name)
            if not folder:
                return self.send_json({'error': f'no such display: {folder_name}'}, 404)
            rel = frame_relative(folder_name, (qs.get('path') or [''])[0])
            if not rel or not rel.endswith('.json') or not is_frame_entry(
                    posixpath.basename(rel)):
                return self.send_json({'error': f'not a frame: {rel}'}, 400)
            target = safe_join(folder, rel)
            if not target:
                return self.send_json({'error': 'path escapes the frame root'}, 403)
            if not os.path.isfile(target):
                return self.send_json({'error': f'no such frame: {rel}'}, 404)
            try:
                with open(target, 'r', encoding='utf-8') as fh:
                    content = json.load(fh)
            except (OSError, ValueError) as exc:
                return self.send_json({'path': rel, 'error': str(exc)}, 500)
            return self.send_json({'display': folder_name,
                                   'path': posixpath.join(folder_name, rel),
                                   'content': content})

        if path == '/api/big-picture':
            # 06a's document of record, and the digest a save has to quote back.
            # An absent file answers an empty sheet rather than 404 — see
            # read_big_picture.
            sheet = read_big_picture()
            return self.send_json({'sheet': sheet,
                                   'digest': file_digest(BIG_PICTURE_FILE)})

        if path == '/api/devices':
            # What answered, joined to what will drive it. Cached on a
            # fingerprint of both trees, so asking twice costs two stat
            # walks rather than two re-reads of 2.4 MB of frames.
            return self.send_json(discovered_devices())

        if path == '/api/discovery/sweep':
            # The same state the sweep retains on SWEEP_TOPIC. Served over HTTP
            # too because a shell with no broker connection still has to be able
            # to say when the rows it is showing were last checked — a countdown
            # that stops because MQTT dropped is worse than no countdown.
            if not discovery_sweep:
                return self.send_json({'error': 'the sweep module is not available',
                                       'state': 'stopped'}, 501)
            return self.send_json(discovery_sweep.status())

        if path in ('/chime.wav', '/api/chime.wav'):
            return self.send_chime_wav()

        if path == '/api/chime':
            # State plus the roll call itself, because the interesting half of
            # this is WHO. A console that declares a beeper its model's table
            # cannot trigger draws a button that has never worked, and `silent`
            # is the only place that is visible; `&roster=0` drops it for a
            # panel that only wants the countdown.
            if not hour_chime:
                return self.send_json({'error': 'the chime module is not available',
                                       'state': 'stopped'}, 501)
            answer = hour_chime.status()
            if (qs.get('roster') or ['1'])[0] not in ('0', '', 'false'):
                roll = hour_chime.roster()
                answer['roster'] = roll
                # The generators are the half of the roll call that is held OUT
                # of the beep, and the roll call alone does not say what would
                # reach them instead. `signal_program` is the written, unarmed
                # NRC program -- topics, instants, what it would not put back --
                # and it is served here rather than on an endpoint of its own
                # because a reader who has the roster needs it in the same
                # breath: the two answer one question. Derived from the roll
                # already computed, not a second walk.
                answer['signal'] = hour_chime.signal_program(roll)
            return self.send_json(answer)

        if path == '/api/device/groups':
            # Derived on every read rather than cached. It is two directory
            # walks over files the sweep rewrites only when something moved,
            # and a group sheet that is one sweep stale is exactly the thing
            # this display exists to stop being.
            if not device_groups:
                return self.send_json({'error': 'the groups module is not available'}, 501)
            return self.send_json(device_groups.groups())

        if path == '/api/apps':
            return self.send_json(project_apps())

        if path == '/api/os/modules':
            return self.send_json(os_modules())

        if path == '/api/os/sound-modules':
            return self.send_json(sound_modules())

        if path == '/api/komands':
            return self.send_json(komand_skills())

        if path in ('/api/instrument/status', '/api/instrument/gui'):
            if not instrument_page:
                return self.send_json({'error': 'the instrument page module is not available'}, 501)
            if path.endswith('/status'):
                return self.send_json(instrument_page.status(
                    (qs.get('protocol') or [''])[0], (qs.get('resource') or [''])[0],
                    (qs.get('model') or [''])[0]))
            body = instrument_page.gui_html(qs).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
            return

        if path in ('/api/instrument/api', '/api/device/api', '/api/instruments/api',
                    '/api/instrument', '/api/instruments') or \
           path.startswith('/api/instrument/') or path.startswith('/api/instruments/') or \
           path.startswith('/api/device/'):
            prefix = None
            for pfx in ('/api/instrument/', '/api/instruments/', '/api/device/'):
                if path.startswith(pfx):
                    prefix = pfx
                    break

            sub = path[len(prefix):].strip('/') if prefix else ''
            parts = [p for p in sub.split('/') if p]

            if not parts or parts == ['api']:
                model = (qs.get('model') or [''])[0]
                family = (qs.get('family') or [''])[0]
                body, code = device_api(model, family)
                return self.send_json(body, code)

            family = None
            model = None
            action = None
            command = None

            if len(parts) == 1:
                p0 = parts[0]
                if p0.endswith('.api.json'):
                    model = p0[:-9]
                else:
                    model = p0
            elif len(parts) == 2:
                p0, p1 = parts[0], parts[1]
                idx = instrument_api_index()
                if p0.upper() in idx:
                    model = p0
                    action = p1
                else:
                    family = p0
                    if p1.endswith('.api.json'):
                        model = p1[:-9]
                    else:
                        model = p1
            elif len(parts) == 3:
                family, model, action = parts[0], parts[1], parts[2]
            elif len(parts) >= 4:
                family, model, action, command = parts[0], parts[1], parts[2], parts[3]

            if not action or action.endswith('.api.json'):
                body, code = device_api(model, family)
                return self.send_json(body, code)

            if action == 'health':
                body, code = device_api(model, family)
                if code != 200:
                    return self.send_json(body, code)
                return self.send_json({
                    'ok': True,
                    'model': body.get('model', model),
                    'family': body.get('family', family),
                    'status': 'online',
                    'health': 'healthy'
                })

            idx = instrument_api_index()
            found = idx.get(str(model).strip().upper()) if model else None
            if found and os.path.isfile(os.path.join(os.path.dirname(found['path']), action)):
                return self.send_file(os.path.join(os.path.dirname(found['path']), action))

            if action in ('nab', 'get', 'set', 'rig', 'do'):
                body, code = device_api(model, family)
                if code != 200:
                    return self.send_json(body, code)
                endpoints = body.get('endpoints', {})
                cmd_def = endpoints.get(action, {}).get(command) if command else None
                return self.send_json({
                    'ok': True,
                    'model': body.get('model', model),
                    'family': body.get('family', family),
                    'verb': action,
                    'command': command,
                    'endpoint': cmd_def
                })

            return self.send_json({'error': f'no such instrument endpoint: {path}'}, 404)

        if path == '/api/engine/scripts':
            return self.send_json({'scripts': engine_scripts(),
                                   'available': os.path.isdir(ENGINE_ROOT)})

        if path == '/api/fs':
            rel = (qs.get('path') or [''])[0]
            root_key = (qs.get('root') or ['repo'])[0]
            root = OS_ROOT if root_key == 'os' else REPO_ROOT
            target = safe_join(root, rel)
            if not target or not os.path.isdir(target):
                return self.send_json({'error': f'not a directory: {rel}'}, 404)
            return self.send_json({'root': root_key, 'path': rel,
                                   'items': list_dir(target, rel)})

        if path == '/api/file':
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

        if path == '/api/builder/tasks':
            return self.send_json({'tasks': load_tasks()})

        if path == '/api/mission/cycles':
            return self.send_json(mission_cycles())

        if path == '/api/builder/job':
            job_id = (qs.get('id') or [''])[0]
            job = JOBS.get(job_id)
            if not job:
                return self.send_json({'error': f'no such job: {job_id}'}, 404)
            return self.send_json(job)

        if path == '/api/builder/jobs':
            return self.send_json({'jobs': [
                {k: v for k, v in job.items() if k != 'log'}
                for job in JOBS.values()]})

        if path in FRAME_HOST_URLS:
            if not os.path.isdir(ENGINE_ROOT):
                return self.send_error(503, 'Widget engine not available')
            body = render_frame_host().encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            return self.wfile.write(body)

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
        path, _ = self.query()
        length = int(self.headers.get('Content-Length') or 0)

        # Ahead of the JSON parse, not after it: the manager's verbs are its own
        # to validate, and a body decoded and re-encoded here is a body this
        # server has had an opinion about.
        if path.startswith(MANAGER_MOUNT):
            return self.proxy_to_manager(
                path, urllib.parse.urlparse(self.path).query,
                body=self.rfile.read(length) if length else b'')

        try:
            payload = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            return self.send_json({'error': 'invalid JSON body'}, 400)

        if path == '/api/builder/run':
            task_id = payload.get('task')
            task = next((t for t in load_tasks() if t['id'] == task_id), None)
            if not task:
                return self.send_json({'error': f'unknown task: {task_id}'}, 404)
            return self.send_json(start_job(task))

        if path == '/api/bench/program':
            body, status = save_program(payload)
            return self.send_json(body, status)

        if path == '/api/poke':
            body, status = poke_capture_point(payload)
            return self.send_json(body, status)

        if path == '/api/document':
            body, status = file_document(payload)
            return self.send_json(body, status)

        if path == '/api/name-devices':
            # Label a frame tree the shell built from device panels on the bus
            # (OS/Apps/Frames/bus-panels). The same `name_devices` pass the
            # server's own walks get, so a published device and a walked one
            # wear the same name. Read-only: the tree comes back annotated.
            if not isinstance(payload, dict):
                return self.send_json({'error': 'a frame tree is an object'}, 400)
            if device_names is not None:
                device_names.name_devices(payload)
            return self.send_json(payload)

        if path == '/api/big-picture':
            body, status = save_big_picture(payload)
            return self.send_json(body, status)

        if path == '/api/capture':
            body, status = save_capture(payload)
            return self.send_json(body, status)

        if path == '/api/device/command':
            body, status = device_command(payload)
            return self.send_json(body, status)

        if path == '/api/machine/command':
            # Two steps — ask (a ticket and the sentence to show), then confirm —
            # and only the second, from the same sign-in, logs and publishes.
            # See machine_command.py for who may, and as which broker user.
            if not machine_command:
                return self.send_json({'error': 'the machine command module is not available'}, 501)
            body, status = machine_command.handle(payload, OS_ROOT)
            return self.send_json(body, status)

        if path == '/api/instrument/send':
            if not instrument_page:
                return self.send_json({'error': 'the instrument page module is not available'}, 501)
            body, status = instrument_page.send(payload)
            return self.send_json(body, status)

        if path.startswith('/api/instrument/') or path.startswith('/api/instruments/'):
            prefix = '/api/instrument/' if path.startswith('/api/instrument/') else '/api/instruments/'
            sub = path[len(prefix):].strip('/')
            parts = [p for p in sub.split('/') if p]
            family = None
            model = None
            action = None
            command = None
            if len(parts) == 3:
                family, model, action = parts[0], parts[1], parts[2]
            elif len(parts) >= 4:
                family, model, action, command = parts[0], parts[1], parts[2], parts[3]
            body, code = device_api(model, family)
            if code != 200:
                return self.send_json(body, code)
            endpoints = body.get('endpoints', {})
            cmd_def = endpoints.get(action, {}).get(command) if command else None
            return self.send_json({
                'ok': True,
                'model': body.get('model', model),
                'family': body.get('family', family),
                'verb': action,
                'command': command,
                'payload': payload,
                'endpoint': cmd_def
            })

        if path == '/api/discovery/sweep':
            # Ask for one now. The loop is already running; this only wakes it,
            # so pressing it twice coalesces into one sweep rather than queueing
            # a second pass over the same bench.
            if not discovery_sweep:
                return self.send_json({'error': 'the sweep module is not available'}, 501)
            return self.send_json(discovery_sweep.request('request'))

        if path == '/api/chime':
            # Struck HERE rather than by waking the loop, because a test chime
            # is asked for by somebody standing at the bench listening for it:
            # the answer has to be what the instruments actually took, not a
            # promise that a thread will get to it. `hour` strikes a named hour
            # so twelve can be heard without waiting until noon.
            if not hour_chime:
                return self.send_json({'error': 'the chime module is not available'}, 501)
            hour = payload.get('hour')
            try:
                hour = None if hour is None else int(hour) % 24
            except (TypeError, ValueError):
                return self.send_json({'error': f'hour is not a number: {hour!r}'}, 400)
            state, roll = hour_chime.chime('request', hour=hour)
            state['roster'] = roll
            return self.send_json(state)

        if path == '/api/device/group/command':
            # Whitelisted twice over inside device_groups.command: the group has
            # to exist, and the command has to be one EVERY member can take. A
            # fan-out half a gang rejects leaves the bench in a state nobody
            # asked for and no screen can show.
            if not device_groups:
                return self.send_json({'error': 'the groups module is not available'}, 501)
            body, status = device_groups.command(payload)
            return self.send_json(body, status)

        route = self.netgear_route(path)
        if route is not None:
            if not netgear_switches:
                return self.send_json(
                    {'error': 'the netgear module is not available'}, 501)
            parts = route.split('/')
            # `switches` alone adds one; `switches/<id>/<verb>` acts on one. The
            # verb is NOT passed through -- read_switch() holds the allow-list,
            # because this segment comes off a URL and becomes a subprocess
            # argument. `set` is split out here rather than allow-listed there:
            # a write is logged and a read is not, and that difference should be
            # visible in the routing rather than buried in one function.
            if parts == ['switches']:
                return self.send_netgear(netgear_switches.add_switch(payload))
            if len(parts) == 3 and parts[0] == 'switches':
                if parts[2] == 'set':
                    return self.send_netgear(
                        netgear_switches.push_config(parts[1], payload))
                return self.send_netgear(
                    netgear_switches.read_switch(parts[1], parts[2]))
            return self.send_json({'error': f'no such netgear route: {route}'}, 404)

        return self.send_error(404, 'No such endpoint')


    def do_DELETE(self):
        """Removal, and only the Network display asks for it.

        BaseHTTPRequestHandler answers 501 to a verb it has no method for, which
        is the right answer for every path but this one -- so this method exists
        for a single route and says 404 to everything else rather than becoming
        a second place where the server's URL space is defined.
        """
        path, _ = self.query()

        route = self.netgear_route(path)
        if route is None:
            return self.send_error(404, 'No such endpoint')
        if not netgear_switches:
            return self.send_json(
                {'error': 'the netgear module is not available'}, 501)

        parts = route.split('/')
        if len(parts) == 2 and parts[0] == 'switches':
            return self.send_netgear(netgear_switches.remove_switch(parts[1]))
        return self.send_json({'error': f'no such netgear route: {route}'}, 404)


# --------------------------------------------------------------------------
# Static snapshots
# --------------------------------------------------------------------------

SNAPSHOTS = {
    'system/displays.json': lambda: {'displays': list_displays()},
    'system/os.modules.json': os_modules,
    'system/sound.modules.json': sound_modules,
    'system/project-apps.json': project_apps,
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
