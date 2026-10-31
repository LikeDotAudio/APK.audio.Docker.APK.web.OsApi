# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The shell's own manifests: widget-engine scripts, OS / sound modules, the frame host page.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import os
import posixpath
import re

from osapi.context import ENGINE_ROOT, OS_ROOT


# --------------------------------------------------------------------------
# Widget engine manifest — the ordered script list the engine loads
# --------------------------------------------------------------------------

SCRIPT_RE = re.compile(
    r'<script\b([^>]*?)\bsrc\s*=\s*"(?P<src>[^"]+)"([^>]*)>', re.IGNORECASE)


# A `src` splits at the first `?`: the path is what normalises, the query is
# what must survive it. `?v=1` is a cache-buster and dropping it would hand the
# reader a URL for the same file with the shell's caching turned back on.
def _script_path(source):
    return source.split('?', 1)[0]


def _script_query(source):
    return '?' + source.split('?', 1)[1] if '?' in source else ''


def engine_scripts(html=None):
    """Ordered script manifest scraped from APK.audio's index.html.

    Keeping the manifest derived (not copied) means the engine can gain a widget
    without APK:OS being edited — the shell asks the server what to load.

    `html`, when given, is scraped instead of the file on disk. Reading disk is
    right for the live API and for this default — a developer running the
    server wants the engine it is actually serving — but wrong for
    build_os_manifests.py, whose two callers write COMMITTED files: reading
    disk there means a peer's mid-edit index.html becomes a committed fact the
    next time anybody's commit_paths.sh names them. That caller passes the
    copy at HEAD instead. PLAN-956.01.
    """
    if html is None:
        index = os.path.join(ENGINE_ROOT, 'index.html')
        if not os.path.isfile(index):
            return []
        with open(index, 'r', encoding='utf-8') as fh:
            html = fh.read()
    scripts = []
    for match in SCRIPT_RE.finditer(html):
        attributes = (match.group(1) or '') + (match.group(3) or '')
        source = match.group('src')
        if source.startswith(('http://', 'https://', '//')):
            continue
        scripts.append({
            # `src` is passed through unchanged. The frame host is served from
            # INSIDE /engine/ precisely so these relative URLs -- and the
            # relative fetches the scripts make for their own assets (panel WASM,
            # splash images) -- resolve the way they do in APK.audio.
            'src': source,
            # The same script, addressed absolutely. Normalised rather than
            # concatenated because a `src` is allowed to climb OUT of the engine
            # folder -- the heartbeat panel loads the kit's own pattern from
            # `../APK:OS/Midi/…` so that the arrangement it draws is the one the
            # shell books, and a naive prefix turned that into the
            # `/engine/APK:OS/…` of no file on this server. Nothing reads this
            # field today; a manifest that publishes a URL nobody can fetch is
            # how it stops being true for the reader that arrives next.
            'url': posixpath.normpath(posixpath.join('/engine/', _script_path(source)))
                   + _script_query(source),
            'babel': 'text/babel' in attributes,
            'module': 'type="module"' in attributes,
        })
    return scripts


# --------------------------------------------------------------------------
# Module manifest — the shell discovers its own code by walking folders, the
# same way it discovers displays. Adding a function folder is enough.
# --------------------------------------------------------------------------

# core/namespace creates window.OS and core/state fills it; nothing else can run
# before them. core/boot runs the OS and must therefore be last. Everything in
# between only attaches functions to OS, so its order does not matter.
MODULE_FIRST = ['core/namespace/namespace.js', 'core/state/state.js']
MODULE_LAST = ['core/boot/boot.js']

SKIP_MODULE_DIRS = {'system', 'node_modules', '__pycache__'}

# A `*.test.js` beside the file it tests is a node script, not a shell module: it
# opens with `require`, which the browser does not have. Serving one is worse
# than a single broken script -- a test that names its subject `const OS` at top
# level declares a global lexical binding the instant it is parsed, then throws on
# `require` before that binding is ever initialised. From there an uninitialised
# `OS` shadows `window.OS` for every script loaded after it and every function
# called after it, so one node-only file reports `OS is not defined` in a hundred
# places that are fine. Tests run under node; nothing here serves them.
SKIP_MODULE_SUFFIXES = ('.test.js',)

# THE SOUND SITE'S FOLDERS ARE NOT THE SHELL'S. Midi and Mixer are an audio
# engine — a context, sequencers on timers, the Sampler's DSP — and while they
# were walked into this manifest they ran in the shell's own window, so a
# worklet stuck in `process()` or a busy loop in a pad handler froze the
# desktop with them. They are served to their own pages now (`Midi/index.html`,
# `Mixer/index.html`, and the headless `Midi/site/host.html`), from the sound
# site, in a sandboxed frame that is another renderer process. Top-level names
# only: a folder called `Midi` deeper in the tree is not the engine.
# PLAN-3315.01.
SOUND_SITE_DIRS = ('Midi', 'Mixer')

# The one file the shell still takes back out of them. The heartbeat CLOCK is a
# phase-locked loop over the bench's GO messages and makes no sound — Re-Cycle
# and the check-in light read the hour off it — while the drums that play it
# stay on the sound site. Lent by name rather than moved, because the widget
# engine's script list and nine node tests already address it where it is.
SOUND_SITE_LENT = ['Midi/heartbeat/heartbeat-clock.js',
                   # The .mid READER, not the player: Settings refuses a welcome
                   # file that does not parse at the moment it is picked, and the
                   # shell hands the sound host a parsed song rather than bytes.
                   'Midi/smf/read-midi-file.js']

# What the sound pages borrow from the shell's tree: functions that draw
# nothing, schedule nothing and sound nothing, loaded ahead of the engine so its
# `OS.escapeText` and `OS.readBusEvent` mean what they mean in the shell.
# Named, not walked — a borrowed file is a dependency, and one the engine
# picked up by accident is the coupling this split exists to end.
#
# The rig claim is NOT among them. It holds a broker connection of its own and
# draws the "held silent" bar, both of which are the shell's; the shell claims
# the room and tells the engine `rigHeld` over the port (Midi/site/stand-ins).
SOUND_SITE_SHARED = [
    'core/namespace/namespace.js',
    'core/state/state.js',
    'Header/auth/identity.js',
    'DataBus/errors/read-bus-error.js',
    'DataBus/errors/read-bus-exit.js',
    'DataBus/reading/read-bus-event.js',
    # `recycleReadNumber`, the one reader the desk's bus leaves share with
    # Re-Cycle's. Every other function in the file is inert until called.
    'Apps/Recycle/plan/recycle-bus.js',
    # OS.accent / OS.accentRgba: the brand token for a canvas (the sampler's
    # waveform), read off the contract bundle the sound site already loads.
    'core/theme/accent.js',
]


def os_modules():
    css, js = [], []
    for root, dirs, files in os.walk(OS_ROOT):
        top = root == OS_ROOT
        dirs[:] = [d for d in sorted(dirs)
                   if not d.startswith('.') and d not in SKIP_MODULE_DIRS
                   and not (top and d in SOUND_SITE_DIRS)]
        for name in sorted(files):
            if name.startswith('.') or name.endswith(SKIP_MODULE_SUFFIXES):
                continue
            rel = posixpath.join(
                *os.path.relpath(os.path.join(root, name), OS_ROOT).split(os.sep))
            if name.endswith('.css'):
                css.append(rel)
            elif name.endswith('.js'):
                js.append(rel)

    js += [m for m in SOUND_SITE_LENT
           if os.path.isfile(os.path.join(OS_ROOT, *m.split('/')))]

    ordered = [m for m in MODULE_FIRST if m in js]
    ordered += [m for m in js if m not in MODULE_FIRST and m not in MODULE_LAST]
    ordered += [m for m in MODULE_LAST if m in js]
    # core/theme first so component stylesheets can override the base tokens.
    css.sort(key=lambda p: (0 if p.startswith('core/theme/') else 1, p))
    return {'css': css, 'js': ordered}


# The sound site's own order. The port goes first because every engine file
# that publishes reaches for `OS.busClient`, and the port is what that is on a
# page with no broker of its own; the boot goes last for the reason core/boot
# does. The loader itself is the page's, not a module.
SOUND_SITE_FIRST = ('Midi/site/port/', 'Midi/site/stand-ins/')
SOUND_SITE_LAST = ['Midi/site/boot/boot-sound-site.js']
SOUND_SITE_LOADER = 'Midi/site/load-sound-site.js'
# The watchdog agent for sound pages NOT built on this engine (the Sampler's own
# page loads it on a script tag). The engine's pages have the real port, so a
# second listener for the same hello would be one too many.
SOUND_SITE_AGENT = 'Midi/site/agent/sound-agent.js'

# The Sampler's audio layer and faceplates, as the packages the sound pages load
# with ordinary script tags, BY PAGE. Portal paths, because the Sampler is not
# under APK:OS. `dist/fx.js` is the scope-wrapped bundle of libControl/Effects
# that replaced `load-sampler-dsp.js`'s `new Function` loader.
#
# Three lists because the three pages want three different things and one of
# them conflicts: `dist/app.js` carries the engines as well as the Pads and the
# Sequencer, so a page holding it must not hold `fx.js` too — the second load
# re-registers every plugin and resets the desk's units. The host plays through
# the desk and draws nothing, so it takes the engines alone.
SAMPLER_PORTAL = 'APK:Softapps/AUDIO/AUDIO.Sampler/'
SOUND_SITE_PACKAGES = {
    'host': [SAMPLER_PORTAL + 'dist/fx.js'],
    'mixer': [SAMPLER_PORTAL + 'vendor/react.production.min.js',
              SAMPLER_PORTAL + 'vendor/react-dom.production.min.js',
              SAMPLER_PORTAL + 'dist/fx.js',
              SAMPLER_PORTAL + 'dist/gui.js'],
    'midi': [SAMPLER_PORTAL + 'vendor/react.production.min.js',
             SAMPLER_PORTAL + 'vendor/react-dom.production.min.js',
             SAMPLER_PORTAL + 'dist/app.js'],
}


def sound_modules():
    """What a page on the sound site loads: the engine, never the shell.

    The shell's stylesheets come along — a Midi window drawn without the
    shell's tokens is a different-looking window — but none of its scripts
    except the pure ones SOUND_SITE_SHARED names. PLAN-3315.01.
    """
    css = list(os_modules()['css'])
    js = []
    for folder in SOUND_SITE_DIRS:
        base = os.path.join(OS_ROOT, folder)
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs)
                       if not d.startswith('.') and d not in SKIP_MODULE_DIRS]
            for name in sorted(files):
                if name.startswith('.') or name.endswith(SKIP_MODULE_SUFFIXES):
                    continue
                rel = posixpath.join(
                    *os.path.relpath(os.path.join(root, name), OS_ROOT).split(os.sep))
                if name.endswith('.css'):
                    css.append(rel)
                elif name.endswith('.js') and rel not in (SOUND_SITE_LOADER, SOUND_SITE_AGENT):
                    js.append(rel)

    first = [m for prefix in SOUND_SITE_FIRST for m in js if m.startswith(prefix)]
    middle = [m for m in js if m not in first and m not in SOUND_SITE_LAST]
    ordered = [m for m in SOUND_SITE_SHARED
               if os.path.isfile(os.path.join(OS_ROOT, *m.split('/')))]
    ordered += first + middle + [m for m in SOUND_SITE_LAST if m in js]
    return {'css': css, 'packages': SOUND_SITE_PACKAGES, 'js': ordered}


FRAME_HOST_TEMPLATE = os.path.join(OS_ROOT, 'system', 'frame-host.template.html')


def render_frame_host(html=None, template=None):
    """The frames-display host page, with the engine's script tags injected.

    Served from inside the engine folder — /FrontEnd/apkos-frame-host.html, and
    /engine/... for anything still asking by the old name — so every relative
    URL inside the engine resolves against the engine folder, unchanged.

    `build_os_manifests.py` writes this same page to disk for the published
    site, which has no Python to render it per request.

    `html` and `template` are forwarded to `engine_scripts()` and used in place
    of `FRAME_HOST_TEMPLATE` on disk, respectively — both default to disk, which
    is right for the request this function answers live. build_os_manifests.py
    supplies the HEAD copy of each when writing the committed
    apkos-frame-host.html; see `engine_scripts()`. PLAN-956.01.
    """
    if template is None:
        with open(FRAME_HOST_TEMPLATE, 'r', encoding='utf-8') as fh:
            template = fh.read()
    tags = []
    for script in engine_scripts(html):
        if script['babel']:
            tags.append(f'<script type="text/babel" src="{script["src"]}"></script>')
        elif script['module']:
            tags.append(f'<script type="module" src="{script["src"]}"></script>')
        else:
            tags.append(f'<script src="{script["src"]}"></script>')
    return template.replace('<!--ENGINE_SCRIPTS-->', '\n    '.join(tags))
