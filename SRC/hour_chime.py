#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🔔 The hour, struck out loud on every instrument that can be told to beep.

A bench full of instruments is silent about being alive. The Discovered table
says a box answered a ping; the sweep says when it last did. Neither is audible,
and neither reaches somebody with their hands in a rack and their back to the
screen. This strikes the hour on the hardware itself: at HH:00:00 every
instrument whose console declares a momentary beeper beeps the hour, ship's-bell
fashion — two at two, eleven at eleven — and the whole bench does it at once.

WHAT IT MAY REACH IS NOT THIS FILE'S TO DECIDE. The roster is derived, every
time, from two things that already exist:

    the console   a `komand_handler` on a generated Device Consoles frame. Same
                  rule as `server.device_command`: a command may only go where a
                  console already points, so an instrument that stops being
                  discovered stops being struck, with nothing to edit here.
    the table     the model's own `<model>.komand` vocabulary. A handler names a
                  command; the table says what SCPI that is and whether it takes
                  an argument. A DO with no placeholder and BEEP in its SCPI is
                  strikeable. Nothing else is.

So there is no list of models in this file and there must not be one. A model
that gains a `Do_System_Beeper` joins the roll call the moment its table does.

THE CHIME BYPASSES THE KOMAND AGENT, ON PURPOSE. Pressing the console's BEEP
button publishes on a GUI topic, and the agent translates it using a
`komand_handler` it learned from a RETAINED `/config` publish — which only a
browser that has opened that console ever makes. An hourly chime must work on a
headless server that no one has ever pointed a browser at, so this resolves the
SCPI itself and publishes it on the instrument's own `…/Write` topic: the exact
topic, payload (bare SCPI) and QoS the agent's `dispatch` would have used.

UNMUTING IS A STATE CHANGE AND IT PERSISTS. `SYSTem:BEEPer` produces no sound on
an instrument whose beeper is switched off, so the strike is preceded by the
beeper-state SET where the model has one. That silently overrides an operator
who deliberately muted a box. It is on because a chime nobody can hear is not a
chime; `APKOS_CHIME_UNMUTE=0` turns it off and leaves the muted ones silent.

A GENERATOR IS NOT BEEPED, AND THAT IS A FOURTH LIST. Every other instrument on
this bench announces itself with a piezo tick and nothing else; a generator is
the one box here that can put a real edge on a real BNC, and beeping it wastes
the only instrument that could have marked the hour properly. So the roll call
discriminates on the FAMILY the Write topic already carries — `SIGNAL_FAMILIES`
— and a generator console goes into `signal` instead of `struck`. Nothing is
published to that list. `nrc_program()` says exactly what WOULD be, and the
decision that would arm it has not been taken: see PLAN-523.01.

That is a list of FAMILIES, not of models, and the distinction is the one the
paragraph above turns on. A family is read off the topic the console already
declares; a model list would be the hard-coded roll call this file exists
without. A new generator model joins `signal` the moment it is discovered.

A CAST DEVICE HAS NO `komand_handler`, AND IT IS COUNTED ANYWAY. The two inputs
named above are how an INSTRUMENT joins the roll call, and they are right for
instruments — they are also why the loudest boxes on this network were
structurally invisible to it. A cast console's buttons publish straight onto
`…/System/Protocols/chromecast/Device/<Family>/<Device>/Control/<Verb>`, which
the Cast crate serves and the komand agent never sees, so `_handlers_in` walked
past all thirteen cast consoles — ten devices, deduped on the Write topic the
way the beep roster dedupes: not counted `silent`, not counted at all. `cast_roll`
is a SECOND derivation off the same console tree, and it is its own list rather
than a fold into `unmute` for one reason that was measured rather than argued:
`chime()` PUBLISHES to `unmute`. A cast device in that list would put a Mute or
a Volume payload onto loudspeakers in somebody's house at the top of every hour,
which is not a roll call, it is a state change nobody asked for. NOTHING IS
PUBLISHED TO `cast`. What would actually ring one is `cmd/chime` on the other
Cast crate, and that is blocked upstream: PLAN-521.01, PLAN-658.01.

Best effort throughout, and never fatal: a broker that is down loses an hour's
chime, not the server.
"""

import json
import os
import threading
import time
from datetime import datetime, timedelta

import bus
import os_topics
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

# THE ROLL CALL and its two inputs (the consoles, the vocabularies) live in hour_roster.py;
# every name stays readable off hour_chime, as it was.
from hour_roster import (  # noqa: E402,F401
    CAST_TYPE, CONSOLE_WITNESS, KOMAND_VERBS, OS_ROOT, PLACEHOLDER, PORTAL_ROOT, REPOSITORY_ROOT,
    SIGNAL_FAMILIES, _handlers_in, _vocabularies, beeper_switch, cast_roll, command_in,
    console_source, family_of, komand_library, roster, strikeable, unverified_in, vocabulary)

BROKER_HOST = bus.BROKER_HOST
BROKER_PORT = bus.BROKER_PORT

STATE_TOPIC = os_topics.HOUR_CHIME_STATE
STRUCK_TOPIC = os_topics.HOUR_CHIME_STRUCK
# The komand agent's own activity log. The chime writes into it under its own
# `source` so an operator watching one stream sees the hour go by beside the
# presses, rather than having to know there is a second place to look.
ACTIVITY_TOPIC = os_topics.KOMAND_ACTIVITY

# Between strikes. Long enough that eleven of them are countable by ear and
# short enough that the last one is still inside the minute it belongs to: the
# 34401A's beeper is a ~50ms tick, so anything under ~250ms runs together.
SPACING_S = int(os.environ.get('APKOS_CHIME_SPACING_MS', '400')) / 1000.0

# Turn the beeper on before striking it. See the header.
UNMUTE = os.environ.get('APKOS_CHIME_UNMUTE', '1') not in ('0', 'no', 'false')

# Hours the bench keeps quiet, as `START-END` on a 24-hour clock and wrapping
# over midnight: `22-7` silences 22:00 through 07:00 inclusive of the start and
# exclusive of the end. Empty means every hour, which is what was asked for.
QUIET_HOURS = os.environ.get('APKOS_CHIME_QUIET', '').strip()


# --------------------------------------------------------------------------
# The signal a generator would mark the hour with, and why nothing sends it
# --------------------------------------------------------------------------
#
# THIS IS A SPECIFICATION, NOT A SCHEDULE. `nrc_program` builds the exact list
# of instants and SCPI a generator would need to put the National Research
# Council time signal on its SYNC BNC, and NOTHING IN THIS FILE PUBLISHES IT.
# `chime()` does not call it; there is no environment variable that arms it.
# `--signal` prints it and `check_hour_chime.py` holds it to its shape, so the
# thing an operator has to decide is a diff they can read rather than a
# paragraph they have to imagine.
#
# WHAT IS UNDECIDED IS THE LEVEL, AND IT IS NOT THIS FILE'S TO TAKE. A
# generator's OUT is wired to something — the capture points draw
# `Generator/<serial>/OUT` as a signal output on every one of the three — so
# putting 800 Hz onto a bench hourly at an amplitude nobody chose is a way to
# corrupt somebody's measurement. The program below therefore contains NO
# `OUTPut ON`, NO `VOLTage`, and NO `APPLy`, and the gate asserts that rather
# than trusting it. PLAN-523.01 carries the question.
#
# THE PIP IS A MARK AND NOT A REFERENCE. `sound-nrc-signal.js` schedules the
# browser's copy of this signal sample-accurately against the audio clock and
# spends a paragraph on why the CBC retired the broadcast in 2023: the path had
# become slower than the thing it was measuring. This path is worse. A `*TRG`
# crosses MQTT, then the komand agent, then VISA, then GPIB, and arrives with
# tens of milliseconds of jitter and no bound on it. Whatever draws this must
# say so; an electrical pip fired down here announces the hour, it does not
# discipline anything to it.

# The signal as broadcast. These four numbers are `sound-nrc-signal.js`'s and
# that file is canonical for them — `check_hour_chime.py` reads them back out
# of it and fails if the two drift, so the browser and the bench cannot end up
# emitting two different signals under one name.
NRC_TONE_HZ = 800
NRC_PIP_MS = 300
NRC_DASH_MS = 1000
NRC_PIP_COUNT = 10
NRC_SILENCE_S = 10

# How far ahead of the top the generators are set up. The first pip is at
# T−(silence + pip count), so the preamble has to land before that with room
# for the round trip described above.
NRC_ARM_LEAD_S = 30
# And when the count is changed from a pip's to the dash's. Inside the silence
# on purpose: the ten seconds of dead air is the one window in the signal where
# an instrument can be re-armed without a write landing on top of a mark.
NRC_REARM_AT_S = -5
# After the dash has finished sounding, plus a margin for the same jitter.
NRC_RESTORE_AT_S = 2


def nrc_cycles(milliseconds):
    """Whole cycles of the tone in this many milliseconds, or None.

    `BURSt:NCYCles` counts CYCLES, not time, so a mark's length is only
    expressible if it is a whole number of them. At the broadcast numbers both
    are: 300 ms of 800 Hz is 240 cycles and the 1000 ms dash is 800. A tone or
    a length that does not divide has no burst that means it, and saying None
    is better than rounding a mark somebody is going to measure.
    """
    exact = NRC_TONE_HZ * milliseconds / 1000.0
    return int(exact) if abs(exact - round(exact)) < 1e-9 and exact >= 1 else None


def nrc_geometry():
    """The signal as a list of instants, in seconds relative to the top.

    Ten pips one second apart ending one second before the silence begins, then
    the silence, then the dash whose FIRST INSTANT is the hour — the same shape
    and the same arithmetic as `OS.nrcPlan`, so the two are recognisably one
    signal rather than two things that happen to use 800 Hz.
    """
    last_pip = -(NRC_SILENCE_S + 1)
    events = [{'kind': 'pip', 'at': float(last_pip - k), 'ms': NRC_PIP_MS}
              for k in range(NRC_PIP_COUNT - 1, -1, -1)]
    events.append({'kind': 'dash', 'at': 0.0, 'ms': NRC_DASH_MS})
    return events


def nrc_program(entry):
    """What one generator would be sent, instant by instant, to mark the hour.

    Returns the whole program for one console: an arming preamble, a `*TRG` per
    mark, the re-arm inside the silence, and what can be put back afterwards.

    THE RESTORE IS INCOMPLETE AND THE PROGRAM SAYS SO. Five settings are
    overwritten by the preamble and only two of them have a value that can be
    restored without asking the instrument what it was. Asking is a round trip
    this path cannot make safely: a device has exactly ONE `/Read` topic whose
    payload every query overwrites — the VISA heartbeat's `*IDN?` lands on top
    of a reply — so a read-modify-write inside a thirty-second window races a
    poller nothing here controls. `unrestored` is that hole, named rather than
    hidden, and it is the second reason PLAN-523.01 is not closed.
    """
    model = entry.get('model', '')
    pip_cycles = nrc_cycles(NRC_PIP_MS)
    dash_cycles = nrc_cycles(NRC_DASH_MS)

    steps = []

    def step(at, kind, scpi, note=''):
        steps.append({'at': round(float(at), 3), 'kind': kind,
                      'scpi': scpi, 'note': note})

    arm = -float(NRC_ARM_LEAD_S)
    step(arm, 'arm', f'FUNCtion SIN', 'the broadcast tone is a sine')
    step(arm, 'arm', f'FREQuency {NRC_TONE_HZ}', 'both marks are this tone')
    step(arm, 'arm', 'TRIG:SOUR BUS', 'so *TRG is what starts a mark')
    step(arm, 'arm', 'BURS:MODE TRIG', 'one burst per trigger, not gated')
    if pip_cycles:
        step(arm, 'arm', f'BURS:NCYC {pip_cycles}',
             f'{NRC_PIP_MS} ms of {NRC_TONE_HZ} Hz')
    step(arm, 'arm', 'BURSt:STATe ON', 'burst is what makes a mark a mark')
    step(arm, 'arm', 'OUTPut:SYNC ON', 'the SYNC BNC, and only it')

    for event in nrc_geometry():
        if event['kind'] == 'dash' and dash_cycles and pip_cycles != dash_cycles:
            step(NRC_REARM_AT_S, 'rearm', f'BURS:NCYC {dash_cycles}',
                 f'{NRC_DASH_MS} ms dash, set inside the silence')
        step(event['at'], event['kind'], '*TRG',
             'the first instant of the dash is the hour'
             if event['kind'] == 'dash' else '')

    step(NRC_RESTORE_AT_S, 'restore', 'BURSt:STATe OFF', 'out of burst mode')
    step(NRC_RESTORE_AT_S, 'restore', 'TRIG:SOUR IMM', 'back to free-running')

    steps.sort(key=lambda s: (s['at'], 0 if s['kind'] == 'arm' else
                              1 if s['kind'] == 'rearm' else
                              3 if s['kind'] == 'restore' else 2))

    # Every command the program uses, checked against this model's own table,
    # for the same reason `strikeable` does it: a verb this model cannot
    # resolve is not a signal, it is a syntax error with an ERROR lamp on it.
    unverified, missing = [], []
    for name in ('Set_Function_Shape', 'Set_Frequency', 'Set_Trigger_Source',
                 'Set_Burst_Mode', 'Set_Burst_Ncycles', 'Set_Burst_State',
                 'Sync_ON', 'Trigger_Immediate'):
        verb, command = command_in(model, name)
        if command is None:
            missing.append(name)
        elif command.get('unverified'):
            unverified.append(name)

    return {
        'model': model, 'topic': entry.get('topic', ''),
        'console': entry.get('console', ''), 'family': entry.get('family', ''),
        'tone_hz': NRC_TONE_HZ, 'pip_ms': NRC_PIP_MS, 'dash_ms': NRC_DASH_MS,
        'pips': NRC_PIP_COUNT, 'silence_s': NRC_SILENCE_S,
        'pip_cycles': pip_cycles, 'dash_cycles': dash_cycles,
        'steps': steps,
        'restores': ['BURSt:STATe', 'TRIG:SOUR'],
        'unrestored': ['OUTPut:SYNC', 'FUNCtion', 'FREQuency',
                       'BURS:MODE', 'BURS:NCYC'],
        'unverified': unverified, 'missing': missing,
        'armed': False,
        'blocked': ('the level is undecided: SYNC BNC only or the main output '
                    'too, at what amplitude, into what load — PLAN-523.01'),
        'jitter': ('MQTT to the komand agent to VISA to GPIB. A mark of the '
                   'hour, not a time reference.'),
    }


def signal_program(roll=None):
    """`nrc_program` for every generator in the roll call. Publishes nothing."""
    roll = roll if roll is not None else roster()
    return {'signal': [nrc_program(entry) for entry in roll.get('signal') or []],
            'armed': False, 'geometry': nrc_geometry(),
            'source': roll.get('source', '')}


# --------------------------------------------------------------------------
# The clock
# --------------------------------------------------------------------------

def strikes_for(hour):
    """How many times the hour is struck. Twelve-hour, and midnight is twelve."""
    return hour % 12 or 12


def is_quiet(hour):
    """Is this hour inside the configured quiet window?"""
    if not QUIET_HOURS:
        return False
    try:
        start, end = (int(part) for part in QUIET_HOURS.split('-', 1))
    except ValueError:
        return False
    if start == end:
        return False
    # Wrapping is the normal case: a quiet window that does not cross midnight
    # is the exception, not the rule, for a room people sleep near.
    return start <= hour < end if start < end else (hour >= start or hour < end)


def next_hour_at(now=None):
    """The unix time of the next top of the hour, on the LOCAL clock.

    Local, not UTC: the point is that the number of beeps matches the clock on
    the wall, and an interval-based timer drifts off the hour it is named after.
    Computed from the calendar each time so a DST change is a shorter or longer
    wait rather than a chime an hour out for six months.
    """
    when = datetime.fromtimestamp(now or time.time())
    top = when.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return top.timestamp()


# --------------------------------------------------------------------------
# State, and saying so on the bus
# --------------------------------------------------------------------------

STATE_LOCK = threading.Lock()
STATE = {
    'state': 'idle',
    'enabled': True,
    'strikes': 0,             # how many beeps the last chime sent
    'struck': 0,              # instruments that took them
    'unmuted': 0,             # instruments whose beeper was switched on
    'silent': 0,              # consoles declaring a beeper nothing can trigger
    'signal': 0,              # generators held out of the beep roster entirely
    'refused': 0,             # instruments whose own table marks the command unverified
    'cast': 0,                # cast devices seen, and rung by nothing here
    'failed': 0,
    'hour': None,
    'at': None,
    'next_at': None,
    'trigger': '',
    'note': '',
    'spacing_ms': int(SPACING_S * 1000),
    'quiet_hours': QUIET_HOURS,
    'unmute': UNMUTE,
    # An IDENTITY, not a path: the module's served name, kept stable across a
    # container move so the log does not split one writer into two. The rule
    # is stated once, in server.py's path note. PLAN-960.01.
    'by': 'APK:OS/hour_chime.py',
}

_wake = threading.Event()
_next_trigger = ['boot']
_broker_muted_until = [0.0]
BROKER_MUTE_S = 30


def status():
    """A copy of the chime state, for the HTTP endpoint and the panel."""
    with STATE_LOCK:
        state = dict(STATE)
    state['now'] = int(time.time())
    if state.get('next_at'):
        state['seconds_to_next'] = max(0, int(state['next_at'] - state['now']))
        state['next_strikes'] = strikes_for(
            datetime.fromtimestamp(state['next_at']).hour)
    return state


def _set(**fields):
    with STATE_LOCK:
        STATE.update(fields)


def request(trigger='request'):
    """Chime now. Returns the state as it stands when the request is queued."""
    _next_trigger[0] = trigger
    _wake.set()
    return status()


def _connect(name):
    """One broker session for a whole chime, or None.

    One rather than the one-shot publisher the sweep uses: the strikes are
    spaced, so a one-shot would open and close a connection per beep per
    instrument -- 132 of them at eleven o'clock -- to move one short string.
    """
    if time.time() < _broker_muted_until[0]:
        return None
    if not bus.available():
        _broker_muted_until[0] = time.time() + BROKER_MUTE_S
        _set(note='paho-mqtt is not installed, so nothing can be struck')
        return None
    try:
        client = bus.client(f'apkos-hour-chime-{os.getpid()}')
        client.connect(BROKER_HOST, BROKER_PORT, keepalive=30)
        client.loop_start()
        return client
    except Exception as err:                      # noqa: BLE001 — any broker fault
        _broker_muted_until[0] = time.time() + BROKER_MUTE_S
        report.log('warn', f'⚠️  [CHIME] broker did not take the hour: {err} '
              f'— muted for {BROKER_MUTE_S}s')
        _set(note=f'broker did not take the hour: {err}')
        return None


def _narrate(client, level, message):
    """Into the komand agent's own activity log, under this module's name."""
    if client is None:
        return
    try:
        client.publish(ACTIVITY_TOPIC, json.dumps({
            'servername': os.environ.get('SERVER_NAME', 'APK-Shop'),
            'root': os.environ.get('TOPIC_ROOT', os_topics.SYSTEM),
            'topic': ACTIVITY_TOPIC, 'level': level, 'message': message,
            'source': 'hour-chime', 'ts': time.time(),
        }), qos=0, retain=False)
    except Exception:                             # noqa: BLE001 — narration is never the point
        pass


def _publish_state(client=None):
    body = json.dumps(status())
    if client is not None:
        try:
            client.publish(STATE_TOPIC, body, qos=0, retain=True)
            return
        except Exception:                         # noqa: BLE001
            pass
    if time.time() < _broker_muted_until[0]:
        return
    try:
        bus.publish_one(STATE_TOPIC, body, retain=True, client_id='apkos-chime')
    except Exception:                             # noqa: BLE001 — a chime that rang still rang
        _broker_muted_until[0] = time.time() + BROKER_MUTE_S


# --------------------------------------------------------------------------
# Striking it
# --------------------------------------------------------------------------

def chime(trigger='cadence', hour=None, dry_run=False):
    """Strike the hour on every instrument that can take it.

    Round by round rather than instrument by instrument: every box gets its
    first beep, then every box gets its second. A bench that strikes together
    is one sound with the hour in it; a bench that strikes in series is
    fourteen instruments beeping at each other for five seconds.
    """
    now = time.time()
    hour = datetime.fromtimestamp(now).hour if hour is None else hour
    roll = roster()
    strikes = strikes_for(hour)
    quiet = is_quiet(hour) and trigger == 'cadence'

    _set(state='striking', trigger=trigger, hour=hour, at=int(now),
         strikes=0 if quiet else strikes, struck=0, unmuted=0, failed=0,
         silent=len(roll['silent']), signal=len(roll['signal']),
         refused=len(roll['refused']), cast=len(roll['cast']),
         note='quiet hours' if quiet else '')

    if quiet or dry_run or not roll['struck'] and not roll['unmute']:
        # A REFUSAL IS NOT THE SAME SILENCE AS AN EMPTY BENCH, and the note has
        # to tell them apart: `no console declares a beeper` sends somebody to
        # look at the consoles, when what is actually wanted is somebody to
        # verify a row. PLAN-760.01.
        if roll['refused'] and not roll['struck'] and not roll['unmute']:
            quiet_note = (f'refused: every beeper on this bench is behind an '
                          f'unverified command — {len(roll["refused"])} instrument(s), '
                          f'{", ".join(sorted({e["model"] for e in roll["refused"]}))}')
        else:
            quiet_note = ('dry run' if dry_run else
                          'no discovered console declares a beeper')
        _set(state='idle', next_at=int(next_hour_at(now)),
             note=(STATE['note'] or quiet_note))
        _publish_state()
        return status(), roll

    client = _connect('chime')
    if client is None:
        _set(state='idle', next_at=int(next_hour_at(now)))
        return status(), roll

    sent = failed = unmuted = 0
    try:
        # Unmute first and everywhere, including the strikers: `SYSTem:BEEPer`
        # is silent on a box whose beeper is switched off, and an hour that
        # cannot be heard on half the bench is worse than one that is not rung.
        if UNMUTE:
            for entry in roll['unmute'] + [striker for striker in roll['struck'] if striker.get('unmute')]:
                scpi = entry.get('unmute') or entry['scpi']
                try:
                    client.publish(entry['topic'], scpi, qos=0, retain=False)
                    unmuted += 1
                except Exception:                 # noqa: BLE001
                    failed += 1
            time.sleep(SPACING_S)

        for round_number in range(strikes):
            if round_number:
                time.sleep(SPACING_S)
            for entry in roll['struck']:
                try:
                    client.publish(entry['topic'], entry['scpi'], qos=0, retain=False)
                    sent += 1
                except Exception:                 # noqa: BLE001 — one instrument, not the hour
                    failed += 1

        refused_note = (f', {len(roll["refused"])} refused as unverified'
                        if roll['refused'] else '')
        _narrate(client, 'ok', f'🔔 {strikes} on {len(roll["struck"])} instruments '
                               f'— the hour is {hour:02d}:00{refused_note}')
        _set(state='idle', struck=len(roll['struck']), unmuted=unmuted, failed=failed,
             at=int(now), next_at=int(next_hour_at(now)),
             note=f'{sent} beeps sent')
        try:
            client.publish(STRUCK_TOPIC, json.dumps({
                'hour': hour, 'strikes': strikes, 'at': int(now),
                'instruments': [{'model': e['model'], 'topic': e['topic']}
                                for e in roll['struck']],
                'trigger': trigger,
            }), qos=0, retain=False)
        except Exception:                         # noqa: BLE001
            pass
        _publish_state(client)
    finally:
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:                         # noqa: BLE001
            pass
    return status(), roll


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------

def _loop():
    _set(next_at=int(next_hour_at()))
    _publish_state()
    while True:
        deadline = status().get('next_at') or next_hour_at()
        trigger = 'cadence'
        while time.time() < deadline:
            # Woken in slices rather than one long sleep so a request lands
            # promptly and `seconds_to_next` on the bus stays a countdown
            # rather than a number published once an hour ago.
            if _wake.wait(timeout=min(30, max(1, deadline - time.time()))):
                _wake.clear()
                trigger = _next_trigger[0]
                _next_trigger[0] = 'request'
                break
        try:
            chime(trigger)
        except Exception as exc:                  # noqa: BLE001 — an hour never kills the loop
            report.log('warn', f'⚠️  [CHIME] {type(exc).__name__}: {exc}')
            _set(state='idle', note=f'{type(exc).__name__}: {exc}',
                 next_at=int(next_hour_at()))
        # A requested chime must not consume the hour it was rung inside of.
        if trigger != 'cadence':
            _set(next_at=int(next_hour_at()))


_started = [False]


def start():
    """Start the chime on its own daemon thread. Idempotent."""
    if _started[0]:
        return status()
    _started[0] = True
    _set(next_at=int(next_hour_at()))
    threading.Thread(target=_loop, name='hour-chime', daemon=True).start()
    return status()


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='🔔 the hour, struck on the bench')
    parser.add_argument('--signal', action='store_true',
                        help='Print the NRC program the generators WOULD take, '
                             'and exit. Nothing is published: see PLAN-523.01')
    parser.add_argument('--roster', action='store_true',
                        help='List who would be struck and who cannot be, and exit')
    parser.add_argument('--now', action='store_true', help='Strike the hour now')
    parser.add_argument('--hour', type=int, default=None,
                        help='Strike this hour instead of the one it is')
    arguments = parser.parse_args()

    roll = roster()
    if arguments.signal:
        program = signal_program(roll)
        print(f'📡 the NRC time signal, as {len(program["signal"])} generator(s) '
              f'would take it — NOTHING IS PUBLISHED BY THIS COMMAND')
        for one in program['signal']:
            print(f'\n   {one["model"]}  {one["topic"]}')
            print(f'      {one["pips"]} pips of {one["pip_ms"]}ms '
                  f'({one["pip_cycles"]} cycles at {one["tone_hz"]} Hz), '
                  f'{one["silence_s"]}s of silence, a {one["dash_ms"]}ms dash '
                  f'({one["dash_cycles"]} cycles) starting ON the hour')
            for entry in one['steps']:
                mark = f'T{entry["at"]:+07.3f}'
                print(f'      {mark}  {entry["kind"]:7} {entry["scpi"]:24} '
                      f'{entry["note"]}')
            print(f'      restores   {", ".join(one["restores"])}')
            print(f'      UNRESTORED {", ".join(one["unrestored"])} '
                  f'— this path cannot read them back')
            if one['unverified']:
                print(f'      UNVERIFIED {", ".join(one["unverified"])} '
                      f'— never confirmed against this model')
            if one['missing']:
                print(f'      MISSING    {", ".join(one["missing"])} '
                      f'— not in this model’s table at all')
            print(f'      BLOCKED    {one["blocked"]}')
            print(f'      jitter     {one["jitter"]}')
        raise SystemExit(0)
    if arguments.roster or not arguments.now:
        print(f'🔔 the hour, from {roll["source"]}')
        print(f'   {strikes_for(datetime.now().hour)} strikes at the top of '
              f'{datetime.fromtimestamp(next_hour_at()).strftime("%H:%M")}')
        for label, entries in (('STRUCK', roll['struck']), ('UNMUTED', roll['unmute']),
                               ('REFUSED', roll['refused']),
                               ('SILENT', roll['silent']),
                               ('SIGNAL', roll['signal']),
                               ('CAST', roll['cast'])):
            print(f'\n   {label} — {len(entries)}')
            for entry in entries:
                tail = entry.get('why') or entry['scpi']
                # Only the cast entries carry an address, and it is the thing
                # that says WHICH loudspeaker in the building this row is.
                where = f'{entry["address"]:15} ' if entry.get('address') else ''
                print(f'      {entry["model"]:17} {entry["topic"]:62} {where}{tail}')
    if arguments.now:
        state, _ = chime('cli', hour=arguments.hour)
        print(json.dumps(state, indent=2))
