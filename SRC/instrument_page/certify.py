# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The instrument page's Certify button, its record and its logs, and recover — over gui_certificate."""

import time

from .settings import _CONFIG, _tunable
from .lookup import FOUND_TTL_S, _ticket, find


# The Certify button: ONE TRY of the GUI certificate's own test of one command
# (gui_certificate.certify_command), on this unit. The page asks again and again
# until it is stopped; every try is kept in the certificate book.
_devices = {}


def certify(payload, api_of):
    """{verdict, why, test, tries, reply|error} for one try; `api_of(model, family)` -> (api, code)."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    verb, command = str(payload.get('verb') or '').strip(), str(payload.get('command') or '').strip()
    if not command or not verb:
        return {'error': 'verb and command are both needed'}, 400
    try:
        import gui_certificate
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    key = (protocol, resource, model)
    hit = _devices.get(key)
    if hit and time.time() - hit[0] < FOUND_TTL_S:
        prefix, fields = hit[1], hit[2]
    else:
        prefix, fields = find(protocol, resource, model)
        if prefix is None:
            _devices.pop(key, None)
            return {'error': fields}, 404
        _devices[key] = (time.time(), prefix, fields)
    api, code = api_of(model or fields.get('model'), payload.get('family') or fields.get('type'))
    if code != 200 or not isinstance(api, dict) or not api.get('endpoints'):
        return {'error': (api or {}).get('error') or f'no SDK for {model}'}, 404
    device = {**fields, 'resource': fields.get('resource') or resource, 'model': fields.get('model') or model}
    # the family is the topic's: …/Device/<family>/<model>/Dev<n>
    if not device.get('type'):
        device['type'] = prefix.split('/Device/', 1)[-1].split('/')[0]
    try:
        import os_roots
        library = os_roots.komand_library()
    except Exception:                                # noqa: BLE001
        library = None
    declared = gui_certificate.is_declared(device, library)
    try:
        link = gui_certificate.BusLink(prefix + '/Write').open()
    except Exception as err:                         # noqa: BLE001
        return {'error': f'broker: {err}'}, 502
    try:
        result = gui_certificate.certify_command(link, device, api, verb, command,
                                                 allow_outputs=bool(payload.get('allow_outputs')),
                                                 reply_s=_tunable('certify_reply_s'),
                                                 try_s=_tunable('certify_try_s'),
                                                 putback_s=_tunable('certify_putback_s'),
                                                 slow=_CONFIG.get('instrument', 'certify_slow_keywords',
                                                                  fallback='').split(','),
                                                 slow_reply_s=_tunable('certify_slow_reply_s'),
                                                 slow_try_s=_tunable('certify_slow_try_s'),
                                                 declared=declared)
    except Exception as err:                         # noqa: BLE001 — a try that could not finish says so
        _ticket(prefix, device.get('resource') or resource, command, 'failed', 'gui_certificate_aborted',
                f'Certify {verb} {command} aborted: {type(err).__name__}: {err}')
        return {'error': f'aborted: {type(err).__name__}: {err}', 'verdict': 'aborted'}, 500
    finally:
        link.close()                                 # hung or not, this try's link is closed
    result['allow_outputs'] = bool(payload.get('allow_outputs'))   # kept with the try in the book
    # the SDK this try was judged against: a try unlocks the panel only while it is the same (ROAD-3608)
    result['sdk_hash'] = gui_certificate.sdk_hash_of(library, device)
    if result.get('disconnected'):
        _devices.pop(key, None)                      # found again from the bus on the next try
    try:
        book = gui_certificate.book()
        if not result.get('not_sent'):                # the unit never heard it: not the command's try
            book.save_try(result)
        result['tries'] = book.tries(device.get('serial'), command, device.get('model'), device.get('resource'))
    except Exception as err:                         # noqa: BLE001 — the try stands; only the record failed
        result['tries_error'] = str(err)
    t = result['test']
    said = [result['verdict']]
    # THE RESPONSE BACK, first after the verdict: what the unit said, or each value sent → read.
    if result.get('answer') is not None:
        said.append(f"answered {str(result['answer'])[:200]}")
    if result.get('tried'):
        said.append('sent ' + ', '.join(f"{x['sent']} → {x['read']}" + ('' if x.get('agreed') else ' ✗')
                                        for x in result['tried']))
    if t.get('range') and any(x is not None for x in t['range']):
        # an end neither the unit nor the SDK names is None (*ESE has no MIN|MAX and no SDK range)
        lo, hi = (('?' if x is None else f'{x:g}') for x in t['range'])
        said.append(f"range {lo} … {hi} ({t.get('range_from')})")
    said.append(f"{len(t['steps'])} steps")
    if result.get('why'):
        said.append(result['why'])
    result['steps'] = [f"{s.get('send')} → {s.get('got', s.get('error'))}" for s in t['steps']]
    if result['verdict'] in ('fail', 'timeout', 'desync'):
        # Logged as an error every time (owner, 2026-11-11), whether or not the plugin flagged the reply:
        # a readback that disagreed or a -222 found in the error queue is a failure the wire never saw.
        _ticket(prefix, device.get('resource') or resource, t.get('scpi') or command, 'failed', 'gui_certificate_failed',
                f"Certify {verb} {command}: {result['verdict']} — {result.get('why') or ''}",
                sum(int(st.get('ms') or 0) for st in t.get('steps') or []))
        return {**result, 'error': ' · '.join([result['verdict'] + ' · ' + str(result.get('why') or '')]
                                              + said[1:-1 if result.get('why') else None])}, 422
    return {**result, 'reply': ' · '.join(said)}, 200


def certified(protocol, resource, model=''):
    """{serial, commands: {command: {last, why, ts, counts}}} — this unit's record of Certify tries."""
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    try:
        import gui_certificate
        book = gui_certificate.book()
        record = book.record(fields.get('serial'), fields.get('model') or model or None,
                             fields.get('resource') or resource)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    # WHICH RULE UNLOCKED THE PANEL (ROAD-3608): the whole-GUI certificate, or every command's own try.
    panel = None
    try:
        slug = book.slug_of(fields.get('model') or model, fields.get('serial'), fields.get('resource') or resource)
        if slug:
            s = book.status(slug)
            panel = {k: s.get(k) for k in ('slug', 'valid', 'unlocked_by', 'rule', 'why', 'tries_why',
                                            'certificate_why', 'verdict', 'running')}
    except Exception as err:                         # noqa: BLE001 — the record stands; only the panel line is lost
        panel = {'error': str(err)}
    return {'serial': fields.get('serial'), 'model': fields.get('model') or model, 'commands': record,
            'panel': panel}, 200


def clear_failures(payload):
    """{cleared} — CLEAR FAILURES: this unit's failed Certify tries so far are set aside
    (kept in the book, no longer its record), so its commands read as before they failed."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    try:
        import gui_certificate
        n = gui_certificate.book().clear_failures(fields.get('serial'), fields.get('model') or model or None,
                                                  fields.get('resource') or resource)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    return {'cleared': n}, 200


def certify_log_save(payload):
    """{id} — the page's CERTIFY ALL log (every try, value and reset), saved in the
    certificate book; sent again with its `id` as the run goes, and once more at the end."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    entries = payload.get('entries')
    if not isinstance(entries, list):
        return {'error': 'entries (a list) is needed'}, 400
    run = {'serial': fields.get('serial'), 'model': fields.get('model') or model,
           'resource': fields.get('resource') or resource, 'protocol': protocol,
           'label': str(payload.get('label') or '')[:80], 'summary': str(payload.get('summary') or '')[:2000],
           'started': payload.get('started'), 'finished': payload.get('finished'), 'entries': entries[:20000]}
    try:
        import gui_certificate
        rid = payload.get('id')
        rid = gui_certificate.book().save_run(run, int(rid) if str(rid or '').isdigit() else None)
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    return {'id': rid}, 200


def certify_logs(protocol, resource, model='', run_id=''):
    """One log (`id`), or this unit's list of them, newest first."""
    try:
        import gui_certificate
        book = gui_certificate.book()
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    if str(run_id).isdigit():
        run = book.run_log(int(run_id))
        return (run, 200) if run else ({'error': f'no log {run_id}'}, 404)
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'error': fields}, 404
    return {'serial': fields.get('serial'),
            'runs': book.shmoo_runs(fields.get('serial'), model=fields.get('model') or model or None,
                                    resource=fields.get('resource') or resource)}, 200


def recover(payload):
    """{ok, why, steps} — one round of putting a stuck unit back (gui_certificate.recover):
    *CLS, *RST, *OPC?, *CLS, then *IDN? until it answers as itself. The page's CERTIFY ALL
    asks it between tries — RESET AS NEEDED — and asks again, waiting longer, until ok."""
    protocol = str(payload.get('protocol') or '').strip()
    resource = str(payload.get('resource') or '').strip()
    model = str(payload.get('model') or '').strip()
    try:
        import gui_certificate
    except Exception as err:                         # noqa: BLE001
        return {'error': f'GUI certificates are not available: {err}'}, 501
    _devices.pop((protocol, resource, model), None)  # found afresh: it may have reconnected
    prefix, fields = find(protocol, resource, model)
    if prefix is None:
        return {'ok': False, 'error': fields}, 404
    device = {**fields, 'resource': fields.get('resource') or resource, 'model': fields.get('model') or model}
    try:
        link = gui_certificate.BusLink(prefix + '/Write').open()
    except Exception as err:                         # noqa: BLE001
        return {'ok': False, 'error': f'broker: {err}'}, 502
    try:
        out = gui_certificate.recover(link, device, reply_s=_tunable('certify_reply_s'),
                                      try_s=_tunable('certify_try_s'), gentle=bool(payload.get('gentle')))
    except Exception as err:                         # noqa: BLE001
        return {'ok': False, 'error': f'aborted: {type(err).__name__}: {err}'}, 500
    finally:
        link.close()
    return out, 200
