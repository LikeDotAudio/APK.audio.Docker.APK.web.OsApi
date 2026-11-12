#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""
🔀 The Network display's back half — the switch inventory, and the CLI that reaches one.

APK:OS/Network is a `web` display whose page lives at
`APK:Softapps/Networking/Switch/index.html`. Both of those are SERVED paths,
relative to the shell root a browser asks against; the Rust binary named below
is a CHECKOUT path and carries all six segments. The contrast is deliberate and
server.py's path note states the rule — a bare `APK:OS/` here is not a stale
checkout path, it is the only spelling a request ever carries. PLAN-960.01. That page cannot talk to a Netgear
M4350 itself: the switch's REST API is same-origin to nobody, and the password
must not reach a browser. So the page asks this module, and this module runs
`netgear-cli` — the Rust binary at
`PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR/SRC/apkaudio-netgear` — for a WRITE only.

READS COME OFF THE BUS (PLAN-3316.01 step 6.5). `netgear-agent`, the same
crate's daemon, runs one container per switch (PLUGIN.NETGEAR, profile
`switches`, APK_NETGEAR_HOST) and publishes every endpoint the display reads,
retained, at `APK.audio/System/Protocols/netgear/Device/{host}/{leaf}` with the
switch's body verbatim. So a read here is a lookup in `bus_readings`, composed
into exactly what `netgear-cli <command>` would have printed — no subprocess, no
login and no credential in this process. The ONE thing still run on the host is
`netgear-cli set`, the logged, human-confirmed write, with its `ip -j addr`
preflight: the agent is read-only by design (agent.rs header), the plugin API
stays read-only, and the owner settled (2026-10-30, LOOSE-web-osapi-server)
that this write stays host-side and human-confirmed BY DESIGN — it is not
waiting for a bus write path. APKOS_NO_NETGEAR=1 switches that write off and
leaves every read working.

WHAT THIS OWNS
  · the inventory        `APK:Softapps/Networking/Switch/config/switches.json`
  · the push log         `…/config/pushlog.json` — every write, with its old value
  · the query snapshots  `…/config/snapshots/<name>.json` — untracked, see below
  · credentials          out of the environment or a gitignored .env, never git
  · the CLI's location and the allow-list of commands it may be asked for
  · the vendor branch    which rows `netgear-cli` may be pointed at, and which not
  · the network word     the subnet each row's address is FOR, and the refusal
                         that fires when this machine has no interface on it

AN ADDRESS IS ONLY MEANINGFUL WITH THE NETWORK IT IS ON. The three M4350 rows
address `10.201.100.0/24` and the machine that serves this page is on
`44.44.0.0/16`; every read against them is a route that does not exist, and
before `network` existed the page drew that identically to a switch that
refused a login. So each row carries a CIDR the person who typed the address
wrote down, `off_network()` compares it against this machine's own interfaces —
arithmetic, never a probe — and a row for another building says so in a
sentence instead of failing as hardware. PLAN-505.01.

THE INVENTORY IS MULTI-VENDOR AND THIS MODULE IS NOT. The bench carries three
Netgear M4350s and one TRENDnet TEG-240WS, and the second one has no REST API
to log into — its only machine-readable interface is SNMPv2c, read by
`trendnet-agent` at `PODS/POD.THICK/PLUGINS/PLUGIN.TRENDNET/SRC/apkaudio-trendnet`
and
published on the DataBus, never through this module. So every row carries a
`vendor` word and `vendor_of()` is the branch in front of every call into the
CLI. Without that branch the field would be a key the display believes and no
function loads, and adding a TRENDnet row would fire an HTTP login at a switch
with no such endpoint and draw the transport failure as a switch fault — a red
panel for hardware that is working perfectly. PLAN-453.01.

WHAT THIS MUST NOT DO
  · speak HTTP to a switch. That is the Rust crate's whole job, and duplicating
    the session/envelope handling here is a second place for it to drift.
  · speak SNMP to anything. A row whose vendor is not `netgear` is REFUSED
    here, not read by a second transport bolted into this file.
  · put a credential in the inventory. `switches.json` is a TRACKED file and it
    carries addresses and identity only — the Netgear password comes from the
    environment or a gitignored .env (see credentials()), and an SNMP community
    comes from `TRENDNET_COMMUNITY` in `trendnet-agent`'s own environment. A
    community in this file would be a read-write string handed to whatever reads
    it next, and it would be committed.
  · hold a session. One process, one login, one answer. The switch's tokens are
    not pooled and this module has no cache of them.
  · trust a string from the browser. `host` and `endpoint` both arrive from a
    web page and are both handed to a program; the two guards below are the
    reason that is safe, and there is no shell anywhere in the path.

WHY SNAPSHOTS ARE NOT TRACKED. Upstream wrote each query result into
`config/<SwitchName>.json` and committed them. Thirteen agent sessions share
this checkout, and a file the server rewrites every time somebody opens a tab is
a diff nobody wrote — the same failure `build_os_manifests.py` carries a warning
about. They are kept, because a technician wants yesterday's port table when the
switch is unreachable, and they are kept in a gitignored folder.

THE ROUTES, and the constant on the far side of each. `API_BASE` in
`APK:Softapps/Networking/Switch/js/state.js` is the other half of this prefix:

  GET    /api/netgear/switches                    -> the inventory
  POST   /api/netgear/switches                    -> add one {host, name, …}
  DELETE /api/netgear/switches/<id>               -> remove one
  POST   /api/netgear/switches/<id>/<command>     -> run a read, see COMMANDS
  POST   /api/netgear/switches/<id>/set           -> push a write, logged
  GET    /api/netgear/pushlog                     -> the audit trail
"""

import configparser
import ipaddress
import json
import os
import re
import subprocess
from datetime import datetime

import os_roots
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

# netgear-agent's leaves, held by the one bus subscriber in this process. Soft:
# without it every read says so, and the inventory still answers.
try:
    import bus_readings
except Exception as _readings_error:              # noqa: BLE001 — reported, never fatal
    bus_readings = None
    report.log('warn', f'⚠️  [NETGEAR] bus readings not available: {_readings_error}')


def _switched_off(name):
    return os.environ.get(name, '').strip().lower() not in ('', '0', 'false', 'no', 'off')


# The write path is the only host work left here; see the module header.
WRITES_ENABLED = not _switched_off('APKOS_NO_NETGEAR')

# Not this file's folder: APK:Softapps is web-static's. See os_roots.
OS_ROOT = os_roots.OS_ROOT
PORTAL_ROOT = os_roots.PORTAL_ROOT


def _checkout_root(start):
    """The checkout root, found by walking up to the file that proves it.

    `.cargo/config.toml` is the marker: the monorepo root holds it, and it is
    what the checkout's `.env` (credentials() below) sits beside. It was a
    FIXED NUMBER OF `..` HOPS plus a probe for a top-level directory that
    2240c51e5 deleted, and both halves broke at once when the 2026-09-06 split
    moved this file a directory deeper. A marker cannot be off by one.
    PLAN-1056.01. (It no longer locates the netgear build: the CLI is an
    installed binary now — see cli_binary().)

    Returns None if no such tree is above us, and the callers below say what
    they do about it rather than pretending a wrong root is a root.
    """
    directory = start
    while True:
        if os.path.isfile(os.path.join(directory, '.cargo', 'config.toml')):
            return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


# Falls back to the portal root, which is where the pre-split layout put it, so
# a checkout without the marker degrades to the old behaviour instead of to a
# crash on import.
REPOSITORY_ROOT = _checkout_root(os_roots.CODE_ROOT) or PORTAL_ROOT

# WHERE THE SWITCH APP IS NOW, THEN WHERE IT WAS. The Softapps tree was
# regrouped (`Softapps/HARDWARE_AND_NETWORK/NETWORK.Switch/SWITCH`), and this path
# still named `APK:Softapps/Networking/Switch`, so the inventory read as empty
# and every switch as "no such switch". The first folder that exists wins; the
# new layout is the default when neither does.
# APKOS_SWITCH_APP_ROOT names it outright, so a tree that moves again is one
# environment variable away rather than one more candidate here. The first
# candidate used to read `…/NETWORKING/SWITCH`, a folder that never existed
# (the regroup named it `NETWORK.Switch`), so every checkout fell through to the
# default and read an empty inventory (2026-10-30 audit, finding 8).
_APP_CANDIDATES = tuple(p for p in (
    os.environ.get('APKOS_SWITCH_APP_ROOT', '').strip(),
    os.path.join(PORTAL_ROOT, 'Softapps', 'HARDWARE_AND_NETWORK', 'NETWORK.Switch', 'SWITCH'),
    os.path.join(PORTAL_ROOT, 'APK:Softapps', 'Networking', 'Switch'),
) if p)
APP_ROOT = next((p for p in _APP_CANDIDATES if os.path.isdir(p)), _APP_CANDIDATES[0])
CONFIG_DIRECTORY = os.path.join(APP_ROOT, 'config')
SWITCHES_FILE = os.path.join(CONFIG_DIRECTORY, 'switches.json')
# THE PUSH LOG IS STATE, NOT SOURCE. It used to be appended to the tracked
# `NETWORK.Switch/SWITCH/config/pushlog.json`, so every confirmed write dirtied
# another repo's checkout. It is written to this server's log folder now —
# APKAUDIO_LOG_DIR, else the checkout's gitignored Documentation/LOGS/Portal-OsApi,
# the folder machine_command.py logs to — and the tracked file is only the
# seed: read while nothing has been pushed here, never written (NETWORK.Switch
# IMPROVEMENTS #7). APKOS_NETGEAR_PUSHLOG names the file outright.
PUSHLOG_SEED = os.path.join(CONFIG_DIRECTORY, 'pushlog.json')
PUSHLOG_FILE = (os.environ.get('APKOS_NETGEAR_PUSHLOG')
                or os.path.join(os.environ.get('APKAUDIO_LOG_DIR')
                                or os.path.join(REPOSITORY_ROOT, 'Documentation', 'LOGS', 'Portal-OsApi'),
                                'netgear-pushlog.json'))
SNAPSHOT_DIRECTORY = os.path.join(CONFIG_DIRECTORY, 'snapshots')

# The read commands the browser may ask for, mapped to the subcommand
# `netgear-cli` spells them with. An ALLOW-LIST and not a passthrough: the path
# segment arrives from a URL and becomes argv[1] of a subprocess, and `set` is
# deliberately absent because a write goes through push_config() where it is
# logged. The names on the right are a contract with src/main.rs's Commands enum.
# PINNED BOTH WAYS: PLUGIN.NETGEAR's tests/fixtures/osapi_cli_contract.json
# copies these keys and run_cli()'s read / set argv, its
# `the_cli_accepts_what_osapi_sends` holds the CLI to them, and
# netgear_bus_test.py holds this side. Change all three together.
COMMANDS = {
    'login': 'login',
    'device-info': 'device-info',
    'ports': 'ports',
    'port-status': 'port-status',
    'neighbors': 'neighbors',
    'poe': 'poe',
    'lag': 'lag',
    'config': 'config',
    'qos': 'qos',
    'vlans': 'vlans',
}

# Which netgear-agent leaf answers each read, and — for the three reads that
# are compositions — which leaves under which keys. The keys on the right of a
# composition are `netgear-cli`'s own (src/main.rs run_vlans/run_qos/run_config),
# so the display reads the same object either way. `login` is answered from the
# agent's `state` leaf: a login is exactly what that leaf reports on.
#
# THE `-vendor` LEAVES, because this answers in netgear-cli's own shape — the
# switch's body verbatim. Since PLUGIN.NETGEAR c5db749 `device`, `poe` and
# `neighbors` carry APK documents (netgear.<leaf>/1, src/translate.rs) and the
# verbatim bodies moved to `device-vendor`, `poe-vendor`, `neighbors-vendor`.
COMMAND_LEAVES = {
    'device-info': 'device-vendor',
    'ports': 'ports-config',
    'port-status': 'ports-vendor',
    'neighbors': 'neighbors-vendor',
    'poe': 'poe-vendor',
    'lag': 'lag',
}
COMMAND_COMPOSITIONS = {
    'vlans': (None, {'networks': 'networks', 'port_status': 'ports-vendor'}),
    'qos': (None, {'profile_templates': 'profile-templates', 'networks': 'networks',
                   'port_status': 'ports-vendor'}),
    'config': ('full_config', {'device_info': 'device-vendor', 'port_config': 'ports-config',
                               'port_status': 'ports-vendor', 'neighbors': 'neighbors-vendor',
                               'poe_config': 'poe-vendor', 'lag_config': 'lag'}),
}

# The vendors this inventory can describe, and the ONE of them this module can
# reach. The word on a row is the PROTOCOL TOKEN the vendor's crate publishes
# under — `netgear`, `trendnet` — so the inventory row and the bus branch are
# the same string rather than two strings somebody has to keep in step.
#
# A CLOSED SET, checked on the way in. An unrecognised word is refused by
# add_switch() rather than defaulted, because guessing `netgear` for a word
# nobody recognises is exactly the HTTP-login-at-an-SNMP-switch this field
# exists to prevent.
VENDORS = ('netgear', 'trendnet')

# The one this module speaks. Rows of any other vendor are described by the
# inventory and read by their own agent; see the module header.
NATIVE_VENDOR = 'netgear'

# Where a row this module cannot read is actually described, for the message
# that says so. `apkaudio-trendnet` publishes `state`, `device` and `ports`
# retained, one branch per host.
#
# THE TOPIC ITSELF IS NOT SPELLED HERE, and that is deliberate twice over. It is
# derived by the orchestrator from the crate's folder name and declared once in
# the crate's own `config.ini` (`topic_publish`), so a copy in this file would be
# a second opinion about a load-bearing name that nothing keeps in step. And a
# file that names a live topic without holding a bus client is a lie about the
# bus (what the retired `check.sh bushonesty` lane reported): this module has
# no MQTT client and is never going to grow one.
VENDOR_CRATE = 'PODS/POD.THICK/PLUGINS/PLUGIN.{vendor_dir}/SRC/apkaudio-{vendor}'
VENDOR_DIRS = {'trendnet': 'TRENDNET', 'netgear': 'NETGEAR'}


def vendor_of(switch):
    """The row's vendor, lower-cased. `netgear` when the row does not say.

    DEFAULTED RATHER THAN REQUIRED, because every row written before the field
    existed is an M4350 and there is no third state to invent for them. The
    default is safe in exactly one direction: it can only point this module at
    the CLI it already was pointing at.
    """
    return str((switch or {}).get('vendor') or NATIVE_VENDOR).strip().lower()


def vendor_crate(switch):
    """The crate that DOES read this row, as a path a person can open.

    A pointer and not a topic: the family the crate publishes under is declared
    in its `config.ini`, which is the one place it is written down.
    """
    vendor = vendor_of(switch)
    return VENDOR_CRATE.format(vendor=vendor,
                               vendor_dir=VENDOR_DIRS.get(vendor, vendor))


def foreign_vendor(switch):
    """`(payload, status)` when this row is not ours to read, else None.

    Called in front of EVERY path into `netgear-cli`. The message names the
    vendor, the transport and where the switch's answers really are, because
    "connection refused" against a switch that is up and healthy is the single
    most misleading thing this app could print.
    """
    vendor = vendor_of(switch)
    if vendor == NATIVE_VENDOR:
        return None
    return {
        'error': f'{switch.get("id") or "this switch"} is a {vendor} switch, and '
                 f'netgear-cli cannot reach it: there is no REST API on port 80 '
                 f'to log into. Nothing is wrong with the switch — its agent '
                 f'publishes it on the DataBus instead.',
        'vendor': vendor,
        'reachableBy': f'{vendor}-agent',
        'readBy': vendor_crate(switch),
        'switchIsFine': True,
    }, 400


# How long `ip -j addr show` gets. It reads a kernel table and returns; a
# second is generous and the failure mode is "could not tell", not a hang in
# front of every switch read.
INTERFACE_TIMEOUT_S = 2


def declared_network(switch):
    """The row's `network` as an ip_network, or None when it does not claim one.

    A row with no claim is NOT an error here. Every address this repository
    types into a file predates this field, and a module that refused an
    undeclared row would take the display down rather than describe it. The
    gate that holds rows to declaring it is a static one that never probes:
    `.apk.scripts/check_inventory_networks.py`.
    """
    word = str((switch or {}).get('network') or '').strip()
    if not word:
        return None
    try:
        return ipaddress.ip_network(word, strict=False)
    except ValueError:
        return None


def local_networks():
    """Every network this machine has an interface on, or None for CANNOT TELL.

    THREE STATES, AND THE THIRD IS THE POINT. A set of networks answers "is the
    row's subnet here"; None answers "this machine could not be asked". An
    empty set would collapse the two and make every row look off-net on a host
    where `ip` is missing — a refusal in front of hardware that is working.

    Reads `ip -j addr show`. NOTHING IS SENT: this is the machine's own address
    table, so the answer is the same in a hotel room as it is on the bench, and
    a check built on it is not red for being unplugged. Loopback and link-local
    are dropped — nothing in an inventory is meant for either.
    """
    try:
        done = subprocess.run(['ip', '-j', 'addr', 'show'],
                              capture_output=True, text=True,
                              timeout=INTERFACE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        interfaces = json.loads(done.stdout or '[]')
    except (ValueError, TypeError):
        return None

    found = []
    for interface in interfaces:
        for address in (interface or {}).get('addr_info') or []:
            local = address.get('local')
            prefix = address.get('prefixlen')
            if not local or prefix is None:
                continue
            try:
                network = ipaddress.ip_network(f'{local}/{prefix}', strict=False)
            except ValueError:
                continue
            if network.is_loopback or network.is_link_local:
                continue
            found.append(network)
    return tuple(found)


def off_network(switch):
    """`(payload, status)` when this row's subnet is on no interface here, else None.

    Called in front of every call into the CLI, after the vendor branch. The
    two failures it separates are the whole reason the field exists:

      the switch is down            netgear-cli times out against a route
                                    that exists. That is a switch fault.
      you are not on its network    there is no route at all, because this
                                    machine has no interface on the subnet the
                                    row was written for. Nothing is wrong with
                                    the switch, and it may not even be near.

    SILENT IN EVERY UNCERTAIN CASE. No claim on the row, an unparseable claim,
    or interfaces this host would not enumerate all return None and let the CLI
    run — a guess in this direction refuses a read that would have worked.
    """
    wanted = declared_network(switch)
    if wanted is None:
        return None
    here = local_networks()
    if here is None:
        return None
    if any(wanted.version == network.version and wanted.subnet_of(network)
           for network in here):
        return None
    if any(wanted.overlaps(network) for network in here):
        return None
    # The sentence names a FEW; the payload carries all of them. `ip` orders by
    # ifindex, so the physical NICs come first and the dozen docker bridges
    # that follow would otherwise be the bulk of what a technician reads.
    shown = [str(network) for network in here[:4]]
    if len(here) > 4:
        shown.append(f'and {len(here) - 4} more')
    reachable = ', '.join(shown) or 'none'
    return {
        'error': f'{switch.get("id") or "this switch"} is on {wanted}, and this '
                 f'machine has no interface on that network. Nothing is known '
                 f'about the switch — the read was not attempted, because there '
                 f'is no route to try it down. This host is on: {reachable}.',
        'network': str(wanted),
        'localNetworks': [str(network) for network in here],
        'offNetwork': True,
        'switchIsFine': None,
    }, 409


# A hostname, an IPv4, an IPv6 or the bracketed form, and nothing that could be
# read as anything else. Same posture and nearly the same charset as
# server.py's POKE_ADDRESS_OK, and for the same reason: there is no shell below
# this, so the guard is a belt rather than the only thing holding.
HOST_OK = re.compile(r'^[A-Za-z0-9._:%\[\]-]{1,255}$')

# What may be pushed to. The switch's API is entirely under /api/v1/, so an
# endpoint that is not is either a typo or somebody steering the CLI at a
# different server, and both are worth refusing. No `..`, no scheme, no host.
ENDPOINT_OK = re.compile(r'^/api/v1/[A-Za-z0-9_/-]{1,120}$')

# The CLI gets thirty seconds. `config` is six round trips to a switch on one
# login and the crate itself allows fifteen per request, so a timeout here that
# was tighter would kill a working query mid-flight.
CLI_TIMEOUT_S = 30


# --------------------------------------------------------------------------
# The binary, and the credentials
# --------------------------------------------------------------------------

# WHERE `netgear-cli` IS: AN INSTALLED BINARY, NOT A SIBLING'S BUILD FOLDER.
#
# This used to ask `cargo metadata` where PLUGIN.NETGEAR's crate builds and
# look in that target directory — file-path coupling into another repo's build
# output (2026-10-30 audit, IMPROVEMENTS #6). The CLI is now found the way any
# installed tool is, first that exists:
#
#   1. APKOS_NETGEAR_CLI, or `[netgear] cli` in config.ini — an explicit path;
#   2. `netgear-cli` on PATH;
#   3. `$CARGO_HOME/bin` (default `~/.cargo/bin`), where
#      `cargo install --path PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR/SRC/apkaudio-netgear`
#      puts it — versioned by the crate, and reported by `--version`.
#
# Only the human-confirmed `set` write runs it (reads come off the bus), and it
# is host-side by the owner's decision (APKOS_NO_NETGEAR in the image).
INSTALL_HINT = ('netgear-cli is not installed. Install it with: cargo install --path '
                'PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR/SRC/apkaudio-netgear '
                '(or set APKOS_NETGEAR_CLI to the binary)')

_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(os_roots.CODE_ROOT, 'config.ini'))


def _executable(path):
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def cli_binary():
    """Where `netgear-cli` is, or None — see the note above for the order.

    Looked up on every call: this server outlives an install, and a result
    cached at import would hold "not installed" for the rest of its life.
    """
    explicit = (os.environ.get('APKOS_NETGEAR_CLI')
                or _CONFIG.get('netgear', 'cli', fallback='')).strip()
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit)) if _executable(
            os.path.expanduser(explicit)) else None
    for directory in (os.environ.get('PATH') or '').split(os.pathsep):
        candidate = os.path.join(directory, 'netgear-cli')
        if directory and _executable(candidate):
            return candidate
    cargo_home = os.environ.get('CARGO_HOME') or os.path.join(os.path.expanduser('~'), '.cargo')
    candidate = os.path.join(cargo_home, 'bin', 'netgear-cli')
    return candidate if _executable(candidate) else None


def _dotenv(path):
    """`KEY=value` lines out of a .env, comments and blanks skipped."""
    values = {}
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, _, value = line.partition('=')
                    values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def credentials():
    """(username, password) for every switch in the inventory.

    ONE ACCOUNT FOR THE FLEET, which is what upstream assumed and what the
    inventory's shape still assumes — there is no per-switch credential field.
    Say so here rather than leaving it to be discovered on the second switch.

    Environment first so a container can be given them without a file on disk,
    then `.env` beside the app, then `.env` at the checkout root. Both key
    spellings are read: `NETGEAR_*` is this repository's, `SWITCH_*` is what
    upstream's .env.example says and what an existing file will already hold.

    Every candidate file is gitignored by the root `.gitignore`'s `.env` rule.
    Nothing here writes one — a missing password is reported, never invented.
    """
    environment = dict(_dotenv(os.path.join(REPOSITORY_ROOT, '.env')))
    environment.update(_dotenv(os.path.join(CONFIG_DIRECTORY, '.env')))
    environment.update(os.environ)

    username = (environment.get('NETGEAR_USERNAME')
                or environment.get('SWITCH_USERNAME') or 'admin')
    password = (environment.get('NETGEAR_PASSWORD')
                or environment.get('SWITCH_PASSWORD') or '')
    return username, password


# --------------------------------------------------------------------------
# The files
# --------------------------------------------------------------------------

def _load(path, empty):
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return empty


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Written whole through a temporary file and renamed: the browser polls this
    # app every five seconds with auto-refresh on, and a reader that catches a
    # half-written inventory gets a JSON error rather than a switch list.
    temporary = path + '.tmp'
    with open(temporary, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=2)
    os.replace(temporary, path)


def load_switches():
    data = _load(SWITCHES_FILE, {'switches': []})
    data.setdefault('switches', [])
    return data


def _mac_key(value):
    return ''.join(c for c in str(value or '') if c.isalnum()).upper()


def switch_key(switch):
    """The row's key: its serial, else its MAC, else the minted `id`.

    Identity is the serial or MAC, never the address and never a counter
    somebody's inventory happened to mint (root memory "identity = serial/MAC").
    A row that has not answered device-info yet has neither, so `id` stands in
    until it does.
    """
    return str(switch.get('serial') or switch.get('mac') or switch.get('id') or '')


def find_switch(key):
    """The row a route names — by serial, by MAC (any separators, any case), or
    by the legacy `id` alias."""
    key = str(key or '')
    rows = load_switches()['switches']
    for match in (lambda s: key and s.get('serial') == key,
                  lambda s: _mac_key(key) and _mac_key(s.get('mac')) == _mac_key(key),
                  lambda s: s.get('id') == key):
        found = next((s for s in rows if match(s)), None)
        if found:
            return found
    return None


def load_pushlog():
    data = _load(PUSHLOG_FILE, None)
    if data is None:                       # nothing pushed from here yet: the seed
        data = _load(PUSHLOG_SEED, {'entries': []})
    data.setdefault('entries', [])
    return data


def log_push(switch, endpoint, old_value, new_value, result):
    """One line in the audit trail, whether the push worked or not.

    A failed push is the entry somebody most wants to find later, so `result`
    carries the error text rather than the row being dropped.
    """
    log = load_pushlog()
    log['entries'].append({
        'timestamp': datetime.now().isoformat(),
        'switch_id': switch.get('id'),
        'switch_key': switch_key(switch),
        'switch_host': switch.get('host'),
        'endpoint': endpoint,
        'old_value': old_value,
        'new_value': new_value,
        'result': result.get('error', 'unknown') if 'error' in result else 'success',
    })
    _save(PUSHLOG_FILE, log)


def save_snapshot(switch, command, result):
    """Keep what a switch last answered, so an unreachable one still draws.

    Untracked on purpose — see the module header. An error is not snapshotted:
    overwriting a good port table with "connection refused" would lose the only
    copy at the moment it became useful.
    """
    if 'error' in result:
        return
    name = switch.get('name') or switch.get('host') or switch.get('id') or 'switch'
    safe = ''.join(c if c.isalnum() or c in '-_' else '_' for c in str(name))
    path = os.path.join(SNAPSHOT_DIRECTORY, f'{safe}.json')

    existing = _load(path, {})
    existing['switch_id'] = switch.get('id')
    existing['host'] = switch.get('host', '')
    existing['name'] = switch.get('name', '')
    existing[command] = result
    existing['last_updated'] = datetime.now().isoformat()
    _save(path, existing)


def adopt_identity(switch_id, device_report):
    """Write model, serial, firmware and MAC into the inventory from device-info.

    The switch is the authority on what it is; the inventory is a list of
    addresses somebody typed. Only fields the switch actually reported are
    written, so a partial answer cannot blank a row.
    """
    info = device_report.get('deviceInfo') or {}
    details = (info.get('details') or [{}])[0]
    updates = {key: value for key, value in (
        ('name', info.get('name')),
        ('model', details.get('model')),
        ('serial', details.get('sn')),
        ('firmware', details.get('fwVer')),
        ('mac', info.get('mac')),
    ) if value}
    if not updates:
        return

    data = load_switches()
    for switch in data['switches']:
        if switch.get('id') == switch_id:      # the row's own id, not the route key
            switch.update(updates)
            _save(SWITCHES_FILE, data)
            return


# --------------------------------------------------------------------------
# Running the CLI
# --------------------------------------------------------------------------

def run_cli(argv):
    """`netgear-cli` with these arguments, its stdout parsed as JSON.

    The crate's output contract, mirrored: stdout on exit 0, `{"error": …}` on
    stderr otherwise. A non-zero exit whose stderr is not JSON is still reported
    as an error rather than swallowed — a panic message is more useful to read
    than "the CLI failed".

    Never raises. Every failure comes back as `{'error': …}` because the caller
    is an HTTP handler and a traceback here is a 500 with no explanation in it.
    """
    binary = cli_binary()
    if not binary:
        return {'error': INSTALL_HINT}

    username, password = credentials()
    if not password:
        return {'error': 'No switch password. Set NETGEAR_PASSWORD, or put '
                         'NETGEAR_PASSWORD=… in '
                         'APK:Softapps/Networking/Switch/config/.env'}

    command = [binary, argv[0], '--host', argv[1],
               '--username', username, '--password', password] + list(argv[2:])
    try:
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=CLI_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {'error': f'netgear-cli timed out after {CLI_TIMEOUT_S} seconds'}
    except OSError as exc:
        return {'error': f'could not run {binary}: {exc}'}

    if done.returncode != 0:
        stderr = (done.stderr or '').strip()
        try:
            return json.loads(stderr)
        except ValueError:
            return {'error': stderr or 'netgear-cli exited non-zero with no message'}

    try:
        return json.loads(done.stdout)
    except ValueError:
        return {'error': 'netgear-cli printed something that is not JSON',
                'raw_output': (done.stdout or '')[:4000]}


# --------------------------------------------------------------------------
# The routes
# --------------------------------------------------------------------------

def list_inventory():
    """Every row with its `key` (serial / MAC / legacy id), and the vendors this
    inventory can describe — NETWORK.Switch adopts `vendors` rather than keeping
    its own copy of VENDORS (adoptServerVendors)."""
    data = load_switches()
    rows = [dict(s, key=switch_key(s)) for s in data['switches']]
    return {'switches': rows, 'vendors': list(VENDORS)}, 200


def add_switch(payload):
    """Append one switch. The id is minted here; everything else is what was typed.

    THE VENDOR IS VALIDATED AND NOT COERCED. It arrives from a form and it is
    the word every later read branches on, so a typo that silently became
    `netgear` would put the browser back on the path this field exists to close.
    An absent vendor is the Netgear default; a present one must be in VENDORS.
    """
    host = str((payload or {}).get('host') or '').strip()
    if not host:
        return {'error': 'host is required'}, 400
    if not HOST_OK.match(host):
        return {'error': f'not a usable host: {host}'}, 400

    vendor = str((payload or {}).get('vendor') or NATIVE_VENDOR).strip().lower()
    if vendor not in VENDORS:
        return {'error': f'unknown vendor: {vendor}. '
                         f'Known: {", ".join(VENDORS)}'}, 400

    # THE NETWORK IS CHECKED AGAINST THE ADDRESS, and that is the whole value
    # of the field: a CIDR nobody compared to the host beside it is prose with
    # slashes in it. Absent is allowed — a row may honestly not know — but a
    # present one must parse and must contain the address it sits next to.
    network = str((payload or {}).get('network') or '').strip()
    if network:
        try:
            declared = ipaddress.ip_network(network, strict=False)
        except ValueError:
            return {'error': f'not a network: {network}. '
                             f'Write a CIDR, e.g. 10.201.100.0/24'}, 400
        try:
            literal = ipaddress.ip_address(host.strip('[]'))
        except ValueError:
            literal = None          # a hostname; nothing to compare, and fine
        if literal is not None and literal not in declared:
            return {'error': f'{host} is not on {declared}. One of the two is '
                             f'wrong, and this refuses rather than picking.'}, 400
        network = str(declared)

    data = load_switches()
    taken = {s.get('id') for s in data['switches']}
    index = len(data['switches']) + 1
    while f'switch-{index}' in taken:
        index += 1

    switch = {key: str(payload.get(key) or '')
              for key in ('name', 'model', 'location', 'notes')}
    switch['id'] = f'switch-{index}'
    switch['vendor'] = vendor
    switch['host'] = host
    switch['network'] = network
    data['switches'].append(switch)
    _save(SWITCHES_FILE, data)
    return dict(switch, key=switch_key(switch)), 201


def remove_switch(switch_id):
    """Forget one switch. Its snapshot file is left alone — it is the last thing
    that switch said, and a removal from the inventory is not a statement that
    the history was wrong."""
    found = find_switch(switch_id)
    if not found:
        return {'error': f'no such switch: {switch_id}'}, 404
    data = load_switches()
    data['switches'] = [s for s in data['switches'] if s.get('id') != found.get('id')]
    _save(SWITCHES_FILE, data)
    return {'status': 'deleted', 'id': found.get('id'), 'key': switch_key(found)}, 200


def _agent_missing(host, leaf):
    return (f'netgear-agent has not published `{leaf}` for {host}. Start it for '
            f'this switch: APK_NETGEAR_HOST={host} with the `switches` profile '
            f'(PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR). Reads come off the bus now; '
            f'this server no longer logs into switches.')


def _leaf(host, leaf):
    """(data, meta) for one leaf, or (None, error text)."""
    if bus_readings is None:
        return None, 'bus_readings is not available in this process'
    envelope, age = bus_readings.READINGS.netgear_leaf(host, leaf)
    if envelope is None:
        return None, _agent_missing(host, leaf)
    meta = {'leaf': leaf, 'at': envelope.get('at'), 'age_s': int(age),
            'stale': age > bus_readings.NETGEAR_FRESH_S}
    return envelope.get('data'), meta


def read_from_bus(host, command):
    """What `netgear-cli <command> --host <host>` would print, from the bus.

    Every answer carries `_bus` — which leaves it came from, when the switch
    said them and whether that is older than NETGEAR_FRESH_S — because a port
    table read off a retained topic is the switch's last word, not its word now.
    """
    if bus_readings is None:
        return {'error': 'bus_readings is not available in this process'}
    state, _age = bus_readings.READINGS.netgear_leaf(host, 'state')
    if command == 'login':
        if state is None:
            return {'error': _agent_missing(host, 'state')}
        if not state.get('reachable'):
            return {'error': state.get('error') or 'the agent could not log in',
                    '_bus': {'leaf': 'state', 'at': state.get('at')}}
        return {'status': 'ok', 'host': host, 'authenticated': True,
                '_bus': {'leaf': 'state', 'at': state.get('at')}}

    if command in COMMAND_LEAVES:
        data, meta = _leaf(host, COMMAND_LEAVES[command])
        if data is None:
            return {'error': meta}
        result = dict(data) if isinstance(data, dict) else {'data': data}
        result['_bus'] = meta
        if state is not None and not state.get('reachable'):
            meta['switch_unreachable'] = state.get('error') or True
        return result

    kind, keys = COMMAND_COMPOSITIONS[command]
    result = {'host': host}
    if kind:
        result['type'] = kind
    metas = []
    for key, leaf in keys.items():
        data, meta = _leaf(host, leaf)
        if data is None:
            return {'error': meta}
        result[key] = data
        metas.append(meta)
    result['_bus'] = {'leaves': metas, 'stale': any(m['stale'] for m in metas)}
    if state is not None and not state.get('reachable'):
        result['_bus']['switch_unreachable'] = state.get('error') or True
    return result


def read_switch(switch_id, command):
    """One read against one switch, off the bus, snapshotted."""
    if command not in COMMANDS:
        return {'error': f'unknown command: {command}'}, 400

    switch = find_switch(switch_id)
    if not switch:
        return {'error': f'no such switch: {switch_id}'}, 404
    refusal = foreign_vendor(switch)
    if refusal:
        return refusal
    host = str(switch.get('host') or '')
    if not HOST_OK.match(host):
        return {'error': f'{switch_id} has an unusable host: {host}'}, 400

    result = read_from_bus(host, command)
    if command == 'device-info' and 'error' not in result:
        adopt_identity(switch.get('id'), result)
    save_snapshot(switch, command, result)
    # 200 even when the switch refused: the front end renders `result.error`
    # per-tab, and an HTTP error here would blank the window instead of showing
    # which switch is unhappy.
    return result, 200


def push_config(switch_id, payload):
    """One write to one switch, logged before it is answered.

    The one call in this module that still runs a program on the host — see the
    header. Off with APKOS_NO_NETGEAR=1, where it answers 501 before the push
    log records an attempt that could never have been made.
    """
    if not WRITES_ENABLED:
        return {'error': 'writes to a switch are off in this process '
                         '(APKOS_NO_NETGEAR). Reads still come off the bus.'}, 501
    body = payload or {}
    endpoint = str(body.get('endpoint') or '')
    if not ENDPOINT_OK.match(endpoint):
        return {'error': f'not a switch API endpoint: {endpoint or "(none)"}'}, 400

    switch = find_switch(switch_id)
    if not switch:
        return {'error': f'no such switch: {switch_id}'}, 404
    # In front of a WRITE, and refused before the push log records an attempt
    # that could never have reached the switch.
    refusal = foreign_vendor(switch)
    if refusal:
        return refusal
    # And in front of a WRITE for the same reason, before the push log records
    # an attempt against a subnet this machine has no route to.
    elsewhere = off_network(switch)
    if elsewhere:
        return elsewhere
    host = str(switch.get('host') or '')
    if not HOST_OK.match(host):
        return {'error': f'{switch_id} has an unusable host: {host}'}, 400

    data = body.get('data', {})
    result = run_cli(['set', host, '--endpoint', endpoint,
                      '--data', json.dumps(data)])
    # `old_value` is the front end's record of what it is overwriting. It is
    # logged and NOT sent to the switch — the log is the only place it exists.
    log_push(switch, endpoint, body.get('old_value'), data, result)
    return result, 200


def pushlog():
    return load_pushlog(), 200
