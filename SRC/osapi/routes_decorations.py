# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/decorations — the operator's emoji and note on any text (osapi.decorations).

    GET  /api/decorations   {items: {"<text>": {emoji, note, at}}}
    POST /api/decorations   {text, emoji?, note?} — neither emoji nor note removes it

The POST body is read as JSON whatever its Content-Type, so a page on another
port (the Discovery Engine's :8120) can send it as text/plain and skip a CORS
preflight.
"""

from osapi import decorations
from osapi.routing import GET, POST


@GET.route('/api/decorations', '/api/os/decorations')
def get_decorations(self, path, qs):
    return self.send_json(decorations.all_items())


@POST.route('/api/decorations', '/api/os/decorations')
def post_decoration(self, path, payload):
    body, status = decorations.put(payload)
    return self.send_json(body, status)
