# Principles — WEB.OsApi

What `server.py` and its helpers actually keep, each pointed at the code that keeps it.
Ecosystem rules live in the APK.audio root `Documentation/🏛Philosophy/` (the doctrine,
thick core / soft front); cited here, not copied. The README's Philosophy section is the
short form of this page.

← [Wiki home](../README.md)

## Kept

1. **Folders are the UI.** A display is a folder with a `display.json`; `list_displays()`
   (`SRC/osapi/displays.py`) walks the OS tree and the shell builds its desktop and menus from the
   answer. Softapps are placed by `walk_project()` / `place_app()`, and a folder's own
   `display.json` outranks the central placement map; its `"entry"` may name a file below the
   folder (`dist/index.html`), as long as the file is there. A `display.json` with no openable
   entry makes its folder one application only when no application sits below it; a group
   folder that describes itself (`Softapps/GAMES`, `Softapps/DATABASE`) still lists its children.
   A project that must be built (a Vite/TypeScript `WEB.SPOG`) names its published build as a
   portal path, `"app": "SPOG/index.htm"`; `place_app()` carries it and the Launch Pad
   frames that instead of the source `entry`. An OS display may put its own tile in a Softapps
   folder with `"launcher": "APK:Softapps/<group>/<folder>"`: `launcher_mirrors()` hands that
   display to `walk_project()` as the manifest of a folder with none, with `"route": "#/<slug>"`,
   so the tile is generated from the one description instead of a copied `display.json`
   (LOOSE-softapps-12-softapp-folders).

2. **A manifest says what it needs; the shell judges it.** `normalize_requires()` (`osapi/displays.py`)
   carries `requires` and `pluginAlive` through both readers and never evaluates them; whether a
   plugin lives is the shell's call off the bus.

3. **Refusal over fabrication** (root `Documentation/🏛Philosophy/Doctrine/readme.Refusal over fabrication.md`).
   `/api/documents` answers 503, not an empty 200, when its schema is missing (`osapi/routes_documents.py`);
   the manager proxy says 503 with the reason rather than 404 (`osapi/routes_manager.py`, `manager_unreachable`); `bus_readings.py` says
   `alive: None` ("cannot tell") when PLUGIN.PING has said nothing, and `False` only after
   `PING_FRESH_S` (75 s) of silence inside a swept subnet (`bus_readings.py:64`, header).

4. **Unreachable is dead; a stored discovery is a hint** (root memory "Unreachable is dead").
   Every bus reading carries its age; a stale netgear leaf is returned marked stale, not as fresh
   (`bus_readings.py`, `BusReadings`).

5. **The bus before the host.** Ping and switch reads come from plugins over the bus
   (`bus_readings.py`), device consoles are mirrored from the retained panels the devices present
   at `APK.audio/System/Gui/Panels/<device>` (`device_panels.py`, `DevicePanels`).

6. **Answer about the right machine, or not at all.** Host threads are switched off by
   `APKOS_NO_SWEEP/NETGEAR/CHIME` (`env_switched_off()`, `server.py`), all three set
   in the image (`Docker/Dockerfile`, `ENV`) because on a bridge they would be confidently wrong.

7. **Found, not counted.** The trees are located once, by probing for the folder rather than
   counting `..` (`os_roots.py`, `_portal_root()`, `_repository_root()`); a missing tree reads as
   a path that does not exist, not as a different folder that does. Generated frame-tree fallbacks
   share one checkout spelling, `os_roots.gui_frames_source()`.

8. **Optional parts fail soft.** A helper that does not import turns its routes into a 501 with a
   message (`osapi/routes_bench.py`, `routes_network.py`, `routes_instruments.py` …) instead of killing the server.

9. **Auth is the gateway's.** No authentication here; `--host` defaults to `127.0.0.1`
   (`server.py`, `main()`), the container publishes no port, and WEB.Traffic-Router guards writes.

10. **Writes land whole.** The GANTT save writes a `.partial` beside the target and renames it
    (`osapi/routes_gantt.py`, `put_project`); `safe_join()` (`osapi/fs.py`) keeps every write inside its root.

11. **Tunables in a file, not in source** (root memory "No hard-coded discovery lists").
    `SRC/config.ini` `[instrument]`, each overridable as `APKOS_INSTRUMENT_<KEY>`
    (`instrument_page.py`), `[machine]`, `[contracts]`, `[netgear]`.

12. **One adapter, one topic table, one contract edition.** paho is built in `SRC/bus.py` and
    nowhere else; every topic is built in `SRC/os_topics.py` from `apkaudio_contracts` (the
    families, the BareMetal mailbox builder, `segments.sanitize_segment`); the contracts copy is
    the version `config.ini` pins, checked at image build and by `bus_test.py`.

13. **A route is a registered function, and its spelling is declared.** `osapi/routing.py` holds
    the GET / POST / DELETE tables the `routes_*` modules register into; exact paths beat prefixes,
    as the old chain did. An alias spelling answers with `Deprecation` / `Sunset` / `Link` headers
    and a removal date (ARCHITECTURE.md "Route spellings"); the HTTP contract the shell parses is
    held by `http_routes_test.py`.

14. **What the bench read is kept, whoever was watching** (ROAD-3508). The CAPTURE.Recorder agent (ROAD-3532; it was `capture_recorder.py` here) keeps
    every live read under `System/Protocols/<p>/Device/#` per device with its time, the whole rig of
    each device when it changed, and an attention row when a state leaf turns dead in the contracts'
    vocabulary — in SQLite on its own volume, read back at `/api/os/captures*`. It broadcasts only
    what the bus can afford: a retained rig for devices that report readings, never one per NMOS
    sender (that would be another 46 MB replay to every `System/#` subscriber). Retention is a
    measured tunable (`[captures]`: ~210 reads/s here, so reads keep 2 days, rigs 7).

15. **A reading is not a measurement until someone has said what it is** (owner, 2026-11-04). A
    device found recording readings is asked about before its numbers are trusted: its name, what
    it is being used for (or "no test yet"), what it is set to, and the unit of each reading
    (`capture_setups.py`, `Recording/setup-ask.js`). The answer is kept with its time and never
    rewritten — a new answer starts from its own moment — and the person is asked again only when
    a setting they confirmed reads differently, not when a reading moves.

## Where the code breaks a principle

- **Host work stays host-side, by design** (owner, 2026-10-30). On bare metal the `netgear-cli
  set` write and its `ip -j addr` preflight (`netgear_switches.py`) and the discovery sweep's
  `.apk.scripts` builders (`discovery_sweep.py`) still reach into the host; in the container
  they are off rather than moved. `/api/time` no longer calls `timedatectl` (the clock is
  PLUGIN.MACHINE's, off the bus).
- **Stale spellings remain in comments** — `APK:PODS/POD:APK_THIN/…` still appears in prose and
  in the `portal_source()` re-anchoring prefixes. `APP_ROOT_SKIP` and `os_roots.komand_library()`
  probe only the current pod-root and image paths.
