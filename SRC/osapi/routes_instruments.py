# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""Instruments — komand skills, one discovered instrument's status / GUI / send,
and the instrument API family `/api/instrument/*` with its deprecated aliases.

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import os

from osapi.context import instrument_page
from osapi.instruments import device_api, family_things, instrument_api_index, komand_skills
from osapi.routing import GET, POST, deprecate

# THE CANONICAL SPELLING IS `/api/instrument/…` (behind the gateway,
# `/api/os/instrument/…`). The plural `/api/instruments…`, the bare
# `/api/instrument` and the instrument-API forms under `/api/device/` are
# aliases that still answer, marked deprecated with a Sunset date (see
# osapi.routing.SUNSET and ARCHITECTURE.md "Route spellings"). `/api/device/`
# routes that are NOT the instrument API — groups, group/command, command — are
# their own exact routes and are canonical.
CANONICAL_PREFIX = '/api/instrument/'
ALIAS_PREFIXES = ('/api/instruments/', '/api/device/')


def deprecate_alias(self, path):
    """Mark the answer deprecated when `path` is an alias spelling."""
    if path in ('/api/instrument', '/api/instruments'):
        return deprecate(self, CANONICAL_PREFIX + 'api')
    for alias in ALIAS_PREFIXES:
        if path.startswith(alias):
            return deprecate(self, CANONICAL_PREFIX + path[len(alias):])
    return None


@GET.route('/api/komands')
def get_komands(self, path, qs):
    return self.send_json(komand_skills())


@GET.route('/api/instrument/status', '/api/instrument/gui')
def get_instrument_page(self, path, qs):
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    if path.endswith('/status'):
        return self.send_json(instrument_page.status(
            (qs.get('protocol') or [''])[0], (qs.get('resource') or [''])[0],
            (qs.get('model') or [''])[0], (qs.get('serial') or [''])[0]))
    body = instrument_page.gui_html(qs).encode('utf-8')
    self.send_response(200)
    self.send_header('Content-Type', 'text/html; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(body)
    return


@GET.route('/api/instrument/panel')
def get_instrument_panel(self, path, qs):
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.panels((qs.get('model') or [''])[0])
    return self.send_json(body, status)


@GET.route('/api/instrument/families')
def get_instrument_families(self, path, qs):
    """Every family's thing.json roles: {families: {DMM: {roles, about}, …}}."""
    return self.send_json({'families': family_things()})


@POST.route('/api/instrument/send')
def post_instrument_send(self, path, payload):
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.send(payload)
    return self.send_json(body, status)


@POST.route('/api/instrument/certify')
def post_instrument_certify(self, path, payload):
    """One try of the GUI certificate's test of one command on one unit (the page's Certify)."""
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.certify(payload or {}, device_api)
    return self.send_json(body, status)


@POST.route('/api/instrument/certify/log')
def post_instrument_certify_log(self, path, payload):
    """The page's CERTIFY ALL log, saved as it goes."""
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.certify_log_save(payload or {})
    return self.send_json(body, status)


@POST.route('/api/instrument/certify/clear')
def post_instrument_certify_clear(self, path, payload):
    """CLEAR FAILURES: set aside this unit's failed Certify tries (kept in the book)."""
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.clear_failures(payload or {})
    return self.send_json(body, status)


@GET.route('/api/instrument/certify/log')
def get_instrument_certify_log(self, path, qs):
    """This unit's CERTIFY ALL logs, or one of them whole."""
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.certify_logs(*((qs.get(k) or [''])[0] for k in ('protocol', 'resource', 'model', 'id')))
    return self.send_json(body, status)


@POST.route('/api/instrument/recover')
def post_instrument_recover(self, path, payload):
    """One round of putting a stuck unit back (the page's CERTIFY ALL, reset as needed)."""
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.recover(payload or {})
    return self.send_json(body, status)


@GET.route('/api/instrument/certify')
def get_instrument_certified(self, path, qs):
    """The unit's record of Certify tries — the instrument page's status column."""
    if not instrument_page:
        return self.send_json({'error': 'the instrument page module is not available'}, 501)
    body, status = instrument_page.certified(*((qs.get(k) or [''])[0] for k in ('protocol', 'resource', 'model')))
    return self.send_json(body, status)


@GET.route('/api/instrument', '/api/instruments')
@GET.prefix('/api/instrument/', '/api/instruments/', '/api/device/')
def get_instrument_api(self, path, qs):
    deprecate_alias(self, path)
    prefix = None
    for pfx in ('/api/instrument/', '/api/instruments/', '/api/device/'):
        if path.startswith(pfx):
            prefix = pfx
            break

    sub = path[len(prefix):].strip('/') if prefix else ''
    parts = [p for p in sub.split('/') if p]

    if not parts or parts == ['api']:
        model = (qs.get('model') or [''])[0]
        family = (qs.get('family') or [''])[0]
        body, code = device_api(model, family)
        return self.send_json(body, code)

    family = None
    model = None
    action = None
    command = None

    if len(parts) == 1:
        p0 = parts[0]
        if p0.endswith('.api.json'):
            model = p0[:-9]
        else:
            model = p0
    elif len(parts) == 2:
        p0, p1 = parts[0], parts[1]
        idx = instrument_api_index()
        if p0.upper() in idx:
            model = p0
            action = p1
        else:
            family = p0
            if p1.endswith('.api.json'):
                model = p1[:-9]
            else:
                model = p1
    elif len(parts) == 3:
        family, model, action = parts[0], parts[1], parts[2]
    elif len(parts) >= 4:
        family, model, action, command = parts[0], parts[1], parts[2], parts[3]

    if not action or action.endswith('.api.json'):
        body, code = device_api(model, family)
        return self.send_json(body, code)

    if action == 'health':
        body, code = device_api(model, family)
        if code != 200:
            return self.send_json(body, code)
        return self.send_json({
            'ok': True,
            'model': body.get('model', model),
            'family': body.get('family', family),
            'status': 'online',
            'health': 'healthy'
        })

    idx = instrument_api_index()
    found = idx.get(str(model).strip().upper()) if model else None
    if found and os.path.isfile(os.path.join(os.path.dirname(found['path']), action)):
        return self.send_file(os.path.join(os.path.dirname(found['path']), action))

    if action in ('nab', 'get', 'set', 'rig', 'do'):
        body, code = device_api(model, family)
        if code != 200:
            return self.send_json(body, code)
        endpoints = body.get('endpoints', {})
        cmd_def = endpoints.get(action, {}).get(command) if command else None
        return self.send_json({
            'ok': True,
            'model': body.get('model', model),
            'family': body.get('family', family),
            'verb': action,
            'command': command,
            'endpoint': cmd_def
        })

    return self.send_json({'error': f'no such instrument endpoint: {path}'}, 404)


@POST.prefix('/api/instrument/', '/api/instruments/')
def post_instrument_api(self, path, payload):
    deprecate_alias(self, path)
    prefix = '/api/instrument/' if path.startswith('/api/instrument/') else '/api/instruments/'
    sub = path[len(prefix):].strip('/')
    parts = [p for p in sub.split('/') if p]
    family = None
    model = None
    action = None
    command = None
    if len(parts) == 3:
        family, model, action = parts[0], parts[1], parts[2]
    elif len(parts) >= 4:
        family, model, action, command = parts[0], parts[1], parts[2], parts[3]
    body, code = device_api(model, family)
    if code != 200:
        return self.send_json(body, code)
    endpoints = body.get('endpoints', {})
    cmd_def = endpoints.get(action, {}).get(command) if command else None
    return self.send_json({
        'ok': True,
        'model': body.get('model', model),
        'family': body.get('family', family),
        'verb': action,
        'command': command,
        'payload': payload,
        'endpoint': cmd_def
    })
