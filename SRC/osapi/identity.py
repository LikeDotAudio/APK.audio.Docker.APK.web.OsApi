# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""What names one box: a serial, a MAC, or a fixed GPIB address — never a bare IP.

One copy of the rule for the device list (devices.py), the documents envelope
(documents.py) and the work orders (work_orders.py), ROAD-3511 / ROAD-3538.
"""

import re

#: A MAC as the bus writes one: six (or eight, EUI-64) hex pairs.
MAC_RE = re.compile(r'^([0-9a-f]{2}[:-]){5}([0-9a-f]{2}([:-][0-9a-f]{2}){2}|[0-9a-f]{2})$', re.I)


def visa_normal(resource):
    """A VISA resource without its board number and case, so TCPIP0:: meets TCPIP::."""
    return re.sub(r'^([A-Z]+)\d*::', r'\1::', str(resource or '').strip().upper())


def fixed_gpib(resource):
    """The resource, normalised, when it is a GPIB address — GPIBn::28::INSTR, or a
    gateway's TCPIP::host::gpib7,30,0::INSTR — else ''.

    A GPIB address is set on the box (switches or its front panel), so it names
    one box where the box answers no serial: the 661xx supplies answer 0, the
    3235 nothing. A bare TCPIP::host::INSTR is an IP and is never one."""
    text = visa_normal(resource)
    return text if re.match(r'^GPIB::\d+', text) or re.search(r'::GPIB\d+,\d+', text) else ''


def box_serial(value):
    """A serial that names one box: not empty, not all zeros."""
    text = str(value or '').strip()
    return '' if not text or re.fullmatch(r'0+', text) else text


def box_mac(value):
    text = str(value or '').strip()
    return text.lower().replace('-', ':') if text and MAC_RE.match(text) else ''
