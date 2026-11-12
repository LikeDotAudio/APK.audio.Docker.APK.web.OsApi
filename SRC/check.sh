#!/usr/bin/env bash
# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
# WEB.OsApi's one local check: every module compiles, every test passes.
# No broker, no container, no network — run it before a push (there is no CI
# here on purpose; see Documentation/🌍Publishing/DELIVERY.md).
#     SRC/check.sh          (from this repo's root, or anywhere; it lives in SRC/
#                           because a stack root keeps no loose files — naming.sh)
set -euo pipefail
cd "$(dirname "$0")"
python3 -m py_compile *.py osapi/*.py gui_certificate/*.py instrument_page/*.py
python3 -m pytest -q -p no:cacheprovider . "$@"
