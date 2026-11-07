# APK.audio — os-api image: SRC/server.py, the OS shell's API, on a bridge.
#   docker compose -f 'PODS/POD.THIN/WEB.OsApi/Docker/docker-compose.yml' build
# Until this file, NOTHING started server.py: every compose and image skipped it
# and it ran by hand on :8080, so the OS's half of the API existed only on the
# machine somebody had typed `python3 server.py` into. PLAN-3314.01.
# ⚠️ The build context is the REPO ROOT (`context: ../../../..`), so every COPY
#    below is repo-root-relative and <repo>/.dockerignore is the ignore list that
#    applies — the one file both compose's BuildKit and a plain `docker build`
#    (the legacy builder, no buildx here) read.
#
# WHAT IS NOT IN HERE, ON PURPOSE. The host tasks server.py runs as threads —
# the discovery sweep's checkout builders, the human-confirmed netgear-cli set
# write — and the hour chime are switched off by the APKOS_NO_* variables
# below. On a bridge with no capabilities they would not fail, they would
# answer about the wrong machine. They stay host-side by design; everything
# else (ping, switch reads, the clock's discipline) is read off the bus.

FROM python:3.12-slim

# paho is the one import outside the standard library: the poke, the device
# groups and the capture stream publish through it. Everything else server.py
# imports is stdlib, and each optional module is already non-fatal.
RUN pip install --no-cache-dir "paho-mqtt>=2,<3"

# TWO REPOSITORIES, TWO FOLDERS. The Python is this stack's SRC/; the trees it
# serves are PODS/POD.THIN/OS, WEB.Frontend-Assets's SRC/FrontEnd and
# PODS/POD.THICK/INSTRUMENTS. All three are baked BY DESIGN — server.py walks
# them (the OS's every module and display, the engine's script list and frame
# host, the instrument library's every api.json); see ARCHITECTURE.md
# "Kept by design". PORTAL_ROOT is the
# folder holding APK:OS, and os_roots.py resolves it — APKOS_PORTAL_ROOT below
# names it outright, so the code sits at a colon-free path of its own and no
# `..` count has to match a checkout. server.py resolves APK:FrontEnd
# (ENGINE_ROOT) and APK:Softapps under PORTAL_ROOT exactly as in a checkout.
WORKDIR /srv/portal

# THE WHOLE OS TREE, AND THAT IS WHAT server.py READS (PLAN-3421.01 measured it
# before cutting). It is not a few named files: os_modules() and
# sound_modules() walk every folder and list every .js and .css by name — the
# shell loads exactly that list — list_displays() and walk_tree() open every
# display.json and every frame .json, the /api/fs listing reports every entry
# with its size, and the fixed reads (system/*.json, the frame-host template,
# Missions/Re-Cycle/cycles.json) sit beside them. It also WRITES here
# (system/, Artifacts/), so the copy has to be a writable tree of its own and
# cannot be web-static's over HTTP. What this image does not do is SERVE it:
# the browser gets the OS from web-static, and Storage-Portal proxies there too,
# so web-static is the one served copy (PLAN-3421.01).
COPY ["PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd", "/srv/portal/FrontEnd"]
COPY ["PODS/POD.THIN/OS",                                   "/srv/portal/OS"]
COPY ["PODS/POD.THICK/INSTRUMENTS",                         "/srv/portal/Instruments"]
# DATA.NTP's clock declaration, at its CHECKOUT path under the portal: the OS
# NTP tab (OS/Clock/ntp/mount-ntp-clock.js) asks /api/os/file for
# PODS/POD.THICK/DATA/DATA.NTP/SRC/CLOCK.NTP.json, root=repo, and in an image
# the repo root is the portal (os_roots.REPOSITORY_ROOT). One file, one path,
# checkout and image alike (SDK audit DA-04).
COPY ["PODS/POD.THICK/DATA/DATA.NTP/SRC/CLOCK.NTP.json",     "/srv/portal/PODS/POD.THICK/DATA/DATA.NTP/SRC/CLOCK.NTP.json"]
# DATA.PI's manifest tree, the same way: the OS Pi Node window
# (OS/Pi Node/pi-node/read-pi-node.js) walks PODS/POD.THICK/DATA/DATA.PI/SRC
# over /api/os/fs and /api/os/file, root=repo (DA-04).
COPY ["PODS/POD.THICK/DATA/DATA.PI/SRC",                    "/srv/portal/PODS/POD.THICK/DATA/DATA.PI/SRC"]
COPY ["PODS/POD.THIN/WEB.OsApi/SRC",                       "/srv/os-api"]
# The contracts package (machine command, topic families, segments, broker
# auth), INSTALLED as the `apkaudio_contracts` package rather than dropped
# beside server.py, so every topic and rule is the agents' own and pip knows
# which edition it is. PINNED: config.ini's `[contracts] version` is the edition
# this code was written against, and the build stops here when the root
# checkout holds another — a contracts bump reaches this image only when
# somebody bumps the pin on purpose (2026-10-30 audit, IMPROVEMENTS #5).
COPY ["contracts/python",                                   "/tmp/apkaudio-contracts"]
RUN want="$(python3 -c "import configparser; p = configparser.ConfigParser(); p.read('/srv/os-api/config.ini'); print(p.get('contracts', 'version'))")" \
    && pip install --no-cache-dir "/tmp/apkaudio-contracts" \
    && rm -rf /tmp/apkaudio-contracts \
    && python3 -c "import sys, apkaudio_contracts as c; want = sys.argv[1]; \
assert c.CONTRACT_VERSION == want, f'apkaudio_contracts {c.CONTRACT_VERSION} is not the pinned {want} (SRC/config.ini [contracts])'; \
print('apkaudio_contracts', c.CONTRACT_VERSION, '(pinned)')" "$want"

# THE TWO STORES server.py WRITES, on colon-free mount points. A volume TARGET
# may not contain a colon — compose re-serialises the mount into
# source:target:mode and the daemon refuses it (see APK:BareMetal's compose) —
# and server.py's paths are fixed under OS and Softapps. So the volumes
# mount at /data/* and the repository paths are symlinks to them; safe_join
# compares abspath, not realpath, so a write through the link stays "inside".
# Built here, with the tracked contents moved in first, because a named volume
# mounted over a non-empty image folder copies that folder in on first use: the
# Artifacts display's own display.json has to survive the move or the display
# drops out of the registry. The GANTT store starts empty — TIME.gantt's own
# files are web-static's to serve.
RUN useradd --system --uid 10001 --home-dir /srv/portal apkos \
    && ln -s /srv/portal/OS /srv/portal/APK:OS \
    && ln -s /srv/portal/FrontEnd /srv/portal/APK:FrontEnd \
    && mkdir -p /data/gantt /data/captures /data/decorations "/srv/portal/Softapps/TIME" \
    && ln -s /srv/portal/Softapps /srv/portal/APK:Softapps \
    && mv "/srv/portal/OS/Artifacts" /data/artifacts \
    && ln -s /data/artifacts "/srv/portal/OS/Artifacts" \
    && ln -s /data/gantt "/srv/portal/Softapps/TIME/TIME.gantt" \
    && chown -R apkos /data "/srv/portal/OS/system" "/srv/portal/Instruments"

USER apkos

# The documents ledger and the Big Picture sheet are RECORDS, so they live on
# the os-artifacts volume beside the artifacts they index: under OS/system they
# sat in this image's layer and every rebuild erased what had been filed
# (ROAD-3511). Dotted, so the Artifacts display does not draw them as frames.
# big-picture.json is big-picture@1's JSON, only read (until 2027-01-01); the record is the .ifc.
ENV APKOS_LEDGER_FILE=/data/artifacts/.records/documents.ledger.json \
    APKOS_BIG_PICTURE_FILE=/data/artifacts/.records/big-picture.json \
    APKOS_BIG_PICTURE_IFC_FILE=/data/artifacts/.records/big-picture.ifc

ENV APKOS_PORTAL_ROOT=/srv/portal \
    APKOS_KOMAND_LIBRARY=/srv/portal/Instruments \
    APKOS_NO_SWEEP=1 \
    APKOS_NO_NETGEAR=1 \
    APKOS_NO_CHIME=1 \
    APKOS_BROKER_HOST=broker \
    APKOS_BROKER_PORT=1883 \
    PYTHONUNBUFFERED=1

EXPOSE 8080

# 0.0.0.0 INSIDE the container only: no port is published, the gateway is the
# one way in, and it puts credentials in front of every POST/PUT. Plain http on
# the bridge; TLS is the gateway's. Do not copy these flags to a bare-metal run.
CMD ["python3", "/srv/os-api/server.py", "--host", "0.0.0.0", "--port", "8080", "--no-tls", "--no-browser"]
