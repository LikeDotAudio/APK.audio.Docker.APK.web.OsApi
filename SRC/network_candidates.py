#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📣 Every physical interface announces what is probably on the far end of it.

A cable that has a carrier goes SOMEWHERE. This module says so out loud, one
retained announcement per interface, before anything has logged into anything:

    hello, it's me — discover my switch

WHAT THIS OWNS
  · the CANDIDATE — an interface, plus the set of things its far end could be,
    plus the evidence for that guess. `enp12s0` is a switch candidate AND a
    router candidate; `wlp13s0` is a wifi-port candidate. Narrowing that set is
    confirmation, and confirmation is not this module's job.
  · the announcement grammar and the topic it goes out on.

WHAT THIS MUST NOT DO
  · speak to a switch, or to anything else on the wire. It reads /sys and
    nothing else. Not one packet leaves the host because of this file — which
    is what lets it run on every sweep on a bench with no route off the site.
  · write to disk, or hold state. `candidates()` is a fresh measurement every
    time it is called, and two callers get the same answer without a cache
    between them.
  · publish, or name the topic it is published on. It measures and returns
    rows; `discovery_sweep` builds the topic and puts them on the bus, because
    that module already owns the broker address, the one-shot publisher and the
    mute that keeps a slow broker from stalling a sweep. A second broker policy
    here is a second thing to get wrong, and a file that names a live topic it
    cannot talk to is a lie about the bus (the rule the retired `check.sh
    bushonesty` lane enforced; nothing enforces it now).

THE INTERFACE TABLE IS NOT COPIED HERE. `Baremetal:Manager/interfaces_report.py`
already walks /sys/class/net and already decides what counts as ethernet,
wireless, virtual and loopback — VIRTUAL_PREFIXES, the phy80211 test, the
`device` symlink test. That module is loaded by path and asked, exactly the way
`discovery_sweep` loads its builder, so the two cannot disagree about what a
physical interface is. It is a hand tool that nothing else runs (its own header
says so); calling `report_network()` from here is the first thing that does, and
it is a pure read.

WHY EVERY INTERFACE, AND NOT ONLY THE ONES THAT ANSWERED. The alternative was to
wait for an ICMP echo or an LLDP frame. A bench with nothing started then draws
an empty window, which is the state this was built to end: a technician who opens
this display should see the four ports of their own machine and what is probably
on each, immediately, and watch the guesses narrow. `confirmed` is false on every
row this module emits and no reader may treat a candidate as hardware.

  GET /api/network/candidates  -> the list, over HTTP. The same rows go out
                                  retained on the bus; `discovery_sweep`'s
                                  `os_topics.candidate_topic` is where that name lives.

A row's `id` is `<interface>-<mac without separators>`, which is stable across a
reboot and unique on a host with two identical NICs — the interface name alone
is not, since predictable naming can renumber when a card moves slot.
"""

import importlib.util
import os
import time

CODE_ROOT = os.path.dirname(os.path.abspath(__file__))

# RELATIVE TO THIS FILE, and by plain joins only. Two levels up from
# APK:web:OsApi/SRC is POD:APK, where APK:BareMetal is a sibling stack — so
# there is no probe for a repository root here and no ternary. That is not only
# simpler: a reader (or a checker) can fold a path built from `__file__` and
# joins to see that `report_network` below really exists in what gets loaded,
# and cannot fold a conditional. The old `check.sh dynimports` lane did exactly
# that fold; it was retired with the old orchestrator (2240c51e5) and nothing
# runs it now. An image without APK:BareMetal beside it gets None from
# _reporter(), as before.
REPORTER_PATH = os.path.abspath(os.path.join(
    CODE_ROOT, '..', '..',
    'APK:BareMetal', 'SRC', 'Baremetal:Manager', 'interfaces_report.py'))

# What a physical interface's far end could be, by the kind of interface it is.
# The ORDER IS THE HEADLINE: the first entry is what the announcement greets
# itself as, and the rest is what it has not ruled out. A cabled port leads with
# `switch` because on this bench it nearly always is one, and keeps `router`
# because the one carrying the default route is talking to one.
CANDIDATE_FOR = {
    'ethernet': ['switch', 'router', 'media converter', 'another host'],
    'wireless': ['wifi port', 'router', 'access point'],
}

# The module type each kind is declared as. These are folders under
# `APK:PODS/POD:APK/APK:data:NETWORK/SRC/`, reached by the Bare Metal Modules
# display
# through its `NETWORK` symlink — a candidate is a bare metal module before it
# is a device, which is what lets it be listed at all.
MODULE_FOR = {'ethernet': 'NETWORK/SWITCH', 'wireless': 'NETWORK/WIFI PORT'}

DASH = '-'


def _reporter():
    """`interfaces_report`, loaded by path. None if it is not there."""
    if not os.path.isfile(REPORTER_PATH):
        return None
    spec = importlib.util.spec_from_file_location(
        'apkos_interfaces_report', REPORTER_PATH)
    if not spec or not spec.loader:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def node_id(row):
    """`enp12s0-345A60BE6FE8` — the interface, and the MAC that pins it down."""
    mac = (row.get('mac') or '').replace(':', '').replace('-', '').upper()
    name = row.get('interface') or 'unknown'
    return f'{name}-{mac}' if mac and mac != DASH else name


def _evidence(row):
    """Everything true about this interface that supports the guess.

    A list and not a score. Whoever confirms a candidate needs to know WHICH of
    these held, and a number thrown over four booleans cannot be argued with.
    """
    found = []
    if row.get('state') == 'up':
        found.append('link up')
    if row.get('carrier') == 'yes':
        found.append('carrier')
    if row.get('addresses') not in (None, '', DASH):
        found.append('addressed')
    if row.get('default route') == 'yes':
        found.append('default route')
    if row.get('speed') not in (None, '', DASH):
        found.append(f"negotiated {row['speed']}")
    return found


def candidates():
    """One candidate per physical interface. Never raises, never empty by choice.

    An empty list means this host has no ethernet and no radio, which is a real
    answer about a very unusual machine — it is not the "nothing configured"
    that an unreachable inventory used to render.
    """
    module = _reporter()
    if not module:
        return []

    frame = module.report_network()
    physical = (frame.get('Network', {})
                     .get('blocks', {})
                     .get('Physical', {})
                     .get('data', []))

    now = int(time.time())
    out = []
    for row in physical:
        kind = row.get('kind')
        if kind not in CANDIDATE_FOR:
            continue
        may_be = CANDIDATE_FOR[kind]
        out.append({
            'hello': f'{may_be[0]} candidate',
            'id': node_id(row),
            'interface': row.get('interface'),
            'kind': kind,
            'module': MODULE_FOR[kind],
            'candidate_for': may_be,
            'evidence': _evidence(row),
            # NOTHING HERE IS CONFIRMED and no reader may pretend otherwise.
            # The far end has not been asked a single question.
            'confirmed': False,
            'mac': row.get('mac'),
            'speed': row.get('speed'),
            'local': row.get('addresses'),
            'state': row.get('state'),
            'carrier': row.get('carrier'),
            'driver': row.get('driver'),
            'announced_at': now,
        })
    return out


def list_candidates():
    """A (payload, status) pair, the shape `server.py` sends straight out."""
    rows = candidates()
    return {'candidates': rows, 'count': len(rows)}, 200


if __name__ == '__main__':
    for candidate in candidates():
        print(f"{candidate['hello']:>22}  {candidate['interface']:<10} "
              f"{','.join(candidate['evidence']) or 'no evidence'}")
