# Delivery — WEB.OsApi

How it is built, tested and shipped, and where it lands.

← [Wiki home](../README.md)

## Where it runs

| Where | How |
|---|---|
| **a bench, in Docker** — container `Portal-OsApi`, image `portal-os-api:local` | `Docker/docker-compose.yml` (project `apk-audio`), normally `include:`d by `PODS/POD.databus/DATABUS.Broker.MQTT/Docker/docker-compose.portal-broker.yml`; `docker-compose.host.yml` re-points the broker at `host.docker.internal`. Rebuild with `PODS/POD.manager/MANAGER.Docktor/K8/up-stack.sh WEB.OsApi` |
| **bare metal** | `python3 SRC/server.py` by hand from a checkout; host threads on unless `--no-sweep` / `--no-chime` / `APKOS_NO_*` |
| **https://apk.audio/** | not as a server — there is no `/api` on the static host (`/api/os/displays` → 404). Its output ships instead: `build_os_manifests.py` runs `server.py --snapshot` before every deploy, and the OS reads those `OS/system/*.json` snapshots when no API answers |

## What the image bakes

`Docker/Dockerfile` (FROM `python:3.12-slim`, `pip install "paho-mqtt>=2,<3"`, context = monorepo
root): `SRC/` → `/srv/os-api`, and three trees from other repos —
`PODS/POD.THIN/OS` → `/srv/portal/OS`, `WEB.Frontend-Assets/SRC/FrontEnd` → `/srv/portal/FrontEnd`,
`PODS/POD.THICK/INSTRUMENTS` → `/srv/portal/Instruments`. So an edit to **this repo, the OS, the
widget engine or INSTRUMENTS** reaches a bench only after `up-stack.sh WEB.OsApi`. Runs as
`apkos` (uid 10001); volumes `apkaudio_os-artifacts` (`/data/artifacts`) and `apkaudio_os-gantt`
(`/data/gantt`). No published port.

## Tests and checks (by hand)

| Command | Checked 2026-10-30 |
|---|---|
| `python3 SRC/device_panels_test.py` | OK (unittest) |
| `python3 SRC/server.py --help` | the cheap import check; prints usage |
| `python3 -m py_compile SRC/*.py` | compiles |
| monorepo smoke | [SMOKE.md](../%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md) |

## Source

https://github.com/LikeDotAudio/APK.audio.Docker.APK.web.OsApi — a submodule at
`PODS/POD.THIN/WEB.OsApi`, pushed by the monorepo's `.apk.scripts/deploy_all.py`.

## Not automated

No CI in this repo (no `.github/`) and no test beyond `device_panels_test.py`; nothing rebuilds
`Portal-OsApi` on a push; bare-metal runs are started by hand; the snapshot step runs only inside
a deploy or by hand.
