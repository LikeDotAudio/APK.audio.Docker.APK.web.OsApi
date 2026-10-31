# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🚌 The one MQTT adapter in WEB.OsApi — every module reaches the broker through here.

Until the 2026-10-30 audit six modules built their own paho client, each with
the same VERSION2 / paho-1.x `AttributeError` fallback and the same two-line
credential read, and four more opened paho's one-shot publisher by hand. A
broker that started refusing anonymous sessions would have been fixed in some
of them. Now there is one place that knows:

  · WHERE the broker is — APKOS_BROKER_HOST / APKOS_BROKER_PORT (in the image,
    `broker` on the compose network; by hand, this machine's loopback);
  · AS WHOM — APK_MQTT_USERNAME / APK_MQTT_PASSWORD for every session, read by
    the contract's `broker_auth` (both set, or anonymous), unless a caller
    passes its own pair (machine_command.py's operator identity);
  · WHICH paho — 2.x (`CallbackAPIVersion.VERSION2`), falling back to 1.x;
  · and how a one-shot publish is spelled.

    import bus
    client = bus.client('apk-os-api-readings')           # a long-lived session
    client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
    bus.publish_one(topic, body, retain=True, client_id='apkos-chime')
    bus.publish_many([{'topic': t, 'payload': p}], client_id='apkos-poke')

Every function raises ImportError when paho-mqtt is not installed, so a
caller's existing `except ImportError` keeps its own wording of what was lost.
`available()` asks first. Tests replace `publish_one` / `publish_many` /
`client` on this module; nothing here opens a socket at import.
"""

import os

import os_topics                                     # noqa: F401 — puts apkaudio_contracts on the path
from apkaudio_contracts import broker_auth

try:
    import paho.mqtt.client as mqtt
    import paho.mqtt.publish as mqtt_publish
except ImportError:                                  # pragma: no cover — reported per call
    mqtt = None
    mqtt_publish = None

BROKER_HOST = os.environ.get('APKOS_BROKER_HOST', '127.0.0.1')
BROKER_PORT = int(os.environ.get('APKOS_BROKER_PORT', '1883'))

MISSING = 'paho-mqtt is not installed'


def available():
    """True when paho-mqtt imported."""
    return mqtt is not None


def _require():
    if mqtt is None:
        raise ImportError(MISSING)


def credentials():
    """(username, password) from APK_MQTT_USERNAME / _PASSWORD, or None (anonymous).

    The contract's rule (`apkaudio_contracts.broker_auth`, twin of the Rust
    `broker_auth::credentials()`): both set or anonymous — a half-set pair is a
    misconfiguration, never a credential.
    """
    return broker_auth.credentials()


def describe():
    """How a session will connect, for a log line. Never the password."""
    return broker_auth.describe()


def client(client_id, auth=None, mqtt5=False):
    """A paho client, VERSION2 callbacks where paho has them, credentials applied.

    `auth` is a (user, password) pair to use INSTEAD of the default identity —
    machine_command.py's operator, the one account the ACL lets command a
    machine. `mqtt5=True` speaks MQTT 5 so a refused publish says why.
    """
    _require()
    extra = {'protocol': mqtt.MQTTv5} if mqtt5 else {}
    try:
        session = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, **extra)
    except AttributeError:                           # paho 1.x
        session = mqtt.Client(client_id=client_id, **extra)
    pair = auth or credentials()
    if pair:
        session.username_pw_set(pair[0], pair[1])
    return session


def _auth():
    pair = credentials()
    return {'username': pair[0], 'password': pair[1]} if pair else None


def publish_one(topic, payload, retain=False, qos=0, client_id='', keepalive=5,
                host=None, port=None):
    """One message on its own short-lived connection (paho's one-shot publisher)."""
    _require()
    mqtt_publish.single(topic, payload, qos=qos, retain=retain,
                        hostname=host or BROKER_HOST, port=port or BROKER_PORT,
                        keepalive=keepalive, client_id=client_id, auth=_auth())


def publish_many(messages, client_id='', keepalive=5, host=None, port=None):
    """Several messages ({'topic', 'payload', 'retain'?, 'qos'?}) on one short connection."""
    _require()
    mqtt_publish.multiple(messages, hostname=host or BROKER_HOST, port=port or BROKER_PORT,
                          keepalive=keepalive, client_id=client_id, auth=_auth())
