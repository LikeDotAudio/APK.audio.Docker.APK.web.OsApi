# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🔗 One discovered instrument, three links: its spec, its status, its GUI.

The spec is the model's (`/api/instrument/api?model=&family=`). Status and GUI
are the ONE box in the rack, named the way its container is labelled:

    GET  /api/instrument/status?protocol=visa&resource=ASRL/dev/ttyUSB0::INSTR
    GET  /api/instrument/gui?protocol=…&resource=…&model=…&family=…
    GET  /api/instrument/panel?model=33210A -> the panels presented for that model
    POST /api/instrument/send   {protocol, resource, command}
    POST /api/instrument/certify {protocol, resource, model, family, verb, command}
                                -> one try of the GUI certificate's test of that command
    GET  /api/instrument/certify?protocol=…&resource=…&model=…
                                -> the unit's record: every command's latest verdict and counts,
                                   its last answer and the MIN … MAX it was found to take
    POST /api/instrument/certify/log {protocol, resource, model, id?, entries, summary…}
    GET  /api/instrument/certify/log?protocol=…&resource=…&model=…[&id=]
                                -> CERTIFY ALL's shmoo logs: the list, or one run whole
    POST /api/instrument/recover {protocol, resource, model}
    POST /api/instrument/certify/clear {protocol, resource, model} -> {cleared: n}
                                -> one round of *CLS, *RST, *OPC?, *CLS and an in-step *IDN?

GENERIC ON PURPOSE. Nothing here knows a model. The box is found by the one
retained document under `APK.audio/System/Protocols/<protocol>/Device/#` that
carries this resource, its `Write`/`Read` topics hang off that same prefix, and
the GUI is a bare page drawn from the model's api.json — no panel template, no
styling, and no edit to any GUI definition.

NOT FOUND IS AN ANSWER. A box whose retained document is absent is reported as
`found: false` with the reason, never as a guessed prefix.
"""

# ONE PACKAGE, THE OLD NAMES. This was one instrument_page.py (ROAD-3754); every name it had is
# re-exported here, so `import instrument_page` and `from instrument_page import …` read as before.
# A test that swaps a module global swaps it in the submodule that reads it.
from .settings import (
    BROKER_ACK_S, BROKER_HOST, BROKER_PORT, PANELS_ROOT, PROTOCOLS_ROOT, RETAINED_WAIT_S, _CONFIG,
    _tunable)
from .lookup import (
    FOUND_TTL_S, _client, _collect, _find_recent, _found, _ticket, find, own_lan_host, panels,
    presented_part, same_resource, status)
from .certify import _devices, certified, certify, certify_log_save, certify_logs, clear_failures, recover
from .sending import READ_GRACE_S, SAFETY_S, _SEND_IDS, _speaks_reply, send
from .page import PAGE, gui_html
