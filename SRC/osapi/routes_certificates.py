# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/certificates — GUI certificates (gui_certificate.py): no instrument GUI is used until it passes.

    GET  /api/os/certificates                      {slug: status} for every live VISA instrument panel —
                                                   what the shell's gate reads (valid, verdict, why)
    POST /api/os/certify  {slug, allow_outputs?}   sweep the unit now (background); 202 with its status
         … retry: ['set:Set_Am_State', …]          try just those tests again, merged into the last certificate
         … edits: {key: {before, values, min, max}} the person's changes to a test (checked: the GUI's own
                                                   settings only, never a command a certificate would not send)
    GET  /api/os/certify?slug=                     the status, with progress while it runs
    GET  /api/os/certificate?slug=&as=html|json    the latest certificate (html: the printable page, which is
                                                   also the test GUI; a live unit never tested opens it too)
"""


from osapi.routing import GET, POST

try:
    import gui_certificate
except Exception as _err:                          # noqa: BLE001 — reported by the routes, never fatal
    gui_certificate = None


def _arg(qs, name, default=''):
    return (qs.get(name) or [default])[0]


def _book(self):
    if gui_certificate is None:
        self.send_json({'error': 'GUI certificates are not available'}, 501)
        return None
    try:
        return gui_certificate.book()
    except Exception as err:                        # noqa: BLE001
        self.send_json({'error': f'GUI certificates did not open: {err}'}, 501)
        return None


@GET.route('/api/os/certificates', '/api/certificates')
def get_certificates(self, path, qs):
    book = _book(self)
    if book is None:
        return None
    panels = book.panels
    with panels.lock:
        slugs = sorted(k for k, d in panels.devices.items() if gui_certificate.is_instrument(d))
    certificates = {slug: book.status(slug) for slug in slugs}
    for slug, status in certificates.items():
        if status.get('verdict') != 'declared':     # a listen-only unit has nothing to certify
            status['certified'] = book.certified(slug)
    return self.send_json({'unlock': list(gui_certificate.UNLOCK), 'valid_days': gui_certificate.VALID_DAYS,
                           'certificates': certificates})


@POST.route('/api/os/certify', '/api/certify')
def post_certify(self, path, payload):
    book = _book(self)
    if book is None:
        return None
    slug = str((payload or {}).get('slug') or '')
    retry = (payload or {}).get('retry') or None
    if retry is not None and not isinstance(retry, list):
        return self.send_json({'error': 'retry is a list of tests (verb:command)'}, 400)
    status, err = book.start(slug, allow_outputs=bool((payload or {}).get('allow_outputs')),
                             retry=retry, edits=(payload or {}).get('edits') or None)
    if err:
        return self.send_json({'error': err}, 404 if err.startswith('no live panel') else 400)
    return self.send_json(status, 202)


@GET.route('/api/os/certify', '/api/certify')
def get_certify(self, path, qs):
    book = _book(self)
    if book is None:
        return None
    return self.send_json(book.status(_arg(qs, 'slug')))


@GET.route('/api/os/certificate', '/api/certificate')
def get_certificate(self, path, qs):
    book = _book(self)
    if book is None:
        return None
    slug = _arg(qs, 'slug')
    cert = book.latest(slug)
    html = _arg(qs, 'as') == 'html'
    if cert is None and html:                       # the test GUI opens before there is a certificate
        cert = book.untested(slug)
    if cert is None:
        return self.send_json({'error': 'never certified'}, 404)
    if not html:
        return self.send_json(cert)
    cert['scpi_of'] = book.scpi_of(slug)            # for the commands a stopped run never reached
    body = gui_certificate.render_html(cert).encode('utf-8')
    self.send_response(200)
    self.send_header('Content-Type', 'text/html; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(body)
    return None
