# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The simulated instruments and fixtures the gui_certificate tests share: a tiny SCPI unit,
its SDK, its GUI frames, a stacking unit, the panels a Book reads. Named `_test` so the
source checks (bus_test: no topic root spelled literally) read it as test code; it holds no tests."""

import json

import gui_certificate as gc


class FakeUnit:
    """A tiny SCPI instrument. `limits` per header; anything unknown is -113."""

    def __init__(self, serial='MY123', limits=None, enums=None, reject_cls=False):
        self.state = {'VOLT': '1.0', 'FUNC': 'VOLT', 'OUTP': '0', 'BEEP': '1'}
        self.limits = limits or {'VOLT': (0.0, 20.0)}
        self.enums = enums or {'FUNC': ('VOLT', 'VOLT:AC', 'RES'), 'OUTP': ('0', '1'), 'BEEP': ('0', '1')}
        self.errors, self.serial, self.reject_cls = [], serial, reject_cls
        self.sent = []

    def ask(self, command, timeout=None):
        self.sent.append(command)
        out = None
        for part in command.split(';'):
            out = self.one(part.strip())
        if isinstance(out, dict):
            return {'command': command, **out, 'elapsed_ms': 3}
        return {'command': command, 'raw': out, 'elapsed_ms': 3} if out is not None else \
            {'command': command, 'done': True, 'elapsed_ms': 3}

    def one(self, c):
        u = c.upper()
        if u == '*IDN?':
            return f'ACME,M1,{self.serial},1.2.3'
        if u == ':SYSTEM:ERROR?':
            return self.errors.pop(0) if self.errors else '+0,"No error"'
        if u == '*CLS':
            if not self.reject_cls:
                self.errors.clear()
            return None
        if u == '*RST':
            self.state.update({'VOLT': '0.0', 'OUTP': '0'})
            return None
        if u == '*OPC?':
            return '1'
        if u == '*TRG':
            self.errors.append('-211,"Trigger ignored"')
            return None
        head, _, value = c.partition(' ')
        head_u = head.upper().lstrip(':').rstrip('?')
        if head_u not in self.state:
            self.errors.append('-113,"Undefined header"')
            return {'error': 'timed out'} if head.endswith('?') else None
        if head.endswith('?'):
            if value.upper() in ('MIN', 'MAX'):
                if head_u not in self.limits:
                    self.errors.append('-224,"Illegal parameter value"')
                    return {'error': 'timed out'}
                lo, hi = self.limits[head_u]
                return repr(lo if value.upper() == 'MIN' else hi)
            return self.state[head_u] if head_u != 'FUNC' else f'"{self.state[head_u]}"'
        if head_u in self.limits:
            lo, hi = self.limits[head_u]
            if not lo <= float(value) <= hi:
                self.errors.append('-222,"Data out of range"')
                return None
        if head_u in self.enums:
            v = {'ON': '1', 'OFF': '0'}.get(value.upper(), value)
            v = ''.join(ch for ch in v if not ch.islower()) or v       # SCPI takes the long form too
            if v not in self.enums[head_u]:
                self.errors.append('-224,"Illegal parameter value"')
                return None
            value = v
        self.state[head_u] = value
        return None


API = {'model': 'M1', 'family': 'DMM', 'endpoints': {
    'get': {'Read_IDN': {'scpi': '*IDN?', 'returns': {'type': 'STR'}},
            'Get_Volt': {'scpi': 'VOLT?', 'returns': {'count': 1, 'type': 'NR3'}},
            'Get_Error_Queue': {'scpi': ':SYSTem:ERRor?'}},
    'set': {'Set_Volt': {'scpi': 'VOLT <value>', 'arg': {'kind': 'numeric', 'limits': 'query', 'min': 0, 'max': 20}},
            'Set_Func': {'scpi': ':FUNC <value>', 'arg': {'kind': 'enum', 'values': ['VOLTage', 'VOLTage:AC', 'RESistance']}},
            'Set_Outp': {'scpi': 'OUTP <state>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
            'Set_Beep': {'scpi': 'BEEP <value>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}}},
    'do': {'Reset_Device': {'scpi': '*RST'}, 'Calibrate': {'scpi': ':CAL:ALL'},
           'Sanitize': {'scpi': ':SYSTem:SECurity:IMMediate'}, 'Lan_Restart': {'scpi': ':SYSTem:COMMunicate:LAN:UPDate'},
           'Beep': {'scpi': ':SYSTem:BEEPer'}},
    'set': {}}}
API['endpoints']['set'] = {
    'Set_Volt': {'scpi': 'VOLT <value>', 'arg': {'kind': 'numeric', 'limits': 'query', 'min': 0, 'max': 20}},
    'Set_Func': {'scpi': ':FUNC <value>', 'arg': {'kind': 'enum', 'values': ['VOLTage', 'VOLTage:AC', 'RESistance']}},
    'Set_Outp': {'scpi': 'OUTP <state>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
    'Set_Beep': {'scpi': 'BEEP <value>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}},
    'Set_Lan_Ip': {'scpi': ':SYSTem:COMMunicate:LAN:IPADdress <value>', 'arg': {'kind': 'string'}}}


def frames(*commands):
    fields = {f'f{i}': {'komand_handler': {'komand_type': v, 'command': c}} for i, (v, c) in enumerate(commands)}
    return [('0_X/0_X.json', {'X': {'blocks': {'B': {'fields': fields}}}})]


GUI = frames(('get', 'Get_Volt'), ('set', 'Set_Volt'), ('set', 'Set_Func'), ('set', 'Set_Outp'), ('do', 'Reset_Device'))
DEVICE = {'type': 'DMM', 'model': 'M1', 'serial': 'MY123', 'write_topic': 'APK.audio/System/Protocols/visa/Device/DMM/M1/DevX/Write'}


def run(unit, gui=GUI, api=API, roles=('metering', 'source'), **kw):
    return gc.Run('M1_MY123', DEVICE, gui, api, list(roles), unit, sleep=lambda s: None, **kw).run()


def named(cert, name):
    return next(t for t in cert['tests'] if t['name'] == name)


class StackingUnit(FakeUnit):
    """Answers a stack the way a real unit does: one answer per question, joined by `;`."""

    def ask(self, command, timeout=None):
        self.sent.append(command)
        answers = []
        for part in command.split(';'):
            out = self.one(part.strip().lstrip(':') if part.strip().startswith(':V') else part.strip())
            if isinstance(out, dict):
                return {'command': command, **out, 'elapsed_ms': 3}
            if out is not None:
                answers.append(out)
        return {'command': command, 'raw': ';'.join(answers), 'elapsed_ms': 3} if answers else \
            {'command': command, 'done': True, 'elapsed_ms': 3}


def stack_api(scpi='VOLT?;:OUTP?'):
    api = json.loads(json.dumps(API))
    api['endpoints']['get']['Get_Outp'] = {'scpi': 'OUTPut?', 'returns': {'type': 'NR1'}}
    api['endpoints']['nab'] = {'All': {'scpi': scpi}}
    return api


class FakePanels:
    def __init__(self):
        self.device = dict(DEVICE)
        self.gui = GUI

    def console(self, key):
        return (self.device, self.gui) if key == 'M1_MY123' else None


class Modulating(FakeUnit):
    """AM can be switched on only while FUNC is not RES (the 33220A will not modulate NOISE)."""

    def __init__(self, never=False, **kw):
        super().__init__(**kw)
        self.state.update({'FUNC': 'RES', 'AM': '0'})
        self.enums['AM'] = ('0', '1')
        self.never = never

    def one(self, c):
        head, _, value = c.partition(' ')
        if head.upper() == 'AM' and value.upper() in ('ON', '1') and (self.never or self.state['FUNC'] == 'RES'):
            self.errors.append('-221,"Settings conflict; not able to modulate this function"')
            return None
        return super().one(c)


MOD_API = json.loads(json.dumps(API))
MOD_API['endpoints']['set']['Set_Am'] = {'scpi': 'AM <value>', 'arg': {'kind': 'bool', 'values': ['OFF', 'ON']}}
MOD_GUI = frames(('set', 'Set_Func'), ('set', 'Set_Am'), ('set', 'Set_Volt'))
