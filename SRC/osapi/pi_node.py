# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Pi Node snapshot builder and reader (Bare Metal rule 1, SDK audit DA-04).

Walks DATA.PI (PODS/POD.THICK/DATA/DATA.PI/SRC) to produce the exact summary
structure consumed by the Pi Node display (PODS/POD.THIN/OS/Pi Node/pi-node).
"""

import json
import os

from osapi.context import OS_ROOT, REPO_ROOT

PI_NODE_SOURCE = 'PODS/POD.THICK/DATA/DATA.PI/SRC'


def pi_manifest_summary(parsed, path):
    if not isinstance(parsed, dict) or not parsed:
        return {'path': path, 'name': path, 'error': 'not an OcaBin'}
    name = list(parsed.keys())[0]
    bin_obj = parsed[name]
    if not isinstance(bin_obj, dict) or bin_obj.get('type') != 'OcaBin':
        return {'path': path, 'name': name or path, 'error': 'not an OcaBin'}

    blocks = bin_obj.get('blocks') or {}
    identity = blocks.get('Identity') or {}
    fields = identity.get('fields') or {}

    def lbl(f):
        return f.get('lbl') if isinstance(f, dict) and isinstance(f.get('lbl'), str) else None

    def text(v):
        if isinstance(v, dict):
            return v.get('En')
        return v if v else None

    return {
        'path': path,
        'name': name,
        'description': text(bin_obj.get('description')),
        'phase': bin_obj.get('phase') or None,
        'implementedBy': bin_obj.get('implemented_by') or None,
        'iface': lbl(fields.get('interface')),
        'topic': lbl(fields.get('topic')),
    }


def walk_pi_node(repo_root=REPO_ROOT, root=PI_NODE_SOURCE):
    full_root = os.path.join(repo_root, root)
    target_snapshot = os.path.join(OS_ROOT, 'system', 'pi.node.json')

    # If DATA.PI submodule is not present, fall back to committed snapshot if exists
    pi_json_full = os.path.join(repo_root, root, 'PI.json')
    if not os.path.isfile(pi_json_full):
        if os.path.isfile(target_snapshot):
            try:
                with open(target_snapshot, 'r', encoding='utf-8') as fh:
                    return json.load(fh)
            except Exception:
                pass
        return {'root': root, 'host': None, 'domains': [], 'notes': [f'{root}/PI.json not found']}

    notes = []

    def own(folder, name):
        rel_path = f'{folder}/{name}/{name}.json'
        full_path = os.path.join(repo_root, rel_path)
        try:
            with open(full_path, 'r', encoding='utf-8') as fh:
                parsed = json.load(fh)
            return pi_manifest_summary(parsed, rel_path)
        except Exception as exc:
            notes.append(f'{rel_path}: {exc}')
            return None

    host = None
    try:
        with open(pi_json_full, 'r', encoding='utf-8') as fh:
            host = pi_manifest_summary(json.load(fh), f'{root}/PI.json')
    except Exception as exc:
        notes.append(f'{root}/PI.json: {exc}')

    domains = []
    if os.path.isdir(full_root):
        top_entries = sorted([
            e for e in os.listdir(full_root)
            if not e.startswith('.') and os.path.isdir(os.path.join(full_root, e))
        ])
        for domain in top_entries:
            domain_dir = os.path.join(full_root, domain)
            if not os.path.isfile(os.path.join(domain_dir, f'{domain}.json')):
                continue
            summary = own(root, domain)
            if not summary:
                continue
            module_entries = sorted([
                m for m in os.listdir(domain_dir)
                if not m.startswith('.') and os.path.isdir(os.path.join(domain_dir, m))
            ])
            modules = []
            for m in module_entries:
                mod_summary = own(f'{root}/{domain}', m)
                if mod_summary:
                    modules.append(mod_summary)
            domains.append({'summary': summary, 'modules': modules})

    return {'root': root, 'host': host, 'domains': domains, 'notes': notes}


def pi_node():
    return walk_pi_node()
