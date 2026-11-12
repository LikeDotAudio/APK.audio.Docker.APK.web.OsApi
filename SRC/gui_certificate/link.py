# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: talking to the unit — BusLink on the bus, and Deadline, the clock on a try."""

import itertools
import json
import os
import threading
import time

import bus

from .settings import REPLY_TIMEOUT_S


# ── talking to the unit (over the VISA plugin, on the bus) ──────────────────
class BusLink:
    """Publish a command on the unit's /Write and wait for ITS /Reply.

    MATCHED BY THIS ASK'S ID, NOT BY COMMAND TEXT (ROAD-3616): Certify's `*IDN?` beside a page
    Loop's on the same 33210A took the first /Reply whose command was `*IDN?` — the other
    asker's answer, or its timeout. Each ask now carries a `correlation_id`, the VISA plugin
    echoes it, and a /Reply naming another id is never ours. A /Reply with no id is taken by
    command only from a plugin that has never echoed one (from before the id)."""

    _ids = itertools.count(1)
    echoes = False                       # set once any /Reply came back with an id

    def __init__(self, write_topic, client=None):
        self.write_topic = write_topic
        self.reply_topic = write_topic.rsplit('/', 1)[0] + '/Reply'
        self.lock = threading.Condition()
        self.replies = []
        self.client = client
        self.own = client is None

    def open(self):
        if self.client is None:
            if not bus.available():
                raise RuntimeError(bus.MISSING)
            c = bus.client(f'apkos-certify-{os.getpid()}-{id(self)}')
            # READY IS THE SUBACK, not the CONNACK: asked before the broker has the
            # subscription, the first answer (the *IDN?) went past unheard and the run
            # sat out a whole reply timeout on its very first step.
            ready = threading.Event()
            c.on_connect = lambda cl, *_a: cl.subscribe(self.reply_topic, 1)
            c.on_subscribe = lambda *_a: ready.set()
            c.on_message = lambda _c, _u, m: self.feed(m.payload)
            c.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
            c.loop_start()
            if not ready.wait(10):
                raise RuntimeError('the broker did not take the subscription')
            self.client = c
        return self

    def close(self):
        if self.own and self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()

    def feed(self, payload):
        try:
            env = json.loads(payload)
        except (ValueError, TypeError):
            return
        if isinstance(env, dict):
            if env.get('correlation_id'):
                BusLink.echoes = True
            with self.lock:
                self.replies.append(env)
                self.lock.notify_all()

    @staticmethod
    def answers(r, command, asker):
        """Is this /Reply the answer to the ask `asker` of `command`?"""
        theirs = r.get('correlation_id')
        if theirs:
            return str(theirs) == asker
        return not BusLink.echoes and str(r.get('command') or '').strip() == command

    def ask(self, command, timeout=REPLY_TIMEOUT_S):
        """The /Reply envelope for this command, or {'error': 'no reply …'}."""
        # TRIMMED BOTH WAYS: the VISA agent trims what it is sent (router.rs) and answers
        # under that, so `DISP:TEXT ` (an empty value written back) was never matched and
        # its try read as hung after 15 s (33210A, 2026-11-06).
        command = str(command).strip()
        asker = f'gui-certificate-{os.getpid()}-{next(BusLink._ids)}'
        with self.lock:
            self.replies = [r for r in self.replies if str(r.get('command') or '').strip() != command]
        started = time.time()
        # Through the recorder agent's one-exchange-per-unit gate (ROAD-3558): never sent
        # after this ask has given up waiting.
        import capture_store
        topic, payload = capture_store.gate(self.write_topic, command, 'gui-certificate', timeout,
                                            correlation_id=asker)
        self.client.publish(topic, payload, qos=1, retain=False)
        deadline = started + timeout
        with self.lock:
            while True:
                for i, r in enumerate(self.replies):
                    if self.answers(r, command, asker):
                        self.replies.pop(i)
                        r.setdefault('elapsed_ms', int((time.time() - started) * 1000))
                        return r
                left = deadline - time.time()
                if left <= 0:
                    return {'command': command, 'error': f'no reply within {timeout:g} s',
                            'elapsed_ms': int(timeout * 1000)}
                self.lock.wait(left)


# ── one command, tried again and again ───────────────────────────────────────
class TryTimeout(Exception):
    """A try ran past its deadline: the unit (or the bench) did not answer in time."""


class Deadline:
    """A link with a clock: each ask waits at most `reply_s`, and none starts after `try_s`.

    Without it one try could sit for minutes — 40 s per ask, asked twice, then a bench hold
    waited out for 10 min — and the page showed `…` with nothing to say. `extend()` gives the
    put-back its own fresh `try_s`: a timed-out try still writes back what it moved."""

    def __init__(self, link, reply_s, try_s, clock=time.time, slow=(), slow_reply_s=None,
                 per_test=False, slow_try_s=None):
        self.link, self.reply_s, self.try_s, self.clock = link, reply_s, try_s, clock
        self.end = clock() + try_s
        self.last = None
        # SLOW IS NOT HUNG: a self-test (*TST?) or a trace runs for many seconds before it
        # answers — the VISA agent gives these its bulk timeout — so they get `slow_reply_s`.
        self.slow = tuple(k.strip().upper() for k in slow if k.strip())
        self.slow_reply_s = slow_reply_s or reply_s
        # PER TEST (the whole-GUI sweep): every test, setup tried and put-back write is a try
        # of its own (Run.fresh_try), so the deadline is per step, not for the whole run.
        self.per_test = bool(per_test)
        self.base_try_s, self.slow_try_s = try_s, slow_try_s or try_s
        self.last_try_s = try_s

    def try_for(self, what):
        """The try budget for a test of `what` (its SCPI): the slow one for a slow command."""
        up = str(what or '').upper()
        return self.slow_try_s if any(k in up for k in self.slow) else self.base_try_s

    def limit(self, command):
        """How long an answer to `command` may take before it is hung."""
        up = str(command).upper()
        return self.slow_reply_s if any(k in up for k in self.slow) else self.reply_s

    def extend(self, try_s=None):
        if try_s is not None:
            self.try_s = self.last_try_s = try_s
        self.end = self.clock() + self.try_s

    def close(self):
        if hasattr(self.link, 'close'):
            self.link.close()

    def ask(self, command, timeout=None):
        left = self.end - self.clock()
        if left <= 0:
            raise TryTimeout(f'no answer within {self.try_s:g} s (stuck at {self.last or command})')
        self.last = command
        wait = min(timeout or self.limit(command), left)
        env = self.link.ask(command, wait)
        # NO REPLY IS HUNG: the agent answers every write, an error included; silence
        # means the unit or its link is stuck, and asking again only waits again.
        if str(env.get('error') or '').startswith('no reply within'):
            raise TryTimeout(f"no reply to {command} within {wait:g} s — hung")
        return env
