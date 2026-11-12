# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page itself: one bare GUI page per box (gui_html), its script in three parts."""

import html
import json

from .settings import _tunable
from .page_script_talk import SCRIPT_TALK
from .page_script_certify import SCRIPT_CERTIFY
from .page_script_commands import SCRIPT_COMMANDS


_HEAD = """<!doctype html>
<html><head><meta charset="utf-8"><title>%(title)s</title>
<style>
/* APPROVED = the unit's panel is unlocked (a whole-GUI certificate, every command's own
   passing try, or its declaration — ROAD-3608): the whole page goes light green
   (owner, 2026-11-11), so an approved unit is told apart at a glance. */
body.approved { background: #e6f6e6; }
body.approved tr:nth-child(odd) { background: #f4fbf4; }
body.approved tr:nth-child(even) { background: #dff0df; }
table { border-collapse: collapse; }
tr:nth-child(odd) { background: #fff; }
tr:nth-child(even) { background: #eee; }
td { padding: 2px 6px; }
td.buttons { white-space: nowrap; }
/* A command wider than 300 characters wraps rather than widening the table;
   the break falls after a `;` (see commandRow) where it can. */
td.cmd { max-width: 300ch; overflow-wrap: anywhere; }
pre.shmoo { max-height: 40em; overflow: auto; font-size: 12px; background: #f6f6f6; padding: 6px; white-space: pre-wrap; }
td.cmd span { white-space: pre-wrap; }
td.cmd span.again { font-style: italic; color: #666; }
/* The breakout: hovering the long command shows every piece of it, the
   short form beside each long mnemonic, what each query answers, the args
   and the notes. Below the cell, over the rows under it; it never takes the
   pointer, so the fields in the cell stay usable. */
td.cmd { position: relative; }
td.cmd .breakout { display: none; position: absolute; left: 0; top: 100%%; z-index: 10;
  min-width: 40ch; max-width: 110ch; padding: 6px 10px; margin: 0;
  background: #ffffe8; border: 1px solid #aa9; box-shadow: 2px 2px 6px #0004;
  font-size: 12px; white-space: pre-wrap; pointer-events: none; }
td.cmd:hover .breakout { display: block; }
button.stop { background: #d00; color: #fff; border-color: #900; }
/* The certificate status of each command on THIS unit, from its Certify tries. */
output.cert { white-space: nowrap; font-weight: bold; }
.cert.pass { color: #080; } .cert.fail { color: #c00; } .cert.timeout, .cert.desync { color: #b60; }
.cert.withheld, .cert.not-exercised, .cert.never, .cert.expected, .cert.absent { color: #777; font-weight: normal; }
.cert.never button { color: #555; font-weight: normal; }
.cert.inherited { font-style: italic; }   /* the same model's result, not tried on this unit yet */
#cert-summary { margin: 4px 0 10px; }
#cert-summary label.outputs { margin-left: 8px; }
#cert-summary .panel-rule { margin-top: 4px; font-size: 12px; opacity: .85; }
#cert-summary .panel-rule.unlocked { color: #4ade80; }
</style></head>
<body>
<h1>%(title)s</h1>
<p>protocol <code>%(protocol)s</code> · resource <code>%(resource)s</code> ·
<a href="%(spec)s">specification</a> · <a href="%(status)s">status (json)</a></p>

<h2>Status</h2>
<pre id="status">…</pre>

<h2>Send</h2>
<form id="raw"><input id="cmd" size="60" placeholder="*IDN?"> <button>Send</button>
<button type="button" id="raw-loop">Loop</button> <output id="reply"></output> <output id="raw-rate"></output></form>

<h2>Commands</h2>
<p id="cert-summary"></p>
<p id="cert-failures"><button type="button" id="failures-dl" title="Every failure on this unit: each command whose last Certify try failed, and every red-flag ticket (Send, Loop, Certify, the bench) — .txt and .csv">⬇ Failures report</button> <output id="failures-note"></output></p>
<p id="cert-logs"></p>
<div id="commands">…</div>

<script>
"""


# The page, whole: %-formatted by gui_html, so a literal % in it is %%.
PAGE = _HEAD + SCRIPT_TALK + SCRIPT_CERTIFY + SCRIPT_COMMANDS


def gui_html(q):
    """The bare GUI page for one box. Everything it shows it fetches live."""
    query = {k: (q.get(k) or [''])[0] for k in ('protocol', 'resource', 'model', 'family')}
    from urllib.parse import urlencode
    esc = {k: html.escape(v) for k, v in query.items()}
    return PAGE % {
        'title': html.escape(' '.join(v for v in (query['family'], query['model'],
                                                   query['resource']) if v) or 'instrument'),
        'protocol': esc['protocol'], 'resource': esc['resource'],
        'spec': html.escape('/api/instrument/api?' + urlencode(
            {'model': query['model'], 'family': query['family']})),
        'status': html.escape('/api/instrument/status?' + urlencode(
            {'protocol': query['protocol'], 'resource': query['resource']})),
        'query': json.dumps(query).replace('</', '<\\/'),
        'refresh_ms': int(_tunable('status_refresh_s') * 1000),
    }
