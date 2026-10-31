# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The poke: ask one capture point whether it is still there, and say so on the bus.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import bus
import json
import os_topics
import re
import time

from osapi.context import discovery_sweep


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
POKE_STREAM_TOPIC = os_topics.CAPTURE_POINT_POKE
# The broker is bus.py's (APKOS_BROKER_HOST/PORT): in the WebPortal's os-api
# container it is `broker` on the compose network, not this container's own
# loopback.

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
    if not bus.available():
        return 'paho-mqtt is not installed, so the poke was not reported on the bus'

    body = json.dumps(verdict)
    messages = [{'topic': POKE_STREAM_TOPIC, 'payload': body}]
    if point_topic:
        messages.append({'topic': point_topic.rstrip('/') + '/poke', 'payload': body})

    try:
        bus.publish_many(messages, client_id='apkos-poke')
        return None
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return f'broker did not take the report: {err}'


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
