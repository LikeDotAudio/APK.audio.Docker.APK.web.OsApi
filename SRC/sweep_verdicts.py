# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The discovery sweep's verdicts between sweeps: the last real answer for each address,
carried onto points nobody asked and applied to the ones that were, and the three probe
cadences and the clock each address is measured by (moved out of discovery_sweep.py,
ROAD-3755). discovery_sweep imports every name back; stamp_verdicts stays there with the
probe it calls."""

import os
import threading
import time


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


# The last real answer for each address, so a rebuilt point does not lose it.
# `verdict` and `checked` blank means NOBODY HAS ASKED, and that has to keep
# meaning that -- it is the difference the table is built on.
_LAST_VERDICT = {}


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
