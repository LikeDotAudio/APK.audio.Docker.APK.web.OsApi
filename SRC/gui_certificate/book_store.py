# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: the book of certificates (sqlite) — Book."""

import hashlib
import json
import os
import sqlite3
import threading
import time

import bim_part

from .settings import (
    DATABASE, FALLBACK_DATABASE, SWEEP_REPLY_S, SWEEP_SLOW, SWEEP_SLOW_REPLY_S, SWEEP_SLOW_TRY_S,
    SWEEP_TRY_S, UNLOCK, VALID_DAYS, anonymous, unit_where)
from .plan import api_path, declared_of, find_endpoint, gui_commands, gui_hash, is_instrument, roles_of
from .edits import clean_edits
from .link import BusLink, Deadline
from .run import Run
from .verdict import UNTESTED, rejudged


# ── the book of certificates ────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS certificates (
  id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL, ts REAL NOT NULL, verdict TEXT NOT NULL,
  serial TEXT, gui_hash TEXT, sdk_hash TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS certificates_slug ON certificates (slug, ts);
CREATE TABLE IF NOT EXISTS command_tries (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, serial TEXT, model TEXT, resource TEXT,
  verb TEXT, command TEXT NOT NULL, verdict TEXT NOT NULL, why TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS command_tries_unit ON command_tries (serial, command, ts);
CREATE TABLE IF NOT EXISTS certify_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL NOT NULL, finished REAL, serial TEXT, model TEXT,
  resource TEXT, label TEXT, summary TEXT, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS certify_runs_unit ON certify_runs (serial, started);
CREATE TABLE IF NOT EXISTS failure_clears (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, serial TEXT, model TEXT, resource TEXT);
CREATE INDEX IF NOT EXISTS failure_clears_unit ON failure_clears (serial, ts);
"""

# A verdict no retry can change: everything else (fail, timeout, desync, error, aborted)
# is a FAILURE, and CLEAR FAILURES sets it aside. The instrument page's SETTLED is the same set.
SETTLED_VERDICTS = frozenset(('pass', 'withheld', 'expected', 'not exercised', 'absent'))


def _answered(verdict, answer, test):
    """True when `answer` is something the unit said: a passing try, or a step that got it."""
    if verdict == 'pass':
        return True
    return any(isinstance(st, dict) and st.get('got') == answer for st in test.get('steps') or [])


def _fold(r, verdict, why, ts, doc):
    """One try, in time order, onto a command's record."""
    r['counts'][verdict] = r['counts'].get(verdict, 0) + 1
    r.update(last=verdict, why=why, ts=ts)
    try:
        d = json.loads(doc)
    except (TypeError, ValueError):
        return
    # MIN AND MAX STORED: the unit's range is the latest try that found one — a
    # timed-out try that never asked does not erase what an earlier one learned.
    rng = d.get('range') or (d.get('test') or {}).get('range')
    if rng and any(x is not None for x in rng):
        r['min'], r['max'] = rng[0], rng[1]
        r['range_from'] = d.get('range_from') or (d.get('test') or {}).get('range_from')
    # THE LAST VALUE THE UNIT REALLY GAVE (ROAD-3615): an answer is kept only from a try the
    # unit answered — a pass, or a fail whose reading came back. A try kept before the fix
    # carries its error text as the answer; it is no answer and never overwrites one.
    answer = d.get('answer', (d.get('test') or {}).get('answer'))
    if answer is not None and _answered(verdict, answer, d.get('test') or {}):
        r['answer'] = answer
    if d.get('tried'):
        r['tried'] = d['tried']
    # THE SDK THE LATEST TRY WAS MADE WITH (ROAD-3608): a try counts toward the panel only
    # while the SDK is the one it was judged against.
    r['sdk_hash'] = d.get('sdk_hash')
    # OUTPUTS, AS THE LATEST TRY HAD THEM: allowed to switch on, or kept off. A try
    # from before the page asked (ROAD-3607) says nothing, so the record does not guess.
    if 'allow_outputs' in d:
        r['allow_outputs'] = bool(d['allow_outputs'])
    else:
        r.pop('allow_outputs', None)


class Book:
    def __init__(self, database=None, panels=None, library=None, link_factory=None, clock=time.time, flags=None,
                 reply_s=None, try_s=None, slow=None, slow_reply_s=None, slow_try_s=None):
        self.database = database or DATABASE
        self.panels = panels                     # device_panels.PANELS
        self.library = library                   # INSTRUMENTS root
        self.link_factory = link_factory or (lambda topic: BusLink(topic).open())
        self.clock = clock
        self.flags = flags                       # red_flags.TICKETS, or None
        # the sweep's Deadline: the per-command Certify's own tunables (ROAD-3606)
        self.reply_s = reply_s or SWEEP_REPLY_S
        self.try_s = try_s or SWEEP_TRY_S
        self.slow = SWEEP_SLOW if slow is None else tuple(slow)
        self.slow_reply_s = slow_reply_s or SWEEP_SLOW_REPLY_S
        self.slow_try_s = slow_try_s or SWEEP_SLOW_TRY_S
        self.lock = threading.Lock()
        self.db = None
        self.runs = {}                           # slug -> Run in progress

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
        self.database, self.db = path, db
        return self

    def latest(self, slug):
        with self.lock:
            row = self.db.execute('SELECT doc FROM certificates WHERE slug=? ORDER BY ts DESC LIMIT 1',
                                  (slug,)).fetchone() if self.db is not None else None
        return rejudged(json.loads(row[0])) if row else None

    def untested(self, slug):
        """The test GUI for a unit with no certificate yet: what a run would test, none of it
        tried. Only ever drawn, never saved, so it proves nothing. None if there is no live panel."""
        try:
            device, frames, api, _text, _roles = self.inputs(slug)
        except ValueError:
            return None
        endpoints = (api or {}).get('endpoints') or {}
        commands = gui_commands(frames)
        tests = []
        for verb, command in commands:
            _verb, ep = find_endpoint(endpoints, verb, command)
            tests.append({'name': command, 'verb': verb, 'command': command,
                          'scpi': (ep or {}).get('scpi'), 'verdict': UNTESTED, 'steps': []})
        return {'slug': slug, 'model': device.get('model'), 'family': device.get('type'),
                'serial': device.get('serial'), 'resource': device.get('resource'),
                'verdict': UNTESTED, 'counts': {UNTESTED: len(tests)}, 'tests': tests,
                'gui_commands': [f'{v}:{c}' for v, c in commands]}

    def scpi_of(self, slug):
        """{verb:command: scpi} for the commands this unit's GUI drives; {} if it is not live."""
        try:
            _device, frames, api, _text, _roles = self.inputs(slug)
        except ValueError:
            return {}
        endpoints = (api or {}).get('endpoints') or {}
        return {f'{v}:{c}': (find_endpoint(endpoints, v, c)[1] or {}).get('scpi') for v, c in gui_commands(frames)}

    def certified(self, slug):
        """[command] whose latest result on this unit is a pass: a Certify try (or the same
        model's, as `record` shares them) or the latest certificate, whichever is newer."""
        console = self.panels.console(slug) if self.panels is not None else None
        if console is None:
            return []
        device = console[0]
        latest = {c: (r.get('ts') or 0, r.get('last')) for c, r in
                  self.record(device.get('serial'), device.get('model'), device.get('resource')).items()}
        cert = self.latest(slug) or {}
        for t in cert.get('tests') or []:
            command = t.get('command')
            if t.get('name') == command and (cert.get('finished') or 0) >= latest.get(command, (0,))[0]:
                latest[command] = (cert.get('finished') or 0, t.get('verdict'))
            # What a passing stack proved, for SDK commands the GUI may not test by name.
            if t.get('verdict') == 'pass':
                for cover in t.get('covers') or []:
                    if (cert.get('finished') or 0) >= latest.get(cover['command'], (0,))[0]:
                        latest[cover['command']] = (cert.get('finished') or 0, 'pass')
        return sorted(c for c, (_ts, verdict) in latest.items() if verdict == 'pass')

    def save(self, cert):
        with self.lock:
            self.db.execute('INSERT INTO certificates (slug, ts, verdict, serial, gui_hash, sdk_hash, doc) '
                            'VALUES (?,?,?,?,?,?,?)',
                            (cert['slug'], cert['finished'], cert['verdict'], cert.get('serial'),
                             cert.get('gui_hash'), cert.get('sdk_hash'), json.dumps(cert)))
            self.db.commit()

    def save_try(self, result):
        """One Certify try from the instrument page, kept: pass or fail, on which unit, when."""
        with self.lock:
            self.db.execute('INSERT INTO command_tries (ts, serial, model, resource, verb, command, verdict, why, doc) '
                            'VALUES (?,?,?,?,?,?,?,?,?)',
                            (result['finished'], result.get('serial'), result.get('model'), result.get('resource'),
                             result.get('verb'), result['command'], result['verdict'], result.get('why'),
                             json.dumps(result)))
            self.db.commit()

    def save_run(self, run, run_id=None):
        """THE SHMOO LOG: one CERTIFY ALL from the instrument page — every try, every value
        sent and read back, every reset — kept under its id. Saved as it goes (the page
        sends it again with the same id), so a closed tab still leaves what it did."""
        row = (run.get('started') or time.time(), run.get('finished'), run.get('serial'), run.get('model'),
               run.get('resource'), run.get('label'), run.get('summary'), json.dumps(run))
        with self.lock:
            if run_id is not None and self.db.execute('SELECT 1 FROM certify_runs WHERE id=?', (run_id,)).fetchone():
                self.db.execute('UPDATE certify_runs SET started=?, finished=?, serial=?, model=?, resource=?, '
                                'label=?, summary=?, doc=? WHERE id=?', row + (run_id,))
            else:
                run_id = self.db.execute('INSERT INTO certify_runs (started, finished, serial, model, resource, '
                                         'label, summary, doc) VALUES (?,?,?,?,?,?,?,?)', row).lastrowid
            self.db.commit()
        return run_id

    def shmoo_runs(self, serial, limit=20, model=None, resource=None):
        """[{id, started, finished, label, summary}] — this unit's CERTIFY ALL logs, newest first."""
        where, args = unit_where(serial, model, resource)
        with self.lock:
            rows = self.db.execute(f'SELECT id, started, finished, label, summary FROM certify_runs WHERE {where} '
                                   'ORDER BY started DESC LIMIT ?', args + (limit,)).fetchall()
        return [dict(zip(('id', 'started', 'finished', 'label', 'summary'), r)) for r in rows]

    def run_log(self, run_id):
        with self.lock:
            row = self.db.execute('SELECT doc FROM certify_runs WHERE id=?', (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def clear_failures(self, serial, model=None, resource=None):
        """CLEAR FAILURES (owner, 2026-11-11): every failed try this unit has had so far is set
        aside — kept in the book, never deleted, but no longer its record: a command whose
        tries were all failures reads "never certified" again, one that passed before its
        failures reads its pass. Returns how many tries were set aside."""
        where, args = unit_where(serial, model, resource)
        settled = tuple(SETTLED_VERDICTS)
        now = self.clock()
        with self.lock:
            hidden = self.db.execute(
                f'SELECT COUNT(*) FROM command_tries WHERE {where} AND ts <= ? '
                f'AND verdict NOT IN ({",".join("?" * len(settled))})', args + (now,) + settled).fetchone()[0]
            self.db.execute('INSERT INTO failure_clears (ts, serial, model, resource) VALUES (?,?,?,?)',
                            (now, serial, model, resource))
            self.db.commit()
        return hidden

    def cleared_at(self, serial, model=None, resource=None):
        """When this unit's failures were last cleared (0: never)."""
        where, args = unit_where(serial, model, resource)
        with self.lock:
            row = self.db.execute(f'SELECT MAX(ts) FROM failure_clears WHERE {where}', args).fetchone()
        return (row and row[0]) or 0

    def tries(self, serial, command, model=None, resource=None):
        """{verdict: n} of every try this unit has had of this command (failures cleared before excepted)."""
        where, args = unit_where(serial, model, resource)
        cleared = self.cleared_at(serial, model, resource)
        with self.lock:
            rows = self.db.execute(f'SELECT verdict, ts FROM command_tries WHERE {where} AND command=?',
                                   args + (command,)).fetchall()
        out = {}
        for verdict, ts in rows:
            if verdict in SETTLED_VERDICTS or ts > cleared:
                out[verdict] = out.get(verdict, 0) + 1
        return out

    def record(self, serial, model=None, resource=None):
        """{command: {last, why, ts, counts, allow_outputs}} — every command this unit has been tried on,
        its latest verdict first: what the instrument page's status column shows.

        THE SAME MODEL SHARES (owner 2026-11-07): a command THIS unit has never been tried on
        takes the latest result of another unit of the same model, marked `inherited`
        ({serial, resource} of that unit) — it counts as certified the same way. This unit's
        own tries always win, and one try of its own replaces the inherited result."""
        if anonymous(serial):
            where, args = unit_where(serial, model, resource)
        else:
            where, args = 'serial IS ? AND (? IS NULL OR model=?)', (serial, model, model)
        # CLEAR FAILURES: a failure from before this unit's last clear is not its record —
        # nor is another unit's, shown here as inherited.
        cleared = self.cleared_at(serial, model, resource)
        kept = lambda verdict, ts: verdict in SETTLED_VERDICTS or ts > cleared  # noqa: E731
        with self.lock:
            rows = self.db.execute(
                f'SELECT command, verdict, why, ts, doc FROM command_tries WHERE {where} '
                'ORDER BY ts', args).fetchall()
            others = self.db.execute(
                f'SELECT command, verdict, why, ts, doc, serial, resource FROM command_tries '
                f'WHERE model IS ? AND NOT ({where}) ORDER BY ts', (model,) + args).fetchall() if model else []
        out = {}
        rows = [r for r in rows if kept(r[1], r[3])]
        others = [r for r in others if kept(r[1], r[3])]
        for command, verdict, why, ts, doc in rows:
            _fold(out.setdefault(command, {'counts': {}}), verdict, why, ts, doc)
        # the other units of this model, each kept apart; the one tried most recently gives the result
        theirs = {}
        for command, verdict, why, ts, doc, unit_serial, unit_resource in others:
            if command in out:
                continue
            per = theirs.setdefault(command, {})
            r = per.setdefault((unit_serial, unit_resource), {'counts': {}})
            _fold(r, verdict, why, ts, doc)
            r['inherited'] = {'serial': unit_serial, 'resource': unit_resource}
        for command, per in theirs.items():
            out[command] = max(per.values(), key=lambda r: r['ts'])
        return out

    def inputs(self, slug):
        """(device, frames, api, api_text, roles) for a live VISA panel, or raises ValueError why not."""
        console = self.panels.console(slug) if self.panels is not None else None
        if console is None:
            raise ValueError(f'no live panel {slug!r}')
        device, frames = console
        if not is_instrument(device):
            raise ValueError(f'{slug} is not a VISA instrument')
        path = api_path(self.library, device)
        if path is None:
            raise ValueError(f"no SDK for {device.get('type')}/{device.get('model')} in the instrument library")
        with open(path, encoding='utf-8') as fh:
            text = fh.read()
        # the roles come from the device's BIM part (device.part, ROAD-3565); the family's
        # thing.json is the fallback for a panel presented before parts were named
        roles = bim_part.roles(device.get('part')) or roles_of(self.library, device.get('type'))
        return device, frames, json.loads(text), text, roles

    def status(self, slug):
        """{verdict, valid, why, ts, running?} — what the shell's gate reads."""
        run = self.runs.get(slug)
        if run is not None:
            return {'slug': slug, 'valid': False, 'running': True, 'progress': dict(run.progress),
                    'tests': [dict(t) for t in run.tests],
                    'why': 'being certified now'}
        cert = self.latest(slug)
        console = self.panels.console(slug) if self.panels is not None else None
        if console is not None and is_instrument(console[0]) and declared_of(self.library, console[0]):
            return {'slug': slug, 'valid': True, 'verdict': 'declared', 'unlocked_by': 'declared',
                    'rule': 'declared listen-only on its sheet',
                    'note': 'listen-only, declared on its sheet — answers nothing, so there is nothing to test'}
        try:
            device, frames, _api, text, _roles = self.inputs(slug)
        except ValueError as err:
            return {'slug': slug, 'valid': False, 'why': str(err), 'verdict': (cert or {}).get('verdict')}
        sdk = hashlib.sha256(text.encode()).hexdigest()[:16]
        if cert is None:
            out, why = {'slug': slug, 'verdict': None}, 'never certified'
        else:
            out = {'slug': slug, 'verdict': cert['verdict'], 'ts': cert.get('finished'), 'counts': cert.get('counts'),
                   'tests': [dict(t) for t in cert.get('tests') or []],
                   'aborted': cert.get('aborted')}
            why = self.certificate_why(cert, device, frames, sdk)
        if why is None:
            out.update(valid=True, unlocked_by='certificate',
                       rule=f"the whole-GUI certificate ({cert['verdict']}) of this unit, this GUI and this SDK, "
                            f'under {VALID_DAYS:g} days old')
            return out
        # EVERY COMMAND CERTIFIED ON THE PAGE COUNTS TOO (ROAD-3608, owner: always do both).
        tries_why = self.tries_why(device, frames, sdk)
        if tries_why is None:
            out.update(valid=True, unlocked_by='command tries', certificate_why=why,
                       rule=f'every command this panel drives passed its own Certify try on this unit, '
                            f'with this SDK, under {VALID_DAYS:g} days old')
            return out
        out.update(valid=False, why=why, tries_why=tries_why)
        return out

    def tries_why(self, device, frames, sdk):
        """None when every command the panel drives (gui_commands) has a passing latest Certify
        try on this unit (or, as `record` shares them, on another unit of the exact same model),
        under VALID_DAYS old, made with this SDK (`sdk_hash` kept on the try); else why not."""
        commands = sorted({c for _v, c in gui_commands(frames)})
        if not commands:
            return 'the panel drives no command'
        record = self.record(device.get('serial'), device.get('model'), device.get('resource'))
        now, short = self.clock(), {}
        for command in commands:
            r = record.get(command)
            if not r:
                short.setdefault('never tried', []).append(command)
            elif r.get('last') == 'withheld' and 'energise' not in str(r.get('why') or ''):
                continue   # withheld by policy (calibration, security, …): nothing it could earn — not a gap
            elif r.get('last') != 'pass':
                short.setdefault(f"last try {r.get('last')}", []).append(command)
            elif now - (r.get('ts') or 0) > VALID_DAYS * 86400:
                short.setdefault(f'older than {VALID_DAYS:g} days', []).append(command)
            elif r.get('sdk_hash') != sdk:
                short.setdefault('tried with another SDK' if r.get('sdk_hash') else 'tried before the SDK was kept',
                                 []).append(command)
        if not short:
            return None
        n = sum(len(v) for v in short.values())
        return (f'{n} of {len(commands)} panel commands not certified by their own try — '
                + '; '.join(f"{k}: {', '.join(v[:4])}{' …' if len(v) > 4 else ''}" for k, v in short.items()))

    def certificate_why(self, cert, device, frames, sdk):
        """None when the latest whole-GUI certificate unlocks the panel; else why not."""
        why = None
        if cert['verdict'] not in UNLOCK:
            why = f"the last certificate {cert['verdict']}"
        elif str(device.get('serial') or '') != str(cert.get('serial') or ''):
            why = 'a different unit than the one certified'
        elif gui_hash(gui_commands(frames)) != cert.get('gui_hash'):
            why = 'the GUI changed since it was certified'
        elif sdk != cert.get('sdk_hash'):
            why = 'the SDK changed since it was certified'
        elif self.clock() - (cert.get('finished') or 0) > VALID_DAYS * 86400:
            why = f'older than {VALID_DAYS:g} days'
        return why

    def slug_of(self, model, serial, resource=None):
        """The live panel's key for this unit, or None."""
        if self.panels is None:
            return None
        with self.panels.lock:
            devices = dict(self.panels.devices)
        for key, d in devices.items():
            if str(d.get('model') or '') != str(model or ''):
                continue
            if resource and d.get('resource'):
                if str(d.get('resource')) == str(resource):
                    return key
            elif str(d.get('serial') or '') == str(serial or '') and not anonymous(serial):
                return key
        return None

    def start(self, slug, allow_outputs=False, retry=None, edits=None):
        """Begin a certification in the background. Returns (status, error).

        `retry` (['set:Set_Am_State', …]) tries just those tests again, with the person's
        `edits` ({key: {before, values, min, max}}), merged into the latest certificate —
        which must still be of this unit, this GUI and this SDK."""
        if slug in self.runs:
            return self.status(slug), None
        try:
            device, frames, api, text, roles = self.inputs(slug)
        except ValueError as err:
            return None, str(err)
        if declared_of(self.library, device):
            return None, f'{slug} is listen-only, declared on its sheet — it answers nothing, so it is not tested'
        previous, only = None, None
        commands = gui_commands(frames)
        clean, err = clean_edits(edits, commands, (api or {}).get('endpoints') or {}, allow_outputs)
        if err:
            return None, err
        if retry or clean:
            previous = self.latest(slug)
            if previous is None:                 # a stopped run's answers stand: it can be finished
                return None, 'there is no certificate to try again: test the whole GUI'
            if str(previous.get('serial') or '') != str(device.get('serial') or '') \
                    or previous.get('gui_hash') != gui_hash(commands) \
                    or previous.get('sdk_hash') != hashlib.sha256(text.encode()).hexdigest()[:16]:
                return None, 'the unit, the GUI or the SDK changed since that certificate: test the whole GUI'
            only = set(str(k) for k in (retry or [])) | set(clean)
            unknown = only - {f'{v}:{c}' for v, c in commands}
            if unknown:
                return None, f"not commands this GUI drives: {', '.join(sorted(unknown))}"

        def work():
            link = None
            try:
                link = self.link_factory(device['write_topic'])
                # NO REPLY IS HUNG, as for one Certify: a unit that stops answering ends the
                # run `aborted` within one reply limit, not 80 s per command left to ask.
                run.link = Deadline(link, self.reply_s, self.try_s, self.clock, slow=self.slow,
                                    slow_reply_s=self.slow_reply_s, per_test=True, slow_try_s=self.slow_try_s)
                cert = run.run()
                self.save(cert)
                self.flag(cert)
            except Exception as err:             # noqa: BLE001 — a run that could not finish says so
                # Not `failed`: nothing about the unit was proven either way.
                run.merge()                      # a stopped retry keeps what was already proven
                run.cert.update({'finished': self.clock(), 'verdict': 'aborted', 'tests': run.tests,
                                 'aborted': f'{type(err).__name__}: {err}'})
                self.save(run.cert)
                self.flag(run.cert)
            finally:
                self.runs.pop(slug, None)
                if link is not None and hasattr(link, 'close'):
                    link.close()

        run = Run(slug, device, frames, api, roles, None, allow_outputs=allow_outputs, clock=self.clock,
                  api_text=text, only=only, edits=clean, previous=previous)
        self.runs[slug] = run
        threading.Thread(target=work, name=f'certify-{slug}', daemon=True).start()
        return self.status(slug), None

    def flag(self, cert):
        if self.flags is None:
            return
        device = f"visa/{cert.get('family')}/{cert.get('model')}/{cert.get('slug')}"
        if cert.get('aborted'):
            self.flags.flag(device, cert.get('resource'), 'CERTIFICATE',
                            {'kind': 'failed', 'code': 'gui_certificate_aborted',
                             'why': f"GUI certificate aborted: {cert['aborted']}",
                             'elapsed_ms': 0})
        for t in cert.get('tests') or []:
            if t.get('verdict') in ('fail', 'failed', 'timeout', 'aborted', 'bad'):
                self.flags.flag(device, cert.get('resource'), t.get('scpi') or t.get('command') or t.get('name') or 'unknown',
                                {'kind': 'failed', 'code': 'gui_certificate_failed',
                                 'why': f"GUI certificate: {t.get('name', 'test')} — {t.get('why', '')}",
                                 'elapsed_ms': sum(int(s.get('ms') or 0) for s in t.get('steps') or [])})
