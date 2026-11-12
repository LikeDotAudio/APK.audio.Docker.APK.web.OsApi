# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/search — the search index: one answer for "where is the DMM" (moved out of server.py).

    GET  /api/search[?rebuild=1]   every display's frame tree flattened into panel, instance and
                                   connection rows, each with `where`: the panels that draw it
"""

import os
import time

from osapi.displays import frame_root, list_displays, walk_tree
from osapi.routing import GET


# --------------------------------------------------------------------------
# The search index — one answer for "where is the DMM"
#
# A bench thing is never one thing. `DMM` is a panel in `Capture Points`, a
# second panel in `CAD Drawings`, an instrument row in `Discovered`, nine
# capture points with a side and a terminal each, and a generated console in
# `Device Consoles`. Every one of those already exists and none of them names
# the others, so finding the set meant knowing which display to open first --
# which is the knowledge a search box is supposed to remove the need for.
#
# So this flattens every display's frame tree into three kinds of row:
#
#   panel        a frame -- the GUI for something
#   instance     a device the discovery found, by whatever column names it
#   connection   a capture point, a pin, an interface or a link -- the things
#                with a SIDE, which is how inputs and outputs are told apart
#
# and each row carries `where`: the panels that draw it. That is the join the
# shell's footer search follows in both directions -- a discovered instance to
# the GUI that draws it, and a GUI to the inputs, outputs and connections on it.
#
# THE LABEL IS NOT COMPUTED HERE. A panel's name is `OS.frameParts` in
# build-frame-tabs.js -- ordering prefixes off, hardware addresses left alone,
# the folder said once rather than twice -- and that rule has a test beside it
# and a NAMING_GLOSSARY rule behind it. This sends the PATH and the shell reads
# the name off it with the same function the tab strip uses, so the search and
# the strip cannot start disagreeing about what a panel is called.
#
# NOTHING VOLATILE IS CARRIED. A row's `status`, `last_seen`, `checked` and
# `verdict` are what the sweep last found; they change without the bench
# changing, and an index that moved every time a box was pinged would be a
# different answer every minute for the same question. What is indexed is
# identity: the name, the side, the terminal, the topic.
# --------------------------------------------------------------------------

SEARCH_VOLATILE = {'status', 'last_seen', 'checked', 'verdict', '_row_state',
                   '_rtt_ms', 'snapshot_at'}

# Which column names a row, decided by the headers the table declares. First
# match wins, so the specific shapes are listed before the loose ones: a capture
# point table carries `device` as well, and read by the `device` rule it would
# index nine copies of one instrument instead of nine points.
#
# `crosspoint` tables are deliberately absent. 2,676 of the 6,404 table rows in
# this tree are matrix cells named `in_pin -> out_pin`; they are a property of
# the matrix panel rather than things anybody searches for by name, and indexing
# them would treble the file to bury the rows that answer a question.
SEARCH_ROW_RULES = (
    # (headers that must be present, kind, the column that names it,
    #  the columns worth carrying as detail)
    (('point', 'terminal'), 'connection', 'point',
     ('device', 'side', 'signal', 'terminal')),
    (('pin', 'point'), 'connection', 'point',
     ('ref', 'side', 'connector', 'terminal')),
    (('interface', 'side'), 'connection', 'interface',
     ('side', 'terminal', 'domain', 'detail')),
    (('interface',), 'connection', 'interface',
     ('kind', 'family', 'domain', 'carries')),
    (('from', 'to'), 'connection', None, ('binding', 'carries')),
    (('device', 'family'), 'instance', 'device',
     ('family', 'subnet', 'address', 'port')),
    (('instance', 'service_type'), 'instance', 'instance',
     ('vendor', 'hostname', 'port')),
    (('friendly_name',), 'instance', 'friendly_name',
     ('model', 'vendor', 'addresses')),
    (('port', 'model', 'serial'), 'instance', 'model',
     ('manufacturer', 'serial', 'port')),
)

# How many panels one row lists. A device on a bench with a console, a drawing,
# a points table and a discovery row is on four; a hundred is a table that was
# copied, not a thing with a hundred homes.
SEARCH_WHERE_LIMIT = 6


def search_tables(node, found):
    """Every OcaTable with rows in it, anywhere inside one frame's content."""
    if isinstance(node, list):
        for item in node:
            search_tables(item, found)
    elif isinstance(node, dict):
        if node.get('type') == 'OcaTable' and isinstance(node.get('data'), list):
            found.append(node)
        for value in node.values():
            if isinstance(value, (dict, list)):
                search_tables(value, found)
    return found


def search_rule(headers):
    """Which rule reads this table, decided from its headers alone, or None.

    Asked once per table rather than once per row, and that is not only speed:
    the two questions are different. A table nothing can name is a SHAPE this
    does not index -- a crosspoint matrix, a property list -- while a row whose
    name column is empty is one bad row in a table that is otherwise fine. Read
    together, the first blank `device` cell in a 474-row discovery table used to
    end the read of it.
    """
    have = set(headers)
    for rule in SEARCH_ROW_RULES:
        if have.issuperset(rule[0]):
            return rule
    return None


# Which column says what a connection BELONGS TO. A capture point names its
# device, a pin names the node it is on: either way it is the join back to the
# instance, and reading it out of the detail string at the far end would be
# parsing a sentence for a fact that was a field here.
SEARCH_OWNER_COLUMNS = ('device', 'node', 'ref')


def search_row(rule, row):
    """One row as (kind, name, detail, owner, side), or None when nothing names it."""
    _, kind, name_column, detail_columns = rule

    if name_column is None:                # a link: the two ends ARE the name
        left = str(row.get('from') or '').strip()
        right = str(row.get('to') or '').strip()
        name = f'{left} → {right}' if left and right else ''
    else:
        name = str(row.get(name_column) or '').strip()

    if not name or name in ('N/A', '-'):
        return None

    detail = []
    for column in detail_columns:
        if column == name_column or column in SEARCH_VOLATILE:
            continue
        value = str(row.get(column) or '').strip()
        if value and value not in ('N/A', '-') and value not in detail:
            detail.append(value)

    owner = ''
    for column in SEARCH_OWNER_COLUMNS:
        candidate = str(row.get(column) or '').strip()
        if candidate and candidate not in ('N/A', '-') and candidate != name:
            owner = candidate
            break

    # Which way it faces, carried as its own field rather than left inside the
    # sentence. `input` and `output` are how the shell tells the two apart when
    # it lists what is on a panel, and sniffing a joined detail string for the
    # word would find `input` in `Digital inputs 1-2` as readily as in a side.
    return kind, name, ' · '.join(detail), owner, str(row.get('side') or '').strip()


def search_index():
    """Every panel, instance and connection in the tree, as one flat list.

    Built by walking the displays the same way `/api/tree` does, so a display
    that gained a panel this morning is searchable without anything being
    regenerated. Held in `_SEARCH_CACHE` afterwards: the walk reads ~12 MB of
    frame JSON and the answer only changes when the folders do.
    """
    displays = list_displays()
    panels = []
    rows = {}                              # (kind, name) -> entry, so a thing
                                           # on four panels is one row with four

    for display in displays:
        folder_name = display.get('folder') or display.get('name')
        root = frame_root(folder_name)
        if not root or not os.path.isdir(root):
            continue

        # `walk_tree`, not `build_tree`: the search index reads frame CONTENT
        # and never a tab label, so resolving 30 trees' worth of device names
        # here would be work nothing asks for.
        stack = [walk_tree(root, folder_name)]
        while stack:
            node = stack.pop()
            for child in node.get('children') or []:
                if child.get('type') == 'directory':
                    stack.append(child)
                    continue
                if not child.get('name', '').endswith('.json'):
                    continue
                content = child.get('content')
                if content is None:
                    continue

                path = child.get('path') or ''
                panels.append({'kind': 'panel',
                               'display': display['name'],
                               'displayId': display['id'],
                               'path': path})

                for table in search_tables(content, []):
                    rule = search_rule(table.get('headers') or [])
                    if rule is None:
                        continue
                    topic = table.get('topic') or ''
                    for row in table.get('data') or []:
                        if not isinstance(row, dict):
                            continue
                        read = search_row(rule, row)
                        if not read:
                            continue
                        kind, name, detail, owner, side = read
                        entry = rows.get((kind, name))
                        if entry is None:
                            entry = rows[(kind, name)] = {
                                'kind': kind, 'name': name, 'detail': detail,
                                'of': owner, 'side': side,
                                'topic': str(row.get('topic') or topic or ''),
                                # The console this thing opens, when its row
                                # carries one. Same exact string every generated
                                # console binds its widgets to, so the search
                                # result joins to a control surface without a
                                # second identity -- see APK:OS/Apps/Frames/
                                # go-to-device.js, which owns the index.
                                #
                                # `topic` above is where the row's VALUE lives
                                # and is not this: a capture point's topic names
                                # the pin, and the box that pin is on is a
                                # different string. Reading one as the other is
                                # what left search able to find a 34401A and
                                # unable to open it.
                                'prefix': str(row.get('_topic_prefix') or ''),
                                'where': []}
                        if len(entry['where']) < SEARCH_WHERE_LIMIT and not any(
                                w['path'] == path for w in entry['where']):
                            entry['where'].append({'display': display['name'],
                                                   'displayId': display['id'],
                                                   'path': path})

    return {'built': int(time.time()),
            'entries': panels + sorted(rows.values(),
                                       key=lambda e: (e['kind'], e['name']))}


_SEARCH_CACHE = {}


def search_answer(rebuild=False):
    """`search_index()`, built once. `?rebuild=1` is the way to a second walk."""
    if rebuild or not _SEARCH_CACHE.get('index'):
        _SEARCH_CACHE['index'] = search_index()
    return _SEARCH_CACHE['index']


@GET.route('/api/search')
def get_search(self, path, qs):
    # The footer's search box, and the only reader. Built on the first
    # ask and held, because the walk reads every frame in the tree --
    # see search_index. `&rebuild=1` is how a folder added since boot
    # becomes findable without restarting the server.
    rebuild = (qs.get('rebuild') or ['0'])[0] not in ('0', '', 'false')
    return self.send_json(search_answer(rebuild))
