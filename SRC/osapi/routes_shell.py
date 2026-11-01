# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The OS shell's own routes — the shell page, `/api/time`, `/api/health`, the
display registry, frame trees and frames, the module manifests, the app chain,
the widget-engine scripts and the frame host page, and `POST /api/name-devices`.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import json
import os
import posixpath

from osapi.context import ENGINE_ROOT, OS_ROOT, PORTAL_ROOT, REPO_ROOT, device_names
from osapi.apps import project_apps
from osapi.clock import server_time
from osapi.displays import build_tree, frame_relative, frame_root, is_frame_entry, list_displays
from osapi.fs import safe_join
from osapi.pi_node import pi_node
from osapi.routing import GET, POST
from osapi.shell_manifests import engine_scripts, os_modules, render_frame_host, sound_modules

# Both spellings of the frame host: `/FrontEnd/` is the engine's folder name and
# `/engine/` the older alias (see MOUNTS in server.py).
FRAME_HOST_URLS = ('/FrontEnd/apkos-frame-host.html',
                   '/engine/apkos-frame-host.html')


@GET.route('/', '/index.html')
def index(self, path, qs):
    return self.send_file(os.path.join(OS_ROOT, 'index.html'))


@GET.route('/api/time')
def get_time(self, path, qs):
    return self.send_json(server_time())


@GET.route('/api/health')
def get_health(self, path, qs):
    # WHO IS ANSWERING ON THIS PORT, AND OUT OF WHICH CHECKOUT.
    #
    # Exists for the bind guard in `main()`: a second launch asks this
    # of whoever already holds the port, and defers only if the answer
    # is an APK:OS. Deliberately the cheapest route on the server --
    # no disk walk, no display scan -- because it is called on a
    # failure path under a 1.5s timeout by a process about to exit.
    #
    # `repository_root` is the field that earns its place. A root that
    # is not this checkout says the incumbent is the CONTAINER, which
    # is the whole answer to "why is one already up" and stops somebody
    # hunting a stray process on their own bench.
    return self.send_json({
        'component': 'APK:OS',
        'repository_root': REPO_ROOT,
        'portal_root': PORTAL_ROOT,
        'pid': os.getpid(),
    })


@GET.route('/api/displays')
def get_displays(self, path, qs):
    return self.send_json({'displays': list_displays()})


@GET.route('/api/tree')
def get_tree(self, path, qs):
    folder_name = (qs.get('display') or [''])[0]
    # The display may have said its frames live somewhere else.
    folder = frame_root(folder_name)
    if not folder:
        return self.send_json({'error': f'no such display: {folder_name}'}, 404)
    # `?content=0` asks for the listing alone. Anything else — absent,
    # empty, '1' — keeps the inlined bodies, because every reader that
    # exists today expects them and a default that changes under a
    # cached page is a blank shell with no error in it.
    inline = (qs.get('content') or ['1'])[0] not in ('0', 'false', 'no')
    return self.send_json(build_tree(folder, folder_name, inline))


@GET.route('/api/frame')
def get_frame(self, path, qs):
    # One frame, by the path /api/tree already gave for it. This is the
    # route that lets the tree stop being 2.5 MB: a listing plus this is
    # the same information, paid for a tab at a time.
    #
    # NOT /api/file: that one answers TEXT from a different root, caps
    # at 2 MB and has no idea what a display is. This answers parsed
    # JSON from the display's own frame root, so the caller hands the
    # widget engine what it got.
    folder_name = (qs.get('display') or [''])[0]
    folder = frame_root(folder_name)
    if not folder:
        return self.send_json({'error': f'no such display: {folder_name}'}, 404)
    rel = frame_relative(folder_name, (qs.get('path') or [''])[0])
    if not rel or not rel.endswith('.json') or not is_frame_entry(
            posixpath.basename(rel)):
        return self.send_json({'error': f'not a frame: {rel}'}, 400)
    target = safe_join(folder, rel)
    if not target:
        return self.send_json({'error': 'path escapes the frame root'}, 403)
    if not os.path.isfile(target):
        return self.send_json({'error': f'no such frame: {rel}'}, 404)
    try:
        with open(target, 'r', encoding='utf-8') as fh:
            content = json.load(fh)
    except (OSError, ValueError) as exc:
        return self.send_json({'path': rel, 'error': str(exc)}, 500)
    return self.send_json({'display': folder_name,
                           'path': posixpath.join(folder_name, rel),
                           'content': content})


@GET.route('/api/apps')
def get_apps(self, path, qs):
    return self.send_json(project_apps())


@GET.route('/api/os/modules')
def get_os_modules(self, path, qs):
    return self.send_json(os_modules())


@GET.route('/api/os/sound-modules')
def get_sound_modules(self, path, qs):
    return self.send_json(sound_modules())


@GET.route('/api/engine/scripts')
def get_engine_scripts(self, path, qs):
    return self.send_json({'scripts': engine_scripts(),
                           'available': os.path.isdir(ENGINE_ROOT)})


@GET.route('/api/pi-node', '/api/os/pi-node')
def get_pi_node(self, path, qs):
    return self.send_json(pi_node())


@GET.route(*FRAME_HOST_URLS)
def get_frame_host(self, path, qs):
    if not os.path.isdir(ENGINE_ROOT):
        return self.send_error(503, 'Widget engine not available')
    body = render_frame_host().encode('utf-8')
    self.send_response(200)
    self.send_header('Content-Type', 'text/html; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    return self.wfile.write(body)


@POST.route('/api/name-devices')
def post_name_devices(self, path, payload):
    # Label a frame tree the shell built from device panels on the bus
    # (OS/Apps/Frames/bus-panels). The same `name_devices` pass the
    # server's own walks get, so a published device and a walked one
    # wear the same name. Read-only: the tree comes back annotated.
    if not isinstance(payload, dict):
        return self.send_json({'error': 'a frame tree is an object'}, 400)
    if device_names is not None:
        device_names.name_devices(payload)
    return self.send_json(payload)


# The BIM parts catalogue — what a device IS as a matter of the metal — as a
# route, so a softapp (EDITORS.Acoustic.Like.audio's `catalogue`) names an API
# instead of the OS's file layout (`../../../OS/BIM/parts.json`). Read-only; the
# file is the OS repo's to edit. 503, not an empty catalogue, when it is missing
# or unreadable: an absent catalogue and an empty one mean different things.
BIM_PARTS_FILE = os.path.join(OS_ROOT, 'BIM', 'parts.json')


@GET.route('/api/bim/parts')
def get_bim_parts(self, path, qs):
    try:
        with open(BIM_PARTS_FILE, 'r', encoding='utf-8') as fh:
            parts = json.load(fh)
    except (OSError, ValueError) as exc:
        return self.send_json({'error': f'the parts catalogue is missing or unreadable: {exc}',
                               'file': 'OS/BIM/parts.json'}, 503)
    return self.send_json(parts)
