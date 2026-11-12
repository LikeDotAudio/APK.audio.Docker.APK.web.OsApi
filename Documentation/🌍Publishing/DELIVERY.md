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
root): `SRC/` → `/srv/os-api`; root `contracts/python` pip-installed as `apkaudio_contracts`,
**pinned** (the build stops unless its `CONTRACT_VERSION` equals `SRC/config.ini` `[contracts]
version`); and three trees from other repos, baked by design (ARCHITECTURE.md "Kept by design") —
`PODS/POD.THIN/OS` → `/srv/portal/OS`, `WEB.Frontend-Assets/SRC/FrontEnd` → `/srv/portal/FrontEnd`,
`PODS/POD.THICK/INSTRUMENTS` → `/srv/portal/Instruments`; plus one file, DATA.NTP's
`SRC/CLOCK.NTP.json`, at its checkout path under `/srv/portal/PODS/…` (the image's repo root), for the
OS NTP clock tab's `/api/os/file` read (DA-04), and DATA.PI's `SRC/` the same way for the OS Pi Node
window's `/api/os/fs` + `/api/os/file` walk. So an edit to **this repo, the OS, the
widget engine, INSTRUMENTS, CLOCK.NTP.json or DATA.PI** reaches a bench only after `up-stack.sh WEB.OsApi`. Runs as
`apkos` (uid 10001); volumes `apkaudio_os-artifacts` (`/data/artifacts`) and `apkaudio_os-gantt`
(`/data/gantt`). No published port.

## Tests and checks (by hand)

| Command | Checked 2026-10-30 |
|---|---|
| `SRC/check.sh` | `py_compile` of `SRC/*.py` and `SRC/osapi/*.py`, then `pytest` over `SRC/` — 90 passed |
| `python3 -m pytest SRC/http_routes_test.py` | the HTTP contract: a real `ApkOsHandler` on an ephemeral port over a fixture portal, no broker — 31 passed |
| `docker build -f PODS/POD.THIN/WEB.OsApi/Docker/Dockerfile .` (from the monorepo root) | builds; prints `apkaudio_contracts 0.2.0 (pinned)`; the image answered `/api/os/displays`, `/api/os/modules`, `/api/os/tree`, `/api/instrument/api`, `/api/os/devices` with `--network none` |
| `python3 SRC/server.py --help` | the cheap import check; prints usage |
| monorepo smoke | [SMOKE.md](../%F0%9F%A7%A9Manual%20and%20Artifacts/SMOKE.md) |

## Source

https://github.com/LikeDotAudio/APK.audio.Docker.APK.web.OsApi — a submodule at
`PODS/POD.THIN/WEB.OsApi`, pushed by the monorepo's `.apk.scripts/deploy_all.py`.

## Not automated

No CI in this repo (no `.github/`), on purpose: `SRC/check.sh` is the one command, run by hand
before a push (the monorepo's checks run the same way). Nothing rebuilds `Portal-OsApi` on a
push; bare-metal runs are started by hand; the snapshot step runs only inside a deploy or by hand.

## Delivered 2026-11-06: Certify — one command, on this unit, over and over

- **A 4th button per command on the instrument page** (`/api/instrument/gui`, `instrument_page.py`):
  Send Fast · Send Long · Loop · **Certify**. It runs one try of the GUI certificate's own test of
  that command on this unit and keeps trying until Stop (one loop at a time, shared with Loop);
  failing tries are tallied by cause, and hovering the reply shows the try's steps.
- **`POST /api/instrument/certify`** `{protocol, resource, model, family, verb, command}` →
  `gui_certificate.certify_command`: a get asked alone and parsed as the SDK says; a set taken to
  the unit's own MIN and MAX, read back and put back, with every output state switched off first
  and restored after (as in the sweep); a do only on the `run_actions` allowlist. The error queue
  is drained before each try and must read 0 after it. Through the recorder's gate (ROAD-3558).
- **Every try is kept** — `command_tries` in the certificate book; the reply carries the unit's
  record for that command (`{pass: n, fail: n, …}`).
- **Checked 2026-11-06** on the bench 33210A (`TCPIP0::44.44.44.172::5025::SOCKET`):
  `Get_Am_Depth` pass; `Set_Burst_Phase` −360 … 360 from the unit, pass, put back to 0;
  `Do_Calibration_Secure_Code` withheld, never sent. `gui_certificate_test.py`
  `CertifyOneCommandTest` — 6 tests. Commit `e4b35cc`.
- **Status, Certify All, and a deadline** (same day): each row shows its certificate status on
  this unit (✓ certified / ✗ failed / ⏱ timed out / never, with passes of tries; hover for why and
  when), read from `GET /api/instrument/certify?protocol=&resource=&model=` (`Book.record`). A
  summary line heads the commands with **CERTIFY ALL LEFT**; each group has **CERTIFY ALL** beside
  SEND ALL — one try per command, one at a time, skipping the ones already certified (Shift-click
  redoes them). Every try has a deadline (`config.ini [instrument] certify_reply_s = 8` per ask,
  `certify_try_s = 45` per try, under the gateway's 60 s): a unit that does not answer ends the try
  as `timeout` instead of `…`, and what the try moved is still written back.

## Delivered 2026-11-06: big-picture@2 — the Big Picture filed as IFC (ROAD-3598 answer 12)

- **`/api/v2/big-picture`** (`osapi/big_picture.py`, `routes_documents.py`) — GET answers
  `{schema: 'cad.like.audio/big-picture@2', ifc, digest, exists, saved_at, bytes}`; POST takes
  `{schema, ifc, base}`: at most 4 MB (413), the digest compare-and-swap (409), written byte for byte
  (temp file + rename) and read back. The record is `big-picture.ifc` beside the old JSON file
  (`APKOS_BIG_PICTURE_IFC_FILE`, on the os-artifacts volume in the image).
- **`validate_big_picture_ifc`** — the group tree checked ON THE IFC (`osapi/big_picture_ifc.py`): one
  IfcRelAssignsToGroup / IfcRelAggregates owner per occurrence, one parent per APK_SchematicGroup,
  no cycles; then the projected sheet is held to `validate_big_picture`. Also refused: not STEP,
  not IFC4X3_ADD2, not one IfcProject, not the CAD's `APK_CadSession`. Stdlib only: `osapi/step.py`
  is a copy of DATABASE.server.BIM `bim/ifc_read.py`'s STEP reader, and `big_picture_ifc_test.py`
  fails when the two differ.
- **big-picture@1 read-only** — GET `/api/v1/big-picture` (≡ `/api/big-picture`, `/api/os/v1/…`)
  answers the IFC record projected to the v1 JSON sheet (the work orders read the same projection), or
  the old JSON file before anything is filed as IFC, with Deprecation / Sunset / Link headers; POST
  answers 410 and writes nothing. **Removed on 2027-01-01** (`BIG_PICTURE_V1_REMOVAL`).
- Verified: `SRC/check.sh` (the CAD's `contract/big-picture@2/samples.json` posted, read back byte for
  byte, 409, 400 on a broken tree and a non-STEP body, 413, v1 410 + headers); the sample's STEP passes
  IfcOpenShell validate(express_rules) with 0 errors; live after `up-stack.sh WEB.OsApi`.

## Delivered 2026-11-04: recording setups — name, purpose, settings, units (ROAD-3508)

- A device recording readings is asked, on the Recording display, what to name it, what it is
  being used for (or "no test yet"), what it is set to and each reading's unit; kept timestamped
  in `setups.sqlite` beside the recorder's database (`/api/os/captures/{asks,setup,setups}`).
- Reaches the bench after `up-stack.sh WEB.OsApi` (the routes) and `up-stack.sh WEB.Frontend-Assets`
  (the OS page). Verified by `capture_setups_test.py` (5) and the HTTP round trip.

## Delivered 2026-11-04: screens per device, and the recorder closes ROAD-3508

- The Shooter asks each scope for its screen on the owner's 60→1 s ladder with a congestion
  window; pictures are deduplicated by hash. Measured: the 54641D's library `:DISPlay:DATA?`
  answers -250; `:DISPlay:DATA? TIFF, SCReen` returns the screen, set per model in
  `[captures] screen_models` (the family donor table cannot carry it). `screen_image.py` serves a
  TIFF as PNG (`?as=png`). Verified: both 54641Ds climbing the ladder, their screens drawn in
  Recording (512×349).

## Delivered 2026-11-04: the capture recorder (ROAD-3508)

- Every live device read, each device's whole rig when it changed, and attention on a dead
  transition, kept in `/data/captures/captures.sqlite` (new volume `apkaudio_os-captures`),
  served at `/api/os/captures*`, broadcast on `System/Captures/{Rig,Attention}/<device>`.
- Verified on the bench: 1,741 devices recorded, 3 instruments' rigs broadcast, the PlayStation's
  `unresponsive` raised once (and not again after a restart); 16 recorder tests, 32 route tests.

## Delivered 2026-10-31: portable file names (no `:` `|` or case twins)

- The monorepo now checks out on Windows and macOS: no tracked name holds `<>:"|?*`, a trailing dot or space, a device name or a case-only twin. Colon folders became dot folders (the POD.x convention).
- Paths named in `devices.py` / `routes_manager.py` follow (`K8.runner.py`, `APK.audio.mount.sh`, `Discovery.ChromeCast`).
- Reaching a running node needs `up-stack.sh WEB.OsApi` (the image still carries the old names until rebuilt).

## Delivered from the 2026-10-30 audit
- **`netgear-cli` installed on the bench host** — `cargo install --path PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR/SRC/apkaudio-netgear` (2026-10-31, owner's go-ahead); `netgear_switches.cli_binary()` resolves `~/.cargo/bin/netgear-cli` for the host-run OsApi (the switch write is host-side by design, see `Docker/docker-compose.yml:17`).
- **Host firewall for the endpoints relay — done and verified (2026-10-31).** The owner added `ufw allow in on br-d9a9540c8106 from 172.22.0.0/16 to 172.17.0.1 port 8766 proto tcp`; `GET /api/os/endpoints` through the gateway now answers 200 with DockTor's label-driven endpoint list (NMOS.Server reads it).
- **Host firewall for the Discovery Engine relay — done and verified (2026-10-31).** `/discovery/*` (osapi/routes_discovery.py) reaches the engine on the host's `:8120`, which a bridge cannot reach by default. The owner added `ufw allow in on br-d9a9540c8106 from 172.22.0.0/16 to 172.17.0.1 port 8120 proto tcp`. Through the gateway, `https://apk.local/discovery/` answers 200 with the engine's page and `/discovery/api/status` with its JSON; the OS window is `OS/Discovery Engine` (group Discovery, subGroup Engine). A new bench needs the same rule, with its own bridge name and subnet.

- **One MQTT adapter** — `SRC/bus.py` builds every paho client (VERSION2 with the 1.x fallback,
  credentials by the contract's `broker_auth`, an explicit pair for the operator, MQTT 5 on
  request) and every one-shot publish; `bus_readings.py`, `device_panels.py`, `instrument_page.py`,
  `machine_command.py`, `device_groups.py`, `discovery_sweep.py`, `hour_chime.py` and the four
  publishers that were in `server.py` route through it. `bus_test.py` fails if any other module
  imports paho. Verified by `SRC/check.sh` and the golden route comparison below.
- **Topics and `sanitize_segment` from apkaudio_contracts** — `SRC/os_topics.py` builds every topic
  from the contracts (`families.topic` / `wildcard` for `protocols`, `capturePointPoke`, `gui`;
  `device_incoming` for the MonitorProbes filter; `segments.sanitize_segment` replaces
  `bus_readings.py`'s copy). The six families the contract does not declare yet are built on its
  ROOT in that one file (handoff to contracts filed). `bus_test.py` fails on any `'APK.audio/…'`
  literal outside `os_topics.py` and holds `sanitize_segment` to the Rust vectors.
- **server.py split into `SRC/osapi/`** — 16 domain modules (`context`, `displays`, `clock`,
  `shell_manifests`, `instruments`, `builder`, `bench`, `big_picture`, `documents`, `fs`,
  `pipeline`, `apps`, `capture_points`, `announce`, `devices`, `protocols`) cut by server.py's own
  section headers, and the `do_GET`/`do_POST`/`do_DELETE` chains turned into registered routes in
  `osapi/routing.py` + nine `routes_*` modules (bodies unchanged). `server.py` is 1,000 lines:
  the handler, the search index (kept there because `OS/Footer/search/rank-results.test.js`
  reads it), snapshots, TLS, `main()`; it still exports every name `build_os_manifests.py`
  reads. Verified: every route answered byte-identically before and after (a 107-request golden
  diff of HEAD vs the working tree over the live trees; the only difference is the new
  deprecation header on the four alias spellings), `py_compile`, `pytest`, `docker build`.
- **HTTP contract tests + one check command** — `SRC/http_routes_test.py` (31 tests with the round-2 additions: displays,
  `/api/os` fold, modules order, tree / `content=0`, frame, devices, instrument API and aliases,
  health, time, 404s, HEAD, fs/file roots, manager redirect, the POST guards, PUT, DELETE, the
  names `build_os_manifests.py` reads, every documented route registered) plus `bus_test.py` and
  `netgear_cli_test.py`; `SRC/check.sh` runs them all. No CI added (no workflow in this repo; the
  check is the single local command).
- **Contracts consumed as a pinned package** — the image pip-installs `contracts/python` and stops
  the build unless its version equals `SRC/config.ini` `[contracts] version` (0.2.0); checkouts
  are held to the same pin by `bus_test.py`. Verified by `docker build`.
- **FrontEnd (and OS, INSTRUMENTS) copied from the monorepo root** — Kept by design: server.py
  walks these trees (scripts, frames, frame host, api.json) and writes OS/system, so it needs a
  whole copy, which is why the build context is the monorepo root (ARCHITECTURE.md "Kept by
  design"; root memory "OS baked into two images", "INSTRUMENTS baked into OsApi").
- **netgear-cli is an installed binary** — `netgear_switches.cli_binary()` no longer runs
  `cargo metadata` against PLUGIN.NETGEAR's crate or looks in its target folder: it takes
  `APKOS_NETGEAR_CLI` / `config.ini [netgear] cli`, then `PATH`, then `$CARGO_HOME/bin` (where
  `cargo install --path PODS/POD.THICK/PLUGINS/PLUGIN.NETGEAR/SRC/apkaudio-netgear` puts it), and
  says how to install it when it is missing. Only the human-confirmed `set` write uses it.
  Verified by `netgear_cli_test.py`. A bench that only ever built it with `cargo build` needs that
  one `cargo install` (or `APKOS_NETGEAR_CLI=<repo>/target/release/netgear-cli`).
- **Route spellings declared** — canonical `/api/instrument/…`; `/api/instruments…`,
  `/api/instrument`, `/api/device/api` and `/api/device/<model>…` still answer but carry
  `Deprecation: true`, `Sunset: Fri, 30 Apr 2027 00:00:00 GMT` and a `Link` to the canonical
  route (`osapi/routing.py`, `routes_instruments.py`). `/api/x` ≡ `/api/os/x` — Kept by design:
  the fold is how the gateway routes the shell's API here, and a hand-run server answers the same
  URLs (ARCHITECTURE.md "Route spellings"). Verified by `http_routes_test.py`.
- **Root `.apk.scripts` builders run by the sweep** — Kept by design: host-only
  (`APKOS_NO_SWEEP=1` in the image, owner 2026-10-30); they rewrite the checkout's capture-point
  panels, so they run where a checkout is.
- **Filesystem as API (`/repo/*`, `/api/fs`, `/api/file`)** — Kept by design: the Folder Navigator
  is a file browser, and apk.audio *is* the repository, so repository paths are the live site's
  URLs; `safe_join` holds every root (ARCHITECTURE.md "Kept by design"). The switch app's path
  probe was also wrong — its first candidate `…/NETWORKING/SWITCH` never existed, so every
  checkout read an empty inventory; it now probes `…/NETWORK.Switch/SWITCH` first and takes
  `APKOS_SWITCH_APP_ROOT`.
- **NetBox URL / read token passed through** — Kept by design: the browser talks to NetBox
  directly and only the environment's read token is returned (audit finding 2).
- **WB-04 broker credentials on every session** (from the SDK/contracts audit) — every session
  and one-shot publish goes through `SRC/bus.py`, which applies `APK_MQTT_USERNAME` /
  `APK_MQTT_PASSWORD` by the contract's `broker_auth` (the hour chime's client included; `auth=`
  on every `publish.single/multiple`), and `Docker/docker-compose.yml` now passes both through.
  Verified by `bus_test.py` (`auth` asserted on both one-shot publishers).
- **`/api/v1/big-picture`** (S06 handoff, for EDITORS.CAD.Like.audio) — GET and POST answer at
  `/api/v1/big-picture` (and `/api/os/v1/…`) with the same handlers as the legacy
  `/api/big-picture`; the CAD's new `schema: 'cad.like.audio/big-picture@1'` field on a POST is
  accepted and ignored. `http_routes_test.py` validates the CAD's `contract/big-picture@1/samples.json`
  sheets with `validate_big_picture` and checks read / saved / 409 conflict / 400 refused against
  the required fields of `big-picture.schema.json`, on all three spellings.
- **`v: 1` in `/api/time`** (S09 handoff, for TIME.nrc) — `osapi.clock.server_time()` carries
  `'v': 1`; tested in `http_routes_test.py`. The import path `osapi.clock.server_time` (and
  `server.server_time`) both resolve.
- **`"menu": false` hides a Softapp** (S12 handoff, for VISUALIZER.Graphing) — `walk_project()`
  (`osapi/apps.py`) returns nothing for a folder whose own `display.json` says `"menu": false`,
  so a retired app's build marker no longer lists it; `/api/apps` drops VISUALIZER.Graphing.
  Tested with a fixture. The committed `OS/system/project-apps.json` snapshot changes on the next
  regeneration (the OS repo's to commit).
- **NetBox address not restated** (W07 handoff, for DATABASE.server.NETBOX) — `/api/netbox` returns
  `address: null` when `NETBOX_URL` is unset instead of a copied `http://127.0.0.1:8082`;
  `netbox-client.js` already falls back to its own default on a null address. Tested.
- **`build_os_manifests.py` adopted** (W09 handoff) — `SRC/build_os_manifests.py` writes / checks
  the OS's `system/*.json` snapshots by importing this folder's `server` directly (roots from
  `os_roots`); `--check` gives the same answer as the Frontend-Assets copy. Handoff back to W09 to
  drop its copy and call this one. Tested by `build_os_manifests_test.py`.
- **PLUGIN.NETGEAR's serial-keyed tree** (P03 handoff, for PLUGIN.NETGEAR IMPROVEMENTS #1/#2) —
  `bus_readings.py` keys netgear leaves by the envelope's `host` (topics are now
  `…/netgear/Device/<serial>/<leaf>`) and clears a key by its topic; `netgear_switches.py`
  answers netgear-cli's shape from `device-vendor`, `poe-vendor`, `neighbors-vendor` (the
  `device`/`poe`/`neighbors` leaves carry APK documents now). Verified by `netgear_bus_test.py`,
  which also checks every leaf read is one the agent's `LEAVES` publishes.
- **`netgear-cli set` → a bus write** (P03 handoff, for PLUGIN.NETGEAR IMPROVEMENTS #3) — Kept by
  design: the owner settled (2026-10-30, LOOSE-web-osapi-server) that the switch write stays
  host-side and human-confirmed and that netgear-agent stays read-only; it has no
  `outgoing/command` handler. The fallback the handoff names is kept instead: `COMMANDS` and
  `run_cli()`'s read / set argv are held to PLUGIN.NETGEAR's
  `tests/fixtures/osapi_cli_contract.json` by `netgear_bus_test.py` (`CliContract`).
- **Contract topic families adopted** (W01 landed them; our handoff closed) — `os_topics.py` builds
  DeviceGroups State/Command, HourChime State/Struck, Capture/Filed, Writes, Gui/Panels and
  `BareMetal/NETWORK/<node>/announce` with `families.topic`/`wildcard`; nothing is spelled on ROOT
  any more. A node id the contract refuses is skipped with a warning, not published. Verified by
  `bus_test.py` (every value unchanged).
- **`GET /api/bim/parts`** (S06 handoff, optional, for EDITORS.Acoustic.Like.audio SDK WS-04) —
  serves `OS/BIM/parts.json` read-only (503 when missing), so a softapp names a route instead of
  the OS file path. Tested in `http_routes_test.py`.
- **NETWORK.Switch: the vendor list in `GET /api/netgear/switches`** (P07 handoff, for NETWORK.Switch
  IMPROVEMENTS #2) — the inventory answers `{"switches": [...], "vendors": ["netgear", "trendnet"]}`
  (`netgear_switches.VENDORS`), so the switch app adopts the server's list instead of reading this
  module's source. Tested in `netgear_bus_test.py`. NETWORK.Switch re-records its
  `test/fixtures/api_netgear_switches.json` from Portal-OsApi once this ships (its side).
- **NETWORK.Switch: routes keyed by serial / MAC** (P07 handoff, IMPROVEMENTS #4) — every row carries
  `key` (serial, else MAC, else the minted `id`); `/api/netgear/switches/<key>/<verb>`, `…/set` and
  `DELETE …/<key>` find the row by serial, by MAC in any separators or case, or by `id` as the legacy
  alias. Tested.
- **NETWORK.Switch: the push log out of the tracked tree** (P07 handoff, IMPROVEMENTS #7) — a
  confirmed write is logged to `$APKAUDIO_LOG_DIR/netgear-pushlog.json` (default the checkout's
  gitignored `Documentation/LOGS/Portal-OsApi/`, the folder `machine_command.py` logs to;
  `APKOS_NETGEAR_PUSHLOG` overrides), each entry with its `switch_key`. The tracked
  `NETWORK.Switch/SWITCH/config/pushlog.json` is only read, as the seed, until something is pushed
  from here. Tested (the seed is unchanged after a push).
- **INSTRUMENTS `families.json` reader** (P05 handoff, for INSTRUMENTS IMPROVEMENTS #4) —
  `os_roots.family_directory()` / `family_name()` look a family up in the library's `families.json`
  (version 1; cached on its mtime), with the prefix rule kept only as the fallback for a tree
  without the file. `contracts_test.py` checks a fixture library, the fallback, and that the real
  library resolves every family it declares.
- **DATA.NETWORK announce contract** (P06 handoff, for DATA.NETWORK IMPROVEMENTS #1) —
  `contracts_test.py` holds `os_topics.candidate_topic()` (built with
  `families.topic('bareMetal', target='NETWORK', …)`) to `NETWORK.json`'s
  `blocks.Identity.fields.topic.lbl`, and a `network_candidates.candidates()` row's keys to its
  `payload.fields` (identical today).
- **`GET /api/endpoints` — the bench port list, relayed from DockTor** (owner decision, 2026-10-30) —
  a thin read-only relay of exactly one URL, `$APKOS_DOCKTOR_URL/api/endpoints/labels`
  (MANAGER.Docktor 42624f8; default `http://127.0.0.1:8765`), 2 s timeout, 503
  `{"error": "docktor unreachable"}` when it is down; no path, query or method is passed through
  (`osapi/routes_manager.py`). Tested against a stub DockTor (`endpoints_relay_test.py`).
  **In the container it cannot answer yet:** Portal-OsApi is on the `apk-audio_default` bridge and
  DockTor binds host loopback only (on purpose — its API stops the bench, unauthenticated), so the
  compose points the relay at `http://host.docker.internal:8766` (`extra_hosts: host-gateway`), a
  separate read-only listener for that one route that MANAGER.Docktor has been asked to add
  (handoff to W06). Until then the container's answer is the 503.

## Delivered 2026-11-11 – 2026-11-12

From this repository's own commits (the commit message is the record):

- Certificates: a try with no answer keeps the last real one (ROAD-3615); every command certified on the page unlocks the panel, and the page says which rule did (ROAD-3608) (`f57bed1`)
- ROAD-3622: the BIM library snapshot carries the icon-size fader (apk-icon-size.js beside library.html) (`dc24c0e`)
- Certify and the instrument page match their own /Reply by id, not by command text (ROAD-3616) (`79ea647`)
- Decorations: every save is appended to decorations.csv (at, iso, action, text, emoji, note) beside the store; GET /api/decorations/log (?format=csv); words typed into the emoji box are kept as the note, not refused (`d9ed4d9`)
- 🐞 Retry with debug: POST /api/os/captures/red-flags/retry {id} (`8616d9a`)
- Certify: a clear round while the OS API restarts reads 'the OS API did not answer (HTTP n, restarting?)', not a SyntaxError about '<'; a later clear that works settles 'last reset' (`fdccb6e`)
- Failures first: every failed command is a red-flag ticket AND an error log line; ⬇ Failures report and per-run 'download failures' on the instrument page (`8379db3`)
- ROAD-3686: routes_record.py builds RECORD_TOPIC from os_topics (CAPTURE_RECORD), not a literal root (`9752965`)
- Instrument page: light green when the unit is approved (its panel unlocked — certificate, every command's passing try, or declaration) (`59b0143`)
- ROAD-3682: [contracts] version 2.4.0 — follows the contracts bump (report contract, DeviceRecord.services) (`00bb7f2`)
- test(capture_store): the gate's vectors carry correlation_id too (ROAD-3684) (`ade0e14`)
- Certify makes a command's own prerequisite first (arg.before, e.g. PWM:DEViation:DCYCle under FUNCtion PULSe) and puts it back; a failures report finds every ticket of the unit in any resource spelling (`aa9b0b7`)
- OsApi reports through the SDK: every error reply carries a catalogue code; 5xx and warnings are LogLines (ROAD-3695 step 5) (`b89170e`)
- builder: every job output line and the job's end are LogLines (ROAD-3695 step 8) (`1d52892`)
- bench_asker: Tests pages ask their units while open, one plain qualified query at a time; Power controls through the gate (ROAD-3674/3675/3676) (`6d485a3`)
- A full pass is every command it ran passing: commands withheld by policy (calibration, security, comms, files, memory, actions a certificate never takes) no longer hold a certificate at PARTIAL or keep the tries rule from unlocking (`c99a5f5`)
- Instrument page: CLEAR FAILURES and a 'never certified' button (`f831b76`)
- Certify: CALCulate, a child :FORMat, DELay and <arg names> no longer read as CAL/FORM/DEL/SEC — the 4263A's parameter pair and its six rigs were withheld for good (`377d8ed`)
- red flags: a flag PLUGIN.VISA blames on the gateway is one visa/gateway/<host> ticket (ROAD-3732) (`8234239`)
- Certify: a fetch with no fresh reading (-230) is triggered and asked again; *RST settles on *OPC? before its error queue (ROAD-3741) (`23b5ee5`)
- Certify tries everything the 4263A drives: one-value sets, options that need another state, coupled pairs, rigs with fixed parts, nabs on their rig (`f8033cb`)
- Certify: a command the GUI no longer drives leaves the certificate on a retry (the 4263A's retired Fetch_Existing stayed on as a failure) (`62aaddd`)
- /api/os/captures/{focus,kill,controls}: the Capture Timeline's F / K, retained per unit on the recorder's own topics (`aef19e4`)
- gui_certificate becomes a package; its 1,696-line test split by class group (ROAD-3754) (`102fc4c`)
- instrument_page becomes a package; the 850-line page string in three script parts (ROAD-3754) (`875440e`)
- server.py: the search index and /api/search move to osapi/routes_search.py (ROAD-3755) (`08b486e`)
- hour_chime.py: the roll call, cast roll and their inputs move to hour_roster.py (ROAD-3755) (`0d3a4b1`)
- discovery_sweep.py: remembered verdicts and the address clocks move to sweep_verdicts.py (ROAD-3755) (`5f8c880`)
- red_flags.py: a slow reply is not an error — summed per unit, one warn line per window, one ProblemRecord per unit (ROAD-3739) (`0e008be`)
- /api/os/captures/sessions: the recorder's RECORD / STOP edges as sessions; an open one the agent stopped saying is ended at its last status, unproven (ROAD-3744) (`e522cf1`)

## Releases
- **Released `2.0.0`, tag `v2.0.0`** (2026-11-01, ROAD-3452, the owner's V2) — no SDK pin; every manifest says 2.0.0; GitHub release `v2.0.0`.
