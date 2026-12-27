# Security Policy

## Reporting a vulnerability

**Do not open a public issue for security problems.**

- Open a private GitHub Security Advisory:
  https://github.com/theBigGavin/OpenHermesLink/security/advisories/new
- Or email the maintainer (see the GitHub profile) with a short description,
  affected version (`VERSION` file), and repro steps.

You should get an acknowledgement within 72 hours. We will coordinate a fix
and a disclosure date with you.

## Security model (what we promise, so you can check us)

OpenHermesLink is designed **channel-first**:

- **Nodes dial OUT** to the gateway over a single multiplexed WebSocket. A node
  acquires **no inbound port**, no firewall opening, no NAT hole.
- **Tokens are never committed.** They live outside the repo (`*.token`, `.env`
  are git-ignored) and on Android they are stored in the Keystore; a PIN lock is
  available.
- **The gateway binds `127.0.0.1` by default.** Publishing it is an explicit
  step (`deploy/`) and the docs spell out the TLS/pinning setup.
- **Media share links are signed and time-limited** (48h TTL by default).
- **Outbound message formatting happens in exactly one place** (the gateway),
  so every client renders the same thing and the rule is auditable.

## Scope

In scope: the gateway (`gw/`), the Hermes platform plugin (`plugin/`), the
Android client (`app/`), the macOS client (`macos/`), the protocol types
(`protocol/`) and the mini-app runtime (`miniapps/`).

Out of scope: your own deployment's infrastructure (domains, certs, reverse
proxy) — see `deploy/`.
