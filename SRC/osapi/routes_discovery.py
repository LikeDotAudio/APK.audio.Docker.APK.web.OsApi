# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The Discovery Engine's status page, relayed — everything under `/discovery/`.

WHY A RELAY. The engine (PODS/POD.THICK/DISCOVERY.Engine, `Plugin-…` supervisor)
serves its own status page on :8120 with host networking. The OS frames pages
from its own origin, and a bench is reached from another machine, so the NMOS
group's "Discovery Engine" window opens `/discovery/` here and this module
passes each request through, path for path — the same shape as `/manager/`
(routes_manager.py), minus the event stream the engine does not have.

The page asks for its data RELATIVE to itself (`api/status`, `api/scan`, …), so
it works both at `http://<host>:8120/` and at `/discovery/` behind this relay.
"""

import os
import urllib.error
import urllib.parse
import urllib.request

from osapi.routing import GET

DISCOVERY_MOUNT = '/discovery/'

# Where the engine answers. Overridable because the container that runs this
# server reaches the host's network as host.docker.internal (WEB.OsApi compose).
DISCOVERY_ORIGIN = os.environ.get('APK_DISCOVERY_ORIGIN', 'http://127.0.0.1:8120').rstrip('/')
DISCOVERY_TIMEOUT_S = 20


def discovery_target(path, query=''):
    """The engine URL for one of our mounted paths, or None (tail passed as it came)."""
    if not path.startswith(DISCOVERY_MOUNT):
        return None
    return DISCOVERY_ORIGIN + '/' + path[len(DISCOVERY_MOUNT):] + (f'?{query}' if query else '')


def discovery_unreachable(self, path, problem):
    """503, never 404: the route is fine, the engine behind it is down."""
    reason = str(problem) or problem.__class__.__name__
    if path.startswith(DISCOVERY_MOUNT + 'api/'):
        return self.send_json({'ok': False,
                               'error': f'the Discovery Engine is not answering on {DISCOVERY_ORIGIN} — {reason}'}, 503)
    body = ('<!doctype html><meta charset="utf-8"><title>Discovery Engine — not answering</title>'
            '<body style="margin:0;display:flex;align-items:center;justify-content:center;height:100vh;'
            'background:#121212;color:#888;font:13px/1.9 system-ui,sans-serif;text-align:center">'
            '<div style="max-width:44em;padding:2em"><strong style="color:var(--apk-accent,#f4902c);'
            'display:block;font-size:18px;margin-bottom:1em">The Discovery Engine is not answering.</strong>'
            f'This shell relays it from <code>{DISCOVERY_ORIGIN}</code>, which said: <code>{reason}</code>.'
            '<br><br>It runs in the DISCOVERY.Engine stack; DockTor starts it with the plugins.</div>'
            ).encode('utf-8')
    self.send_response(503)
    self.send_header('Content-Type', 'text/html; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(body)


def proxy_to_discovery(self, path, query, body=None):
    """Relay one request to the engine and its answer back."""
    request = urllib.request.Request(discovery_target(path, query), data=body,
                                     method='POST' if body is not None else 'GET')
    for header in ('Content-Type', 'Accept'):
        value = self.headers.get(header)
        if value:
            request.add_header(header, value)
    try:
        upstream = urllib.request.urlopen(request, timeout=DISCOVERY_TIMEOUT_S)
    except urllib.error.HTTPError as answer:
        upstream = answer  # the engine's own 4xx is an answer, not a failure
    except (urllib.error.URLError, OSError) as problem:
        return discovery_unreachable(self, path, problem)
    with upstream:
        payload = upstream.read()
        self.send_response(upstream.status)
        self.send_header('Content-Type', upstream.headers.get('Content-Type', 'application/octet-stream'))
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(payload)


@GET.route(DISCOVERY_MOUNT.rstrip('/'))
def get_discovery_root(self, path, qs):
    # The trailing slash is not cosmetic: the page's `api/status` must resolve
    # under /discovery/, not at the OS root.
    self.send_response(301)
    self.send_header('Location', DISCOVERY_MOUNT)
    self.send_header('Content-Length', '0')
    self.end_headers()


@GET.prefix(DISCOVERY_MOUNT)
def get_discovery(self, path, qs):
    return proxy_to_discovery(self, path, urllib.parse.urlparse(self.path).query)
