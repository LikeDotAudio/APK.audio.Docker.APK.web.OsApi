# WEB.OsApi

`SRC/server.py` as a container: `Portal-OsApi`, image `portal-os-api:local`, python 3.12 slim on the bridge.
It answers the OS shell's API under `/api/os/*` (and, for older callers, the unprefixed `/api/*`) behind
[WEB.Traffic-Router](../WEB.Traffic-Router/). Every display folder under `PODS/POD.THIN/OS` is a display, and the
shell builds its desktop, start menu and windows from what this server says those folders are.

| | |
|---|---|
| **Recipe** | `Docker/Dockerfile`, `Docker/docker-compose.yml`, `Docker/docker-compose.host.yml` |
| **Source** | `SRC/` (this repository — https://github.com/LikeDotAudio/APK.audio.Docker.APK.web.OsApi.git) — `server.py` (the handler, search, snapshots, `main()`), `osapi/` (one module per sub-domain, routes in `osapi/routes_*.py`), `bus.py` (the one MQTT adapter), `os_topics.py` (every topic, from the contracts) and the helpers; `os_roots.py` finds the trees |
| **Trees it serves** | not in this repository: `PODS/POD.THIN/OS` (the shell), `PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd` (the widget engine) and `PODS/POD.THICK/INSTRUMENTS` (the komand library). The image **copies** all three, so an edit to any of them needs `PODS/POD.manager/MANAGER.Docktor/K8/up-stack.sh WEB.OsApi` to reach the container. It reads the OS tree whole (every `.js`/`.css` name, every `display.json` and frame `.json`, entry sizes for `/api/fs`) and writes `system/` and `Artifacts/`, so the copy stays whole; it is never served from here — web-static is the one served copy (PLAN-3421.01) |
| **Build context** | repo root (`../../../..`) — trimmed by `<repo>/.dockerignore`, the one ignore file both compose's BuildKit and a plain `docker build` read |
| **Publishes** | no ports; listens on 8080 inside the bridge and the gateway is the only way in |
| **In the image** | code at `/srv/os-api`; trees at `/srv/portal/{OS,FrontEnd,Instruments}` (and DATA.NTP's `CLOCK.NTP.json` and DATA.PI's `SRC/` at their checkout paths under `/srv/portal/PODS/POD.THICK/DATA/`) with `APK:OS`, `APK:FrontEnd`, `APK:Softapps` symlinks; `APKOS_PORTAL_ROOT=/srv/portal`, `APKOS_KOMAND_LIBRARY=/srv/portal/Instruments`; runs as user `apkos` (uid 10001) |
| **Volumes** | `apkaudio_os-artifacts` at `/data/artifacts` (linked from `OS/Artifacts`), `apkaudio_os-gantt` at `/data/gantt` (linked from `Softapps/TIME/TIME.gantt`), `apkaudio_os-captures` at `/data/captures`, `apkaudio_os-decorations` at `/data/decorations` |
| **Bus** | `APKOS_BROKER_HOST=broker`, `APKOS_BROKER_PORT=1883` (paho-mqtt 2.x, the one non-stdlib dependency, reached only through `SRC/bus.py`; credentials `APK_MQTT_USERNAME`/`_PASSWORD` by the contract's `broker_auth`); the host overlay re-points it at `host.docker.internal` |
| **Contracts** | root `contracts/python` **pip-installed** as the `apkaudio_contracts` package, **pinned**: `SRC/config.ini` `[contracts] version` (2.5.0) must equal its `CONTRACT_VERSION` or the image build stops |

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
# the OS's static snapshots (system/*.json, trees/), computed by this server.py
python3 PODS/POD.THIN/WEB.OsApi/SRC/build_os_manifests.py --check
```

`server.py` options: `--port/-p` (default 8080), `--host` (default `127.0.0.1`, because the builder runs build
commands), `--cert`/`--key`/`--no-tls`, `--no-browser`, `--snapshot` (write the static snapshots under
`OS/system/` and exit), `--no-sweep`, `--no-captures`, `--no-chime`.

## Routes

Every `/api/x` also answers as `/api/os/x`; `/api/os/modules` and `/api/os/sound-modules` exist only under that
spelling. The header docstring of `SRC/server.py` lists most routes with one line each; these are the ones it does
not list:

| Route | What |
|---|---|
| `GET /api/time` | the server's clock, and its NTP sync as PLUGIN.MACHINE says it on the bus for this kernel |
| `GET /api/health` | who is answering on this port and out of which checkout — the bind guard in `main()` asks it |
| `GET /api/config?proto=X` | one protocol crate's `config.ini`, as `{section: {key: value}}` |
| `GET /api/netbox`, `/api/netbox/config` | NetBox URL and read token for the browser (`NETBOX_URL`, `NETBOX_API_TOKEN`; either is `null` when unset — no default is restated here); never a write token |
| `GET`/`POST /api/v2/big-picture` | stage 06a's sheet filed as IFC (IFC4X3_ADD2 STEP text in `ifc`, stored byte for byte as `big-picture.ifc`) and its digest; a save must quote the digest back, is at most 4 MB, and is refused when its IFC group tree gives an occurrence two owners, a group two parents or a cycle — `cad.like.audio/big-picture@2` (the CAD's `contract/big-picture@2`) |
| `GET /api/v1/big-picture` | **read-only, removed on 2027-01-01** (`BIG_PICTURE_V1_REMOVAL`): big-picture@1's JSON sheet, projected from the IFC record (or the old JSON file before anything was filed as IFC), with `Deprecation` / `Sunset: Fri, 01 Jan 2027` / `Link: </api/v2/big-picture>`; `POST` answers 410; `/api/big-picture` is the legacy spelling of the same route |
| `GET /api/builder/jobs` | every build job |
| `GET /api/endpoints` | the bench's endpoint (port) list: a read-only relay of DockTor's `GET /api/endpoints/labels` at `APKOS_DOCKTOR_URL` (default `http://127.0.0.1:8765`; the container uses `http://host.docker.internal:8766`), 2 s timeout, 503 `{"error": "docktor unreachable"}` when it is down — no other DockTor path |
| `POST /api/name-devices` | label a frame tree built from bus panels with the same device names a walked tree gets |
| `POST /api/device/command` | one control value onto a device's own topic — only a topic a generated console already declares |
| `GET /api/device/<model>…`, `/api/device/api`, `/api/instruments…`, `/api/instrument` | **deprecated** aliases of `/api/instrument/…` — they answer with `Deprecation: true`, `Sunset: Fri, 30 Apr 2027` and a `Link` to the canonical spelling (see ARCHITECTURE.md "Route spellings") |
| `PUT /APK:Softapps/TIME/TIME.gantt/<project>.json` | the GANTT editor's save (also the `/Softapps/` spelling) — staged to a `.partial` file and renamed |
| `DELETE /api/netgear/switches/<id>` | remove one switch from the Network display's inventory; every other DELETE is 404 |

## Helpers in `SRC/`

| File | Owns |
|---|---|
| `os_roots.py` | where the code, the portal trees and the repository are (`APKOS_PORTAL_ROOT`, `APKOS_REPO_ROOT`, `APKOS_KOMAND_LIBRARY`), and an instrument family's folder by `INSTRUMENTS/families.json` |
| `bus.py` | the one MQTT adapter: broker address, credentials, paho 2.x/1.x client, one-shot `publish_one` / `publish_many` — no other module imports paho |
| `os_topics.py` | every topic this server reads or writes, built from `apkaudio_contracts` (`families`, `device_incoming`, `segments.sanitize_segment`) |
| `osapi/` | what `server.py` was: `context`, `displays`, `clock`, `shell_manifests`, `instruments`, `builder`, `bench`, `big_picture` (+ `big_picture_ifc`, `step` — the stdlib STEP reader, a copy of DATABASE.server.BIM's), `documents`, `fs`, `pipeline`, `apps`, `capture_points`, `announce`, `devices`, `protocols`, and the route tables `routing` + `routes_*` |
| `device_names.py` | a device folder's name → maker, kind, address, glyph, over the walked frame tree |
| `device_panels.py` | device consoles mirrored off the bus from `APK.audio/System/Gui/Panels/<key>` (retained) |
| `instrument_page.py` | one discovered instrument's status, bare GUI page and `send`; tunables in `config.ini` |
| `discovery_sweep.py` | the discovery sweep thread: capture points derived and checked, over and over (`APKOS_SWEEP_*`) |
| `bus_readings.py` | PLUGIN.PING and PLUGIN.NETGEAR answers, held from the bus with their age |
| `network_candidates.py` | one guess per physical interface about what is on the far end; measures only — `discovery_sweep.py` publishes it on `APK.audio/System/BareMetal/NETWORK/{node}/announce` |
| `netgear_switches.py` | the Network display's switch inventory (`GET /api/netgear/switches` → `{switches, vendors}`, rows keyed by serial / MAC with `id` as the legacy alias; the push log in `$APKAUDIO_LOG_DIR`, not the switch app's tree) and the `netgear-cli` runs behind it — an installed binary (`APKOS_NETGEAR_CLI` / `[netgear] cli`, `PATH`, `$CARGO_HOME/bin`), never PLUGIN.NETGEAR's cargo target |
| `device_groups.py` | one instrument's several consoles, and gangs driven together (`APK.audio/System/DeviceGroups/State`, `/Command`) |
| `hour_chime.py` | strikes the hour on every instrument that can beep (`APK.audio/System/HourChime/State`, `/Struck`) |

Other topics this server publishes: `APK.audio/System/CapturePoints/Poke`, `APK.audio/System/Capture/Filed`,
`APK.audio/System/Writes` — every one spelled once, in `SRC/os_topics.py`.

**Config.** `SRC/config.ini` holds the `[instrument]` tunables (`retained_wait_s`, `found_ttl_s`, `broker_ack_s`,
`safety_s`, `read_grace_s`, `status_refresh_s`; each overridable as `APKOS_INSTRUMENT_<KEY>`), `[machine]`,
`[contracts] version` (the pinned contracts edition) and `[netgear] cli` (where `netgear-cli` is, blank = `PATH`).

**Tests.** `SRC/check.sh` — `py_compile` of every module and `pytest` over `SRC/`: the HTTP contract tests
(`http_routes_test.py`, a real `ApkOsHandler` over a fixture tree, no broker), the bus adapter and topic table
(`bus_test.py`), the netgear-cli lookup (`netgear_cli_test.py`) and the payload tests (`bus_readings_test.py`,
`device_panels_test.py`, `machine_command_test.py`, `build_os_manifests_test.py`, `netgear_bus_test.py`, `contracts_test.py`, `endpoints_relay_test.py`). 90 passing on 2026-10-30. No CI on purpose — run it before a push.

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
  routes into a 501 with a message instead of taking the server down (`SRC/osapi/routes_*.py`).
- **Tunables in a file, not in source.** `SRC/config.ini` with environment overrides (`instrument_page.py`).
- **Writes land whole.** The GANTT save writes a `.partial` beside the target and renames it (`osapi/routes_gantt.py`).
- **One adapter, one topic table, one contract edition.** paho is built in `bus.py` only, topics are spelled in
  `os_topics.py` only (both held by `bus_test.py`), and the contracts are the pinned version (`config.ini`).

## 📖 Documents

[Manual](Documentation/%F0%9F%A7%A9Manual%20and%20Artifacts/MANUAL.md) · [Contracts](Documentation/%F0%9F%A4%9DStandards%20and%20Protocols/CONTRACTS.md) · [Character](Documentation/%F0%9F%8F%9BPhilosophy/CHARACTER.md) · [Ideas](Documentation/%F0%9F%92%A1Notes%20and%20Ideas/DEVELOPMENT-IDEAS.md)

## 📚 Wiki

The depth lives in [Documentation/README.md](Documentation/README.md): principles, architecture and delivery.

## 🛣 Plans

None in this repository. Plans live in `Documentation/🛣Roadmap/roadmap.htm` at the APK.audio root.

---

*© 2026 — Written & Maintained by Anthony P. Kuzub. MIT Licence.*

<!-- wiki:smoke -->
**Smoke test** — ✅ PASS 2/2 since 2026-10-30 12:51 EDT — [results](Documentation/%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md)
<!-- /wiki:smoke -->
