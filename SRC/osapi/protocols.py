# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""One protocol stack's config.ini, for `/api/config`.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import configparser
import io
import os
import os_roots
import re

from osapi.context import REPO_ROOT


# --------------------------------------------------------------------------
# Protocol config.ini
# --------------------------------------------------------------------------

# Every bridge keeps its settings in its own crate. Since the pod-repo split that
# crate is its own stack -- `APK:PODS/POD:APK_THICK/APK:plugin:<NAME>/SRC/config.ini`,
# or `APK:lib:<NAME>/SRC/` for the libraries -- and before it was
# <ComProtocols>/Protocol-<proto>/config.ini. The Protocols window reads them over
# /api/config and republishes them, retained, to APK.audio/System/Config/<proto>.
# Without this route the fetch falls through to the static handler below and comes
# back as the 404 page -- an HTML document the panel then tries to parse as JSON,
# which is why every tab says "Unexpected token '<'" whether or not its protocol
# is running.
#
# This constant is the only thing that names the directory, and the name carries a
# COLON. When it resolves to nothing, `protocol_crate` returns None for all 22
# crates that have a config.ini and every protocol tab gets a 404 that looks like
# an unimplemented bridge. Verify this path exists before trusting a 404 here.
COMPROTOCOLS_ROOT = os_roots.POD_ROOT

# The stack kinds whose SRC/ is a crate with a config.ini: `APK:<kind>:<NAME>`.
# Matched on the folded NAME, exactly as the legacy walk below matches its token.
PROTOCOL_STACK_KINDS = ('plugin', 'lib')

# The token in the panel JSON is lower case (`dnssd`, `smpte2138`); some crate
# folders are not (`Protocol-AVB-Milan`, `Protocol-Dante`). Match on the folded
# name so the panel never has to know how a folder was capitalised.
#
# AND MATCH THE SUFFIX, NOT THE PREFIX. The protocol token after the first
# separator is the half that has never moved; the half in front has been renamed
# three times, and each time a prefix match emptied this route for every crate at
# once with no error -- see the note above `COMPROTOCOLS_ROOT`. This is the same
# rule `orchestrator/src/broker.rs` states at `protocol_token`, and the two are
# read against each other on every bench: a kind one of them knows and the other
# does not is a crate whose tab 404s while its config is on the bus.
#
# BOTH SEPARATORS. The 2026-09-04 flatten moved four kinds onto `:` and left the
# rest on `-`, and this route knew only `-` until 2026-09-07 -- so `Audio:Dante`,
# `CLOCK:PTP` and the five `Discovery:*` crates answered 404 here the whole time
# while the orchestrator published their configs quite happily. The FIRST
# separator, because `Protocol-AVB-Milan` is one module named `AVB-Milan`.
#
# Current spellings win over legacy ones, and that tie-break is DEFENSIVE RATHER
# THAN LOAD-BEARING (PLAN-267.01). `apkaudio-MacLookup/` is gone from disk, but
# `apkaudio-maclookup` bakes its cache path in at compile time
# (`env!("CARGO_MANIFEST_DIR")`) and calls `create_dir_all` before writing, so any
# Rust binary still linked against an old rlib RECREATES the legacy folder the
# next time it learns a vendor. A legacy directory here is a running process's
# droppings, not a crate, and must never be answered with while a current
# spelling exists.
PROTOCOL_KINDS = ('protocol', 'discovery', 'audio', 'clock', 'apkaudio', 'oacom')
LEGACY_PROTOCOL_KINDS = ('apkaudio', 'oacom')

# How deep below the node a crate may sit. The node root is 1; a GROUP folder --
# `Protocol/`, `AUDIO/`, `CLOCK/` -- puts its crates at 2; `Vendors/<vendor>/`
# puts them at 3. A flat listdir was right until 2026-09-04 and wrong twice
# after it, both times SILENTLY: a group move leaves a directory that reads
# exactly like a directory which never held a crate.
PROTOCOL_CRATE_DEPTH = 3


def protocol_token(entry):
    """The protocol a crate folder is for, or (None, None) if it is not one."""
    cut = min((i for i, c in enumerate(entry) if c in '-:'), default=-1)
    if cut < 1 or cut == len(entry) - 1:
        return None, None
    kind = entry[:cut].lower()
    if kind not in PROTOCOL_KINDS:
        return None, None
    return kind, entry[cut + 1:]


def protocol_crate(proto):
    """Absolute path of the bare-metal crate for `proto`, or None."""
    wanted = proto.lower()
    if not os.path.isdir(COMPROTOCOLS_ROOT):
        return None

    # One stack, one crate: `PLUGIN.DANTE/SRC` (or the older `APK:plugin:DANTE`)
    # answers `dante`.
    for entry in sorted(os.listdir(COMPROTOCOLS_ROOT)):
        kind, _, token = entry.removeprefix('APK:').replace(':', '.').partition('.')
        if kind.lower() in PROTOCOL_STACK_KINDS and token.lower() == wanted:
            crate = os.path.join(COMPROTOCOLS_ROOT, entry, 'SRC')
            if os.path.isfile(os.path.join(crate, 'config.ini')):
                return crate

    legacy = None
    frontier = [(COMPROTOCOLS_ROOT, 1)]
    while frontier:
        directory, depth = frontier.pop(0)
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            continue
        for entry in entries:
            folder = os.path.join(directory, entry)
            if not os.path.isdir(folder):
                continue
            kind, token = protocol_token(entry)
            if kind is None:
                # Not a crate: a GROUP, and the crates are inside it.
                if depth < PROTOCOL_CRATE_DEPTH:
                    frontier.append((folder, depth + 1))
                continue
            if token.lower() != wanted:
                continue
            if kind not in LEGACY_PROTOCOL_KINDS:
                return folder
            if legacy is None:
                legacy = folder
    return legacy


def protocol_config(proto):
    """Read one crate's config.ini into {section: {key: value}}."""
    if not proto or not re.match(r'^[a-z0-9][a-z0-9_.-]*$', proto):
        return {'ok': False, 'error': f'not a protocol token: {proto}'}, 400

    folder = protocol_crate(proto)
    if not folder:
        return {'ok': False, 'error': f'no crate for protocol: {proto}'}, 404

    path = os.path.join(folder, 'config.ini')
    rel = os.path.relpath(path, REPO_ROOT)
    if not os.path.isfile(path):
        return {'ok': False, 'error': f'no config.ini in {os.path.basename(folder)}'}, 404

    parser = configparser.ConfigParser()
    # Keys are read by name on the bus (`topic_listen`, not `Topic_Listen`),
    # so keep them exactly as the file spells them.
    parser.optionxform = str
    try:
        with io.open(path, 'r', encoding='utf-8') as fh:
            parser.read_file(fh)
    except (configparser.Error, OSError) as exc:
        return {'ok': False, 'error': f'{rel}: {exc}'}, 500

    config = {name: dict(parser.items(name)) for name in parser.sections()}
    defaults = dict(parser.defaults())
    if defaults:
        config['DEFAULT'] = defaults
    return {'ok': True, 'proto': proto, 'path': rel, 'config': config}, 200
