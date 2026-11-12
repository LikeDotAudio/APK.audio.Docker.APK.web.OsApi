# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""The server's clock, its provenance (git HEAD), and `/api/time`'s answer.

Cut out of server.py (2026-10-30 audit, IMPROVEMENTS #4) without changing a
route or a byte of behaviour; server.py re-exports what other scripts read.
"""

import os
import time
import urllib.request

from osapi.context import REPO_ROOT
import report  # noqa: E402 — say it on the bus too (ROAD-3695)


# ---------------------------------------------------------------- the clock
#
# What the time is according to this machine, at the finest resolution Python
# will give up.
#
# A browser cannot ask NRC directly -- the official time servers speak NTP and a
# page cannot open a UDP socket. So NRC disciplines this machine (chrony, ntpd,
# or a PHC locked to a grandmaster) and this machine answers the browser, which
# makes the server the shell's clock of record.
#
# Three timestamps rather than one, because a single number cannot be corrected
# for the trip it took to arrive. The browser notes when it asked and when the
# answer landed; `received` and `replied` are those same two moments measured
# here. The four together give the offset and the round-trip delay the way NTP
# has since 1985. `replied` is taken as late as it can be -- after the status is
# read, immediately before the dictionary is returned -- so the cost of reading
# the status falls inside the measured window rather than hiding in it.
#
# `sync` comes off the bus: PLUGIN.MACHINE runs on every node role and restates,
# retained, a `clock` block in its `detail` -- the kernel's own adjtimex answer
# (which is the host's even from inside a container), the running NTP/PTP
# daemon and the time zone. This process reads its OWN kernel's boot_id and
# takes the block with the same one: one kernel is one clock, so the match is
# exact in a bridge-networked container that cannot know the host's name. No
# fresh block (no PLUGIN.MACHINE, no broker, or older than CLOCK_FRESH_S) is
# unknown -- reporting an unknown discipline as "synchronised" would defeat the
# panel that reads this, whose job is to say how far the number can be trusted.
#
# No subprocess, no timedatectl: this is answered inside the window the browser
# is measuring its round-trip delay with, and a dictionary lookup costs nothing
# that window would mistake for network delay.
try:
    import bus_readings
except Exception as _readings_error:              # noqa: BLE001 — reported, never fatal
    bus_readings = None
    report.log('warn', f'⚠️  [CLOCK] bus readings not available: {_readings_error}')


def kernel_boot_id():
    """This kernel's boot id — the same in every container on it."""
    try:
        with open('/proc/sys/kernel/random/boot_id', 'r', encoding='ascii') as handle:
            return handle.read().strip() or None
    except OSError:
        return None


BOOT_ID = kernel_boot_id()


def clock_discipline():
    """Whether this machine's own clock is being steered, and by what —
    as PLUGIN.MACHINE said it on the bus for this kernel."""
    report = {'synchronised': None, 'source': None, 'ntp_service': None,
              'said_by': None, 'age_s': None}
    if bus_readings is None:
        return report
    clock, host, age = bus_readings.READINGS.machine_clock(BOOT_ID)
    if clock is None:
        return report
    report.update(
        synchronised=clock.get('synchronised'),
        source=clock.get('timezone'),
        ntp_service=clock.get('ntp_service'),
        disciplined_by=clock.get('disciplined_by'),
        maxerror_us=(clock.get('kernel') or {}).get('maxerror_us'),
        said_by=f'PLUGIN.MACHINE {host}',
        age_s=round(age, 1),
    )
    return report


# -- What this process is, and what it was started from ---------------------
#
# Python does not reload a module because git moved, so what a server answers is
# fixed at the moment it started. This checkout is shared by many sessions, which
# makes "just restart it" something no single session may do unilaterally, and a
# stale server is otherwise indistinguishable from a current one from the
# outside. These values make that staleness visible instead.
#
# Captured at import, which is process start. STARTED_HEAD is deliberately
# frozen: comparing it against the working tree's HEAD later is the whole
# measurement, and re-reading it per request would make every server report
# itself eternally current (PLAN-156.01).
SERVER_STARTED_NS = time.time_ns()


def git_head(repo_root):
    """The commit a checkout is on, read out of `.git` rather than shelled out.

    No subprocess: this is answered inside `/api/time`, which is the route the
    browser measures its own round-trip delay with. A subprocess there (the
    `timedatectl` clock_discipline used to run, before it read PLUGIN.MACHINE
    off the bus) does not merely cost time but LIES about the network by the
    amount it took -- and `git rev-parse` is the
    same shape of mistake. Reading two small files is not.

    Returns the 40-character sha, or None when this is not a checkout at all
    (a deployed copy, a tarball) -- which is a legitimate answer and not an
    error, so the caller reports 'unknown' rather than treating it as stale.
    """
    git_dir = os.path.join(repo_root, '.git')
    try:
        # A worktree or submodule has `.git` as a FILE naming the real dir.
        if os.path.isfile(git_dir):
            with open(git_dir, 'r', encoding='utf-8') as handle:
                pointer = handle.read().strip()
            if not pointer.startswith('gitdir:'):
                return None
            git_dir = os.path.abspath(
                os.path.join(repo_root, pointer.split(':', 1)[1].strip()))

        with open(os.path.join(git_dir, 'HEAD'), 'r', encoding='utf-8') as handle:
            head = handle.read().strip()

        # Detached HEAD is the sha itself.
        if not head.startswith('ref:'):
            return head or None

        ref = head.split(':', 1)[1].strip()
        loose = os.path.join(git_dir, *ref.split('/'))
        if os.path.exists(loose):
            with open(loose, 'r', encoding='utf-8') as handle:
                return handle.read().strip() or None

        # A ref that has been packed has no loose file. This is the ordinary
        # state of a freshly cloned checkout, not an edge case.
        packed = os.path.join(git_dir, 'packed-refs')
        if os.path.exists(packed):
            with open(packed, 'r', encoding='utf-8') as handle:
                for line in handle:
                    if line.startswith('#') or not line.strip():
                        continue
                    sha, _, name = line.strip().partition(' ')
                    if name == ref:
                        return sha
    except (OSError, ValueError, IndexError):
        return None
    return None


STARTED_HEAD = git_head(REPO_ROOT)

# The tree's HEAD moves while this process runs, so it is re-read -- but cached,
# for the same reason clock_discipline is: this is answered inside the window the
# browser is timing.
HEAD_TTL = 5.0
_HEAD_NOW = {'at': 0.0, 'sha': None}


def current_head():
    now = time.monotonic()
    if now - _HEAD_NOW['at'] < HEAD_TTL:
        return _HEAD_NOW['sha']
    sha = git_head(REPO_ROOT)
    _HEAD_NOW.update(at=now, sha=sha)
    return sha


def server_provenance():
    """Who this process is: when it started, and what it was started from.

    `stale` is None rather than False when either sha is unknown. A deployed
    copy with no `.git` cannot prove it is current, and saying False there
    would be a claim this function has no evidence for -- which is the exact
    class of failure it exists to end.
    """
    started = STARTED_HEAD
    now = current_head()
    stale = None if (started is None or now is None) else (started != now)
    return {
        'started_ms': SERVER_STARTED_NS / 1e6,
        'started_ns': SERVER_STARTED_NS,
        'uptime_s': (time.time_ns() - SERVER_STARTED_NS) / 1e9,
        'pid': os.getpid(),
        'started_head': started,
        'head': now,
        'stale': stale,
    }


def server_time():
    received = time.time_ns()
    discipline = clock_discipline()

    return {
        # The reply's contract edition. TIME.SynchNTP-NRCtimeSignal's client
        # (src/timeApi.ts) reads an absent `v` as 1 and refuses any other value
        # by name; its api-time.test.js imports this function to pin it.
        'v': 1,
        # Milliseconds, because that is what Date takes, and nanoseconds beside
        # it, because a PHC-disciplined host can honestly offer better and
        # rounding it away here would throw that away for everyone downstream.
        'received_ms': received / 1e6,
        'received_ns': received,
        'replied_ms': time.time_ns() / 1e6,
        'resolution_ns': time.get_clock_info('time').resolution * 1e9,
        'sync': discipline,
        # Rides the route every shell already calls on load, rather than a new
        # one nothing would ask for. See SERVER_STARTED_NS above.
        'server': server_provenance(),
    }


# `app` IS RELATIVE TO THE PORTAL, NOT TO THE REPOSITORY ROOT -- the two roots
# above, and the one place below that block that did not follow it.
#
# This built `/repo/<app>`, and `/repo/` is REPO_ROOT, the checkout.
# `APK:Softapps` sits under PORTAL_ROOT. So all thirteen `web` displays served a
# `url` that answered 404 while the page itself answered 200 one prefix away.
# Nothing broke on screen, because the shell stopped reading the field and
# builds its own `../<app>` (Apps/Web/mount-web-app) -- which is precisely why
# it survived the reorg unseen, and why it cost a later window census an hour
# reporting thirteen present applications as missing from the repository.
#
# The URL is the one the request end already resolves: `/APK:Softapps/...` at
# the web root, which REPO_URL_PREFIXES answers PORTAL FIRST and the repository
# second. Building the same form here means one rule decides, at both ends.
#
# An `app` may name a view inside the application, not just the file:
#
#     "app": "APK:Softapps/SCAN/Web_Front/dist/index.html?solo=1#/cloud"
#
# Everything from the first `?` or `#` is the application's own address for one
# of its screens, so it is left alone; quoting it would turn `#` into %23 and
# ask for a file whose name contains a hash. Only the path is quoted.
def app_url(app):
    if not app:
        return ''
    cut = min([i for i in (app.find('?'), app.find('#')) if i != -1] or [len(app)])
    return '/' + urllib.parse.quote(app[:cut], safe='/') + app[cut:]
