# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🐞 Retry with debug — send ONE failed command again, once, and follow it on the wire.

The owner (2026-11-11), on a device window's Failed Commands row `OPEN 000-999 — write
error 15 — :SYSTem:ERRor? did not answer either`: "if something failed there should be a
'Retry with debug' … this retries the command and follows the scpi commands in a debugger".

WHAT IS SENT. Exactly the ticket's own command — the one the red-flag book recorded as
already sent to this unit — read from the book by ticket number, never from the browser.
That is the allowlist: nothing but a command the bench already took from this unit's own
askers, and never one of the certificate's NEVER_RUN families (calibration, security,
comms, files, memory, firmware — gui_certificate.NEVER_RUN). Once per press; one retry per
ticket at a time.

THROUGH THE GATE. capture_store.gate(): the recorder agent's relay, one exchange in flight
per unit (the golden rule of GPIB), or the unit's own `/Write` when the agent is down —
with the asker's id and `"trace": true`, so PLUGIN.VISA says every low-level step of that
one exchange on `<unit>/Trace/<id>` (apkaudio_visa::trace) and the whole list on its
`/Reply`. This module adds its own steps around them (source `osapi`): the ticket, the
guard, the gate's path, the publish, the reply, the verdict.

WHERE IT FAILED. The verdict names the first step that failed and what that means
(`write error 15` → the gateway's I/O timeout), and what to do next — a bounce (no
connected resource: the plugin has not found the unit), the hour, a held unit, a unit in
LOCAL (+550: its own go-remote first), a command error (-1xx: the unit refused the text).

KEPT. The finished retry is kept as the ticket's last (red_flags.Tickets.save_retry), so
the row says it and the pane opens it again after.
"""

import itertools
import os
import threading
import time

import bus
import capture_store
import os_topics

try:
    import red_flags
except Exception:                                   # noqa: BLE001 — the route says so
    red_flags = None


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_RED_FLAGS_{key.upper()}')
    if env is not None:
        return env
    try:
        return red_flags._CONFIG.get('red_flags', key, fallback=fallback)   # noqa: SLF001 — one config file
    except Exception:                               # noqa: BLE001
        return fallback


# How long the relay may hold the request before it is dropped unsent (a busy gateway), and
# how long the whole retry waits for the unit's /Reply: the command, the error-queue drain and
# the clear can each take a full timeout on an E5810 (~15 s apiece).
RETRY_TTL_S = float(_setting('retry_ttl_s', '30'))
RETRY_WAIT_S = float(_setting('retry_wait_s', '90'))
KEEP_SESSIONS = 50

_ids = itertools.count(1)
_lock = threading.Lock()
SESSIONS = {}          # retry id -> Retry (the last KEEP_SESSIONS)
RUNNING = {}           # ticket id -> retry id, while it runs


def write_topic(device):
    """`…/visa/Device/<Family>/<Model>/<Dev>/Write` for a book device `visa/<Family>/<Model>/<Dev>`."""
    rest = str(device or '')
    if not rest.startswith('visa/') or rest.count('/') != 3 or not all(rest.split('/')):
        return None
    return f"{os_topics.PROTOCOLS_ROOT}/visa/Device/{rest.split('/', 1)[1]}/Write"


def refused_why(command):
    """Why this command is never sent again from here, or None."""
    command = str(command or '').strip()
    if not command:
        return 'the ticket names no command'
    if command.upper().startswith('GUI '):
        return 'not an instrument command (a GUI-side ticket): there is nothing on the wire to retry'
    try:
        import gui_certificate
        never = gui_certificate.NEVER_RUN
    except Exception as err:                        # noqa: BLE001 — no guard, no send
        return f'the NEVER_RUN guard could not be loaded ({err}) — nothing is sent without it'
    if never.search(command):
        return ('never sent again from here: it is in a family a certificate never runs '
                '(calibration, security, comms, files, memory, firmware — NEVER_RUN)')
    return None


class BusTap:
    """One MQTT client: hears the unit's /Reply and this retry's /Trace, publishes the write."""

    def __init__(self, reply_topic, trace_topic, on_message):
        self.topics = (reply_topic, trace_topic)
        self.on_message = on_message
        self.client = None

    def open(self):
        if not bus.available():
            raise RuntimeError(bus.MISSING)
        c = bus.client(f'apkos-retry-debug-{os.getpid()}-{id(self)}')
        ready = threading.Event()
        acks = []

        def on_subscribe(*_a):
            acks.append(1)
            if len(acks) >= len(self.topics):
                ready.set()
        c.on_connect = lambda cl, *_a: [cl.subscribe(t, 1) for t in self.topics]
        c.on_subscribe = on_subscribe
        c.on_message = lambda _c, _u, m: self.on_message(m.topic, m.payload)
        c.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        c.loop_start()
        if not ready.wait(10):
            c.loop_stop()
            raise RuntimeError('the broker did not take the subscriptions (Reply, Trace)')
        self.client = c
        return self

    def publish(self, topic, payload):
        self.client.publish(topic, payload, qos=1, retain=False)

    def close(self):
        if self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()


def _json(payload):
    import json
    try:
        doc = json.loads(payload)
    except (ValueError, TypeError):
        return None
    return doc if isinstance(doc, dict) else None


class Retry:
    """One Retry with debug of one ticket. `doc()` is what the pane draws, live."""

    def __init__(self, ticket, tap=BusTap, clock=time.time, wait_s=None, ttl_s=None, running=None,
                 relay_status=None, book=None):
        self.ticket = dict(ticket)
        self.id = f'retry-debug-{os.getpid()}-{next(_ids)}'
        self.tap_factory = tap
        self.clock = clock
        self.wait_s = RETRY_WAIT_S if wait_s is None else float(wait_s)
        self.ttl_s = RETRY_TTL_S if ttl_s is None else float(ttl_s)
        self.running = running                       # None = ask capture_store
        self.relay_status = relay_status or (lambda: (capture_store.STORE.status().get('relay') or {}))
        self.book = book
        self.cond = threading.Condition()
        self.started = clock()
        self.finished = None
        self.steps = []
        self.seen = set()                            # plugin step seqs already in
        self.reply = None
        self.ok = None
        self.verdict = ''
        self.failed_at = None
        self.hints = []
        self.write = write_topic(self.ticket.get('device'))
        prefix = self.write.rsplit('/', 1)[0] if self.write else ''
        self.reply_topic = f'{prefix}/Reply'
        self.trace_topic = f'{prefix}/Trace/{self.id}'

    # ── the steps ──
    def step(self, name, **fields):
        with self.cond:
            self.steps.append(dict(fields, step=name, source='osapi',
                                   at_ms=round((self.clock() - self.started) * 1000, 1)))
            self.cond.notify_all()

    def _visa_step(self, s):
        """A step PLUGIN.VISA said (live on /Trace, or in the /Reply's `trace`) — once per seq."""
        seq = s.get('seq')
        if seq in self.seen:
            return
        self.seen.add(seq)
        s = {k: v for k, v in s.items() if k != 'correlation_id'}
        self.steps.append(dict(s, source='visa', at_ms=round((self.clock() - self.started) * 1000, 1)))

    def feed(self, topic, payload):
        env = _json(payload)
        if env is None or str(env.get('correlation_id') or '') != self.id:
            return
        with self.cond:
            if topic == self.trace_topic:
                self._visa_step(env)
            elif topic == self.reply_topic and self.reply is None:
                for s in env.get('trace') or []:
                    if isinstance(s, dict):
                        self._visa_step(s)
                self.reply = env
            self.cond.notify_all()

    def doc(self):
        with self.cond:
            return {'retry': self.id, 'ticket': self.ticket.get('id'), 'device': self.ticket.get('device'),
                    'resource': self.ticket.get('resource'), 'command': self.ticket.get('command'),
                    'started': self.started, 'finished': self.finished, 'done': self.finished is not None,
                    'ok': self.ok, 'verdict': self.verdict, 'failed_at': self.failed_at, 'hints': list(self.hints),
                    'reply_topic': self.reply_topic, 'trace_topic': self.trace_topic,
                    'reply': {k: v for k, v in (self.reply or {}).items() if k != 'trace'} or None,
                    'steps': [dict(s) for s in self.steps]}

    # ── the run ──
    def run(self):
        t = self.ticket
        self.step('ticket', id=t.get('id'), device=t.get('device'), resource=t.get('resource'),
                  command=t.get('command'), kind=t.get('kind'), count=t.get('count'), why=t.get('why'),
                  note='the command is the book\'s own record of what this unit was sent — nothing typed')
        why = refused_why(t.get('command')) or (None if self.write else
                                                f"{t.get('device')!r} is not a VISA unit this can write to")
        if why:
            self.step('guard', allowed=False, why=why)
            return self._end(False, f'not sent — {why}')
        self.step('guard', allowed=True,
                  rule='exactly the ticket\'s command, once; never a NEVER_RUN family')
        tap = self.tap_factory(self.reply_topic, self.trace_topic, self.feed)
        try:
            tap.open()
        except Exception as err:                    # noqa: BLE001
            self.step('bus', ok=False, error=str(err))
            return self._end(False, f'not sent — the bus is not reachable from OsApi: {err}')
        try:
            command = str(t.get('command')).strip()
            running = capture_store.agent_running() if self.running is None else self.running
            topic, payload = capture_store.gate(self.write, command, 'retry-debug', self.ttl_s,
                                                running=running, correlation_id=self.id, trace=True)
            self.step('gate', path='relay' if running else 'direct', topic=topic, ttl_s=self.ttl_s,
                      why=('the recorder agent\'s relay: queued behind any exchange already in flight on '
                           'this unit, dropped unsent if not its turn within ttl_s') if running else
                          ('the recorder agent is not running: the unit\'s own /Write — no asker is '
                           'talking to it, so there is nothing to collide with'))
            tap.publish(topic, payload)
            self.step('published', topic=topic, payload=payload)
            deadline = self.started + self.wait_s
            with self.cond:
                while self.reply is None:
                    left = deadline - self.clock()
                    if left <= 0:
                        break
                    self.cond.wait(min(left, 0.5))
            if self.reply is None:
                relay = {}
                try:
                    relay = (self.relay_status().get('units') or {}).get(t.get('device')) or {}
                except Exception:                   # noqa: BLE001
                    pass
                self.step('timeout', waited_s=self.wait_s, relay=relay or None)
                return self._end(False, self._timeout_verdict(running, relay))
            r = self.reply
            self.step('reply', ok=not r.get('error'), error=r.get('error'), raw=r.get('raw'),
                      done=r.get('done'), elapsed_ms=r.get('elapsed_ms'),
                      instrument_errors=r.get('instrument_errors'), cleared=r.get('cleared'),
                      failures_in_row=r.get('failures_in_row'), held=r.get('held'))
            return self._end(not r.get('error'), self._reply_verdict(r))
        finally:
            tap.close()

    def _first_failure(self):
        for s in self.steps:
            if s.get('source') != 'visa' or s.get('step') in ('verdict', 'exchange_end'):
                continue
            if s.get('ok') is False or s.get('error'):
                return {k: s.get(k) for k in ('seq', 'step', 'error', 'meaning', 'code', 'ms', 't_ms')}
        return None

    def _timeout_verdict(self, running, relay):
        if running and relay.get('expired'):
            self.hints.append('the relay kept it queued behind other askers past its ttl_s — try again when the '
                              'unit is quiet (RECORD off), or raise [red_flags] retry_ttl_s')
            return f'never sent — the relay dropped it unsent after {self.ttl_s:g} s (the unit was never free)'
        if not self.seen:
            self.hints.append('nothing reached PLUGIN.VISA\'s worker: is Plugin-VISA up, and does it know this unit?')
        return f'no /Reply within {self.wait_s:g} s'

    def _reply_verdict(self, r):
        err = str(r.get('error') or '')
        self.failed_at = self._first_failure()
        if not err:
            raw = r.get('raw')
            return f'it answered this time{": " + str(raw) if raw not in (None, "") else ""} ({r.get("elapsed_ms")} ms)'
        low = err.lower()
        queue = [str(e) for e in (r.get('instrument_errors') or [])]
        if low.startswith('bounced:'):
            self.hints.append('PLUGIN.VISA has no connected resource for this unit: it was never on a wire. '
                              'Is the unit (or its gateway) powered and found? Rescan in the Discovery Engine.')
        elif low.startswith('held: the hour'):
            self.hints.append('the hour holds every write while the bench reconnects — try again after it')
        elif low.startswith('held:'):
            self.hints.append('the unit is held: it answered nothing, not even its error query, several times '
                              'in a row — power, cable, GPIB address; it is tried again when the hold ends')
        if any(e.lstrip().startswith('+550') or e.lstrip().startswith('550') for e in queue):
            self.hints.append('+550: the unit is in LOCAL — send the model\'s own go-remote (SYST:REM) first')
        if any(e.lstrip().startswith('-1') for e in queue):
            self.hints.append('a -1xx command error: the unit refused the command text itself (header, '
                              'parameter, syntax) — compare it with the model\'s .api.json')
        if 'did not answer either' in low:
            self.hints.append('the error query timed out too: the instrument, or its link, is not answering at all')
        if self.failed_at and self.failed_at.get('meaning'):
            self.hints.insert(0, f"{self.failed_at['step']}: {self.failed_at['meaning']}")
        where = f" at {self.failed_at['step']} (step {self.failed_at['seq']})" if self.failed_at else ''
        return f'failed again{where} — {err}'

    def _end(self, ok, verdict):
        with self.cond:
            self.ok, self.verdict, self.finished = bool(ok), verdict, self.clock()
            self.steps.append({'step': 'verdict', 'source': 'osapi', 'ok': self.ok, 'verdict': verdict,
                               'failed_at': self.failed_at, 'hints': list(self.hints),
                               'at_ms': round((self.finished - self.started) * 1000, 1)})
            self.cond.notify_all()
        book = self.book or (red_flags.TICKETS if red_flags else None)
        if book is not None and isinstance(self.ticket.get('id'), int):
            try:
                book.save_retry(self.ticket['id'], self.doc())
            except Exception:                       # noqa: BLE001 — a lost keep is not a lost retry
                pass
        with _lock:
            RUNNING.pop(self.ticket.get('id'), None)
        return self.doc()


def start(ticket_id, book=None, **kw):
    """Start a Retry with debug of ticket `ticket_id` on its own thread. (doc, http status)."""
    book = book or (red_flags.TICKETS if red_flags else None)
    if book is None:
        return {'error': 'the red-flag book is not available'}, 501
    ticket = book.ticket(ticket_id)
    if ticket is None:
        return {'error': f'no ticket #{ticket_id}'}, 404
    with _lock:
        if ticket['id'] in RUNNING:
            running = SESSIONS.get(RUNNING[ticket['id']])
            if running is not None:
                return dict(running.doc(), note='a retry of this ticket is already running — this is it'), 409
        r = Retry(ticket, book=book, **kw)
        RUNNING[ticket['id']] = r.id
        SESSIONS[r.id] = r
        while len(SESSIONS) > KEEP_SESSIONS:
            SESSIONS.pop(next(iter(SESSIONS)))
    threading.Thread(target=_guarded, args=(r,), name=f'retry-debug-{ticket["id"]}', daemon=True).start()
    return r.doc(), 202


def _guarded(r):
    try:
        r.run()
    except Exception as err:                        # noqa: BLE001 — said in the pane, never lost
        r.step('crash', error=str(err))
        r._end(False, f'the retry itself failed: {err}')


def session(retry_id=None, ticket_id=None, book=None):
    """A running or recent retry by its id, or the last kept one of a ticket — or None."""
    if retry_id:
        r = SESSIONS.get(str(retry_id))
        return r.doc() if r is not None else None
    if ticket_id is not None:
        with _lock:
            rid = RUNNING.get(int(ticket_id))
        if rid and rid in SESSIONS:
            return SESSIONS[rid].doc()
        book = book or (red_flags.TICKETS if red_flags else None)
        return book.last_retry(int(ticket_id)) if book is not None else None
    return None
