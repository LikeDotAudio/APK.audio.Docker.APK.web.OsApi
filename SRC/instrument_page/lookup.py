# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page: finding the ONE box on the bus — find, panels, status, presented_part."""

import re
import json
import time
import uuid

import bim_part
import bus
import os_topics

from .settings import BROKER_HOST, BROKER_PORT, PANELS_ROOT, PROTOCOLS_ROOT, RETAINED_WAIT_S, _tunable


def _client(tag):
    return bus.client(f'apk-os-api-{tag}-{uuid.uuid4().hex[:8]}')


def _collect(topic_filter, seconds):
    """Every retained message under one filter, as {topic: text}."""
    got = {}
    client = _client('inst')
    client.on_connect = lambda c, *_a: c.subscribe(topic_filter, 0)

    def on_message(_c, _u, msg):
        if msg.retain:
            got[msg.topic] = msg.payload.decode('utf-8', 'replace')
    client.on_message = on_message
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=5)
    client.loop_start()
    time.sleep(seconds)
    client.disconnect()      # first: it wakes the network thread loop_stop joins
    client.loop_stop()
    return got


def same_resource(a, b):
    """Two spellings of one VISA resource: board 0 is the default, so
    `TCPIP0::host::INSTR` and `TCPIP::host::INSTR` are the same box, and VISA
    resource strings are case-insensitive."""
    norm = lambda r: re.sub(r'^([A-Za-z]+)0::', r'\1::', str(r).strip()).upper()
    return norm(a) == norm(b)


def own_lan_host(resource):
    """The host of a TCPIP resource that is the instrument's OWN LAN port, else ''.

    `TCPIP0::host::5025::SOCKET` and `TCPIP::host::INSTR` are one box spoken to
    two ways — the Discovery tab names the first, the agent files the second.
    A GPIB address behind a gateway (`TCPIP::gw::gpib7,6::INSTR`) is NOT: every
    instrument on that bus shares the gateway's host, so it never matches here.
    A bare host (`44.44.44.162`, what a link from the Discovery tab may carry)
    is that host's own LAN port.
    """
    text = str(resource).strip()
    if text and '::' not in text and re.match(r'^[A-Za-z0-9.-]+$', text):
        return text.lower()
    parts = text.split('::')
    if len(parts) < 2 or not re.match(r'^TCPIP\d*$', parts[0], re.I):
        return ''
    if any(re.match(r'^(g|h)pib', p, re.I) for p in parts[2:]):
        return ''
    return parts[1].lower()


def find(protocol, resource, model='', serial=''):
    """(prefix, fields) of the device document carrying `resource`, or (None, why).

    A `serial` is the box's identity: a document carrying that serial wins over
    any resource match (an IP moves, a serial does not).

    ONE PORT CAN CARRY TWO DOCUMENTS: the meter identified on it, and the bare
    `Serial_Port` the VISA agent files when a later pass found the port busy.
    So among the exact matches, the one naming the model asked about wins, then
    one that is not marked stale, then the first in topic order.
    """
    if not bus.available():
        return None, bus.MISSING
    if not protocol or not (resource or serial):
        return None, 'protocol and resource (or serial) are both needed'
    try:
        seen = _collect(os_topics.protocol_devices(protocol), RETAINED_WAIT_S)
    except Exception as err:                         # noqa: BLE001 — any broker fault
        return None, f'broker unreachable: {err}'
    exact, loose, same_host, by_serial = [], None, [], []
    host = own_lan_host(resource)
    want_serial = str(serial or '').strip().upper()
    for topic, text in sorted(seen.items()):
        try:
            fields = json.loads(text)
        except ValueError:
            continue
        if not isinstance(fields, dict):
            continue
        if want_serial and str(fields.get('serial') or '').strip().upper() == want_serial:
            by_serial.append((topic, fields))
        if not resource:
            continue
        if same_resource(fields.get('resource') or '', resource):
            exact.append((topic, fields))
        elif host and own_lan_host(fields.get('resource') or '') == host:
            same_host.append((topic, fields))
        elif loose is None and any(same_resource(v, resource) for v in fields.values()
                                   if isinstance(v, str)):
            loose = (topic, fields)
    want = str(model or '').strip().upper()
    for found in (by_serial, exact, same_host):
        if not found:
            continue
        return min(found, key=lambda tf: (
            not (want and str(tf[1].get('model') or '').upper() == want),
            str(tf[1].get('status') or '') == 'stale'))
    if loose:
        return loose
    return None, (f'no retained document under {PROTOCOLS_ROOT}/{protocol}/Device/ '
                  f'carries resource {resource}' + (f' or serial {serial}' if serial else ''))


def panels(model):
    """Every panel presented for one model, as the devices present it.

    The retained `Gui/Panels/<key>` documents (instruments/present.rs) whose
    `device.model` is `model`, unchanged. A softapp opened outside the OS shell
    has no broker of its own on the portal (:8080 carries no `/mqtt`), so the
    Touch Panel Builder asks here for the panel to start from; which of the
    boxes is the one it was linked from it decides itself (serial, then
    resource — never the IP alone). None presented is an empty list, not an error.
    """
    model = str(model or '').strip()
    if not model:
        return {'error': 'model is required', 'panels': []}, 400
    found = []
    for topic, text in sorted(_collect(f'{PANELS_ROOT}/+', RETAINED_WAIT_S).items()):
        try:
            doc = json.loads(text) if text.strip() else None
        except ValueError:
            continue
        if isinstance(doc, dict) and (doc.get('device') or {}).get('model') == model:
            found.append(doc)
    # each panel names its BIM part (device.part); its roles and protocols, fetched from BIM,
    # ride beside the panels so the Touch Panel Builder need not ask again (ROAD-3565)
    parts = {}
    for doc in found:
        pid = (doc.get('device') or {}).get('part')
        if pid and pid not in parts:
            parts[pid] = bim_part.summary(pid)
    return {'model': model, 'topic': f'{PANELS_ROOT}/+', 'panels': found,
            'parts': {k: v for k, v in parts.items() if v}}, 200


def status(protocol, resource, model='', serial=''):
    prefix, fields = find(protocol, resource, model, serial)
    if prefix is None:
        return {'found': False, 'protocol': protocol, 'resource': resource,
                'why': fields, 'at': int(time.time())}
    verified = fields.get('verified_at')
    age = None
    try:
        age = int(time.time() - float(verified)) if verified else None
    except (TypeError, ValueError):
        pass
    return {'found': True, 'protocol': protocol, 'resource': resource,
            'topic': prefix, 'write_topic': prefix + '/Write',
            'read_topic': prefix + '/Read', 'verified_age_s': age,
            'fields': fields, 'part': presented_part(resource, model), 'at': int(time.time())}


def presented_part(resource, model=''):
    """The BIM part the box's presented panel names (device.part), summarised from BIM —
    its roles and protocols (ROAD-3565). None when no panel names one or BIM is down."""
    try:
        import device_panels
        devices = device_panels.PANELS.boxes()
    except Exception:  # noqa: BLE001 — no panel mirror in this process
        return None
    for dev in devices.values():
        if dev.get('part') and same_resource(dev.get('resource'), resource) \
                and (not model or str(dev.get('model') or '') == str(model)):
            return bim_part.summary(dev['part'])
    return None


# Where a box was found, for a few seconds: a Loop asks the same box many times
# a second, and re-reading every retained device document for each ask would
# make the rate it reports the lookup's rather than the instrument's. Only a
# box that WAS found is remembered, and not for long.
FOUND_TTL_S = _tunable('found_ttl_s')
_found = {}


def _find_recent(protocol, resource, model=''):
    key = (protocol, resource, model)
    hit = _found.get(key)
    if hit and time.time() - hit[0] < FOUND_TTL_S:
        return hit[1], None
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        _found.pop(key, None)
        return None, fields
    _found[key] = (time.time(), prefix)
    return prefix, None


def _ticket(prefix, resource, command, kind, code, why, elapsed_ms=0):
    """A failure the plugin did not flag itself still gets a red-flag ticket (and so an
    error log line): filed under the same device key the plugin's own tickets use."""
    try:
        import red_flags
        device = red_flags.device_of(prefix + '/Reply') or prefix.split('/Device/', 1)[-1]
        return red_flags.TICKETS.flag(device, resource, command or 'unknown',
                                      {'kind': kind, 'code': code, 'why': why, 'elapsed_ms': int(elapsed_ms or 0)})
    except Exception:                                # noqa: BLE001 — the answer stands; only the ticket is lost
        return None
