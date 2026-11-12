#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🏷️  A device folder's name, resolved into who made it, what it is and where.

WHAT THIS OWNS
  One transform, over the frame tree `server.build_tree` has just walked: a
  DIRECTORY whose name is a device identifier gets a `device` key holding a
  glyph, a maker, a kind and an address. Nothing else in the tree is touched,
  and no file on disk is written.

    34401A_44-44-44-111-gpib7-4          -> 📈 Keysight 34401A · DMM · GPIB7,4
    00_0A_92_FF_FE_01_56_A3_00-0A-…      -> 🎙️ PreSonus · AVB / Milan entity · 01:56:A3
    0bb426e5-…._googlezone._tcp.local._44-44-44-154
                                         -> 🔵 Google · Google Zone · .154

WHY IT IS HERE AND NOT IN THE TAB STRIP
  `build_tree` is the ONE function behind both readers of a frame tree — the
  live `/api/tree` and the committed `system/trees/<display>.json` snapshot
  `build_os_manifests.py` writes for the static deploy. Resolving here is what
  makes the two agree; resolving in the browser would need `knownDevices.json`
  copied under `system/`, and a second copy of a table is the defect this shop
  keeps finding rather than a way around one.

WHAT IT MUST NOT DO
  Guess. Every field is EVIDENCE or absent: a manufacturer this bench's own
  library states, a maker the IEEE OUI listing registers, a service type the
  device announced. `evidence` records which, always — a name a reader cannot
  check is a name that gets believed instead of read. An unresolved maker is
  printed as the bare OUI under ❓, which is the honest answer and not a blank.

NON-OBVIOUS CONSTRAINT — THE SUBNET IS NOT AN ADDRESS.
  Every box on this bench is on one /24, so spelling it 99 times says nothing
  and costs the width the name needs. The dominant /24 of a tree is shortened
  to `.154` and every other address is spelled in full, which is why this runs
  over a whole tree rather than one folder at a time.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter

import os_roots
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

# Not this file's folder: system/ is web-static's APK:OS. See os_roots.
OS_ROOT = os_roots.OS_ROOT
PORTAL_ROOT = os_roots.PORTAL_ROOT

# The bench's own model table: 181 instruments, each with the manufacturer and
# the function. It is the `declares` rung for anything with a model number --
# stronger than any OUI, because the shop wrote it down about its own kit.
KNOWN_DEVICES = os.path.join(os_roots.komand_library(), '_komand', 'knownDevices.json')
# The maker catalogue: names, glyphs, aka lists, the identify ladder, and the
# IEEE MAC prefixes `fetch_ieee_oui.py` folded in. See resolve-maker.js for the
# same ladder in the browser; the rungs here are a SUBSET of it, because a
# folder name carries less than an announcement does.
MAKERS_WORLD = os.path.join(OS_ROOT, 'system', 'makers.world.json')

UNKNOWN_GLYPH = '❓'

_CACHE = {}


def _load(path):
    """Read a table once, and again whenever it changes on disk.

    Never fatal. The server outlives any one of these files and a display that
    cannot resolve a maker still draws every tab it drew before -- the folder
    name. A missing table is reported once and resolves nothing, rather than
    taking the shell down with it.
    """
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        if path not in _CACHE:
            _CACHE[path] = (None, {})
            report.log('warn', f'⚠️  [NAMES] not available, device tabs keep their folder names: {path}')
        return {}
    cached = _CACHE.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            table = json.load(handle)
    except (OSError, ValueError) as exc:
        report.log('warn', f'⚠️  [NAMES] unreadable, device tabs keep their folder names: {path}: {exc}')
        table = {}
    _CACHE[path] = (stamp, table)
    return table


def _fold(text):
    """The token folding `resolve-maker.js` and `makers_table.py` both use."""
    return re.sub(r'[^a-z0-9]+', ' ', str(text or '').lower()).strip()


def _models():
    """`knownDevices.json`, keyed the way a FOLDER spells a model.

    The table keys are not uniform -- `34401A` sits beside `HP_8903B` and
    `Porta_one`, because they were typed by whoever added the instrument. A
    folder carries the model alone, so the bare tail of a key is indexed as
    well as the key. Both spellings, never a fuzzy match: an instrument is a
    model number or it is not one.
    """
    table = _load(KNOWN_DEVICES)
    index = _CACHE.get(('models', id(table)))
    if index:
        return index
    index = {}
    for key, entry in table.items():
        index.setdefault(key.upper(), entry)
        index.setdefault(key.rpartition('_')[2].upper(), entry)
    _CACHE[('models', id(table))] = index
    return index


def _makers():
    """The catalogue, indexed for the three questions a FOLDER NAME can answer.

    `declares` folds a manufacturer string this bench stated; `speaks` folds an
    announced service type; `named` folds a product name. `prefix` is the IEEE
    MAC table and is the weakest rung -- and it is barred for an ODM, because a
    Brother printer answering on a Cloud Network Technology OUI is the exact
    failure the Vendors Involved display was built to stop.
    """
    world = _load(MAKERS_WORLD)
    key = id(world)
    index = _CACHE.get(('makers', key))
    if index:
        return index

    index = {'byId': {}, 'declares': [], 'speaks': {}, 'named': [], 'prefix': {}}
    for maker in world.get('makers', []):
        identify = maker.get('identify') or {}
        index['byId'][maker['id']] = maker
        for token in [maker.get('name')] + list(maker.get('aka') or []) \
                + list(identify.get('declares') or []):
            if _fold(token):
                index['declares'].append((_fold(token), maker['id']))
        for service in identify.get('speaks') or []:
            index['speaks'][service.lower().rstrip('.')] = maker['id']
        for token in identify.get('named') or []:
            if _fold(token):
                index['named'].append((_fold(token), maker['id']))
        if maker.get('odm'):
            continue
        for prefix in maker.get('oui') or []:
            index['prefix'][prefix.upper().replace('-', ':')] = maker['id']

    # Longest first, or `agilent` claims a string before `agilent technologies`
    # is ever tried and the longer rule is dead code nobody notices.
    index['declares'].sort(key=lambda pair: -len(pair[0]))
    index['named'].sort(key=lambda pair: -len(pair[0]))
    _CACHE[('makers', key)] = index
    return index


def _maker_by_declaration(claimed):
    """A manufacturer string -> a maker id, or None.

    `HP / Agilent / Keysight` is one instrument's manufacturer written three
    ways, and all three are Keysight's `declares` tokens, so the longest match
    wins and the answer is one maker rather than a slash-separated sentence.
    """
    folded = _fold(claimed)
    if not folded:
        return None
    for token, maker_id in _makers()['declares']:
        if token and (folded == token or token in folded):
            return maker_id
    return None


def _maker_by_name(text):
    folded = _fold(text)
    if not folded:
        return None
    for token, maker_id in _makers()['named']:
        if re.search(r'(^| )' + re.escape(token) + r'( |$)', folded):
            return maker_id
        if len(token) >= 4 and token in folded:
            return maker_id
    return None


# ---------------------------------------------------------------------------
# Reading a folder name
# ---------------------------------------------------------------------------

# Two or more `_`/`-` separated hex pairs, ending at something that is not a
# letter or digit. Stated here in this file's own words rather than imported
# from the tab strip's `OS.HARDWARE_ADDRESS`, for the reason that file gives:
# two readings of one rule that disagree ARE the finding. See PLAN-310.01.
HARDWARE_ADDRESS = re.compile(r'^(?:[0-9A-Fa-f]{2}[_-]){2,}[0-9A-Fa-f]{2}(?![0-9A-Za-z])')

# `<instance>._<service>._<tcp|udp>.local._<address>` -- a DNS-SD folder.
DNSSD = re.compile(r'^(?P<head>.+?)\._(?P<service>[^._]+)\._(?P<proto>tcp|udp)'
                   r'\.local\.?_?(?P<addr>.*)$')

IPV4 = re.compile(r'^(\d{1,3})[-.](\d{1,3})[-.](\d{1,3})[-.](\d{1,3})$')
VISA = re.compile(r'^(?P<bus>TCPIP|USB|GPIB|ASRL)(?P<board>\d+)[-_](?P<rest>.+)$', re.I)
GPIB_SLOT = re.compile(r'(?:^|[-_])gpib(?P<board>\d+)(?P<slots>(?:-\d+)*)$', re.I)


def _split_address(name):
    """`<what it is>` and `<where it is>`, split off the end of a folder name.

    The address is a SUFFIX in every generated spelling, and the shapes are
    finite: a VISA resource, an IPv4 quad, a GPIB board and slot, an mDNS
    hostname, or a PTP port and domain. Anything this does not recognise stays
    part of the name, which is the safe direction -- a name wearing its address
    reads worse than an address that failed to become a label.
    """
    port = re.search(r'[-_]port[-_](\d+)(?:_+domain[-_](\d+))?', name, re.I)
    if port:
        return name[:port.start()], f'PORT {port.group(1)}'

    slot = GPIB_SLOT.search(name)
    if slot:
        rail = [part for part in slot.group('slots').split('-') if part]
        return name[:slot.start()], ','.join([f"GPIB{slot.group('board')}"] + rail)

    head, _, tail = name.rpartition('_')
    if not head:
        head, _, tail = name.rpartition('-')
    if not head:
        return name, ''

    visa = VISA.match(tail)
    if visa:
        quad = IPV4.match(visa.group('rest'))
        if quad:
            return head, '.'.join(quad.groups())
        # A USB resource is a vendor and product id, which name the MODEL and
        # not the place. `USB0` is the whole of where it is plugged in.
        return head, f"{visa.group('bus').upper()}{visa.group('board')}"

    quad = IPV4.match(tail)
    if quad:
        return head, '.'.join(quad.groups())

    # `WBS-preMO-222-local` is a hostname with its dot spelled as a dash,
    # because a folder holding a resource string cannot carry the dot.
    if tail.lower().endswith('-local') and len(tail) > 6:
        return head, tail[:-6] + '.local'

    return name, ''


# What a service type is called in words. PRESENTATION ONLY -- the resolution
# above never reads this, and a service missing from it falls back to its own
# spelling, so a new one on the segment appears as `_matter._tcp` rather than
# as nothing. It is here and not in makers.world.json because that file answers
# WHO, and this answers what the announcement is called.
SERVICE_WORDS = {
    'googlecast': 'Cast', 'googlezone': 'Zone', 'googcrossdevice': 'Cross Device',
    'homekit': 'HomeKit', 'sleep-proxy': 'Sleep Proxy', 'airplay': 'AirPlay',
    'raop': 'AirPlay Audio', 'companion-link': 'Companion',
    'spotify-connect': 'Spotify Connect', 'smb': 'SMB', 'http': 'HTTP',
    'rtsp': 'RTSP', 'ipp': 'IPP', 'ipps': 'IPPS', 'ipp-tls': 'IPP TLS',
    'pdl-datastream': 'PDL', 'printer': 'Printer', 'dante': 'Dante',
}

# A run of 12 or more hex characters is an identifier, not a name. It is the
# shortest run that cannot be a word or a model number -- `0BB426E5069E6ECC…`
# is what a Cast device calls itself and what the tab says today.
IDENTIFIER = re.compile(r'[0-9A-Fa-f]{12,}')


def _instance_name(head):
    """A device's own name, or '' when the folder only carries an identifier.

    A UUID, a bare MAC and a 32-character hex blob are identifiers a person
    cannot read and must not be printed as names. An identifier STUCK TO a real
    name -- `Google-Nest-Mini-0bb426e5069e…`, `A61D0FBB7EAD_Living_Room` -- is
    the ordinary case on this segment and the name is what survives taking it
    off either end.
    """
    bare = head.strip('_-. ')
    if not bare:
        return ''
    if HARDWARE_ADDRESS.match(bare):
        return ''
    bare = re.sub(r'[-_.][0-9A-Fa-f]{12,}(?:[-_]\d+)?(?=[-_.]|$)', '', bare)
    bare = re.sub(r'^[0-9A-Fa-f]{12,}[-_.]', '', bare)
    bare = re.sub(r'(?:^|(?<=[-_.]))[0-9A-Fa-f]{12,}(?=[-_.]|$)', ' ', bare)
    if not re.search(r'[A-Za-z]', bare):
        return ''
    if IDENTIFIER.fullmatch(re.sub(r'[^0-9A-Za-z]', '', bare)):
        return ''
    spaced = re.sub(r'(?<![0-9])-|-(?![0-9])', ' ', bare.replace('_', ' '))
    return re.sub(r'\s+', ' ', spaced).strip()


def _title(text):
    """Title case that leaves a token ALONE if it already spells itself.

    `WBS`, `HD` and `TV` are initialisms and `preMO` is a product name; all
    four are how the maker writes them, and capitalising a word that already
    carries a capital is this shop renaming somebody else's product. Only an
    all-lower-case word is touched.
    """
    return ' '.join(word if word != word.lower() else word.capitalize()
                    for word in str(text).split())


def _frames(node):
    """Every inlined frame under a directory node, nearest first."""
    found = []
    for child in (node or {}).get('children') or []:
        if child.get('type') == 'directory':
            found.extend(_frames(child))
        elif isinstance(child.get('content'), dict):
            found.append(child['content'])
    return found


def _identity_kind(node):
    """What the device's own generated panel calls itself.

    Every console frame opens with one `<family>_Console` block whose Identity
    description is the family in words -- `AVB / Milan entity`, `DNS-SD
    service`, `Google Cast device`, `MIDI port`. It is written by the
    orchestrator that discovered the thing, so it is the device's own account
    of what it is rather than this file's reading of a folder name.
    """
    for content in _frames(node):
        for block in content.values():
            if not isinstance(block, dict):
                continue
            identity = (block.get('blocks') or {}).get('Identity') or {}
            english = (identity.get('description') or {}).get('En')
            if english:
                return str(english).strip()
    return ''


# The device's own place in the bus namespace: `.../Device/<group>/<leaf>/<field>`.
# The leaf is the name the SCAN gave it, which is the one name on this whole
# ladder a person actually chose -- `Garage_TV`, not `Chromecast_44-44-44-152`.
DEVICE_TOPIC = re.compile(r'/Device/(?P<path>[^/]+(?:/[^/]+)*)/[^/]+$')


def _topic_name(node):
    """The name the scan filed this device under, or ''."""
    for content in _frames(node):
        for block in content.values():
            if not isinstance(block, dict):
                continue
            fields = ((block.get('blocks') or {}).get('Identity') or {}).get('fields') or {}
            for field in fields.values():
                match = DEVICE_TOPIC.search(str((field or {}).get('topic') or ''))
                if not match:
                    continue
                leaf = re.sub(r'[:_]\d+$', '', match.group('path').split('/')[-1])
                leaf = re.sub(r'[._-]local$', '', leaf, flags=re.I)
                name = _instance_name(leaf)
                if name and not name.lower().startswith('dev'):
                    return name
    return ''


def resolve(name, node=None):
    """One directory name -> `{glyph, maker, model, kind, where, label, evidence}`.

    None means "this is not a device folder", and it is the ordinary answer:
    `0_Spectrum`, `GPIO`, `1_Setup` and `0_DMM_Instrument` are folders inside a
    device and must keep their own names. THE GATE IS EVIDENCE, not shape --
    something has to have identified this as a box before a label is built for
    it, or the panel folders inside every instrument get one too. That was the
    first measurement of this file: 220 labels over 99 devices.
    """
    makers = _makers()

    head, where = _split_address(name)
    model_token = re.split(r'[._]', head, 1)[0]
    entry = _models().get(model_token.upper())

    maker_id = None
    evidence = ''
    glyph = UNKNOWN_GLYPH
    maker = ''
    model = ''
    kind = ''

    # ---- rung 1: this bench's own model table states the manufacturer ------
    if entry:
        model = model_token
        kind = entry.get('type') or ''
        maker_id = _maker_by_declaration(entry.get('manufacturer'))
        evidence = f"model={model_token} manufacturer={entry.get('manufacturer')}"
        if not maker_id:
            # Named by our own library and absent from the catalogue: a real
            # maker, and the most useful thing to print is what we called it.
            maker = str(entry.get('manufacturer') or '')

    # ---- rung 2: the service type it announced -----------------------------
    service = ''
    dnssd = DNSSD.match(name)
    if dnssd:
        service = f"_{dnssd.group('service')}._{dnssd.group('proto')}.local"
        if not maker_id and not maker:
            maker_id = makers['speaks'].get(service)
            if maker_id:
                evidence = f'service_type={service}'

    # ---- rung 3: the name it is filed under --------------------------------
    if not maker_id and not maker:
        maker_id = _maker_by_name(head)
        if maker_id:
            evidence = f'named~{head}'

    # ---- rung 4: the OUI, weakest and last ---------------------------------
    oui = ''
    if HARDWARE_ADDRESS.match(name):
        oui = ':'.join(part.upper() for part in re.split(r'[_-]', name)[:3])
        if not maker_id and not maker:
            maker_id = makers['prefix'].get(oui)
            if maker_id:
                evidence = f'oui={oui}'

    midi = re.match(r'^(Input|Output)[-_]Dev(\d+)', name, re.I)

    # ---- the gate ----------------------------------------------------------
    #
    # A DEVICE IS A SHAPE, NOT A NAME. Something has to have identified this
    # folder as a box before a label is built for it: a model in the bench's
    # own table, a DNS-SD announcement, a hardware address, a resource string,
    # or a MIDI port. Nothing else qualifies, and in particular a MAKER'S NAME
    # DOES NOT -- `2_Knobs/0_knobs/6_WBS ELMA` is a knob drawn in a Ward-Beck
    # style, `PI/DISCOVERY/Dante` is a module that speaks Dante, and
    # `10_Google and Apple/appletv` is a drawing. Measured before this gate:
    # 220 labels over 99 devices, then 9 more across four other trees, each one
    # a folder that merely mentioned somebody.
    #
    # The maker rungs still run FIRST, because they are what a device that
    # passed the gate is named by. They just do not open it.
    if not (entry or dnssd or oui or where or midi):
        return None

    if maker_id:
        record = makers['byId'][maker_id]
        maker = record.get('name') or maker_id
        glyph = record.get('icon') or UNKNOWN_GLYPH
    elif oui:
        # Unclaimed, and saying so with the prefix is more use than a blank:
        # the OUI is the question somebody can go and answer.
        maker = maker or oui
        evidence = evidence or f'oui={oui} — unclaimed'

    # ---- what it is --------------------------------------------------------
    if not kind:
        filed = _topic_name(node) if node else ''
        if filed and not maker:
            maker_id = _maker_by_name(filed)
            if maker_id:
                record = makers['byId'][maker_id]
                maker, glyph = record.get('name') or maker_id, record.get('icon') or glyph
                evidence = f'named~{filed}'
        kind = _title(filed)
    if not kind:
        instance = _instance_name(dnssd.group('head') if dnssd else head)
        kind = _title(instance)
    if not kind and service:
        token = dnssd.group('service').lower()
        kind = SERVICE_WORDS.get(token, _title(token.replace('-', ' ')))
    if not kind and node:
        kind = _identity_kind(node)

    # A MIDI port is an IN or an OUT before it is anything else, and the folder
    # is the only place that says which.
    if midi:
        kind = 'MIDI ' + ('in' if midi.group(1).lower() == 'input' else 'out')
        where = where or f'Dev{midi.group(2)}'

    # `Google` then `Google Nest Mini` says Google twice on a 24px tab.
    if maker and _fold(kind).startswith(_fold(maker)):
        kind = _title(kind[len(maker):].strip(' -_')) or kind

    spoken = ''
    if service and kind:
        token = dnssd.group('service').lower()
        words = SERVICE_WORDS.get(token, _title(token.replace('-', ' ')))
        # `Cast Group · Cast` says it twice; `Chromecast · Cast` does not,
        # because `cast` is not a word of `chromecast`.
        if not re.search(r'(^| )' + re.escape(_fold(words)) + r'( |$)', _fold(kind)):
            spoken = words

    return {
        'glyph': glyph,
        'maker': maker,
        'model': model,
        'kind': kind,
        'speaks': spoken,
        'where': where,
        'oui': oui,
        'folder': name,
        'label': _label(maker, model, kind, spoken, where),
        'evidence': evidence,
    }


def _label(maker, model, kind, spoken, where):
    """WHO · WHAT · WHAT IT SPEAKS · WHERE, with every empty part left out."""
    who = ' '.join(part for part in (maker, model) if part)
    return ' · '.join(part for part in (who, kind, spoken, where) if part)


def name_devices(tree):
    """Annotate every device directory in a walked frame tree, in place.

    Returns the number annotated. The two passes are the subnet rule in the
    module docstring: nothing can be shortened until every address in the tree
    has been read, so the label is assembled only after the count is in.
    """
    found = []

    def walk(node):
        for child in node.get('children') or []:
            if child.get('type') != 'directory':
                continue
            device = resolve(child['name'], child)
            if device:
                child['device'] = device
                found.append(device)
            walk(child)

    walk(tree)
    if not found:
        return 0

    subnets = Counter()
    for device in found:
        quad = re.fullmatch(r'(\d{1,3}\.\d{1,3}\.\d{1,3})\.(\d{1,3})', device['where'] or '')
        if quad:
            subnets[quad.group(1)] += 1
    common = subnets.most_common(1)[0][0] if subnets else None

    for device in found:
        if common and device['where'].startswith(common + '.'):
            device['where'] = device['where'][len(common):]
        device['label'] = _label(device['maker'], device['model'], device['kind'],
                                 device['speaks'], device['where'])
    return len(found)
