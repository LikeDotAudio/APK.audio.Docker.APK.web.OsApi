# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🎛️ Groups of devices, derived — what is one instrument, and what is a gang.

The Device Consoles strip is flat. Twenty-three tabs, one per ADDRESS, and an
address is not a box: `33210A · .160` and `33210A · .171` are two doors into one
generator, and nothing on that strip says so. Meanwhile five generator tabs are
three instruments that are wired together and driven together, and there is no
surface anywhere that can turn them on at once.

This builds both, and it LISTS NEITHER. Two ties, and each is read off something
the bench already generated:

    BOX    two consoles resolving to one serial in the capture points. Not a
           group of devices at all — one device with two doors. The join is
           `6_Capture_Points/2_Lab_Instruments/<Family>/<Family>.json`, written
           by the sweep, filing every instrument by serial with each of its
           control addresses under it.
    GANG   every console of one family. The generators are the case that asked
           for it: separate instruments, looped together, that want one switch.

**A gang offers only what every member can actually take.** Its command list is
the INTERSECTION of the argument-free `do` verbs across the distinct models in
it, resolved through each model's own `<model>.komand`. So a gang of a 33210A
and a 33220A offers `Output_ON` because both have it, and offers nothing that
only one of them could answer — a fan-out that half the gang rejects is worse
than no fan-out, because the half that worked leaves the bench in a state the
operator did not ask for and cannot see.

Where a command may GO is not this file's to decide either: the target is the
`komand_handler.target` a generated console already declares, which is the same
rule `server.device_command` and `hour_chime` are held to.

Resolution of both trees is `hour_chime`'s. One definition of where the consoles
are and what a model can do, imported rather than copied.
"""

import json
import os
import time

import hour_chime

OS_ROOT = os.path.dirname(os.path.abspath(__file__))
PORTAL_ROOT = os.path.abspath(os.path.join(OS_ROOT, '..'))

STATE_TOPIC = 'APK.audio/System/DeviceGroups/State'
COMMAND_TOPIC = 'APK.audio/System/DeviceGroups/Command'

# The capture-points frame tree, which is where the address -> serial join is.
# Read out of the display's own manifest for the reason `console_source` is: a
# move of the tree moves the join with it.
CAPTURE_DISPLAY = 'Capture Points'
CAPTURE_FALLBACK = ('APK:PODS/APK:audio:WebPortal/SRC/APK:FrontEnd/'
                    'Gui_Frames/6_Capture_Points')


def capture_source():
    """The generated capture-points frame tree, wherever it is."""
    manifest = {}
    path = os.path.join(OS_ROOT, CAPTURE_DISPLAY, 'display.json')
    if os.path.isfile(path):
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                manifest = json.load(fh)
        except (OSError, ValueError):
            manifest = {}
    source = manifest.get('source') or CAPTURE_FALLBACK
    for base in (hour_chime.REPOSITORY_ROOT, PORTAL_ROOT):
        candidate = os.path.abspath(os.path.join(base, source))
        if os.path.isdir(candidate):
            return candidate
    tail = source.split('APK:FrontEnd/', 1)
    if len(tail) == 2:
        candidate = os.path.abspath(os.path.join(PORTAL_ROOT, 'APK:FrontEnd', tail[1]))
        if os.path.isdir(candidate):
            return candidate
    return os.path.join(hour_chime.REPOSITORY_ROOT, source)


def _tables_in(node):
    """Every OcaTable's rows, anywhere in a frame."""
    if isinstance(node, list):
        for item in node:
            yield from _tables_in(item)
        return
    if not isinstance(node, dict):
        return
    if node.get('type') == 'OcaTable' and isinstance(node.get('data'), list):
        for row in node['data']:
            if isinstance(row, dict):
                yield row
    for value in node.values():
        yield from _tables_in(value)


def serials():
    """`(family, address-fragment) -> serial`, off the capture points.

    The point path is `<Family>/<SERIAL>/<TERMINAL>`, and a terminal that names
    a bus address is what ties a console to a box: `TCPIP_44.44.44.160_INSTR`,
    `GPIB0_10_INSTR`. Reduced to digits so it survives the three spellings the
    same address has across the tree — `44.44.44.160`, `44-44-44-160`,
    `GPIB0::10` and `GPIB0-10` are one address written four ways, and a join on
    the punctuation would match none of them.
    """
    found = {}
    source = capture_source()
    for base, _dirs, files in os.walk(source):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            try:
                with open(os.path.join(base, name), 'r', encoding='utf-8') as fh:
                    frame = json.load(fh)
            except (OSError, ValueError):
                continue
            for row in _tables_in(frame):
                point = str(row.get('point') or '')
                parts = point.split('/')
                if len(parts) < 3 or str(row.get('domain') or '') != 'control':
                    continue
                family, serial, terminal = parts[0], parts[1], '/'.join(parts[2:])
                key = digits(terminal)
                if key:
                    found.setdefault((family, key), serial)
    return found


def digits(text):
    """Every digit in this string, in order. The address, minus its spelling."""
    return ''.join(character for character in str(text) if character.isdigit())


def is_serial(text):
    """Is this an instrument's serial, or the placeholder for not having one?

    `DMM/0/…` files four addresses under a serial of `0`, which is what the
    builder writes when `*IDN?` came back without one. Joining on it would
    report those four as ONE INSTRUMENT WITH FOUR DOORS — the exact claim this
    module exists to make, made about four separate DMMs, and indistinguishable
    on screen from the generator group that is real. A serial carries letters:
    `MY48000299`, `US38001234`, `DS1ZA00000001`. `0` does not.
    """
    text = str(text or '').strip()
    return len(text) > 2 and any(character.isalpha() for character in text)


def members():
    """Every console that can be commanded, with whatever identifies its box.

    One row per CONSOLE, not per instrument — telling those two apart is the
    whole job below, and it cannot be done by a walker that has already merged
    them.
    """
    source = hour_chime.console_source()
    join = serials()
    found = []
    for base, _dirs, files in os.walk(source):
        for name in sorted(files):
            if not name.endswith('.json'):
                continue
            path = os.path.join(base, name)
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    frame = json.load(fh)
            except (OSError, ValueError):
                continue
            console = os.path.relpath(path, source).split(os.sep)[0]
            for _field, handler in hour_chime._handlers_in(frame, []):
                target = str(handler.get('target') or '')
                model = str(handler.get('model') or '')
                if not (model and target.endswith('/Write')):
                    continue
                family = family_of(target)
                # The address is the console folder's tail: `33210A_44-44-44-160`
                # -> `44-44-44-160`, `4263A_GPIB0-17` -> `GPIB0-17`.
                address = console.split('_', 1)[1] if '_' in console else console
                serial = join.get((family, digits(address)))
                serial = serial if is_serial(serial) else None
                found.append({'console': console, 'address': address,
                              'model': model, 'family': family,
                              'serial': serial, 'topic': target})
                break                     # one handler is enough to place a console
    # One row per console, and consoles are unique by folder name.
    return {row['console']: row for row in found}


# `…/Device/<Family>/<Model>/Dev0/Write` -> `<Family>`. Imported rather than
# copied, for the reason the tree resolution above is: `hour_chime` branches on
# the family too now — it is how a generator stays out of the beep roster — and
# two readings of one topic that agree today are two that can disagree later.
family_of = hour_chime.family_of


def shared_commands(models):
    """Argument-free `do` verbs every one of these models can resolve.

    An INTERSECTION, and empty when the models disagree — see the header. Only
    `do`, because a fan-out carries no value: a SET would have to invent one,
    and inventing an amplitude for a bench full of generators is not something
    this file is entitled to do.
    """
    shared = None
    for model in sorted(set(models)):
        table = (hour_chime.vocabulary(model).get('do') or {})
        able = {name: str(command.get('scpi') or '')
                for name, command in table.items()
                if isinstance(command, dict)
                and str(command.get('scpi') or '')
                and not hour_chime.PLACEHOLDER.search(str(command.get('scpi') or ''))}
        shared = able if shared is None else {n: s for n, s in shared.items() if n in able}
    return shared or {}


def groups():
    """Every group on this bench, strongest tie first.

    A BOX group is only reported when it has more than one console: a lone
    console is a device, not a group, and reporting it as one would bury the
    four real ties in twenty-three trivial ones.
    """
    rows = members()
    boxes, gangs = {}, {}
    for row in rows.values():
        if row['serial']:
            boxes.setdefault((row['family'], row['serial']), []).append(row)
        gangs.setdefault(row['family'], []).append(row)

    found = []
    for (family, serial), group in sorted(boxes.items()):
        if len(group) < 2:
            continue
        found.append(_group(
            f'box:{serial}', 'box', f'{group[0]["model"]} · {serial}', family, group,
            note=(f'{len(group)} consoles, one instrument — '
                  f'{", ".join(sorted(m["address"] for m in group))} are doors '
                  f'into the same box')))

    for family, group in sorted(gangs.items()):
        if len(group) < 2:
            continue
        # Counted on the TOPIC, not the console and not the serial. A console
        # with no serial is an instrument nobody has identified, not an
        # instrument nobody has -- and two consoles on one Write topic are one
        # thing to command whatever the capture points know about them.
        instruments = {m['topic'] for m in group}
        named = {m['serial'] for m in group if m['serial']}
        found.append(_group(
            f'gang:{family}', 'gang', family, family, group,
            note=(f'{len(group)} consoles reaching {len(instruments)} topic(s), '
                  f'{len(named)} of them identified by serial — driven together')))

    # WHETHER THE JOIN TREE IS THERE AT ALL, CARRIED IN THE ANSWER.
    #
    # `serials()` walks `capture_source()` with `os.walk`, which yields nothing
    # for a directory that does not exist -- so an ABSENT join and a bench where
    # no instrument has been identified produce the identical report: zero
    # serials, no BOX group, and a sheet of gangs that looks complete. Those are
    # not the same fact and a reader cannot tell them apart from the numbers.
    #
    # `6_Capture_Points/` is DERIVED and gitignored (see .gitignore): it was
    # written by `build_capture_points.py`, which was removed on 2026-09-10 with
    # the tree it lived in, so on a fresh checkout it is simply not there and
    # nothing in this repository can make it. That is the state this bench is in
    # today, and it is why `identified` reads 0 rather than 15 and why the BOX
    # group `33210A · MY48000299` cannot form. PLAN-808.01.
    #
    # A FLAG AND NOT AN EXCEPTION. This function also feeds the retained bus
    # document at STATE_TOPIC, and raising here would take the whole sheet --
    # seven real gangs -- off the bus on any checkout without a bench. The gangs
    # are true without the join; only the BOX half depends on it. So the answer
    # says which half it could not compute.
    return {'groups': found, 'count': len(found),
            'consoles': len(rows),
            'identified': sum(1 for r in rows.values() if r['serial']),
            'source': os.path.relpath(hour_chime.console_source(), hour_chime.REPOSITORY_ROOT),
            'join': os.path.relpath(capture_source(), hour_chime.REPOSITORY_ROOT),
            'join_present': os.path.isdir(capture_source()),
            'at': int(time.time())}


def _group(identifier, kind, label, family, group, note=''):
    models = [member['model'] for member in group]
    commands = shared_commands(models)
    # One target per BOX, not per console. Two doors into one instrument share a
    # Write topic; sending the same command down both would ring it twice.
    targets = sorted({member['topic'] for member in group})
    return {
        'id': identifier, 'kind': kind, 'label': label, 'family': family,
        'note': note,
        'models': sorted(set(models)),
        'members': sorted(group, key=lambda m: m['console']),
        'targets': targets,
        'commands': [{'command': name, 'scpi': commands[name]}
                     for name in sorted(commands)],
    }


def command(payload):
    """Fan one command out to every target in a group, as (body, status).

    A COMMAND MAY ONLY GO WHERE A CONSOLE ALREADY POINTS, AND ONLY IF EVERY
    MEMBER CAN TAKE IT. The group is looked up here and the command checked
    against that group's own intersection, so this endpoint can no more publish
    an arbitrary topic than `server.device_command` can, and it cannot send a
    gang something only half of it understands.
    """
    identifier = str(payload.get('group') or '').strip()
    name = str(payload.get('command') or '').strip()
    if not identifier:
        return {'error': 'no group — nothing to drive'}, 400
    if not name:
        return {'error': 'no command — a group is driven by a named komand'}, 400

    group = next((g for g in groups()['groups'] if g['id'] == identifier), None)
    if not group:
        return {'error': f'no such group: {identifier}'}, 404
    if not any(entry['command'] == name for entry in group['commands']):
        return {'error': f'{name} is not a command every member of '
                         f'{group["label"]} can take',
                'offered': [entry['command'] for entry in group['commands']]}, 400

    try:
        import paho.mqtt.publish as mqtt_publish
    except ImportError:
        return {'error': 'paho-mqtt is not installed, so nothing can be published'}, 501

    sent = []
    for member in group['members']:
        scpi = hour_chime.strikeable(member['model'], name) or _scpi_for(member['model'], name)
        if scpi and member['topic'] not in [entry['topic'] for entry in sent]:
            sent.append({'topic': member['topic'], 'scpi': scpi,
                         'model': member['model'], 'console': member['console']})

    messages = [{'topic': entry['topic'], 'payload': entry['scpi'], 'retain': False}
                for entry in sent]
    messages.append({'topic': COMMAND_TOPIC, 'retain': False, 'payload': json.dumps({
        'group': group['id'], 'label': group['label'], 'command': name,
        'targets': [entry['topic'] for entry in sent], 'at': int(time.time()),
        'by': 'APKOS_HTTP'})})
    try:
        mqtt_publish.multiple(messages, hostname=hour_chime.BROKER_HOST,
                              port=hour_chime.BROKER_PORT, keepalive=5,
                              client_id='apkos-device-groups')
    except Exception as err:                      # noqa: BLE001 — any broker fault
        return {'error': f'broker did not take the command: {err}',
                'group': group['id'], 'command': name}, 502

    return {'published': True, 'group': group['id'], 'label': group['label'],
            'command': name, 'sent': sent, 'at': int(time.time())}, 200


def _scpi_for(model, name):
    """This model's SCPI for a named `do`, argument-free or not at all."""
    table = (hour_chime.vocabulary(model).get('do') or {})
    command_row = table.get(name)
    if not isinstance(command_row, dict):
        return None
    scpi = str(command_row.get('scpi') or '')
    return None if not scpi or hour_chime.PLACEHOLDER.search(scpi) else scpi


if __name__ == '__main__':
    report = groups()
    print(f'🎛️  {report["count"]} group(s) over {report["consoles"]} console(s); '
          f'{report["identified"]} console(s) resolve to a serial')
    print(f'    consoles {report["source"]}')
    print(f'    join     {report["join"]}')
    if not report['join_present']:
        # Said before the sheet rather than after it: a reader who stops at the
        # counts must not read "0 identified" as a bench with no serials on it.
        print('    ⚠ THE JOIN TREE IS NOT THERE. Every BOX group is unformable and')
        print('      `identified` reads 0 for that reason, not because no console')
        print('      resolves. 6_Capture_Points/ is derived and gitignored, and the')
        print('      program that wrote it was removed on 2026-09-10 — so nothing in')
        print('      this repository can rebuild it. The gangs below are unaffected;')
        print('      they are counted on the Write topic and need no serial.')
    print()
    for group in report['groups']:
        print(f'  {group["kind"].upper():5} {group["label"]}')
        print(f'        {group["note"]}')
        for member in group['members']:
            print(f'        · {member["console"]:34} {member["serial"] or "—":14} '
                  f'{member["topic"].split("/Device/")[-1]}')
        print(f'        commands every member takes: '
              f'{", ".join(e["command"] for e in group["commands"]) or "none"}\n')
