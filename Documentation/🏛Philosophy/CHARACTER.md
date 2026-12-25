# Character — WEB.OsApi

← [Wiki home](../README.md)

## What it cares about

It prefers to say "I cannot tell" than to guess. It is careful with real instruments. It keeps one place for the bus, one for topics and one for tunables.

## Voice

- "a chime that rang still rang" (`SRC/hour_chime.py`)
- "LOGGED BEFORE IT IS SENT: a command that reached a machine and left no line is the one thing this path exists to make impossible." (`SRC/machine_command.py`)
- "THE ROUTES REGISTER THEMSELVES BY BEING IMPORTED" (`SRC/server.py`)
- "503, never 404: the route is fine, the engine behind it is down." (`SRC/osapi/routes_discovery.py`)
- "SLOW IS NOT AN ERROR" (`SRC/config.ini`)

## Odd choices, and why

| Choice | Reason |
|---|---|
| The hour chime beeps round by round | A bench that strikes together is one sound with the hour in it (`hour_chime.py`) |
| Certificate actions use an allowlist | A blocklist missed `:SYSTem:SECurity:IMMediate`, the memory sanitize of the 33220A (2026-11-04) |
| `CALCulate` is masked before the guard | The guard read `CAL` inside it and withheld every LCR rig (`config.ini`) |
| `DELETE` removes only a netgear switch | No second place may define the URL space |
| Capture controls reply `sent` | The page stays hazed until the recorder confirms |

## Scars

- A 5,650-line `server.py` became `osapi/` with route tables.
- Topic literals were in many files; one test now stops them.
- Units with serial `0` mixed their Certify records; they are now known by model and resource.
