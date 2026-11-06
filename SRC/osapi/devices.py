# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""What answered, folded per device, and which of it will take an instruction.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import bus
import hashlib
import json
import os
import re
import time

from osapi.context import OS_ROOT, device_panels, load_json_file
from osapi.displays import display_source, read_manifest
from osapi.identity import box_serial, fixed_gpib, visa_normal
from osapi.instruments import instrument_api_for


# ---------------------------------------------------------------------------
# What answered, and which of it will take an instruction
#
# Two generated trees describe the same bench and neither names the other.
# `Discovered` is what answered on the wire: 26 panels of OcaTable rows, each
# row carrying the `_topic_prefix` it speaks on. `Device Consoles` is what can
# be driven: one control surface per device, whose widgets bind topics built
# from that same prefix. The join is an exact string match on the prefix and
# needs no new identity -- `Apps/Frames/go-to-device/go-to-device.js` argues
# that at length and does it in the browser.
#
# This is the same join made on the side that already has the files open,
# because it now has a second reader. The Scanalyzer's DEVICES screen is a
# whole application away from the shell's `OS` globals, and the alternative was
# 2.4 MB of frame tree over the wire and a second copy of the rule inside it.
#
# A ROW WITHOUT A `_topic_prefix` IS NOT A DEVICE HERE. The tree holds three
# roll-up panels that re-list every family with the prefix dropped
# (`0_All_Discovered`, `0_Scan`, `1_Lab_Instruments/All_Discovered`) and a
# handful of agent status tables shaped `property`/`value`. Keying on the
# prefix excludes all of them for one reason rather than by a list of folder
# names that would go stale -- and it is the same line `discovered::ingest`
# draws when it writes the field: a discovered thing that can be addressed can
# have a console. `skipped` is reported so the exclusion is visible.
#
# A CONTROL IS A TOPIC UNDER `/Control/` THAT A CONSOLE BINDS WITHOUT
# `read_only`. Not a convention invented here: the agents on the other end
# match that branch and nothing else (Vendors/Google/Discovery.ChromeCast's
# control.rs takes `["Control", verb]`), so a writable topic outside it reaches
# nobody and would be a button that cannot fail visibly.

DISCOVERED_FOLDER = 'Discovered'
DEVICE_CONSOLES_FOLDER = 'Device Consoles'

# How a control is drawn decides how its value is published, and the console
# JSON is the only thing that says which it is.
#
#   A FADER OR A TEXT FIELD IS STATE  -> retained, so a page opened tomorrow
#   shows where the device was left.
#   A BUTTON IS A PRESS               -> never retained, because a retained `1`
#   on a transport topic is a command left lying on the broker for the next
#   reconnect to replay at three in the morning.
#
# Both halves are already written down elsewhere and this only reads them:
# MqttProvider.jsx's `useMqttTrigger` publishes non-retained for exactly this,
# and control.rs refuses a momentary verb that arrives with the retain flag on.
# An unrecognised widget is treated as a press -- the direction that cannot
# leave a command behind.
CONTROL_KINDS = {
    '_HighVisButton': ('button', False),
    '_CustomFader': ('fader', True),
    '_TextInput': ('text', True),
}

# The identity fields a generated panel uses, best first. Every family names its
# device differently and none of them agree; the prefix's last segment is the
# one that always exists, so it is the floor rather than the answer.
DEVICE_NAME_KEYS = ('friendly_name', 'device', 'instance', 'printer', 'stream',
                    'name', 'model', 'service')
DEVICE_ADDRESS_KEYS = ('addresses', 'address', 'host', 'hostname', 'resource', 'port')

# Rebuilt when the trees change on disk rather than on a timer: the sweep
# rewrites a panel only when something actually moved, so a fingerprint of the
# two folders is both cheaper than a re-walk and more truthful than a TTL.
_DEVICES = {'fingerprint': None, 'report': None}


def device_tree_fingerprint(folders):
    """Size and mtime of every JSON under these folders, as one string."""
    marks = []
    for folder in folders:
        for base, _dirs, files in os.walk(folder):
            for name in sorted(files):
                if not name.endswith('.json'):
                    continue
                path = os.path.join(base, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                marks.append(f'{path}:{stat.st_size}:{stat.st_mtime_ns}')
    return hashlib.sha1('\n'.join(marks).encode('utf-8')).hexdigest()


def control_label(field, name):
    """What to write on the control. The console says it four ways."""
    label = field.get('label')
    if isinstance(label, str):
        return label
    if isinstance(label, dict):
        text = label.get('En')
        if isinstance(text, str):
            return text
        active = label.get('active')
        if isinstance(active, dict):
            text = active.get('text')
            if isinstance(text, str):
                return text
            if isinstance(text, dict) and isinstance(text.get('En'), str):
                return text['En']
    return str(field.get('device_control') or name).strip() or name


def device_controls_in(node, found):
    """Every writable control one console frame binds, keyed by device prefix.

    The control's own topic carries the prefix -- `…/Device/<cat>/<dev>` with
    `/Control/<Verb>` on the end -- so nothing else in the frame has to be read
    to know which device it drives.
    """
    if isinstance(node, list):
        for item in node:
            device_controls_in(item, found)
        return found
    if not isinstance(node, dict):
        return found

    for name, field in node.items():
        if not isinstance(field, dict):
            continue
        topic = field.get('topic')
        kind = str(field.get('type') or '')
        if (kind.startswith('_') and isinstance(topic, str)
                and '/Control/' in topic and not field.get('read_only')):
            prefix, verb = topic.split('/Control/', 1)
            shape, retain = CONTROL_KINDS.get(kind, ('button', False))
            domain = field.get('domain') if isinstance(field.get('domain'), dict) else {}
            value = field.get('value') if isinstance(field.get('value'), dict) else {}
            found.setdefault(prefix, {}).setdefault(topic, {
                'name': name,
                'verb': verb,
                'label': control_label(field, name),
                'kind': shape,
                'widget': kind,
                'topic': topic,
                'retain': retain,
                'min': domain.get('min'),
                'max': domain.get('max'),
                'default': value.get('default_value', field.get('value_default')),
            })
        device_controls_in(field, found)
    return found


def device_console_index(folder):
    """topic prefix -> {topic: control}, over every console frame.

    First frame wins, the same rule and for the same reason as the shell's
    `deviceConsoleIndex`: two consoles binding one device is a fault in the
    generator, not a thing to settle here by guessing.
    """
    index = {}
    for base, _dirs, files in os.walk(folder):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            frame = load_json_file(os.path.join(base, name), None)
            if frame is None:
                continue
            found = device_controls_in(frame, {})
            for prefix, controls in found.items():
                target = index.setdefault(prefix, {'frame': os.path.relpath(
                    os.path.join(base, name), folder), 'controls': {}})
                for topic, control in controls.items():
                    target['controls'].setdefault(topic, control)
    return index


def device_rows_in(node, panel, found):
    """Every addressable row in one discovered panel."""
    if isinstance(node, list):
        for item in node:
            device_rows_in(item, panel, found)
        return found
    if not isinstance(node, dict):
        return found

    if node.get('type') == 'OcaTable' and isinstance(node.get('data'), list):
        for row in node['data']:
            if not isinstance(row, dict):
                continue
            prefix = str(row.get('_topic_prefix') or '')
            if not prefix:
                found['skipped'] = found.get('skipped', 0) + 1
                continue
            # The richest copy of a device wins. A family panel carries the
            # vendor, the MAC and the capabilities; a second table listing the
            # same prefix with four columns is a summary of it, not news.
            kept = found['rows'].get(prefix)
            if kept is None or len(row) > len(kept['row']):
                found['rows'][prefix] = {'row': row, 'panel': panel,
                                         'table': node.get('topic') or ''}
    for value in node.values():
        device_rows_in(value, panel, found)
    return found


def first_field(row, keys):
    """The first of these keys the row actually filled in."""
    for key in keys:
        text = str(row.get(key) or '').strip()
        if text and text.upper() not in ('N/A', '---', 'UNKNOWN'):
            return text
    return ''


def device_identity(prefix):
    """(protocol, category, key) out of a device topic prefix.

    `APK.audio/System/Protocols/<proto>/Device/<category>/<key…>`. Read off the
    topic rather than off the folder the panel sits in, because the folder is a
    presentation choice and the topic is what the device actually answers on.
    """
    segments = prefix.split('/')
    proto = segments[3] if len(segments) > 3 else ''
    try:
        at = segments.index('Device')
    except ValueError:
        return proto, '', segments[-1] if segments else ''
    rest = segments[at + 1:]
    if len(rest) > 1:
        return proto, rest[0], '/'.join(rest[1:])
    return proto, '', rest[0] if rest else ''


# ---------------------------------------------------------------------------
# ONE DEVICE, HOWEVER MANY THINGS HEARD IT.
#
# A device list keyed on the topic prefix is a list of SIGHTINGS, and this bench
# sights several things twice. `Desk preMO` is announced over mDNS/RTSP, which
# `apkaudio-ravenna` files under its hostname, and pushed as raw SDP to
# 239.255.255.255:9875, which `apkaudio-sap` files under the source IP -- one
# stream, two rows. The nmos-bridge re-exports everything on the DataBus as an
# IS-04 node, so twenty more rows are a second view of a device already listed
# under its own protocol.
#
# THE LISTENERS ARE RIGHT TO PUBLISH BOTH. `Discovery:sap/src/lib.rs` says so in
# as many words -- the two topic trees record two different observations, and
# which announcement mechanisms a stream actually uses is the interop question
# somebody standing at the rack is asking. It names the fold as the Device
# Registry's job, and `Discovery:dnssd/src/lib.rs` puts that registry in phase 4.
# This is that fold, done where the list is READ rather than where it is
# published: nothing is suppressed on the bus, and `sightings` carries every row
# that went into a device so the observation survives the merge.
#
# EVERY RULE HERE IS A STATED REFERENCE, NEVER A RESEMBLANCE. Two rows are one
# device because one of them SAYS it is a view of the other, or because they name
# the same multicast group and port -- which cannot carry two sessions. Nothing
# folds on a name, and nothing folds on a MAC: `F0:EF:86:51:1A:FB` belongs to the
# Garage speaker AND to `garagemahall`, the cast group it leads, and those are
# two separately drivable devices. An unresolved reference leaves both rows
# standing and is counted, because a fold nobody can check is worse than a
# duplicate somebody can see.

# What the nmos-bridge writes in `service` for an element it read off the bus:
# `APK:audio:{protocol}:{deviceId}`. See `Server:Discovery:NMOS/bridge/src/element.rs`.
BRIDGE_PROTOCOL = 'nmos'
BRIDGE_LABEL = 'APK:audio:'
# The bridge names the hunter's protocol; the panel folder is occasionally the
# plural. This map is the whole of the difference and is not a fuzzy match.
FOLD_FAMILY_ALIAS = {'printer': 'printers'}
# The fields a family states an identity in, which is what the bridge's deviceId
# is drawn from. Searched only within the protocol the reference already named,
# which is what keeps `mac` in here safe -- a MAC shared by a speaker and its
# cast group is never compared across the two.
FOLD_IDENTITY_FIELDS = ('cast_id', 'serial', 'resource', 'uuid', 'entity_id',
                        'clock_id', 'mac', 'hostname')
# An RTP session is identified by where it is sent. Two rows carrying the same
# multicast group and port are the same stream, because a group and port pair
# cannot carry two of them.
FOLD_STREAM_FIELDS = ('destination', 'rtp_port')
# ONE ROW PER SERVICE, AND SIX SERVICES IS STILL ONE MACHINE. The dnssd hunter
# files a row per announced service; a Brother HL-L2405W announces `_http`,
# `_printer`, `_ipp`, `_ipp-tls`, `_ipps` and `_pdl-datastream` and is six rows.
# mDNS renames a colliding instance, so a hostname is unique on the link by the
# protocol's own rule -- two rows that agree on the host agree because they are
# one machine, which is a stated fact and not a resemblance. `build_capture_
# points.py` already makes this argument for the capture sheets; this is the
# same argument on the read path the Discovered panel uses.
FOLD_HOST_PROTOCOL = 'dnssd'
FOLD_HOST_FIELDS = ('mac', 'hostname')


def fold_normalise(text):
    """One spelling for two spellings of the same identifier.

    The bridge's deviceId and the panel's own key are sanitised by different
    code for different transports: `TCPIP::44.44.44.222::gpib7,4::INSTR` arrives
    as `…gpib7-4…`, and `Living-Room.local` is the folder `Living-Room_local`.
    Every separator is levelled so the two compare equal, and nothing else is
    touched -- this narrows to a comparison, never to a match.
    """
    return re.sub(r'_+', '_', re.sub(r'[^a-z0-9]', '_', str(text or '').strip().casefold())).strip('_')


def fold_bridge_target(device, by_protocol, root_of=None):
    """The device an nmos-bridge row is a re-export of, or None.

    None covers three different answers and the caller reports which: the row is
    not a bridged discovery (`APK:audio:HAL_Fader` is bare metal and the only
    sighting of it), the family is not on this list at all, or the reference is
    AMBIGUOUS.

    `root_of` is the fold in progress -- prefix to the group it has been put in
    so far. Several rows stating one identity are not ambiguous when the fold
    has ALREADY decided they are one device: the bridge names a dnssd host and
    the panel holds one row per service, so a reference to a six-service printer
    states six rows, and once THE HOST has merged those six the reference has
    exactly one device to land on. Without it the answer is still ambiguity,
    because picking one of six unrelated rows would be a guess wearing a fold's
    confidence.
    """
    if device['protocol'] != BRIDGE_PROTOCOL:
        return None, ''
    service = str(device['fields'].get('service') or '')
    if not service.startswith(BRIDGE_LABEL):
        return None, ''
    rest = service[len(BRIDGE_LABEL):]
    family, sep, stated = rest.partition(':')
    if not sep or not stated:
        # `APK:audio:HAL_Fader` is bare metal, not a reference to a hunter's
        # find. Silent rather than unresolved: there is no second row to fold it
        # onto and never was, so counting it as a failed fold would report a
        # backlog that does not exist.
        return None, ''
    family = FOLD_FAMILY_ALIAS.get(family, family)
    if family not in by_protocol:
        return None, 'no {} on this list'.format(family)
    want = fold_normalise(stated)
    if not want:
        return None, 'nothing to resolve'
    hits = []
    for candidate in by_protocol[family]:
        seen = [candidate['key']] + [candidate['fields'].get(f) for f in FOLD_IDENTITY_FIELDS]
        if any(fold_normalise(v) == want for v in seen if v):
            hits.append(candidate)
    if len(hits) == 1:
        return hits[0], ''
    if not hits:
        return None, 'no {} row states {}'.format(family, stated)
    # Several rows, one device: any member names the group, and `union` on it
    # reaches the same root as union on any other.
    if root_of is not None and len({root_of(h['prefix']) for h in hits}) == 1:
        return hits[0], ''
    return None, '{} {} rows state {}'.format(len(hits), family, stated)


def fold_devices(devices):
    """Sightings into devices. Returns (devices, refusals).

    The merged row keeps the PRIMARY sighting's prefix, so a console binding, a
    control topic and anything holding a device address across a reload all still
    resolve -- the fold removes rows from the list and moves nothing on the bus.
    A bridge re-export is never the primary: it is by construction a view of
    something else, and naming the view would hide the thing.
    """
    order = {device['prefix']: i for i, device in enumerate(devices)}
    parent = {device['prefix']: device['prefix'] for device in devices}

    def find(prefix):
        while parent[prefix] != prefix:
            parent[prefix] = parent[parent[prefix]]
            prefix = parent[prefix]
        return prefix

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb, key=lambda p: order[p])] = min(ra, rb, key=lambda p: order[p])

    by_protocol = {}
    for device in devices:
        by_protocol.setdefault(device['protocol'], []).append(device)

    # THE STREAM. Same group, same port, same session.
    streams = {}
    for device in devices:
        mark = tuple(str(device['fields'].get(f) or '').strip() for f in FOLD_STREAM_FIELDS)
        if all(mark):
            streams.setdefault(mark, []).append(device)
    for group in streams.values():
        for other in group[1:]:
            union(group[0]['prefix'], other['prefix'])

    # THE HOST. Same machine, however many services it announced.
    #
    # Restricted to dnssd, which is what keeps `mac` safe in here for the same
    # reason it is safe in FOLD_IDENTITY_FIELDS: `F0:EF:86:51:1A:FB` belongs to
    # the Garage speaker AND to `garagemahall`, the cast group it leads, and
    # those are two protocols and two separately drivable devices. Within one
    # hunter's tree a host is a host.
    #
    # THE SERVICE LIST IS NOT THROWN AWAY. Six announcements are six places to
    # put a probe and the capture sheet draws nine points on that printer; every
    # merged row stays in `sightings` and states its own `category`, which for
    # dnssd IS the service type. This trades a duplication for a fold, never for
    # an absence.
    hosts = {}
    for device in devices:
        if device['protocol'] != FOLD_HOST_PROTOCOL:
            continue
        for field in FOLD_HOST_FIELDS:
            # `first_field` rather than a bare read: `---` and `N/A` are how the
            # generated panels spell "this column was not filled in", and every
            # row that did not fill in a hostname is not one host.
            mark = fold_normalise(first_field(device['fields'], (field,)))
            if mark:
                hosts.setdefault((field, mark), []).append(device)
    for group in hosts.values():
        for other in group[1:]:
            union(group[0]['prefix'], other['prefix'])

    # THE STATED RE-EXPORT. After the host fold, so a reference naming a host
    # that offers several services resolves onto the one device those rows have
    # already become rather than being refused as ambiguous.
    bridged = set()
    refusals = []
    for device in devices:
        if device['protocol'] != BRIDGE_PROTOCOL:
            continue
        target, why = fold_bridge_target(device, by_protocol, find)
        if target is not None:
            bridged.add(device['prefix'])
            union(target['prefix'], device['prefix'])
        elif why:
            refusals.append({'prefix': device['prefix'],
                             'service': str(device['fields'].get('service') or ''),
                             'why': why})

    groups = {}
    for device in devices:
        groups.setdefault(find(device['prefix']), []).append(device)

    def primacy(device):
        # Not a re-export first, then something that can actually drive it, then
        # the richest row. The prefix last, so the answer never depends on the
        # order the walk happened to hand them over in.
        return (device['prefix'] in bridged, not device['console'],
                -len(device['fields']), device['prefix'])

    folded = []
    for root in sorted(groups, key=lambda p: order[p]):
        members = sorted(groups[root], key=primacy)
        primary = dict(members[0])
        primary['sightings'] = [{
            'prefix': m['prefix'], 'protocol': m['protocol'], 'panel': m['panel'],
            'console': m['console'], 'status': m['status'], 'last_seen': m['last_seen'],
            'address': m['address'],
            # WHICH ONE. The category leg of the topic, which for dnssd is the
            # announced service type. Stated rather than left to be parsed back
            # out of the prefix, because after THE HOST this is the only place a
            # reader can see that the six rows behind one printer were six
            # different services and not six sightings of the same one.
            'category': m['category'],
            # WHY this row is here, in the row itself. A sighting a reader
            # cannot get back to the wire from is a claim rather than a record.
            'via': 're-export' if m['prefix'] in bridged else 'announcement',
        } for m in sorted(members, key=lambda m: order[m['prefix']])]
        primary['heard_by'] = sorted({m['protocol'] for m in members if m['protocol']})
        # The union, by topic. A device driven over one protocol keeps its
        # surface when the row it was found on is no longer the row on screen.
        controls = list(primary['controls'])
        held = {c['topic'] for c in controls}
        for member in members[1:]:
            for control in member['controls']:
                if control['topic'] not in held:
                    held.add(control['topic'])
                    controls.append(control)
        primary['controls'] = controls
        primary['console'] = primary['console'] or next(
            (m['console'] for m in members if m['console']), None)
        # THE API SURVIVES THE FOLD, for the reason the controls do. Primacy is
        # decided on whether a row can be driven and how full it is, not on
        # whether it happened to carry a model string: the mDNS sighting of an
        # instrument names a hostname and the VISA sighting of the same box
        # names `34401A`, and which of the two wins primacy is an accident of
        # the walk. If any member resolved to a library API, the device has it.
        if not primary['api'].get('known'):
            for member in members[1:]:
                if member['api'].get('known'):
                    primary['api'] = member['api']
                    primary['model'] = primary['model'] or member['model']
                    break
        # STATUS AND LAST SEEN STAY THE PRIMARY'S and are not reconciled. Two
        # sightings of one device disagreeing about when it was last heard is a
        # fact about the two hunters' cadences; picking the newer would print a
        # freshness the primary's own protocol never observed. Every sighting
        # carries its own pair above.
        folded.append(primary)
    return folded, refusals


# ---------------------------------------------------------------------------
# THE LIVE BOXES, OVER THE SNAPSHOT (ROAD-3538).
#
# The `Discovered` tree this walks is a committed snapshot (Gui_Frames/
# 0_discovered, last rewritten 2026-08-27): every VISA row has `serial: ""` and
# two generators sit at addresses DHCP has since moved (33210A .171 → .164,
# 33220A .33 → .162). What is on the bench NOW is what presents a panel
# (Gui/Panels/<model>_<serial>, device_panels.PANELS.boxes()), and the panel
# carries the serial the box answered *IDN? with. So:
#
#   a row whose VISA resource a live box of the same model presents takes that
#   box's serial and is `presented` (the snapshot's own serial column is not
#   trusted — see join_live_boxes);
#   a live box no row names is listed as its own device;
#   an OFFLINE row at a TCPIP host address, where an unclaimed live box of the
#   same model now presents a different host address, is the same model seen at
#   an address that box has left: it is dropped and listed in `superseded`.
#   A GPIB address is never superseded this way — the gateway holds seven boxes
#   behind one IP, and a GPIB address is set on the box.

def join_live_boxes(devices, boxes):
    """(devices, superseded): the snapshot rows joined to what the bench presents now.

    One row per box: at a resource a live box presents, the row of the SAME
    model is that box; any other offline row at that resource (a 34401A filed
    at gpib7,11 in August, where a 4263A presents today) is superseded by it."""
    def fold(model):
        return re.sub(r'[^a-z0-9]+', '', str(model or '').lower())

    def host_only(resource):
        text = visa_normal(resource)
        return text.startswith('TCPIP::') and not fixed_gpib(text)

    # The snapshot's own `serial` column is NOT read: it is months unverified, and
    # it holds placeholders (8903B "2940A01234", 3235 "3235A0099") no box ever
    # answered. A serial here is one a box presents now, or none.
    for d in devices:
        d['serial'] = ''
        d['presented'] = None

    rows_at = {}
    for d in devices:
        if d.get('resource'):
            rows_at.setdefault(visa_normal(d['resource']), []).append(d)

    superseded, dropped, claimed = [], set(), set()
    for key, box in sorted(boxes.items()):
        here = rows_at.get(visa_normal(box.get('resource'))) or []
        mine = next((d for d in here if not d['presented'] and fold(d.get('model')) == fold(box.get('model'))), None)
        if mine:
            mine['serial'] = box_serial(box.get('serial'))
            mine['presented'] = key
            mine['status'] = 'online'
            claimed.add(key)
        for d in here:
            if d is not mine and not d['presented'] and str(d.get('status') or '').lower() != 'online' \
                    and id(d) not in dropped:
                dropped.add(id(d))
                superseded.append({'key': d['key'], 'resource': d['resource'], 'by': key,
                                   'why': f"{box.get('model')} presents at this address now"})

    unclaimed = {k: b for k, b in boxes.items() if k not in claimed}
    movers = dict(unclaimed)                 # each live box supersedes one moved row at most
    for d in devices:
        if d['presented'] or id(d) in dropped or str(d.get('status') or '').lower() == 'online' \
                or not host_only(d.get('resource')):
            continue
        moved = next((k for k, b in sorted(movers.items())
                      if fold(b.get('model')) == fold(d.get('model')) and host_only(b.get('resource'))), None)
        if moved:
            movers.pop(moved)
            dropped.add(id(d))
            superseded.append({'key': d['key'], 'resource': d['resource'], 'by': moved,
                               'why': f"the {d.get('model')} presents at {boxes[moved].get('resource')} now"})

    kept = [d for d in devices if id(d) not in dropped]
    used = {d['prefix'] for d in kept}
    for key, box in sorted(unclaimed.items()):
        model = str(box.get('model') or '').strip()
        prefix = str(box.get('prefix') or '')
        if not prefix or prefix in used:
            prefix = f'bus:{key}'
        used.add(prefix)
        proto, category, _k = device_identity(prefix) if not prefix.startswith('bus:') else ('visa', '', key)
        kept.append({
            'prefix': prefix, 'protocol': proto or 'visa',
            'category': category or str(box.get('type') or ''), 'key': key,
            'name': model or key, 'address': str(box.get('resource') or ''),
            'port': '', 'resource': str(box.get('resource') or ''), 'model': model,
            'manufacturer': '', 'api': instrument_api_for(model), 'status': 'online',
            'last_seen': '', 'mac': str(box.get('mac') or ''), 'serial': box_serial(box.get('serial')),
            'presented': key, 'panel': f'Gui/Panels/{key}', 'console': None, 'controls': [], 'fields': {},
        })
    return kept, superseded


def live_boxes():
    """The boxes the bench presents now, or {} where there is no panel feed."""
    if device_panels is None:
        return {}
    try:
        return device_panels.PANELS.boxes()
    except Exception:                               # noqa: BLE001 — a reader, never fatal
        return {}


def device_consoles_source():
    """The console tree this process may walk.

    A Device Consoles display that names `"panels"` is drawn by the devices
    themselves off the bus (OS/Apps/Frames/bus-panels), so its own walk is empty
    and the consoles are `device_panels`' mirror of what is presented right now.
    """
    manifest = read_manifest(os.path.join(OS_ROOT, DEVICE_CONSOLES_FOLDER))
    if manifest.get('panels') and device_panels is not None:
        return device_panels.PANELS.consoles()
    return display_source(DEVICE_CONSOLES_FOLDER, manifest)


def discovered_devices():
    """Every addressable discovered device, with whatever will drive it.

    Cached on a fingerprint of both trees -- see `_DEVICES`.
    """
    discovered = display_source(DISCOVERED_FOLDER, read_manifest(
        os.path.join(OS_ROOT, DISCOVERED_FOLDER)))
    consoles = device_consoles_source()

    boxes = live_boxes()
    fingerprint = device_tree_fingerprint((discovered, consoles)) + '|' + hashlib.sha1(
        json.dumps(sorted((k, b.get('serial'), b.get('resource')) for k, b in boxes.items()),
                   default=str).encode()).hexdigest()
    if _DEVICES['fingerprint'] == fingerprint and _DEVICES['report'] is not None:
        return _DEVICES['report']

    index = device_console_index(consoles)
    found = {'rows': {}, 'skipped': 0}
    for base, _dirs, files in os.walk(discovered):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            path = os.path.join(base, name)
            panel = load_json_file(path, None)
            if panel is None:
                continue
            device_rows_in(panel, os.path.relpath(path, discovered), found)

    devices = []
    for prefix in sorted(found['rows']):
        entry = found['rows'][prefix]
        row = entry['row']
        proto, category, key = device_identity(prefix)
        console = index.get(prefix)
        model = str(row.get('model') or '').strip()
        devices.append({
            'prefix': prefix,
            'protocol': proto,
            'category': category,
            'key': key,
            'name': first_field(row, DEVICE_NAME_KEYS) or key,
            'address': first_field(row, DEVICE_ADDRESS_KEYS),
            # THE PORT, AND WHAT ANSWERS ON IT. A box is found at a port --
            # `GPIB #10`, `VXI-11 (:111)`, a serial device node -- and the
            # instant it is found, the command surface it answers there is
            # known, because the model it declared names a file in the library.
            # Carried on every device, every time the list is read, so that
            # "discovered" and "addressable" are never two separate questions.
            'port': str(row.get('port') or '').strip(),
            'resource': str(row.get('resource') or '').strip(),
            'model': model,
            'manufacturer': str(row.get('manufacturer') or '').strip(),
            'api': instrument_api_for(model),
            'status': str(row.get('status') or row.get('_row_state') or '').strip(),
            'last_seen': str(row.get('last_seen') or '').strip(),
            'mac': str(row.get('mac') or '').strip(),
            'panel': entry['panel'],
            'console': console['frame'] if console else None,
            # Ordered as the console declares them, which is the order somebody
            # laid the surface out in -- transport before session, not alphabetical.
            'controls': list(console['controls'].values()) if console else [],
            'fields': {k: v for k, v in row.items() if not k.startswith('_')},
        })

    devices, superseded = join_live_boxes(devices, boxes)
    sightings = len(devices)
    devices, refusals = fold_devices(devices)

    report = {
        'devices': devices,
        'count': len(devices),
        'controllable': sum(1 for d in devices if d['controls']),
        # Rows that named no topic prefix: the roll-up panels and the agent
        # status tables. Reported rather than dropped in silence.
        'skipped': found['skipped'],
        # What the fold did, so the count on screen can be explained without
        # re-deriving it. `sightings` is the number of rows the trees hold;
        # `folded` is how many of them were a second view of a device already
        # on the list. `unresolved` is the reference this could not settle --
        # reported, never guessed at. See `fold_devices`.
        'sightings': sightings,
        'folded': sightings - len(devices),
        'unresolved': refusals,
        # Snapshot rows dropped because the same model now presents at another
        # host address, and what by (join_live_boxes, ROAD-3538).
        'superseded': superseded,
        'presented': sum(1 for d in devices if d.get('presented')),
        # HOW MANY OF THEM CAN BE TOLD WHAT TO DO, and the models that could
        # not be. `unknown_models` is the work list for the instrument library:
        # every name here is a box on the bench answering commands nobody has
        # written down yet. Kept as names rather than a count, because a count
        # cannot be acted on.
        'with_api': sum(1 for d in devices if d['api'].get('known')),
        'unknown_models': sorted({d['model'] for d in devices
                                  if d['model'] and not d['api'].get('known')}),
        'at': int(time.time()),
    }
    _DEVICES['fingerprint'] = fingerprint
    _DEVICES['report'] = report
    return report


def device_control_topics():
    """topic -> the control that declared it. The whitelist for a command."""
    topics = {}
    for device in discovered_devices()['devices']:
        for control in device['controls']:
            topics.setdefault(control['topic'], (device, control))
    return topics


def device_command(payload):
    """Publish one control value on a device's own topic, as (body, status).

    A COMMAND MAY ONLY GO WHERE A CONSOLE ALREADY POINTS. The topic is looked up
    in the index built above rather than taken from the caller, so this endpoint
    cannot be used to publish anywhere on the bus -- the reachable set is
    exactly the controls a generated console declares, and it shrinks when a
    device stops being found. Retention is taken from the same declaration for
    the same reason: which topics may hold a value is not the caller's to decide.
    """
    topic = str(payload.get('topic') or '').strip()
    if not topic:
        return {'error': 'no topic — nothing to publish'}, 400
    if 'value' not in payload:
        return {'error': 'no value — a control publishes a value, even a press'}, 400

    known = device_control_topics().get(topic)
    if not known:
        return {'error': f'no discovered device declares this control: {topic}'}, 404
    device, control = known

    if not bus.available():
        return {'error': 'paho-mqtt is not installed, so nothing can be published'}, 501

    # The envelope the widget engine publishes and the agents already parse
    # (`{"value": …}`); `full_id` marks the origin and is stamped here as this
    # server rather than a browser session, because that is what it was.
    body = json.dumps({'value': payload['value'], 'full_id': 'APKOS_HTTP'})
    try:
        bus.publish_one(topic, body, retain=control['retain'],
                        client_id='apkos-device-command')
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return {'error': f'broker did not take the command: {err}',
                'topic': topic}, 502

    return {'published': True, 'topic': topic, 'value': payload['value'],
            'retained': control['retain'], 'control': control['label'],
            'device': device['name'], 'at': int(time.time())}, 200
