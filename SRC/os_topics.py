# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🏷️ Every topic WEB.OsApi publishes or subscribes to, built from apkaudio_contracts.

Until the 2026-10-30 audit about twenty `'APK.audio/…'` literals were spread
over seven modules, and `bus_readings.py` carried its own copy of the contracts
crate's `sanitize_segment`. They are spelled here, once, from the contracts
package's ROOT and its builders — so a rename in the contract is a rename here,
and a topic no module of this repo names cannot drift from one that does.

THE CONTRACTS PACKAGE. The image pip-installs root `contracts/python` as the
`apkaudio_contracts` package and stops the build unless it is the version pinned
in config.ini (`[contracts] version`, Docker/Dockerfile). A checkout run finds it
at the monorepo root. `CONTRACT_VERSION` / `PINNED_CONTRACT_VERSION` are both exported
so `/api/health` and the tests can say which edition this process speaks.

BUILT, NOT SPELLED, WHERE THE CONTRACT HAS THE FAMILY: `protocols`,
`capturePointPoke`, `gui` and the BareMetal mailbox builder come from
`apkaudio_contracts.families` / `device_incoming`, and `sanitize_segment` is
`apkaudio_contracts.segments` (vector-held with the Rust function). Subscription
filters with a `+` level are the builder's topic plus the wildcard level.

EVERY TOPIC IS A DECLARED FAMILY now: the contracts declared the six OsApi used
to build on ROOT (deviceGroupsState/Command, hourChimeState/Struck,
captureFiled, systemWrites, guiPanels, and NETWORK as a bareMetal target), so
nothing here is spelled by hand except the `+` level of a subscription filter.
"""

import configparser
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

try:                                       # the image installs it
    import apkaudio_contracts as contracts
except ImportError:                        # run from the checkout
    sys.path.insert(0, os.path.abspath(os.path.join(_HERE, '..', '..', '..', '..', 'contracts', 'python')))
    import apkaudio_contracts as contracts

from apkaudio_contracts import device_incoming   # noqa: E402
from apkaudio_contracts import families          # noqa: E402
from apkaudio_contracts import segments          # noqa: E402

_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))

CONTRACT_VERSION = getattr(contracts, 'CONTRACT_VERSION', None)
PINNED_CONTRACT_VERSION = (os.environ.get('APKOS_CONTRACTS_VERSION')
                           or _CONFIG.get('contracts', 'version', fallback=None))

ROOT = contracts.ROOT                                  # 'APK.audio'
SYSTEM = f'{ROOT}/System'


def sanitize_segment(raw):
    """Free text as one legal topic level — `apkaudio_contracts.segments`.

    netgear-agent and PLUGIN.PING address a host by this, so `10.201.100.164`
    is the level `10_201_100_164`.
    """
    return segments.sanitize_segment(str(raw))


# ------------------------------------------------------- what the plugins say

PROTOCOLS_ROOT = f'{SYSTEM}/Protocols'


def protocol_devices(protocol):
    """Every retained device document one protocol agent files: `…/Protocols/<p>/Device/#`."""
    return families.wildcard('protocols', proto=protocol, path=['Device'])


PING_FILTER = families.topic('protocols', proto='ping', path=['Device']) + '/+'
NETGEAR_FILTER = families.topic('protocols', proto='netgear', path=['Device']) + '/+/+'
KOMAND_ACTIVITY = families.topic('protocols', proto='komand', path=['Activity'])

MACHINE_ROOT = f'{SYSTEM}/BareMetal/MonitorProbes'
MACHINE_FILTER = device_incoming('MonitorProbes', ['+', '+'], 'detail')[0]

TopicError = families.TopicError


def candidate_topic(node):
    """One interface's "hello, it's me" (discovery_sweep._publish_candidates):
    `…/BareMetal/NETWORK/<node>/announce`. Raises TopicError for a node id the
    contract's address charset refuses."""
    return families.topic('bareMetal', target='NETWORK', path=[node, 'announce'])


# The device consoles devices present on the bus (device_panels.py):
# `…/Gui/Panels/<key>`, so the root is the family's wildcard minus its `#`.
PANELS_ROOT = families.wildcard('guiPanels')[:-2]


# ------------------------------------------------------- what this server says

DEVICE_GROUPS_STATE = families.topic('deviceGroupsState')
DEVICE_GROUPS_COMMAND = families.topic('deviceGroupsCommand')

HOUR_CHIME_STATE = families.topic('hourChimeState')
HOUR_CHIME_STRUCK = families.topic('hourChimeStruck')

CAPTURE_FILED = families.topic('captureFiled')
CAPTURE_POINT_POKE = families.topic('capturePointPoke')
# CAPTURE.Recorder src/topic.rs RECORD_TOPIC — ⏺ RECORD / ⏹ STOP (routes_record.py)
CAPTURE_RECORD = families.topic('protocols', proto='capture-recorder', path=['incoming', 'record'])
# CAPTURE.Recorder src/topic.rs FOCUS_ROOT / KILL_ROOT — F / K beside a Capture Timeline
# track (routes_record.py): one retained topic per unit, `<root>/<capture segment>`
CAPTURE_FOCUS = families.topic('protocols', proto='capture-recorder', path=['incoming', 'focus'])
CAPTURE_KILL = families.topic('protocols', proto='capture-recorder', path=['incoming', 'kill'])
# ARM_ROOT — Ⓡ record-arm on a track and its items: armed = asked on cadence, else best effort when idle
CAPTURE_ARM = families.topic('protocols', proto='capture-recorder', path=['incoming', 'arm'])
# CAPTURE.Recorder src/topic.rs MUTE_TOPIC (NOT retained: its `muted` table holds a mute) and
# REPEATS_TOPIC (retained: its word on repeating / muted readings) — routes_record.py
CAPTURE_MUTE = families.topic('protocols', proto='capture-recorder', path=['incoming', 'mute'])
CAPTURE_REPEATS = families.topic('protocols', proto='capture-recorder', path=['incoming', 'repeats'])
WRITES = families.topic('systemWrites')


def gui_display(name):
    """The default bus subject of one OS display (a manifest may name its own)."""
    return families.topic('gui', segments=['Display', name])


# The Tests pages (bench_asker.py, power_bench.py): `…/Protocols/test-bench/…`, under
# System/# because that is what a frame subscribes to — the old `APK.audio/Tests/…`
# tables were published retained and never reached a single page.
def test_bench(*path):
    """`APK.audio/System/Protocols/test-bench/<path…>`."""
    return families.topic('protocols', proto='test-bench', path=[str(p) for p in path])


TEST_BENCH_OPEN_FILTER = test_bench('incoming', 'open') + '/+'
TEST_BENCH_CONTROL_FILTER = test_bench('Device') + '/+/Control/+'
VISA_REPLY_FILTER = families.topic('protocols', proto='visa', path=['Device']) + '/+/+/+/Reply'
