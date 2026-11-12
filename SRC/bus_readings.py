#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📡 What the plugins already said — the host work server.py used to do, read off the bus.

server.py used to reach past HTTP into the machine it ran on for two answers:

    "is this box there?"    `ping -c 1` and `ip neigh show`   (discovery_sweep.py)
    "what does the switch   `netgear-cli <read> --host …`    (netgear_switches.py)
     say about its ports?"

Both answers are published on the DataBus by a plugin whose whole job is that
question, from a container that holds exactly the capability it needs:

    APK.audio/System/Protocols/ping/Device/{ip}               PLUGIN.PING
        one JSON document per answering host, NOT retained, said on change and
        restated every 30 s; a host silent for two sweeps stops being said.
        { ip, mac, vendor, hostname, interface, subnet, rtt_ms, answered, status, … }
    APK.audio/System/Protocols/netgear/Device/{host}/{leaf}   PLUGIN.NETGEAR (netgear-agent)
        RETAINED, one envelope per leaf, `data` = the switch's own body verbatim —
        byte for byte what `netgear-cli` prints for the same endpoint.
    APK.audio/System/BareMetal/MonitorProbes/{probe}/{host}/incoming/detail   PLUGIN.MACHINE
        RETAINED, restated every 30 s; its `clock` block is that machine's clock
        discipline (what `timedatectl show` used to tell server.py), with the
        kernel's `boot_id` — so this process, in a container on the same
        kernel, finds the document about its OWN clock by matching boot_id.

So this module is a subscriber and nothing else (PLAN-3316.01 step 6.5). It
holds the last word of each, with the time it arrived, and answers from that.
It opens no raw socket, runs no subprocess, and talks to no switch.

WHAT A MISSING WORD MEANS — the owner's rule is that unreachable is dead and a
stored discovery is only a hint, so every answer here says how old it is:

  · PLUGIN.PING has said NOTHING at all since this process connected, or the
    address is outside every subnet it sweeps → `alive` is None ("cannot tell"),
    never False. A bench with the discovery profile down is not a dead bench.
  · the address is inside a swept subnet and has not been said for
    PING_FRESH_S → `alive` is False. Ping restates every 30 s and drops a host
    after two silent 60 s sweeps, so 75 s is two missed restatements.
  · a netgear leaf older than NETGEAR_FRESH_S is still handed back (a technician
    wants yesterday's port table when the switch is off) but marked stale, the
    way the snapshot file it replaces was.

THE BROKER is the one server.py already publishes to: APKOS_BROKER_HOST / PORT,
with APK_MQTT_USERNAME / APK_MQTT_PASSWORD when the broker wants them.
"""

import ipaddress
import json
import os
import socket
import threading
import time

import bus
import os_topics
from os_topics import sanitize_segment              # noqa: F401 — re-exported, the contract's rule
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

BROKER_HOST = bus.BROKER_HOST
BROKER_PORT = bus.BROKER_PORT

ROOT = os_topics.PROTOCOLS_ROOT
PING_FILTER = os_topics.PING_FILTER
NETGEAR_FILTER = os_topics.NETGEAR_FILTER
MACHINE_ROOT = os_topics.MACHINE_ROOT
MACHINE_FILTER = os_topics.MACHINE_FILTER

# Two missed 30 s restatements, plus a little for a slow sweep.
PING_FRESH_S = int(os.environ.get('APKOS_PING_FRESH_S', '75'))
# netgear-agent polls every 30 s; three missed polls is stale.
NETGEAR_FRESH_S = int(os.environ.get('APKOS_NETGEAR_FRESH_S', '120'))
# PLUGIN.MACHINE restates `detail` every 30 s; two missed restatements and the
# clock it describes is no longer known — nothing unverified is trusted.
CLOCK_FRESH_S = int(os.environ.get('APKOS_CLOCK_FRESH_S', '75'))
# How long after connecting before "never said" may mean "not there": one full
# restatement cycle, so a fresh process does not call the whole bench dead.
WARMUP_S = 35


class BusReadings:
    """The last word of PLUGIN.PING and netgear-agent, with its age."""

    def __init__(self, host=BROKER_HOST, port=BROKER_PORT, clock=time.monotonic):
        self.host, self.port, self.clock = host, port, clock
        self.lock = threading.Lock()
        self.ping = {}          # ip text -> (doc, received_at)
        self.netgear = {}       # (host segment, leaf) -> (envelope, received_at)
        self.netgear_topics = {}  # topic -> its key above, to clear by topic
        self.clocks = {}        # boot_id -> (clock block, host, received_at)
        self.connected_at = None
        self.last_ping_at = None
        self.error = None
        self.client = None

    # ------------------------------------------------------------- the feed

    def start(self):
        """Connect and subscribe, once. Never raises; the reason is kept."""
        if self.client is not None or not bus.available():
            if not bus.available():
                self.error = bus.MISSING
            return
        try:
            client = bus.client(f'apk-os-api-readings-{os.getpid()}')
            client.on_connect = self._on_connect
            client.on_message = self._on_message
            client.reconnect_delay_set(min_delay=1, max_delay=30)
            client.connect_async(self.host, self.port, keepalive=30)
            client.loop_start()
            self.client = client
        except Exception as exc:                     # noqa: BLE001 — reported, never fatal
            self.error = f'{type(exc).__name__}: {exc}'
            report.log('warn', f'⚠️  [READINGS] cannot reach the broker at {self.host}:{self.port}: {self.error}')

    def _on_connect(self, client, _userdata, _flags, reason, _properties=None):
        failed = getattr(reason, 'is_failure', None)
        if failed if failed is not None else (reason != 0):
            self.error = f'broker refused: {reason}'
            return
        self.error = None
        with self.lock:
            self.connected_at = self.clock()
        client.subscribe([(PING_FILTER, 0), (NETGEAR_FILTER, 0), (MACHINE_FILTER, 0)])

    def _on_message(self, _client, _userdata, message):
        self.feed(message.topic, message.payload)

    def feed(self, topic, payload):
        """One bus message in. Public so the tests can drive it without a broker."""
        now = self.clock()
        parts = topic.split('/')
        try:
            doc = json.loads(payload) if payload else None
        except ValueError:
            return
        with self.lock:
            if topic.startswith(f'{ROOT}/ping/Device/') and len(parts) == 6:
                if isinstance(doc, dict) and doc.get('ip'):
                    self.ping[str(doc['ip'])] = (doc, now)
                    self.last_ping_at = now
            elif topic.startswith(f'{ROOT}/netgear/Device/') and len(parts) == 7:
                # KEYED BY THE ENVELOPE'S `host`, NOT THE TOPIC LEVEL. PLUGIN.NETGEAR
                # files a switch under its device id (the serial) since c5db749,
                # and `host` — where the switch was reached — rides unmodified in
                # every envelope. The topic is remembered so a cleared retained
                # topic (an empty payload carries no host) still drops its key.
                if doc is None:
                    key = self.netgear_topics.pop(topic, None)
                    if key is not None:
                        self.netgear.pop(key, None)   # a retained topic cleared
                elif isinstance(doc, dict) and doc.get('host'):
                    key = (sanitize_segment(doc['host']), parts[6])
                    self.netgear_topics[topic] = key
                    self.netgear[key] = (doc, now)
            elif (topic.startswith(f'{MACHINE_ROOT}/') and len(parts) == 8
                  and parts[6:] == ['incoming', 'detail']):
                clock = doc.get('clock') if isinstance(doc, dict) else None
                if isinstance(clock, dict) and clock.get('boot_id'):
                    self.clocks[str(clock['boot_id'])] = (clock, parts[5], now)

    # -------------------------------------------------------- reachability

    def _swept(self):
        """The subnets PLUGIN.PING has reported hosts on — what it sweeps."""
        nets = set()
        for doc, _at in self.ping.values():
            try:
                nets.add(ipaddress.ip_network(str(doc.get('subnet')), strict=False))
            except ValueError:
                continue
        return nets

    @staticmethod
    def _address(host):
        """An IPv4 literal for `host`, resolving a name once if it has to."""
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            pass
        try:
            return socket.gethostbyname(host)
        except OSError:
            return None

    def reachability(self, host):
        """(alive, rtt_ms, note, mac) for one host, from PLUGIN.PING's word.

        alive is True, False, or None for "cannot tell" — see the header.
        """
        self.start()
        now = self.clock()
        ip = self._address(host)
        with self.lock:
            if self.error and self.connected_at is None:
                return None, None, f'no reachability: {self.error}', None
            if self.connected_at is None or now - self.connected_at < WARMUP_S:
                return None, None, 'reading the bus — PLUGIN.PING restates every 30 s', None
            if self.last_ping_at is None:
                return (None, None, 'PLUGIN.PING has said nothing on the bus '
                        '(is the discovery profile up?)', None)
            if ip is None:
                return None, None, f'{host} does not resolve to an address', None
            seen = self.ping.get(ip)
            if seen and now - seen[1] <= PING_FRESH_S:
                doc = seen[0]
                note = '' if doc.get('rtt_ms') is not None else 'answered ARP, not echo'
                return True, doc.get('rtt_ms'), note, (doc.get('mac') or None)
            age = f'{int(now - seen[1])} s ago' if seen else 'never since this process started'
            swept = self._swept()
            addr = ipaddress.ip_address(ip)
            inside = any(addr.version == net.version and addr in net for net in swept)
            if not inside:
                return (None, None, f'{ip} is outside every subnet PLUGIN.PING sweeps', None)
            return False, None, f'PLUGIN.PING last heard {ip} {age}', None

    # ------------------------------------------------------------- netgear

    def netgear_leaf(self, switch_host, leaf):
        """(envelope, age_s) for one netgear-agent leaf, or (None, None)."""
        self.start()
        now = self.clock()
        with self.lock:
            got = self.netgear.get((sanitize_segment(switch_host), leaf))
        if not got:
            return None, None
        return got[0], now - got[1]

    # --------------------------------------------------------------- clock

    def machine_clock(self, boot_id):
        """(clock block, host, age_s) PLUGIN.MACHINE said for the kernel
        `boot_id`, or (None, None, None) when nothing fresh was said — the
        caller reports that as unknown, never as synchronised."""
        self.start()
        now = self.clock()
        with self.lock:
            got = self.clocks.get(boot_id) if boot_id else None
        if not got or now - got[2] > CLOCK_FRESH_S:
            return None, None, None
        return got[0], got[1], now - got[2]

    def status(self):
        with self.lock:
            return {
                'broker': f'{self.host}:{self.port}',
                'connected': self.connected_at is not None,
                'error': self.error,
                'ping_hosts': len(self.ping),
                'netgear_leaves': len(self.netgear),
                'clocks': len(self.clocks),
            }


READINGS = BusReadings()
