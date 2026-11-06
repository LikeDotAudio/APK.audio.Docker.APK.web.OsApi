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

FIRST IN LINE, BEHIND THE ONE GATE (ROAD-3553). An off is the safe direction and must
not wait in a queue: every unit's OFF is published at once, as a request to the
recorder agent's relay (capture_store.write_to), which sends it the moment the one
exchange already in flight on that unit ends — ahead of every poller's next round —
so it never lands as a second exchange on a unit (the GPIB golden rule: a second
command behind one in flight overflowed a 34401A's buffer). With the agent not
running nothing else is talking to the bench, and the OFF goes straight to the unit's
`…/Write`. One press, no confirmation.
"""

import re
import time

import os_topics

from capture_store import model_endpoints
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


ALL_OFF_TTL_S = 60.0       # past the longest asker timeout (30 s): an OFF still waiting this long is dropped


def all_off(publish, library, recorder=None, panels=None, clock=time.time, say=print, write_to=None):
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
        if write_to is None:
            import capture_store
            write_to = capture_store.write_to
        topic, payload = write_to(device, command, 'all-off', ALL_OFF_TTL_S)
        publish(topic, payload, False)
        sent.append({'device': device, 'endpoint': name, 'command': command})
    say(f'⏻ [ALL OFF] pressed: {len(sent)} off commands to '
        f"{len({s['device'] for s in sent})} units; {len(skipped)} without an output")
    return {'ts': clock(), 'sent': sent, 'skipped': skipped}
