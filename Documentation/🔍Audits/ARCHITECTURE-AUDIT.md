# 🔍 Architecture audit — WEB.OsApi (2026-10-30)

Audited against the APK.audio multi-repo architecture standard: coupling, boundaries, duplication, contracts.
← [Audits](INDEX.md) · Improvements: [🛣Roadmap/IMPROVEMENTS.md](../%F0%9F%9B%A3Roadmap/IMPROVEMENTS.md)

## Bounded context
The OS shell's HTTP API (`Portal-OsApi`, :8080 on the bridge, behind the gateway): display registry, frame trees, file/fs listing, document filing, instrument command surface, machine commands, device groups, NetBox config, plus host-side tasks (discovery sweep, hour chime, netgear-cli runs) switched off in the container. Python 3.12 stdlib + `paho-mqtt`; ~11,500 lines — `SRC/server.py` was 5,650 and is ~1,000 since the remediation (the rest is `SRC/osapi/`).

Sampled: `Docker/` (all three files), `SRC/server.py` (docstring, route table in `do_GET`/`do_POST`, NetBox and topic constants), `SRC/config.ini`, every module's MQTT client construction and topic constants, `netgear_switches.py` (binary lookup), `discovery_sweep.py` (subprocess calls), `bus_readings.py`, the three `*_test.py` files. Domain logic of `hour_chime.py` and `instrument_page.py` was not read in depth.

## Context map
| Talks to | How (topic / endpoint / file / import) | Relationship |
|---|---|---|
| POD.THIN/OS | Dockerfile `COPY PODS/POD.THIN/OS` (house rule: OS baked in); walked and written (`system/`, `Artifacts/`) | Shared Kernel (by design) |
| POD.THICK/INSTRUMENTS | Dockerfile `COPY PODS/POD.THICK/INSTRUMENTS` (house rule) | Shared Kernel (by design) |
| POD.THICK/DATA/DATA.NTP | Dockerfile `COPY …/DATA.NTP/SRC/CLOCK.NTP.json` at its checkout path, served by `/api/os/file` to the OS NTP tab (DA-04) | Conformist (one file, read as declared) |
| POD.THICK/DATA/DATA.PI | Dockerfile `COPY …/DATA.PI/SRC` at its checkout path, walked by `/api/os/fs` + `/api/os/file` for the OS Pi Node window (DA-04) | Conformist (read as declared) |
| WEB.Frontend-Assets | Dockerfile `COPY …/SRC/FrontEnd`; walked for the engine script list and frame host; served at `/engine/*`, `/FrontEnd/*` | Shared Kernel (by design, as OS) |
| Root `contracts/python` | pip-installed in the image, pinned to `config.ini [contracts] version`; `os_topics.py` builds every topic from it, `bus.py` takes `broker_auth` | Published Language (versioned) |
| PLUGIN.NETGEAR | runs an installed `netgear-cli` (env / config / `PATH` / `$CARGO_HOME/bin`) for the one confirmed write | Customer–Supplier (installed CLI) |
| Root `.apk.scripts/` | `discovery_sweep.py` runs `build_simulation_model.py`, `build_schematic_archive.py` — host-only, by design | Customer (script by path, host-only) |
| Softapps (NETWORK.Switch) | config folder probed (`…/NETWORK.Switch/SWITCH`), or `APKOS_SWITCH_APP_ROOT` | Conformist |
| MQTT bus | `bus.py` (one adapter); topics from `os_topics.py` | Published Language |
| DockTor | `/manager/*` relayed to `APK_MANAGER_ORIGIN` | Customer–Supplier |
| NetBox | `/api/netbox` returns `NETBOX_URL` and the read token to the browser | Open Host (pass-through, by design) |
| WebPortal gateway / Storage-Portal | answers `/api/os/*`; no published port | Supplier |

## Scorecard
| Category | Score (0–3) | Finding |
|---|---|---|
| Coupling & Cohesion | 3 | `server.py` is split into `SRC/osapi/` (16 domain modules, 9 route modules behind `osapi/routing.py`). The trees the image copies (OS, INSTRUMENTS, FrontEnd) are baked by design; contracts are a pinned, installed package; `netgear-cli` is an installed binary. |
| Boundary Integrity | 3 | One MQTT adapter (`bus.py`); `/api/fs`, `/api/file`, `/repo/*` and the NetBox pass-through are kept by design with the reason in ARCHITECTURE.md. |
| Duplication Control | 3 | Every topic built in `os_topics.py` from `apkaudio_contracts`; `sanitize_segment` is the contract's; no paho set-up outside `bus.py` (both held by `bus_test.py`). Six families still built on the contract ROOT pending their declaration in contracts. |
| Testing & Contracts | 3 | `http_routes_test.py` exercises the HTTP surface over a fixture tree with no broker; `./check.sh` is the one command (no CI by design). |
| Change management | 3 | Canonical spellings declared (ARCHITECTURE.md "Route spellings"); aliases answer with `Deprecation` / `Sunset: 2027-04-30` / `Link`. |
Score key: 3 meets the standard · 2 minor gaps · 1 significant gaps · 0 absent / violated.

## Findings
1. **Good — honest container scope.** [Docker/Dockerfile](../../Docker/Dockerfile) switches off the host tasks (`APKOS_NO_SWEEP/NETGEAR/CHIME`), runs as uid 10001, publishes no port and documents why OS is a writable copy (PLAN-3421.01). Config tunables live in [SRC/config.ini](../../SRC/config.ini).
2. **Good — NetBox write token no longer leaks.** `SRC/osapi/routes_network.py` (`get_netbox`) returns only the env read token, with the history of the committed-token bug in the comment.
3. **Open — needs owner: install `netgear-cli` on the bench host.** The confirmed `set` write now runs an *installed* `netgear-cli` (`APKOS_NETGEAR_CLI`, `config.ini [netgear] cli`, `PATH`, `$CARGO_HOME/bin`). This bench has it only in the cargo target folder, so until `cargo install --path PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR/SRC/apkaudio-netgear` is run (or `APKOS_NETGEAR_CLI` is set) the write answers "netgear-cli is not installed" with that command. Reads are unaffected (they come off the bus).
4. **Waiting on MANAGER.Docktor (handoff filed): `/api/endpoints` from the container.** The relay is in place and tested, but Portal-OsApi is on a bridge and DockTor listens on host loopback only, so the container answers 503 until DockTor adds its read-only labels listener on the host's docker0 address (`host.docker.internal:8766`, the compose default). A hand-run server on the host reaches `127.0.0.1:8765` today.

Everything else this audit found is delivered or kept by design — see [🌍Publishing/DELIVERY.md](../%F0%9F%8C%8DPublishing/DELIVERY.md), "Delivered from the 2026-10-30 audit".
