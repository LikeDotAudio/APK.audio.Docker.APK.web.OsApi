# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Where the server is, where the trees it serves are, and the helper modules it leans on.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import hashlib
import json
import os
import os_roots
import sys


# THIS FILE IS NOT IN APK:OS ANY MORE. The pod-repo split put the Python in
# `PODS/POD.THIN/WEB.OsApi/SRC/` and the trees it serves in `PODS/POD.THIN/OS`
# and `PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd`, so `dirname(__file__)` is where the
# helpers are imported from and nothing else. `os_roots` resolves the rest once,
# for a checkout and for the image alike (APKOS_PORTAL_ROOT / APKOS_REPO_ROOT
# override it), and every helper module reads the same answer.
CODE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_ROOT not in sys.path:
    sys.path.insert(0, CODE_ROOT)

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

# The capture recorder's file: every read the bench makes, kept per device
# (ROAD-3508) by the CAPTURE.Recorder agent, read here (ROAD-3532).
# Never fatal -- without it the OS serves everything and shows no recordings.
try:
    import capture_store
except Exception as _captures_error:              # noqa: BLE001 — reported, never fatal
    capture_store = None
    print(f'⚠️  [CAPTURES] not available: {_captures_error}')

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
# THE LEDGER IS A RECORD, NOT A SOURCE FILE. The tracked copy under system/ is
# the seed a fresh checkout reads; in the image it sits in the image's own
# layer, so every rebuild (and an OS edit is one) threw away every document
# filed since — while the artifacts it points at survived on the os-artifacts
# volume. APKOS_LEDGER_FILE moves the writable ledger onto that volume, and a
# missing one is read from the seed until the first filing writes it (ROAD-3511).
LEDGER_SEED_FILE = os.path.join(OS_ROOT, 'system', 'documents.ledger.json')
LEDGER_FILE = os.environ.get('APKOS_LEDGER_FILE') or LEDGER_SEED_FILE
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
# 'interfaces' holds only the hand-run APK-Shop/ frames (the Clock pane, the
# drawing build and SHOP_NIC read them by path); its window is retired -- the
# Discovery Engine page shows every interface -- so the folder is data, not a display.
NON_DISPLAY_DIRS = {'system', 'vendor', 'node_modules', '__pycache__', '.git', 'interfaces'}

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
