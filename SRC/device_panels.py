#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📇 Device consoles, as the devices present them — mirrored off the bus.

Every discovered device's control surface is published RETAINED by the
orchestrator on the thick node (instruments/present.rs) at

    APK.audio/System/Gui/Panels/<key>
    { "key", "folder", "device": {…},
      "placements": [ { "at": "Device_Consoles", "frames": [ {"path", "content"}, … ] },
                      { "at": "Instruments/4_DMM", "frames": [ … ] } ] }

and emptied when the device goes. The console tree used to be committed to the
thin client instead, and three readers in this process walk it as files: the
hour chime's roll call, the device groups, and `device_command`'s rule that a
command may only go where a console already points. They still walk files —
this module writes the Device_Consoles placement of every live panel into a
directory of its own and hands that directory out as the console tree. A
device that leaves the bus leaves the directory, so a console that is not
presented is not a console anybody here can command.

The shell does NOT read this directory: it grafts the same retained panels
itself (OS/Apps/Frames/bus-panels), so the Device Consoles display has no
`source` and its walk is empty on purpose.
"""

import json
import os
import shutil
import tempfile
import threading

import bus
import os_topics
import report  # noqa: E402 — say it on the bus too (ROAD-3695)

BROKER_HOST = bus.BROKER_HOST
BROKER_PORT = bus.BROKER_PORT

PANELS_ROOT = os_topics.PANELS_ROOT
CONSOLE_PLACEMENT = 'Device_Consoles'


def _safe(segment):
    """One path segment, never a way out of the mirror."""
    segment = str(segment or '').replace('\\', '/')
    return '' if segment in ('', '.', '..') or '/' in segment else segment


class DevicePanels:
    """The Device_Consoles placement of every retained panel, as a folder tree."""

    def __init__(self, directory=None, host=BROKER_HOST, port=BROKER_PORT):
        self.directory = directory or os.environ.get('APKOS_DEVICE_PANELS_DIR') or os.path.join(
            tempfile.gettempdir(), f'apk-device-panels-{os.getpid()}')
        self.host, self.port = host, port
        self.lock = threading.Lock()
        self.folders = {}           # key -> console folder name written for it
        self.devices = {}           # key -> the panel's `device` block (type, model, resource, write_topic, serial)
        self.places = {}            # key -> every placement's `at` (Device_Consoles, Instruments/4_DMM, …)
        self.client = None
        self.error = None
        os.makedirs(self.directory, exist_ok=True)

    def start(self):
        """Connect and subscribe, once. Never raises; the reason is kept."""
        if self.client is not None or not bus.available():
            if not bus.available():
                self.error = bus.MISSING
            return
        try:
            client = bus.client(f'apk-os-api-panels-{os.getpid()}')
            client.on_connect = lambda c, *_a: c.subscribe(f'{PANELS_ROOT}/+', 1)
            client.on_message = lambda _c, _u, m: self.feed(m.topic, m.payload)
            client.reconnect_delay_set(min_delay=1, max_delay=30)
            client.connect_async(self.host, self.port, keepalive=30)
            client.loop_start()
            self.client = client
        except Exception as exc:                     # noqa: BLE001 — reported, never fatal
            self.error = f'{type(exc).__name__}: {exc}'
            report.log('warn', f'⚠️  [PANELS] cannot reach the broker at {self.host}:{self.port}: {self.error}')

    def consoles(self):
        """The console tree to walk. Starts the feed on first use."""
        self.start()
        return self.directory

    def feed(self, topic, payload):
        """One bus message in. Public so the tests can drive it without a broker."""
        if not topic.startswith(PANELS_ROOT + '/'):
            return
        key = _safe(topic[len(PANELS_ROOT) + 1:])
        if not key:
            return
        try:
            doc = json.loads(payload) if payload else None
        except ValueError:
            return
        with self.lock:
            old = self.folders.pop(key, None)
            self.devices.pop(key, None)
            self.places.pop(key, None)
            if old:
                shutil.rmtree(os.path.join(self.directory, old), ignore_errors=True)
            if not isinstance(doc, dict):
                return                                # emptied: the device left
            folder = _safe(doc.get('folder') or key)
            frames = next((p.get('frames') or [] for p in doc.get('placements') or []
                           if isinstance(p, dict) and p.get('at') == CONSOLE_PLACEMENT), None)
            if not folder or frames is None:
                return
            base = os.path.join(self.directory, folder)
            for frame in frames:
                parts = [_safe(p) for p in str(frame.get('path') or '').split('/') if p]
                if not parts or not all(parts):
                    continue
                path = os.path.join(base, *parts)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as fh:
                    json.dump(frame.get('content'), fh, indent=2)
            self.folders[key] = folder
            if isinstance(doc.get('device'), dict):
                self.devices[key] = dict(doc['device'])
                self.places[key] = [str(p.get('at') or '') for p in doc.get('placements') or []
                                    if isinstance(p, dict)]

    def boxes(self):
        """{key: device block} of every live panel placed under Instruments — the
        boxes on the bench, the same rule as the shell's Touch Points (a DNS-SD
        record has a console, not an Instruments panel). For Intake."""
        self.start()
        with self.lock:
            return {key: dict(device) for key, device in self.devices.items()
                    if any(at.split('/')[0] == 'Instruments' for at in self.places.get(key, []))}

    def console(self, key):
        """(device block, [(frame path, content)]) of one live panel, or None. For gui_certificate."""
        with self.lock:
            folder, device = self.folders.get(key), self.devices.get(key)
        if not folder or device is None:
            return None
        base = os.path.join(self.directory, folder)
        frames = []
        for here, _dirs, files in os.walk(base):
            for name in sorted(files):
                path = os.path.join(here, name)
                try:
                    with open(path, encoding='utf-8') as fh:
                        frames.append((os.path.relpath(path, base), json.load(fh)))
                except (OSError, ValueError):
                    continue
        return device, sorted(frames, key=lambda f: f[0])


PANELS = DevicePanels()
