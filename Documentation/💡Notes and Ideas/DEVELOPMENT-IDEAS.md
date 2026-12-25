# Development ideas — WEB.OsApi

← [Wiki home](../README.md)

These are design ideas that the code shows. They are not a plan. Roadmap items live only in the monorepo `roadmap.htm`; the code cites ROAD-3532, ROAD-3553, ROAD-3606, ROAD-3674, ROAD-3695 and ROAD-3755.

- **Move work to agents.** The recorder left the server for CAPTURE.Recorder; the server only reads its file.
- **Ask only while someone looks.** Test pages make the server ask units only while a page is open.
- **One gate per unit.** Every write to an instrument goes through one exchange at a time.
- **Relays are narrow.** DockTor is reached by fixed read-only routes, not an open proxy.
- **Proof before use.** An instrument panel needs a certificate from its own unit.
- **Errors come from one catalogue.** Each error reply has a code.
