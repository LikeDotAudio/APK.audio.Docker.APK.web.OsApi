# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""/api/os/bench/all-off — ⏻ the bench's power-off button (bench_all_off.py).

    POST /api/os/bench/all-off   every unit's own output-state OFF, now: {sent, skipped}
    GET  /api/os/bench/all-off   what it would send (nothing is sent)
"""

from osapi.routing import GET, POST


def _parts(self):
    try:
        import bench_all_off
        import bus
        import capture_store
        import device_panels
        import os_roots
    except Exception as err:                        # noqa: BLE001
        self.send_json({'error': f'ALL OFF is not available: {err}'}, 501)
        return None
    return bench_all_off, capture_store.STORE, device_panels.PANELS, os_roots.komand_library(), bus


@POST.route('/api/os/bench/all-off', '/api/bench/all-off')
def post_all_off(self, path, payload):
    parts = _parts(self)
    if parts is None:
        return None
    mod, rec, panels, library, bus = parts
    if not bus.available():
        return self.send_json({'error': 'no bus: nothing could be sent', 'code': 'broker_unreachable'}, 503)
    # One connection for the whole press, not one per unit.
    batch = []
    result = mod.all_off(lambda t, c, r: batch.append({'topic': t, 'payload': c, 'retain': r}), library,
                         recorder=rec, panels=panels)
    if batch:
        bus.publish_many(batch, client_id='apkos-all-off')
    return self.send_json(result)


@GET.route('/api/os/bench/all-off', '/api/bench/all-off')
def get_all_off(self, path, qs):
    parts = _parts(self)
    if parts is None:
        return None
    mod, rec, panels, library, _bus = parts
    plan = []
    return self.send_json(mod.all_off(lambda t, c, r: plan.append(c), library, recorder=rec, panels=panels,
                                      say=lambda *_a: None) | {'dry_run': True})
