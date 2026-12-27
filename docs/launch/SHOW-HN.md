# Show HN — post copy

## Title (one line)

Show HN: OpenHermesLink – self-hosted chat client for your AI agent, no inbound ports

## Body

I built OpenHermesLink: a self-hosted multi-client front-end (Android Compose,
macOS SwiftUI) plus a Python gateway for the Hermes Agent nodes you already
run. Your agent keeps running on your own box; the apps are just another pair
of eyes and hands on it. Repo: https://github.com/theBigGavin/OpenHermesLink

**Why I made this.** I run several agent nodes at home and wanted to chat with
them from my phone without renting a SaaS dashboard that sees every message.
The obvious route — expose a web UI on a public port — is exactly what went
wrong across the self-hosted agent ecosystem in 2026-03: per public reporting,
tens of thousands of agent gateways were found sitting exposed on the public
internet, and plugin supply-chain issues piled on top. I did not want my
laptop's firewall to become the security boundary of my agent fleet.

**The security model — channel-first.** Instead of the client dialing *into*
a node, the node dials *out* to the gateway over one multiplexed WebSocket.
Consequences, concretely:

- A node has zero inbound ports. No firewall rule, no NAT hole, no public
  HTTP surface on the box the agent lives on.
- The gateway itself binds 127.0.0.1 by default; publishing it is an
  explicit step you take, not the default you fall into.
- Tokens never touch the repo; on Android they live in the Keystore, with an
  optional PIN lock. Media share links are signed and time-limited.
- One authoritative message store (Postgres) and one outbound formatting
  path in the gateway, so every client renders the same bytes and the
  rendering rule is auditable in one file.

The protocol itself is one JSON file (`protocol/protocol.json`) that
generates Kotlin, Swift, and Python types — 46 frame types round-tripped
through shared fixtures on all three languages in CI.

**What actually works today.** Streaming replies, tool-approval cards (the
agent asks, you tap approve/deny from your phone), media with resumable
chunked uploads, offline snapshots, SQLite history on both clients, small
in-chat mini-apps, and VNC remote desktop that also rides the outbound
channel. It's a 0.7.x project: honestly versioned, `docs/STATUS.md` lists
what's done and what isn't.

**How to try it.** You need a Hermes Agent node (or read
`plugin/hermeslink/adapter.py` — it's ~one file and shows what a platform
adapter has to implement). Then: `docker compose up` the gateway from
`deploy/`, point the plugin at it (`HERMESLINK_SERVER`, `HERMESLINK_TOKEN`
— e.g. `wss://gw.example.com/`), install the APK or build the SwiftPM macOS
app. Pair, and your agent profiles show up as chats.

**Feedback I'm after:**

1. Is the outbound-dial model the right tradeoff, or am I over-indexing on
   the exposure incidents and making onboarding harder than it needs to be?
2. Hermes Agent is not a household name — would a Telegram-bot-API-compatible
   shim or a plain "bring your own agent" adapter spec get more people to
   actually try this?
3. Protocol reviewers: `docs/PROTOCOL.md` + `protocol/protocol.json` — tell
   me where the frame design is weird.

Apache-2.0. Happy to answer anything in-thread.
