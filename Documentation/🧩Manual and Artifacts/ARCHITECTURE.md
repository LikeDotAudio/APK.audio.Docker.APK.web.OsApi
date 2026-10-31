# Architecture — WEB.OsApi

How to use it and how it works inside. The README has the route table additions, the helper
table and the run commands; this page is the flow.

← [Wiki home](../README.md)

## Entry points

| Entry | What |
|---|---|
| `python3 SRC/server.py [--port 8080] [--host 127.0.0.1] [--no-tls] [--no-sweep] [--no-chime]` | the HTTP server (`ThreadingHTTPServer` + `ApkOsHandler`) |
| `python3 SRC/server.py --snapshot` | write the static snapshots under `OS/system/` (`displays.json`, `project-apps.json`, `trees/*.json`, `os.modules.json`, …) and exit — what `WEB.Frontend-Assets/.apk.scripts/build_os_manifests.py` runs before every deploy |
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
browser ─▶ Traffic-Router ─▶ ApkOsHandler.do_GET/POST/PUT/DELETE  (server.py:4223)
             /api/os/x ≡ /api/x
             ├─ displays, trees, apps, modules ─▶ list_displays(), walk_tree(), walk_project(), os_modules()
             ├─ devices, instruments           ─▶ device_names, device_panels, instrument_page, device_groups
             ├─ network, netgear               ─▶ bus_readings (PLUGIN.PING / PLUGIN.NETGEAR off the bus),
             │                                    netgear_switches (inventory; the one logged write)
             ├─ builder/jobs                   ─▶ build commands (Popen, server.py:1875)
             └─ fs, documents, big-picture, GANTT PUT
```

## The bus

paho-mqtt 2.x against `APKOS_BROKER_HOST`/`APKOS_BROKER_PORT` (`bus_readings.py` also takes `APK_MQTT_USERNAME`/`APK_MQTT_PASSWORD`).

| Direction | Topic | Owner |
|---|---|---|
| reads | `APK.audio/System/Protocols/ping/Device/{ip}` | `bus_readings.py` |
| reads | `APK.audio/System/Protocols/netgear/Device/{host}/{leaf}` (retained) | `bus_readings.py` |
| reads | `APK.audio/System/Gui/Panels/<device>` (retained) | `device_panels.py` |
| writes | `APK.audio/System/DeviceGroups/State`, reads `/Command` | `device_groups.py` |
| writes | `APK.audio/System/HourChime/State`, `/Struck` | `hour_chime.py` (off in the image) |
| writes | `APK.audio/System/BareMetal/NETWORK/{node}/announce` | `discovery_sweep.py` (off in the image) |
| writes | `APK.audio/System/CapturePoints/Poke`, `…/Capture/Filed`, `…/Writes`, device command topics | `server.py` |

## Host threads (bare metal only)

`discovery_sweep` (capture points derived and checked), `hour_chime`, and `netgear-cli set` with its
`ip -j addr` preflight. Each is switched by an `APKOS_NO_*` variable (`env_switched_off()`); the image
sets all three. They stay host-side by design (owner, 2026-10-30): the switch write is human-confirmed
and logged, and the plugin API stays read-only; the builders run where a checkout is.
`/api/time`'s `sync` is no longer a host call: `clock_discipline()` reads PLUGIN.MACHINE's retained
`…/MonitorProbes/+/+/incoming/detail` `clock` block for this process's own kernel `boot_id`
(`bus_readings.py`, `BusReadings.machine_clock`), unknown when none is fresher than `CLOCK_FRESH_S`.

## Files

`SRC/server.py` (routes, registry, builder, snapshots), `os_roots.py`, `bus_readings.py`,
`device_names.py`, `device_panels.py` (+ `device_panels_test.py`), `device_groups.py`,
`instrument_page.py` + `config.ini`, `discovery_sweep.py`, `network_candidates.py`,
`netgear_switches.py`, `hour_chime.py`.
