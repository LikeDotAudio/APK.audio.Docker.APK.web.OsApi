# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""📜 GUI certificates — no instrument GUI is used until its unit has passed it.

The owner's rule (2026-11-04): each and every instrument GUI goes through a test
before it can be used. The test sweeps the device and leaves a certificate
showing that every command the GUI drives was tested on THIS unit — its mins and
maxes, its error clearing — and that the bare metal does what the SDK says.

WHAT IS TESTED. The commands the panel actually drives: every `komand_handler`
in the frames the unit presents (Gui/Panels/<slug>, mirrored by device_panels).
Each is looked up in the model's SDK (INSTRUMENTS/<family>/<Model>/<Model>.api.json):

  identity     *IDN? answers, and names the serial the panel was bound to.
  errors       a command no instrument knows is sent; the error queue must report
               it; *CLS must clear it; the queue must then read 0 ("No error").
  get / nab    asked alone; the answer must come, parse as the SDK's `returns`
               (NR1 an integer, NR2/NR3 a number, the declared count), and leave
               the error queue at 0.
  set          numeric/integer: the unit is asked its own MIN and MAX
               (`<header>? MIN|MAX`); each is set and read back; the original is
               put back. The SDK's declared range must fit inside the unit's —
               a range the SDK promises and the metal refuses is a failure.
               enum/bool: every value set and read back, the original put back.
               Anything else readable: its current value written back.
  do           run, then the error queue must be 0. Never run: calibration,
               security, factory, file and memory commands (`never_run`).
  roles        thing.json's roles must each be backed by a passing command:
               metering — a numeric reading; source — a set proven at its MIN and
               MAX; monitoring — a reply (a screen, a trace) answered.

SAFETY. An output/input STATE (OUTP, INP) is switched OFF for the sweep and put
back after. Switching one ON is withheld unless the run says `allow_outputs`
(the person confirmed nothing is connected).

VERDICT. `certified` — every test passed. `partial` — nothing failed, but some
command could not be exercised or was withheld (said which, and why). `failed`
— a test failed; each failure is also a red-flag ticket (red_flags.py). A
certificate is VALID while the unit's serial, the GUI's command list
(`gui_hash`) and the SDK file (`sdk_hash`) are what they were, and for
`valid_days`. The shell locks a VISA instrument's panel until it is.

Tunables in config.ini [certificates]; APKOS_CERTIFICATES_<KEY> wins.
"""

import configparser
import hashlib
import html
import json
import os
import re
import sqlite3
import threading
import time

import bim_part
import bus

_HERE = os.path.dirname(os.path.abspath(__file__))
_CONFIG = configparser.ConfigParser()
_CONFIG.read(os.path.join(_HERE, 'config.ini'))


def _setting(key, fallback):
    env = os.environ.get(f'APKOS_CERTIFICATES_{key.upper()}')
    if env is not None:
        return env
    return _CONFIG.get('certificates', key, fallback=fallback)


DATABASE = _setting('database', '/data/captures/certificates.sqlite')
FALLBACK_DATABASE = os.path.join(os.path.expanduser('~'), '.cache', 'apkaudio', 'certificates.sqlite')
VALID_DAYS = float(_setting('valid_days', '30'))
UNLOCK = tuple(v.strip() for v in _setting('unlock', 'certified, partial').split(',') if v.strip())
REPLY_TIMEOUT_S = float(_setting('reply_timeout_s', '40'))
MAX_ENUM_VALUES = int(_setting('max_enum_values', '16'))
# NEVER SENT, set or action: anything that changes the unit beyond its measurement
# settings. A blocklist alone missed `:SYSTem:SECurity:IMMediate` (the 33220A's
# memory sanitize) on 2026-11-04 because it spelled SEC(U|URE)?: — so actions are
# an ALLOWLIST (RUN_ACTIONS) and this list guards the sets as well.
NEVER_RUN = re.compile(_setting('never_run',
    r'CAL|SEC|SANIT|ERAS|PURG|DEL|FORM|MMEM|NVOL|MEM(ory)?:STAT|\*SAV|\*RCL|DEB|PASS|LOCK|KLOC|RWL'
    r'|LAN|COMM|IPAD|DHCP|DNS|SMAS|HOST|TELN|MAC|SYST(em)?:(LOC|REM|PRES|DATE|TIME|BEEP:IMM|SHUT|UPD|FIRM)'
    r'|FACT|UPD|FIRM|BOOT|REB|SHUT|LIC'), re.I)
# The only actions a certificate takes: status, triggering, and *RST (every value is
# put back after it). Matched on the action's whole SCPI, case-insensitive.
RUN_ACTIONS = re.compile(_setting('run_actions',
    r'^\s*(\*(CLS|TRG|WAI|OPC|RST)|:?INIT(IATE)?(:IMM(EDIATE)?)?|:?TRIG(GER)?(:IMM(EDIATE)?)?|:?ABOR(T)?)\s*$'), re.I)
OUTPUT_STATE = re.compile(_setting('output_state', r'(^|:)(OUTP(UT)?|INP(UT)?)(:STAT(E)?)?$'), re.I)
BOGUS = _setting('bogus_command', ':APKCERTIFY:NOSUCHCOMMAND')
HOLD_WAIT_S = float(_setting('hold_wait_s', '600'))
HELD = re.compile(r'^(held|bounced):', re.I)
# A -2xx a unit raises while still doing what it was told is not the command's fault.
# COUPLED: at the MIN/MAX the unit itself named, it moved a coupled setting to get there
# (the 33220A's offset at ±4.995 V takes the amplitude down: -221 "Settings conflict") —
# the readback must still agree, and every earlier setting is written again after.
# IGNORED: an allowlisted trigger with nothing armed (-211 "Trigger ignored", -213 "Init
# ignored") — the unit understood it. Either is written on the certificate as a note.
COUPLED = {int(c) for c in re.findall(r'[+-]?\d+', _setting('coupled_codes', '-221'))}
IGNORED = {int(c) for c in re.findall(r'[+-]?\d+', _setting('ignored_codes', '-211, -213'))}

VERBS = ('get', 'nab', 'set', 'do', 'rig')
ON_WORDS = ('ON', '1')


# ── the plan: what the GUI drives, and what the SDK says about it ───────────
def is_instrument(device):
    """A VISA instrument's panel: its commands go to the VISA plugin's /Write."""
    return '/Protocols/visa/Device/' in str((device or {}).get('write_topic') or '')


def gui_commands(frames):
    """[(verb, command)] every `komand_handler` in the frames drives, sorted, unique."""
    out = set()

    def walk(o):
        if isinstance(o, dict):
            kh = o.get('komand_handler')
            if isinstance(kh, dict) and kh.get('command') and kh.get('enable', True) is not False:
                out.add((str(kh.get('komand_type') or 'set'), str(kh['command'])))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for _path, content in frames:
        walk(content)
    return sorted(out)


def gui_hash(commands):
    return hashlib.sha256(json.dumps(sorted(commands)).encode()).hexdigest()[:16]


def api_path(library, device):
    """INSTRUMENTS/INSTRUMENT.<type>/<model>/<model>.api.json, or None."""
    model, family = str(device.get('model') or ''), str(device.get('type') or '')
    if not library or not model or '/' in model or '/' in family:
        return None
    path = os.path.join(library, f'INSTRUMENT.{family}', model, f'{model}.api.json')
    return path if os.path.isfile(path) else None


def declared_of(library, device):
    """The model sheet's `declared` block when it says `listen_only`, else None.

    A listen-only unit (the 3235 router) takes commands and answers none, so
    nothing it does can be read back: there is no test it could pass. Its sheet
    declares it, and the declaration is the certificate (owner, 2026-11-05).
    """
    model, family = str(device.get('model') or ''), str(device.get('type') or '')
    if not library or not model or '/' in model or '/' in family:
        return None
    try:
        with open(os.path.join(library, f'INSTRUMENT.{family}', model, f'{model}.gui'), encoding='utf-8') as fh:
            declared = json.load(fh).get('declared')
    except (OSError, ValueError, AttributeError):
        return None
    return declared if isinstance(declared, dict) and declared.get('listen_only') else None


def roles_of(library, family):
    try:
        with open(os.path.join(library, f'INSTRUMENT.{family}', 'thing.json'), encoding='utf-8') as fh:
            return list(json.load(fh).get('roles') or [])
    except (OSError, ValueError, TypeError):
        return []


def header_of(scpi):
    """`CURR <value>` -> `CURR`; `:SYSTem:BEEPer:STATe <state>` -> `:SYSTem:BEEPer:STATe`."""
    return str(scpi or '').split(' ', 1)[0].strip()


def find_endpoint(endpoints, verb, command):
    """The SDK entry for (verb, command); a GUI's `nab` may name a `get` and back."""
    for v in (verb,) + tuple(x for x in VERBS if x != verb):
        ep = (endpoints.get(v) or {}).get(command)
        if ep:
            return v, ep
    return None, None


# ── reading replies the SDK's way ───────────────────────────────────────────
NR1 = re.compile(r'^[+-]?\d+$')
NR = re.compile(r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')
ERROR = re.compile(r'^[+-]?\d+\s*,\s*".*"$', re.S)       # `+0,"No error"` — a code and its text


def unquote(text):
    t = str(text or '').strip()
    return t[1:-1] if len(t) >= 2 and t[0] == t[-1] == '"' else t


def as_number(text):
    try:
        return float(unquote(text))
    except (TypeError, ValueError):
        return None


def matches_returns(raw, returns):
    """(ok, why) — does this answer parse as the SDK's `returns` says?"""
    raw = str(raw or '').strip()
    if raw == '':
        return False, 'empty answer'
    if not isinstance(returns, dict):
        return True, ''
    kind = str(returns.get('type') or '').upper()
    count = returns.get('count')
    parts = [p.strip() for p in raw.split(',')] if kind in ('NR1', 'NR2', 'NR3', 'BOOL') else [raw]
    # A stacked query (`FUNC?;FREQ?;VOLT?`) answers its parts separated by `;`.
    counted = [p for p in re.split(r'[;,]', raw) if p.strip()]
    if isinstance(count, int) and count > 1 and len(counted) != count:
        return False, f'SDK says {count} values, the unit answered {len(counted)}'
    if ';' in raw:
        return True, ''                          # stacked: its parts are of different kinds; the count is the check
    check = {'NR1': NR1.match, 'NR2': NR.match, 'NR3': NR.match, 'BOOL': lambda p: p in ('0', '1'),
             'ERROR': ERROR.match}.get(kind)
    if check:
        bad = [p for p in parts if not check(p)]
        if bad:
            return False, f'SDK says {kind}, the unit answered {bad[0][:40]!r}'
    return True, ''


def same_value(sent, got, kind):
    """Does a readback agree with what was set?"""
    if kind in ('numeric', 'integer'):
        a, b = as_number(sent), as_number(got)
        return a is not None and b is not None and abs(a - b) <= max(1e-9, 1e-4 * max(abs(a), abs(b)))
    s, g = unquote(sent).upper(), unquote(got).upper()
    if kind == 'bool' or {s, g} <= {'ON', 'OFF', '0', '1'}:
        s, g = {'ON': '1', 'OFF': '0'}.get(s, s), {'ON': '1', 'OFF': '0'}.get(g, g)
        return s == g
    # SCPI answers the short form: VOLTage -> VOLT, "VOLT:AC" for VOLTage:AC.
    short = ''.join(ch for ch in unquote(sent) if not ch.islower()).upper()
    return g in (s, short) or s.startswith(g) and len(g) >= 3


def error_code(raw):
    """The leading code of a `:SYST:ERR?` answer (`-113,"Undefined header"` -> -113), else None."""
    m = re.match(r'^\s*([+-]?\d+)', str(raw or ''))
    return int(m.group(1)) if m else None


# ── talking to the unit (over the VISA plugin, on the bus) ──────────────────
class BusLink:
    """Publish a command on the unit's /Write and wait for ITS /Reply (matched by `command`)."""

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
            with self.lock:
                self.replies.append(env)
                self.lock.notify_all()

    def ask(self, command, timeout=REPLY_TIMEOUT_S):
        """The /Reply envelope for this command, or {'error': 'no reply …'}."""
        with self.lock:
            self.replies = [r for r in self.replies if r.get('command') != command]
        started = time.time()
        # Through the recorder agent's one-exchange-per-unit gate (ROAD-3558): never sent
        # after this ask has given up waiting.
        import capture_store
        topic, payload = capture_store.gate(self.write_topic, command, 'gui-certificate', timeout)
        self.client.publish(topic, payload, qos=1, retain=False)
        deadline = started + timeout
        with self.lock:
            while True:
                for i, r in enumerate(self.replies):
                    if r.get('command') == command:
                        self.replies.pop(i)
                        r.setdefault('elapsed_ms', int((time.time() - started) * 1000))
                        return r
                left = deadline - time.time()
                if left <= 0:
                    return {'command': command, 'error': f'no reply within {timeout:g} s',
                            'elapsed_ms': int(timeout * 1000)}
                self.lock.wait(left)


# ── one run ─────────────────────────────────────────────────────────────────
class Run:
    """One certification of one unit's GUI. `link` has `.ask(command) -> envelope`."""

    def __init__(self, slug, device, frames, api, roles, link, allow_outputs=False, clock=time.time,
                 api_text='', sleep=time.sleep):
        self.slug, self.device, self.api, self.roles, self.link = slug, device, api, roles, link
        self.allow_outputs = bool(allow_outputs)
        self.clock = clock
        self.sleep = sleep
        self.commands = gui_commands(frames)
        self.endpoints = (api or {}).get('endpoints') or {}
        self.error_query = str(((self.endpoints.get('get') or {}).get('Get_Error_Queue') or {}).get('scpi')
                               or ':SYSTem:ERRor?')
        self.tests = []
        self.restore = []                       # (header, value) to put back, in order
        self.before = {}                        # header -> its value before any set was swept
        self.progress = {'done': 0, 'total': 0, 'now': ''}
        self.cert = {
            'slug': slug, 'device': device, 'model': device.get('model'), 'family': device.get('type'),
            'serial': device.get('serial'), 'resource': device.get('resource'),
            'gui_hash': gui_hash(self.commands),
            'sdk_hash': hashlib.sha256(api_text.encode()).hexdigest()[:16] if api_text else None,
            'gui_commands': [f'{v}:{c}' for v, c in self.commands], 'allow_outputs': self.allow_outputs,
        }

    # -- the steps
    def exchange(self, command):
        """The unit's answer — never the bench's. A write HELD (the hour: every instrument shut
        down and reconnecting) or BOUNCED (no connected resource right now) did not reach the
        unit, so it is waited out and asked again; an answer lost on the way is asked once more.
        Neither is the unit's fault, and neither may land on its certificate as a failure."""
        waited, retried = 0.0, False
        while True:
            env = self.link.ask(command)
            why = str(env.get('error') or '')
            if HELD.match(why) and waited < HOLD_WAIT_S:
                self.progress['held'] = why[:160]
                self.sleep(5)
                waited += 5
                continue
            if why.startswith('no reply within') and not retried:
                retried = True
                continue
            self.progress.pop('held', None)
            if HELD.match(why):
                raise RuntimeError(f'the bench never came back to this unit: {why}')
            return env

    def ask(self, command):
        env = self.exchange(command)
        step = {'send': command, 'ms': env.get('elapsed_ms')}
        if env.get('error'):
            step['error'] = str(env['error'])
        elif 'raw' in env:
            step['got'] = str(env['raw'])
        elif env.get('block'):
            step['got'] = f"<{env['block'].get('format', 'binary')} block, {env['block'].get('bytes')} bytes>"
        elif env.get('done'):
            step['got'] = 'done'
        if env.get('red_flag'):
            step['red_flag'] = env['red_flag'].get('kind')
        return step

    def errors_clear(self, test, tolerate=(), note=''):
        """Ask the error queue; a non-zero code fails the test. Returns True when it is 0.
        A code in `tolerate` is written on the test as a note (`note`) and the queue asked
        again, so anything behind it still counts."""
        for _ in range(12):
            step = self.ask(self.error_query)
            test['steps'].append(step)
            code = error_code(step.get('got'))
            if code == 0:
                return True
            if code in tolerate:
                test.setdefault('notes', []).append(f"{step.get('got')} — {note}")
                test['tolerated'] = True
                continue
            break
        self.fail(test, f"error queue: {step.get('got') or step.get('error')}")
        return False

    def drain(self):
        """Empty the error queue of what a probe (MIN/MAX, a readback) left there."""
        for _ in range(12):
            if error_code(self.exchange(self.error_query).get('raw')) in (0, None):
                return

    def fail(self, test, why):
        test['verdict'] = 'fail'
        test.setdefault('why', why)

    def new_test(self, name, verb='', command='', scpi='', what=''):
        t = {'name': name, 'verb': verb, 'command': command, 'scpi': scpi, 'what': what,
             'steps': [], 'verdict': 'pass'}
        self.tests.append(t)
        self.progress['now'] = name
        return t

    # -- the sweep
    def run(self):
        self.cert['started'] = self.clock()
        gets = [(v, c) for v, c in self.commands if v in ('get', 'nab')]
        sets = [(v, c) for v, c in self.commands if v in ('set', 'rig')]
        dos = [(v, c) for v, c in self.commands if v == 'do']
        # *RST last among the actions: it is the one that moves everything.
        dos.sort(key=lambda vc: '*RST' in str((find_endpoint(self.endpoints, *vc)[1] or {}).get('scpi', '')).upper())
        self.progress['total'] = 3 + len(gets) + len(sets) + len(dos) + 2
        try:
            self.t_identity()
            self.t_error_clearing()
            self.outputs_off()
            self.snapshot(sets)
            for v, c in gets:
                self.t_get(v, c)
            for v, c in sets:
                self.t_set(v, c)
            for v, c in dos:
                self.t_do(v, c)
        finally:
            self.put_back()
        self.t_final()
        self.t_roles()
        self.finish()
        return self.cert

    def step_done(self):
        self.progress['done'] = min(self.progress['total'], self.progress['done'] + 1)

    def t_identity(self):
        t = self.new_test('Identity', 'get', 'Read_IDN', '*IDN?', 'the unit answers *IDN? and is the unit this GUI was bound to')
        s = self.ask('*IDN?')
        t['steps'].append(s)
        idn = s.get('got') or ''
        self.cert['idn'] = idn
        fields = [f.strip() for f in idn.split(',')]
        self.cert['firmware'] = fields[3] if len(fields) > 3 else None
        serial = str(self.device.get('serial') or '')
        if not idn:
            self.fail(t, f"no identity: {s.get('error')}")
        elif serial and len(fields) > 2 and fields[2] not in ('', '0') and fields[2] != serial:
            self.fail(t, f'the unit says serial {fields[2]}, the GUI is bound to {serial}')
        self.step_done()

    def t_error_clearing(self):
        t = self.new_test('Error clearing', 'do', 'Clear_Status', '*CLS',
                          'an unknown command is reported by the error queue, and *CLS clears it')
        self.drain()                             # whatever was there before we came
        t['steps'].append(self.ask(BOGUS))
        s = self.ask(self.error_query)
        t['steps'].append(s)
        if error_code(s.get('got')) in (0, None):
            self.fail(t, f"the unit did not report an unknown command: {s.get('got') or s.get('error')}")
        t['steps'].append(self.ask(BOGUS))
        t['steps'].append(self.ask('*CLS'))
        s = self.ask(self.error_query)
        t['steps'].append(s)
        if error_code(s.get('got')) != 0:
            self.fail(t, f"*CLS did not clear the queue: {s.get('got') or s.get('error')}")
        self.step_done()

    def outputs_off(self):
        t = self.new_test('Outputs off for the sweep', what='every output/input state is switched off while limits are tested')
        for v, c in self.commands:
            _verb, ep = find_endpoint(self.endpoints, v, c)
            head = header_of((ep or {}).get('scpi'))
            if not ep or not OUTPUT_STATE.search(head):
                continue
            s = self.ask(f'{head}?')
            t['steps'].append(s)
            if s.get('got') is not None:
                self.restore.append((head, unquote(s['got'])))
            t['steps'].append(self.ask(f'{head} OFF'))
        if not t['steps']:
            t['verdict'] = 'n/a'
            t['why'] = 'this GUI drives no output state'
        self.step_done()

    def snapshot(self, sets):
        """Every value the sweep may move, read before ANY set: a coupled setting one test moves
        (offset takes amplitude down) is then put back to what it was, not what it became."""
        for v, c in sets:
            _verb, ep = find_endpoint(self.endpoints, v, c)
            scpi = str((ep or {}).get('scpi') or '')
            head = header_of(scpi)
            if not ep or '<' not in scpi or NEVER_RUN.search(scpi) or NEVER_RUN.search(c) or head in self.before:
                continue
            got = self.exchange(f'{head}?').get('raw')
            if got is not None:
                self.before[head] = unquote(got)
        self.drain()

    def t_get(self, verb, command):
        v, ep = find_endpoint(self.endpoints, verb, command)
        t = self.new_test(command, verb, command, (ep or {}).get('scpi', ''), 'asked alone; parses as the SDK says')
        if ep is None:
            self.fail(t, f'the GUI reads {command}; this model\'s SDK has no such command')
            return self.step_done()
        q = str(ep.get('scpi') or '').strip()
        if '<' in q:
            default = str((ep.get('arg') or {}).get('default') or '')
            if not default:
                t['verdict'], t['why'] = 'not exercised', 'takes arguments the SDK gives no default for'
                return self.step_done()
            q = re.sub(r'<[^>]+>', default, q)
        s = self.ask(q)
        t['steps'].append(s)
        if s.get('error'):
            self.fail(t, s['error'])
        else:
            ok, why = matches_returns(s.get('got'), ep.get('returns'))
            if not ok:
                self.fail(t, why)
            t['numeric'] = as_number((s.get('got') or '').split(',')[0]) is not None
            self.errors_clear(t)
        self.step_done()

    def t_set(self, verb, command):
        v, ep = find_endpoint(self.endpoints, verb, command)
        arg = (ep or {}).get('arg') or {}
        kind = str(arg.get('kind') or 'unknown')
        scpi = str((ep or {}).get('scpi') or '')
        head = header_of(scpi)
        t = self.new_test(command, verb, command, scpi, kind)
        if ep is None:
            self.fail(t, f'the GUI drives {command}; this model\'s SDK has no such command')
            return self.step_done()
        if NEVER_RUN.search(scpi) or NEVER_RUN.search(command):
            t['verdict'], t['why'] = 'withheld', 'never set by a certificate (calibration, security, comms, files, memory)'
            return self.step_done()
        if ';' in scpi or scpi.count('<') > 1 or kind == 'multi':
            t['verdict'], t['why'] = 'not exercised', 'sets several values in one command'
            return self.step_done()
        if kind == 'none' or '<' not in scpi:
            t['verdict'], t['why'] = 'not exercised', 'the SDK names no value for it to take'
            return self.step_done()
        rb = self.ask(f'{head}?')
        t['steps'].append(rb)
        original = rb.get('got')
        if original is None:
            if kind in ('numeric', 'integer', 'enum', 'bool'):
                self.fail(t, f"cannot be read back ({head}?): {rb.get('error')}")
            else:
                t['verdict'], t['why'] = 'not exercised', f"{kind}: cannot be read back to write it again"
            self.drain()
            return self.step_done()
        original = self.before.get(head, unquote(original))
        values = []
        if kind in ('numeric', 'integer'):
            limits = {}
            for end in ('MIN', 'MAX'):
                s = self.ask(f'{head}? {end}')
                t['steps'].append(s)
                limits[end] = as_number(s.get('got')) if not s.get('error') else None
            if limits['MIN'] is None or limits['MAX'] is None:
                # The unit will not say; the SDK's own range is what is tried.
                self.drain()
                limits = {'MIN': as_number(arg.get('min')), 'MAX': as_number(arg.get('max'))}
                t['range_from'] = 'sdk'
            else:
                t['range_from'] = 'unit'
            t['range'] = [limits['MIN'], limits['MAX']]
            sdk_min, sdk_max = as_number(arg.get('min')), as_number(arg.get('max'))
            if t['range_from'] == 'unit':
                if sdk_min is not None and sdk_min < limits['MIN'] - 1e-12:
                    self.fail(t, f"SDK says it goes down to {sdk_min:g}; the unit stops at {limits['MIN']:g}")
                if sdk_max is not None and sdk_max > limits['MAX'] + 1e-12:
                    self.fail(t, f"SDK says it goes up to {sdk_max:g}; the unit stops at {limits['MAX']:g}")
            values = [x for x in (limits['MIN'], limits['MAX']) if x is not None]
            if not values:
                t['verdict'], t['why'] = 'not exercised', 'neither the unit nor the SDK gives a range: only written back'
                values = []
            values = [repr(x) if kind == 'numeric' else str(int(x)) for x in values]
        elif kind in ('enum', 'bool'):
            values = [str(x) for x in (arg.get('values') or [])][:MAX_ENUM_VALUES]
        withheld = []
        if OUTPUT_STATE.search(head) and not self.allow_outputs:
            withheld = [x for x in values if x.upper() in ON_WORDS]
            values = [x for x in values if x.upper() not in ON_WORDS]
        for value in values:
            s = self.ask(f'{head} {value}')
            t['steps'].append(s)
            if s.get('error'):
                self.fail(t, f'{head} {value}: {s["error"]}')
                continue
            back = self.ask(f'{head}?')
            t['steps'].append(back)
            agreed = same_value(value, back.get('got'), kind)
            if not agreed:
                self.fail(t, f"set {value}, read back {back.get('got') or back.get('error')}")
            at_limit = agreed and kind in ('numeric', 'integer') and t.get('range_from') == 'unit'
            self.errors_clear(t, COUPLED if at_limit else (),
                              f'reached {value}; the unit moved a coupled setting to get there')
        # Put it back as it was — and, when a coupled setting moved, every setting before it.
        s = self.ask(f'{head} {original}')
        t['steps'].append(s)
        t['restored'] = original
        if t.get('tolerated'):
            for other, value in self.before.items():
                if other != head:
                    t['steps'].append(self.ask(f'{other} {value}'))
            t['steps'].append(self.ask(f'{head} {original}'))
        if not values and t['verdict'] == 'pass':
            t['verdict'], t['why'] = 'not exercised', t.get('why') or f'{kind}: only its own value written back'
        if withheld:
            if t['verdict'] == 'pass':
                t['verdict'] = 'withheld'
            t['why'] = (t.get('why', '') + ' · ' if t.get('why') else '') + \
                f"{', '.join(withheld)} withheld: it would energise the output (run with outputs allowed)"
        self.errors_clear(t)
        self.step_done()

    def t_do(self, verb, command):
        v, ep = find_endpoint(self.endpoints, verb, command)
        scpi = str((ep or {}).get('scpi') or '')
        t = self.new_test(command, verb, command, scpi, 'run; the error queue must stay at 0')
        if ep is None:
            self.fail(t, f'the GUI runs {command}; this model\'s SDK has no such command')
        elif NEVER_RUN.search(scpi) or NEVER_RUN.search(command):
            t['verdict'], t['why'] = 'withheld', 'never run by a certificate (calibration, security, comms, files, memory)'
        elif not RUN_ACTIONS.match(scpi):
            t['verdict'], t['why'] = 'withheld', 'an action a certificate does not take: only status, trigger and reset are run'
        elif '<' in scpi:
            t['verdict'], t['why'] = 'not exercised', 'takes arguments'
        else:
            s = self.ask(scpi)
            t['steps'].append(s)
            if s.get('error'):
                self.fail(t, s['error'])
            self.errors_clear(t, IGNORED, 'understood; nothing was armed for it in this state')
        self.step_done()

    def put_back(self):
        """After a *RST or a failed test: every value this run read first, written again, outputs last."""
        sets = [t for t in self.tests if t.get('restored') is not None]
        for t in sets:
            self.exchange(f"{header_of(t['scpi'])} {t['restored']}")
        for head, value in self.restore:
            self.exchange(f'{head} {value}')

    def t_final(self):
        t = self.new_test('Left clean', what='after the sweep the error queue reads 0')
        self.errors_clear(t)
        self.step_done()

    def t_roles(self):
        t = self.new_test('SDK roles', what="thing.json's roles, each backed by a passing command")
        # IEEE common and system commands (*OPC?, :SYST:ERR?) answer on every instrument;
        # they prove the link, not the role.
        common = re.compile(r'^\s*(\*|:?SYST)', re.I)
        passed = [x for x in self.tests if x['verdict'] == 'pass' and x.get('command')
                  and not common.match(x.get('scpi') or '')]
        backing = {
            'metering': [x['command'] for x in passed if x.get('numeric')],
            'source': [x['command'] for x in passed if x.get('range_from')],
            'monitoring': [x['command'] for x in passed if x['verb'] in ('get', 'nab')],
        }
        t['roles'] = {}
        for role in self.roles:
            if role == 'inputs':
                t['roles'][role] = 'connectors: from the BIM part, not testable over SCPI'
                continue
            proof = backing.get(role)
            if proof:
                t['roles'][role] = 'backed by ' + ', '.join(proof[:6])
            else:
                t['roles'][role] = 'NOT backed by any passing command'
                self.fail(t, f'role {role}: no passing command backs it')
        if not self.roles:
            t['verdict'], t['why'] = 'n/a', 'the family declares no roles'
        self.step_done()

    def finish(self):
        self.cert['finished'] = self.clock()
        self.cert['tests'] = self.tests
        counts = {}
        for t in self.tests:
            counts[t['verdict']] = counts.get(t['verdict'], 0) + 1
        self.cert['counts'] = counts
        if counts.get('fail'):
            self.cert['verdict'] = 'failed'
        elif counts.get('not exercised') or counts.get('withheld'):
            self.cert['verdict'] = 'partial'
        else:
            self.cert['verdict'] = 'certified'


# ── one command, tried again and again ───────────────────────────────────────
def certify_command(link, device, api, verb, command, allow_outputs=False, clock=time.time):
    """ONE command on THIS unit, tested the certificate's own way — the very test a whole-GUI
    sweep runs for it: a get asked alone and parsed as the SDK says; a set taken to the unit's
    own MIN and MAX, read back and put back; a do run only when it is on the allowlist. Every
    test ends with the error queue at 0.

    The instrument page's Certify button asks this again and again, so each call is ONE TRY:
    whatever an earlier try (or anyone) left in the error queue is drained first, so a try is
    judged on what it did, and every value it moved is written back before it answers.
    """
    run = Run(str(device.get('slug') or ''), device, [], api or {}, [], link,
              allow_outputs=allow_outputs, clock=clock)
    started = clock()
    tests = {'get': run.t_get, 'nab': run.t_get, 'set': run.t_set, 'rig': run.t_set, 'do': run.t_do}
    test = tests.get(str(verb or '').lower())
    # SAFETY, as in the sweep: before a set is taken to its MIN and MAX, every output/input
    # state the SDK names is read and switched OFF, and put back after (put_back).
    if str(verb or '').lower() in ('set', 'rig'):
        run.commands = sorted((v, c) for v in ('set', 'rig') for c, ep in (run.endpoints.get(v) or {}).items()
                              if OUTPUT_STATE.search(header_of((ep or {}).get('scpi'))))
    try:
        run.drain()
        if run.commands:
            run.outputs_off()
            run.tests.pop()                      # the switch-off is not this try's verdict
        if test is None:
            run.fail(run.new_test(command, verb, command, what='one command'),
                     f'{verb!r} is not a verb a certificate tests ({", ".join(VERBS)})')
        else:
            test(verb, command)
    finally:
        run.put_back()
    t = run.tests[-1]
    return {'verdict': t['verdict'], 'why': t.get('why'), 'test': t, 'started': started,
            'finished': clock(), 'serial': device.get('serial'), 'model': device.get('model'),
            'resource': device.get('resource'), 'verb': verb, 'command': command}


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
"""


class Book:
    def __init__(self, database=None, panels=None, library=None, link_factory=None, clock=time.time, flags=None):
        self.database = database or DATABASE
        self.panels = panels                     # device_panels.PANELS
        self.library = library                   # INSTRUMENTS root
        self.link_factory = link_factory or (lambda topic: BusLink(topic).open())
        self.clock = clock
        self.flags = flags                       # red_flags.TICKETS, or None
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
        return json.loads(row[0]) if row else None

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

    def tries(self, serial, command):
        """{verdict: n} of every try this unit has had of this command."""
        with self.lock:
            rows = self.db.execute('SELECT verdict, COUNT(*) FROM command_tries WHERE serial IS ? AND command=? '
                                   'GROUP BY verdict', (serial, command)).fetchall()
        return dict(rows)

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
                    'why': 'being certified now'}
        cert = self.latest(slug)
        console = self.panels.console(slug) if self.panels is not None else None
        if console is not None and is_instrument(console[0]) and declared_of(self.library, console[0]):
            return {'slug': slug, 'valid': True, 'verdict': 'declared',
                    'note': 'listen-only, declared on its sheet — answers nothing, so there is nothing to test'}
        try:
            device, frames, _api, text, _roles = self.inputs(slug)
        except ValueError as err:
            return {'slug': slug, 'valid': False, 'why': str(err), 'verdict': (cert or {}).get('verdict')}
        if cert is None:
            return {'slug': slug, 'valid': False, 'why': 'never certified', 'verdict': None}
        out = {'slug': slug, 'verdict': cert['verdict'], 'ts': cert.get('finished'), 'counts': cert.get('counts')}
        why = None
        if cert['verdict'] not in UNLOCK:
            why = f"the last certificate {cert['verdict']}"
        elif str(device.get('serial') or '') != str(cert.get('serial') or ''):
            why = 'a different unit than the one certified'
        elif gui_hash(gui_commands(frames)) != cert.get('gui_hash'):
            why = 'the GUI changed since it was certified'
        elif hashlib.sha256(text.encode()).hexdigest()[:16] != cert.get('sdk_hash'):
            why = 'the SDK changed since it was certified'
        elif self.clock() - (cert.get('finished') or 0) > VALID_DAYS * 86400:
            why = f'older than {VALID_DAYS:g} days'
        out['valid'] = why is None
        if why:
            out['why'] = why
        return out

    def start(self, slug, allow_outputs=False):
        """Begin a certification in the background. Returns (status, error)."""
        if slug in self.runs:
            return self.status(slug), None
        try:
            device, frames, api, text, roles = self.inputs(slug)
        except ValueError as err:
            return None, str(err)
        if declared_of(self.library, device):
            return None, f'{slug} is listen-only, declared on its sheet — it answers nothing, so it is not tested'

        def work():
            link = None
            try:
                link = self.link_factory(device['write_topic'])
                run.link = link
                cert = run.run()
                self.save(cert)
                self.flag(cert)
            except Exception as err:             # noqa: BLE001 — a run that could not finish says so
                # Not `failed`: nothing about the unit was proven either way.
                run.cert.update({'finished': self.clock(), 'verdict': 'aborted', 'tests': run.tests,
                                 'aborted': f'{type(err).__name__}: {err}'})
                self.save(run.cert)
            finally:
                self.runs.pop(slug, None)
                if link is not None and hasattr(link, 'close'):
                    link.close()

        run = Run(slug, device, frames, api, roles, None, allow_outputs=allow_outputs, clock=self.clock,
                  api_text=text)
        self.runs[slug] = run
        threading.Thread(target=work, name=f'certify-{slug}', daemon=True).start()
        return self.status(slug), None

    def flag(self, cert):
        if self.flags is None:
            return
        device = f"visa/{cert.get('family')}/{cert.get('model')}/{cert.get('slug')}"
        for t in cert.get('tests') or []:
            if t['verdict'] == 'fail':
                self.flags.flag(device, cert.get('resource'), t.get('scpi') or t['name'],
                                {'kind': 'failed', 'code': 'gui_certificate_failed',
                                 'why': f"GUI certificate: {t['name']} — {t.get('why', '')}",
                                 'elapsed_ms': sum(int(s.get('ms') or 0) for s in t['steps'])})


# ── the certificate, as a page ──────────────────────────────────────────────
TONE = {'aborted': 'warn', 'pass': 'ok', 'certified': 'ok', 'fail': 'bad', 'failed': 'bad', 'partial': 'warn',
        'withheld': 'warn', 'not exercised': 'warn', 'n/a': 'na'}


def render_html(cert):
    e = lambda x: html.escape(str(x if x is not None else '—'))   # noqa: E731
    when = lambda ts: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)) if ts else '—'  # noqa: E731
    rows = []
    for t in cert.get('tests') or []:
        steps = ''.join(
            f"<li><code>{e(s.get('send'))}</code> → {e(s.get('got', s.get('error')))}"
            f"<span class=ms>{e(s.get('ms'))} ms</span></li>" for s in t.get('steps') or [])
        extra = ''
        if t.get('range'):
            extra += f"<div class=note>range {e(t['range'][0])} … {e(t['range'][1])} (from the {e(t.get('range_from'))})</div>"
        extra += ''.join(f'<div class=note>{e(n)}</div>' for n in t.get('notes') or [])
        if t.get('roles'):
            extra += ''.join(f'<div class=note><b>{e(k)}</b>: {e(v)}</div>' for k, v in t['roles'].items())
        rows.append(
            f"<tr class={TONE.get(t['verdict'], 'na')}><td><span class=pill>{e(t['verdict'])}</span></td>"
            f"<td><b>{e(t['name'])}</b><div class=sub>{e(t.get('verb'))} · <code>{e(t.get('scpi'))}</code></div>"
            f"<div class=sub>{e(t.get('what'))}</div>{extra}"
            f"{'<div class=why>' + e(t['why']) + '</div>' if t.get('why') else ''}</td>"
            f"<td><ul>{steps}</ul></td></tr>")
    counts = ' · '.join(f'{v} {k}' for k, v in sorted((cert.get('counts') or {}).items()))
    verdict = cert.get('verdict', '—')
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>GUI Certificate</title>
<style>
:root {{ --bg:#fbfaf7; --ink:#1d1d1b; --mute:#6b6b66; --line:#dedbd2; --ok:#1f7a3f; --bad:#b3261e; --warn:#9a6a00; --card:#fff; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#141413; --ink:#ecebe6; --mute:#a3a29b; --line:#33332f; --ok:#5cc282; --bad:#f2867e; --warn:#e3b341; --card:#1d1d1b; }} }}
body {{ background:var(--bg); color:var(--ink); font:15px/1.45 system-ui, sans-serif; margin:0; padding:24px 16px; }}
main {{ max-width:1100px; margin:0 auto; }}
header {{ border:2px solid var(--line); border-radius:10px; padding:20px; background:var(--card); }}
h1 {{ margin:0 0 4px; font-size:22px; }} .seal {{ float:right; font-size:20px; font-weight:700; padding:6px 14px; border-radius:8px; border:2px solid; }}
.seal.ok {{ color:var(--ok); }} .seal.bad {{ color:var(--bad); }} .seal.warn {{ color:var(--warn); }}
dl {{ display:grid; grid-template-columns:max-content 1fr; gap:4px 16px; margin:14px 0 0; }} dt {{ color:var(--mute); }} dd {{ margin:0; overflow-wrap:anywhere; }}
table {{ width:100%; border-collapse:collapse; margin-top:18px; background:var(--card); }}
td {{ border-top:1px solid var(--line); padding:8px; vertical-align:top; }} td:first-child {{ width:110px; }}
ul {{ margin:0; padding-left:16px; }} li {{ overflow-wrap:anywhere; }} code {{ font-size:13px; }}
.ms {{ color:var(--mute); margin-left:8px; font-size:12px; }} .sub, .note {{ color:var(--mute); font-size:13px; }}
.why {{ margin-top:4px; font-weight:600; }} .pill {{ font-weight:700; font-size:12px; text-transform:uppercase; }}
tr.ok .pill {{ color:var(--ok); }} tr.bad .pill, tr.bad .why {{ color:var(--bad); }} tr.warn .pill, tr.warn .why {{ color:var(--warn); }}
@media (max-width:700px) {{ td {{ display:block; width:auto !important; }} }}
@media print {{ body {{ background:#fff; color:#000; }} }}
</style></head><body><main>
<header><span class="seal {TONE.get(verdict, 'na')}">{e(verdict).upper()}</span>
<h1>GUI Certificate — {e(cert.get('model'))} <small>{e(cert.get('family'))}</small></h1>
<div class=sub>Every command this unit's GUI drives, tested on this unit.</div>
<dl>
<dt>Unit</dt><dd>{e(cert.get('idn'))}</dd>
<dt>Serial</dt><dd>{e(cert.get('serial'))}</dd><dt>Firmware</dt><dd>{e(cert.get('firmware'))}</dd>
<dt>Resource</dt><dd>{e(cert.get('resource'))}</dd><dt>Panel</dt><dd>{e(cert.get('slug'))}</dd>
<dt>Tested</dt><dd>{when(cert.get('started'))} → {when(cert.get('finished'))}</dd>
<dt>Result</dt><dd>{e(counts)}</dd>
<dt>GUI commands</dt><dd>{e(len(cert.get('gui_commands') or []))} (gui {e(cert.get('gui_hash'))}, sdk {e(cert.get('sdk_hash'))})</dd>
<dt>Outputs</dt><dd>{'allowed to switch on' if cert.get('allow_outputs') else 'kept off; switching on withheld'}</dd>
{'<dt>Aborted</dt><dd>' + e(cert['aborted']) + '</dd>' if cert.get('aborted') else ''}
</dl></header>
<table>{''.join(rows)}</table>
</main></body></html>"""


BOOK = None


def book():
    """The process's book, opened on first use (needs device_panels and the library)."""
    global BOOK
    if BOOK is None:
        import device_panels
        import os_roots
        try:
            import red_flags
            flags = red_flags.TICKETS
        except Exception:                        # noqa: BLE001
            flags = None
        BOOK = Book(panels=device_panels.PANELS, library=os_roots.komand_library(), flags=flags).open()
    return BOOK
