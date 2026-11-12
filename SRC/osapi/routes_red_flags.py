# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/captures/red-flags — the red-flag tickets (red_flags.py): VISA commands that failed or were slow.

    GET  /api/os/captures/red-flags?status=open&device=&since=&limit=   tickets, most recent first
    POST /api/os/captures/red-flags/close  {id, note?}                   close one: the cause is dealt with
    POST /api/os/captures/red-flags/retry  {id}                          🐞 Retry with debug: the ticket's own
                                                                         command once, traced (retry_debug.py)
    GET  /api/os/captures/red-flags/retry?retry=<id> | ?ticket=<n>       that retry's steps so far / the last kept

Under /api/os/ because the portal (:8080) and the gateway already forward that prefix.
"""

import time

from osapi.routing import GET, POST

try:
    import red_flags
except Exception as _err:                          # noqa: BLE001 — reported by the route, never fatal
    red_flags = None
try:
    import retry_debug
except Exception as _err:                          # noqa: BLE001 — reported by the route, never fatal
    retry_debug = None


def _arg(qs, name, default=''):
    return (qs.get(name) or [default])[0]


@GET.route('/api/os/captures/red-flags', '/api/captures/red-flags')
def get_red_flags(self, path, qs):
    if red_flags is None:
        return self.send_json({'error': 'the red-flag book is not available'}, 501)
    try:
        since = float(_arg(qs, 'since', '0') or 0)
    except ValueError:
        since = 0.0
    if since < 0:
        since = time.time() + since
    try:
        limit = max(1, min(5000, int(_arg(qs, 'limit', '500'))))
    except ValueError:
        limit = 500
    book = red_flags.TICKETS
    return self.send_json({'book': book.status(),
                           'tickets': book.tickets(status=_arg(qs, 'status') or None,
                                                   device=_arg(qs, 'device') or None,
                                                   since=since, limit=limit,
                                                   resource=_arg(qs, 'resource') or None)})


@POST.route('/api/os/captures/red-flags', '/api/captures/red-flags')
def post_red_flag(self, path, payload):
    if red_flags is None:
        return self.send_json({'error': 'the red-flag book is not available'}, 501)
    p = payload or {}
    device = str(p.get('device') or 'gui')
    resource = p.get('resource')
    command = str(p.get('command') or '')
    kind = str(p.get('kind') or 'timeout')
    why = str(p.get('why') or 'Action expected reaction but timed out')
    elapsed_ms = int(p.get('elapsed_ms') or 0)
    flag_dict = {'kind': kind, 'why': why, 'elapsed_ms': elapsed_ms}
    ticket = red_flags.TICKETS.flag(device, resource, command, flag_dict)
    return self.send_json(ticket or {'ok': True, 'device': device, 'command': command, 'why': why})


@POST.route('/api/os/captures/red-flags/close', '/api/captures/red-flags/close')
def post_red_flag_close(self, path, payload):
    if red_flags is None:
        return self.send_json({'error': 'the red-flag book is not available'}, 501)
    try:
        ticket_id = int((payload or {}).get('id'))
    except (TypeError, ValueError):
        return self.send_json({'error': 'id: the ticket number to close'}, 400)
    ticket = red_flags.TICKETS.close(ticket_id, (payload or {}).get('note'))
    if ticket is None:
        return self.send_json({'error': f'no open ticket #{ticket_id}'}, 404)
    return self.send_json(ticket)


@POST.route('/api/os/captures/red-flags/retry', '/api/captures/red-flags/retry')
def post_red_flag_retry(self, path, payload):
    """🐞 Retry with debug — ONLY the ticket's own command (read from the book by its number)."""
    if red_flags is None or retry_debug is None:
        return self.send_json({'error': 'the red-flag book is not available'}, 501)
    try:
        ticket_id = int((payload or {}).get('id'))
    except (TypeError, ValueError):
        return self.send_json({'error': 'id: the ticket number to retry'}, 400)
    doc, status = retry_debug.start(ticket_id)
    return self.send_json(doc, status)


@GET.route('/api/os/captures/red-flags/retry', '/api/captures/red-flags/retry')
def get_red_flag_retry(self, path, qs):
    if retry_debug is None:
        return self.send_json({'error': 'the red-flag book is not available'}, 501)
    ticket = _arg(qs, 'ticket')
    try:
        doc = retry_debug.session(retry_id=_arg(qs, 'retry') or None,
                                  ticket_id=int(ticket) if ticket else None)
    except ValueError:
        return self.send_json({'error': 'ticket: a ticket number'}, 400)
    if doc is None:
        return self.send_json({'error': 'no such retry'}, 404)
    return self.send_json(doc)
