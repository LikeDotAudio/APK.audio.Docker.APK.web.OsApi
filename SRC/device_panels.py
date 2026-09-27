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

try:
    import paho.mqtt.client as mqtt
except ImportError:                                  # pragma: no cover — reported
    mqtt = None

BROKER_HOST = os.environ.get('APKOS_BROKER_HOST', '127.0.0.1')
BROKER_PORT = int(os.environ.get('APKOS_BROKER_PORT', '1883'))

PANELS_ROOT = 'APK.audio/System/Gui/Panels'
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
        self.client = None
        self.error = None
        os.makedirs(self.directory, exist_ok=True)

    def start(self):
        """Connect and subscribe, once. Never raises; the reason is kept."""
        if self.client is not None or mqtt is None:
            if mqtt is None:
                self.error = 'paho-mqtt is not installed'
            return
        try:
            try:
                client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                     client_id=f'apk-os-api-panels-{os.getpid()}')
            except AttributeError:                   # paho 1.x
                client = mqtt.Client(client_id=f'apk-os-api-panels-{os.getpid()}')
            user = os.environ.get('APK_MQTT_USERNAME') or ''
            if user:
                client.username_pw_set(user, os.environ.get('APK_MQTT_PASSWORD') or '')
            client.on_connect = lambda c, *_a: c.subscribe(f'{PANELS_ROOT}/+', 1)
            client.on_message = lambda _c, _u, m: self.feed(m.topic, m.payload)
            client.reconnect_delay_set(min_delay=1, max_delay=30)
            client.connect_async(self.host, self.port, keepalive=30)
            client.loop_start()
            self.client = client
        except Exception as exc:                     # noqa: BLE001 — reported, never fatal
            self.error = f'{type(exc).__name__}: {exc}'
            print(f'⚠️  [PANELS] cannot reach the broker at {self.host}:{self.port}: {self.error}')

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


PANELS = DevicePanels()
