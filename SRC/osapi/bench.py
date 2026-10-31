# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Bench programs (tapes): validated against apk.gcode.json and saved.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import json
import re

from osapi.announce import announce_write
from osapi.context import GCODE_FILE, PROGRAMS_FILE, file_digest, load_json_file


# --------------------------------------------------------------------------
# The bench — saving a tape
#
# The deck builds a program by ear: chips off the rack, timecodes retyped in the
# K-code pane. This is the write-back, without which every tape built that way
# dies with the window.
#
# The write is validated against the same two tables the runner obeys. A program
# arriving over HTTP is the one place something undeclared could get into the
# file, and once it is in the file it is a thing the deck will offer to run. So
# every K is checked against apk.gcode.json and every word against the dialect,
# and anything unrecognised comes back as an error naming the line rather than
# being dropped quietly -- a program that half-saves is worse than one that does
# not save.
# --------------------------------------------------------------------------

PROGRAM_WORDS = {'n', 'k', 't', 'g', 'm', 'x', 'u', 'i', 'o', 'p', 'l', 'note'}
PROGRAM_HEAD = {'id', 'name', 'note', 'fps', 'tpf', 'feed', 'scale', 'origin',
                'length', 'lines'}
TIMECODE = re.compile(r'^\d{1,2}(:\d{1,2}){0,4}$')


def validate_program(program):
    """Everything wrong with this program, in the order a person would fix it."""
    problems = []
    if not isinstance(program, dict):
        return ['program must be an object']

    for key in program:
        if key not in PROGRAM_HEAD:
            problems.append(f'unknown program field: {key}')

    name = str(program.get('name') or '').strip()
    if not name:
        problems.append('a program needs a name')

    dictionary = load_json_file(GCODE_FILE, {})
    komands = {k['code'] for k in dictionary.get('komands', [])}
    tools = {t['id'] for t in dictionary.get('tools', [])}
    cycles = set(dictionary.get('cycles', {}))
    machine = set(dictionary.get('machine', {}))

    lines = program.get('lines')
    if not isinstance(lines, list) or not lines:
        return problems + ['a program needs at least one line']

    for index, line in enumerate(lines):
        where = f'line {index + 1}'
        if not isinstance(line, dict):
            problems.append(f'{where}: not an object')
            continue
        for key in line:
            if key not in PROGRAM_WORDS:
                problems.append(f'{where}: {key} is not a word in this dialect')
        if 'k' in line and line['k'] not in komands:
            problems.append(f'{where}: {line["k"]} is not a declared komand')
        if 't' in line and line['t'] not in tools:
            problems.append(f'{where}: {line["t"]} is not a declared tool')
        if 'g' in line and line['g'] not in cycles:
            problems.append(f'{where}: {line["g"]} is not a cycle this machine has')
        if 'm' in line and line['m'] not in machine:
            problems.append(f'{where}: {line["m"]} is not a machine word')
        if 'k' not in line and 'm' not in line and 'g' not in line:
            problems.append(f'{where}: says nothing — no K, no G, no M')
        for word in ('x', 'u', 'i', 'o'):
            value = line.get(word)
            if value is not None and not TIMECODE.match(str(value)):
                problems.append(f'{where}: {word.upper()}{value} is not a timecode')
    return problems


def save_program(program):
    """Write one program into bench.programs.json, replacing it by id.

    The id is derived from the name rather than accepted from the client: it
    ends up in a filename-shaped position in the O-word, and a program called
    `../../etc` has no business reaching the file even though nothing here
    would open it."""
    problems = validate_program(program)
    if problems:
        return {'error': problems[0], 'problems': problems}, 400

    name = str(program['name']).strip()
    pid = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'tape'
    program = dict(program)
    program['id'] = pid

    before_hash = file_digest(PROGRAMS_FILE)
    book = load_json_file(PROGRAMS_FILE, {'programs': []})
    book.setdefault('programs', [])
    existing = next((i for i, p in enumerate(book['programs'])
                     if p.get('id') == pid), None)
    if existing is None:
        book['programs'].append(program)
    else:
        book['programs'][existing] = program

    payload = json.dumps(book, indent=2, ensure_ascii=False) + '\n'

    # --- compare-and-swap ---------------------------------------------------
    #
    # PLAN-20.04. This is a load -> mutate -> write over a document with many
    # writers: two decks saving at once and the second one wins whole, taking the
    # first's program with it. The window is between the read above and the write
    # below. Refuse rather than write -- this deck's program can be saved again
    # with one keypress, a stranger's cannot be recovered.
    if file_digest(PROGRAMS_FILE) != before_hash:
        return {'error': 'bench.programs.json changed while this save was being '
                         'prepared — another deck saved first. Nothing was '
                         'written, so their program is intact. Save again to '
                         'put yours on top of theirs.'}, 409

    with open(PROGRAMS_FILE, 'w', encoding='utf-8') as fh:
        fh.write(payload)

    # --- read-back ----------------------------------------------------------
    #
    # Re-read from disk rather than trusting `book`. The question is what the
    # FILE says, and the object in memory cannot answer it.
    landed = load_json_file(PROGRAMS_FILE, None)
    if not isinstance(landed, dict) or not any(
            p.get('id') == pid for p in landed.get('programs', [])):
        return {'error': f'{pid} is not in bench.programs.json after writing it — '
                         'something replaced the file between the write and the '
                         'read-back. Check the file before saving again.'}, 500
    if len(landed.get('programs', [])) != len(book['programs']):
        return {'error': 'bench.programs.json holds a different number of programs '
                         f'({len(landed.get("programs", []))}) than was just '
                         f'written ({len(book["programs"])}) — this program landed '
                         'but something else was lost.'}, 500

    announce_write(PROGRAMS_FILE, 'bench_programs')

    return {'saved': pid, 'name': name, 'lines': len(program['lines']),
            'replaced': existing is not None,
            'programs': [{'id': p['id'], 'name': p['name']}
                         for p in book['programs']]}, 200
