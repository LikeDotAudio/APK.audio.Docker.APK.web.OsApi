# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""DockTor, relayed — everything under `/manager/` is the manager's, path for path;
see the note below for why it is proxied and not framed.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from osapi.routing import GET


# --------------------------------------------------------------------------
# DockTor, reached through this server rather than beside it
# --------------------------------------------------------------------------
# The manager is a whole second server -- `APK:PODS/POD.manager/MANAGER.Docktor/bin/K8.runner.py`,
# running in the `DockTor` container -- and the shell frames it as a
# `web` display. It is proxied rather than framed at its own address, for three
# reasons, any one of which is on its own enough:
#
#   · IT IS PUBLISHED ON LOOPBACK. `127.0.0.1:8765` is reachable from the
#     machine running docker and from nowhere else. The shell is meant to be
#     opened from a bench, and a bench is a different machine, so an iframe
#     pointed straight at 8765 is blank everywhere except the one desk.
#   · MIXED CONTENT. This server serves https when a certificate is present
#     (TLS_DIRECTORY), and a browser will not load an http frame inside an https
#     page. It fails silently -- no request, no status, an empty rectangle.
#   · ONE ORIGIN IS ONE ORIGIN. Same-origin is what lets the frame keep its
#     cookies, its EventSource and its POSTs without a CORS negotiation that the
#     manager, which sets no CORS header at all, would lose.
#
# WHAT THIS DOES NOT ADD IS AUTHENTICATION. The manager's own `serve()` says it:
# an API with no auth that can stop and rebuild the bench wants an
# authenticating proxy in front of it. This is not that one. It is a transport,
# and the gate in front of it is the shell's service ladder -- client side, on
# the same honour footing as every other privilege in this OS. Binding this
# server anywhere but loopback therefore hands the whole docker bench to
# whoever can reach it, exactly as `--host` already warns.
MANAGER_MOUNT = '/manager/'

# The address the manager answers on, overridable because the port is the
# container's to choose: docker-compose.manager.yml publishes it and
# APK_MANAGER_PORT names it there. Spelled once, here.
MANAGER_ORIGIN = os.environ.get('APK_MANAGER_ORIGIN', 'http://127.0.0.1:8765').rstrip('/')

# Two timeouts, because the manager has two kinds of route. Every /api read and
# every verb answers in one go; `/api/stream` is Server-Sent Events and answers
# for as long as the tab is open, sending a keepalive comment every 15 seconds.
# One timeout covering both would either cut the log stream off mid-rebuild or
# leave a hung read holding a thread for a minute.
MANAGER_TIMEOUT_S = 20
MANAGER_STREAM_TIMEOUT_S = 45


def manager_target(self, path):
    """The manager URL for one of our mounted paths, or None.

    The tail is passed through exactly as it arrived, still percent-encoded:
    `/api/container/<name>` carries container names, the manager unquotes
    them itself, and quoting an already-quoted name asks after a container
    called `Storage%2DBroker`."""
    if not path.startswith(MANAGER_MOUNT):
        return None
    return MANAGER_ORIGIN + '/' + path[len(MANAGER_MOUNT):]


def manager_unreachable(self, path, problem):
    """The manager is not answering -- said in the caller's own language.

    503, never 404. A 404 here would be a claim about a route, and the route
    is fine; what is down is the container behind it. The shell's web display
    only replaces a frame on 404 or 410 (Apps/Web/mount-web-app), so this
    page is what the window shows, which is the point of writing it out."""
    reason = str(problem) or problem.__class__.__name__
    if path.startswith(MANAGER_MOUNT + 'api/'):
        return self.send_json(
            {'ok': False,
             'error': f'DockTor is not answering on '
                      f'{MANAGER_ORIGIN} — {reason}'}, 503)
    body = (
        '<!doctype html><meta charset="utf-8">'
        '<title>DockTor — not answering</title>'
        '<style>body{margin:0;display:flex;align-items:center;'
        'justify-content:center;height:100vh;background:#121212;color:#888;'
        'font:13px/1.9 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,'
        'sans-serif;text-align:center}div{max-width:44em;padding:2em}'
        'strong{color:#f4902c;display:block;font-size:18px;margin-bottom:1em}'
        'code{color:#f4902c;background:rgba(0,0,0,.4);padding:2px 7px;'
        'border-radius:3px}</style>'
        '<div><strong>DockTor is not answering.</strong>'
        f'This shell relays it from <code>{MANAGER_ORIGIN}</code>, which said: '
        f'<code>{reason}</code>.<br><br>'
        'It runs in the <code>DockTor</code> container. Start it with'
        '<br><br><code>./"APK:PODS/APK:Docktor/SRC/APK.audio.mount.sh"</code>'
        '<br><br>or run it on the host with<br><br>'
        '<code>python3 "APK:PODS/POD.manager/MANAGER.Docktor/bin/K8.runner.py" serve</code>'
        '</div>').encode('utf-8')
    self.send_response(503)
    self.send_header('Content-Type', 'text/html; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(body)


def proxy_to_manager(self, path, query, body=None):
    """Relay one request to the manager and its answer back.

    A HEAD arrives here as the GET it is routed as, and HeadSink drops the
    body on the way out -- so the manager is never sent a method its own
    handler would have to grow a case for."""
    url = manager_target(self, path) + (f'?{query}' if query else '')
    method = 'POST' if body is not None else 'GET'
    request = urllib.request.Request(url, data=body, method=method)
    # Only the headers that change the ANSWER. Hop-by-hop headers, Host and
    # Content-Length are the transport's to set, and forwarding a stale
    # Content-Length onto a body urllib is re-framing is how a POST hangs.
    for header in ('Content-Type', 'Accept'):
        value = self.headers.get(header)
        if value:
            request.add_header(header, value)

    streaming = path == MANAGER_MOUNT + 'api/stream'
    timeout = MANAGER_STREAM_TIMEOUT_S if streaming else MANAGER_TIMEOUT_S
    try:
        upstream = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as answer:
        # The manager's own 4xx is an answer, not a failure: it carries the
        # JSON the client is waiting to parse.
        upstream = answer
    except (urllib.error.URLError, OSError) as problem:
        return manager_unreachable(self, path, problem)

    content_type = upstream.headers.get('Content-Type',
                                        'application/octet-stream')
    with upstream:
        if 'text/event-stream' in content_type:
            return relay_manager_stream(self, upstream, content_type)
        payload = upstream.read()
        self.send_response(upstream.status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(payload)


def relay_manager_stream(self, upstream, content_type):
    """The log stream, held open and flushed line by line.

    FLUSHED, not buffered. Server-Sent Events are only live if each event
    leaves as it arrives; a buffer here would deliver a rebuild's whole log
    at the end of the rebuild, which is the one moment it stops being worth
    watching. Read small and write straight through.

    The socket timeout is the manager's 15-second keepalive plus room. A
    stream that goes quiet past that is dropped rather than held, and
    EventSource reconnects on its own -- see the client's `openStream`."""
    self.send_response(200)
    self.send_header('Content-Type', content_type)
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    # read1, not read: `read(n)` fills its buffer before returning, so it
    # would hold every event until 64 KB of log had accumulated. read1
    # returns what one socket read produced, which is one event.
    read = getattr(upstream, 'read1', None) or (lambda n: upstream.read(1))
    try:
        while True:
            chunk = read(65536)
            if not chunk:
                return
            self.wfile.write(chunk)
            self.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        # The tab closed, or the manager went away. Either way there is
        # nobody to tell.
        return


@GET.route(MANAGER_MOUNT.rstrip('/'))
def get_manager_root(self, path, qs):
    # The manager owns this whole prefix, so `/manager/api/...` is matched by
    # the prefix route below and never falls into the `/api/` 404 fallback.
    # The client asks for its assets relative to the page, so the
    # trailing slash is not cosmetic: without it `manager.css` resolves
    # to `/manager.css` at the OS root and the page loads unstyled.
    self.send_response(301)
    self.send_header('Location', MANAGER_MOUNT)
    self.send_header('Content-Length', '0')
    self.end_headers()
    return


@GET.prefix(MANAGER_MOUNT)
def get_manager(self, path, qs):
    return proxy_to_manager(
        self, path, urllib.parse.urlparse(self.path).query)


# --------------------------------------------------------------------------
# The bench's endpoint list, relayed from DockTor — ONE route, read-only
# --------------------------------------------------------------------------
# Owner decision (2026-10-30): browsers get the bench port list through
# DockTor's read-only `GET /api/endpoints/labels` (MANAGER.Docktor 42624f8), and
# this server relays exactly that one URL at `GET /api/endpoints` (behind the
# gateway, `/api/os/endpoints`). NOTHING ELSE of DockTor is reachable this way:
# no path, no query string and no method is passed through — the relay always
# asks the one fixed URL — so the rest of an unauthenticated API that can stop
# the bench stays where it is. (`/manager/*` above is the separate, operator
# relay of the whole client.)
#
# WHERE: APKOS_DOCKTOR_URL, default the host loopback DockTor binds. In the
# container (a bridge, `apk-audio_default`) host loopback is not reachable, so
# the compose points this at host.docker.internal — see Docker/docker-compose.yml
# for what DockTor has to listen on for that to answer.
DOCKTOR_URL = os.environ.get('APKOS_DOCKTOR_URL', 'http://127.0.0.1:8765').rstrip('/')
ENDPOINTS_PATH = '/api/endpoints/labels'
ENDPOINTS_TIMEOUT_S = 2
ENDPOINTS_MAX_BYTES = 4 * 1024 * 1024


@GET.route('/api/endpoints')
def get_endpoints(self, path, qs):
    url = DOCKTOR_URL + ENDPOINTS_PATH
    try:
        upstream = urllib.request.urlopen(url, timeout=ENDPOINTS_TIMEOUT_S)
    except urllib.error.HTTPError as answer:
        upstream = answer                         # DockTor's own error is an answer
    except (urllib.error.URLError, OSError, ValueError):
        return self.send_json({'error': 'docktor unreachable', 'code': 'service_unreachable'}, 503)
    with upstream:
        try:
            raw = upstream.read(ENDPOINTS_MAX_BYTES + 1)
        except OSError:
            return self.send_json({'error': 'docktor unreachable', 'code': 'service_unreachable'}, 503)
        status = upstream.status
    if len(raw) > ENDPOINTS_MAX_BYTES:
        return self.send_json({'error': 'docktor answered more than 4 MB'}, 502)
    try:
        payload = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return self.send_json({'error': 'docktor answered something that is not JSON'}, 502)
    return self.send_json(payload, status)


# --------------------------------------------------------------------------
# One stack's containers, relayed from DockTor — the SECOND read-only route
# --------------------------------------------------------------------------
# Owner decision (2026-11-05, root ROAD-3512): a window may see every container
# of ONE stack, including those that publish no port (the NetBox window's
# Worker, Postgres and Valkeys). DockTor's labels listener answers
# `GET /api/stack-containers?stack=<stack>` with trimmed rows; this relays
# exactly that: the only thing passed through is the one stack name, checked
# here against the same plain-name rule DockTor applies, and re-encoded.
STACK_CONTAINERS_PATH = '/api/stack-containers'
STACK_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$')


@GET.route('/api/stack-containers')
def get_stack_containers(self, path, qs):
    stacks = (qs or {}).get('stack') or []
    if len(stacks) != 1 or not STACK_NAME.match(stacks[0] or ''):
        return self.send_json({'error': 'stack=<one stack name> is required'}, 400)
    url = (DOCKTOR_URL + STACK_CONTAINERS_PATH + '?'
           + urllib.parse.urlencode({'stack': stacks[0]}))
    try:
        upstream = urllib.request.urlopen(url, timeout=ENDPOINTS_TIMEOUT_S + 8)
    except urllib.error.HTTPError as answer:
        upstream = answer
    except (urllib.error.URLError, OSError, ValueError):
        return self.send_json({'error': 'docktor unreachable', 'code': 'service_unreachable'}, 503)
    with upstream:
        try:
            raw = upstream.read(ENDPOINTS_MAX_BYTES + 1)
        except OSError:
            return self.send_json({'error': 'docktor unreachable', 'code': 'service_unreachable'}, 503)
        status = upstream.status
    if len(raw) > ENDPOINTS_MAX_BYTES:
        return self.send_json({'error': 'docktor answered more than 4 MB'}, 502)
    try:
        payload = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return self.send_json({'error': 'docktor answered something that is not JSON'}, 502)
    return self.send_json(payload, status)
