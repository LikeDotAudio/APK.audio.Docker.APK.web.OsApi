# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""GUI certificates: what a certificate never sends (NEVER_RUN, its lookalike masks) and the
ALLOWLIST of the only actions it takes (RUN_ACTIONS). Moved here verbatim from gui_certificate.py."""

import re

from .settings import _setting


# NEVER SENT, set or action: anything that changes the unit beyond its measurement
# settings. A blocklist alone missed `:SYSTem:SECurity:IMMediate` (the 33220A's
# memory sanitize) on 2026-11-04 because it spelled SEC(U|URE)?: — so actions are
# an ALLOWLIST (RUN_ACTIONS) and this list guards the sets as well.
NEVER_RUN = re.compile(_setting('never_run',
    r'CAL|SEC|SANIT|ERAS|PURG|DEL|FORM|MMEM|NVOL|MEM(ory)?:STAT|\*SAV|\*RCL|DEB|PASS|LOCK|KLOC|RWL'
    r'|LAN|COMM|IPAD|DHCP|DNS|SMAS|HOST|TELN|MAC|SYST(em)?:(LOC|REM|PRES|DATE|TIME|BEEP:IMM|SHUT|UPD|FIRM)'
    r'|FACT|UPD|FIRM|BOOT|REB|SHUT|LIC'), re.I)


class _NeverRun:
    """NEVER_RUN asked of a command with its measurement lookalikes masked first.

    The guard reads substrings, which is what makes it safe (SEC catches every
    spelling of SECurity); it also caught CALCulate as CAL(ibration), a child
    :FORMat (CALCulate1:FORMat) as the data FORMat root, and DELay as DELete, so the
    4263A's parameter pair and every rig built on it were withheld for ever (owner,
    2026-11-12) — and the command NAME Secondary_Parameter read as SECurity, so its eight
    sets stayed withheld after that (bench 2026-11-12 05:44). Only `never_run_lookalikes` is masked; everything else is asked as is.
    """

    def __init__(self, guard, lookalikes):
        self.guard, self.lookalikes = guard, lookalikes

    def search(self, text):
        return self.guard.search(self.lookalikes.sub(' ', str(text)))


NEVER_RUN = _NeverRun(NEVER_RUN, re.compile(_setting('never_run_lookalikes',
    r'(?<![A-Za-z])CALC(ULATE)?\d*(?![A-Za-z])|(?<=[A-Za-z0-9]):FORM(AT)?(?![A-Za-z])|(?<![A-Za-z])DELAY(?![A-Za-z])'
    r'|(?<![A-Za-z])SECOND(ARY)?(?![A-Za-z])|<[^<>]*>'), re.I))
# The only actions a certificate takes: status, triggering, and *RST (every value is
# put back after it). Matched on the action's whole SCPI, case-insensitive.
RUN_ACTIONS = re.compile(_setting('run_actions',
    r'^\s*(\*(CLS|TRG|WAI|OPC|RST)|:?INIT(IATE)?(:IMM(EDIATE)?)?|:?TRIG(GER)?(:IMM(EDIATE)?)?|:?ABOR(T)?)\s*$'), re.I)
OUTPUT_STATE = re.compile(_setting('output_state', r'(^|:)(OUTP(UT)?|INP(UT)?)(:STAT(E)?)?$'), re.I)


# recover()'s two safe queries, beside the allowlist they extend (certify.recover, Run's actions)
RECOVER_SAFE = re.compile(r'^\s*\*(OPC|IDN)\?\s*$', re.I)
