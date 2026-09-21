# APK:web:OsApi

`SRC/server.py` as a container: `Portal-OsApi`, image `portal-os-api:local`, python slim on the bridge.
It answers the OS shell's API under `/api/os/*` (and, for older callers, the unprefixed `/api/*`) behind
[APK:web:Traffic-Router](../APK:web:Traffic-Router/).

| | |
|---|---|
| **Recipe** | `Docker/Dockerfile`, `Docker/docker-compose.yml`, `Docker/docker-compose.host.yml` |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.audio.Docker.APK.web.OsApi.git) — `server.py` and its helpers; `os_roots.py` finds the trees. The trees it serves, `APK:OS` and `APK:FrontEnd`, are `APK:web:Frontend-Assets/SRC/` (not copied here: web-static serves the same trees) |
| **Build context** | repo root — trimmed by `<repo>/.dockerignore`, the one ignore file both compose's BuildKit and a plain `docker build` read |
| **Publishes** | no ports; the gateway is the only way in |
| **In the image** | code at `/srv/os-api`, trees at `/srv/portal/{APK:OS,APK:FrontEnd}`, `APKOS_PORTAL_ROOT=/srv/portal` |
| **Volumes** | `apkaudio_os-artifacts` (`APK:OS/Artifacts`), `apkaudio_os-gantt` (`APK:Softapps/TIME/GANTT`) |

**Host tasks are off.** `APKOS_NO_SWEEP`, `APKOS_NO_NETGEAR`, `APKOS_NO_TIMEDATECTL` and `APKOS_NO_CHIME` are
set to `1`. On a bridge those threads would report on the wrong machine. They move to the host under
PLAN-3316.01.

Not in the image: `APK:Softapps`. Routes that walk it, such as the app catalogue, answer with the OS's own
displays only. PLAN-3314.01.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*
