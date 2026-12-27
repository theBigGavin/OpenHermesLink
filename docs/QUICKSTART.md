# Quickstart — one-command gateway + plugin install

Three steps: run the gateway, point a Hermes node at it, open a client.
Everything below is derived from the files in this repo — each command cites its
source (`file:line`). No real hostnames or IPs appear here; `<...>` means *you*
fill it in.

## Prerequisites

| Requirement | Why | Verified in |
|---|---|---|
| Docker (with Compose v2) | runs the gateway + Postgres; you do **not** need Python on the gateway host | `docker-compose.yml:5-30` (services `pg` + `gateway`, build `./gw`) |
| Python 3.11+ on the **Hermes node** host | the Hermes platform plugin runs inside the node's own interpreter; the gateway itself is Python 3.12 (`python:3.12-slim`) | `gw/Dockerfile:1`, `.github/workflows/basic.yml:15` (CI uses 3.12) |
| Android SDK 30+ (compileSdk 37) + JDK 17 + Android Studio | build the Android client | `app/app/build.gradle.kts:55` (`compileSdk = 37`), `app/app/build.gradle.kts:141-142` (Java 17) |
| Xcode 15+ (Swift 6 toolchain, macOS 14 deployment target) | build the macOS client | `macos/Package.swift:1` (`swift-tools-version: 6.0`), `macos/Package.swift:11` (`.macOS(.v14)`) |

## Step A — Gateway (Docker, ~2 minutes)

Run these from the repository root. The compose file **fails loudly** if the
password is missing (`POSTGRES_PASSWORD:?` — `docker-compose.yml:11`), hence
step 1.

```bash
cp .env.example .env      # .env.example only sets POSTGRES_PASSWORD (.env.example:2)
# edit .env: set POSTGRES_PASSWORD to your own value
docker compose up -d      # pg + gateway; gateway binds host 127.0.0.1:8890 (docker-compose.yml:25)
curl http://127.0.0.1:8890/healthz
```

**Expected reading** — `/healthz` is liveness-only, exactly three fields
(`gw/hermeslink_gateway/app.py:1412-1425`):

```json
{"ok": true, "protocol": 1, "db": "up"}
```

with HTTP status `200`. Anything else (`db: "down"`, status 503) means Postgres
has not come up yet — check `docker compose logs pg`.

On first start the gateway **generates two tokens** (32 random bytes each) and
writes them, mode 600, to `~/.hermes/hermeslink-gw.env` inside the container —
which is the named `gwenv` volume, so they survive restarts
(`gw/hermeslink_gateway/config.py:18-20, 38-41, 58-69`,
`docker-compose.yml:26-27, 30`). The gateway log prints only token
*fingerprints*, never values (`config.py:4, 242-248`) — keep it that way.

## Step B — Install the Hermes plugin on your node

The node **dials out** over one WebSocket; no inbound port on the gateway
(`plugin/hermeslink/plugin.yaml:7-9`). The plugin needs two values
(`plugin/hermeslink/plugin.yaml:20-28`):

- `HERMESLINK_SERVER` — the gateway URL the node can reach. The compose file
  only binds **loopback** `127.0.0.1:8890` (`docker-compose.yml:25`), so a
  remote node needs a reachable endpoint in front of the gateway (a tunnel, a
  reverse proxy, or the optional direct listener — `gw/run.py:40-46`).
  Format: `wss://<your-gateway-endpoint>` (`plugin/hermeslink/plugin.yaml:22`).
- `HERMESLINK_TOKEN` — the gateway's **node** token, i.e. the
  `HERMESLINK_NODE_TOKEN` line from the env file. The adapter reads it as
  `HERMESLINK_TOKEN` (`plugin/hermeslink/adapter.py:823`).

Read the token **from the gateway env file without printing it** — set it in
your shell via a command substitution, so the value never lands on your
terminal or in shell history:

```bash
# inside the running gateway container, read only the node token's VALUE into
# a variable; the command prints nothing:
export HERMESLINK_TOKEN="$(docker compose exec -T gateway \
  printenv HERMESLINK_NODE_TOKEN)"
# sanity check only — prints length, not the value:
printf 'token length: %s\n' "${#HERMESLINK_TOKEN}"
```

(If you prefer to eyeball the file itself: `docker compose exec gateway cat
/root/.hermes/hermeslink-gw.env` — that path is the `gwenv` volume mount,
`docker-compose.yml:27`; the file's real home on a bare-metal install is
`~/.hermes/hermeslink-gw.env`, `config.py:19`. The token is a plain `KEY=VALUE`
line in that file (`config.py:66`), and the compose gateway receives its
configuration through container environment
(`docker-compose.yml:22-23`) — `printenv` reads whichever of the two the
running process can see, and prints nothing to stdout.)

Then install the plugin on the node. The bundled helper does all three parts —
copy `plugin/hermeslink/` → the node's `~/.hermes/plugins/hermeslink/`, write
the two env vars (plus node id/profile) into `~/.hermes/.env`, and enable the
plugin in `~/.hermes/config.yaml` — idempotently, with a dry run first
(`tools/onboard-node.sh:7-10, 71-121`):

```bash
# run ON the node host, from a checkout of this repo; --token takes the value
# without echoing it:
tools/onboard-node.sh --dry-run --node <your-node-id>
tools/onboard-node.sh --apply --node <your-node-id> \
  --server "wss://<your-gateway-endpoint>" --token "$HERMESLINK_TOKEN"
# then restart Hermes on that host (tools/onboard-node.sh:124-125)
```

To do it by hand instead: copy the whole `plugin/hermeslink/` directory (it
must include `plugin.yaml`) into `~/.hermes/plugins/hermeslink/`, set
`HERMESLINK_SERVER` and `HERMESLINK_TOKEN` (the adapter also accepts them under
`platforms.hermeslink.extra.server/.token`, with `extra` taking priority —
`plugin/hermeslink/adapter.py:822-823`), and enable `hermeslink-platform`.

**Expected reading** — after restarting Hermes on the node:

- node-side log line: `hermeslink: link open -> <url>`
  (`plugin/hermeslink/adapter.py:1199`),
- gateway log line: `starting hermeslink gateway: listen=... node_token#<8-hex>
  app_token#<8-hex> ...` — fingerprints only, set earlier at boot
  (`gw/run.py:90`, `config.py:242-248`),
- and once the link is up, the node appears in the node list with
  `"online": true` — this call needs the gateway's **app** token
  (`app.py:1491-1493, 1502-1507`; route registered at `app.py:1210`):

```bash
curl -s -H "Authorization: Bearer $APP_TOKEN" http://127.0.0.1:8890/api/v1/nodes
# expect: {"nodes": [{"node_id": "<your-node-id>", ..., "online": true}]}
```

If `HERMESLINK_TOKEN` is wrong, the link never opens — the adapter logs
`hermeslink: link dropped; scheduling reconnect` and retries on the backoff
ladder (`plugin/hermeslink/adapter.py:1365`, `plugin/hermeslink/plugin.yaml:39-41`).

## Step C — Clients

- **Android** — open `app/` in Android Studio (or `./gradlew assembleDebug`
  from `app/`); requires compileSdk 37 / JDK 17
  (`app/app/build.gradle.kts:55, 141-142`). Point the app at the gateway and
  paste the **app** token (`HERMESLINK_APP_TOKEN`, `config.py:40`), not the
  node token. Hermes profiles then show up as chats (README "60-second tour").
- **macOS** — open `macos/` with Xcode 15+ / Swift 6 toolchain, macOS 14+
  deployment target (`macos/Package.swift:1, 11`); or `swift build` in `macos/`.
  Same protocol, same app token.

## Uninstall / reset

```bash
docker compose down        # stops both containers
docker compose down -v     # ALSO deletes the pgdata and gwenv volumes —
                           # this destroys the message store AND both tokens
                           # (volumes: docker-compose.yml:28-30)
```

After `-v`, the next `up` generates fresh tokens; re-copy the new node token to
every node's `HERMESLINK_TOKEN`.
