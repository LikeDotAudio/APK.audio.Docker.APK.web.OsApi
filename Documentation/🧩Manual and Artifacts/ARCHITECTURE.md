# Architecture — WEB.OsApi

How to use it and how it works inside. The README has the route table additions, the helper
table and the run commands; this page is the flow.

← [Wiki home](../README.md)

## Entry points

| Entry | What |
|---|---|
| `python3 SRC/server.py [--port 8080] [--host 127.0.0.1] [--no-tls] [--no-sweep] [--no-chime]` | the HTTP server (`ThreadingHTTPServer` + `ApkOsHandler`) |
| `python3 SRC/build_os_manifests.py [--check] [--only NAME]` | write (or check) every `OS/system/*.json` snapshot and `trees/` from this `server.py`, imported as a module — adopted from WEB.Frontend-Assets |
| `python3 SRC/server.py --snapshot` | write the static snapshots under `OS/system/` (`displays.json`, `project-apps.json`, `trees/*.json`, `os.modules.json`, …) and exit — what `PODS/POD.THIN/WEB.OsApi/SRC/build_os_manifests.py` runs before every deploy |
| container `Portal-OsApi` | the same server on `:8080` inside the bridge, behind WEB.Traffic-Router at `/api/os/*` and `/api/*` |

## Where things are (`os_roots.py`)

```
CODE_ROOT        SRC/                          imports only
PORTAL_ROOT      first of: $APKOS_PORTAL_ROOT, ../.. (PODS/POD.THIN), …   holds OS/ (and FrontEnd/ in an image)
OS_ROOT          PORTAL_ROOT/OS                display folders, system/, Artifacts/
REPOSITORY_ROOT  $APKOS_REPO_ROOT, else first parent holding PODS/, else PORTAL_ROOT
komand_library() $APKOS_KOMAND_LIBRARY, <portal>/Instruments, PODS/POD.THICK/INSTRUMENTS
```

A display's `"source"` is spelled from the checkout (`PODS/POD.THIN/WEB.Frontend-Assets/SRC/FrontEnd/Gui_Frames/…`);
`portal_source()` tries it under `REPOSITORY_ROOT` first, then re-roots it at `<portal>/FrontEnd/…`,
so one spelling works in a checkout and in the image.

## Request flow

```
browser ─▶ Traffic-Router ─▶ ApkOsHandler (SRC/server.py)
             /APK:OS/x ≡ /x,  /api/os/x ≡ /api/x          query() folds both
             do_GET / do_POST / do_DELETE ─▶ osapi.routing GET / POST / DELETE
                 exact path first, then the first matching prefix
             ├─ routes_shell        /, /api/time, /api/health, /api/displays, /api/tree, /api/frame,
             │                      /api/os/modules, /api/os/sound-modules, /api/apps,
             │                      /api/engine/scripts, the frame host,
             │                      (/api/bim/* is DATABASE.server.BIM's since 2026-11-04 — not served here)
             │                      POST /api/name-devices
             ├─ routes_documents    /api/documents, /api/document, /api/v2/big-picture (IFC), /api/v1/big-picture (≡ /api/big-picture, read-only to 2027-01-01), /api/capture,
             │                      /api/bench/program
             ├─ routes_builder      /api/builder/{tasks,job,jobs,run}, /api/mission/cycles
             ├─ routes_fs           /api/fs, /api/file
             ├─ routes_instruments  /api/komands, /api/instrument/{status,gui,panel,send}, /api/instrument/*
             │                      (+ deprecated /api/instruments*, /api/device/<model>…)
             ├─ routes_bench        /api/devices, /api/device/command, /api/discovery/sweep, /api/chime,
             │                      /chime.wav, /api/device/groups, /api/device/group/command,
             │                      /api/poke, /api/machine/command
             ├─ routes_network      /api/netbox, /api/config, /api/network/candidates, /api/netgear/*
             ├─ routes_manager      /manager, /manager/*  (POST relayed before the JSON parse);
             │                      /api/endpoints and /api/stack-containers → read-only DockTor relays
             ├─ routes_search       /api/search
             ├─ routes_captures, _record, _capture_setups, _qualified, _round_robin, _red_flags,
             │   _certificates, _stepper, _all_off, _decorations — captures and the bench
             └─ no route            /api/* → JSON 404; MOUNTS (/FrontEnd/, /engine/, /repo/);
                                    /APK:… portal-first then repository; else the OS tree
           PUT ─▶ routes_gantt.put_project (one folder, one extension)
```

Each `routes_*` module holds the route bodies exactly as the old `if path ==` chain had them;
the domain logic they call lives in the `osapi/` domain modules (`displays`, `devices`,
`documents`, …), which know nothing about HTTP. `server.py` re-exports the names
`PODS/POD.THIN/WEB.OsApi/SRC/build_os_manifests.py` reads off it by path
(`http_routes_test.py` holds that list). The search index is in `osapi/routes_search.py`
(ROAD-3755).

## The capture recorder's file (`capture_store.py`, ROAD-3508 → ROAD-3532)

The recorder is not in this server any more. Since ROAD-3532 it is the Rust agent
`PODS/POD.THICK/CAPTURE.Recorder` (container `Agent-CAPTURE_RECORDER`): it subscribes
`System/Protocols/+/Device/#`, runs every asker (NAB ALL, READ ALWAYS, ROUND ROBIN, traces,
screens) behind the one-exchange-per-unit gate, and writes the same tables to the same SQLite
file on the volume `apkaudio_os-captures` (`/data/captures/captures.sqlite`) — rigs now as a
`contracts/proto/capture_rig.proto` snapshot, zlib'd. Its tunables live in its own
`SRC/config.ini [captures]`. An OsApi rebuild no longer stops the recording.

`capture_store.py` opens that file READ-ONLY: `STORE.query`, `unpack` (protobuf, or the zlib'd
JSON rows from before ROAD-3532), `status()` (the agent's own row in the `agent` table, with
its age — `running` false past `stale_s`), `nabs()`/`settable()` (each unit's NAB ALL state, as the
agent says it), and `model_endpoints`. `osapi/routes_captures.py` serves `/api/os/captures`
(`/rigs`, `/rig`, `/reads`, `/attention`, `/observations`, `/timeline`, `/screens`, `/screen`,
`/peak`); `routes_capture_setups.py` the Recording page (`/recording`, setups — the one thing
written here, `setups.sqlite`, whose Setup slot `STORE.fill` publishes; the agent restates it on
every reconnect); `routes_qualified.py` `nab_known`; `routes_round_robin.py` the round robin's
state (from the agent's status) and `/graphs`. Readers: OS `Recording/`, `TimeLine/observations`,
`Header/attention`. The recorder's behaviour tests are the agent's (`cargo test` in its `SRC/`).

GUI certificates (`gui_certificate.py`, SQLite `/data/captures/certificates.sqlite`): no
instrument GUI is used until its unit has passed. The commands a panel drives (`komand_handler`
in the frames `device_panels` mirrors) are looked up in the model's SDK
(`INSTRUMENT.<family>/<Model>/<Model>.api.json`) and run on the unit over the VISA plugin's
`/Write` → `/Reply`: identity (*IDN? names the bound serial), error clearing (an unknown
command reported, *CLS clears, queue reads 0), every get/nab parsed as the SDK's `returns`,
every set at the unit's own MIN and MAX (`<header>? MIN|MAX`) and read back — the SDK's range
must fit inside the unit's — every enum value, and actions from an ALLOWLIST only (status, trigger,
*RST; nothing touching calibration, security, comms, files or memory is ever sent, set or action),
and thing.json's roles each backed by a passing command. Output/input states are switched off
for the sweep; switching one on is withheld unless `allow_outputs`. Every value is put back.
Verdict `certified` / `partial` (something withheld or not exercisable) / `failed` (each
failure also a red-flag ticket, `gui_certificate_failed`). Valid while serial, GUI command list
and SDK file are unchanged, for `valid_days`. `osapi/routes_certificates.py`:
`GET /api/os/certificates` (the shell's gate), `POST /api/os/certify {slug, allow_outputs}`,
`GET /api/os/certify?slug=` (progress), `GET /api/os/certificate?slug=&as=html` (the printable
certificate). The shell (OS `Apps/Frames/bus-panels`) grafts a VISA panel without a valid
certificate as gated frames; `split-panes` draws the certificate card (Test this GUI) instead
of the engine. Tests: `gui_certificate_test.py`, `bus-panels.test.js`.

Red flags (`red_flags.py`, beside it, own SQLite `/data/captures/red_flags.sqlite`): one paho
session hears `System/Protocols/visa/Device/#`; a `/Reply` carrying PLUGIN.VISA's `red_flag`
(a command that failed, or ran past `slow_command_ms` / `slow_bulk_command_ms`) opens a ticket
per (device, command, kind) — bumped (`count`, `last`, `worst_ms`) while open — prints 🚩 and
broadcasts it retained on `System/Captures/RedFlag/<device>`. `osapi/routes_red_flags.py`:
`GET /api/os/captures/red-flags?status=open`, `POST …/red-flags/close {id, note}`. Codes
`visa_command_failed` / `visa_command_slow` in contracts/problems. Tests: `red_flags_test.py`.

Screens (`Shooter`, same module): every VISA device whose model's INSTRUMENTS file declares a
screen read is sent that SCPI on `<device>/Write` on a per-device ladder (`screen_ladder`
60…1 s; one rung faster per whole picture, rung index halved on a failure, then doubling to
`screen_max_backoff_s` from the third failure in a row). A binary-block `/Reply` — from this loop
or anyone — is stored once by sha256 (`blobs`) and per shot (`screens`), the envelope keeping
`{sha, bytes, format}`; `/api/os/captures/screens` lists them and `/screen?sha=` serves the image.

**Setups — what a recording device is set to, named and for** (`capture_setups.py`,
`osapi/routes_capture_setups.py`). A number alone is not a measurement, so the first time a device
records readings, OS `Recording/setup-ask.js` asks the person its name, what they are doing with it
(or that there is no test yet), which of its reported leaves are settings, and each reading's unit.
`GET /api/os/captures/asks` lists the devices recording readings within the trust window (5 min)
with their leaves (`steady`: unchanged between the last two rigs, the default for "a setting") and a
state — `new` (no setup), `changed` (a confirmed setting now reads differently), `ok`;
`POST /api/os/captures/setup` keeps the answer, timestamped, in `setups.sqlite` beside the recorder's
database; `GET …/setup?device=&ts=` is the setup in force at a moment, `…/setups` the history. The
Recording rig table shows a unit the device did not say from the setup. Tests:
`capture_setups_test.py`, and the round trip in `http_routes_test.py`.

## Route spellings

| Canonical | Also answers | Status |
|---|---|---|
| `/api/os/<x>` (what a browser asks, through the gateway) | `/api/<x>` | both permanent: the fold is how the gateway routes `/api/os/*` here while `/api/frames/*` goes to the orchestrator, and a hand-run server must answer the same URLs (kept by design) |
| `/api/instrument/…` | `/api/instruments`, `/api/instruments/…`, `/api/instrument`, `/api/device/api`, `/api/device/<model>…` | **deprecated** — answer with `Deprecation: true`, `Sunset: Fri, 30 Apr 2027 00:00:00 GMT`, `Link: </api/instrument/…>; rel="successor-version"` (`osapi.routing.deprecate`, `routes_instruments.deprecate_alias`); removed after the sunset |
| `/api/device/groups`, `/api/device/group/command`, `/api/device/command` | — | canonical; their own routes, not instrument-API aliases |
| `/api/netbox/config` | `/api/netbox` | both kept (one handler; NetBox clients use either) |
| `/chime.wav` | `/api/chime.wav` | both kept (an audio asset served beside the shell and under the API) |
| `/api/v2/big-picture` (`cad.like.audio/big-picture@2`, IFC) | `/api/v1/big-picture`, `/api/big-picture` (`big-picture@1`, JSON) | **read-only, deprecated** — GET answers the IFC record projected to v1 JSON with `Sunset: Fri, 01 Jan 2027 00:00:00 GMT`, `Link: </api/v2/big-picture>`; POST answers 410; removed on 2027-01-01 (`osapi.big_picture.BIG_PICTURE_V1_REMOVAL`) |

## Kept by design

- **OS, INSTRUMENTS and FrontEnd are baked into the image** (house rule; root memory "OS baked into
  two images", "INSTRUMENTS baked into OsApi"). `server.py` does not serve these trees, it *walks*
  them — every `.js`/`.css` of the OS, every `display.json` and frame, the engine's script list
  and frame-host template, every instrument `api.json` — and writes `OS/system/` and `Artifacts/`,
  so it needs a whole writable copy. That is why the build context is the monorepo root.
  The contracts package is copied too, but **pinned**: `config.ini` `[contracts] version` must
  match, or the build stops.
- **The discovery sweep runs `.apk.scripts/build_*.py` from a checkout**, host-side only
  (`APKOS_NO_SWEEP=1` in the image; owner, 2026-10-30): the builders rewrite the checkout's
  capture-point panels, so they run where a checkout is.
- **The filesystem is the Folder Navigator's API.** `/api/fs` and `/api/file` list and read
  inside `REPO_ROOT` / `OS_ROOT` (`safe_join` holds the root; 2 MB preview cap); `/repo/*` and
  the `/APK:…` spellings serve the repository read-only because apk.audio *is* the repository
  and a page authored for the live site links by repository path. The Folder Navigator is a
  file browser by purpose; the shell's other displays use the registry routes, not paths.
- **NetBox URL and read token pass through.** The browser talks to NetBox directly; the route
  returns only the environment's read token, never a write token (finding 2).

## The bus

One adapter, `SRC/bus.py`: `APKOS_BROKER_HOST`/`APKOS_BROKER_PORT`, credentials from
`APK_MQTT_USERNAME`/`APK_MQTT_PASSWORD` by the contract's `broker_auth` (both or anonymous),
paho 2.x with a 1.x fallback, `client(id, auth=, mqtt5=)` for sessions and `publish_one` /
`publish_many` for one-shot publishes. Every topic is built in `SRC/os_topics.py` from
`apkaudio_contracts` (`families.topic`, `device_incoming`, `segments.sanitize_segment`) — every
one a declared contract family;
`bus_test.py` fails if any other module imports paho or spells an `'APK.audio/…'` literal.

| Direction | Topic | Owner |
|---|---|---|
| reads | `APK.audio/System/Protocols/ping/Device/{ip}` | `bus_readings.py` |
| reads | `APK.audio/System/Protocols/netgear/Device/{serial}/{leaf}` (retained; keyed here by the envelope's `host`; netgear-cli's shape from the `-vendor` leaves) | `bus_readings.py`, `netgear_switches.py` |
| reads | `APK.audio/System/BareMetal/MonitorProbes/+/+/incoming/detail` (retained) | `bus_readings.py` |
| reads | `APK.audio/System/Protocols/<p>/Device/#` (retained), writes `…/Write` | `instrument_page.py` |
| reads | `APK.audio/System/Gui/Panels/+` (retained) for `GET /api/instrument/panel?model=` — the panels a model's boxes present, unchanged, for a softapp on the portal (which has no `/mqtt`): the Touch Panel Builder and its touch pad | `instrument_page.panels()` |
| reads | `APK.audio/System/Gui/Panels/<device>` (retained) | `device_panels.py` |
| writes | `APK.audio/System/DeviceGroups/State`, `/Command` | `device_groups.py` |
| writes | `APK.audio/System/HourChime/State`, `/Struck`, `…/Protocols/komand/Activity` | `hour_chime.py` (off in the image) |
| writes | `APK.audio/System/BareMetal/NETWORK/{node}/announce` | `discovery_sweep.py` (off in the image) |
| writes | `…/BareMetal/MonitorProbes/<probe>/<host>/outgoing/command` (as the operator) | `machine_command.py` |
| writes | `APK.audio/System/CapturePoints/Poke`, `…/Capture/Filed`, `…/Writes`, device command topics | `osapi/capture_points.py`, `documents.py`, `announce.py`, `devices.py` |

## Host threads (bare metal only)

`discovery_sweep` (capture points derived and checked), `hour_chime`, and `netgear-cli set` with its
`ip -j addr` preflight — `netgear-cli` is an installed binary (`APKOS_NETGEAR_CLI` / `[netgear] cli`,
`PATH`, `$CARGO_HOME/bin`), no longer looked up in PLUGIN.NETGEAR's cargo target. Each is switched by an `APKOS_NO_*` variable (`env_switched_off()`); the image
sets all three. They stay host-side by design (owner, 2026-10-30): the switch write is human-confirmed
and logged, and the plugin API stays read-only; the builders run where a checkout is.
`/api/time`'s `sync` is no longer a host call: `clock_discipline()` reads PLUGIN.MACHINE's retained
`…/MonitorProbes/+/+/incoming/detail` `clock` block for this process's own kernel `boot_id`
(`bus_readings.py`, `BusReadings.machine_clock`), unknown when none is fresher than `CLOCK_FRESH_S`.

## Files

`SRC/server.py` (the handler, search index, snapshots, TLS, `main()`), `SRC/osapi/` (the
sub-domains and route tables — see its `__init__.py`), `bus.py`, `os_topics.py`, `os_roots.py`,
`bus_readings.py`, `device_names.py`, `device_panels.py`, `device_groups.py`,
`instrument_page.py`, `machine_command.py`, `discovery_sweep.py`, `network_candidates.py`,
`netgear_switches.py`, `hour_chime.py`, `bench_asker.py`, `power_bench.py`, `tone_stepper.py`,
`report.py`, `config.ini`; tests `*_test.py`, run by `SRC/check.sh`.
