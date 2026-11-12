# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The OS API reports through the contract: error replies carry catalogue codes,
a 5xx is an error LogLine, a problem is retained and cleared once (ROAD-3695)."""

import json

import report


def capture(monkeypatch):
    sent = []
    monkeypatch.setattr(report, 'publish', lambda t, p, r: sent.append((t, p, r)))
    monkeypatch.setattr(report, '_STATE', {'client': None, 'tried': False, 'raised': {}})
    return sent


def test_an_error_reply_gets_the_catalogue_code_its_status_names():
    from apkaudio_contracts import problems
    assert report.with_code({'error': 'no such device'}, 404)['code'] == 'http_not_found'
    assert report.with_code({'error': 'x'}, 501)['code'] == 'osapi_module_missing'
    assert report.with_code({'error': 'x'}, 503)['code'] == 'http_server_error'
    assert report.with_code({'error': 'x', 'code': 'service_unreachable'}, 503)['code'] == 'service_unreachable'
    assert report.with_code({'ok': True}, 200) == {'ok': True}
    assert report.with_code([1, 2], 400) == [1, 2]
    for status in (400, 403, 404, 413, 500, 501, 502, 503, 504):
        assert problems.is_known(report.error_code(status, {'error': 'x'})), status


def test_a_5xx_is_an_error_line_and_a_4xx_is_not(monkeypatch):
    sent = capture(monkeypatch)
    assert report.reply_failed(404, '/api/x', {'error': 'gone'}) is False
    assert report.reply_failed(503, '/manager/ps', {'error': 'docktor unreachable', 'code': 'service_unreachable'})
    (topic, payload, retain), = sent
    line = json.loads(payload)
    assert topic == 'APK.audio/System/Log/osapi/error' and retain is False
    assert (line['code'], line['subject']) == ('service_unreachable', '/manager/ps')


def test_a_problem_is_raised_again_counted_and_cleared_once(monkeypatch):
    sent = capture(monkeypatch)
    report.raise_problem('service_unreachable', 'DockTor', 'no answer on :8765')
    report.raise_problem('service_unreachable', 'DockTor', 'no answer on :8765')
    records = [json.loads(p) for t, p, r in sent if '/System/Problems/' in t]
    assert [r['count'] for r in records] == [1, 2] and records[0]['raised_at'] == records[1]['raised_at']
    assert report.clear_problem('service_unreachable', 'DockTor') is True
    assert sent[-1][1] == '' and sent[-1][2] is True
    assert report.clear_problem('service_unreachable', 'DockTor') is False


def test_before_start_nothing_opens_a_socket():
    assert report._client() is None or report._STATE.get('started')
