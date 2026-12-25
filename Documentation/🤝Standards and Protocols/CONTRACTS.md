# Contracts — WEB.OsApi

← [Wiki home](../README.md)

## HTTP

The server listens on port 8080 in the container and publishes no port. `/api/x` also answers as `/api/os/x`; `/api/os/modules` and `/api/os/sound-modules` have only that spelling (`SRC/server.py:208`). Replies are JSON with `Access-Control-Allow-Origin: *` (`server.py:285`). Every error reply carries a code from `contracts/problems/problems.json` (`server.py:273`). A route that cannot load its helper gives 501. The server has no authentication; the gateway guards writes.

Deprecated: `/api/instruments*` and `/api/device/<model>` (`Sunset` 30 April 2027); `/api/v1/big-picture` is read-only until 1 January 2027, and its `POST` gives 410. The second spellings of each route are in the source.

Also served: `/` (the OS shell), `/engine/`, `/FrontEnd/`, `/repo/` (read only, `server.py:220`), `/APK:…` paths, and `PUT` of one GANTT project (`server.py:406`, `osapi/routes_gantt.py`).

### `SRC/osapi/routes_all_off.py`

| Method | Path | Line |
|---|---|---|
| POST | `/api/os/bench/all-off` | 25 |
| GET | `/api/os/bench/all-off` | 42 |

### `SRC/osapi/routes_bench.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/devices` | 20 |
| GET | `/api/discovery/sweep` | 28 |
| GET | `/chime.wav` | 40 |
| GET | `/api/chime` | 45 |
| GET | `/api/device/groups` | 71 |
| POST | `/api/poke` | 82 |
| POST | `/api/device/command` | 88 |
| POST | `/api/machine/command` | 94 |
| POST | `/api/discovery/sweep` | 105 |
| POST | `/api/chime` | 115 |
| POST | `/api/device/group/command` | 134 |

### `SRC/osapi/routes_builder.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/builder/tasks` | 15 |
| GET | `/api/mission/cycles` | 20 |
| GET | `/api/builder/job` | 25 |
| GET | `/api/builder/jobs` | 34 |
| POST | `/api/builder/run` | 41 |

### `SRC/osapi/routes_capture_setups.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/captures/recording` | 98 |
| GET | `/api/os/captures/setups` | 107 |
| GET | `/api/os/captures/setup` | 115 |
| POST | `/api/os/captures/setup` | 128 |

### `SRC/osapi/routes_captures.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/captures` | 67 |
| GET | `/api/os/captures/rigs` | 77 |
| GET | `/api/os/captures/rig` | 89 |
| GET | `/api/os/captures/reads` | 109 |
| GET | `/api/os/captures/sessions` | 125 |
| GET | `/api/os/captures/selftests` | 133 |
| GET | `/api/os/captures/attention` | 159 |
| GET | `/api/os/captures/observations` | 171 |
| GET | `/api/os/captures/timeline` | 190 |
| GET | `/api/os/captures/screens` | 220 |
| GET | `/api/os/captures/screen` | 237 |
| GET | `/api/os/captures/peak` | 266 |

### `SRC/osapi/routes_certificates.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/certificates` | 40 |
| POST | `/api/os/certify` | 56 |
| GET | `/api/os/certify` | 72 |
| GET | `/api/os/certificate` | 80 |

### `SRC/osapi/routes_decorations.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/decorations` | 19 |
| POST | `/api/decorations` | 24 |
| GET | `/api/decorations/log` | 30 |

### `SRC/osapi/routes_discovery.py`

| Method | Path | Line |
|---|---|---|
| GET | `/discovery` | 84 |
| GET (prefix) | `/discovery/` | 94 |

### `SRC/osapi/routes_documents.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/documents` | 24 |
| GET | `/api/v2/big-picture` | 39 |
| GET | `/api/v1/big-picture` | 47 |
| POST | `/api/bench/program` | 56 |
| POST | `/api/document` | 62 |
| POST | `/api/v2/big-picture` | 68 |
| POST | `/api/v1/big-picture` | 74 |
| POST | `/api/capture` | 82 |
| POST | `/api/intake/receive` | 88 |
| POST | `/api/missions/plan` | 95 |

### `SRC/osapi/routes_fs.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/fs` | 17 |
| GET | `/api/file` | 29 |

### `SRC/osapi/routes_instruments.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/komands` | 37 |
| GET | `/api/instrument/status` | 42 |
| GET | `/api/instrument/panel` | 60 |
| GET | `/api/instrument/families` | 68 |
| POST | `/api/instrument/send` | 74 |
| POST | `/api/instrument/certify` | 82 |
| POST | `/api/instrument/certify/log` | 91 |
| POST | `/api/instrument/certify/clear` | 100 |
| GET | `/api/instrument/certify/log` | 109 |
| POST | `/api/instrument/recover` | 118 |
| GET | `/api/instrument/certify` | 127 |
| GET | `/api/instrument` | 136 |
| GET (prefix) | `/api/instrument/` | 137 |
| POST (prefix) | `/api/instrument/` | 222 |

### `SRC/osapi/routes_manager.py`

| Method | Path | Line |
|---|---|---|
| GET | `/manager` | 187 |
| GET (prefix) | `/manager/` | 201 |
| GET | `/api/endpoints` | 229 |
| GET | `/api/stack-containers` | 266 |

### `SRC/osapi/routes_network.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/netbox/config` | 25 |
| GET | `/api/config` | 55 |
| GET | `/api/network/candidates` | 62 |
| GET (prefix) | `/api/netgear/` | 76 |
| POST (prefix) | `/api/netgear/` | 89 |
| DELETE (prefix) | `/api/netgear/` | 113 |

### `SRC/osapi/routes_qualified.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/captures/qualified` | 66 |

### `SRC/osapi/routes_record.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/bench/record` | 60 |
| POST | `/api/os/bench/record` | 65 |
| GET | `/api/os/captures/controls` | 104 |
| POST | `/api/os/captures/focus` | 147 |
| POST | `/api/os/captures/arm` | 152 |
| POST | `/api/os/captures/kill` | 157 |
| GET | `/api/os/captures/repeats` | 180 |
| POST | `/api/os/captures/mute` | 185 |

### `SRC/osapi/routes_red_flags.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/captures/red-flags` | 32 |
| POST | `/api/os/captures/red-flags` | 54 |
| POST | `/api/os/captures/red-flags/close` | 70 |
| POST | `/api/os/captures/red-flags/retry` | 84 |
| GET | `/api/os/captures/red-flags/retry` | 97 |

### `SRC/osapi/routes_round_robin.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/captures/round-robin` | 17 |
| GET | `/api/os/captures/graphs` | 117 |

### `SRC/osapi/routes_search.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/search` | 260 |

### `SRC/osapi/routes_shell.py`

| Method | Path | Line |
|---|---|---|
| GET | `/` | 30 |
| GET | `/api/time` | 35 |
| GET | `/api/health` | 40 |
| GET | `/api/displays` | 62 |
| GET | `/api/tree` | 67 |
| GET | `/api/frame` | 82 |
| GET | `/api/apps` | 115 |
| GET | `/api/os/modules` | 120 |
| GET | `/api/os/sound-modules` | 125 |
| GET | `/api/engine/scripts` | 130 |
| GET | `/api/pi-node` | 136 |
| GET | `/FrontEnd/apkos-frame-host.html` | 141 |
| POST | `/api/name-devices` | 154 |

### `SRC/osapi/routes_stepper.py`

| Method | Path | Line |
|---|---|---|
| GET | `/api/os/stepper` | 26 |
| POST | `/api/os/stepper` | 40 |

## Selected bodies

| Route | Body | Kept at |
|---|---|---|
| `POST /api/os/bench/record` | `{on}` | `routes_record.py:65` |
| `POST /api/os/captures/{focus,arm,kill}` | `{device, on, by?, scale?, leaves?}`; `device` is `visa/<Family>/<Model>/<Dev>` | `routes_record.py:147` onward |
| `POST /api/os/captures/mute` | `{device, leaf, on, by?, why?}`; `leaf` starts with `Reading/`, `Nab/` or `Trace/` | `routes_record.py:185` |
| `POST /api/os/stepper` | `{action: "start", device, fmin?, fmax?}` or `{action: "stop"}` | `routes_stepper.py:40` |
| `POST /api/decorations` | `{text, emoji?, note?}` | `routes_decorations.py:24` |
| `POST /api/machine/command` | two steps: ticket, then `confirm: true`; logged first, then published | `machine_command.py` |

The reply to a capture control says `sent`, not done. The recorder's status proves the effect.

## MQTT

All topics come from `apkaudio_contracts` (`SRC/os_topics.py`). Only `SRC/bus.py` imports paho.

| Direction | Topic (`APK.audio/…`) | Note |
|---|---|---|
| read | `System/Protocols/ping/Device/+` | ping plugin |
| read | `System/Protocols/netgear/Device/+/+` | retained |
| read | `System/BareMetal/MonitorProbes/+/+/incoming/detail` | retained, clock and host |
| read | `System/Gui/Panels/+` | retained device panels |
| read | `System/Protocols/visa/Device/+/+/+/Reply` | replies and red flags |
| read | `System/Protocols/test-bench/incoming/open/+`, `…/Device/+/Control/+` | open test pages |
| write | `System/Protocols/capture-recorder/incoming/record` | `1` / `0`, retained, QoS 1 |
| write | `…/incoming/{focus,kill,arm}/<device>` | retained; empty payload clears |
| write | `…/incoming/mute` | not retained |
| write | `…/incoming/repeats` | declared topic |
| write | `System/DeviceGroups/State`, `/Command` | gangs |
| write | `System/HourChime/State` (retained), `/Struck` | hour chime |
| write | `System/CapturePoints/Poke`, `System/Capture/Filed`, `System/Writes` | |
| write | `System/BareMetal/MonitorProbes/<probe>/<host>/outgoing/command` | QoS 1, operator credential |
| write | `System/BareMetal/NETWORK/<node>/announce` | host side only |
| write | `System/Captures/RedFlag/<device>` | retained |
| write | instrument `…/Write` topics | one command |

The server sends log lines and problem records as source `osapi` (`SRC/report.py`).

## Environment

| Variable | Default | Use |
|---|---|---|
| `APKOS_PORTAL_ROOT`, `APKOS_REPO_ROOT`, `APKOS_KOMAND_LIBRARY` | probed | find the trees (`os_roots.py:65`, `:84`, `:130`) |
| `APKOS_BROKER_HOST`, `APKOS_BROKER_PORT` | `127.0.0.1`, `1883` | broker (`bus.py:43`) |
| `APK_MQTT_USERNAME`, `APK_MQTT_PASSWORD` | none | broker sign-in |
| `APK_MQTT_OPERATOR_USERNAME`, `APK_MQTT_OPERATOR_PASSWORD` | none | machine commands (`machine_command.py:236`) |
| `APKOS_NO_SWEEP`, `_NO_NETGEAR`, `_NO_CHIME`, `_NO_CAPTURES` | off; image sets three | stop host threads |
| `APKOS_QUIET` | off | less output (`server.py:366`) |
| `NETBOX_URL`, `NETBOX_API_TOKEN` | none | given to the browser (`routes_network.py:46`) |
| `APK_MANAGER_ORIGIN` | `http://127.0.0.1:8765` | `/manager/` relay |
| `APKOS_DOCKTOR_URL` | `http://127.0.0.1:8765` | endpoint and stack relays |
| `APK_DISCOVERY_ORIGIN` | `http://127.0.0.1:8120` | `/discovery/` relay |
| `APKAUDIO_LOG_DIR` | checkout `Documentation/LOGS` | command log, push log |
| `APKOS_LEDGER_FILE`, `APKOS_BIG_PICTURE_FILE`, `APKOS_BIG_PICTURE_IFC_FILE`, `APKOS_DECORATIONS_FILE`, `APKOS_DEVICE_PANELS_DIR` | under `OS/Artifacts` | stored files |
| `APKOS_PING_FRESH_S` | 75 | seconds a ping reading stays fresh (`SRC/bus_readings.py:71`) |
| `APKOS_NETGEAR_FRESH_S` | 120 | seconds a switch reading stays fresh (`SRC/bus_readings.py:73`) |
| `APKOS_CLOCK_FRESH_S` | 75 | seconds a machine clock reading stays fresh (`SRC/bus_readings.py:76`) |
| `APKOS_SWEEP_INTERVAL` | 60 | seconds between discovery sweeps (`SRC/discovery_sweep.py:99`) |
| `APKOS_SWEEP_WATCH_INTERVAL` | 5 | seconds between checks of the discovery folder (`SRC/discovery_sweep.py:111`) |
| `APKOS_SWEEP_WORKERS` | 16 | concurrent probes (`SRC/discovery_sweep.py:117`) |
| `APKOS_SWEEP_DRAWING` | 1 | `0`, `no` or `false` stops the rebuild of the drawing sheets (`SRC/discovery_sweep.py:139`) |
| `APKOS_SWEEP_LIVE_INTERVAL` | 300 | probe interval of a live address, seconds (`SRC/sweep_verdicts.py:36`) |
| `APKOS_SWEEP_DEAD_FRESH_INTERVAL` | 30 | probe interval of a newly dead address, seconds (`SRC/sweep_verdicts.py:37`) |
| `APKOS_SWEEP_DEAD_INTERVAL` | 60 | probe interval of a long dead address, seconds (`SRC/sweep_verdicts.py:38`) |
| `APKOS_SWEEP_DEAD_FRESH_WINDOW` | 600 | seconds an address counts as newly dead (`SRC/sweep_verdicts.py:41`) |
| `APKOS_CHIME_SPACING_MS` | 400 | time between hour chime strikes, ms (`SRC/hour_chime.py:106`) |
| `APKOS_CHIME_UNMUTE` | 1 | turn the beeper on before a strike; `0`, `no`, `false` stop that (`SRC/hour_chime.py:109`) |
| `APKOS_CHIME_QUIET` | empty | quiet hours `START-END`, 24-hour clock, may wrap midnight (`SRC/hour_chime.py:114`) |
| `APK_BIM_BENCH_URL`, `APK_BIM_COLLECTION_URL`, `APK_BIM_INSTANCES_URL` | loopback `:8080` | snapshot builder (`build_os_manifests.py:186`) |

## Config (`SRC/config.ini`)

Sections `[instrument]`, `[captures]`, `[machine]`, `[contracts]` (`version = 2.5.0`, checked at image build), `[netgear]`, `[red_flags]`, `[stepper]`, `[certificates]`, `[bim]`, `[power_bench]`, `[bench_asker]`. `APKOS_<SECTION>_<KEY>` overrides a key.

## Command line

`server.py [--port] [--host] [--no-browser] [--cert] [--key] [--no-tls] [--snapshot] [--no-sweep] [--no-captures] [--no-chime]` (`server.py:678`). `build_os_manifests.py [--check] [--only NAME]`.

## Files and storage

Volumes `apkaudio_os-artifacts`, `-gantt`, `-captures`, `-decorations`. SQLite: `captures.sqlite` (written by CAPTURE.Recorder, read here), `setups.sqlite`, `red_flags.sqlite`, `certificates.sqlite`. Displays are folders with `display.json`.

## Standards

IFC4X3_ADD2 STEP text for the big picture (`cad.like.audio/big-picture@2`). `contracts/proto/capture_rig.proto` for rig snapshots. MQTT 5 for operator commands.

## Additions: routes under a prefix, calls to other services, test-bench topics

### Routes

| Route | Direction | Detail | Kept at |
|---|---|---|---|
| GET `/api/instrument/gui` | served | the instrument page as HTML; the same handler as `/api/instrument/status` | `SRC/osapi/routes_instruments.py:42` |
| GET `/api/netgear/switches`, `/api/netgear/pushlog` | served | switch inventory; log of confirmed writes | `SRC/server.py:299`, `SRC/osapi/routes_network.py:76` |
| POST `/api/netgear/switches`, `…/switches/<id>/<verb>`, `…/switches/<id>/set` | served | add a switch; one read from an allow-list (`COMMANDS`); a write, which is logged | `SRC/osapi/routes_network.py:89`, `SRC/netgear_switches.py:200` |
| GET `<DockTor>/api/endpoints/labels` | called | relayed by `/api/endpoints`; 2 s, at most 4 MiB | `SRC/osapi/routes_manager.py:224-250` |
| GET `<DockTor>/api/stack-containers?stack=` | called | relayed by `/api/stack-containers` | `SRC/osapi/routes_manager.py` `STACK_CONTAINERS_PATH` |
| GET `<BIM>/api/bim/parts/<id>` | called | part of a presented panel; `[bim] url`, `cache_s`, `timeout_s` | `SRC/bim_part.py:47` |

### MQTT (under `APK.audio/System/Protocols/`)

| Topic | Direction | Retained | Detail | Kept at |
|---|---|---|---|---|
| `test-bench/Tables/Power/PSU`, `…/Loads` | publish | yes | one row for each Power or Load device | `SRC/power_bench.py:71-72` |
| `test-bench/Tables/<Page>/Units` | publish | yes, on change | one row for each unit and read: `unit, read, scpi, answer, asked, status, resource` | `SRC/bench_asker.py:777-827` |
| `test-bench/Status` | publish | yes | state of the asker | `SRC/bench_asker.py:828` |
| `test-bench/Device/<Family>/<Model>/<Dev>/power_w` | publish | no | `{value, unit: "W", ts}` | `SRC/bench_asker.py:559-561` |
| `test-bench/Device/<group>/usable` | publish | yes | what a supply or load may be set to | `SRC/bench_asker.py:764-774` |
| `capture-recorder/outgoing/write` | publish | no | `{device, command, by, ttl_s?, correlation_id?, trace?}`: a write through the recorder's one gate. When the recorder does not run, the server writes to `…/Write` | `SRC/capture_store.py:62`, `:341-372` |

A display without its own `topic` gets `APK.audio/Gui/Display/<name>` (`SRC/osapi/displays.py:169`, `:322`).

### Environment

| Variable | Use | Kept at |
|---|---|---|
| `APKOS_SWITCH_APP_ROOT` | folder of the `NETWORK.Switch` app, before the built-in places | `SRC/netgear_switches.py:170` |
| `APKOS_NETGEAR_PUSHLOG` | push log file; else `APKAUDIO_LOG_DIR/netgear-pushlog.json` | `SRC/netgear_switches.py:185` |
| `APKOS_NETGEAR_CLI` | path of `netgear-cli`; wins over `[netgear] cli` | `SRC/netgear_switches.py:483` |
| `CARGO_HOME` | last place searched for `netgear-cli` (`bin/`) | `SRC/netgear_switches.py:492` |
| `APKOS_CONTRACTS_VERSION` | contract version the server expects; wins over `[contracts] version` | `SRC/os_topics.py:49` |
| `SERVER_NAME`, `TOPIC_ROOT` | fields of the hour chime's Activity line | `SRC/hour_chime.py:416-417` |
| `APKOS_POWER_BENCH_<KEY>`, `APKOS_BIM_<KEY>` | override one key of `[power_bench]` or `[bim]` | `SRC/power_bench.py`, `SRC/bim_part.py` |

`hour_chime.py` run by hand takes `--signal`, `--roster`, `--now`, `--hour N` (`SRC/hour_chime.py:585-591`).

## Names in the source that are not contracts

The source holds these names. Each one is not a contract, for the reason given.

| Name | File and line | Why |
|---|---|---|
| `APK.audio/Tests` | `SRC/bench_asker.py:7` | comment only: module docstring about old frame topics that no program drives |

## Additions: aliases, parameters and bodies

Paths below are in `SRC/`. Most `/api/os/captures/*`, `certif*`, `record`, `stepper` and `all-off` routes also have the spelling without `/os` in the decorator. `GET /api/os/captures/asks` is a second name for `/recording` (`osapi/routes_capture_setups.py:98`). `GET /api/chime.wav`, `/api/netbox` and `/api/os/pi-node` are also served. `GET /api/apps` lists the softapps. `POST /api/os/captures/red-flags/retry` starts a retry.

### Query parameters

| Route | Parameters | Kept at |
|---|---|---|
| `captures/*` with `since`, `until`, `ts` | epoch seconds; a negative value is relative to now | `osapi/routes_captures.py:42` |
| `captures/*` with `limit` | default 2000, range 1-20000 | `osapi/routes_captures.py:53` |
| `captures/rigs`, `rig`, `reads`, `screens` | `device`; `rig` takes `ts`; `reads` takes `leaf` and `since` (default 600 s back) | `osapi/routes_captures.py:77` |
| `captures/selftests` | `device`, `full=1` adds `report` | `osapi/routes_captures.py:133` |
| `captures/observations` | `since` (default 1 day), `bucket` (s, default 300, at least 1) | `osapi/routes_captures.py:171` |
| `captures/timeline` | `since` (default 1 h), `match` (comma list), `readings=1` | `osapi/routes_captures.py:190` |
| `captures/screen` | `sha`, `as=png`; reply is cached as immutable | `osapi/routes_captures.py:237` |
| `captures/peak` | `since`, `until`, `device`, `points` (2-2000, default 48), `all=1` | `osapi/routes_captures.py:266` |
| `captures/setup`, `setups` | `device`, `ts` (404 when no setup is at or before it) | `osapi/routes_capture_setups.py:107` |
| `captures/qualified` | `model` | `osapi/routes_qualified.py:66` |
| `captures/graphs` | `device`; the reply is an HTML page that polls `captures/reads` every 3 s | `osapi/routes_round_robin.py:117` |
| `captures/red-flags` GET | `status`, `device`, `resource`, `since`, `limit` (default 500, at most 5000) | `osapi/routes_red_flags.py:32` |
| `captures/red-flags/retry` GET | `retry` or `ticket` | `osapi/routes_red_flags.py:97` |
| `certify`, `certificate` GET | `slug`; `certificate?as=html` gives the report page | `osapi/routes_certificates.py:72` |
| `decorations/log` | `format=csv` gives `decorations.csv` | `osapi/routes_decorations.py:30` |
| `fs`, `file` | `root` (`os` or `repo`), `path`; a file over 2 000 000 bytes gives `truncated: true` | `osapi/routes_fs.py:17` |
| `stepper` GET | `limit` (1-200, default 20), `device` | `osapi/routes_stepper.py:26` |
| `chime` GET | `roster=0` leaves the roster out | `osapi/routes_bench.py:45` |
| `tree`, `frame` | `display`; `tree` takes `content=0`; `frame` takes `path` (a `.json` frame) | `osapi/routes_shell.py:67` |
| `search` | `rebuild=1` | `osapi/routes_search.py:260` |
| `builder/job` | `id` | `osapi/routes_builder.py:25` |
| `stack-containers` | one `stack`, `[A-Za-z0-9][A-Za-z0-9._-]{0,99}` | `osapi/routes_manager.py:266` |

### Bodies

| Route | Body | Kept at |
|---|---|---|
| `POST /api/os/certify` | `{slug, allow_outputs?, retry?: ["verb:command"], edits?}`; 202 when it starts | `osapi/routes_certificates.py:56` |
| `POST …/captures/red-flags` | `{device?="gui", resource, command, kind?="timeout", why?, elapsed_ms?}` | `osapi/routes_red_flags.py:54` |
| `POST …/red-flags/close`, `/retry` | `{id, note?}`; `{id}` | `osapi/routes_red_flags.py:70` |
| `POST /api/chime` | `{hour?}` (taken modulo 24) | `osapi/routes_bench.py:115` |
| `POST /api/builder/run` | `{task}` (id from `system/builder.tasks.json`) | `osapi/routes_builder.py:41` |
| `POST /api/name-devices` | a frame tree object; the reply is the same tree with names | `osapi/routes_shell.py:154` |
| `PUT …/TIME/TIME.gantt/<file>.json` | a JSON body of at most 32 MiB; atomic write; reply `{saved, bytes}` | `osapi/routes_gantt.py:46` |
| Capture focus / kill / arm on the bus | `{device, on: true, by, ts, scale?, leaves?}`; `scale` 1-10; at most 500 `leaves`; off is an empty retained payload | `osapi/routes_record.py:109` |
| Capture mute on the bus | `{device, leaf, on, by, why, ts}` | `osapi/routes_record.py:185` |
| `POST /api/os/bench/all-off` | no fields; `GET` returns the same plan with `dry_run: true` and sends nothing | `osapi/routes_all_off.py:25` |

### Server behaviour

| Contract | Value | Kept at |
|---|---|---|
| `Server` header | `APK-OS/1.0` | `server.py:267` |
| `OPTIONS` | 204; methods `GET, HEAD, POST, PUT, DELETE, OPTIONS`; header `Content-Type` | `server.py:399` |
| Health probe | `GET /api/health` gives `component: "APK:OS"`, `repository_root`, `portal_root`, `pid`; a second server uses it to defer | `server.py:577`, `osapi/routes_shell.py:40` |
| TLS | TLS 1.2 or later; default files `system/tls/apkos.crt`, `apkos.key` under the OS root; plain HTTP when absent | `server.py:572` |
| Snapshot files (`--snapshot`) | `system/displays.json`, `os.modules.json`, `sound.modules.json`, `project-apps.json`, `pi.node.json` | `server.py:513` |
| System files read | `system/builder.tasks.json`, `apk.gcode.json`, `bench.programs.json`, `documents.json`, `pipeline.json`, `documents.ledger.json` | `osapi/context.py:183` |
| Env switch words | a switch is on unless the value is empty, `0`, `false`, `no` or `off` | `osapi/context.py:66` |
| Relay limits | `/discovery/` 20 s; `/manager/` 20 s, event stream 45 s; `endpoints` 2 s and `stack-containers` 10 s, 4 MiB | `osapi/routes_discovery.py:28`, `routes_manager.py:58` |

`GET /api/netbox/config` returns the NetBox address and the NetBox token to the browser (`osapi/routes_network.py:46`). A read through the gateway needs no credential.

## Additions: container and configuration

| Contract | Value | Kept at |
|---|---|---|
| Container | `Portal-OsApi`, image `portal-os-api:local`, user `apkos` (uid 10001), `EXPOSE 8080` | `Docker/docker-compose.yml`, `Docker/Dockerfile` |
| Command | `server.py --host 0.0.0.0 --port 8080 --no-tls --no-browser` | `Docker/Dockerfile` |
| Image paths | `/srv/os-api`, `/srv/portal/{OS,FrontEnd,Instruments}`, `/data/{artifacts,gantt,captures,decorations}` | `Docker/Dockerfile` |
| Contract pin | the image build stops when `apkaudio_contracts` is not `[contracts] version` | `Docker/Dockerfile` |
| Container URLs | `APKOS_DOCKTOR_URL` defaults to `http://host.docker.internal:8766` and `APK_DISCOVERY_ORIGIN` to `:8120` there | `Docker/docker-compose.yml` |
| Host overlay | `APKOS_BROKER_HOST=host.docker.internal` | `Docker/docker-compose.host.yml` |
| `[bench_asker] page.<Page>` | `Family:Read+Read[, Family:Read]` | `SRC/config.ini`, `SRC/bench_asker.py:96` |
| `APKOS_BENCH_ASKER_<KEY>` | overrides one `[bench_asker]` key | `SRC/bench_asker.py:80` |
| Test-bench input | `test-bench/incoming/open/<page>` (not retained), `test-bench/Device/<group>/Control/<name>` (retained presses are ignored; `{value}` or a bare value) | `SRC/bench_asker.py:300` |
| All-off write | `visa/Device/<Family>/<Model>/<Dev>/Write`, not retained, 60 s life | `SRC/bench_all_off.py:54` |

## Audit coverage

Read line by line (comments and docstrings removed): all `SRC/osapi/routes_*.py`, `SRC/osapi/context.py`, `SRC/server.py`, `SRC/bus.py`, `SRC/os_topics.py`.

Also read: `Docker/Dockerfile`, both compose files, `SRC/config.ini`, `SRC/bench_all_off.py`, the first part of `SRC/bench_asker.py`.

Not read in this audit: the other `SRC/*.py` modules, `SRC/osapi/` modules that are not listed above, `SRC/instrument_page/`, `SRC/gui_certificate/`, the `*_test.py` files, `SRC/check.sh`. Entries above that cite those files come from earlier passes and were not checked again.
