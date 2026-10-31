# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The bench, live — discovered devices and the device command, the discovery
sweep, the hour chime and its WAV, device groups, the poke and the machine
command.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import math
import struct

from osapi.context import OS_ROOT, device_groups, discovery_sweep, hour_chime, machine_command
from osapi.capture_points import poke_capture_point
from osapi.devices import device_command, discovered_devices
from osapi.routing import GET, POST


@GET.route('/api/devices')
def get_devices(self, path, qs):
    # What answered, joined to what will drive it. Cached on a
    # fingerprint of both trees, so asking twice costs two stat
    # walks rather than two re-reads of 2.4 MB of frames.
    return self.send_json(discovered_devices())


@GET.route('/api/discovery/sweep')
def get_sweep(self, path, qs):
    # The same state the sweep retains on SWEEP_TOPIC. Served over HTTP
    # too because a shell with no broker connection still has to be able
    # to say when the rows it is showing were last checked — a countdown
    # that stops because MQTT dropped is worse than no countdown.
    if not discovery_sweep:
        return self.send_json({'error': 'the sweep module is not available',
                               'state': 'stopped'}, 501)
    return self.send_json(discovery_sweep.status())


@GET.route('/chime.wav', '/api/chime.wav')
def get_chime_wav(self, path, qs):
    return send_chime_wav(self)


@GET.route('/api/chime')
def get_chime(self, path, qs):
    # State plus the roll call itself, because the interesting half of
    # this is WHO. A console that declares a beeper its model's table
    # cannot trigger draws a button that has never worked, and `silent`
    # is the only place that is visible; `&roster=0` drops it for a
    # panel that only wants the countdown.
    if not hour_chime:
        return self.send_json({'error': 'the chime module is not available',
                               'state': 'stopped'}, 501)
    answer = hour_chime.status()
    if (qs.get('roster') or ['1'])[0] not in ('0', '', 'false'):
        roll = hour_chime.roster()
        answer['roster'] = roll
        # The generators are the half of the roll call that is held OUT
        # of the beep, and the roll call alone does not say what would
        # reach them instead. `signal_program` is the written, unarmed
        # NRC program -- topics, instants, what it would not put back --
        # and it is served here rather than on an endpoint of its own
        # because a reader who has the roster needs it in the same
        # breath: the two answer one question. Derived from the roll
        # already computed, not a second walk.
        answer['signal'] = hour_chime.signal_program(roll)
    return self.send_json(answer)


@GET.route('/api/device/groups')
def get_device_groups(self, path, qs):
    # Derived on every read rather than cached. It is two directory
    # walks over files the sweep rewrites only when something moved,
    # and a group sheet that is one sweep stale is exactly the thing
    # this display exists to stop being.
    if not device_groups:
        return self.send_json({'error': 'the groups module is not available'}, 501)
    return self.send_json(device_groups.groups())


@POST.route('/api/poke')
def post_poke(self, path, payload):
    body, status = poke_capture_point(payload)
    return self.send_json(body, status)


@POST.route('/api/device/command')
def post_device_command(self, path, payload):
    body, status = device_command(payload)
    return self.send_json(body, status)


@POST.route('/api/machine/command')
def post_machine_command(self, path, payload):
    # Two steps — ask (a ticket and the sentence to show), then confirm —
    # and only the second, from the same sign-in, logs and publishes.
    # See machine_command.py for who may, and as which broker user.
    if not machine_command:
        return self.send_json({'error': 'the machine command module is not available'}, 501)
    body, status = machine_command.handle(payload, OS_ROOT)
    return self.send_json(body, status)


@POST.route('/api/discovery/sweep')
def post_sweep(self, path, payload):
    # Ask for one now. The loop is already running; this only wakes it,
    # so pressing it twice coalesces into one sweep rather than queueing
    # a second pass over the same bench.
    if not discovery_sweep:
        return self.send_json({'error': 'the sweep module is not available'}, 501)
    return self.send_json(discovery_sweep.request('request'))


@POST.route('/api/chime')
def post_chime(self, path, payload):
    # Struck HERE rather than by waking the loop, because a test chime
    # is asked for by somebody standing at the bench listening for it:
    # the answer has to be what the instruments actually took, not a
    # promise that a thread will get to it. `hour` strikes a named hour
    # so twelve can be heard without waiting until noon.
    if not hour_chime:
        return self.send_json({'error': 'the chime module is not available'}, 501)
    hour = payload.get('hour')
    try:
        hour = None if hour is None else int(hour) % 24
    except (TypeError, ValueError):
        return self.send_json({'error': f'hour is not a number: {hour!r}'}, 400)
    state, roll = hour_chime.chime('request', hour=hour)
    state['roster'] = roll
    return self.send_json(state)


@POST.route('/api/device/group/command')
def post_device_group_command(self, path, payload):
    # Whitelisted twice over inside device_groups.command: the group has
    # to exist, and the command has to be one EVERY member can take. A
    # fan-out half a gang rejects leaves the bench in a state nobody
    # asked for and no screen can show.
    if not device_groups:
        return self.send_json({'error': 'the groups module is not available'}, 501)
    body, status = device_groups.command(payload)
    return self.send_json(body, status)


def send_chime_wav(self):
    sample_rate = 44100
    duration = 1.0
    freq = 880.0
    num_samples = int(sample_rate * duration)
    raw_pcm = bytearray()
    for i in range(num_samples):
        t = i / sample_rate
        env = math.exp(-3.0 * t)
        val = int(32767 * 0.5 * env * math.sin(2.0 * math.pi * freq * t))
        raw_pcm.extend(struct.pack('<h', max(-32768, min(32767, val))))

    header = bytearray()
    header.extend(b'RIFF')
    header.extend(struct.pack('<I', 36 + len(raw_pcm)))
    header.extend(b'WAVEfmt ')
    header.extend(struct.pack('<I', 16))
    header.extend(struct.pack('<H', 1))
    header.extend(struct.pack('<H', 1))
    header.extend(struct.pack('<I', sample_rate))
    header.extend(struct.pack('<I', sample_rate * 2))
    header.extend(struct.pack('<H', 2))
    header.extend(struct.pack('<H', 16))
    header.extend(b'data')
    header.extend(struct.pack('<I', len(raw_pcm)))
    body = bytes(header + raw_pcm)

    total_len = len(body)
    range_header = self.headers.get('Range')
    start, end = 0, total_len - 1
    status_code = 200
    if range_header and range_header.startswith('bytes='):
        try:
            r_spec = range_header.split('=', 1)[1].split('-')
            start = int(r_spec[0]) if r_spec[0] else 0
            end = int(r_spec[1]) if r_spec[1] else total_len - 1
            status_code = 206
        except ValueError:
            pass
    start = max(0, min(start, total_len - 1))
    end = max(start, min(end, total_len - 1))
    chunk = body[start:end+1]
    self.send_response(status_code)
    self.send_header('Content-Type', 'audio/wav')
    self.send_header('Accept-Ranges', 'bytes')
    self.send_header('Content-Length', str(len(chunk)))
    if status_code == 206:
        self.send_header('Content-Range', f'bytes {start}-{end}/{total_len}')
    self.send_header('Access-Control-Allow-Origin', '*')
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(chunk)
