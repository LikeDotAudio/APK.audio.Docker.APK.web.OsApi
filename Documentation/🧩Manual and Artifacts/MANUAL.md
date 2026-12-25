# Manual — WEB.OsApi

← [Wiki home](../README.md)

This manual uses ASD-STE100 Simplified Technical English.

## Purpose

This server answers the API of the OS shell. It tells the shell which displays and apps exist. It reads the bus and the capture files for the shell pages.

## Before you start

- Install Docker with Compose.
- Check out the APK.audio monorepo. The image copies the OS, FrontEnd and INSTRUMENTS trees.
- Start the broker.

## Start

1. Run `docker compose -f PODS/POD.databus/DATABUS.Broker.MQTT/Docker/docker-compose.portal-broker.yml up -d`.
2. Open the gateway address in a browser.

After a change to the OS, FrontEnd or INSTRUMENTS trees, run `PODS/POD.manager/MANAGER.Docktor/K8/up-stack.sh WEB.OsApi`.

CAUTION: A rebuild stops a Certify or Loop run that is in progress.

To run by hand, run `python3 PODS/POD.THIN/WEB.OsApi/SRC/server.py`.

WARNING: The builder route runs build commands. Do not bind the server to a network address without a guard.

## Interface

The server has no screen of its own. The OS shell is its screen. The picture shows the command options.

![Output of server.py --help](../%F0%9F%93%B8Shots/server-help.png)

The capture pages use these routes.

![Capture routes read from the source](../%F0%9F%93%B8Shots/capture-routes.png)

## Operate

### Check the server

1. Ask `GET /api/health` to see which checkout answers.
2. Ask `GET /api/time` to see the clock and its NTP state.

### Write the static snapshots

1. Run `python3 PODS/POD.THIN/WEB.OsApi/SRC/build_os_manifests.py --check`.
2. Run it without `--check` to write the files.

### Test the code

1. Run `SRC/check.sh`.
2. Correct each failure before you push.

## Troubleshooting

| Problem | Cause | Action |
|---|---|---|
| `503 docktor unreachable` | DockTor does not answer | Start DockTor |
| `503` for the Discovery Engine | The engine is down | Start the DISCOVERY.Engine stack |
| `503 no bus` on record or focus | The broker is not reachable | Start the broker |
| `501` from a route | A helper module did not load | Read the server log |
| `410` on `/api/v1/big-picture` | Version 1 is read-only | Use `/api/v2/big-picture` |
| The image build stops on the contracts | The pinned version is different | Change `[contracts] version` after you read the changes |
| A time value shows unknown | No fresh word from PLUGIN.MACHINE | Start the plugin |

## Limits

- The container does not see the host network. The sweep, the chime and the switch writes are off there.
- The image has no Softapps tree. `/api/apps` lists only what the image has.
- The server has no authentication.
- A `sent` reply does not prove that the recorder did the action.
