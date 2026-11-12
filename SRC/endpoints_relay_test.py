# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GET /api/endpoints — the one-route relay of DockTor's /api/endpoints/labels.

    python3 -m pytest PODS/POD.THIN/WEB.OsApi/SRC/endpoints_relay_test.py

A stub DockTor on an ephemeral port stands in for the real one; the relay is
driven through a real ApkOsHandler. No broker, no DockTor.
"""

import http.client
import json
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('APKOS_BROKER_PORT', '9')
os.environ.setdefault('APKOS_QUIET', '1')

import server                          # noqa: E402
from osapi import routes_manager       # noqa: E402

STACK = [{'name': 'Netbox-Worker', 'stack': 'DATABASE.server.NETBOX', 'running': True}]
LABELS = {'endpoints': [{'container': 'NMOS-Registry', 'port': 8010, 'label': 'IS-04 registry'}]}


class StubDockTor(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *_a):
        pass

    def do_GET(self):
        StubDockTor.seen.append(self.path)
        if self.path == '/api/endpoints/labels':
            body, status = json.dumps(LABELS).encode(), 200
        elif self.path.startswith('/api/stack-containers?'):
            body, status = json.dumps(STACK).encode(), 200
        else:
            body, status = b'{"error": "not here"}', 404
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(handler):
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class EndpointsRelay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docktor = serve(StubDockTor)
        cls.osapi = serve(server.ApkOsHandler)

    @classmethod
    def tearDownClass(cls):
        for httpd in (cls.docktor, cls.osapi):
            httpd.shutdown()
            httpd.server_close()

    def ask(self, method, path, base):
        with mock.patch.object(routes_manager, 'DOCKTOR_URL', base):
            conn = http.client.HTTPConnection('127.0.0.1', self.osapi.server_address[1], timeout=10)
            conn.request(method, path)
            r = conn.getresponse()
            raw = r.read()
            conn.close()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw
        return r.status, body

    def up(self):
        return f'http://127.0.0.1:{self.docktor.server_address[1]}'

    def test_relays_the_labels_list(self):
        StubDockTor.seen.clear()
        self.assertEqual(self.ask('GET', '/api/endpoints', self.up()), (200, LABELS))
        self.assertEqual(self.ask('GET', '/api/os/endpoints', self.up()), (200, LABELS))
        self.assertEqual(StubDockTor.seen, ['/api/endpoints/labels'] * 2)

    def test_only_that_one_url_is_ever_asked(self):
        StubDockTor.seen.clear()
        self.ask('GET', '/api/endpoints?x=../../api/container/Broker-Mosquitto/stop', self.up())
        self.assertEqual(self.ask('GET', '/api/endpoints/labels', self.up())[0], 404)
        self.assertEqual(self.ask('GET', '/api/endpoints/../stop', self.up())[0], 404)
        self.assertEqual(self.ask('POST', '/api/endpoints', self.up())[0], 404)
        self.assertEqual(StubDockTor.seen, ['/api/endpoints/labels'])

    def test_one_stack_is_relayed_and_only_its_name_passes(self):
        StubDockTor.seen.clear()
        self.assertEqual(self.ask('GET', '/api/os/stack-containers?stack=DATABASE.server.NETBOX', self.up()), (200, STACK))
        for bad in ('', '?stack=', '?stack=a&stack=b', '?stack=../x', '?stack=a%2Fb', '?stack=a%26all%3D1'):
            self.assertEqual(self.ask('GET', '/api/stack-containers' + bad, self.up())[0], 400, bad)
        self.assertEqual(self.ask('GET', '/api/stack-containers?stack=X&other=1', self.up())[0], 200)
        self.assertEqual(StubDockTor.seen, ['/api/stack-containers?stack=DATABASE.server.NETBOX',
                                            '/api/stack-containers?stack=X'])

    def test_docktor_down_is_503(self):
        status, body = self.ask('GET', '/api/endpoints', f'http://127.0.0.1:{free_port()}')
        self.assertEqual((status, body), (503, {'error': 'docktor unreachable', 'code': 'service_unreachable'}))

    def test_the_timeout_is_two_seconds_and_the_default_is_host_loopback(self):
        self.assertEqual(routes_manager.ENDPOINTS_TIMEOUT_S, 2)
        env = dict(os.environ)
        env.pop('APKOS_DOCKTOR_URL', None)
        import subprocess
        done = subprocess.run([sys.executable, '-c', 'from osapi import routes_manager as r; print(r.DOCKTOR_URL)'],
                              cwd=HERE, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.strip().splitlines()[-1], 'http://127.0.0.1:8765')

if __name__ == '__main__':
    unittest.main()
