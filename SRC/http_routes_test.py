# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The HTTP surface the OS shell consumes — real requests, a fixture tree, no broker.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC          (or SRC/check.sh)

ApkOsHandler is served on 127.0.0.1:<ephemeral> in this process, over a portal
built in a temporary folder (one display with one frame, the core modules, one
instrument api.json), so every answer below is the server's own and nothing
depends on the monorepo's trees or on a broker: APKOS_BROKER_PORT points at a
port nothing listens on, and the publishing routes are driven with `bus`'s
publishers replaced, the way device_panels_test.py drives a feed.

These are CONTRACT tests: the shape the shell parses (field names, status
codes, the /api/os fold, the deprecation headers on alias spellings), not the
bench's contents.
"""

import http.client
import importlib.util
import json
import os
import re
import sys
import threading
from http.server import ThreadingHTTPServer

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))

# Every module from this folder caches the roots it resolved at import; the
# fixture portal only takes if they are imported fresh, after the environment.
def _purge():
    for name, module in list(sys.modules.items()):
        path = getattr(module, '__file__', None) or ''
        if path.startswith(HERE + os.sep) and not name.endswith('_test'):
            del sys.modules[name]


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(content if isinstance(content, str) else json.dumps(content))


API = {'model': '34401A', 'family': 'DMM', 'manufacturer': 'HP', 'notes': 'fixture',
       'summary': {'get': 1}, 'endpoints': {'get': {'Get_Volt_DC': {'scpi': 'MEAS:VOLT:DC?'}}}}


@pytest.fixture(scope='module')
def served(tmp_path_factory):
    portal = str(tmp_path_factory.mktemp('portal'))
    osd = os.path.join(portal, 'OS')
    _write(os.path.join(osd, 'index.html'), '<!doctype html><title>shell</title>')
    _write(os.path.join(osd, 'Test Display', 'display.json'),
           {'name': 'Test Display', 'icon': '🧪', 'group': 'Testing', 'subGroup': 'Fixtures'})
    _write(os.path.join(osd, 'Test Display', '1_Tab', 'panel.json'), {'type': 'OcaPanel', 'x': 1})
    for rel in ('core/namespace/namespace.js', 'core/state/state.js', 'core/boot/boot.js',
                'Apps/thing/thing.js', 'Apps/thing/thing.css'):
        _write(os.path.join(osd, rel), '/* fixture */\n')
    _write(os.path.join(osd, 'system', 'builder.tasks.json'), {'tasks': []})
    _write(os.path.join(portal, 'Instruments', 'INSTRUMENT.DMM', '34401A', '34401A.api.json'), API)
    _write(os.path.join(portal, 'Instruments', 'INSTRUMENT.DMM', 'thing.json'),
           {'family': 'DMM', 'roles': ['inputs', 'metering'], 'about': 'fixture meters'})
    os.makedirs(os.path.join(portal, 'FrontEnd'), exist_ok=True)
    # Two Softapps: one listed, one retired with `"menu": false` over a build marker.
    _write(os.path.join(portal, 'Softapps', 'LAB', 'LAB.Live', 'index.html'), '<title>live</title>')
    _write(os.path.join(portal, 'Softapps', 'LAB', 'LAB.Live', 'display.json'), {'name': 'Live'})
    _write(os.path.join(portal, 'Softapps', 'LAB', 'LAB.Retired', 'Cargo.toml'), '[package]\n')
    _write(os.path.join(portal, 'Softapps', 'LAB', 'LAB.Retired', 'index.html'), '<title>gone</title>')
    _write(os.path.join(portal, 'Softapps', 'LAB', 'LAB.Retired', 'display.json'),
           {'name': 'Retired', 'menu': False})

    saved = {k: os.environ.get(k) for k in (
        'APKOS_PORTAL_ROOT', 'APKOS_REPO_ROOT', 'APKOS_KOMAND_LIBRARY', 'APKOS_BROKER_PORT',
        'APKOS_QUIET', 'APKOS_DEVICE_PANELS_DIR')}
    os.environ.update(APKOS_PORTAL_ROOT=portal, APKOS_REPO_ROOT=portal,
                      APKOS_KOMAND_LIBRARY=os.path.join(portal, 'Instruments'),
                      APKOS_BROKER_PORT='9', APKOS_QUIET='1',
                      APKOS_DEVICE_PANELS_DIR=os.path.join(portal, '.panels'))
    _purge()
    sys.path.insert(0, HERE)
    spec = importlib.util.spec_from_file_location('apkos_server_under_test',
                                                  os.path.join(HERE, 'server.py'))
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.ApkOsHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield server, httpd.server_address[1], portal
    httpd.shutdown()
    httpd.server_close()
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _purge()


def ask(served, method, path, body=None):
    _server, port, _portal = served
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=20)
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    conn.request(method, path, body=data, headers={'Content-Type': 'application/json'})
    response = conn.getresponse()
    raw = response.read()
    headers = dict(response.getheaders())
    conn.close()
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = raw
    return response.status, headers, parsed


# ------------------------------------------------------------- the shell's reads

def test_displays_lists_the_fixture_display(served):
    status, headers, body = ask(served, 'GET', '/api/displays')
    assert status == 200 and headers['Content-Type'] == 'application/json'
    display = next(d for d in body['displays'] if d['folder'] == 'Test Display')
    for key in ('id', 'name', 'folder', 'icon', 'group', 'subGroup', 'kind', 'frames', 'topic', 'role'):
        assert key in display, key
    assert display['icon'] == '🧪' and display['frames'] == 1 and display['kind'] == 'frames'
    assert display['topic'] == 'APK.audio/Gui/Display/' + display['id']
    assert not any(d['folder'] == 'system' for d in body['displays'])


def test_api_os_prefix_is_the_same_route(served):
    assert ask(served, 'GET', '/api/os/displays')[2] == ask(served, 'GET', '/api/displays')[2]
    # ...and the two routes that live under the prefix keep their names
    assert ask(served, 'GET', '/api/os/modules')[0] == 200
    assert ask(served, 'GET', '/api/modules')[0] == 404


def test_os_modules_orders_core_first_and_boot_last(served):
    status, _h, body = ask(served, 'GET', '/api/os/modules')
    assert status == 200
    scripts = body['js'] if 'js' in body else body['scripts']
    names = [s if isinstance(s, str) else s.get('path') for s in scripts]
    assert names[0].endswith('core/namespace/namespace.js')
    assert names[-1].endswith('core/boot/boot.js')
    assert any(n.endswith('Apps/thing/thing.js') for n in names)


def test_tree_inlines_frames_and_content_0_lists_only(served):
    status, _h, tree = ask(served, 'GET', '/api/tree?display=Test%20Display')
    assert status == 200
    text = json.dumps(tree)
    assert 'panel.json' in text and 'OcaPanel' in text
    status, _h, listing = ask(served, 'GET', '/api/tree?display=Test%20Display&content=0')
    assert status == 200 and 'panel.json' in json.dumps(listing) and 'OcaPanel' not in json.dumps(listing)
    assert ask(served, 'GET', '/api/tree?display=Nope')[0] == 404


def test_frame_reads_one_frame_by_its_tree_path(served):
    status, _h, body = ask(served, 'GET', '/api/frame?display=Test%20Display&path=1_Tab/panel.json')
    assert status == 200 and body['content'] == {'type': 'OcaPanel', 'x': 1}
    assert ask(served, 'GET', '/api/frame?display=Test%20Display&path=x.txt')[0] == 400
    assert ask(served, 'GET', '/api/frame?display=Test%20Display&path=../../x.json')[0] in (403, 404)


def test_devices_answers_with_no_bench(served):
    status, _h, body = ask(served, 'GET', '/api/devices')
    assert status == 200 and isinstance(body, dict)
    assert body.get('count', 0) == 0


def test_instrument_api_catalogue_and_one_model(served):
    status, headers, body = ask(served, 'GET', '/api/instrument/api')
    assert status == 200 and 'Deprecation' not in headers
    assert body['count'] == 1 and body['devices'][0]['model'] == '34401A'
    assert body['devices'][0]['family'] == 'DMM'
    status, _h, one = ask(served, 'GET', '/api/instrument/api?model=34401a')
    assert status == 200 and one['endpoints']['get']['Get_Volt_DC']['scpi'] == 'MEAS:VOLT:DC?'
    assert ask(served, 'GET', '/api/instrument/api?model=NOPE')[0] == 404
    status, _h, health = ask(served, 'GET', '/api/instrument/DMM/34401A/health')
    assert status == 200 and health['health'] == 'healthy'


def test_families_carry_their_thing_json_roles(served):
    # SPOG and the touch pad lay a box by these (ROAD-3516): the catalogue line
    # carries its family's roles, and /api/instrument/families lists them all.
    _s, _h, body = ask(served, 'GET', '/api/instrument/api')
    assert body['devices'][0]['roles'] == ['inputs', 'metering']
    status, _h, fams = ask(served, 'GET', '/api/instrument/families')
    assert status == 200 and fams['families']['DMM'] == {'roles': ['inputs', 'metering'], 'about': 'fixture meters'}


@pytest.mark.parametrize('alias,successor', [
    ('/api/instruments', '/api/instrument/api'),
    ('/api/instrument', '/api/instrument/api'),
    ('/api/instruments/34401A', '/api/instrument/34401A'),
    ('/api/device/api', '/api/instrument/api'),
])
def test_alias_spellings_answer_and_say_they_are_deprecated(served, alias, successor):
    status, headers, _body = ask(served, 'GET', alias)
    assert status == 200
    assert headers['Deprecation'] == 'true'
    assert headers['Sunset'].endswith('2027 00:00:00 GMT')
    assert headers['Link'] == f'<{successor}>; rel="successor-version"'


def test_device_routes_that_are_not_the_api_are_not_deprecated(served):
    status, headers, _b = ask(served, 'GET', '/api/device/groups')
    assert status in (200, 501) and 'Deprecation' not in headers


def test_health_and_time(served):
    _server, _port, portal = served
    status, _h, body = ask(served, 'GET', '/api/health')
    assert status == 200 and body['component'] == 'APK:OS' and body['portal_root'] == portal
    status, _h, body = ask(served, 'GET', '/api/os/time')
    assert status == 200 and body['v'] == 1          # TIME.SynchNTP's client refuses any other
    for key in ('received_ms', 'received_ns', 'replied_ms', 'resolution_ns', 'sync', 'server'):
        assert key in body, key
    status, _h, body = ask(served, 'GET', '/api/pi-node')
    assert status == 200 and 'domains' in body
    status, _h, body = ask(served, 'GET', '/api/os/pi-node')
    assert status == 200 and 'domains' in body


def test_unknown_api_is_json_404_and_shell_is_served(served):
    status, headers, body = ask(served, 'GET', '/api/no/such/thing')
    assert status == 404 and body == {'ok': False, 'error': 'no such endpoint: /api/no/such/thing', 'code': 'http_not_found'}
    status, headers, body = ask(served, 'GET', '/')
    assert status == 200 and b'<title>shell</title>' in body
    status, _h, _b = ask(served, 'GET', '/APK:OS/index.html')
    assert status == 200


def test_head_answers_like_get_without_a_body(served):
    status, headers, body = ask(served, 'HEAD', '/api/displays')
    assert status == 200 and body == b'' and int(headers['Content-Length']) > 0


def test_fs_and_file_stay_inside_their_root(served):
    status, _h, body = ask(served, 'GET', '/api/fs?root=os&path=')
    assert status == 200 and any(i['name'] == 'Test Display' for i in body['items'])
    assert ask(served, 'GET', '/api/file?path=../../etc/passwd')[0] == 404
    status, _h, body = ask(served, 'GET', '/api/file?root=os&path=index.html')
    assert status == 200 and '<title>shell</title>' in body['text']


def test_manager_root_redirects_to_the_slash(served):
    status, headers, _b = ask(served, 'GET', '/manager')
    assert status == 301 and headers['Location'] == '/manager/'


def test_bim_parts_are_not_served_here_any_more(served):
    # Device types live in DATABASE.server.BIM (/api/bim/*, through the gateway).
    assert ask(served, 'GET', '/api/os/bim/parts')[0] == 404


def test_apps_skip_a_folder_whose_display_json_says_menu_false(served):
    status, _h, body = ask(served, 'GET', '/api/apps')
    text = json.dumps(body)
    assert status == 200 and 'LAB.Live' in text and 'LAB.Retired' not in text


def test_netbox_restates_no_address_and_no_token(served):
    with_env = {k: os.environ.pop(k, None) for k in ('NETBOX_URL', 'NETBOX_API_TOKEN')}
    try:
        status, _h, body = ask(served, 'GET', '/api/netbox/config')
    finally:
        os.environ.update({k: v for k, v in with_env.items() if v is not None})
    assert status == 200 and body == {'address': None, 'token': None, 'status': 'no token configured'}


# ------------------------------------------------- cad.like.audio/big-picture@2

CAD_CONTRACTS = os.path.join(HERE, '..', '..', 'Softapps', 'EDITORS', 'EDITORS.CAD.Like.audio', 'contract')


def _contract(version='big-picture@2'):
    folder = os.path.join(CAD_CONTRACTS, version)
    path = os.path.join(folder, 'samples.json')
    if not os.path.isfile(path):
        pytest.skip('the CAD contract is not in this checkout')
    with open(path, encoding='utf-8') as fh:
        samples = json.load(fh)
    with open(os.path.join(folder, 'big-picture.schema.json'), encoding='utf-8') as fh:
        schema = json.load(fh)
    return samples, schema['$defs']


def _has_required(body, definition):
    missing = [k for k in definition.get('required', []) if k not in body]
    assert not missing, f'missing {missing} in {body}'


def _records(portal):
    system = os.path.join(portal, 'OS', 'system')
    return os.path.join(system, 'big-picture.ifc'), os.path.join(system, 'big-picture.json')


def _clear(portal):
    for target in _records(portal):
        if os.path.exists(target):
            os.remove(target)


def test_big_picture_v1_samples_still_validate(served):
    from osapi.big_picture import validate_big_picture
    samples, _defs = _contract('big-picture@1')
    for name in ('read', 'readEmpty', 'write'):
        assert validate_big_picture(samples[name]['sheet']) == [], name


@pytest.mark.parametrize('route', ['/api/v2/big-picture', '/api/os/v2/big-picture'])
def test_big_picture_v2_read_save_and_conflict_in_contract_shapes(served, route):
    _server, _port, portal = served
    samples, defs = _contract()
    ifc_file, _json_file = _records(portal)
    _clear(portal)

    status, _h, empty = ask(served, 'GET', route)
    assert status == 200
    _has_required(empty, defs['read'])
    assert empty == samples['readEmpty']

    write = dict(samples['write'], base=None)     # a first save quotes no digest
    status, _h, saved = ask(served, 'POST', route, write)
    assert status == 200, saved
    _has_required(saved, defs['saved'])
    assert (saved['placements'], saved['connectors'], saved['groups']) == (3, 2, 2)
    with open(ifc_file, encoding='utf-8', newline='') as fh:
        assert fh.read() == samples['write']['ifc']   # byte for byte, never re-serialised

    status, _h, read = ask(served, 'GET', route)
    assert status == 200 and read['digest'] == saved['digest'] and read['exists'] is True
    assert read['ifc'] == samples['write']['ifc'] and read['schema'] == samples['read']['schema']
    _has_required(read, defs['read'])

    stale = dict(samples['write'], base='not-the-digest')
    status, _h, conflict = ask(served, 'POST', route, stale)
    assert status == 409
    _has_required(conflict, defs['refused'])
    assert conflict['digest'] == saved['digest']

    status, _h, again = ask(served, 'POST', route, dict(samples['write'], base=saved['digest']))
    assert status == 200 and again['digest'] == saved['digest']    # the same sheet is the same bytes

    for body in ({'ifc': 'not step', 'base': saved['digest']},
                 {'schema': 'cad.like.audio/big-picture@1', 'ifc': samples['write']['ifc']},
                 {'sheet': {'placements': []}}):
        status, _h, refused = ask(served, 'POST', route, body)
        assert status == 400, body
        _has_required(refused, defs['refused'])
    _clear(portal)


def test_big_picture_v2_refuses_a_broken_group_tree_and_a_runaway(served):
    _server, _port, portal = served
    samples, _defs = _contract()
    _clear(portal)
    text = samples['write']['ifc']
    rack = re.search(r"^#(\d+)=IFCELEMENTASSEMBLY\(", text, re.M).group(1)
    bench = re.search(r"^#(\d+)=IFCGROUP\('[^']*',#\d+,'Bench'", text, re.M).group(1)
    n = max(int(m) for m in re.findall(r'^#(\d+)=', text, re.M)) + 1
    looped = text.replace('ENDSEC;\nEND-ISO-10303-21;',
                          f"#{n}=IFCRELAGGREGATES('3xtraAggregatesGuid000',$,$,$,#{rack},(#{bench}));\n"
                          'ENDSEC;\nEND-ISO-10303-21;')
    status, _h, refused = ask(served, 'POST', '/api/v2/big-picture', dict(samples['write'], ifc=looped, base=None))
    assert status == 400 and any('inside itself' in p for p in refused['problems']), refused

    from osapi.big_picture import MAX_BIG_PICTURE_BYTES
    huge = text.replace('ENDSEC;\nEND-ISO-10303-21;', '/*' + 'x' * MAX_BIG_PICTURE_BYTES + '*/ENDSEC;\nEND-ISO-10303-21;')
    status, _h, refused = ask(served, 'POST', '/api/v2/big-picture', dict(samples['write'], ifc=huge, base=None))
    assert status == 413 and 'larger than 4 MB' in refused['error']
    assert not os.path.exists(_records(portal)[0])


@pytest.mark.parametrize('route', ['/api/v1/big-picture', '/api/big-picture', '/api/os/v1/big-picture'])
def test_big_picture_v1_is_read_only_and_reads_the_ifc_record(served, route):
    _server, _port, portal = served
    samples, _defs = _contract()
    v1, v1defs = _contract('big-picture@1')
    ifc_file, json_file = _records(portal)
    _clear(portal)

    status, headers, empty = ask(served, 'GET', route)
    assert status == 200 and empty['sheet']['exists'] is False and empty['digest'] is None
    _has_required(empty, v1defs['read'])
    assert headers['Deprecation'] == 'true' and headers['Sunset'] == 'Fri, 01 Jan 2027 00:00:00 GMT'
    assert headers['Link'] == '</api/v2/big-picture>; rel="successor-version"'

    # a sheet filed as JSON before IFC still opens, so the CAD can file it as IFC
    with open(json_file, 'w', encoding='utf-8') as fh:
        json.dump(v1['write']['sheet'], fh)
    status, _h, legacy = ask(served, 'GET', route)
    assert status == 200 and legacy['sheet']['exists'] is True
    assert legacy['sheet']['placements'] == v1['write']['sheet']['placements']

    status, _h, saved = ask(served, 'POST', '/api/v2/big-picture', dict(samples['write'], base=None))
    assert status == 200, saved
    status, _h, read = ask(served, 'GET', route)
    assert status == 200 and read['digest'] == saved['digest']
    _has_required(read, v1defs['read'])
    _has_required(read['sheet'], v1defs['sheet'])
    sheet = {k: v for k, v in read['sheet'].items() if k not in ('saved_at', 'exists')}
    assert sheet == samples['$sheet']

    status, headers, gone = ask(served, 'POST', route, v1['write'])
    assert status == 410 and 'read-only' in gone['error'] and gone['successor'] == '/api/v2/big-picture'
    assert headers['Sunset'] == 'Fri, 01 Jan 2027 00:00:00 GMT'
    with open(ifc_file, encoding='utf-8', newline='') as fh:
        assert fh.read() == samples['write']['ifc']     # the v1 write touched nothing
    _clear(portal)


# ------------------------------------------------------------------ the writes

def test_post_rejects_bad_json_and_unknown_routes(served):
    assert ask(served, 'POST', '/api/poke', b'not json')[0] == 400
    assert ask(served, 'POST', '/api/no/such')[0] == 404
    assert ask(served, 'POST', '/api/builder/run', {'task': 'nope'})[0] == 404


def test_poke_refuses_an_address_ping_would_not_be_handed(served):
    status, _h, body = ask(served, 'POST', '/api/poke', {'address': 'a;rm -rf'})
    assert status == 400 and 'not an address' in body['error']


def test_device_command_only_publishes_a_declared_control(served):
    server, _port, _portal = served
    import bus
    sent = []
    original = bus.publish_one
    bus.publish_one = lambda *a, **k: sent.append((a, k))
    try:
        status, _h, body = ask(served, 'POST', '/api/device/command',
                               {'topic': 'APK.audio/System/Nope', 'value': 1})
    finally:
        bus.publish_one = original
    assert status == 404 and sent == []


def test_name_devices_returns_the_tree_it_was_given(served):
    status, _h, body = ask(served, 'POST', '/api/name-devices', {'children': []})
    assert status == 200 and body == {'children': []}
    assert ask(served, 'POST', '/api/name-devices', [1])[0] == 400


def test_put_refuses_anything_but_a_gantt_project(served):
    status, _h, body = ask(served, 'PUT', '/somewhere/else.json', b'{}')
    assert status == 400 and 'not a GANTT project path' in body['error']


def test_delete_answers_only_under_netgear(served):
    assert ask(served, 'DELETE', '/api/displays')[0] == 404


# ------------------------------------------------------------- the module shape

def test_names_build_os_manifests_reads_stay_on_server(served):
    server, _port, _portal = served
    for name in ('read_manifest', 'build_tree', 'display_source', 'ENGINE_ROOT', 'render_frame_host',
                 'engine_scripts', 'list_displays', 'os_modules', 'sound_modules', 'project_apps',
                 'komand_skills', 'mission_cycles', 'ApkOsHandler', 'main', 'write_snapshots'):
        assert hasattr(server, name), name


def test_every_documented_route_is_registered(served):
    from osapi.routing import GET, POST
    for path in ('/api/displays', '/api/tree', '/api/frame', '/api/search', '/api/komands', '/api/devices',
                 '/api/engine/scripts', '/api/fs', '/api/file', '/api/builder/tasks', '/api/mission/cycles',
                 '/api/builder/job', '/api/documents', '/api/discovery/sweep', '/api/chime',
                 '/api/device/groups', '/api/apps', '/api/os/modules', '/api/os/sound-modules',
                 '/api/instrument/status', '/api/instrument/gui', '/api/network/candidates'):
        assert GET.find(path) is not None, path
    for path in ('/api/builder/run', '/api/bench/program', '/api/poke', '/api/document', '/api/capture',
                 '/api/machine/command', '/api/instrument/send', '/api/discovery/sweep', '/api/chime',
                 '/api/device/group/command', '/api/device/command', '/api/big-picture',
                 '/api/v2/big-picture', '/api/intake/receive', '/api/missions/plan'):
        assert POST.find(path) is not None, path
    assert GET.find('/api/netgear/switches') is not None and GET.find('/manager/api/x') is not None


# ------------------------------------------------------------- capture setups (ROAD-3508)

def test_a_capture_setup_round_trips_and_only_the_device_is_required(served, tmp_path):
    import capture_setups
    capture_setups._STORE = capture_setups.Store(str(tmp_path / capture_setups.FILE_NAME))   # never the bench's file
    device = 'visa/DMM/34401A/DevttyUSB3'
    status, _h, body = ask(served, 'POST', '/api/os/captures/setup', {'name': 'Bench DMM'})
    assert status == 400 and 'device is required' in body['error']
    setup = {'device': device, 'name': 'Bench DMM', 'units': {'Reading/Value': 'V DC'}}
    import bus
    sent, was = [], (bus.publish_one, bus.available)
    bus.publish_one = lambda t, p, retain=False, **_k: sent.append((t, json.loads(p), retain))
    bus.available = lambda: True
    try:
        status, _h, saved = ask(served, 'POST', '/api/os/captures/setup', setup)
    finally:
        bus.publish_one, bus.available = was
    assert status == 200 and saved['units'] == {'Reading/Value': 'V DC'} and saved['ts'] > 0
    assert sent == [('APK.audio/System/Captures/Setup/visa-DMM-34401A-DevttyUSB3', saved, True)]   # on the bus too
    status, _h, at = ask(served, 'GET', f'/api/os/captures/setup?device={device}')
    assert status == 200 and at['name'] == 'Bench DMM'
    assert ask(served, 'GET', '/api/captures/setups')[2]['setups'][device]['units'] == {'Reading/Value': 'V DC'}
    assert ask(served, 'GET', f'/api/os/captures/setup?device={device}&ts=1')[0] == 404
    from osapi.routing import GET
    assert GET.find('/api/os/captures/recording') is not None
    capture_setups._STORE = None


def test_a_value_is_named_one_at_a_time_and_a_rename_keeps_every_alias(served, tmp_path):
    import capture_setups
    capture_setups._STORE = capture_setups.Store(str(tmp_path / capture_setups.FILE_NAME))
    device = 'visa/Power/66102A/Dev730-1'
    volt, curr = 'Reading/RoundRobin/VOLT', 'Reading/RoundRobin/CURR'
    ask(served, 'POST', '/api/os/captures/setup', {'device': device, 'units': {volt: 'V DC'}, 'aliases': {volt: 'Rail +12 V'}})
    ask(served, 'POST', '/api/os/captures/setup', {'device': device, 'aliases': {curr: 'Rail +12 V load'}})
    status, _h, saved = ask(served, 'POST', '/api/os/captures/setup', {'device': device, 'name': 'Rack PSU', 'purpose': ''})
    assert status == 200 and saved['name'] == 'Rack PSU'
    assert saved['aliases'] == {volt: 'Rail +12 V', curr: 'Rail +12 V load'} and saved['units'] == {volt: 'V DC'}
    _s, _h, forgot = ask(served, 'POST', '/api/os/captures/setup', {'device': device, 'aliases': {curr: ''}})
    assert forgot['aliases'] == {volt: 'Rail +12 V'} and forgot['name'] == 'Rack PSU'
    history = ask(served, 'GET', f'/api/os/captures/setups?device={device}')[2]['setups']
    assert len(history) == 4 and history[-1]['aliases'] == {volt: 'Rail +12 V'}    # every naming kept, in time
    assert capture_setups.auto_alias('Reading/module_settings/meas_voltage') == 'meas voltage'
    assert capture_setups.auto_alias('Nab/Get_Frequency_Aperture') == 'Frequency Aperture'
    assert capture_setups.auto_alias('Reading/meter_reading/value') == 'meter_reading value'.replace('_', ' ')
    capture_setups._STORE = None


# ------------------------------------------------------------- F (FOCUS) and K (KILL) on a capture track

def test_focus_and_kill_are_retained_per_unit_and_letting_go_clears_the_topic(served):
    import bus
    sent, was = [], (bus.publish_one, bus.available)
    bus.publish_one = lambda t, p, retain=False, **_k: sent.append((t, p, retain))
    bus.available = lambda: True
    device = 'visa/DMM/34401A/DevttyUSB0'
    try:
        assert ask(served, 'POST', '/api/os/captures/focus', {'on': True})[0] == 400
        assert ask(served, 'POST', '/api/os/captures/kill', {'device': '44.44.44.222', 'on': True})[0] == 400
        status, _h, body = ask(served, 'POST', '/api/os/captures/focus', {'device': device, 'on': True})
        assert status == 200 and body['sent'] is True and body['focus'] is True
        status, _h, body = ask(served, 'POST', '/api/os/captures/kill', {'device': device, 'on': True})
        assert status == 200 and body['kill'] is True
        ask(served, 'POST', '/api/captures/focus', {'device': device, 'on': False})
        assert ask(served, 'POST', '/api/os/captures/focus', {'device': device, 'on': True, 'scale': 'tall'})[0] == 400
        ask(served, 'POST', '/api/os/captures/focus', {'device': device, 'on': True, 'scale': 40})
        assert ask(served, 'POST', '/api/os/captures/arm', {'device': device, 'on': True, 'leaves': 'x'})[0] == 400
        ask(served, 'POST', '/api/os/captures/arm', {'device': device, 'on': True, 'leaves': ['Reading/a/value', 'Reading/a/value']})
    finally:
        bus.publish_one, bus.available = was
    root = 'APK.audio/System/Protocols/capture-recorder/incoming'
    assert [(t, r) for t, _p, r in sent] == [(f'{root}/focus/visa-DMM-34401A-DevttyUSB0', True),
                                            (f'{root}/kill/visa-DMM-34401A-DevttyUSB0', True),
                                            (f'{root}/focus/visa-DMM-34401A-DevttyUSB0', True),
                                            (f'{root}/focus/visa-DMM-34401A-DevttyUSB0', True),
                                            (f'{root}/arm/visa-DMM-34401A-DevttyUSB0', True)]
    assert json.loads(sent[3][1])['scale'] == 10.0, 'the thickness is clamped to 10×'
    assert sent[4][0] == f'{root}/arm/visa-DMM-34401A-DevttyUSB0' and sent[4][2] is True
    assert json.loads(sent[4][1])['leaves'] == ['Reading/a/value']
    on = json.loads(sent[0][1])
    assert on['device'] == device and on['on'] is True and on['ts'] > 0
    assert 'scale' not in on, 'no scale given: none sent (back to back)'
    assert sent[2][1] == '', 'let go: the retained topic is cleared, nothing left behind'
    status, _h, body = ask(served, 'GET', '/api/os/captures/controls')
    assert status == 200 and set(body) >= {'focus', 'focus_scale', 'killed', 'armed', 'running'}


# ------------------------------------------------------------- MUTE / UNMUTE a repeating reading

def test_mute_is_sent_once_not_retained_and_the_recorders_word_is_served(served):
    import bus
    sent, was = [], (bus.publish_one, bus.available)
    bus.publish_one = lambda t, p, retain=False, **_k: sent.append((t, p, retain))
    bus.available = lambda: True
    device, leaf = 'visa/DMM/34401A/DevttyUSB3', 'Reading/Get_Math_Stats/minimum'
    try:
        assert ask(served, 'POST', '/api/os/captures/mute', {'device': device, 'on': True})[0] == 400
        assert ask(served, 'POST', '/api/os/captures/mute', {'device': device, 'leaf': 'status', 'on': True})[0] == 400
        status, _h, body = ask(served, 'POST', '/api/os/captures/mute', {'device': device, 'leaf': leaf, 'on': True, 'by': 'test'})
        assert status == 200 and body['sent'] is True and body['mute'] is True
        ask(served, 'POST', '/api/captures/mute', {'device': device, 'leaf': leaf, 'on': False})
    finally:
        bus.publish_one, bus.available = was
    topic = 'APK.audio/System/Protocols/capture-recorder/incoming/mute'
    assert [(t, r) for t, _p, r in sent] == [(topic, False), (topic, False)], 'a command, never retained'
    on, off = json.loads(sent[0][1]), json.loads(sent[1][1])
    assert (on['device'], on['leaf'], on['on'], on['by']) == (device, leaf, True, 'test') and off['on'] is False
    status, _h, body = ask(served, 'GET', '/api/os/captures/repeats')
    assert status == 200 and set(body) >= {'repeating', 'muted', 'running'}
