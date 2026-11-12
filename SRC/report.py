# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🧾 The OS API's voice on the report contract (ROAD-3695 step 5).

Until 2026-11-11 the OS API had no logging at all — `print(` to its own
container log, which nobody reads from the bench — and its JSON error replies
were a sentence (`{'error': '…'}`) that a reader could only show, not look up.
Now, through `apkaudio_contracts.report` (contracts/src/report.ts' twin):

  · `log(level, message, …)` says a LogLine on APK.audio/System/Log/osapi/{level}
    (UTILITY.Log tails it), and prints the line too;
  · `raise_problem` / `clear_problem` keep a retained ProblemRecord on
    APK.audio/System/Problems/osapi/{key} (UTILITY.Problems lists it);
  · `error_code(status, payload)` is the catalogue code an error reply carries
    (`server.send_json` adds it to every `{'error': …}` that names none):
    the reply's own `code` when it set one, 501 = `osapi_module_missing` (in
    this server a 501 is always "the module that serves this route did not
    import"), else the catalogue's own table (`code_for_status`);
  · `reply_failed(status, path, payload)` — a 5xx reply is said as an error line.

ONE LONG-LIVED SESSION, opened by `start()` (server.main) through `bus.client`;
a line said before paho connects is queued by paho. Before `start()` — and in
every test — nothing is sent. No paho, no
broker, no contracts package: nothing is sent and nothing raises — the print
and the HTTP reply stand.
"""

import os
import sys
import threading

import bus
import os_topics                                      # noqa: F401 — puts apkaudio_contracts on the path

try:
    from apkaudio_contracts import report as contract
except ImportError:                                   # pragma: no cover — an older contracts package
    contract = None
try:
    from apkaudio_contracts.problems import code_for_status
except ImportError:                                   # pragma: no cover — contracts before 2026-11-11
    def code_for_status(status):
        if status in (404, 410):
            return 'http_not_found'
        if status in (401, 403):
            return 'http_forbidden'
        if status in (408, 504):
            return 'timeout'
        return 'http_server_error' if status >= 500 else 'bad_input' if status >= 400 else 'script_error'

SOURCE = 'osapi'
TTL_S = 300

_LOCK = threading.Lock()
_STATE = {'client': None, 'tried': False, 'raised': {}}

# Tests replace this: (topic, payload, retain) -> None.
publish = None


def start():
    """Open the session (server.main does, once). Until then — and in every
    test — nothing is sent: a report never opens a socket by itself."""
    with _LOCK:
        _STATE['started'] = True
    c = _client()
    return {'note': 'reporting on APK.audio/System/Log/osapi/# and System/Problems/osapi/#' if c
            else 'no reports — paho-mqtt is not installed or the session did not start'}


def _client():
    """The session, started once; None before start(), with no paho, or when it would not start."""
    with _LOCK:
        if not _STATE.get('started'):
            return None
        if _STATE['tried']:
            return _STATE['client']
        _STATE['tried'] = True
        if not bus.available():
            return None
        try:
            c = bus.client(f'apkos-report-{os.getpid()}')
            c.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
            c.loop_start()
            _STATE['client'] = c
        except Exception:                             # noqa: BLE001 — a report is never worth a crash
            _STATE['client'] = None
        return _STATE['client']


def _send(message):
    if message is None:
        return False
    try:
        if publish is not None:
            publish(message['topic'], message['payload'], message['retain'])
            return True
        c = _client()
        if c is None:
            return False
        c.publish(message['topic'], message['payload'], qos=0, retain=message['retain'])
        return True
    except Exception:                                 # noqa: BLE001
        return False


def log(level, message, code=None, subject=None, detail=None, app=None, echo=True):
    """One LogLine (and the same line printed, unless `echo=False`)."""
    if echo:
        print(message, file=sys.stderr if level in ('warn', 'error') else sys.stdout)
    if contract is None:
        return False
    try:
        m = contract.log_line(SOURCE, level, message, code=code, subject=subject, detail=detail, app=app)
    except Exception:                                 # noqa: BLE001
        return False
    return _send(m)


def raise_problem(code, subject=None, detail=None, app=None):
    """Raise (or raise again — count and first raise kept) a retained problem."""
    if contract is None:
        return False
    topic = contract.problem_topic(SOURCE, contract.problem_key(code, subject))
    with _LOCK:
        previous = _STATE['raised'].get(topic)
    try:
        m = contract.problem_record(SOURCE, code, subject=subject, detail=detail, app=app,
                                    ttl_s=TTL_S, previous=previous)
    except Exception:                                 # noqa: BLE001
        return False
    with _LOCK:
        _STATE['raised'][topic] = m['record']
    sent = _send(m)
    log('error', f'problem {code}' + (f' — {subject}' if subject else ''), code=code, subject=subject,
        detail=detail, app=app, echo=False)
    return sent


def clear_problem(code, subject=None):
    """Clear a problem this process raised (True), or say nothing (False)."""
    if contract is None:
        return False
    m = contract.clear_problem(SOURCE, code, subject)
    with _LOCK:
        was = _STATE['raised'].pop(m['topic'], None) is not None
    if was:
        _send(m)
    return was


def error_code(status, payload):
    """The catalogue code an error reply carries."""
    if isinstance(payload, dict) and isinstance(payload.get('code'), str) and payload['code']:
        return payload['code']
    if status == 501:
        return 'osapi_module_missing'
    return code_for_status(int(status))


def with_code(payload, status):
    """`payload` with `code` added when it is an error reply (status >= 400,
    a dict with `error`) that names none. Anything else is returned as it is."""
    if status < 400 or not isinstance(payload, dict) or 'error' not in payload or payload.get('code'):
        return payload
    out = dict(payload)
    out['code'] = error_code(status, payload)
    return out


def reply_failed(status, path, payload):
    """A 5xx reply is an error line: the route, the code, the reply's own words."""
    if status < 500:
        return False
    words = payload.get('error') if isinstance(payload, dict) else None
    return log('error', f'{status} on {path}: {words or "(no words)"}',
               code=error_code(status, payload), subject=path, echo=False)
