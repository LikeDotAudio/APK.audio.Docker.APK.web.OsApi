# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Komand skills and every instrument's API surface, out of the INSTRUMENTS library.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import os
import os_roots
import re
import urllib.request

from osapi.context import load_json_file
from osapi.displays import slug


# --------------------------------------------------------------------------
# Komand skills — instrument vocabularies, regrouped the way an operator asks
#
# A `.komand` file is one instrument model's whole vocabulary filed under four
# verbs: set, rig, nab, do. That is the right shape for a daemon looking a
# command up by name and the wrong shape for a person, who thinks "spectrum,
# frequency" rather than "the set bucket of the N9340B".
#
# So a SKILL is a family plus a subsystem -- `Spectrum · Frequency`, `DMM ·
# Measure` -- which is the unit KAY listens for and the unit the send form is
# browsed by. The grouping is read from each vocabulary's own `subsystem` field
# rather than invented here, so a command filed into a new subsystem produces a
# new skill with nothing to edit.
# --------------------------------------------------------------------------

KOMAND_VERBS = ('set', 'rig', 'nab', 'do')
def _komand_library():
    """The instrument library, wherever this process is running.

    A checkout has it at `APK:PODS/POD:APK/APK:data:INSTRUMENTS/SRC`, its own
    stack since the pod-repo split; an image has no checkout, and REPO_ROOT falls
    back to PORTAL_ROOT there, so one literal is right in exactly one of the two.
    Resolved rather than written -- by os_roots.komand_library(), which hour_chime
    reads too -- for the reason `library_root()` in the orchestrator is: a wrong
    path here is not an error anyone sees, it is a K menu with no vocabularies.
    """
    return os_roots.komand_library()


KOMAND_LIBRARY = _komand_library()


def komand_phrase(name):
    """`Set_Frequency_Center` -> `set frequency center`, which is what KAY hears.

    The command names ARE English with the spaces taken out, so the spoken form
    is derivable rather than a second table to keep in step with the first. A
    table would drift the moment somebody authored a command without updating
    it, and a skill that silently cannot hear one of its own commands is worse
    than one that mishears it.
    """
    return ' '.join(name.replace('_', ' ').split()).lower()


# A SCPI keyword writes its short form in capitals and the rest in lower case:
# `CALCulate` abbreviates to `CALC`, `BWIDth` to `BWID`. The vocabularies use
# both spellings for one subsystem, so this lifts the short form out of the word
# to fold them into a single group.
#
# Three letters is the floor because that is the shortest SCPI mnemonic. Without
# it `Trace` folds to `T` and `Frequency` to `F` -- title case is not an
# abbreviation, just a capitalised word.
SCPI_SHORT_RE = re.compile(r'^([A-Z]{3,})[a-z]+$')


def subsystem_key(name):
    match = SCPI_SHORT_RE.match(name)
    return (match.group(1) if match else name).upper()


def komand_skills():
    """Walk the vocabularies and group every command into its skill.

    A SKILL is a FAMILY — Spectrum, DMM, Generator. That is the unit an
    operator addresses by name ("KAY, spectrum, set frequency center"), and it
    is the only unit small enough to be addressable: grouping by subsystem
    instead produced 270 skills, which is a list nobody can browse and a
    vocabulary nobody can speak. The subsystem survives as the grouping INSIDE
    a skill, which is what it is good for.

    A command is deduplicated across the models of its family. `Set_Frequency_Center`
    exists on both the 33210A and the 33220A and it is one komand with two
    instruments that can take it, not two komands — the operator picks the
    instrument after picking what to do, which is the order the question is
    actually asked in.
    """
    skills, models, errors = {}, [], []
    if not os.path.isdir(KOMAND_LIBRARY):
        return {'skills': [], 'models': [], 'errors': [f'no library at {KOMAND_LIBRARY}']}

    for folder in sorted(os.listdir(KOMAND_LIBRARY)):
        family_directory = os.path.join(KOMAND_LIBRARY, folder)
        if not os.path.isdir(family_directory) or folder.startswith(('.', '_')):
            continue
        family = os_roots.family_name(folder)
        for model in sorted(os.listdir(family_directory)):
            path = os.path.join(family_directory, model, f'{model}.komand')
            if not os.path.isfile(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    vocab = json.load(fh)
            except (OSError, ValueError) as exc:
                errors.append(f'{family}/{model}: {exc}')
                continue

            skill = skills.setdefault(family, {
                'id': slug(family),
                'family': family,
                'name': family,
                'komands': {},
            })

            count = 0
            for verb in KOMAND_VERBS:
                for name, command in (vocab.get(verb) or {}).items():
                    if not isinstance(command, dict):
                        continue
                    # A command with no subsystem is not homeless — it belongs
                    # to the family at large, and "General" is a group you can
                    # still find it under.
                    raw_sub = command.get('subsystem') or 'General'
                    arg = command.get('arg') or {}
                    entry = skill['komands'].setdefault((verb, name), {
                        'command': name,
                        'phrase': komand_phrase(name),
                        'verb': verb,
                        'family': family,
                        'subsystem': raw_sub,
                        'subsystemKey': subsystem_key(raw_sub),
                        'description': command.get('description') or '',
                        'args': command.get('args') or [],
                        'argKind': arg.get('kind') or 'none',
                        'argValues': arg.get('values') or [],
                        'models': [],
                        # Carried through rather than filtered out. An
                        # unverified command is one nobody has watched an
                        # instrument answer — still sendable, and the operator
                        # is the one who should decide, so the form says so.
                        'unverified': True,
                    })
                    # The most spelled-out spelling wins the label, so the group
                    # reads `CALCulate` rather than whichever file was walked first.
                    if len(raw_sub) > len(entry['subsystem']):
                        entry['subsystem'] = raw_sub
                    entry['models'].append({'model': model, 'scpi': command.get('scpi') or ''})
                    # Verified on ONE instrument is verified: the flag means
                    # somebody watched hardware answer, and that cannot be
                    # undone by a second model nobody has tried it on yet.
                    if not command.get('unverified'):
                        entry['unverified'] = False
                    count += 1
            models.append({'family': family, 'model': model, 'komands': count})

    out = []
    for skill in skills.values():
        komands = list(skill['komands'].values())

        # Fold the spellings of one subsystem together. Three arrive from the
        # vocabularies for the same thing -- `CHAN`, `CHANnel` and `CHANNEL` --
        # and only the mixed-case one carries the abbreviation, so it is the one
        # that teaches the other two.
        #
        # A mixed-case spelling declares BOTH forms at once: `CHANnel` is short
        # `CHAN` and long `CHANNEL`. Each registers both of its forms as aliases
        # of the short one, and nothing else folds. Exact rather than a guess:
        # folding by prefix would put `CAL` (CALibration) inside `CALC`
        # (CALCulate), which are different subsystems on the same meter.
        alias = {}
        for raw in {k['subsystem'] for k in komands}:
            match = SCPI_SHORT_RE.match(raw)
            if match:
                short = match.group(1)
                alias[short] = short
                alias[raw.upper()] = short
        for k in komands:
            k['subsystemKey'] = alias.get(k['subsystem'].upper(), k['subsystem'].upper())

        # The fold gets the most spelled-out label any of its members used, so
        # the group reads `CHANnel` rather than whichever file was walked first.
        labels = {}
        for k in komands:
            if len(k['subsystem']) > len(labels.get(k['subsystemKey'], '')):
                labels[k['subsystemKey']] = k['subsystem']
        for k in komands:
            k['subsystem'] = labels[k['subsystemKey']]

        # Grouped by the KEY, not the label — two labels that upper-case alike
        # would otherwise break one group into three non-adjacent runs.
        komands.sort(key=lambda k: (k['subsystemKey'], k['verb'], k['command']))
        groups = []
        for k in komands:
            if not groups or groups[-1]['key'] != k['subsystemKey']:
                groups.append({'key': k['subsystemKey'], 'subsystem': k['subsystem'], 'count': 0})
            groups[-1]['count'] += 1
        out.append({
            'id': skill['id'],
            'family': skill['family'],
            'name': skill['name'],
            'phrase': skill['family'].lower(),
            'groups': groups,
            'komands': komands,
        })

    return {
        'skills': sorted(out, key=lambda s: s['family']),
        'models': models,
        'errors': errors,
    }


# --------------------------------------------------------------------------
# EVERY INSTRUMENT ANSWERS AN API, AND THE LIBRARY IS WHERE IT IS WRITTEN DOWN.
#
# `<Family>/<Model>/<Model>.api.json` holds the whole command surface of one
# instrument, sorted into KOMAND's verbs -- `set` writes one parameter, `nab`
# (and its `get` alias) reads one back, `rig` configures several at once, `do`
# fires a zero-argument action. A device found on the wire names its MODEL and
# little else, so the model string is the whole of the join: index it once here
# and both halves of the question -- "what can this model do" and "what can
# THIS BOX do" -- are answered off the same table rather than two walks that
# can disagree.
_API_INDEX = {'stamp': None, 'models': None}


def instrument_api_index(rebuild=False):
    """model (upper-cased) -> {'model', 'family', 'path'}, for the whole library.

    Kept on the modification time of the library root rather than a timer: it is
    a checked-in tree that changes when somebody regenerates it, which is an
    event on disk, not a duration.
    """
    if not os.path.isdir(KOMAND_LIBRARY):
        return {}
    try:
        stamp = os.stat(KOMAND_LIBRARY).st_mtime
    except OSError:
        stamp = None
    if not rebuild and _API_INDEX['models'] is not None and _API_INDEX['stamp'] == stamp:
        return _API_INDEX['models']

    models = {}
    for folder in sorted(os.listdir(KOMAND_LIBRARY)):
        if folder.startswith(('.', '_')):
            continue
        family_dir = os.path.join(KOMAND_LIBRARY, folder)
        if not os.path.isdir(family_dir):
            continue
        family = os_roots.family_name(folder)
        for model in sorted(os.listdir(family_dir)):
            path = os.path.join(family_dir, model, f'{model}.api.json')
            if not os.path.isfile(path):
                continue
            found = {'model': model, 'family': family, 'path': path}
            models.setdefault(model.strip().upper(), found)
            # AND UNDER WHATEVER THE BOX CALLS ITSELF. The folder is a catalogue
            # spelling and `*IDN?` is a wire spelling; where the two differ the
            # api.json says so out loud in `aliases` (see IDN_ALIASES in
            # generate_device_apis.py). `setdefault`, so an alias can never
            # displace a real model of the same name -- a catalogue entry
            # outranks something else's nickname for it.
            data = load_json_file(path, None)
            if isinstance(data, dict):
                for alias in data.get('aliases') or []:
                    key = str(alias).strip().upper()
                    if key:
                        models.setdefault(key, found)
    _API_INDEX['stamp'] = stamp
    _API_INDEX['models'] = models
    return models


_ROLES = {'stamp': None, 'families': None}


def family_things(rebuild=False):
    """family -> what its `thing.json` says it IS on the bench: {roles, about}.

    Every `INSTRUMENT.<Family>` repo carries one (authored, read by the SDK
    docs and the GUI certificate too). The roles -- `inputs`, `metering`,
    `monitoring`, `source` -- are what SPOG and the touch pad lay a box by:
    a destination, a reading, a trace, a source. A family with no thing.json
    is simply absent; nothing is guessed for it. Kept on the library root's
    modification time, the way instrument_api_index is.
    """
    if not os.path.isdir(KOMAND_LIBRARY):
        return {}
    try:
        stamp = os.stat(KOMAND_LIBRARY).st_mtime
    except OSError:
        stamp = None
    if not rebuild and _ROLES['families'] is not None and _ROLES['stamp'] == stamp:
        return _ROLES['families']
    out = {}
    for folder in sorted(os.listdir(KOMAND_LIBRARY)):
        if folder.startswith(('.', '_')):
            continue
        data = load_json_file(os.path.join(KOMAND_LIBRARY, folder, 'thing.json'), None)
        if not isinstance(data, dict):
            continue
        family = str(data.get('family') or os_roots.family_name(folder))
        out[family] = {'roles': [str(r) for r in data.get('roles') or []], 'about': data.get('about', '')}
    _ROLES['stamp'] = stamp
    _ROLES['families'] = out
    return out


def roles_of(family):
    """The roles a family's thing.json names, or [] when it names none."""
    return list((family_things().get(str(family or '')) or {}).get('roles') or [])


def instrument_api_url(model, family):
    """The one address this server serves a model's API on."""
    return ('/api/instrument/api?model=' + urllib.parse.quote(model) +
            '&family=' + urllib.parse.quote(family))


def instrument_api_for(model):
    """The API block a discovered box carries, or a refusal that says why not.

    NEVER OMITTED AND NEVER GUESSED AT. A device that named no model, and a
    model the library has never been taught, both come back as `known: false`
    carrying the reason -- because a device list where the API key is sometimes
    absent cannot be read as "this box has no API" or "nobody looked" without
    going and looking, and one that silently substitutes a near-enough model
    would hand out commands the instrument in the rack does not answer.
    """
    name = str(model or '').strip()
    if not name:
        return {'known': False, 'model': '', 'why': 'the row named no model'}
    found = instrument_api_index().get(name.upper())
    if not found:
        return {'known': False, 'model': name,
                'why': f'no {name}.api.json in the instrument library'}

    data = load_json_file(found['path'], None)
    if not isinstance(data, dict):
        return {'known': False, 'model': name,
                'why': f'{os.path.basename(found["path"])} would not parse'}
    return {
        'known': True,
        'model': found['model'],
        'family': found['family'],
        'manufacturer': data.get('manufacturer', ''),
        'notes': data.get('notes', ''),
        'channels': data.get('channels'),
        'verbs': sorted(data.get('endpoints', {})),
        'summary': data.get('summary', {}),
        'roles': roles_of(found['family']),
        'url': instrument_api_url(found['model'], found['family']),
    }


def device_api(model=None, family=None):
    """One instrument's whole API, or the index of every instrument that has one.

    With `model`, the `<Model>.api.json` itself -- every Get, Set, Nab, Rig and
    Do the box answers. Without, the catalogue: one line per model, with the
    address its full definition is served on.
    """
    if not os.path.isdir(KOMAND_LIBRARY):
        return {'error': f'no library at {KOMAND_LIBRARY}'}, 404

    models = instrument_api_index()
    if model:
        found = models.get(str(model).strip().upper())
        if found and family:
            fam_str = str(family).strip()
            if fam_str.lower() not in ('visa', 'scpi', 'all', '') and fam_str.upper() != found['family'].upper():
                if os.path.isdir(os_roots.family_directory(KOMAND_LIBRARY, fam_str)):
                    found = None
        if not found:
            where = f' in family {family}' if family else ''
            return {'error': f'device model {model} not found in library{where}'}, 404
        data = load_json_file(found['path'], None)
        if data is None:
            return {'error': f'could not load api for {found["model"]}'}, 500
        return data, 200

    # BY PATH, because the index is keyed by every name a model answers to and
    # an alias is a second key onto one file. The catalogue counts instruments,
    # not spellings: `8903B` and `HP_8903B` are one box in the rack.
    unique = {found['path']: found for found in models.values()}
    index = []
    for found in sorted(unique.values(), key=lambda f: (f['family'], f['model'])):
        data = load_json_file(found['path'], None)
        if not isinstance(data, dict):
            continue
        index.append({
            'model': found['model'],
            'family': found['family'],
            'manufacturer': data.get('manufacturer', ''),
            'notes': data.get('notes', ''),
            'summary': data.get('summary', {}),
            'roles': roles_of(found['family']),
            'api_url': instrument_api_url(found['model'], found['family']),
        })
    return {'devices': index, 'count': len(index)}, 200
