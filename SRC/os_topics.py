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

THE TOPICS THE CONTRACT DOES NOT DECLARE YET — System/DeviceGroups, HourChime,
Capture/Filed, Writes, Gui/Panels, and BareMetal/NETWORK (NETWORK is not in the
`bareMetalTarget` vocabulary) — are built on the contract's ROOT here, in this
file only; declaring them as families is handed to the contracts repo.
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

# One interface's "hello, it's me" (discovery_sweep._publish_candidates).
CANDIDATE_TOPIC = f'{SYSTEM}/BareMetal/NETWORK/{{node}}/announce'

# The device consoles devices present on the bus (device_panels.py).
PANELS_ROOT = f'{SYSTEM}/Gui/Panels'


# ------------------------------------------------------- what this server says

DEVICE_GROUPS_STATE = f'{SYSTEM}/DeviceGroups/State'
DEVICE_GROUPS_COMMAND = f'{SYSTEM}/DeviceGroups/Command'

HOUR_CHIME_STATE = f'{SYSTEM}/HourChime/State'
HOUR_CHIME_STRUCK = f'{SYSTEM}/HourChime/Struck'

CAPTURE_FILED = f'{SYSTEM}/Capture/Filed'
CAPTURE_POINT_POKE = families.topic('capturePointPoke')
WRITES = f'{SYSTEM}/Writes'


def gui_display(name):
    """The default bus subject of one OS display (a manifest may name its own)."""
    return families.topic('gui', segments=['Display', name])
