# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The tone stepper and the catch-up, on a fake bus and a fake clock."""

import json

import capture_store as cs  # noqa: E402
import tone_stepper as t

GEN = 'visa/Generator/33210A/DevMY48000299'
DMM = 'visa/DMM/34401A/DevttyUSB0'
SCOPE = 'visa/Oscilloscope/54641D/Dev76'

LIB = {
    GEN: {'set': {'Set_Frequency': {'scpi': 'FREQuency <freq>', 'scpi_fast': 'FREQ <freq>', 'args': ['freq']}},
          'nab': {'Get_Output_State': {'scpi': 'OUTPut?'}}},
    DMM: {'nab': {'Fetch_Existing': {'scpi': ':FETCh?', 'scpi_fast': ':FETC?'},
                  'meter_reading': {'scpi': 'FUNCtion?;:READ?'},
                  'Read_Next': {'scpi': ':READ?'}}},
    SCOPE: {'nab': {'measure_1': {'scpi': ':MEAS:SOUR CHAN1;:MEAS:VRMS?'}}},
}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def rig(monkeypatch, recording=(DMM, SCOPE, GEN)):
    monkeypatch.setattr(t, '_endpoints', lambda _lib, dev: LIB.get(dev, {}))
    sent, clock = [], Clock()
    store = t.Store(':memory:').open()
    s = t.Stepper(store, lambda topic, payload, retain: sent.append((topic, payload, retain)),
                  lambda: list(recording), library='lib', clock=clock, ladder=[0.1, 0.3, 1, 3, 10], rnd=lambda: 0.5,
                  write_to=lambda d, c, by, ttl: cs.write_to(d, c, by, ttl, running=gated))
    return s, sent, clock


gated = False     # the recorder agent's gate (ROAD-3553); most tests read the direct form


def test_with_the_recorder_agent_running_a_catch_up_is_a_request_to_its_gate(monkeypatch):
    global gated
    gated = True
    try:
        s, sent, clock = rig(monkeypatch)
        s._heard_landing(json.dumps({'device': GEN, 'freq_hz': 1000.0, 'at': clock.now, 'by': 'someone'}), clock.now)
        clock.now += 0.15
        s.tick()
        assert sent, 'a catch-up was asked'
        topic, payload, retain = sent[0]
        assert topic == cs.RELAY_TOPIC and retain is False
        assert json.loads(payload) == {'device': DMM, 'command': ':READ?', 'by': 'tone-stepper', 'ttl_s': t.CATCH_UP_TTL_S}
    finally:
        gated = False


def reply(s, dev, command, clock, raw=None, error=None, done=None):
    env = {'command': command}
    if raw is not None:
        env['raw'] = raw
    if error:
        env['error'] = error
    if done:
        env['done'] = True
    s.on_message(t.device_topic(dev, 'Reply'), json.dumps(env).encode(), clock.now)


def test_helpers():
    assert t.fill('FREQ <freq>', 1234.0) == 'FREQ 1234'
    assert t.log_uniform(20, 20000, lambda: 0.5) == 632.5          # the geometric middle
    assert t.log_uniform(20, 20000, lambda: 0.0) == 20
    assert t.device_of(t.device_topic(DMM, 'Reply')) == DMM
    assert t.catch_up_query(LIB[DMM], DMM, {}) == ':READ?'          # not FETCh? (the last one), not a stack
    assert t.catch_up_query(LIB[SCOPE], SCOPE, {}) == ''            # its measures set a source first
    assert t.catch_up_query(LIB[SCOPE], SCOPE, {SCOPE: ':MEAS:VRMS?'}) == ':MEAS:VRMS?'
    assert t.catch_up_query(LIB[DMM], DMM, {DMM: 'off'}) == ''
    assert t.step_command(LIB[GEN]) == 'FREQ <freq>'


def test_not_armed_sends_nothing(monkeypatch):
    s, sent, clock = rig(monkeypatch)
    for _ in range(50):
        clock.now += 1
        s.tick()
    assert sent == []
    assert s.status()['armed'] is None


def test_refuses_a_device_without_a_frequency_set(monkeypatch):
    s, sent, _ = rig(monkeypatch)
    state, why = s.start(DMM)
    assert state is None and 'Set_Frequency' in why
    assert s.start(GEN, 100, 50)[0] is None


def test_step_lands_then_everyone_catches_up_on_the_ladder(monkeypatch):
    s, sent, clock = rig(monkeypatch)
    state, why = s.start(GEN, 20, 20000)
    assert why is None and state['armed']['device'] == GEN
    s.tick()
    assert sent == [(t.device_topic(GEN, 'Write'), 'FREQ 632.5', False)]   # frequency only
    sent.clear()

    clock.now += 0.05
    reply(s, GEN, 'FREQ 632.5', clock, done=True)
    landing = [p for p in sent if '/Captures/Landing/' in p[0]]
    assert landing and json.loads(landing[0][1])['freq_hz'] == 632.5 and landing[0][2] is True
    at = clock.now
    sent.clear()

    clock.now = at + 0.1
    s.tick()
    assert sent == [(t.device_topic(DMM, 'Write'), ':READ?', False)]       # not the scope, not the generator
    sent.clear()

    clock.now = at + 0.3                                                   # still busy: skipped, not queued
    s.tick()
    assert sent == [] and s.status()['catch_up']['skipped_busy'] == 1
    reply(s, DMM, ':READ?', clock, raw='+1.2345E-01')
    slot = [p for p in sent if '/Captures/CatchUp/' in p[0]]                # the answer fills its slot too
    assert len(slot) == 1 and slot[0][0].endswith('/CatchUp/visa-DMM-34401A-DevttyUSB0') and slot[0][2] is True
    doc = json.loads(slot[0][1])
    assert (doc['generator'], doc['freq_hz'], doc['rung_s'], doc['value'], doc['error']) == \
        (GEN, 632.5, 0.1, '+1.2345E-01', None)
    sent.clear()

    clock.now = at + 1
    s.tick()
    assert sent == [(t.device_topic(DMM, 'Write'), ':READ?', False)]
    reply(s, DMM, ':READ?', clock, raw='+1.2400E-01')

    hist = s.history()
    assert hist[0]['freq_hz'] == 632.5
    assert [(c['rung_s'], c['value']) for c in hist[0]['catch_ups']] == [(0.1, '+1.2345E-01'), (1, '+1.2400E-01')]

    sent.clear()
    clock.now = at + 10 + t.STEP_GAP_S - 0.01                              # the next step waits for the ladder
    s.tick()
    assert not any(p[0].endswith(f'{GEN.split("/", 1)[1]}/Write') for p in sent)
    clock.now = at + 10 + t.STEP_GAP_S
    s.tick()
    assert (t.device_topic(GEN, 'Write'), 'FREQ 632.5', False) in sent


def test_a_refused_step_disarms_and_says_why(monkeypatch):
    s, sent, clock = rig(monkeypatch)
    s.start(GEN)
    s.tick()
    reply(s, GEN, 'FREQ 632.5', clock, error='-222,"Data out of range"')
    st = s.status()
    assert st['armed'] is None and 'Data out of range' in st['why']


def test_no_answer_disarms(monkeypatch):
    s, sent, clock = rig(monkeypatch)
    s.start(GEN)
    s.tick()
    clock.now += t.STEP_TIMEOUT_S + 1
    s.tick()
    assert s.status()['armed'] is None and 'no answer' in s.status()['why']


def test_someone_elses_landing_is_caught_up_on_but_an_old_retained_one_is_not(monkeypatch):
    s, sent, clock = rig(monkeypatch)
    topic = 'APK.audio/System/Captures/Landing/x'
    s.on_message(topic, json.dumps({'device': GEN, 'freq_hz': 1000, 'at': clock.now - 3600, 'by': 'hand'}))
    s.on_message(topic, json.dumps({'device': GEN, 'freq_hz': 1000, 'at': clock.now, 'by': 'hand'}))
    clock.now += 0.1
    s.tick()
    assert sent == [(t.device_topic(DMM, 'Write'), ':READ?', False)]
    assert len(s.history()) == 1


def test_a_catch_up_with_no_answer_still_fills_its_slot(monkeypatch):
    """Silence is the record too: the slot says why there was no reading."""
    s, sent, clock = rig(monkeypatch)
    s.start(GEN)
    s.tick()
    reply(s, GEN, 'FREQ 632.5', clock, done=True)
    at = clock.now
    clock.now = at + 0.1
    s.tick()
    sent.clear()
    clock.now = at + 0.1 + t.CATCH_UP_TIMEOUT_S + 0.01
    s.tick()
    slot = [json.loads(p[1]) for p in sent if '/Captures/CatchUp/' in p[0]]
    assert slot and slot[0]['value'] is None and slot[0]['answered'] is None and slot[0]['error'] == 'no answer'
