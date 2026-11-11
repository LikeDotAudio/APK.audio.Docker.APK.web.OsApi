#!/usr/bin/env python3
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""
📸 Write PODS/POD.THIN/OS's static snapshots — computed by THIS repo's server.py.

  python3 SRC/build_os_manifests.py               write every OS/system/*.json snapshot and trees/
  python3 SRC/build_os_manifests.py --check       write nothing; exit 1 if a committed one differs
  python3 SRC/build_os_manifests.py --only NAME   write one display's frame tree only

Arguments are parsed before anything is loaded or written, so --help or a
mistyped flag leaves the tree untouched (LOOSE-os-manifests-help).

ADOPTED FROM WEB.Frontend-Assets/.apk.scripts/ (2026-10-30, W09 handoff): the
snapshot IS what server.py answers, so the script lives beside it and imports it
as a module instead of loading it by a path into another repository. The trees
are the ones os_roots resolves (APKOS_PORTAL_ROOT / APKOS_REPO_ROOT override).
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import os_roots  # noqa: E402

REPO_ROOT = os_roots.REPOSITORY_ROOT
OS_ROOT = os_roots.OS_ROOT
SYSTEM_DIRECTORY = os.path.join(OS_ROOT, 'system')
TREES_DIRECTORY = os.path.join(SYSTEM_DIRECTORY, 'trees')
SERVER_PY = os.path.join(HERE, 'server.py')


def differs(target, payload):
    try:
        with open(target, 'r', encoding='utf-8') as fh:
            return fh.read() != payload
    except OSError:
        return True


def skeleton(node):
    return {
        'name': node.get('name'),
        'type': node.get('type'),
        'path': node.get('path'),
        'children': [skeleton(child) for child in node.get('children', [])],
    }


def skeleton_differs(target, tree):
    try:
        with open(target, 'r', encoding='utf-8') as fh:
            return skeleton(json.load(fh)) != skeleton(tree)
    except (OSError, ValueError):
        return True


VOLATILE_KEYS = ('checked', '_rtt_ms', '_row_state', 'snapshot_at')


def stable(node):
    if isinstance(node, dict):
        return {key: stable(value) for key, value in node.items()
                if key not in VOLATILE_KEYS}
    if isinstance(node, list):
        return [stable(item) for item in node]
    return node


def content_differs(target, tree):
    try:
        with open(target, 'r', encoding='utf-8') as fh:
            committed = json.load(fh)
    except (OSError, ValueError):
        return True
    return (json.dumps(stable(committed), ensure_ascii=False)
            != json.dumps(stable(tree), ensure_ascii=False))


def load_server():
    """server.py, imported as the module it is (no side effects at import)."""
    import server
    return server


def write_frame_trees(server, displays, check=False, only=None):
    if not check:
        os.makedirs(TREES_DIRECTORY, exist_ok=True)

    written, total, stale, drifted = 0, 0, [], []
    served = set()
    for display in displays:
        if display.get('kind') != 'frames' and not display.get('frames'):
            continue
        folder = display.get('folder') or display.get('name')
        if not folder:
            continue
        served.add(f'{folder}.json')
        if only and folder != only:
            continue
        manifest = server.read_manifest(os.path.join(OS_ROOT, folder))
        tree = server.build_tree(server.display_source(folder, manifest), folder)
        target = os.path.join(TREES_DIRECTORY, f'{folder}.json')
        payload = json.dumps(tree, ensure_ascii=False) + '\n'
        rel = os.path.relpath(target, REPO_ROOT)
        if check:
            if skeleton_differs(target, tree):
                stale.append(rel)
                continue
            if content_differs(target, tree):
                drifted.append(rel)
                continue
            written += 1
            continue
        if os.path.exists(target):
            try:
                with open(target, 'r', encoding='utf-8') as fh:
                    if fh.read() == payload:
                        written += 1
                        total += os.path.getsize(target)
                        continue
            except OSError:
                pass
        with open(target, 'w', encoding='utf-8') as fh:
            fh.write(payload)
        written += 1
        total += os.path.getsize(target)

    # A TREE NO DISPLAY SERVES IS AN ORPHAN (LOOSE-os-11-files-in). This
    # directory is this builder's alone, and only `frames` displays read it
    # (OS.readFrameTree). When a display stops being `frames` the loop above
    # never visits its tree again, so the stale copy stayed committed — eleven
    # of them, two still inlining the retired CSV_Importer frame — while
    # --check said every snapshot matched. Every run now names them: --check
    # fails on one, a write removes it. `--only` touches one tree, not these.
    orphans = [] if only else sorted(
        name for name in (os.listdir(TREES_DIRECTORY) if os.path.isdir(TREES_DIRECTORY) else [])
        if name.endswith('.json') and name not in served)
    if check:
        print(f'    {"trees/":<20} {written} frame trees match')
        stale += [os.path.relpath(os.path.join(TREES_DIRECTORY, name), REPO_ROOT)
                  + '  (orphan: no frames display serves it)' for name in orphans]
        return stale, drifted
    for name in orphans:
        os.remove(os.path.join(TREES_DIRECTORY, name))
        print(f'    {"trees/":<20} removed orphan {name} (no frames display serves it)')
    print(f'    {"trees/":<20} {total:>7,} bytes across {written} frame trees')
    return [], []


def write_frame_host(server, check=False):
    if not os.path.isdir(server.ENGINE_ROOT):
        print(f'    {"apkos-frame-host":<20} skipped — no engine at {server.ENGINE_ROOT}')
        return []

    target = os.path.join(server.ENGINE_ROOT, 'apkos-frame-host.html')
    html = server.render_frame_host()
    rel = os.path.relpath(target, REPO_ROOT)
    if check:
        if differs(target, html):
            return [rel]
        print(f'    {"apkos-frame-host":<20} matches')
        return []
    if os.path.exists(target) and not differs(target, html):
        print(f'    {rel:<20} {os.path.getsize(target):>7,} bytes (unchanged)')
        return []
    with open(target, 'w', encoding='utf-8') as fh:
        fh.write(html)
    print(f'    {rel:<20} {os.path.getsize(target):>7,} bytes '
          f'({len(server.engine_scripts())} engine scripts)')
    return []


# THE BENCH AS BIM HOLDS IT (ROAD-3547). The Simulation's bench sheet takes its
# boxes, pins and links from /api/bim/bench (DATABASE.server.BIM), which the
# static site does not have, so the answer is written here like every other
# snapshot: from the running BIM when it answers (through Storage-Portal's
# read route, APK_BIM_BENCH_URL), else computed by BIM's own code from its seed.
# `live` is dropped — whether a device answered at deploy time is not a fact
# the published site can keep true. Never hand-edited.
BIM_SRC = os.path.join(REPO_ROOT, 'PODS', 'POD.database', 'DATABASE.server.BIM', 'SRC')
BIM_BENCH_URL = os.environ.get('APK_BIM_BENCH_URL', 'http://127.0.0.1:8080/api/bim/bench?parts=1')
BIM_SNAPSHOT = os.path.join('bim', 'bench.json')


def bim_bench():
    import urllib.request
    doc = None
    try:
        with urllib.request.urlopen(BIM_BENCH_URL, timeout=8) as reply:
            doc = json.loads(reply.read())
        via = BIM_BENCH_URL
    except Exception:  # noqa: BLE001 — BIM not running here: its own code, from its seed
        if BIM_SRC not in sys.path:
            sys.path.insert(0, BIM_SRC)
        from bim.bench import Bench  # noqa: E402
        from bim.store import Library  # noqa: E402
        import tempfile
        with tempfile.TemporaryDirectory() as state:
            doc = Bench(Library(os.path.join(BIM_SRC, 'library')), state,
                        os.path.join(BIM_SRC, 'bench', 'seed.bench.json')).view(with_parts=True)
        via = 'the BIM seed'
    for inst in doc.get('instances', []):
        inst.pop('live', None)
    for part in (doc.get('parts') or {}).values():
        part.pop('updated_at', None)
    doc['snapshot'] = 'OS/system/bim/bench.json — written by WEB.OsApi build_os_manifests.py; never hand-edited'
    return doc, via


# THE LIBRARY AS LIBRARY EQUIPMENT SHOWS IT (ROAD-3568): every declared and seeded part,
# as the CAD draws it (bim.part.block), with the category › maker tree. Computed by BIM's
# own code from the library checkout — the same files the BIM server serves — so the
# static site shows the library without /api. One file per category keeps a page's
# first read small. Never hand-edited.
BIM_LIBRARY_DIR = os.path.join('bim', 'library')
# The picker loader (ROAD-3575) is published as picker.js — the name it has on :8160/library/ —
# with its contract, so a page on the static site calls up the same library.
BIM_LIBRARY_COPIES = {'picker.js': 'library-picker.js',
                      'apk-icon-size.js': 'vendor/apk-icon-size/apk-icon-size.js',   # the shared fader (ROAD-3622)
                      'contract/validate.mjs': 'contract/validate.mjs',
                      'contract/library@1/library.schema.json': 'contract/library@1/library.schema.json',
                      'contract/library@1/samples.json': 'contract/library@1/samples.json'}


# THE APP's FILES: every page, script and style in BIM's SRC/bim/ui, read off the folder —
# a hand-kept list left 🃏 Collection (ROAD-3574) off apk.audio, and the page that loads
# it broke there. The picker's loader is the one exception: it goes out as picker.js below.
def bim_library_app():
    ui = os.path.join(BIM_SRC, 'bim', 'ui')
    return sorted(name for name in os.listdir(ui)
                  if name.endswith(('.html', '.js', '.css')) and name not in BIM_LIBRARY_COPIES.values())


# 🃏 WHAT THE BENCH OWNS (ROAD-3574), beside the library: the Collection lens — the store
# front — on the static site reads it, as the live page reads GET /api/bim/collection. The
# live body when BIM answers (it knows the shelf); else BIM's own Collection over the bench
# just written (its boxes; no shelf offline). Never hand-edited.
BIM_COLLECTION_URL = os.environ.get('APK_BIM_COLLECTION_URL', 'http://127.0.0.1:8080/api/bim/collection')
BIM_COLLECTION_SNAPSHOT = os.path.join(BIM_LIBRARY_DIR, 'collection.json')
BIM_INSTANCES_URL = os.environ.get('APK_BIM_INSTANCES_URL', 'http://127.0.0.1:8080/api/bim/instances?state=online,graveyard,remembered')


def bim_collection(bench):
    import urllib.request
    try:
        with urllib.request.urlopen(BIM_COLLECTION_URL, timeout=8) as reply:
            doc, via = json.loads(reply.read()), BIM_COLLECTION_URL
    except Exception:  # noqa: BLE001 — BIM not running here: the bench snapshot's boxes
        if BIM_SRC not in sys.path:
            sys.path.insert(0, BIM_SRC)
        from bim.collection import Collection  # noqa: E402

        class SnapshotBench:
            doc = bench

            def shelf(self):
                return dict(bench.get('shelf') or {})
        doc, via = Collection(None, SnapshotBench()).body(), 'the bench snapshot'
    # 📡 THE DISCOVERED TIER (owner 2026-11-10): units the Discovery Engine found, per part — read off
    # /api/bim/instances so the snapshot has them whatever BIM's own collection body carries.
    if BIM_SRC not in sys.path:
        sys.path.insert(0, BIM_SRC)
    from bim import collection as C  # noqa: E402
    found = {}
    try:
        with urllib.request.urlopen(BIM_INSTANCES_URL, timeout=8) as reply:
            for row in json.loads(reply.read()).get('items') or []:
                part = row.get('part')
                pid = str((part.get('id') if isinstance(part, dict) else part) or '')
                if pid and not pid.startswith('unidentified/'):
                    found[pid] = found.get(pid, 0) + 1
        via += ' + ' + BIM_INSTANCES_URL
    except Exception:  # noqa: BLE001 — no Discovery here: nothing is discovered
        found = {r['id']: r.get('found', 0) for r in doc.get('items') or [] if r.get('found')}
    rows = {r['id']: dict(r) for r in doc.get('items') or []}
    for pid, n in found.items():
        rows.setdefault(pid, {'id': pid, 'bench': 0, 'shelf': 0, 'owned': 0})
    for pid, r in rows.items():
        r['found'] = found.get(pid, 0)
        r['tier'] = C.tier_of(r.get('owned', 0), r['found'])
    doc['items'] = [rows[k] for k in sorted(rows)]
    doc['parts'] = sum(r['owned'] > 0 for r in rows.values())
    doc['discovered'] = sum(r['tier'] == 'discovered' for r in rows.values())
    doc['snapshot'] = 'OS/system/bim/library/collection.json — written by WEB.OsApi build_os_manifests.py; never hand-edited'
    return doc, via


def bim_library_slug(category):
    import re
    return re.sub(r'[^a-z0-9]+', '-', str(category).lower()).strip('-') or 'other'


def bim_library():
    if BIM_SRC not in sys.path:
        sys.path.insert(0, BIM_SRC)
    from bim import part as BP  # noqa: E402
    from bim.store import Library  # noqa: E402
    from bim import lenses as BL  # noqa: E402
    lib = Library(os.path.join(BIM_SRC, 'library'))
    tree = lib.tree(BP.LIBRARY_STAGES)
    files = {}
    by_name = lambda p: ((p.get('manufacturer') or '').lower(), (p.get('model') or '').lower())
    for cat in tree['categories']:
        cat['file'] = bim_library_slug(cat['category']) + '.json'
        # the words the live index also searches, by part (ROAD-3578): fetched only for a search
        cat['hay'] = bim_library_slug(cat['category']) + '.hay.json'
        hay = {}
        parts = sorted((p for p in lib.parts.values()
                        if p.get('stage') in BP.LIBRARY_STAGES and (p.get('category') or 'Other') == cat['category']),
                       key=by_name)
        files[os.path.join(BIM_LIBRARY_DIR, cat['file'])] = {'category': cat['category'],
                                                            # each row with its BIM reference (ROAD-3575) — part.ref, GlobalId and all
                                                            # (ROAD-3576) — but its url the file that holds it
                                                            'items': [dict(BL.snapshot_record(lib, p, hay), ref=dict(BP.ref(p), url=f"{cat['file']}#{p['id']}"))
                                                                      for p in parts]}
        files[os.path.join(BIM_LIBRARY_DIR, cat['hay'])] = hay
    tree['snapshot'] = 'OS/system/bim/library/ — written by WEB.OsApi build_os_manifests.py; never hand-edited'
    files[os.path.join(BIM_LIBRARY_DIR, 'tree.json')] = tree
    # THE CLOSED CONNECTOR VOCABULARY (ROAD-3587): the 🔌 Connectors lens's Vocabulary face reads
    # it beside the snapshot, byte for byte the IFC session's contract.
    with open(os.path.join(REPO_ROOT, 'contracts', 'ifc', 'connectors.json'), encoding='utf-8') as fh:
        files[os.path.join(BIM_LIBRARY_DIR, 'connectors.json')] = fh.read()
    # THE APP ITSELF, beside its data (ROAD-3570): the BIM library app lives in the BIM
    # image (SRC/bim/ui, served on :8160/library). The public site has no 8160, so the
    # same files are published here; with no API beside them the page reads the
    # snapshot files next to it. A copy written by this script, gated by --check.
    for name in bim_library_app():
        with open(os.path.join(BIM_SRC, 'bim', 'ui', name), encoding='utf-8') as fh:
            files[os.path.join(BIM_LIBRARY_DIR, name)] = fh.read()
    for name, source in BIM_LIBRARY_COPIES.items():
        with open(os.path.join(BIM_SRC, 'bim', 'ui', source), encoding='utf-8') as fh:
            files[os.path.join(BIM_LIBRARY_DIR, name)] = fh.read()
    return files


def parse_args(arguments):
    import argparse
    parser = argparse.ArgumentParser(
        description="Write PODS/POD.THIN/OS's static snapshots (OS/system/*.json, trees/, "
                    "apkos-frame-host.html) from WEB.OsApi's server.py.")
    parser.add_argument('--check', action='store_true',
                        help='write nothing; exit 1 when a committed snapshot differs')
    parser.add_argument('--only', metavar='DISPLAY',
                        help="write only this display folder's frame tree")
    return parser.parse_args(arguments)


def main():
    # Before any side effect: --help and an unknown flag exit here.
    args = parse_args(sys.argv[1:])
    if not os.path.isfile(SERVER_PY):
        sys.exit(f'❌ Not found: {SERVER_PY}')

    check = args.check
    only = args.only

    server = load_server()

    if only and not check:
        print(f'📸 Writing one frame tree: {only}')
        displays = server.list_displays()
        if not any((d.get('folder') or d.get('name')) == only for d in displays):
            sys.exit(f'❌ No display folder named {only!r}.')
        write_frame_trees(server, displays, check=False, only=only)
        return

    if not check:
        os.makedirs(SYSTEM_DIRECTORY, exist_ok=True)

    snapshots = {
        'os.modules.json': server.os_modules(),
        # The sound site's own manifest — Midi, Mixer and the sound host load
        # this, never the shell's (PLAN-3315.01).
        'sound.modules.json': server.sound_modules(),
        'displays.json': {'displays': server.list_displays()},
        'project-apps.json': server.project_apps(),
        'komands.json': server.komand_skills(),
        'mission.cycles.json': server.mission_cycles(),
        'engine.scripts.json': {'scripts': server.engine_scripts(),
                                'available': os.path.isdir(server.ENGINE_ROOT)},
        'pi.node.json': server.pi_node(),
    }
    bench, bench_via = bim_bench()
    snapshots[BIM_SNAPSHOT] = bench
    print(f'    {BIM_SNAPSHOT:<20} from {bench_via}')
    snapshots.update(bim_library())
    owned, owned_via = bim_collection(bench)
    snapshots[BIM_COLLECTION_SNAPSHOT] = owned
    print(f'    {BIM_COLLECTION_SNAPSHOT:<20} from {owned_via}')

    stale = []
    print('🔍 Checking APK:OS snapshots...' if check else '📸 Writing APK:OS snapshots...')
    for name, payload in snapshots.items():
        target = os.path.join(SYSTEM_DIRECTORY, name)
        if not check:
            os.makedirs(os.path.dirname(target), exist_ok=True)
        text = payload if isinstance(payload, str) else json.dumps(payload, indent=2, ensure_ascii=False) + '\n'
        if check:
            if differs(target, text):
                stale.append(os.path.relpath(target, REPO_ROOT))
            else:
                print(f'    {name:<20} matches')
            continue
        if os.path.exists(target) and not differs(target, text):
            print(f'    {name:<20} {os.path.getsize(target):>7,} bytes (unchanged)')
            continue
        with open(target, 'w', encoding='utf-8') as fh:
            fh.write(text)
        print(f'    {name:<20} {os.path.getsize(target):>7,} bytes')

    tree_stale, drifted = write_frame_trees(
        server, snapshots['displays.json']['displays'], check, only)
    stale += tree_stale
    stale += write_frame_host(server, check)

    if check:
        if drifted:
            print(f'\n⚠️  {len(drifted)} frame tree(s) inline text that is not what the folder holds today:')
            for rel in drifted:
                print(f'    {rel}')
        if stale:
            print(f'\n❌ {len(stale)} committed snapshot(s) differ from what server.py produces:')
            for rel in stale:
                print(f'    {rel}')
            sys.exit(1)
        print('✅ Every committed snapshot matches what server.py produces.')
        return

    komands = snapshots['komands.json']
    print(f'    {sum(len(k["komands"]) for k in komands["skills"])} komands across {len(komands["skills"])} skills, {len(komands["models"])} models.')

    modules = snapshots['os.modules.json']
    print(f'✅ {len(modules["js"])} functions, {len(modules["css"])} stylesheets, {len(snapshots["displays.json"]["displays"])} displays, {snapshots["project-apps.json"]["count"]} applications.')


if __name__ == '__main__':
    main()
