# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The network side — the NetBox pass-through, a protocol stack's config.ini, the
interface candidates and the netgear inventory (GET / POST / DELETE under
`/api/netgear/`).

Cut out of server.py's `do_GET` / `do_POST` chains (2026-10-30 audit, IMPROVEMENTS #4)
with every route's body unchanged; registered in osapi.routing by importing this module.
"""

import os

from osapi.context import netgear_switches, network_candidates
from osapi.protocols import protocol_config
from osapi.routing import DELETE, GET, POST

# The Network display's prefix, and the one place its absence is answered.
#
# `API_BASE` in the NETWORK.Switch softapp's js/state.js is the other half of
# this string. 501 and not 404: the route exists, the module behind it did not
# import, and the two are different problems for whoever is reading the console.
NETGEAR_MOUNT = '/api/netgear/'


@GET.route('/api/netbox/config', '/api/netbox')
def get_netbox(self, path, qs):
    # NO TOKEN IS WRITTEN HERE, AND NO WRITE TOKEN LEAVES THIS PROCESS.
    #
    # This route answers anyone who can reach the port, so whatever it
    # returns is handed to every visitor. It used to fall back to a
    # token committed in source and return it as `token`, `readToken`
    # AND as the write token -- a checkout with no `.env` gave every
    # browser write access to NetBox. Now an unset NETBOX_API_TOKEN says so with
    # `null`, and netbox-client.js tells the operator "no token
    # configured" instead of quietly using a key nobody chose.
    #
    # The environment's token is the bench's READ key. A write token is
    # something an operator pastes into their own browser (the prompt in
    # netbox-client.js); there is no server-side write route, and until
    # there is one, writes do not go through this server at all.
    #
    # NO ADDRESS IS WRITTEN HERE EITHER. NETBOX_URL is the bench's to set; unset,
    # `address` is null and netbox-client.js uses its own default — the port is
    # DATABASE.server.NETBOX's to publish, and a second copy of it here was one
    # more place for it to go stale (W07 handoff, 2026-10-30).
    netbox_url = os.environ.get('NETBOX_URL') or None
    user_token = os.environ.get('NETBOX_API_TOKEN') or None
    return self.send_json({
        'address': netbox_url,
        'token': user_token,
        'status': 'ok' if user_token else 'no token configured'
    })


@GET.route('/api/config')
def get_protocol_config(self, path, qs):
    payload, status = protocol_config(
        (qs.get('proto') or [''])[0].strip().lower())
    return self.send_json(payload, status)


@GET.route('/api/network/candidates')
def get_candidates(self, path, qs):
    # DELIBERATELY NOT UNDER /api/netgear/. A candidate has no vendor —
    # it is an interface with a carrier and a guess about the far end,
    # and the far end is as likely to be a TRENDnet, a router or an
    # access point as an M4350 (PLAN-453.01). Putting it behind the one
    # vendor's prefix is how the next vendor ends up with nowhere to be
    # listed, which is that plan's whole fault.
    if not network_candidates:
        return self.send_json(
            {'error': 'the candidates module is not available'}, 501)
    return self.send_netgear(network_candidates.list_candidates())


@GET.prefix(NETGEAR_MOUNT)
def get_netgear(self, path, qs):
    route = self.netgear_route(path)
    if not netgear_switches:
        return self.send_json(
            {'error': 'the netgear module is not available'}, 501)
    if route == 'switches':
        return self.send_netgear(netgear_switches.list_inventory())
    if route == 'pushlog':
        return self.send_netgear(netgear_switches.pushlog())
    return self.send_json({'error': f'no such netgear route: {route}'}, 404)


@POST.prefix(NETGEAR_MOUNT)
def post_netgear(self, path, payload):
    route = self.netgear_route(path)
    if not netgear_switches:
        return self.send_json(
            {'error': 'the netgear module is not available'}, 501)
    parts = route.split('/')
    # `switches` alone adds one; `switches/<id>/<verb>` acts on one. The
    # verb is NOT passed through -- read_switch() holds the allow-list,
    # because this segment comes off a URL and becomes a subprocess
    # argument. `set` is split out here rather than allow-listed there:
    # a write is logged and a read is not, and that difference should be
    # visible in the routing rather than buried in one function.
    if parts == ['switches']:
        return self.send_netgear(netgear_switches.add_switch(payload))
    if len(parts) == 3 and parts[0] == 'switches':
        if parts[2] == 'set':
            return self.send_netgear(
                netgear_switches.push_config(parts[1], payload))
        return self.send_netgear(
            netgear_switches.read_switch(parts[1], parts[2]))
    return self.send_json({'error': f'no such netgear route: {route}'}, 404)


@DELETE.prefix(NETGEAR_MOUNT)
def delete_netgear(self, path):
    """Removal, and only the Network display asks for it.

    BaseHTTPRequestHandler answers 501 to a verb it has no method for, which
    is the right answer for every path but this one -- so DELETE exists for a
    single route and says 404 to everything else rather than becoming a second
    place where the server's URL space is defined.
    """
    route = self.netgear_route(path)
    if not netgear_switches:
        return self.send_json(
            {'error': 'the netgear module is not available'}, 501)

    parts = route.split('/')
    if len(parts) == 2 and parts[0] == 'switches':
        return self.send_netgear(netgear_switches.remove_switch(parts[1]))
    return self.send_json({'error': f'no such netgear route: {route}'}, 404)
