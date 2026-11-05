# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""⏻ ALL OFF — the one button at the bottom of everything that cuts the power on the bench.

The owner (2026-11-04): "a touch panel that is like the god touch panel that is the main
power off button … at the bottom of all things … the one that says cut the power off on
the PSU frame." The shell's taskbar carries it, bottom-left, always on screen
(OS Footer/mount-taskbar); this is what it does.

EVERY UNIT, ITS OWN COMMAND. Every VISA unit the bench knows (the capture recorder's
devices and the live panels) whose model's library file has an output- or input-STATE
set (OUTP, OUTP:STAT, INP — `gui_certificate.OUTPUT_STATE`) is sent that endpoint with
OFF: each module of the 66000A frame, every supply, generator and load. A model whose
library file has no such endpoint is listed as skipped, with why — nothing is guessed.

FAST, NOT GATED. An off is the safe direction and must not wait: it is published at
once, to every unit, without the one-in-flight gate the pollers keep (the plugin runs
it on the unit's link after whatever is already in flight, and it supersedes any
pending set). One press, no confirmation.
"""

import re
import time

import os_topics

from capture_recorder import model_endpoints
from gui_certificate import OUTPUT_STATE, header_of

OFF_WORDS = ('OFF', '0')


def off_commands(endpoints):
    """[(endpoint, command)] — the model's own output/input-state sets, each with OFF."""
    out, seen = [], set()
    for name, ep in sorted(((endpoints or {}).get('set') or {}).items()):
        scpi = str(ep.get('scpi') or '').strip()
        head = header_of(scpi)
        if ';' in scpi or scpi.count('<') != 1 or not OUTPUT_STATE.search(head):
            continue
        values = [str(v).upper() for v in ((ep.get('arg') or {}).get('values') or [])]
        word = next((w for w in OFF_WORDS if w in values), 'OFF')
        command = f'{head} {word}'
        if command.upper() not in seen:
            seen.add(command.upper())
            out.append((name, command))
    return out


def write_topic(device):
    return f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{device.split('/', 1)[1]}/Write"


def units(recorder=None, panels=None):
    """Every VISA unit key the bench knows: `visa/<Family>/<Model>/<Dev…>`."""
    keys = set()
    if recorder is not None:
        with recorder.lock:
            keys |= {d for d in recorder.rigs if d.startswith('visa/') and d.count('/') >= 3}
    if panels is not None:
        prefix = f'{os_topics.PROTOCOLS_ROOT}/visa/Device/'
        with panels.lock:
            for dev in panels.devices.values():
                t = str(dev.get('write_topic') or '')
                if t.startswith(prefix) and t.endswith('/Write'):
                    keys.add('visa/' + t[len(prefix):-len('/Write')])
    return sorted(keys)


def all_off(publish, library, recorder=None, panels=None, clock=time.time, say=print):
    """Send every unit its own OFF, now. Returns {sent, skipped, ts}."""
    sent, skipped = [], []
    for device in units(recorder, panels):
        commands = off_commands(model_endpoints(library, device))
        if not commands:
            skipped.append({'device': device, 'why': "its library file has no output-state set"})
            continue
        # The first is enough: OUTP and OUTP:STAT are one switch, and a second set would
        # only supersede the first in the plugin's queue.
        name, command = commands[0]
        publish(write_topic(device), command, False)
        sent.append({'device': device, 'endpoint': name, 'command': command})
    say(f'⏻ [ALL OFF] pressed: {len(sent)} off commands to '
        f"{len({s['device'] for s in sent})} units; {len(skipped)} without an output")
    return {'ts': clock(), 'sent': sent, 'skipped': skipped}
