# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""osapi — server.py's sub-domains, one module each (2026-10-30 audit, IMPROVEMENTS #4).

Domain modules (no HTTP in them; server.py re-exports what other scripts read):

  context          roots (PORTAL / OS / REPO / ENGINE), the optional helper
                   modules, the shared JSON helpers
  displays         the display registry and the frame trees
  clock            server time, provenance, /api/time's answer
  shell_manifests  widget-engine scripts, OS / sound module manifests, frame host
  instruments      komand skills and every instrument's API surface
  builder          builder tasks, jobs, the mission's cycle plan
  bench            bench programs (tapes)
  big_picture      the Big Picture model (big-picture@2: filed as IFC)
  big_picture_ifc  the Big Picture's IFC: its group tree checked, its sheet projected
  step             the stdlib STEP reader (a copy of DATABASE.server.BIM's)
  documents        documents and bench captures
  fs               safe_join and directory listings
  pipeline         the pipeline stage vocabulary
  apps             every application in the repository, as a folder chain
  capture_points   the poke
  announce         "this server wrote a file", on the bus
  devices          discovered devices, folded, and the device command
  protocols        one protocol stack's config.ini

Route modules (each registers into osapi.routing's GET / POST / DELETE tables
when imported; server.py imports them all):

  routes_shell  routes_documents  routes_builder  routes_fs  routes_instruments
  routes_bench  routes_network    routes_manager  routes_gantt (the PUT)

Nothing here talks to the broker except through the top-level `bus` module, and
no topic is spelled except in `os_topics`.
"""
