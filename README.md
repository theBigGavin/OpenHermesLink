# OpenHermesLink

**Your Hermes Agent, on your phone — self-hosted, channel-first, no inbound ports.**

A multi-client chat front-end (Android · macOS) plus a central gateway that connects to the
Hermes Agent nodes you already run. Your data never leaves your own server.

> **Why not just use a web UI?** Because a gateway that listens on a public port is a
> liability: in 2026 tens of thousands of self-hosted agent gateways were found exposed
> on the internet, and plugin supply-chain attacks followed. OpenHermesLink flips the
> direction — **the node dials out** over one WebSocket, so the gateway needs no inbound
> port, no firewall change and no NAT hole. Tokens stay in the Android Keystore. Nothing
> is reachable from outside unless you publish it.

![Android client — chat](docs/screenshots/adaptive-expanded-chat.png)

## What's in the box

| Piece | What it does |
|---|---|
| `gw/` | Central gateway: `aiohttp` + Postgres. One authoritative message store, one outbound formatter, one place to audit. |
| `plugin/hermeslink/` | Hermes Agent **platform adapter**. One multiplexed WebSocket to the gateway; every profile is a long-lived chat. |
| `app/` | **Android** client — Kotlin + Compose, `minSdk 26`. Streaming replies, tool-approval cards, media, mini-apps, terminal, PIN lock, offline snapshot, SQLite history. |
| `macos/` | **macOS** client — SwiftUI + Swift Package. Same protocol, native feel. |
| `protocol/` | Single source of truth (`protocol.json`) — generates Kotlin / Swift / Python types. |
| `miniapps/` | Mini-app runtime (WebView + bridge) for small in-chat apps. |
| `ios/` | Early proof-of-concept; not a supported client yet. |

![Demo — send a message, get a reply](docs/demo.gif)

## 60-second tour

Step-by-step demo script (what you see on screen + why no inbound port is
involved at any moment): [`docs/DEMO.md`](docs/DEMO.md).

```
Android / macOS  ──WebSocket──▶  gateway (127.0.0.1:8890)  ◀───  Hermes node (dials out)
                                 │
                                 └── Postgres (authoritative message store)
```

1. Start the gateway (see `deploy/` and `gw/schema.sql`).
2. Install `plugin/hermeslink` on your Hermes node and point it at the gateway
   (`HERMESLINK_SERVER`, `HERMESLINK_TOKEN`).
3. Pair the Android app (or build the macOS app) — your profiles show up as chats.

👉 Step-by-step commands, token handling and expected readings:
**[`docs/QUICKSTART.md`](docs/QUICKSTART.md)** — one-command gateway + plugin install.

## Repository layout

```
gw/            gateway (aiohttp + asyncpg), schema.sql, tests/
plugin/        Hermes platform adapter (channel mode)
app/           Android client (Kotlin + Compose)
macos/         macOS client (SwiftUI)
protocol/      protocol.json + generated types for three readers
miniapps/      mini-app runtime
tools/         protocol generator, checks, small utilities
i18n/          cross-client UI glossary
docs/          design notes, protocol doc, handoff docs
```

## Docs

- [`docs/PROTOCOL.md`](docs/PROTOCOL.md) — frames, endpoints, versioning
- [`docs/STATUS.md`](docs/STATUS.md) — what works and what does not
- [`docs/DEVICE-GATES.md`](docs/DEVICE-GATES.md) — how the device test suite runs
- [`docs/NODE-ONBOARDING.md`](docs/NODE-ONBOARDING.md) — connect a new node
- [`docs/MINIAPP-DEV-GUIDE.md`](docs/MINIAPP-DEV-GUIDE.md) — write a mini-app
- [`SECURITY.md`](SECURITY.md) — security model and disclosure
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — how to contribute

## License

Apache-2.0 — see [`LICENSE`](LICENSE).

## Status

`VERSION` / `BUILD` are the single source of truth for the current release.
The project is actively developed; see `docs/STATUS.md` for the honest list of
what is done and what is not.
