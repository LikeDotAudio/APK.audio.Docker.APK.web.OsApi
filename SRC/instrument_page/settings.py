# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page's tunables (config.ini [instrument]) and the bus roots it reads."""

import os

import bus
import os_topics

import configparser


# Tunables live in config.ini beside this file, never here; an environment
# variable APKOS_INSTRUMENT_<KEY> wins over the file. (Beside the package now, in SRC/,
# as it was beside the one instrument_page.py.)
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config.ini'))


def _tunable(key):
    raw = os.environ.get(f'APKOS_INSTRUMENT_{key.upper()}') or _CONFIG.get('instrument', key)
    return float(raw)


BROKER_HOST = bus.BROKER_HOST
BROKER_PORT = bus.BROKER_PORT
PROTOCOLS_ROOT = os_topics.PROTOCOLS_ROOT
PANELS_ROOT = os_topics.PANELS_ROOT
RETAINED_WAIT_S = _tunable('retained_wait_s')
BROKER_ACK_S = _tunable('broker_ack_s')
