# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🚩 Red flags — a ticket for every VISA command that failed or was slow.

The owner's rule (2026-11-04): VISA commands run as fast as they can, and one
that fails, slows the process down or errors is CHECKED, LOGGED and FLAGGED to
a ticket that says red flag.

  checked  PLUGIN.VISA asks the instrument why (it drains the error queue after
           a failure) and times every exchange (`elapsed_ms` on `/Reply`).
  flagged  the plugin puts `red_flag {kind, code, why, elapsed_ms, limit_ms}` on
           that `/Reply` when the command failed (`visa_command_failed`) or ran
           past its limit (`visa_command_slow`) — codes in
           contracts/problems/problems.json.
  logged   this module hears every `/Reply` under
           `System/Protocols/visa/Device/#` and keeps the flagged ones as
           TICKETS in SQLite, prints a 🚩 line, and broadcasts the ticket
           retained on the capture family: `System/Captures/RedFlag/<device>`.

ONE TICKET PER CAUSE, NOT PER COUNT. A ticket is (device, command, kind); while
it is open the same flag again bumps its `count`, `last` and latest `why` /
`elapsed_ms` (and keeps the slowest seen), so a meter polled once a second that
keeps timing out is one ticket that says 3600, not 3600 tickets. A closed
ticket stays closed: the same flag after it opens a new one. A flag the plugin
found to be the GATEWAY's (`scope: gateway`) is filed on `visa/gateway/<host>`:
one ticket for every unit behind it (ROAD-3732).

A SLOW REPLY IS NOT AN ERROR (ROAD-3739). A failed command is a LogLine at
error, every time. A slow one still WORKED, and a meter on NPLC 10 is slow on
every command: 225 error lines every few minutes for four 34401As. So a slow
flag is SUMMED PER UNIT — one LogLine at `slow_level` (warn) per
`slow_window_s` that says how many and which commands, and one retained
ProblemRecord per unit (`System/Problems/red-flags/<visa_command_slow-…>`)
refreshed with each window and left to decay (its ttl) once the unit is quick
again. The ticket itself is still kept per command, so Retry with debug and the
page's ticket list say which command was slow.

Read by /api/os/captures/red-flags (osapi/routes_red_flags.py). Tunables in
config.ini [red_flags]; APKOS_RED_FLAGS_<KEY> wins.
"""

import configparser
import json
import os
import sqlite3
import threading
import time

import bus
import os_topics
from apkaudio_contracts import capture_rule
try:
    from apkaudio_contracts import report as contract_report     # LogLine (contracts/src/report.ts)
except ImportError:                                               # an older bundled SDK: tickets still work
    contract_report = None

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_RED_FLAGS_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('red_flags', key, fallback=fallback)


DATABASE = _setting('database', '/data/captures/red_flags.sqlite')
FALLBACK_DATABASE = os.path.join(os.path.expanduser('~'), '.cache', 'apkaudio', 'red_flags.sqlite')
KEEP_CLOSED_DAYS = float(_setting('keep_closed_days', '30'))
SOURCE_FILTER = _setting('source', f'{os_topics.PROTOCOLS_ROOT}/visa/Device/#')
SLOW_WINDOW_S = float(_setting('slow_window_s', '60'))
SLOW_LEVEL = _setting('slow_level', 'warn')
SLOW_PROBLEM_TTL_S = int(float(_setting('slow_problem_ttl_s', '300')))
REPORT_SOURCE = 'red-flags'

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opened REAL NOT NULL, last REAL NOT NULL, closed REAL,
  device TEXT NOT NULL, resource TEXT, command TEXT NOT NULL,
  kind TEXT NOT NULL, code TEXT, why TEXT,
  elapsed_ms INTEGER, worst_ms INTEGER, limit_ms INTEGER,
  count INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'open', note TEXT);
CREATE INDEX IF NOT EXISTS tickets_open ON tickets (status, device, command, kind);
CREATE INDEX IF NOT EXISTS tickets_last ON tickets (last);
CREATE TABLE IF NOT EXISTS retries (
  ticket INTEGER PRIMARY KEY, at REAL NOT NULL, doc TEXT NOT NULL);
"""

COLUMNS = ('id', 'opened', 'last', 'closed', 'device', 'resource', 'command', 'kind', 'code', 'why',
           'elapsed_ms', 'worst_ms', 'limit_ms', 'count', 'status', 'note')


def device_of(topic):
    """`visa/<rest>` for `System/Protocols/visa/Device/<rest>/Reply`, else None."""
    prefix = os_topics.PROTOCOLS_ROOT + '/'
    if not topic.startswith(prefix) or not topic.endswith('/Reply'):
        return None
    parts = topic[len(prefix):-len('/Reply')].split('/')
    if len(parts) < 3 or parts[1] != 'Device':
        return None
    return '/'.join([parts[0]] + parts[2:])


GATEWAY_COMMAND = '(the gateway)'


def gateway_of(flag):
    """The gateway a flag is filed against (`scope: gateway`, PLUGIN.VISA), else None."""
    if flag.get('scope') != 'gateway':
        return None
    gateway = str(flag.get('gateway') or '').strip().lower()
    return gateway if gateway and '/' not in gateway else None


class Tickets:
    """The ticket book. `feed()` is the whole behaviour; the rest is plumbing."""

    def __init__(self, database=None, publish=None, clock=time.time, say=print):
        self.database = database or DATABASE
        self.publish = publish          # (topic, payload, retain) -> None; None = no bus
        self.clock = clock
        self.say = say
        self.lock = threading.Lock()
        self.db = None
        self.note = 'not started'
        self.counts = {'flags': 0, 'opened': 0, 'bumped': 0}
        # ROAD-3739: slow flags summed per unit until their window closes
        self.slow = {}          # device -> {'since', 'count', 'commands': {cmd: n}, 'worst_ms', 'code', 'why'}
        self.slow_problems = {}  # device -> the last ProblemRecord raised for it (count + raised_at kept)

    def open(self):
        path = self.database
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False)
        except (OSError, sqlite3.Error):
            path = FALLBACK_DATABASE
            os.makedirs(os.path.dirname(path), exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False)
        db.executescript(SCHEMA)
        db.execute('PRAGMA journal_mode=WAL')
        self.database, self.db = path, db
        return db

    def feed(self, topic, payload, retained=False):
        """One `/Reply`: a ticket opened or bumped when it carries a red flag. Returns the ticket or None."""
        if retained:
            return None
        device = device_of(topic)
        if device is None:
            return None
        try:
            env = json.loads(payload)
        except (ValueError, TypeError):
            return None
        flag = env.get('red_flag') if isinstance(env, dict) else None
        if not isinstance(flag, dict):
            return None
        command = str(env.get('command') or '')
        gateway = gateway_of(flag)
        if gateway:
            # ONE GATEWAY TICKET (ROAD-3732): the plugin found the GATEWAY at
            # fault (no connection, no link, every link closed), so every unit's
            # flag bumps one ticket for it — "the gateway failed N×", not N
            # tickets each saying an instrument is not answering. Its why names
            # the latest unit and command.
            flag = dict(flag, why=f"{flag.get('why') or ''} [last: {command!r} on {device}]")
            return self.flag(f'visa/gateway/{gateway}', env.get('resource'), GATEWAY_COMMAND, flag)
        return self.flag(device, env.get('resource'), command, flag)

    def flag(self, device, resource, command, flag):
        now = self.clock()
        kind = str(flag.get('kind') or 'failed')
        elapsed = int(flag.get('elapsed_ms') or 0)
        with self.lock:
            self.counts['flags'] += 1
            if self.db is None:
                return None
            row = self.db.execute(
                "SELECT id, worst_ms FROM tickets WHERE status='open' AND device=? AND command=? AND kind=? "
                'ORDER BY id DESC LIMIT 1', (device, command, kind)).fetchone()
            if row is None:
                cur = self.db.execute(
                    'INSERT INTO tickets (opened, last, device, resource, command, kind, code, why, elapsed_ms, '
                    'worst_ms, limit_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (now, now, device, resource, command, kind, flag.get('code'), flag.get('why'), elapsed,
                     elapsed, flag.get('limit_ms')))
                ticket_id = cur.lastrowid
                self.counts['opened'] += 1
                verb = 'opened'
            else:
                ticket_id = row[0]
                self.db.execute(
                    'UPDATE tickets SET last=?, why=?, elapsed_ms=?, worst_ms=?, count=count+1 WHERE id=?',
                    (now, flag.get('why'), elapsed, max(elapsed, row[1] or 0), ticket_id))
                self.counts['bumped'] += 1
                verb = 'bumped'
            self.db.commit()
            ticket = self._ticket(ticket_id)
        self.say(f'🚩 [RED FLAG] ticket #{ticket_id} {verb} ({ticket["count"]}×): {kind} {command!r} on '
                 f'{device} — {elapsed} ms — {ticket["why"]}')
        self._broadcast(device, ticket)
        if kind == 'slow':
            self._slow(device, ticket, now)
        else:
            self._log_error(device, ticket)
        return ticket

    def _slow(self, device, ticket, now):
        """Sum one slow flag into its unit's window; the first of a window raises (refreshes) its problem at once."""
        with self.lock:
            w = self.slow.get(device)
            first = w is None
            if first:
                w = self.slow[device] = {'since': now, 'count': 0, 'commands': {}, 'worst_ms': 0,
                                         'code': ticket.get('code') or 'visa_command_slow'}
            command = str(ticket.get('command') or '')
            w['count'] += 1
            w['commands'][command] = w['commands'].get(command, 0) + 1
            w['worst_ms'] = max(w['worst_ms'], int(ticket.get('elapsed_ms') or 0))
            w['why'] = ticket.get('why')
            w['resource'] = ticket.get('resource')
        if first:                                   # seen at once; the window's total follows
            self._raise_slow(device, dict(w))
        self.flush_slow(now)

    def flush_slow(self, now=None):
        """Close every unit's window that has run `SLOW_WINDOW_S`: one LogLine with its count, the problem refreshed."""
        now = self.clock() if now is None else now
        with self.lock:
            due = [(d, w) for d, w in self.slow.items() if now - w['since'] >= SLOW_WINDOW_S]
            for d, _w in due:
                del self.slow[d]
        for device, w in due:
            self._log_slow(device, w, now)
            self._raise_slow(device, w)
        return len(due)

    def _log_slow(self, device, w, now):
        if self.publish is None or contract_report is None:
            return
        top = sorted(w['commands'].items(), key=lambda kv: (-kv[1], kv[0]))
        said = ', '.join(f'{c!r}×{n}' for c, n in top[:5]) + (f' and {len(top) - 5} more' if len(top) > 5 else '')
        try:
            out = contract_report.log_line(
                REPORT_SOURCE, SLOW_LEVEL,
                f"{w['count']} slow command(s) on {device} in {round(now - w['since'])} s "
                f"(worst {w['worst_ms']} ms): {said}",
                code=w['code'], subject=device,
                detail=json.dumps({'resource': w.get('resource'), 'count': w['count'], 'worst_ms': w['worst_ms'],
                                   'commands': dict(top), 'window_s': SLOW_WINDOW_S, 'last_why': w.get('why')}))
            self.publish(out['topic'], out['payload'], out['retain'])
        except Exception as err:                    # noqa: BLE001 — a lost log line is not a lost ticket
            self.note = f'slow log line not sent: {err}'

    def _raise_slow(self, device, w):
        """ONE retained ProblemRecord per unit for its slow commands, however many commands were slow."""
        if self.publish is None or contract_report is None:
            return
        try:
            out = contract_report.problem_record(
                REPORT_SOURCE, w['code'], subject=device, ttl_s=SLOW_PROBLEM_TTL_S,
                previous=self.slow_problems.get(device),
                detail=f"{w['count']} slow command(s) (worst {w['worst_ms']} ms), latest: {w.get('why') or ''}")
            self.slow_problems[device] = out['record']
            self.publish(out['topic'], out['payload'], out['retain'])
        except Exception as err:                    # noqa: BLE001
            self.note = f'slow problem not raised: {err}'

    def _log_error(self, device, ticket):
        """EVERY FAILURE IS LOGGED AS AN ERROR (a SLOW flag is not a failure: `_slow`, ROAD-3739) (owner, 2026-11-11: "be sure that all the
        commands will be logged as errors"): each ticket opened or bumped is also one
        LogLine at level error on System/Log/red-flags/error — the SDK's log contract,
        so the Log and Problems softapps hear every failed command, not only this book."""
        if self.publish is None or contract_report is None:
            return
        try:
            out = contract_report.log_line(
                'red-flags', 'error',
                f"{ticket.get('kind') or 'failed'} {ticket.get('command')!r} on {device} "
                f"({ticket.get('count')}×) — {ticket.get('why') or ''}",
                code=ticket.get('code') or None, subject=device,
                detail=json.dumps({k: ticket.get(k) for k in ('id', 'resource', 'command', 'kind',
                                                              'elapsed_ms', 'worst_ms', 'count')}))
            self.publish(out['topic'], out['payload'], out['retain'])
        except Exception as err:                    # noqa: BLE001 — a lost log line is not a lost ticket
            self.note = f'error log line not sent: {err}'

    def close(self, ticket_id, note=None):
        """Close a ticket (the cause is dealt with). Returns it, or None if there is no such open ticket."""
        with self.lock:
            if self.db is None:
                return None
            cur = self.db.execute("UPDATE tickets SET status='closed', closed=?, note=? WHERE id=? AND status='open'",
                                  (self.clock(), note, int(ticket_id)))
            self.db.commit()
            return self._ticket(int(ticket_id)) if cur.rowcount else None

    def tickets(self, status=None, device=None, since=0.0, limit=500, resource=None):
        sql, args = 'SELECT * FROM tickets WHERE last>=?', [since]
        if status:
            sql, args = sql + ' AND status=?', args + [status]
        if device:
            sql, args = sql + ' AND device=?', args + [device]
        # ONE BOX, ANY SPELLING: the plugin files `TCPIP::host::INSTR` while a page names
        # `TCPIP0::host::5025::SOCKET` — the same instrument. Matched as the instrument page
        # matches its own answers (instrument_page.same_resource / own_lan_host), in Python,
        # so a failures report finds every ticket for the unit (owner's 33220A, 2026-11-11).
        match = None
        if resource:
            from instrument_page import same_resource, own_lan_host
            host = own_lan_host(resource)
            match = lambda r: bool(r) and (same_resource(r, resource) or (bool(host) and own_lan_host(r) == host))
        with self.lock:
            if self.db is None:
                return []
            rows = self.db.execute(sql + ' ORDER BY last DESC' + ('' if match else ' LIMIT ?'),
                                   args + ([] if match else [limit])).fetchall()
            out = [dict(zip(COLUMNS, r)) for r in rows]
            if match:
                out = [t for t in out if match(t.get('resource'))][:limit]
            # 🐞 the last Retry with debug of each ticket, said on its row (retry_debug.py)
            ids = [t['id'] for t in out]
            kept = {}
            if ids:
                marks = ','.join('?' * len(ids))
                for ticket, doc in self.db.execute(f'SELECT ticket, doc FROM retries WHERE ticket IN ({marks})', ids):
                    try:
                        kept[ticket] = json.loads(doc)
                    except ValueError:
                        pass
        for t in out:
            if t['id'] in kept:
                d = kept[t['id']]
                t['last_retry'] = {k: d.get(k) for k in ('retry', 'started', 'finished', 'ok', 'verdict')}
        return out

    def ticket(self, ticket_id):
        """One ticket by its number, or None."""
        with self.lock:
            return self._ticket(int(ticket_id)) if self.db is not None else None

    def save_retry(self, ticket_id, doc):
        """Keep `doc` (one finished Retry with debug, its whole trace) as this ticket's last."""
        with self.lock:
            if self.db is None:
                return
            self.db.execute('INSERT OR REPLACE INTO retries (ticket, at, doc) VALUES (?,?,?)',
                            (int(ticket_id), self.clock(), json.dumps(doc)))
            self.db.commit()

    def last_retry(self, ticket_id):
        """The last Retry with debug of this ticket (its whole trace), or None."""
        with self.lock:
            if self.db is None:
                return None
            row = self.db.execute('SELECT doc FROM retries WHERE ticket=?', (int(ticket_id),)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def prune(self):
        with self.lock:
            if self.db is not None:
                self.db.execute("DELETE FROM tickets WHERE status='closed' AND closed < ?",
                                (self.clock() - KEEP_CLOSED_DAYS * 86400,))
                self.db.execute('DELETE FROM retries WHERE ticket NOT IN (SELECT id FROM tickets)')
                self.db.commit()

    def status(self):
        with self.lock:
            open_n = self.db.execute("SELECT COUNT(*) FROM tickets WHERE status='open'").fetchone()[0] \
                if self.db is not None else 0
        return {'database': self.database, 'note': self.note, 'source': SOURCE_FILTER,
                'open': open_n, 'counts': dict(self.counts)}

    def _ticket(self, ticket_id):
        row = self.db.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        return dict(zip(COLUMNS, row)) if row else None

    def _broadcast(self, device, ticket):
        """Fill `Captures/RedFlag/<device>` — checked against the SDK's slot rule first (capture_rule)."""
        if self.publish is None:
            return
        try:
            capture_rule.publish_slot(self.publish, 'RedFlag', dict(ticket, device=ticket.get('device') or device))
        except Exception as err:                    # noqa: BLE001 — a lost broadcast is not a lost ticket
            self.note = f'RedFlag slot not filled: {err}'


TICKETS = Tickets()


def start():
    """Open the book and listen. Never raises."""
    book = TICKETS
    try:
        book.open()
    except Exception as err:                        # noqa: BLE001
        book.note = f'no database: {err}'
        return book.status()
    if not bus.available():
        book.note = 'paho-mqtt is not installed — no red flags are kept'
        return book.status()
    try:
        client = bus.client(f'apkos-red-flags-{os.getpid()}')
        client.on_connect = lambda c, *_a: c.subscribe(SOURCE_FILTER, 0)
        client.on_message = lambda _c, _u, m: book.feed(m.topic, m.payload, bool(m.retain))
        client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        client.loop_start()
        book.publish = lambda topic, payload, retain: client.publish(topic, payload, qos=0, retain=retain)
        book.note = f'listening on {SOURCE_FILTER}'
    except Exception as err:                        # noqa: BLE001
        book.note = f'broker did not take the subscription: {err}'

    def _loop():
        # the slow windows close on this tick even when no further flag comes to close them
        tick = max(1.0, min(SLOW_WINDOW_S / 4, 30.0))
        last_prune = time.time()
        while True:
            time.sleep(tick)
            try:
                book.flush_slow()
            except Exception as err:                # noqa: BLE001
                book.note = f'slow flush failed: {err}'
            if time.time() - last_prune >= 3600:
                last_prune = time.time()
                try:
                    book.prune()
                except Exception as err:            # noqa: BLE001
                    book.note = f'prune failed: {err}'

    threading.Thread(target=_loop, name='red-flags', daemon=True).start()
    return book.status()
