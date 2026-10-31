# WEB.OsApi

`SRC/server.py` as a container: `Portal-OsApi`, image `portal-os-api:local`, python 3.12 slim on the bridge.
It answers the OS shell's API under `/api/os/*` (and, for older callers, the unprefixed `/api/*`) behind
[WEB.Traffic-Router](../WEB.Traffic-Router/). Every display folder under `PODS/POD.THIN/OS` is a display, and the
shell builds its desktop, start menu and windows from what this server says those folders are.

| | |
|---|---|
| **Recipe** | `Docker/Dockerfile`, `Docker/docker-compose.yml`, `Docker/docker-compose.host.yml` |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.audio.Docker.APK.web.OsApi.git) — `server.py` and its helpers; `os_roots.py` finds the trees |
| **Trees it serves** | not in this repository: `PODS/POD.THIN/OS` (the shell), `PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd` (the widget engine) and `PODS/POD.THICK/INSTRUMENTS` (the komand library). The image **copies** all three, so an edit to any of them needs `PODS/POD.manager/MANAGER.Docktor/K8/up-stack.sh WEB.OsApi` to reach the container. It reads the OS tree whole (every `.js`/`.css` name, every `display.json` and frame `.json`, entry sizes for `/api/fs`) and writes `system/` and `Artifacts/`, so the copy stays whole; it is never served from here — web-static is the one served copy (PLAN-3421.01) |
| **Build context** | repo root (`../../../..`) — trimmed by `<repo>/.dockerignore`, the one ignore file both compose's BuildKit and a plain `docker build` read |
| **Publishes** | no ports; listens on 8080 inside the bridge and the gateway is the only way in |
| **In the image** | code at `/srv/os-api`; trees at `/srv/portal/{OS,FrontEnd,Instruments}` with `APK:OS`, `APK:FrontEnd`, `APK:Softapps` symlinks; `APKOS_PORTAL_ROOT=/srv/portal`, `APKOS_KOMAND_LIBRARY=/srv/portal/Instruments`; runs as user `apkos` (uid 10001) |
| **Volumes** | `apkaudio_os-artifacts` at `/data/artifacts` (linked from `OS/Artifacts`), `apkaudio_os-gantt` at `/data/gantt` (linked from `Softapps/TIME/TIME.gantt`) |
| **Bus** | `APKOS_BROKER_HOST=broker`, `APKOS_BROKER_PORT=1883` (paho-mqtt 2.x, the one non-stdlib dependency); the host overlay re-points it at `host.docker.internal` |

**Host tasks are off in the container.** `APKOS_NO_SWEEP`, `APKOS_NO_NETGEAR` and `APKOS_NO_CHIME` are `1`. On a
bridge those threads would not fail — they would answer about the wrong machine. They stay host-side **by design**
(owner, 2026-10-30): the netgear `set` write and its `ip -j addr` preflight are human-confirmed and logged in the shell
(the plugin API stays read-only), and the sweep's checkout builders run where a checkout is. Everything else is read
off the bus by `bus_readings.py`: PLUGIN.PING, PLUGIN.NETGEAR, and PLUGIN.MACHINE's `detail.clock` — `/api/time`'s
`sync` block is the clock PLUGIN.MACHINE says for this process's own kernel (matched by `boot_id`), so there is no
`timedatectl` and no `APKOS_NO_TIMEDATECTL` any more. No fresh word → `sync` is unknown (`null`), never "synchronised".

**Not in the image: the Softapps tree.** Only an empty `Softapps/TIME/TIME.gantt` (the GANTT volume) is there, so
`/api/apps` lists what it finds under the image's repo root, not the checkout's softapps. PLAN-3314.01.

## Run it

```bash
# normally, with the portal broker, which include:s this stack
docker compose -f PODS/POD.databus/DATABUS.Broker.MQTT/Docker/docker-compose.portal-broker.yml up -d
# this stack alone
docker compose -f PODS/POD.THIN/WEB.OsApi/Docker/docker-compose.yml up -d --build
# by hand, from a checkout (loopback, https when a certificate is found)
python3 PODS/POD.THIN/WEB.OsApi/SRC/server.py --help
```

`server.py` options: `--port/-p` (default 8080), `--host` (default `127.0.0.1`, because the builder runs build
commands), `--cert`/`--key`/`--no-tls`, `--no-browser`, `--snapshot` (write the static snapshots under
`OS/system/` and exit), `--no-sweep`, `--no-chime`.

## Routes

Every `/api/x` also answers as `/api/os/x`; `/api/os/modules` and `/api/os/sound-modules` exist only under that
spelling. The header docstring of `SRC/server.py` lists most routes with one line each; these are the ones it does
not list:

| Route | What |
|---|---|
| `GET /api/time` | the server's clock, and its NTP sync as PLUGIN.MACHINE says it on the bus for this kernel |
| `GET /api/health` | who is answering on this port and out of which checkout — the bind guard in `main()` asks it |
| `GET /api/config?proto=X` | one protocol crate's `config.ini`, as `{section: {key: value}}` |
| `GET /api/netbox`, `/api/netbox/config` | NetBox URL and read token for the browser (`NETBOX_URL`, `NETBOX_API_TOKEN`); never a write token |
| `GET`/`POST /api/big-picture` | stage 06a's sheet and its digest; a save must quote the digest back |
| `GET /api/builder/jobs` | every build job |
| `POST /api/name-devices` | label a frame tree built from bus panels with the same device names a walked tree gets |
| `POST /api/device/command` | one control value onto a device's own topic — only a topic a generated console already declares |
| `GET /api/device/…`, `/api/instruments/…` | aliases of `/api/instrument/…` |
| `PUT /APK:Softapps/TIME/TIME.gantt/<project>.json` | the GANTT editor's save (also the `/Softapps/` spelling) — staged to a `.partial` file and renamed |
| `DELETE /api/netgear/switches/<id>` | remove one switch from the Network display's inventory; every other DELETE is 404 |

## Helpers in `SRC/`

| File | Owns |
|---|---|
| `os_roots.py` | where the code, the portal trees and the repository are (`APKOS_PORTAL_ROOT`, `APKOS_REPO_ROOT`, `APKOS_KOMAND_LIBRARY`) |
| `device_names.py` | a device folder's name → maker, kind, address, glyph, over the walked frame tree |
| `device_panels.py` | device consoles mirrored off the bus from `APK.audio/System/Gui/Panels/<key>` (retained) |
| `instrument_page.py` | one discovered instrument's status, bare GUI page and `send`; tunables in `config.ini` |
| `discovery_sweep.py` | the discovery sweep thread: capture points derived and checked, over and over (`APKOS_SWEEP_*`) |
| `bus_readings.py` | PLUGIN.PING and PLUGIN.NETGEAR answers, held from the bus with their age |
| `network_candidates.py` | one guess per physical interface about what is on the far end; measures only — `discovery_sweep.py` publishes it on `APK.audio/System/BareMetal/NETWORK/{node}/announce` |
| `netgear_switches.py` | the Network display's switch inventory and the `netgear-cli` runs behind it |
| `device_groups.py` | one instrument's several consoles, and gangs driven together (`APK.audio/System/DeviceGroups/State`, `/Command`) |
| `hour_chime.py` | strikes the hour on every instrument that can beep (`APK.audio/System/HourChime/State`, `/Struck`) |

Other topics `server.py` publishes: `APK.audio/System/CapturePoints/Poke`, `APK.audio/System/Capture/Filed`,
`APK.audio/System/Writes`.

**Config.** `SRC/config.ini` holds the `[instrument]` tunables (`retained_wait_s`, `found_ttl_s`, `broker_ack_s`,
`safety_s`, `read_grace_s`, `status_refresh_s`); each can be overridden as `APKOS_INSTRUMENT_<KEY>`.

**Tests.** `python3 SRC/device_panels_test.py` (4 unittest cases, passing on 2026-10-30). Nothing else is tested here;
`python3 SRC/server.py --help` is the cheap import check.

## 🏛 Philosophy

- **Folders are the UI.** A display is a folder with a `display.json`; `list_displays()` walks the OS tree and the
  shell builds itself from the answer (`SRC/server.py`, header docstring and `list_displays`).
- **A manifest says what it needs; the shell judges it.** `requires` (`{"plugins", "services", "api"}`, the older
  list form read as `api`) and `pluginAlive` are carried normalised by both readers — `list_displays()` and
  `place_app()` — and never evaluated here; whether a plugin is alive is the shell's call off the bus
  (`OS/core/plugin-alive`). A Softapp folder may be only a pointer: `"route": "#/<display>"` is carried by
  `place_app()` and opened as that OS window (`SRC/server.py`, `normalize_requires`). Such a pointer is not
  written by hand any more: the OS display says `"launcher": "APK:Softapps/<group>/<folder>"` and
  `launcher_mirrors()` generates the tile from it (LOOSE-softapps-12-softapp-folders).
- **Refusal over fabrication.** `/api/documents` answers 503 rather than an empty 200 when the schema is missing;
  `/api/netbox/config` returns no token rather than a committed fallback; `bus_readings.py` says `alive: None`
  ("cannot tell") rather than `False` when PLUGIN.PING has said nothing — unreachable is dead, but silence from the
  plugin is not a verdict.
- **The bus before the host.** Host questions (is it there, what does the switch say) are read off plugins on the bus
  (`bus_readings.py`), and device consoles are mirrored from the retained panels the devices publish
  (`device_panels.py`) rather than built here.
- **Answer about the right machine, or not at all.** Host threads are switched off by environment in the container
  (`Docker/Dockerfile`, `APKOS_NO_*`) because a bridge would make them confidently wrong.
- **Auth is the gateway's.** `server.py` has no authentication; it binds loopback by default (`--host`), the
  container publishes no port, and Traffic-Router guards every write (`Docker/docker-compose.yml`).
- **Optional parts fail soft.** A helper that does not import (`netgear_switches`, `instrument_page`, …) turns its
  routes into a 501 with a message instead of taking the server down (`SRC/server.py`, `do_GET`).
- **Tunables in a file, not in source.** `SRC/config.ini` with environment overrides (`instrument_page.py`).
- **Writes land whole.** The GANTT save writes a `.partial` beside the target and renames it (`do_PUT`).

## 📚 Wiki

The depth lives in [Documentation/README.md](Documentation/README.md): principles, architecture and delivery.

## 🛣 Plans

None in this repository. Plans live in `Documentation/🛣Roadmap/roadmap.htm` at the APK.audio root.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*

<!-- wiki:smoke -->
**Smoke test** — ✅ PASS 2/2 since 2026-10-30 12:51 EDT — [results](Documentation/%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md)
<!-- /wiki:smoke -->
