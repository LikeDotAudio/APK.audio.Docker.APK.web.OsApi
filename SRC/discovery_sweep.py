#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🔁 The sweep — discovery, checked on, over and over.

The Discovered display answers "what is out there". The Capture Points display
answers "where can a probe go". Both were built the same way: a script somebody
ran, writing a folder of panels that were true at the moment they were written
and never afterwards. So the bench found a Nest Mini on Monday, the points sheet
was drawn on Tuesday, and by Thursday the table said `offline` about four
instruments that were sitting there powered on — because `offline` in that table
never meant "it is not answering", it meant "nobody has asked since the day this
file was written".

This is the thing that asks. It runs for as long as the server does and it does
three things on a cadence:

    DERIVE     the capture points from the discovery snapshots, so a device the
               scan found five seconds ago has its points before anybody looks.
    VALIDATE   every point that carries an address — one reachability verdict
               per BOX, not per point, read off PLUGIN.PING's documents on the
               bus (its echo and ARP, and the MAC that answered) — so `status`
               is a measurement rather than a memory. This process sends no
               packet itself: that host work moved to the plugin with the
               capability for it (PLAN-3316.01).
    REPORT     the rows on the bus and the sweep itself on `SWEEP_TOPIC`, with
               `next_at` in it, so a panel can count down to the next one
               instead of leaving a reader wondering whether anything is still
               running.

Two cadences, not one. The full sweep runs every `SWEEP_INTERVAL_S`; a much
cheaper watch runs every `WATCH_INTERVAL_S` and fingerprints the discovery
folder, so a scan that lands a new device triggers a sweep immediately rather
than at the top of the next minute. That is the whole answer to "the points
should be updated when new devices are discovered": the discovery tree changing
IS the trigger, whichever process wrote it — the Rust mirror, a hand-run
builder, or a file dropped in by a deploy.

Panel FILES are written only when something actually changed, and the rows go on
the bus every sweep regardless. The split is deliberate and is the same one
`discovered.rs` makes: the file is the cold start a page load reads, the bus is
what is true now. Rewriting 26 tracked JSON files every minute would leave the
working tree permanently dirty and bury real edits under a regenerated snapshot,
which is a high price for a `checked` stamp that moved by sixty seconds.

Nothing here shells out through a shell. The addresses come off a discovery
panel — which is to say, off the network — and go into an argv list after being
checked against a charset.
"""

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

# The interfaces' own announcements, published on this sweep's cadence. Soft,
# for the reason every other optional import here is soft: a sweep that cannot
# announce candidates is still a sweep, and the console says which half is
# missing rather than the server failing to start.
try:
    import network_candidates
except Exception as _candidates_error:            # noqa: BLE001 — reported, never fatal
    network_candidates = None
    report.log('warn', f'⚠️  [SWEEP] candidates not available: {_candidates_error}')

import bus
import os_roots
import os_topics
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

# The reachability PLUGIN.PING publishes. Soft, like every optional import here:
# without it the sweep still derives points, and every verdict says it cannot tell.
try:
    import bus_readings
except Exception as _readings_error:              # noqa: BLE001 — reported, never fatal
    bus_readings = None
    report.log('warn', f'⚠️  [SWEEP] bus readings not available: {_readings_error}')

# Not this file's folder: the display trees are web-static's. See os_roots.
OS_ROOT = os_roots.OS_ROOT
# The CHECKOUT, found rather than counted: this file sits in
# APK:web:OsApi/SRC/, four rungs below the repository root, and every use below
# is a script in .apk.scripts/ or a cwd for one, so it is the checkout that is
# wanted here and not the portal beside it.
REPOSITORY_ROOT = os_roots.REPOSITORY_ROOT
BUILDER_PATH = os.path.join(REPOSITORY_ROOT, '.apk.scripts', 'build_capture_points.py')

# How often the whole bench is asked. A minute is chosen against what the answer
# is worth: an instrument that goes down is worth knowing about inside the time
# somebody would take to walk over and look, and 355 discovered rows resolve to
# well under a hundred pingable boxes, which is one second of network at this
# concurrency. Turn it down for a quiet bench, not up for a busy one — the cost
# is per box, not per point.
SWEEP_INTERVAL_S = int(os.environ.get('APKOS_SWEEP_INTERVAL', '60'))

# THREE CADENCES FOR THE PROBE, NOT ONE FOR EVERYTHING.
#
# The full sweep above rebuilds panels and is priced for that. Asking one box
# whether it is still there is a thousand times cheaper, and the three cases are
# worth very different amounts:
#
#   a working connection   asking again soon tells you nothing you were not
#                          just told. Its clock runs from its LAST CONTACT, so
#                          a box that answered thirty seconds ago is not asked
#                          again for five minutes -- and one that has been quiet
#                          for four is asked in one.
#   recently dead          the interesting case, and the only one where the
#                          answer is likely to CHANGE. A box that has just
#                          stopped answering is either coming back or it is not,
#                          and that is worth knowing in half a minute.
#   long dead              still asked, because a bench that has been off all
#                          weekend comes back on a Monday -- but at the slower
#                          rate, since the answer has been the same for hours.
#
# Measured against cost, not taste: each is now a dictionary lookup in
# bus_readings (PLUGIN.PING does the echoing), and the dead set is by definition
# the small one.
LIVE_INTERVAL_S = int(os.environ.get('APKOS_SWEEP_LIVE_INTERVAL', '300'))
DEAD_FRESH_INTERVAL_S = int(os.environ.get('APKOS_SWEEP_DEAD_FRESH_INTERVAL', '30'))
DEAD_INTERVAL_S = int(os.environ.get('APKOS_SWEEP_DEAD_INTERVAL', '60'))

# How long "recently" lasts. After this, a dead box drops to DEAD_INTERVAL_S.
DEAD_FRESH_WINDOW_S = int(os.environ.get('APKOS_SWEEP_DEAD_FRESH_WINDOW', '600'))

# How often the discovery folder is fingerprinted. Cheap — a stat per file — and
# it is what makes a newly discovered device turn into capture points now rather
# than at the top of the next sweep.
WATCH_INTERVAL_S = int(os.environ.get('APKOS_SWEEP_WATCH_INTERVAL', '5'))

# One echo, one second, sixteen at a time. Same timeout as the hand poke in
# server.py and for the same reason: a box that needs three seconds to answer is
# not answering as far as a person watching a table is concerned.
PROBE_TIMEOUT_S = 1
PROBE_WORKERS = int(os.environ.get('APKOS_SWEEP_WORKERS', '16'))

# What may be handed to ping. Hostnames, IPv4, IPv6 and the bracketed form, and
# nothing that could be read as anything else.
ADDRESS_OK = re.compile(r'^[A-Za-z0-9._:%\[\]-]{1,255}$')

BROKER_HOST = bus.BROKER_HOST
BROKER_PORT = bus.BROKER_PORT

# How long to stop trying after the broker refuses or hangs. paho's one-shot
# publisher is synchronous, and this loop reports itself several times a sweep:
# without a mute, a broker that is merely SLOW to refuse turns every phase change
# into a stall, and the sweep whose whole job is to be timely becomes the thing
# waiting on a socket. It comes back on its own after this.
BROKER_MUTE_S = 30

# The CAD sheets, rebuilt when the bench changes. BOTH steps, in this order:
# the archive is drawn FROM the simulation model, so redrawing it without
# rebuilding the model first would redraw yesterday's bench in today's layout
# and look like it had worked.
DRAWING_PATH = [os.path.join(REPOSITORY_ROOT, '.apk.scripts', 'build_simulation_model.py'),
                os.path.join(REPOSITORY_ROOT, '.apk.scripts', 'build_schematic_archive.py')]
DRAWING_ENABLED = os.environ.get('APKOS_SWEEP_DRAWING', '1') not in ('0', 'no', 'false')


# --------------------------------------------------------------------------
# The builder, loaded by path
#
# `.apk.scripts` cannot be imported by name — the colon is not a module name —
# and copying its rules in here would put the definition of what a capture point
# IS in two files that would then disagree. So the file is loaded as a module
# and its `build`/`collect` are called directly.
# --------------------------------------------------------------------------

_builder = None
_builder_error = None
_builder_stamp = None


def builder():
    """`build_capture_points` as a module, or None if it could not be loaded.

    RELOADED WHEN THE FILE CHANGES, and that is not an optimisation — it is what
    stops this server from going on applying a rule that has been deleted. The
    module was loaded once per process and kept forever, so on 2026-09-07, when
    PTP stopped being a capture point, a shell that had been up since before the
    edit went on deriving PTP points and WRITING THE PANEL BACK every fifteen
    seconds, several minutes after the folder had been removed twice. Nothing was
    wrong and nothing said anything: the builder on disk was correct, the display
    was drawing a tab from a file, and the only way to tell them apart was the
    mtime of a folder.

    So the source's mtime is the cache key. A rule is a fact about this
    repository, not about when this process started.
    """
    global _builder, _builder_error, _builder_stamp
    try:
        stamp = os.path.getmtime(BUILDER_PATH)
    except OSError:
        stamp = None
    if (_builder is not None or _builder_error is not None) and stamp == _builder_stamp:
        return _builder
    _builder_stamp = stamp
    _builder_error = None
    try:
        specification = importlib.util.spec_from_file_location('apk_build_capture_points',
                                                      BUILDER_PATH)
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        _builder = module
    except Exception as exc:                      # noqa: BLE001 — reported, never fatal
        _builder_error = f'{type(exc).__name__}: {exc}'
        report.log('warn', f'⚠️  [SWEEP] cannot load {BUILDER_PATH}: {_builder_error}')
    return _builder


# --------------------------------------------------------------------------
# The probe
# --------------------------------------------------------------------------

def host_of(address):
    """The host out of whatever form a point wrote its address in.

    `44.44.44.150:8009` is an endpoint and ping wants the box. IPv6 in brackets
    keeps its colons, which is the whole reason for the brackets.
    """
    text = str(address or '').strip()
    if text.startswith('['):
        return text[1:].split(']')[0]
    if text.count(':') == 1:
        return text.split(':')[0]
    return text


def ping(host):
    """Is this box there? Returns (alive, rtt_ms, note); alive is None if nobody can tell.

    READ OFF THE BUS, NOT ASKED. This was `ping -c 1` from inside the web
    server — host work in the one process a browser talks to, which is why the
    `os-api` container had to switch the whole sweep off (PLAN-3316.01). The
    question is PLUGIN.PING's whole job: it echoes and ARPs every local address
    each minute from a container that holds NET_RAW and nothing else, and says
    each host that answers at `System/Protocols/ping/Device/{ip}`. So this asks
    `bus_readings`, which holds that word and how old it is. "Cannot tell" (the
    plugin is silent, the address is outside what it sweeps) stays None — never
    a confident False about a bench nobody looked at.
    """
    if bus_readings is None:
        return None, None, 'bus_readings is not available, so nothing can say'
    alive, rtt_ms, note, _mac = bus_readings.READINGS.reachability(host)
    return alive, rtt_ms, note


def neighbour_mac(host):
    """The MAC PLUGIN.PING read for this address when it last answered, if any.

    From the same document as the echo — ping reads the kernel's neighbour
    table after its sweep, and ARP-replies carry the MAC directly. Only
    meaningful on the same segment — a box behind a router resolves to the
    router — which is why it is COMPARED against a MAC the scan recorded and
    never reported as identity on its own.
    """
    if bus_readings is None:
        return None
    alive, _rtt, _note, mac = bus_readings.READINGS.reachability(host)
    return mac.lower() if (alive and mac) else None


def probe(address, expected_mac=''):
    """Ask one box whether it is there. Returns a verdict dict, never raises."""
    host = host_of(address)
    verdict = {
        'address': address, 'host': host, 'alive': None, 'rtt_ms': None,
        'mac_expected': (expected_mac or '').strip().lower() or None,
        'mac_seen': None, 'mac_matches': None, 'note': '',
    }
    if not host:
        verdict['note'] = 'no address'
        return verdict
    if not ADDRESS_OK.match(host):
        verdict['note'] = f'not an address this will hand to ping: {host}'
        return verdict

    alive, rtt_ms, note = ping(host)
    verdict.update(alive=alive, rtt_ms=rtt_ms, note=note)
    if alive:
        seen = neighbour_mac(host)
        verdict['mac_seen'] = seen
        expected = verdict['mac_expected']
        # Null is "no MAC to compare against", not "no": most rows are
        # discovered through a gateway that answers ARP for the box, and "we
        # cannot tell" is a different answer from "it is the wrong box".
        verdict['mac_matches'] = (seen == expected) if (expected and seen) else None
    return verdict


# --------------------------------------------------------------------------
# The sweep state — what the countdown reads
# --------------------------------------------------------------------------

STATE_LOCK = threading.Lock()
STATE = {
    'state': 'starting',       # starting | idle | deriving | validating | writing | drawing | stopped
    'sweep': 0,                # how many have finished
    'interval_s': SWEEP_INTERVAL_S,
    'watch_interval_s': WATCH_INTERVAL_S,
    'started_at': None,        # this sweep began
    'finished_at': None,       # last sweep ended
    'next_at': None,           # when the next one is due — what the panel counts down to
    'duration_s': None,
    'trigger': '',             # cadence | change | request | boot
    'devices': 0,
    'points': 0,
    'checked': 0,              # boxes asked in this sweep
    'boxes': 0,                # boxes there were to ask
    'online': 0,
    'offline': 0,
    'unasked': 0,              # points with no address — nothing to ping
    'written': 0,              # panel files rewritten last sweep
    'changed': [],             # what moved since the sweep before
    'drawn_at': None,          # when the CAD sheets were last redrawn
    'note': '',
    # An IDENTITY, not a path: the module's served name, kept stable across a
    # container move so the log does not split one writer into two. The rule
    # is stated once, in server.py's path note. PLAN-960.01.
    'by': 'APK:OS/discovery_sweep.py',
}

_wake = threading.Event()
_next_trigger = ['boot']
_last_fingerprint = [None]
_last_digests = {}
# None until the first sweep has run. A baseline, not an empty bench: seeded with
# `set()` the opening sweep reported every device on the network as having just
# appeared, which is the one moment that claim is guaranteed to be false.
_last_devices = [None]


def status():
    """A copy of the sweep state, for the HTTP endpoint and the panel."""
    with STATE_LOCK:
        state = dict(STATE)
    state['now'] = int(time.time())
    if state.get('next_at'):
        state['seconds_to_next'] = max(0, int(state['next_at'] - state['now']))
    return state


def _set(_publish_it=True, **fields):
    """Move the sweep state, and by default say so on the bus.

    `_publish_it=False` for progress ticks. Every publish here opens its own
    short-lived connection to the broker (paho's one-shot publisher), so
    reporting each of a hundred boxes as it answers would cost a hundred
    connections to move a number nobody is reading at that resolution — the
    phases are what a countdown needs, and the count catches up with them.
    """
    with STATE_LOCK:
        STATE.update(fields)
    if _publish_it:
        _publish_state()


def request(trigger='request'):
    """Sweep now. Returns the state as it stands when the request is queued."""
    _next_trigger[0] = trigger
    _wake.set()
    return status()


# --------------------------------------------------------------------------
# Reporting on the bus
# --------------------------------------------------------------------------

_broker_muted_until = [0.0]


def _publish(messages):
    """Best effort, never fatal. A sweep that could not be reported still ran."""
    if not messages:
        return None
    if time.time() < _broker_muted_until[0]:
        return 'broker is not answering — the sweep is on disk, not on the bus'
    if not bus.available():
        _broker_muted_until[0] = time.time() + BROKER_MUTE_S
        return 'paho-mqtt is not installed, so the sweep is not on the bus'
    try:
        bus.publish_many(messages, client_id='apkos-sweep')
        return None
    except Exception as err:                      # noqa: BLE001 — any broker fault
        _broker_muted_until[0] = time.time() + BROKER_MUTE_S
        report.log('warn', f'⚠️  [SWEEP] broker did not take the sweep: {err} '
              f'— muted for {BROKER_MUTE_S}s')
        return f'broker did not take the sweep: {err}'


def _publish_state():
    module = builder()
    if not module:
        return
    _publish([{'topic': module.SWEEP_TOPIC,
               'payload': json.dumps(status()),
               'retain': True}])


def _publish_rows(panels, everything):
    """Every category's rows on its own live topic — the panels' own `topic`.

    Retained, because a table that loads between sweeps has to show something,
    and what it should show is the last thing that was true rather than the
    snapshot baked into the file whenever it was last written.
    """
    module = builder()
    if not module:
        return
    messages = []
    for entry in panels:
        messages.append({
            'topic': f'{module.LIVE_TABLE_PREFIX}/{entry["category"]}',
            'payload': json.dumps(entry['points']),
            'retain': True,
        })
    messages.append({
        'topic': f'{module.LIVE_TABLE_PREFIX}/all_points',
        'payload': json.dumps(everything),
        'retain': True,
    })
    return _publish(messages)


# Where an interface's own announcement goes. `{node}` is the candidate's `id`
# — `<interface>-<mac>`, coined by `network_candidates.node_id()`.
#
# THE TOPIC IS SPELLED HERE AND NOWHERE ELSE, because this is the file that can
# actually send it. `network_candidates.py` deliberately holds no bus client, so
# a copy of this name over there would be a live topic nothing in that file
# talks to. The old `check.sh bushonesty` lane refused exactly that; it was
# retired with the old orchestrator (2240c51e5) and nothing checks it now, so
# the rule lives in this comment: whoever renames this family should be reading
# the publisher while they do it.
candidate_topic = os_topics.candidate_topic


def _publish_candidates():
    """Every physical interface's "hello, it's me" — retained, one per interface.

    NOT DISCOVERY, and deliberately upstream of it. The rest of this sweep
    reports what ANSWERED; this reports what is on the far end of a cable that
    has a carrier, which is a guess with its evidence attached and is marked
    `confirmed: false` on every row. It is here rather than in its own service
    because it is one /sys walk on a cadence that already exists, and a bench
    with no agent running should still see its own four ports.

    RETAINED, for the reason PLAN-391.01 gives about the port table: a window
    opened between sweeps has to show something, and the last thing that was
    true beats a blank one.
    """
    if not network_candidates:
        return None
    try:
        rows = network_candidates.candidates()
    except Exception as err:                      # noqa: BLE001 — never fatal
        report.log('warn', f'⚠️  [SWEEP] candidates not announced: {err}')
        return None
    messages = []
    for row in rows:
        try:
            topic = candidate_topic(row['id'])
        except os_topics.TopicError as err:      # an interface name the contract refuses
            report.log('warn', f'⚠️  [SWEEP] candidate {row.get("id")!r} not announced: {err}')
            continue
        messages.append({'topic': topic, 'payload': json.dumps(row), 'retain': True})
    return _publish(messages)


# --------------------------------------------------------------------------
# Validating — one question per box, stamped onto every point on it
# --------------------------------------------------------------------------

# The last real answer for each address, so a rebuilt point does not lose it.
# `verdict` and `checked` blank means NOBODY HAS ASKED, and that has to keep
# meaning that -- it is the difference the table is built on.
_LAST_VERDICT = {}


def _probe_all(by_address, addresses):
    """Ask the given addresses, in parallel, reporting progress as it goes."""
    verdicts = {}
    if not addresses:
        return verdicts
    with ThreadPoolExecutor(max_workers=max(1, PROBE_WORKERS)) as pool:
        done = 0
        for address, verdict in zip(addresses, pool.map(
                lambda a: probe(a, (by_address[a][0].get('_mac') or '')), addresses)):
            verdicts[address] = verdict
            done += 1
            if done % 8 == 0:
                _set(_publish_it=False, checked=done)
    return verdicts


def _carry_verdicts(by_address, skip, counts):
    """Re-apply the remembered answer to every address that was not asked."""
    for address, rows in by_address.items():
        if address in skip:
            continue
        held = _LAST_VERDICT.get(address)
        if not held:
            continue                      # never asked: stays blank, correctly
        for point in rows:
            point['verdict'] = held['verdict']
            point['checked'] = held['checked']
            point['_rtt_ms'] = held.get('rtt')
            if held.get('status'):
                point['status'] = held['status']
            if held.get('state'):
                point['_row_state'] = held['state']
        bucket = ('online' if held.get('state') == 'online'
                  else 'offline' if held.get('state') == 'offline' else 'unasked')
        counts[bucket] += len(rows)


def _apply_verdicts(by_address, verdicts, stamp, counts):
    """Write one box's answer onto every point that sits on it.

    Shared by the full sweep and the fast re-probe so the two cannot drift on
    what `online`, `no reply` and `could not ask` mean -- three states, and the
    third is not the second. It also winds each address's clock, which is what
    the three cadences are measured from.
    """
    # ONLY WHAT WAS ACTUALLY ASKED. Walking every address and reading a missing
    # verdict as `alive: None` stamped "could not ask" onto boxes that were
    # simply not due, then counted them -- 660 answers for 345 points, and every
    # one of them wrong. An address absent from `verdicts` was not asked, which
    # is `_carry_verdicts`'s business and not this function's.
    for address in verdicts:
        rows = by_address.get(address) or []
        verdict = verdicts[address]
        alive = verdict.get('alive')
        rtt = verdict.get('rtt_ms')
        _note_probe(address, alive)
        if alive:
            text = 'online' if verdict.get('mac_matches') is not False else 'online · other box'
            state, status_text = 'online', 'online'
        elif alive is False:
            text, state, status_text = 'no reply', 'offline', 'offline'
        else:
            # ping itself is missing or the address was unusable — the honest
            # answer is that the question could not be asked.
            text, state, status_text = verdict.get('note') or 'could not ask', None, None
        _LAST_VERDICT[address] = {'verdict': text, 'checked': stamp, 'rtt': rtt,
                                  'status': status_text, 'state': state}
        for point in rows:
            point['verdict'] = text
            point['checked'] = stamp
            point['_rtt_ms'] = rtt
            if status_text:
                point['status'] = status_text
            if state:
                point['_row_state'] = state
        if alive:
            counts['online'] += len(rows)
        elif alive is False:
            counts['offline'] += len(rows)
        else:
            counts['unasked'] += len(rows)



# What each address has done and when, so the three cadences above have
# something to be measured from. Keyed by address, because that is what is
# probed — a box's six points share one clock and one echo.
#
#   asked       when the last probe went out
#   answered    when it last said yes. THE "last command" the live cadence
#               counts from: a box heard from thirty seconds ago is not worth
#               asking again for five minutes.
#   dead_since  when it first stopped answering, cleared the moment it answers
#               again. It is what tells RECENTLY dead from long dead.
_ADDRESS_CLOCK = {}
_CLOCK_LOCK = threading.Lock()


def _note_probe(address, alive, now=None):
    """Record what one address just did. Returns its clock entry."""
    now = now or time.time()
    with _CLOCK_LOCK:
        clock = _ADDRESS_CLOCK.setdefault(
            address, {'asked': 0.0, 'answered': None, 'dead_since': None})
        clock['asked'] = now
        if alive:
            clock['answered'] = now
            clock['dead_since'] = None
        elif alive is False and clock['dead_since'] is None:
            clock['dead_since'] = now
        # `alive is None` is "could not ask" -- neither alive nor dead, and it
        # must not start a death clock. A missing `ping` binary is not a box
        # going down, and treating it as one would put the whole bench into the
        # fast cadence for a fault that is on this machine.
        return dict(clock)


def due_at(clock, now):
    """When this address should next be asked, by which of the three it is."""
    if clock is None:
        return now                       # never asked: ask now
    if clock.get('dead_since'):
        recent = (now - clock['dead_since']) <= DEAD_FRESH_WINDOW_S
        return clock['asked'] + (DEAD_FRESH_INTERVAL_S if recent else DEAD_INTERVAL_S)
    if clock.get('answered'):
        # From the last CONTACT, not the last probe. That is what makes it
        # "five minutes since the last command" rather than a fixed timetable.
        return clock['answered'] + LIVE_INTERVAL_S
    return clock.get('asked', 0.0) + DEAD_INTERVAL_S


def addresses_due(addresses, now=None):
    """Which of these are due a probe, and what tier each one is in."""
    now = now or time.time()
    due, tiers = [], {'live': 0, 'dead_fresh': 0, 'dead': 0, 'new': 0}
    with _CLOCK_LOCK:
        clocks = {a: dict(_ADDRESS_CLOCK[a]) if a in _ADDRESS_CLOCK else None
                  for a in addresses}
    for address in addresses:
        clock = clocks[address]
        if due_at(clock, now) > now:
            continue
        due.append(address)
        if clock is None:
            tiers['new'] += 1
        elif clock.get('dead_since'):
            tiers['dead_fresh' if (now - clock['dead_since']) <= DEAD_FRESH_WINDOW_S
                  else 'dead'] += 1
        else:
            tiers['live'] += 1
    return due, tiers


def stamp_verdicts(points):
    """Ask every box once and write the answer onto each of its points.

    Grouped by address first. A supply's mains input, its DC output and its
    control bus are three rows and one box; three echoes would be three times
    the traffic for one answer, and would still not tell them apart.

    A point with no address is left alone rather than called offline. It is a
    GPIB card in a slot, or a mains terminal on a box the scan reached through a
    gateway — there is nothing to ping, and saying `offline` about it would be
    inventing a measurement that was never taken.
    """
    stamp = time.strftime('%Y-%m-%d %H:%M:%S')
    by_address = {}
    for point in points:
        address = (point.get('_address') or '').strip()
        if address:
            by_address.setdefault(address, []).append(point)

    counts = {'online': 0, 'offline': 0, 'unasked': 0}
    # ONLY WHAT IS DUE. A box answering happily is on the five-minute tier, so
    # re-asking it because the panel rebuild came round would throw the whole
    # schedule away -- the sweep would be the cadence again, for everything.
    due, tiers = addresses_due(list(by_address))
    _set(state='validating', boxes=len(by_address), checked=0, due=len(due),
         tiers=tiers)

    verdicts = _probe_all(by_address, due)
    _set(checked=len(verdicts))

    _apply_verdicts(by_address, verdicts, stamp, counts)
    # Everything NOT asked keeps the answer it already had. The points are
    # rebuilt from the discovery snapshots every sweep, so without this a box
    # on the five-minute tier would come back blank four sweeps out of five and
    # read as "never checked" -- which is a real state, and would stop being
    # true only for the boxes that happened to be due.
    _carry_verdicts(by_address, skip=set(due), counts=counts)

    for point in points:
        if not (point.get('_address') or '').strip():
            # Nothing to ping — a GPIB card in a slot, a mains terminal, a
            # multicast group. Not a failure and not a silence: the state on
            # these comes off the bus, where the VISA heartbeat re-verifies an
            # instrument every minute, so the verdict says WHERE the answer came
            # from rather than pretending the point was probed.
            point['verdict'] = f'bus says {point.get("status") or "unknown"}'
            point['checked'] = stamp
            counts['unasked'] += 1

    _set(online=counts['online'], offline=counts['offline'], unasked=counts['unasked'])


# --------------------------------------------------------------------------
# One sweep
# --------------------------------------------------------------------------

# Fields that move on every sweep whether or not anything about the bench did.
# Excluded from the digest that decides whether a panel FILE is rewritten, so an
# idle bench does not churn 26 tracked files a minute for a moved clock.
VOLATILE = ('checked', '_rtt_ms')

# The same idea one level up. `_digest` compares POINTS; this compares whole
# PANELS, and a panel carries `snapshot_at` in its header as well as the two
# stamps on every row.
VOLATILE_ANYWHERE = ('checked', '_rtt_ms', 'snapshot_at')


def _digest(points):
    body = json.dumps([{k: v for k, v in point.items() if k not in VOLATILE}
                       for point in points], sort_keys=True)
    return hashlib.sha1(body.encode('utf-8')).hexdigest()


def _stable(node):
    """A panel with its timestamps taken out, so two of them can be compared."""
    if isinstance(node, dict):
        return {k: _stable(v) for k, v in node.items() if k not in VOLATILE_ANYWHERE}
    if isinstance(node, list):
        return [_stable(item) for item in node]
    return node


def _unchanged_on_disk(path, panel):
    """Is the panel already on disk the same one, timestamps aside?

    `_last_digests` lives in THIS process, so it is empty on the first sweep
    after every boot and all 26 tracked panels are rewritten whether or not the
    bench moved. Measured on 2026-08-28: one sweep of a cold server produced
    **1208 changed lines across 26 files, every one of them a `checked`, an
    `_rtt_ms` or a `snapshot_at`** — no point, no verdict, no address. That is a
    permanently dirty working tree in which a real edit cannot be seen, and it
    is what `PLAN-01.05` was opened about.

    The docstring at the top of this file already made the call — the file is
    the cold start a page load reads, the bus is what is true now, and a
    `checked` stamp that moved by sixty seconds is not worth rewriting a tracked
    file for. This is the half of it that was missing: the in-memory guard could
    not survive a restart, and reading the answer back off disk is what makes it.

    Unreadable or absent counts as changed, so a corrupt file gets replaced.
    """
    try:
        with open(path, encoding='utf-8') as handle:
            return _stable(json.load(handle)) == _stable(panel)
    except (OSError, ValueError):
        return False


def _fingerprint(directory):
    """What the discovery folder looks like, cheaply. Any change means sweep."""
    marks = []
    for dirpath, _dirs, files in os.walk(directory):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            path = os.path.join(dirpath, name)
            try:
                file_status = os.stat(path)
            except OSError:
                continue
            marks.append(f'{path}:{int(file_status.st_mtime)}:{file_status.st_size}')
    return hashlib.sha1('\n'.join(marks).encode('utf-8')).hexdigest()


def _device_names(points):
    return {f'{point["family"]} · {point["device"]}' for point in points}


def sweep_once(trigger='cadence'):
    """Derive, validate, write what changed, report. Returns the sweep state."""
    module = builder()
    if not module:
        _set(state='idle', note=f'capture point builder unavailable: {_builder_error}',
             next_at=int(time.time()) + SWEEP_INTERVAL_S)
        return status()

    started = time.time()
    _set(state='deriving', trigger=trigger, started_at=int(started), note='',
         next_at=int(started) + SWEEP_INTERVAL_S)

    try:
        panels = module.collect()
    except FileNotFoundError as missing:
        _set(state='idle', note=f'no discovery snapshots at {missing}',
             finished_at=int(time.time()),
             next_at=int(time.time()) + SWEEP_INTERVAL_S)
        return status()

    everything = [point for entry in panels for point in entry['points']]
    _set(points=len(everything), devices=len(_device_names(everything)))

    stamp_verdicts(everything)

    # What moved. Said out loud because a sweep that finds nothing new should
    # look different from a sweep that found a device arrive, and both look
    # identical from a table that simply has one more row in it.
    devices = _device_names(everything)
    if _last_devices[0] is None:
        changed = []
    else:
        appeared = sorted(devices - _last_devices[0])[:12]
        vanished = sorted(_last_devices[0] - devices)[:12]
        changed = [f'+ {name}' for name in appeared] + [f'- {name}' for name in vanished]
    _last_devices[0] = devices

    _set(state='writing', changed=changed)

    written = 0
    # THE SAME FOLDER PLACES THE BUILDER WRITES, NOT THE ONES DISCOVERY USES.
    #
    # `collect()` hands back each panel at its path in `0_discovered/`, and
    # `build()` renumbers those through `unique_order_tree` before writing --
    # the roll-up claims place 0, so `1_Lab_Instruments` becomes
    # `2_Lab_Instruments` and every family behind it shifts. This loop used
    # `entry['relative']` raw and therefore wrote a SECOND tree beside the
    # builder's: `1_Lab_Instruments` next to `2_Lab_Instruments`, `0_NMOS` next
    # to `1_NMOS`, 13 panels duplicated in each.
    #
    # The shell opens the builder's copy. So every verdict this sweep measured
    # was written into folders nothing displays, and the table went on showing
    # the builder's blank `verdict` and its inherited `offline` -- which is the
    # exact fault this whole file was written to end, reintroduced by a path.
    places = module.unique_order_tree(
        [entry['relative'].replace(os.sep, '/') for entry in panels]
        + [module.ALL_POINTS_RELATIVE])

    for entry in panels:
        key = places[entry['relative'].replace(os.sep, '/')]
        path = os.path.join(module.OUT_DIR, *key.split('/'))
        digest = _digest(entry['points'])
        if _last_digests.get(key) == digest and os.path.isfile(path):
            continue
        _last_digests[key] = digest
        built = module.panel(entry['category'], entry['family'],
                             entry['points'], key)
        if _unchanged_on_disk(path, built):
            continue
        module.write_json(path, built)
        written += 1

    everything.sort(key=lambda point: (point['family'], point['device'], point['terminal']))
    all_points = places[module.ALL_POINTS_RELATIVE]
    all_path = os.path.join(module.OUT_DIR, *all_points.split('/'))
    digest = _digest(everything)
    if _last_digests.get(all_points) != digest or not os.path.isfile(all_path):
        _last_digests[all_points] = digest
        built = module.panel('all_points', 'All Families', everything, all_points)
        if not _unchanged_on_disk(all_path, built):
            module.write_json(all_path, built)
            written += 1

    # A CATEGORY THAT STOPS PRODUCING POINTS MUST LOSE ITS TAB, and this loop
    # only ever wrote. The tab strip on the Capture Points display is made of
    # these folders, so a panel left behind is a tab still there, still numbered,
    # still clickable, over the last answer given by a question no longer being
    # asked. Same rule and same function as `build()`; the sweep is the other
    # caller of it, not a second copy.
    for path in module.prune_unwritten(
            module.OUT_DIR,
            set(places.values()) | {module.INTERFACES_INDEX_RELATIVE}):
        _last_digests.pop(path, None)
        print(f'    [SWEEP] removed {path}, no longer a capture point')

    _publish_rows(panels, everything)
    _publish_candidates()
    # Held for the fast re-probe between sweeps -- see `recheck_due`. The same
    # point objects, so a verdict it writes is on the rows the next publish
    # sends and the next file-write compares.
    _LAST_BUILD[0] = (panels, everything)

    # The sheet is drawn from the points, so it moves when the BENCH moves — a
    # device arriving or leaving — and not when a verdict flips. Redrawing 23
    # sheets and 2.6 MB of DXF because a speaker stopped answering one echo
    # would be two seconds of work an hour, for a picture that did not change.
    if changed and DRAWING_ENABLED and all(os.path.isfile(p) for p in DRAWING_PATH):
        _redraw()

    finished = time.time()
    _last_fingerprint[0] = _fingerprint(module.SOURCE_DIRECTORY)
    with STATE_LOCK:
        STATE['sweep'] += 1
    _set(state='idle', finished_at=int(finished), duration_s=round(finished - started, 2),
         written=written, next_at=int(finished) + SWEEP_INTERVAL_S)
    return status()


def _redraw():
    """Rebuild the model and then the CAD archive. Reported, never fatal."""
    _set(state='drawing')
    for path in DRAWING_PATH:
        try:
            result = subprocess.run(['python3', path], cwd=REPOSITORY_ROOT,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=300)
        except Exception as exc:                  # noqa: BLE001 — reported, never fatal
            _set(note=f'the drawing did not rebuild: {type(exc).__name__}: {exc}')
            return
        if result.returncode != 0:
            tail = result.stdout.decode('utf-8', 'replace').strip().splitlines()
            _set(note=f'{os.path.basename(path)} did not finish: '
                      f'{tail[-1] if tail else result.returncode}')
            return
    _set(_publish_it=False, drawn_at=int(time.time()))


# --------------------------------------------------------------------------
# Between sweeps: the fast re-probe
# --------------------------------------------------------------------------

_LAST_BUILD = [None]


def recheck_due():
    """Ask only the boxes that are due, and put the answer on the bus.

    THIS WRITES NO FILES, and that is the same split the module header already
    makes: the file is the cold start a page load reads, the bus is what is true
    now. A verdict flipping is not a reason to rewrite 26 tracked JSON files --
    it would leave the working tree permanently dirty for a `checked` stamp.
    The full sweep still writes, when something actually changed.

    Returns the number of boxes asked, so the caller can stay quiet when the
    answer is none -- which is most ticks, by design.
    """
    held = _LAST_BUILD[0]
    if not held:
        return 0
    panels, everything = held

    by_address = {}
    for point in everything:
        address = (point.get('_address') or '').strip()
        if address:
            by_address.setdefault(address, []).append(point)
    if not by_address:
        return 0

    due, tiers = addresses_due(list(by_address))
    if not due:
        return 0

    stamp = time.strftime('%Y-%m-%d %H:%M:%S')
    counts = {'online': 0, 'offline': 0, 'unasked': 0}
    verdicts = _probe_all(by_address, due)
    _apply_verdicts(by_address, verdicts, stamp, counts)
    _carry_verdicts(by_address, skip=set(due), counts=counts)

    _set(_publish_it=False, rechecked=len(due), tiers=tiers,
         online=counts['online'], offline=counts['offline'],
         unasked=counts['unasked'])
    _publish_rows(panels, everything)
    _publish_candidates()
    return len(due)


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------

def _loop():
    module = builder()
    if module:
        _last_fingerprint[0] = _fingerprint(module.SOURCE_DIRECTORY)
    sweep_once('boot')

    while True:
        # Wait out the cadence in watch-sized slices, so a discovery change gets
        # a sweep in seconds rather than at the top of the next minute — and so
        # `next_at` on the bus stays the truth rather than a plan.
        deadline = (status().get('next_at') or (time.time() + SWEEP_INTERVAL_S))
        trigger = 'cadence'
        while time.time() < deadline:
            if _wake.wait(timeout=min(WATCH_INTERVAL_S, max(1, deadline - time.time()))):
                _wake.clear()
                trigger = _next_trigger[0]
                _next_trigger[0] = 'request'
                break
            # The tiers do not wait for the next full sweep: a box that went
            # down twenty seconds ago is due in ten, and the sweep is a minute
            # away. Cheap enough to sit on the watch tick -- it asks nothing
            # that is not due, which on a settled bench is nothing at all.
            try:
                recheck_due()
            except Exception as exc:      # noqa: BLE001 — never kills the loop
                report.log('warn', f'⚠️  [SWEEP] re-probe: {type(exc).__name__}: {exc}')
            module = builder()
            if not module:
                continue
            mark = _fingerprint(module.SOURCE_DIRECTORY)
            if mark != _last_fingerprint[0]:
                _last_fingerprint[0] = mark
                trigger = 'change'
                break
        try:
            sweep_once(trigger)
        except Exception as exc:                  # noqa: BLE001 — a sweep never kills the loop
            report.log('warn', f'⚠️  [SWEEP] {type(exc).__name__}: {exc}')
            _set(state='idle', note=f'{type(exc).__name__}: {exc}',
                 next_at=int(time.time()) + SWEEP_INTERVAL_S)


_started = [False]


def start():
    """Start the sweep on its own daemon thread. Idempotent."""
    if _started[0]:
        return status()
    _started[0] = True
    threading.Thread(target=_loop, name='discovery-sweep', daemon=True).start()
    return status()


if __name__ == '__main__':
    print(f'🔁 Discovery sweep — every {SWEEP_INTERVAL_S}s, watching every {WATCH_INTERVAL_S}s')
    state = sweep_once('cli')
    print(json.dumps(state, indent=2))
