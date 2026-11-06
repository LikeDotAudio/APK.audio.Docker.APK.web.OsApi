# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🧭 The route tables — what used to be `do_GET`'s 440-line `if path ==` chain.

Each `osapi/routes_*.py` registers its routes here at import:

    from osapi.routing import GET, POST

    @GET.route('/api/displays')
    def get_displays(self, path, qs):           # `self` is the ApkOsHandler
        return self.send_json({'displays': list_displays()})

    @GET.prefix('/api/netgear/')
    def get_netgear(self, path, qs): ...

A request is answered by its EXACT path first, then by the first PREFIX that
matches, in registration order — the same precedence the chain had, because in
the chain every exact route that shares a prefix (`/api/instrument/status`,
`/api/device/groups`) sat above the prefix block that would have swallowed it.
`osapi.routes_test`-style checks live in http_routes_test.py.

GET routes take `(self, path, qs)`, POST `(self, path, payload)` with the JSON
body already parsed, DELETE `(self, path)`. What no route claims falls through
to the handler's own fallbacks in server.py (the JSON 404 for `/api/*`, the
mounts, the OS tree).

DEPRECATED SPELLINGS. `deprecate(handler, successor)` marks the answer with
`Deprecation: true`, `Sunset: <SUNSET>` and a `Link: <successor>;
rel="successor-version"` header (RFC 8594), so a caller of an alias sees the
date it stops answering. The canonical spellings are listed in
Documentation/🧩Manual and Artifacts/ARCHITECTURE.md ("Route spellings").
"""

# The date the deprecated aliases stop answering. One date for all of them,
# announced on every response that uses one.
SUNSET = 'Fri, 30 Apr 2027 00:00:00 GMT'


class Routes:
    """One verb's table: exact paths, then prefixes in the order they were added."""

    def __init__(self, verb):
        self.verb = verb
        self.exact = {}
        self.prefixes = []

    def route(self, *paths):
        def register(fn):
            for path in paths:
                if path in self.exact:
                    raise ValueError(f'{self.verb} {path} registered twice '
                                     f'({self.exact[path].__module__} and {fn.__module__})')
                self.exact[path] = fn
            return fn
        return register

    def prefix(self, *prefixes):
        def register(fn):
            for prefix in prefixes:
                self.prefixes.append((prefix, fn))
            return fn
        return register

    def find(self, path):
        """The function that answers `path`, or None."""
        fn = self.exact.get(path)
        if fn is not None:
            return fn
        for prefix, fn in self.prefixes:
            if path.startswith(prefix):
                return fn
        return None

    def paths(self):
        """Every exact path and prefix, for the tests and the docs."""
        return sorted(self.exact) + [p + '*' for p, _ in self.prefixes]


GET = Routes('GET')
POST = Routes('POST')
DELETE = Routes('DELETE')


def deprecate(handler, successor, sunset=SUNSET):
    """Mark this response as coming from a deprecated alias of `successor`.

    `sunset` is the alias's own date when it is not the shared one (big-picture@1's
    read-only route stops answering earlier — osapi.big_picture.BIG_PICTURE_V1_SUNSET)."""
    handler.deprecation_headers = (
        ('Deprecation', 'true'),
        ('Sunset', sunset),
        ('Link', f'<{successor}>; rel="successor-version"'),
    )
