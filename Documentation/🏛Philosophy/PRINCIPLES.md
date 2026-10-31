# Principles — WEB.OsApi

What `server.py` and its helpers actually keep, each pointed at the code that keeps it.
Ecosystem rules live in the APK.audio root `Documentation/🏛Philosophy/` (the doctrine,
thick core / soft front); cited here, not copied. The README's Philosophy section is the
short form of this page.

← [Wiki home](../README.md)

## Kept

1. **Folders are the UI.** A display is a folder with a `display.json`; `list_displays()`
   (`SRC/server.py:610`) walks the OS tree and the shell builds its desktop and menus from the
   answer. Softapps are placed by `walk_project()` / `place_app()`, and a folder's own
   `display.json` outranks the central placement map; its `"entry"` may name a file below the
   folder (`dist/index.html`), as long as the file is there. A `display.json` with no openable
   entry makes its folder one application only when no application sits below it; a group
   folder that describes itself (`Softapps/GAMES`, `Softapps/DATABASE`) still lists its children.
   A project that must be built (a Vite/TypeScript `WEB.SPOG`) names its published build as a
   portal path, `"app": "APK:SPOG/index.htm"`; `place_app()` carries it and the Launch Pad
   frames that instead of the source `entry`. An OS display may put its own tile in a Softapps
   folder with `"launcher": "APK:Softapps/<group>/<folder>"`: `launcher_mirrors()` hands that
   display to `walk_project()` as the manifest of a folder with none, with `"route": "#/<slug>"`,
   so the tile is generated from the one description instead of a copied `display.json`
   (LOOSE-softapps-12-softapp-folders).

2. **A manifest says what it needs; the shell judges it.** `normalize_requires()` (`:595`)
   carries `requires` and `pluginAlive` through both readers and never evaluates them; whether a
   plugin lives is the shell's call off the bus.

3. **Refusal over fabrication** (root `Documentation/🏛Philosophy/Doctrine/readme.Refusal over fabrication.md`).
   `/api/documents` answers 503, not an empty 200, when its schema is missing (`do_GET`, `:4649`);
   the manager proxy says 503 with the reason rather than 404 (`:4395`); `bus_readings.py` says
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
   message (`server.py:4719`, `:4726`, `:4842`, `:4859`, `:5160` …) instead of killing the server.

9. **Auth is the gateway's.** No authentication here; `--host` defaults to `127.0.0.1`
   (`main()`, `:5409`), the container publishes no port, and WEB.Traffic-Router guards writes.

10. **Writes land whole.** The GANTT save writes a `.partial` beside the target and renames it
    (`do_PUT`, `:4538`, `:4604`); `safe_join()` (`:2640`) keeps every write inside its root.

11. **Tunables in a file, not in source** (root memory "No hard-coded discovery lists").
    `SRC/config.ini` `[instrument]`, each overridable as `APKOS_INSTRUMENT_<KEY>`
    (`instrument_page.py`).

## Where the code breaks a principle

- **The bus-first move is partial** (LOOSE-web-osapi-server, PLAN-3316.01). On bare metal,
  `server.py` still reaches into the host: `timedatectl` for `/api/time` (`server.py:392`),
  `ip -j addr show` and the `netgear-cli set` write (`netgear_switches.py:328`, `:675`), and the
  discovery sweep, which runs `.apk.scripts` builders from a checkout (`discovery_sweep.py:881`).
  In the container they are off rather than moved.
- **Stale spellings remain in comments** — `APK:PODS/POD:APK_THIN/…` still appears in prose and
  in the `portal_source()` re-anchoring prefixes. `APP_ROOT_SKIP` and `os_roots.komand_library()`
  probe only the current pod-root and image paths.
- **One 5 500-line module.** `server.py` holds routing, the display registry, the builder and the
  snapshot writer together; helpers were split out one concern at a time, not all.
