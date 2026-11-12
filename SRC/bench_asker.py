# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🧪 The Tests pages ask their units — only while open, one exchange at a time, through the gate.

Tests → Power, Digital Multimeter, Oscilloscope, Spectrum Analyzer and Generators
drew instruments that nothing asked (ROAD-3674, ROAD-3676): their frames published
`APK.audio/Tests/…` topics no program drives, and the Power tables showed the last
thing anybody else had happened to ask. The owner's rule (2026-11-09) is that the
bench is SILENT unless something asked, and that an open panel asks for its data.

THE PAGE SAYS IT IS OPEN. A frame that declares `panel_open_topic` publishes
`{"at": <epoch s>}` there every few seconds while it is on screen (OS bus-panels.js
`OS.startPanelOpen`): `…/Protocols/test-bench/incoming/open/<Page>`. A page not heard
for `open_fresh_s` is closed, and nothing is asked for it. Nothing here runs on a
timer of its own.

WHAT IT ASKS. config.ini `[bench_asker] page.<Page> = <Family>:<read>+<read>, …` names
the reads per family, by the model's own `.komand` name — `module_settings` on a
66000A module, `Measure_All` on a 6060B. A read is asked of a unit only if

  - the unit is presenting itself, `connected`, reachable, verified within the
    trust window (unreachable is dead; nothing unverified for 5 min is trusted),
  - its model's table has it as a `nab`, not `unverified`, with no `<argument>`,
    every `;` part a query, and nothing that triggers, clears, dumps or calibrates
    (the panel-live rule, OS.PANEL_LIVE_NEVER),
  - and it is asked ONE PLAIN QUERY PER EXCHANGE: a read the table stacks
    (`VOLT?;:CURR?;…`) is split into its parts, and each part is asked alone, and
    only if that model ANSWERED IT ALONE on the bench (nab_known ok=1, the
    qualification table — memory grab-from-qualified-singles). A part never
    qualified is not asked at all; a part that draws a -1xx command error is
    never asked again (a loser — the GPIB golden rule).

STACKS ARE NOT SENT (2026-11-11). The first build asked `module_settings`
whole; at 01:57 UTC that stack drew write error 15 from the 66000A at GPIB 30, and
from then on the eight modules and the scopes behind the same E5810 stopped
answering. The 66000A's stacks are suspect (the SCPI audit found them broken),
so nothing here sends a `;`.

ONE EXCHANGE AT A TIME, ACROSS EVERYTHING. The eight 66000A modules are one GPIB
address behind one gateway (memory mainframe-modules-share-gpib), and the scopes,
loads and router share that gateway too. So this asker holds at most ONE exchange in
flight, whichever page and unit, and the next waits for that one's `/Reply` (or
`patience_s`) and then `gap_s`. Every exchange is a request to the capture
recorder's per-unit gate (capture_store.write_to), carrying its own correlation id.

THE CONTROLS (ROAD-3675). Tests → Power's controls publish to
`…/test-bench/Device/<Group>/Control/<Name>`, and this turns each press into the
units' own SCPI — named `set` commands of the model's `.komand` table and ONLY the
ones in ALLOWED_SETS, value checked against the arg and the model's domains. A gang
write that any member cannot take is refused whole: half a gang moved is a bench the
operator did not ask for. Every write is followed by the read that shows it, and a
press is PROVEN only when every unit's `/Reply` came back clean and the read-back
says the asked value (memory haze-until-proven). Each group publishes
`…/Device/<Group>/usable` {ok, label, why, at}: not proven, its controls wear the
haze (frameLayout/oaHaze.js). A retained press, or a press while the page is closed,
is ignored: replaying last night's "OUTPUT ON" when the server restarts would switch
eight outputs.

Tunables in config.ini [bench_asker]; APKOS_BENCH_ASKER_<KEY> wins.
"""

import configparser
import itertools
import json
import math
import os
import re
import threading
import time
from collections import deque

import bus
import os_topics

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_BENCH_ASKER_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('bench_asker', key, fallback=fallback)


OPEN_FRESH_S = float(_setting('open_fresh_s', '12'))
GAP_S = float(_setting('gap_s', '1.0'))
PATIENCE_S = float(_setting('patience_s', '30'))
BACKOFF_S = float(_setting('backoff_s', '120'))
TRUST_S = float(_setting('trust_s', '300'))
USABLE_EVERY_S = float(_setting('usable_every_s', '5'))
TICK_S = 0.2


def pages_from(config):
    """{page: [(family, [read, …]), …]} from `page.<Page> = Family:read+read, …`."""
    pages = {}
    if not config.has_section('bench_asker'):
        return pages
    for key, value in config.items('bench_asker'):
        if not key.startswith('page.'):
            continue
        page = key[len('page.'):]
        wants = []
        for part in value.split(','):
            family, _, reads = part.strip().partition(':')
            if family and reads:
                wants.append((family.strip(), [r.strip() for r in reads.split('+') if r.strip()]))
        if wants:
            pages[page] = wants
    return pages


def _case_preserving(config):
    config.optionxform = str
    config.read(os.path.join(_HERE, 'config.ini'))
    return config


PAGES = pages_from(_case_preserving(configparser.ConfigParser()))

DEVICE_ROOT = f'{os_topics.PROTOCOLS_ROOT}/visa/Device'
OPEN_PREFIX = os_topics.test_bench('incoming', 'open') + '/'
CONTROL_PREFIX = os_topics.test_bench('Device') + '/'
STATUS_TOPIC = os_topics.test_bench('Status')

# Never asked unbidden, by whole keyword's start — the OS panel-live rule
# (bus-panels.js OS.PANEL_LIVE_NEVER), so a page and a panel agree what is safe.
NEVER_ASK = re.compile(r'\*(TST|RST|CLS|ESR|OPC|WAI|TRG|LRN)|(^|[:;])(INIT|ABOR|FETC|EVEN|ERR|CAL|DATA|HCOP|SDUM|IMAG|CURV|TRAC|WAV)',
                       re.I)
# A LOSER is an SCPI command error, -100…-199, and nothing else (CAPTURE.Recorder
# askers/mod.rs is_loser): +550, -2xx, -4xx are the unit's state — back off, ask again.
COMMAND_ERROR = re.compile(r'(?<![0-9+])-1\d\d\b')
# A 34401A on RS-232 in LOCAL measures nothing (+550) until told SYST:REM (askers/mod.rs).
IN_LOCAL = re.compile(r'\+550\b|not allowed in local', re.I)
REMOTE_EVERY_S = 60.0

# The only `set` commands a Tests control may send, by the model table's own name.
# An allowlist, never a blocklist (memory gui-certificates): output, input, mode
# and the level setpoints — nothing that calibrates, stores, resets or networks.
ALLOWED_SETS = frozenset({
    'Set_Voltage', 'Set_Current', 'Set_Output',                  # 6610xA modules
    'Set_Mode', 'Set_Inp',                                       # 6060B
    'Set_Current_Level', 'Set_Voltage_Level', 'Set_Resistance_Level',
})
# The page's controls, by group and name -> what each is. The Power page's own
# vocabulary: a wire constant, like a topic leaf, not a list of devices.
SUPPLY_GROUP = 'Power-Supplies'
LOAD_GROUPS = ('Load-1', 'Load-2')
LOAD_SETPOINTS = {'CURR': ('Set_Current_Level', 'Get_Curr', 'A'),
                  'VOLT': ('Set_Voltage_Level', 'Get_Volt', 'V'),
                  'RES': ('Set_Resistance_Level', 'Get_Res', 'Ohm')}


def short_form(part):
    """`:MEASure:VOLTage?` -> `MEAS:VOLT?`, the spelling nab_known keeps (without its colon)."""
    out = []
    for word in part.strip().lstrip(':').split(':'):
        head = ''.join(c for c in word if c.isupper() or c.isdigit() or c in '*?')
        out.append(head or word.upper())
    return ':'.join(out)


def pure_query(scpi):
    """Is this SCPI only queries, with no argument left to fill and nothing that acts?"""
    scpi = str(scpi or '')
    if not scpi or '<' in scpi or NEVER_ASK.search(scpi):
        return False
    return all(p.strip().endswith('?') for p in scpi.split(';'))


def _num(value):
    try:
        n = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _bool(value):
    if isinstance(value, bool):
        return value
    text = str(value).strip().upper()
    if text in ('1', 'ON', 'TRUE', '+1'):
        return True
    if text in ('0', 'OFF', 'FALSE', '+0'):
        return False
    n = _num(text)
    return None if n is None else n != 0


def _age(seconds):
    if seconds is None:
        return '—'
    if seconds < 90:
        return f'{int(seconds)} s ago'
    if seconds < 5400:
        return f'{int(seconds // 60)} min ago'
    return f'{seconds / 3600:.1f} h ago'


def _press_value(payload):
    """The value a frame widget published: `{value, full_id, …}` or a bare JSON value."""
    try:
        doc = json.loads(payload)
    except (TypeError, ValueError):
        return payload.decode('utf-8', 'replace') if isinstance(payload, (bytes, bytearray)) else payload
    return doc.get('value') if isinstance(doc, dict) else doc


class Library:
    """The models' own tables: `.komand` verbs and `.api.json` domains, read once."""

    def __init__(self, root=None):
        self.root = root
        self._komand = {}
        self._domains = {}

    def _root(self):
        if self.root is None:
            import os_roots
            self.root = os_roots.komand_library()
        return self.root

    def _file(self, model, suffix):
        root = self._root()
        if not os.path.isdir(root):
            return None
        for family in sorted(os.listdir(root)):
            path = os.path.join(root, family, model, f'{model}{suffix}')
            if os.path.isfile(path):
                return path
        return None

    def _load(self, model, suffix):
        path = self._file(model, suffix)
        if not path:
            return {}
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            return {}
        return doc if isinstance(doc, dict) else {}

    def komand(self, model):
        if model not in self._komand:
            self._komand[model] = self._load(model, '.komand')
        return self._komand[model]

    def domains(self, model):
        if model not in self._domains:
            self._domains[model] = self._load(model, '.api.json').get('domains') or {}
        return self._domains[model]

    def entry(self, model, verb, name):
        got = (self.komand(model).get(verb) or {}).get(name)
        return got if isinstance(got, dict) else None


class Asker:
    """Every open page's reads, every control press, and the one exchange in flight."""

    def __init__(self, clock=time.time, publish=None, write_to=None, library=None, pages=None,
                 refused=None, on_reading=None, qualified=None):
        self.clock = clock
        self.publish = publish
        self.write_to = write_to
        self.library = library or Library()
        self.pages = PAGES if pages is None else pages
        self.refused = refused or (lambda model: set())
        self.qualified = qualified or (lambda model: set())
        self.on_reading = on_reading or (lambda *a, **k: None)
        self.lock = threading.RLock()
        self.units = {}            # (family, model, dev) -> presence document
        self.opened = {}           # page -> last heard open (epoch s)
        self.inflight = None       # {id, device, family, model, dev, command, read, sent, job}
        self.next_at = 0.0
        self.turn = {}             # page -> round-robin index
        self.results = {}          # (family, model, dev, read) -> {value, fields, at, error, asked}
        self.losers = set()        # (model, read): a -1xx answer, never asked again
        self.backoff = {}          # (address, read) -> until: siblings on one GPIB address rest together
        self.remote_due = {}       # key -> the model's own go-remote, due before its next read
        self.remote_at = {}        # key -> when it was last sent (at most once a minute)
        self.jobs = deque()        # control jobs, before any read
        self.linked = False        # nothing is ganged until someone links it on the page
        self.usable = {}           # group -> {ok, label, why, at}
        self.proofs = {}           # group -> {devices, at, said}
        self.ids = itertools.count(1)
        self.asked = self.answered = self.refusals = 0
        self.note = 'not started'
        self.last_usable = 0.0
        self._sent_tables = {}
        for group in (SUPPLY_GROUP,) + LOAD_GROUPS:
            self.usable[group] = {'ok': False, 'label': 'NOT CONNECTED',
                                  'why': 'No press on these controls has been proven by the units yet.', 'at': self.clock()}

    # ------------------------------------------------------------ the bus
    def on_message(self, topic, payload, retained=False):
        now = self.clock()
        if topic.startswith(OPEN_PREFIX):
            page = topic[len(OPEN_PREFIX):]
            if page in self.pages and not retained:
                with self.lock:
                    self.opened[page] = now
            return
        if topic.startswith(CONTROL_PREFIX) and '/Control/' in topic:
            if retained:
                return                             # yesterday's press is not a press
            group, _, name = topic[len(CONTROL_PREFIX):].partition('/Control/')
            return self.press(group, name, _press_value(payload))
        if not topic.startswith(DEVICE_ROOT + '/'):
            return
        parts = topic[len(DEVICE_ROOT) + 1:].split('/')
        if len(parts) == 3:
            try:
                doc = json.loads(payload)
            except (TypeError, ValueError):
                return
            if isinstance(doc, dict):
                with self.lock:
                    self.units[tuple(parts)] = doc
            return
        if len(parts) == 4 and parts[3] == 'Reply':
            try:
                env = json.loads(payload)
            except (TypeError, ValueError):
                return
            if isinstance(env, dict):
                self._reply(tuple(parts[:3]), env)

    # ------------------------------------------------------------ who is alive
    def alive(self, key, now=None):
        """(ok, why) — presenting, connected, reachable and verified within the trust window."""
        now = self.clock() if now is None else now
        doc = self.units.get(key)
        if not doc:
            return False, 'not presenting itself on the bus'
        if _num(doc.get('connected')) != 1 or _num(doc.get('reachable')) == 0:
            return False, 'not reachable'
        verified = _num(doc.get('verified_at'))
        if not verified or now - verified > TRUST_S:
            return False, f'not verified for {_age(now - verified) if verified else "ever"}'
        return True, ''

    def members(self, family, now=None):
        """The live units of one family, sorted by their device (slot order on a mainframe)."""
        def order(key):
            tail = key[2].rsplit('-', 1)
            return (tail[0], int(tail[1]) if len(tail) == 2 and tail[1].isdigit() else -1, key[1])
        keys = sorted((k for k in self.units if k[0] == family), key=order)
        return [k for k in keys if self.alive(k, now)[0]]

    def address(self, key):
        """The one GPIB address a unit answers on: the 66000A's modules (`gpib7,30,N`) are
        secondaries of one, so a mainframe that does not answer rests all of them at once
        (memory mainframe-modules-share-gpib) rather than costing a timeout per module."""
        resource = str((self.units.get(key) or {}).get('resource') or '')
        m = re.search(r'^(.*gpib\d+,\d+),\d+(::INSTR)?$', resource, re.I)
        return m.group(1) if m else (resource or key[2])

    def is_open(self, page, now=None):
        now = self.clock() if now is None else now
        return now - self.opened.get(page, -1e18) <= OPEN_FRESH_S

    # ------------------------------------------------------------ what may be asked
    def askable(self, model, read):
        """(scpi, returns) when this read may be asked of this model unbidden, else (None, why)."""
        entry = self.library.entry(model, 'nab', read)
        if entry is None:
            return None, f'{model} has no read named {read}'
        if entry.get('unverified'):
            return None, f'{read} is unverified on {model}'
        scpi = str(entry.get('scpi') or '')
        if not pure_query(scpi):
            return None, f'{read} is not a pure query ({scpi})'
        if (model, read) in self.losers:
            return None, f'{model} refused {read} with a command error'
        refused = self.refused(model) or set()
        bad = [p for p in scpi.split(';') if short_form(p) in refused]
        if bad:
            return None, f'{model} refused {short_form(bad[0])} when it was qualified'
        return scpi, entry.get('returns') or {}

    def singles(self, model, read):
        """([(part, field)], why): each part of an askable read that this model answered ALONE.

        `field` is the part's field from the table's `returns` ({name, unit}), or None
        for a one-part read. Nothing unqualified is asked: an empty list says why."""
        scpi, returns = self.askable(model, read)
        if scpi is None:
            return [], returns
        fields = (returns or {}).get('fields') or []
        parts = [p.strip() for p in scpi.split(';')]
        ok = self.qualified(model) or set()
        out, skipped = [], []
        for i, part in enumerate(parts):
            if (model, short_form(part)) in self.losers:
                skipped.append(short_form(part))
                continue
            if short_form(part) not in ok:
                skipped.append(short_form(part))
                continue
            field = fields[i] if len(parts) > 1 and i < len(fields) else None
            out.append((':' + part.lstrip(':') if len(parts) > 1 and i > 0 else part, field))
        why = f'not qualified alone on {model}: {", ".join(skipped)}' if skipped else ''
        return out, why

    def part_for(self, model, read, field_name):
        """The single qualified query that reads one field (or a one-part read), else None."""
        got, _ = self.singles(model, read)
        for part, field in got:
            if field_name is None or (field and field.get('name') == field_name):
                return part, field
        return None

    def go_remote(self, model):
        """The model's own go-remote `do` (SYST:REM on a 34401A), or None (askers/mod.rs remote_command)."""
        for entry in (self.library.komand(model).get('do') or {}).values():
            if not isinstance(entry, dict) or entry.get('args'):
                continue
            scpi = str(entry.get('scpiFast') or entry.get('scpi') or '').strip()
            if short_form(scpi) in ('SYST:REM', 'SYSTEM:REMOTE'):
                return scpi
        return None

    def page_reads(self, page, now=None):
        """Every (key, read, single query, field) the open page would ask now, in order."""
        now = self.clock() if now is None else now
        out = []
        for family, reads in self.pages.get(page, []):
            for key in self.members(family, now):
                if self.backoff.get(self.address(key), 0) > now:
                    continue
                for read in reads:
                    for part, field in self.singles(key[1], read)[0]:
                        out.append((key, read, part, field))
        return out

    # ------------------------------------------------------------ one exchange
    def tick(self, now=None):
        """Send the next exchange if none is in flight and the gap has passed. Never raises."""
        now = self.clock() if now is None else now
        with self.lock:
            if self.inflight is not None:
                if now - self.inflight['sent'] <= PATIENCE_S:
                    return None
                self._settle(self.inflight, None, f'no answer in {int(PATIENCE_S)} s', now)
            if now < self.next_at:
                return None
            if self.jobs:
                return self._next_job_step(now)
            for key, command in list(self.remote_due.items()):
                del self.remote_due[key]
                if self.alive(key, now)[0] and now - self.remote_at.get(key, -1e18) >= REMOTE_EVERY_S:
                    self.remote_at[key] = now
                    return self._send(key, command, now=now)
            for page in sorted(self.pages):
                if not self.is_open(page, now):
                    continue
                reads = self.page_reads(page, now)
                if not reads:
                    continue
                i = self.turn.get(page, 0) % len(reads)
                self.turn[page] = i + 1
                key, read, part, field = reads[i]
                return self._send(key, part, read=read, field=field, now=now)
        return None

    def _send(self, key, command, read=None, field=None, job=None, now=None):
        if ';' in command:                             # one plain query per exchange, always
            raise ValueError(f'a stack is never sent: {command}')
        now = self.clock() if now is None else now
        ident = f'test-bench-{os.getpid()}-{next(self.ids)}'
        device = f'visa/{key[0]}/{key[1]}/{key[2]}'
        self.inflight = {'id': ident, 'key': key, 'command': command, 'read': read,
                         'field': field, 'sent': now, 'job': job}
        self.asked += 1
        if self.write_to and self.publish:
            topic, payload = self.write_to(device, command, 'test-bench', PATIENCE_S, correlation_id=ident)
            self.publish(topic, payload, False)
        return self.inflight

    def _reply(self, key, env):
        with self.lock:
            sent = self.inflight
            if sent is None or sent['key'] != key:
                return
            theirs = env.get('correlation_id')
            if theirs is not None and str(theirs) != sent['id']:
                return
            if theirs is None and str(env.get('command', '')).strip() != sent['command']:
                return
            error = env.get('error')
            said = [str(e) for e in env.get('instrument_errors') or [] if e]
            if error or said:
                error = '; '.join([str(error)] * bool(error) + said)
            raw = env.get('raw')
            self._settle(sent, raw, error or None, self.clock())

    def _settle(self, sent, raw, error, now):
        self.inflight = None
        self.next_at = now + GAP_S
        key, read = sent['key'], sent['read']
        if error is None:
            self.answered += 1
        else:
            self.refusals += 1
        if read:
            self._record(key, read, sent['command'], sent['field'], raw, error, now)
        job = sent['job']
        if job is not None:
            job['said'].append((key, sent['command'], read, raw, error))
            if error:
                job['failed'] = f'{key[1]} {key[2]} answered {sent["command"]} with {error}'
                job['steps'].clear()                 # the rest of a failed press is not sent
                if job in self.jobs:
                    self.jobs.remove(job)
            if job['failed'] or not job['steps']:
                self._prove(job, now)

    def _record(self, key, read, command, field, raw, error, now):
        """One single's answer, folded into its read: a field of a split stack, or the value."""
        result = self.results.setdefault((key[0], key[1], key[2], read),
                                         {'command': command, 'value': None, 'fields': {}, 'at': now, 'error': None})
        result['command'], result['at'], result['error'] = command, now, error
        if error:
            if COMMAND_ERROR.search(error):
                self.losers.add((key[1], short_form(command)))
            elif IN_LOCAL.search(error) and self.go_remote(key[1]):
                self.remote_due[key] = self.go_remote(key[1])
            else:
                # A unit that did not answer rests WHOLE, with every unit on its GPIB address.
                self.backoff[self.address(key)] = now + BACKOFF_S
        elif raw is not None:
            text = str(raw).strip()
            if field and field.get('name'):
                result['fields'][field['name']] = (text, field.get('unit') or '')
                self.on_reading(key[0], key[1], key[2], f'{read}/{field["name"]}', text, field.get('unit') or '', now)
            else:
                result['value'] = text
                self.on_reading(key[0], key[1], key[2], read, text, '', now)
        self._trend(key, read, result, now)

    def _trend(self, key, read, result, now):
        """The plot's points: each supply's and load's power, as it was just measured."""
        if self.publish is None or result['error']:
            return
        f = result['fields']
        watts = None
        if key[0] == 'Power' and 'meas_voltage' in f and 'meas_current' in f:
            v, a = _num(f['meas_voltage'][0]), _num(f['meas_current'][0])
            watts = v * a if v is not None and a is not None else None
        elif key[0] == 'Load' and 'power' in f:
            watts = _num(f['power'][0])
        if watts is None:
            return
        topic = os_topics.test_bench('Device', key[0], key[1], key[2], 'power_w')
        self.publish(topic, json.dumps({'value': round(watts, 6) + 0.0, 'unit': 'W',
                                        'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now))}), False)

    # ------------------------------------------------------------ the controls
    def press(self, group, name, value):
        """A control press from Tests → Power: queue the units' SCPI, or say why not."""
        now = self.clock()
        with self.lock:
            if not self.is_open('Power', now):
                return self._refuse(group, 'Tests → Power is not open: a press from a closed page is not sent.')
            if group == SUPPLY_GROUP:
                return self._press_supplies(name, value, now)
            if group in LOAD_GROUPS:
                return self._press_load(group, name, value, now)
            return None

    def _refuse(self, group, why, label='NOT SENT'):
        if group in self.usable:
            self.usable[group] = {'ok': False, 'label': label, 'why': why, 'at': self.clock()}
            self._publish_usable(group)
        return {'refused': why}

    def _fill(self, model, name, value):
        """The SCPI for one allowed `set` of this model with this value, or (None, why)."""
        if name not in ALLOWED_SETS:
            return None, f'{name} is not an allowed command'
        entry = self.library.entry(model, 'set', name)
        if entry is None or entry.get('unverified'):
            return None, f'{model} has no verified {name}'
        scpi = str(entry.get('scpi') or '')
        arg = entry.get('arg') or {}
        kind = arg.get('kind')
        if kind == 'bool':
            on = _bool(value)
            if on is None:
                return None, f'{value!r} is not on or off'
            values = arg.get('values') or ['OFF', 'ON']
            text = values[1] if on else values[0]
        elif kind == 'enum':
            text = str(value or '').strip().upper()
            if text not in [str(v).upper() for v in arg.get('values') or []]:
                return None, f'{value!r} is not one of {", ".join(arg.get("values") or [])}'
        elif kind == 'numeric':
            n = _num(value)
            if n is None or n < 0:
                return None, f'{value!r} is not a level these units take'
            text = f'{n:.6g}'
        else:
            return None, f'{name} takes an argument of a kind this page does not send'
        filled = re.sub(r'<[^>]+>', text, scpi, count=1)
        if '<' in filled or '?' in filled or ';' in filled:
            return None, f'{name} is not a single set ({scpi})'
        try:
            from gui_certificate import NEVER_RUN
        except Exception:                          # noqa: BLE001 — without the guard, nothing is sent
            return None, 'the never-run guard could not be loaded'
        if NEVER_RUN.search(filled):
            return None, f'{filled} is on the never-run list'
        return filled, text

    def _press_supplies(self, name, value, now):
        members = self.members('Power', now)
        if name == 'Link':
            on = _bool(value)
            self.linked = bool(on)
            if not self.linked:
                return self._refuse(SUPPLY_GROUP, 'INDIVIDUAL: the master controls drive nothing; each module is set on its own panel.',
                                    label='INDIVIDUAL')
            self._publish_usable(SUPPLY_GROUP)
            return {'linked': True}
        if not self.linked:
            return self._refuse(SUPPLY_GROUP, 'INDIVIDUAL: the master controls drive nothing; each module is set on its own panel.',
                                label='INDIVIDUAL')
        if not members:
            return self._refuse(SUPPLY_GROUP, 'No supply module is answering.', label='NOT CONNECTED')
        command, field, domain = {'Voltage': ('Set_Voltage', 'set_voltage', 'volt'),
                                  'Current': ('Set_Current', 'set_current', 'curr'),
                                  'Output': ('Set_Output', 'output', None)}.get(name, (None, None, None))
        if command is None:
            return None
        steps, expect = [], {}
        for key in members:
            filled, text = self._fill(key[1], command, value)
            if filled is None:
                return self._refuse(SUPPLY_GROUP, f'{key[1]} {key[2]}: {text}. Nothing was sent to any module.')
            if domain:
                d = self.library.domains(key[1]).get(domain) or {}
                n = _num(value)
                lo, hi = _num(d.get('min')), _num(d.get('max'))
                if lo is None or hi is None:
                    return self._refuse(SUPPLY_GROUP, f'{key[1]} declares no {domain} range. Nothing was sent to any module.')
                if not lo <= n <= hi:
                    return self._refuse(SUPPLY_GROUP, f'{n:g} is outside {key[1]} {key[2]}\'s {lo:g}…{hi:g} {d.get("units", "")}. '
                                                      'A gang moves together or not at all: nothing was sent.')
            readback = self.part_for(key[1], 'module_settings', field)
            if readback is None:
                return self._refuse(SUPPLY_GROUP, f'{key[1]} has no read-back of {field} qualified alone to prove a press. '
                                                  'Nothing was sent.')
            steps.append((key, filled, None, None))
            steps.append((key, readback[0], 'module_settings', readback[1]))
            expect[key] = ('module_settings', field, text)
        return self._queue(SUPPLY_GROUP, f'{name} {value}', steps, expect)

    def load_of(self, group, now=None):
        members = self.members('Load', now)
        i = LOAD_GROUPS.index(group)
        return members[i] if i < len(members) else None

    def _press_load(self, group, name, value, now):
        key = self.load_of(group, now)
        if key is None:
            return self._refuse(group, f'{group.replace("-", " ")}: no DC load is answering for it.', label='NOT CONNECTED')
        model = key[1]
        if name == 'Mode':
            filled, text = self._fill(model, 'Set_Mode', value)
            read, field = 'Measure_All', 'mode'
        elif name == 'Input':
            filled, text = self._fill(model, 'Set_Inp', value)
            read, field = 'Get_Inp_Stat', None
        elif name == 'Setpoint':
            mode = self.results.get((key[0], key[1], key[2], 'Measure_All'), {}).get('fields', {}).get('mode')
            mode = (mode[0] if mode else '').strip().upper()[:4].rstrip()
            if mode not in LOAD_SETPOINTS:
                return self._refuse(group, f'{model} {key[2]}: its mode is not known yet, so the setpoint\'s unit is not either.')
            command, read, _unit = LOAD_SETPOINTS[mode]
            filled, text = self._fill(model, command, value)
            field = None
        else:
            return None
        if filled is None:
            return self._refuse(group, f'{model} {key[2]}: {text}')
        readback = self.part_for(model, read, field)
        if readback is None:
            return self._refuse(group, f'{model} has no read-back ({read}{"/" + field if field else ""}) qualified alone '
                                       'to prove a press. Nothing was sent.')
        steps = [(key, filled, None, None), (key, readback[0], read, readback[1])]
        return self._queue(group, f'{name} {value}', steps, {key: (read, field, text)})

    def _queue(self, group, what, steps, expect):
        # The newest press of a group replaces one not yet started.
        self.jobs = deque(j for j in self.jobs if not (j['group'] == group and not j['said']))
        job = {'group': group, 'what': what, 'steps': deque(steps), 'expect': expect, 'said': [],
               'failed': None}
        self.jobs.append(job)
        self.usable[group] = {'ok': False, 'label': 'SENDING', 'why': f'{what}: sent to the units, waiting for their answers.',
                              'at': self.clock()}
        self._publish_usable(group)
        return {'queued': len(steps)}

    def _next_job_step(self, now):
        job = self.jobs[0]
        key, command, read, field = job['steps'].popleft()
        if not job['steps']:
            self.jobs.popleft()
        alive, why = self.alive(key, now)
        if not alive:
            job['failed'] = f'{key[1]} {key[2]} is {why}'
            job['steps'].clear()
            if job in self.jobs:
                self.jobs.remove(job)
            self._prove(job, now)
            return None
        return self._send(key, command, read=read, field=field, job=job, now=now)

    def _prove(self, job, now):
        """Proven only when every unit answered clean and its read-back says what was asked."""
        group = job['group']
        if job['failed']:
            self.usable[group] = {'ok': False, 'label': 'NO REACTION', 'why': f'{job["what"]}: {job["failed"]}', 'at': now}
            self._publish_usable(group)
            return
        for key, (read, field, want) in job['expect'].items():
            got = self.results.get((key[0], key[1], key[2], read)) or {}
            said = got.get('fields', {}).get(field, (None, ''))[0] if field else got.get('value')
            if not _same(said, want):
                self.usable[group] = {'ok': False, 'label': 'NOT PROVEN',
                                      'why': f'{job["what"]}: {key[1]} {key[2]} reads back {said!r}, not {want}.', 'at': now}
                self._publish_usable(group)
                return
        devices = sorted(k[2] for k in job['expect'])
        self.proofs[group] = {'devices': list(job['expect']), 'at': now}
        self.usable[group] = {'ok': True, 'label': 'PROVEN',
                              'why': f'{job["what"]}: {", ".join(devices)} answered and read back {job["what"].split(" ", 1)[-1]}.',
                              'at': now}
        self._publish_usable(group)

    def refresh_usable(self, now=None):
        """A proof lasts while its units keep answering; then the controls are hazy again."""
        now = self.clock() if now is None else now
        with self.lock:
            for group, proof in list(self.proofs.items()):
                dead = [k for k in proof['devices'] if not self.alive(k, now)[0]]
                if dead:
                    self.usable[group] = {'ok': False, 'label': 'NOT CONNECTED',
                                          'why': f'{dead[0][1]} {dead[0][2]} is {self.alive(dead[0], now)[1]}.', 'at': now}
                    del self.proofs[group]
                else:
                    self.usable[group]['at'] = now
            for group in self.usable:
                if group not in self.proofs:
                    self.usable[group]['at'] = now
            if now - self.last_usable >= USABLE_EVERY_S:
                self.last_usable = now
                for group in self.usable:
                    self._publish_usable(group)
                self._publish_tables(now)

    def _publish_usable(self, group):
        if self.publish is None:
            return
        doc = dict(self.usable[group])
        if group in LOAD_GROUPS:
            key = self.load_of(group)
            doc['unit'] = f'{key[1]} {key[2]}' if key else None
        self.publish(os_topics.test_bench('Device', group, 'usable'), json.dumps(doc), True)

    # ------------------------------------------------------------ the read-only pages' tables
    def table(self, page, now=None):
        """One row per (unit, read) of a page's families: what was asked, what it said, how long ago."""
        now = self.clock() if now is None else now
        rows = []
        for family, reads in self.pages.get(page, []):
            keys = sorted(k for k in self.units if k[0] == family)
            for key in keys:
                alive, why = self.alive(key, now)
                for read in reads:
                    singles, why_not = self.singles(key[1], read)
                    scpi = ' | '.join(p for p, _ in singles) or None
                    got = self.results.get((key[0], key[1], key[2], read))
                    if got and got['fields']:
                        answer = '; '.join(f'{n} {v}{(" " + u) if u else ""}' for n, (v, u) in got['fields'].items())
                    else:
                        answer = (got or {}).get('value') or '—'
                    if not alive:
                        status = f'NOT ASKED: {why}'
                    elif scpi is None:
                        status = f'NOT ASKED: {why_not}'
                    elif got and got['error']:
                        status = f'ERROR: {got["error"]}'
                    elif got:
                        status = 'ANSWERED' if now - got['at'] <= TRUST_S else 'STALE'
                    else:
                        status = 'ASKING…' if self.is_open(page, now) else 'NOT ASKED: page closed'
                    rows.append({
                        'unit': f'{key[1]} · {key[2]}',
                        'read': read,
                        'scpi': scpi or '—',
                        'answer': str(answer)[:200],
                        'asked': _age(now - got['at']) if got else '—',
                        'status': status,
                        'resource': (self.units.get(key) or {}).get('resource') or '—',
                        '_row_state': 'online' if alive and got and not got['error'] and now - got['at'] <= TRUST_S
                                      else ('offline' if not alive else 'stale'),
                        '_topic_prefix': f'{DEVICE_ROOT}/{key[0]}/{key[1]}/{key[2]}',
                    })
        return rows

    def _publish_tables(self, now):
        if self.publish is None:
            return
        for page in self.pages:
            if page == 'Power':
                continue                       # power_bench.py draws Power's two tables
            body = json.dumps(self.table(page, now), sort_keys=True)
            topic = os_topics.test_bench('Tables', page, 'Units')
            if self._sent_tables.get(topic) != body:
                self.publish(topic, body, True)
                self._sent_tables[topic] = body
        self.publish(STATUS_TOPIC, json.dumps(self.status(now)), True)

    def status(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            return {'note': self.note, 'open': sorted(p for p in self.pages if self.is_open(p, now)),
                    'pages': sorted(self.pages), 'asked': self.asked, 'answered': self.answered,
                    'refusals': self.refusals, 'losers': sorted('/'.join(x) for x in self.losers),
                    'inflight': None if not self.inflight else {
                        'unit': '/'.join(self.inflight['key']), 'command': self.inflight['command'],
                        'for_s': round(now - self.inflight['sent'], 1)},
                    'jobs': len(self.jobs), 'linked': self.linked, 'at': now}


def _same(said, want):
    """Does the unit's read-back say the asked value? Numbers by value, words by their start."""
    if said is None:
        return False
    a, b = _num(said), _num(want)
    if a is not None and b is not None:
        return abs(a - b) <= max(1e-3, abs(b) * 1e-3)
    sb, wb = _bool(said), _bool(want)
    if sb is not None and wb is not None and str(want).upper() in ('ON', 'OFF', '0', '1'):
        return sb == wb
    return str(said).strip().upper().startswith(str(want).strip().upper()[:4])


# ---------------------------------------------------------------- the running one

def _nab_known():
    """(refused, qualified): model -> short-form queries refused on it (and qualified on none),
    and model -> queries it answered ALONE on some unit (nab_known ok=1). Read a minute at a time."""
    cache = {'at': -1e18, 'refused': {}, 'ok': {}}

    def load():
        now = time.time()
        if now - cache['at'] <= 60:
            return
        cache['at'] = now
        refused, ok = {}, {}
        try:
            import capture_store
            rows = capture_store.STORE.query('SELECT device, command, ok, why FROM nab_known')
        except Exception:                              # noqa: BLE001 — no store: nothing qualified, nothing asked
            rows = []
        for device, command, good, why in rows:
            parts = str(device).split('/')
            if len(parts) < 4:
                continue
            c = short_form(str(command))
            if good:
                ok.setdefault(parts[2], set()).add(c)
            elif str(why or '').startswith('refused'):
                refused.setdefault(parts[2], set()).add(c)
        cache['refused'] = {m: r - ok.get(m, set()) for m, r in refused.items()}
        cache['ok'] = ok

    def refused(model):
        load()
        return cache['refused'].get(model, set())

    def qualified(model):
        load()
        return cache['ok'].get(model, set())
    return refused, qualified


ASKER = None
_started = [False]


def start():
    """Listen, and ask while a page is open. Never raises; idempotent."""
    global ASKER
    if _started[0]:
        return ASKER.status()
    _started[0] = True
    import capture_store
    try:
        import power_bench
        on_reading = lambda family, model, dev, name, value, unit, ts: power_bench.BENCH.heard(  # noqa: E731
            family, model, dev, name, value, unit, ts)
    except Exception:                                   # noqa: BLE001
        on_reading = None
    refused, qualified = _nab_known()
    ASKER = Asker(write_to=capture_store.write_to, refused=refused, qualified=qualified, on_reading=on_reading)
    asker = ASKER
    if not bus.available():
        asker.note = 'paho-mqtt is not installed — the Tests pages ask nothing'
        return asker.status()
    try:
        client = bus.client(f'apkos-bench-asker-{os.getpid()}')
        families = sorted({family for wants in asker.pages.values() for family, _ in wants})
        filters = [(f'{DEVICE_ROOT}/{f}/+/+', 0) for f in families]
        filters += [(f'{DEVICE_ROOT}/{f}/+/+/Reply', 0) for f in families]
        filters += [(os_topics.TEST_BENCH_OPEN_FILTER, 0), (os_topics.TEST_BENCH_CONTROL_FILTER, 0)]
        client.on_connect = lambda c, *_a: c.subscribe(filters)
        client.on_message = lambda _c, _u, m: asker.on_message(m.topic, m.payload, bool(m.retain))
        client.connect_async(bus.BROKER_HOST, bus.BROKER_PORT, keepalive=30)
        client.loop_start()
        asker.publish = lambda topic, payload, retain: client.publish(topic, payload, qos=0, retain=retain)
        asker.note = f'pages {", ".join(sorted(asker.pages))} ask while open'
    except Exception as err:                            # noqa: BLE001
        asker.note = f'broker did not take the subscription: {err}'
        return asker.status()

    def _loop():
        while True:
            time.sleep(TICK_S)
            try:
                asker.tick()
                asker.refresh_usable()
            except Exception as err:                    # noqa: BLE001
                asker.note = f'tick failed: {err}'

    threading.Thread(target=_loop, name='bench-asker', daemon=True).start()
    return asker.status()
