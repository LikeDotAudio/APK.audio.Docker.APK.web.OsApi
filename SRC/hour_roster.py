# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🔔 The hour chime's roll call: who is struck, who is unmuted, who is silent, who could
signal and which cast devices are counted (moved out of hour_chime.py, ROAD-3755).

Derived every time from the two inputs hour_chime.py's header names — the generated
Device Consoles frames and each model's `.komand` vocabulary — so there is no list of
models here either. hour_chime imports all of it back; read its header for the why.
"""

import json
import os
import re

import os_roots
import report  # noqa: E402 — say it on the bus too (ROAD-3695)


# FOUND, NOT COUNTED, AND THE WITNESS IS A DIRECTORY THAT STILL EXISTS.
#
# This climbed a fixed two levels and confirmed the result by looking for
# `.apk.scripts` beside it. Both halves went wrong at once: the 2026-09-06 split
# put this file three levels deeper, so two levels up is `APK:PODS` rather
# than the checkout, and `.apk.scripts` was deleted on 2026-09-10 — so the
# witness could no longer be found even where it was looked for, and
# REPOSITORY_ROOT silently became PORTAL_ROOT.
#
# THAT IS NOT A SILENT FAILURE, IT IS A LOUD WRONG ANSWER. `komand_library()`
# then resolved to a path under the portal that does not exist, `vocabulary()`
# returned `{}` for every model, and the roll call reported every console on the
# bench as `the command is not in this model’s table` — a bench that never
# chimes and blames the consoles, which is the exact failure `komand_library`'s
# own docstring says it is written to avoid.
#
# The marker is `APK:PODS`: the one directory the split created, that every
# stack lives under, and that a checkout has and an image does not. PORTAL_ROOT
# stays the answer when there is no checkout above — in the image the portal is
# everything there is to see. PLAN-760.01. The walk now lives in os_roots,
# because the pod-repo split took this file out of APK:OS altogether and every
# module here has to agree on where the portal went.
OS_ROOT = os_roots.OS_ROOT
PORTAL_ROOT = os_roots.PORTAL_ROOT
REPOSITORY_ROOT = os_roots.REPOSITORY_ROOT


# A `<placeholder>` in a SCPI template. A command carrying one needs a value
# from somewhere, and the chime has no value to give it -- which is exactly what
# separates `SYSTem:BEEPer` from `SYSTem:BEEPer:STATe <value>`.
PLACEHOLDER = re.compile(r'<[^>]+>')

KOMAND_VERBS = ('set', 'rig', 'nab', 'do')

# Families whose instruments are held out of the beep roster because they can
# mark the hour with a signal instead. One entry, and it earned itself: a
# generator's SYNC BNC is a TTL edge, and the three on this bench are looped
# together. See the header, and `nrc_program` below for what that edge would be.
SIGNAL_FAMILIES = ('Generator',)

# The sidecar the console generator drops beside every frame it writes, and the
# `type` in it that means Google Cast. It is read because it is the ONLY place a
# console's kind, model and address are written down -- the frame JSON carries
# neither, every identity field in it defaults to `---` and is filled from the
# bus at runtime. See `cast_roll`.
CONSOLE_WITNESS = '.generated-by-apkaudio'
CAST_TYPE = 'chromecast'


# --------------------------------------------------------------------------
# Where the two inputs live
# --------------------------------------------------------------------------

def komand_library():
    """The instrument library, wherever this process is running.

    Resolved rather than written, for the reason `server._komand_library` is: a
    wrong path here is not an error anybody sees, it is a bench that never
    chimes and never says why. One resolver for both: os_roots.
    """
    return os_roots.komand_library()


def console_source():
    """The generated Device Consoles frame tree.

    Read out of the display's own `display.json` rather than written here, so a
    move of the frame tree moves the roll call with it. The literal is the
    fallback for a checkout whose manifest has not been written yet.
    """
    manifest = {}
    path = os.path.join(OS_ROOT, 'Device Consoles', 'display.json')
    if os.path.isfile(path):
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                manifest = json.load(fh)
        except (OSError, ValueError):
            manifest = {}
    # Drawn by the devices themselves: the consoles are whatever is presented
    # on the bus right now, mirrored by `device_panels`. See server's
    # `device_consoles_source`, which this matches.
    if manifest.get('panels'):
        try:
            import device_panels
            return device_panels.PANELS.consoles()
        except Exception:                            # noqa: BLE001 — fall through to a file tree
            pass
    source = manifest.get('source') or os_roots.gui_frames_source('7_Device_Consoles')
    # As written from the checkout, then re-rooted at whichever APK:FrontEnd is
    # actually here: the image drops the checkout prefix and lands the trees as
    # siblings, and a manifest written before a move still names the old one.
    return os_roots.portal_source(source)


# --------------------------------------------------------------------------
# The vocabularies, read once
# --------------------------------------------------------------------------

_vocabularies = {}


def vocabulary(model):
    """`<model>.komand` as {verb: {name: command}}, or {} if there is no table.

    Cached for the life of the process. The tables are checked-in files that
    change with a commit, not with the bench, so re-reading them every hour
    would buy nothing.
    """
    if model in _vocabularies:
        return _vocabularies[model]
    found = {}
    library = komand_library()
    if os.path.isdir(library):
        for family in sorted(os.listdir(library)):
            path = os.path.join(library, family, model, f'{model}.komand')
            if not os.path.isfile(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    found = json.load(fh)
            except (OSError, ValueError) as exc:
                report.log('warn', f'⚠️  [CHIME] {model}: {exc}')
                found = {}
            break
    _vocabularies[model] = found
    return found


def command_in(model, name):
    """(verb, command) for this named command, over all four verb buckets."""
    vocab = vocabulary(model)
    for verb in KOMAND_VERBS:
        command = (vocab.get(verb) or {}).get(name)
        if isinstance(command, dict):
            return verb, command
    return None, None


def beeper_switch(model):
    """The SCPI that switches this model's beeper ON, or None.

    SYSTem-scoped when the model offers both spellings: `SYSTem:BEEPer:STATe`
    and `:BEEPer:STATe` reach the same node on the instruments that have two,
    and picking deterministically keeps what goes on the wire stable between
    runs rather than following whichever key the file was written with.
    """
    candidates = []
    for name, command in (vocabulary(model).get('set') or {}).items():
        scpi = str(command.get('scpi') or '')
        if 'BEEP' not in scpi.upper():
            continue
        values = [str(v).upper() for v in ((command.get('arg') or {}).get('values') or [])]
        if 'ON' not in values or len(PLACEHOLDER.findall(scpi)) != 1:
            continue
        candidates.append((0 if 'SYST' in scpi.upper() else 1, name, scpi))
    if not candidates:
        return None
    _, name, scpi = sorted(candidates)[0]
    return name, PLACEHOLDER.sub('ON', scpi)


def strikeable(model, name):
    """The SCPI this named command sends, if it can be sent with no argument.

    A DO with a placeholder left in it would go on the wire as the literal
    `<value>`, which is not a beep, it is a syntax error the instrument answers
    by lighting its ERROR lamp. There is nothing here to fill one in with.
    """
    verb, command = command_in(model, name)
    if verb != 'do' or not command:
        return None
    scpi = str(command.get('scpi') or '')
    if 'BEEP' not in scpi.upper() or PLACEHOLDER.search(scpi):
        return None
    return scpi


# --------------------------------------------------------------------------
# The roll call
# --------------------------------------------------------------------------

def _handlers_in(node, found):
    """Every `komand_handler` in one console frame, with its own field name."""
    if isinstance(node, list):
        for item in node:
            _handlers_in(item, found)
        return found
    if not isinstance(node, dict):
        return found
    for name, field in node.items():
        if not isinstance(field, dict):
            continue
        handler = field.get('komand_handler')
        if isinstance(handler, dict) and handler.get('enable') is not False:
            found.append((name, handler))
        _handlers_in(field, found)
    return found


def family_of(topic):
    """`…/Device/<Family>/<Model>/Dev0/Write` -> `<Family>`, or `''`.

    The family is the only thing about an instrument that this file is allowed
    to branch on, and it is read off the topic rather than out of a table, for
    the same reason the rest of the roll call is derived: a list here would go
    stale against a bench nobody edited this file for.
    """
    segments = topic.split('/')
    try:
        return segments[segments.index('Device') + 1]
    except (ValueError, IndexError):
        return ''


def cast_roll(source):
    """Every Google Cast device the console generator has written a frame for.

    THE SECOND DERIVATION, and it exists because the first one cannot see these.
    `_handlers_in` looks for `komand_handler`s; a cast console has none. Its
    buttons publish onto `…/Protocols/chromecast/Device/<Family>/<Device>/
    Control/<Verb>`, served by the Cast crate rather than translated by the
    komand agent, so the beep roster walks past every one of them.

    Read off the generator's own `.generated-by-apkaudio` witness, and off the
    console tree rather than off the broker, for two reasons that are one
    reason. The witness is the only place a console's kind, model and ADDRESS
    are written down — every identity field in the frame itself defaults to
    `---` and is filled from the bus by a browser. And this roll call has to
    resolve on a checkout with no broker running: the retained roots
    `…/Vendors/Google/Chromecast/+/online` and `…/Protocols/chromecast/Device/#`
    say this at runtime and say nothing at check time, and a gate that cannot
    run offline is not a gate. The witness names the second of those roots in
    its own `write_topic`, so this is that tree, read where it is durable.

    Nothing publishes to this list. See the header for why it is not `unmute`.
    """
    found, seen = [], set()
    for base, _dirs, files in os.walk(source):
        if CONSOLE_WITNESS not in files:
            continue
        try:
            with open(os.path.join(base, CONSOLE_WITNESS), 'r', encoding='utf-8') as fh:
                witness = json.load(fh)
        except (OSError, ValueError):
            continue
        if witness.get('type') != CAST_TYPE:
            continue
        topic = str(witness.get('write_topic') or '')
        if not topic.endswith('/Write'):
            continue
        # One entry per DEVICE, not per console, and the same `seen` rule the
        # beep roster uses for the same reason: `Basement speaker` answers at
        # .160 and .165 and is one loudspeaker, not two.
        if topic in seen:
            continue
        seen.add(topic)
        family = family_of(topic)
        found.append({
            'model': str(witness.get('model') or ''),
            'topic': topic,
            'console': os.path.relpath(base, source),
            'address': str(witness.get('resource') or ''),
            'family': family,
            'transport': 'mqtt',
            'why': (f'{family} — driven over MQTT on …/Control/, not by a '
                    f'komand_handler; nothing in this file rings it'),
        })
    return sorted(found, key=lambda entry: (entry['model'], entry['topic']))


def unverified_in(model, *names):
    """The named commands this model's table marks `unverified`, in order.

    THE AUTOMATED PATH REFUSES BY DEFAULT, AND THIS IS THE SECOND AUTOMATED
    PATH. `check_komand_unverified.mjs` put the gate in `sendKomand` rather than
    in the form handler precisely so the next automated path would inherit it —
    and this module bypasses the komand agent on purpose, for the reason its own
    header gives, so it bypassed the flag with it. It did not inherit anything;
    it has to state the same ruling itself, and this is where it states it.

    A CHIME IS THE STRONGEST CASE FOR HONOURING THE FLAG, NOT THE WEAKEST. It is
    the one thing in this tree that acts on hardware without being asked: hourly,
    unattended, at a bench nobody is watching. An unverified row is a line of
    SCPI nobody has watched an instrument answer, and sending one unattended is
    how a bench acquires an ERROR lamp overnight with no session to connect it
    to. Refusing costs a beep; the flag exists because the other cost is not
    bounded. PLAN-760.01.
    """
    flagged = []
    for name in names:
        if not name:
            continue
        _verb, command = command_in(model, name)
        if command and command.get('unverified'):
            flagged.append(name)
    return flagged


def roster():
    """Who gets struck, who gets unmuted, who signals, and who can do none of it.

    Five lists, and the last three are the point of returning five. `silent` is
    a console that names a command its model's table does not have — a button
    that has never worked, invisible until something walks both sides.
    `signal` is a console that COULD have been struck and is deliberately not:
    see `SIGNAL_FAMILIES`. `refused` is a console that could be struck and whose
    command its model's own table marks `unverified` — see `unverified_in`.

    EVERY ENTRY CARRIES `unverified`, INCLUDING THE ONES THAT PASS. It is one
    field, resolved off the row the roll call already looked up, and it is what
    lets `/api/chime` and `--roster` show the flag rather than only act on it.
    An empty list is the answer for a verified row and is not the same as the
    key being absent.
    """
    source = console_source()
    struck, unmute, silent, signal, refused, seen = [], [], [], [], [], set()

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
            console = os.path.relpath(path, source)
            for field, handler in _handlers_in(frame, []):
                command = str(handler.get('command') or '')
                model = str(handler.get('model') or '')
                target = str(handler.get('target') or '')
                if not (command and model and target.endswith('/Write')):
                    continue
                if 'BEEP' not in command.upper():
                    continue
                # One console per instrument, and one instrument per Write
                # topic. Two consoles naming one topic is a fault in the
                # generator, not something to settle here by striking twice.
                if target in seen:
                    continue

                scpi = strikeable(model, command)
                switch = beeper_switch(model)
                family = family_of(target)
                entry = {'model': model, 'topic': target, 'console': console,
                         'field': field, 'command': command, 'family': family}
                if family in SIGNAL_FAMILIES:
                    # Held out BEFORE the strikeable/unmute split, not filtered
                    # out of it afterwards: a generator that could be beeped is
                    # exactly the case this list exists for, and one that could
                    # not still belongs here rather than in `silent`, because
                    # what it can do is emit a signal, not nothing.
                    seen.add(target)
                    entry['scpi'] = scpi or (switch[1] if switch else '')
                    entry['unverified'] = unverified_in(
                        model, command, switch[0] if switch else None)
                    entry['why'] = (f'{family} — the hour is a signal on this '
                                    f'family, not a beep')
                    signal.append(entry)
                elif scpi:
                    seen.add(target)
                    entry['scpi'] = scpi
                    if switch:
                        entry['unmute'] = switch[1]
                    entry['unverified'] = unverified_in(
                        model, command, switch[0] if switch else None)
                    (refused if entry['unverified'] else struck).append(entry)
                elif switch:
                    seen.add(target)
                    entry['scpi'] = switch[1]
                    entry['via'] = switch[0]
                    entry['unverified'] = unverified_in(model, switch[0])
                    (refused if entry['unverified'] else unmute).append(entry)
                else:
                    verb, _ = command_in(model, command)
                    entry['unverified'] = unverified_in(model, command)
                    entry['why'] = ('the command is not in this model’s table'
                                    if verb is None else
                                    f'{command} is a {verb.upper()}, and takes an argument')
                    silent.append(entry)

    # THE REASON, IN THE SAME FIELD `silent` USES IT. A reader walking the roll
    # call gets one sentence per entry saying why it is where it is, and the
    # verbs are named so the answer to "which row do I go and verify" is in the
    # roster rather than in a table somebody has to open.
    for entry in refused:
        entry['why'] = (f'{", ".join(entry["unverified"])} '
                        f'{"is" if len(entry["unverified"]) == 1 else "are"} marked '
                        f'unverified in {entry["model"]}’s own table, and this is an '
                        f'unattended automated path — see `unverified_in`')

    key = lambda e: (e['model'], e['topic'])
    # One roster, not two: `cast` walks the same tree by the same rule and
    # comes back in the same entry shape. Nothing is published to it.
    return {'struck': sorted(struck, key=key), 'unmute': sorted(unmute, key=key),
            'silent': sorted(silent, key=key), 'signal': sorted(signal, key=key),
            'refused': sorted(refused, key=key), 'cast': cast_roll(source),
            'source': os.path.relpath(source, REPOSITORY_ROOT)}
