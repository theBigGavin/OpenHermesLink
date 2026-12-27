# Contributing

Thanks for wanting to help. A few rules keep this codebase reviewable:

## Ground rules

1. **One concern per PR.** A fix + its test in one PR. No mixed refactors.
2. **Gate before claim.** Every behaviour change should come with a check that
   can go red (a test, or a fixture under `tools/`). "Should work" is not a test.
3. **Protocol is a single source of truth.** If you add a frame or a field,
   change `protocol/protocol.json` and regenerate the Kotlin / Swift / Python
   types — do not hand-edit the generated files.
4. **No secrets in tree.** `*.token`, `.env*`, `*.key`, `*.pem` are ignored;
   never commit real hosts, IPs or tokens. Use `example.com` / `203.0.113.x`
   placeholders in docs and tests.
5. **Chinese and English are both welcome** in issues and PRs.

## Development

- **Gateway**: Python 3.11+, `aiohttp`, `asyncpg`. See `gw/` and
  `docs/PROTOCOL.md`.
- **Android**: Kotlin + Compose, `minSdk 26`. `./gradlew :app:testDebugUnitTest`.
- **macOS**: SwiftUI, `swift test` in `macos/`.
- **Plugin**: Hermes Agent platform adapter in `plugin/hermeslink/`.

## PR checklist

- [ ] `VERSION` / `BUILD` untouched unless it is a release PR
- [ ] a test or a gate that fails before the change and passes after
- [ ] docs updated when behaviour is user-visible
- [ ] no real domain / IP / hostname / personal path added

## Maintainers

Maintainer onboarding and the code map live in [`docs/MAINTAINERS.md`](docs/MAINTAINERS.md).
