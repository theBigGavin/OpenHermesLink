#!/usr/bin/env python3
"""Audit the three HermesLink surfaces for defect classes that have actually bitten us.

Why a scanner and not a document: a checklist nobody runs is a 文档门 (gates-and-thresholds
skill: 判据必须可机器判定). Every check here encodes a bug we shipped at least once, or a
credential/trust boundary that a reviewer cannot eyeball at 24k lines.

Three surfaces:
  app/   Kotlin/Compose Android client      (17.5k lines)
  gw/    Python aiohttp gateway + Postgres  (4.8k lines)
  plugin/hermeslink/adapter.py              (1.9k lines, node side)

Two check kinds:
  * absolute  — count must be 0 in NEW code; a single hit fails.
  * ratchet   — count is snapshotted in .audit-baseline.json and may only go DOWN.
                Raise it deliberately with --update-baseline after fixing, never to silence.

Usage:
  python3 app/tools/audit_surfaces.py                # human report, exit 1 on S1/S2
  python3 app/tools/audit_surfaces.py --json         # machine report
  python3 app/tools/audit_surfaces.py --update-baseline
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "app/app/src/main/java/cd/hermes/hermeslink"
GW = REPO / "gw/hermeslink_gateway"
PLUGIN = REPO / "plugin/hermeslink"
BASELINE = Path(__file__).resolve().parent / ".audit-baseline.json"

# severity: S1 blocks release, S2 must be fixed or explicitly accepted, S3 tracked, S4 note
CHECKS: list[dict] = []


def check(**kw) -> None:
    # `skip=` is an optional callable returning a reason string when the check's DEPENDENCY is
    # absent (host-only paths: the backup directory, the gateway env). 查不到 ≠ 有问题 — a check
    # that cannot be evaluated must print SKIP and stay out of `failures`, never red. The same
    # semantics live in tools/check_version_parity.py's (d) release-env face (#194), because the
    # release chain runs BOTH scripts: this one here, and that gate as the acceptance judge.
    CHECKS.append(kw)


def kt_files() -> list[Path]:
    return sorted(APP.rglob("*.kt"))


def py_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in str(p))


def scan(files: list[Path], pattern: str, flags: int = 0) -> list[tuple[Path, int, str]]:
    rx = re.compile(pattern, flags)
    hits = []
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines, 1):
            if rx.search(line):
                hits.append((path, i, line.strip()[:160]))
    return hits


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return str(path)


# ── 1. Handoff/state maps keyed by a bare name ────────────────────────────────
# Two shipped bugs: a bare `profile` key cleared another node's banner (crosstalk), and
# `handoffNote.remove(profile)` removed a key that never existed. Every per-chat map must be
# keyed by the PAIR.
check(
    id="bare-pair-key", surface="app", kind="absolute", severity="S1",
    why="per-chat state keyed by a bare profile/node name crosses nodes, or silently clears nothing",
    hits=lambda: scan(kt_files(), r"handoff(?:State|Note|Step)\s*\[\s*(?:profile|node)\s*\]"),
)

# ── 2. Exceptions swallowed with no trace ─────────────────────────────────────
# runCatching{}.getOrNull() with no onFailure means a failed upload/download/refresh vanishes:
# no log, no UI state, no retry decision. Ratchet: existing sites are triaged, new ones are not
# allowed to appear silently.
check(
    id="silent-swallow", surface="app", kind="ratchet", severity="S3",
    why="runCatching{}…getOrNull() without onFailure hides failures from logs and from retry logic",
    hits=lambda: [
        h for h in scan(kt_files(), r"runCatching\s*\{.*\}\s*\.getOrNull\(\)")
        if "onFailure" not in h[2]
    ],
)

# ── 3. Gateway: bare except / except+pass ─────────────────────────────────────
check(
    id="bare-except", surface="gw", kind="absolute", severity="S2",
    why="a bare `except:` (or `except Exception: pass`) turns a real fault into silence",
    hits=lambda: scan(py_files(GW), r"^\s*except\s*(?:Exception\s*)?:\s*pass\s*$|^\s*except\s*:\s*$"),
)

# ── 4. Gateway: SQL built by string formatting ────────────────────────────────
check(
    id="sql-formatting", surface="gw", kind="absolute", severity="S1",
    why="f-string/%-format SQL is the injection path; asyncpg placeholders ($1) are the contract",
    hits=lambda: scan(py_files(GW), r"""(?:f|rf)?["'].*\b(SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b[^"']*\{"""),
)

# ── 5. Node plugin: blocking sleep inside async code ──────────────────────────
check(
    id="blocking-sleep-in-async", surface="plugin", kind="ratchet", severity="S2",
    why="time.sleep() in a coroutine stalls the whole event loop; that is a whole-node stall",
    hits=lambda: scan(py_files(PLUGIN), r"time\.sleep\("),
)

# ── 6. Secrets reaching log lines ─────────────────────────────────────────────
check(
    id="secret-in-log", surface="all", kind="absolute", severity="S1",
    why="a token/secret formatted into a log line is a permanent leak in journald and log files",
    hits=lambda: scan(
        py_files(GW) + py_files(PLUGIN) + kt_files(),
        r"""(?:logger\.|Log\.[idwe]\(|print\()["'][^"']*\b(token|secret|password|api_key)\b""",
        re.I,
    ),
)

# ── 7. Media route authentication posture ────────────────────────────────────
# /m/<media_id> is a capability URL: no token, no expiry, no revocation (verified 2026-10-28:
# 200 for an 18 MB APK with no credentials). Chat attachments share that route. It is a
# deliberate trade-off, so this check does not fail — it forces the trade-off to be visible.
check(
    id="media-capability-url", surface="gw", kind="informational", severity="S2",
    why="/m/<id> serves chat attachments and releases with no auth, no expiry and no revocation",
    hits=lambda: [
        h for h in scan(py_files(GW), r"/m/\{?media_id")
        if True
    ] or [h for h in scan(py_files(GW), r"async def handle_media")],
)

# ── 8. Endpoint inventory that must stay authenticated ───────────────────────
# Every app route has to call _app_identity. A route added without one is a data leak, and
# reviewing 40 handlers by eye is exactly the step that gets skipped. Public routes are named
# here WITH a reason; anything else must carry a dated exemption (gates-and-thresholds: 有条件
# 通过必须进豁免台账，写谁批、为何、到期日), or the release is blocked.
PUBLIC_ROUTES = {
    "/healthz": "liveness only: ok/protocol/db — no inventory (detail moved to /api/v1/diagnostics)",
    "/": "plain status page: counts only, the tunnel probe lands here",
    "/node": "node websocket — authenticates with the node token inside the handshake",
    "/app": "app websocket — authenticates with the app/device token inside the handshake",
    "/relay": "relay websocket — same handshake auth as /node and /app",
    "/m/{media_id}": "capability URL by design (S2 trade-off, see media-capability-url)",
    "/s/{share_id}": "share page: the id IS the grant, TTL-bound",
    "/api/v1/pairing/redeem": "the unpaired device has no token by definition; rate-limited",
    "/miniapp/{slug}/": "web mini-app shell: static HTML+CSS+JS from miniapps/web/, contains no data of its "
                        "own — every read goes through the bridge with the device credential",
    "/miniapp/{slug}/index.html": "same page as /miniapp/{slug}/ (explicit filename form)",
    "/miniapp/selftest": "static HTML that only calls the bridge and /api/v1/app-version; no data of "
                         "its own, and it has to load before any mini-app credentials exist",
}
EXEMPTIONS_FILE = Path(__file__).resolve().parent / ".audit-exemptions.json"


def load_exemptions() -> dict:
    if not EXEMPTIONS_FILE.exists():
        return {}
    try:
        return json.loads(EXEMPTIONS_FILE.read_text())
    except Exception:
        return {}


def unauth_routes() -> list[tuple[Path, int, str]]:
    app_py = GW / "app.py"
    if not app_py.exists():
        return []
    text = app_py.read_text(encoding="utf-8", errors="replace")
    exemptions = load_exemptions()
    today = datetime.now(timezone.utc).date().isoformat()
    routes = []
    for i, line in enumerate(text.splitlines(), 1):
        m = re.search(r'add_(?:get|post|put|delete|route)\((?:[^,]+,\s*)?"([^"]+)",\s*self\.(handle_\w+)', line)
        if m:
            routes.append((i, m.group(1), m.group(2)))
    hits = []
    for line_no, path, handler in routes:
        if path in PUBLIC_ROUTES:
            continue
        m = re.search(rf"async def {handler}\(.*?(?=\n    async def |\n    def |\Z)", text, re.S)
        body = m.group(0) if m else ""
        # `_vnc_allowed` 与 `_board_allowed` 是同一类**封装过的身份检查**：它们内部先调
        # `_app_identity`，再退到 cookie / 短票。手写这三个 handler 时已经复核过这一点，
        # 所以在这里登记为等价形式，而不是给 /vnc/ 开一条"无鉴权"豁免。
        if ("_app_identity" in body or "_node_identity" in body or "_board_allowed" in body
                or "_vnc_allowed" in body or "node_token" in body):
            continue
        ex = exemptions.get(path)
        if ex and ex.get("expires", "") >= today:
            continue  # documented, dated, still valid — reported by --json, not blocked
        why = "exemption expired" if ex else "no identity check and no exemption"
        hits.append((app_py, line_no, f"{path} -> {handler} ({why})"))
    return hits


# ── 8b. App-side credential and lock-screen surfaces ─────────────────────────
# Three shipped bugs, each with a one-line判据:
#   * the shade approved commands with the SHARED app token (cannot be revoked);
#   * notification bodies sat on the lock screen, bypassing the PIN;
#   * a notification's requestCode used a bare profile, so two nodes' `default` overwrote
#     each other and tapping one chat opened the other.
def app_security() -> list[tuple[Path, int, str]]:
    hits: list[tuple[Path, int, str]] = []
    notify = APP / "Notify.kt"
    approve = APP / "ApproveReceiver.kt"
    notify_src = notify.read_text(encoding="utf-8", errors="replace") if notify.exists() else ""
    approve_src = approve.read_text(encoding="utf-8", errors="replace") if approve.exists() else ""
    if notify_src.count("setVisibility(NotificationCompat.VISIBILITY_PRIVATE)") < 2:
        hits.append((notify, 0, "message/approval notifications must be VISIBILITY_PRIVATE"))
    if "profile?.hashCode() ?: 0," in notify_src:
        hits.append((notify, 0, "PendingIntent requestCode still keyed by a bare profile"))
    if "GatewayApi(store.server, store.token)" in approve_src:
        hits.append((approve, 0, "shade approval still uses the shared app token"))
    return hits


check(
    id="app-security", surface="app", kind="absolute", severity="S1",
    why="lock-screen body, revocable identity for shade approval, and (node,profile) notification keys",
    hits=app_security,
)

# ── 8c. Room migration coverage ───────────────────────────────────────────────
# Room ships one JSON per schema version. Every adjacent pair must have a declared migration
# (AutoMigration or a manual Migration), or the upgrade silently falls through to
# fallbackToDestructiveMigration — which drops the message cache, the drafts and the UN-SENT
# outbox. Measured 2026-10-28: 1→2 and 2→3 were missing while the destructive fallback was live
# in release builds.
def db_migrations() -> list[tuple[Path, int, str]]:
    db_kt = APP / "data/HermesDatabase.kt"
    schema_dir = REPO / "app/app/schemas/cd.hermes.hermeslink.data.HermesDatabase"
    if not db_kt.exists() or not schema_dir.is_dir():
        return [(db_kt, 0, "database class or exported schemas missing")]
    src = db_kt.read_text(encoding="utf-8", errors="replace")
    versions = sorted(int(f.stem) for f in schema_dir.glob("*.json") if f.stem.isdigit())
    declared = set()
    for m in re.finditer(r"(?:AutoMigration\(from\s*=\s*|Migration\()(\d+),\s*(?:to\s*=\s*)?(\d+)", src):
        declared.add((int(m.group(1)), int(m.group(2))))
    hits = []
    # A gap is only acceptable when the outbox rescue exists: it copies the one irreplaceable
    # table (written-but-unsent messages) out before Room opens an unmigratable database. A gap
    # with neither migration nor rescue is the silent-data-loss combination we are guarding.
    rescue = "rescueUnmigratableOutbox" in src and "SELECT * FROM outbox" in src
    for a, b in zip(versions, versions[1:]):
        if b == a + 1 and (a, b) not in declared and not rescue:
            hits.append((db_kt, 0, f"no migration declared for schema {a} -> {b} and no outbox rescue"))
    lines = src.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        is_comment = stripped.startswith(("//", "*", "/*"))
        if "fallbackToDestructiveMigration" in line and not is_comment:
            window = "\n".join(lines[max(0, i - 6):i + 1])
            if "BuildConfig.DEBUG" not in window:
                hits.append((db_kt, i + 1, "destructive fallback is not DEBUG-guarded"))
    return hits


check(
    id="db-migrations", surface="app", kind="absolute", severity="S1",
    why="every adjacent schema version needs a declared migration, and the destructive fallback "
        "may only exist in DEBUG — otherwise an upgrade eats the unsent outbox",
    hits=db_migrations,
)

# ── 8d. Query integers must not raise ────────────────────────────────────────
# `int(request.query.get(...))` turns one bad parameter into a 500 (measured on four endpoints
# on 2026-10-28). All of them must go through _query_int, which answers 400.
check(
    id="query-int-validation", surface="gw", kind="absolute", severity="S2",
    why="a malformed query parameter must answer 400, never 500",
    hits=lambda: scan(py_files(GW), r"int\(request\.query\.get\("),
)

# ── 8e. Pairing must not hand out the master token ───────────────────────────
# Every pairing used to return the shared app token. The gateway treats it as a legacy identity,
# and a legacy identity cannot be revoked — so "remove this device" left that phone with full
# owner rights (assessed 2026-10-28). Device credentials are the revocable path.
def pairing_leaks_token() -> list[tuple[Path, int, str]]:
    app_py = GW / "app.py"
    if not app_py.exists():
        return []
    src = app_py.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"async def handle_pairing_redeem\(.*?(?=\n    async def )", src, re.S)
    body = m.group(0) if m else ""
    hits = []
    if "app_token" in body:
        hits.append((app_py, 0, "handle_pairing_redeem still references app_token"))
    if '"token"' in body:
        hits.append((app_py, 0, "handle_pairing_redeem still returns a \"token\" field"))
    return hits


check(
    id="pairing-no-master-token", surface="gw", kind="absolute", severity="S1",
    why="a paired device must receive its own revocable credentials, never the shared owner token",
    hits=pairing_leaks_token,
)

# ── 8f. The list header must render in every layout ──────────────────────────
# Bug (owner, 2026-10-28): the chat list blanked its title whenever `narrow` was true — the
# two-pane list pane on a tablet/foldable — so the brand disappeared exactly there. The header
# is now a mark (icon over wordmark) rendered unconditionally.
def header_missing() -> list[tuple[Path, int, str]]:
    contacts = APP / "ContactsScreen.kt"
    if not contacts.exists():
        return []
    src = contacts.read_text(encoding="utf-8", errors="replace")
    hits = []
    if 'if (narrow) ""' in src:
        hits.append((contacts, 0, "the list title is blanked in the narrow (two-pane) layout"))
    if "titleContent = { BrandMark(" not in src:
        hits.append((contacts, 0, "the list header does not render the brand mark"))
    return hits


check(
    id="list-header-everywhere", surface="app", kind="absolute", severity="S2",
    why="the brand mark must render in both phone and two-pane layouts — blanking it on `narrow` "
        "was the reported tablet/foldable bug",
    hits=header_missing,
)

# ── 8g. Backups must be encrypted and provably restorable ────────────────────
# Measured 2026-10-28: the daily dump held 21 device secrets and the master token in clear text,
# at mode 664, and nothing had ever restored one. Encryption + a manifest + a drill are the three
# things that turn "a cron job runs" into "we can come back from this".
def backup_posture() -> list[tuple[Path, int, str]]:
    script = REPO / "gw/tools/backup.sh"
    drill = REPO / "gw/tools/restore_drill.sh"
    if not script.exists():
        return [(script, 0, "backup script missing")]
    src = script.read_text(encoding="utf-8", errors="replace")
    hits = []
    if "--symmetric" not in src or "AES256" not in src:
        hits.append((script, 0, "dump is not encrypted (gpg --symmetric --cipher-algo AES256)"))
    if "chmod 600" not in src:
        hits.append((script, 0, "dump file mode is not forced to 600"))
    if ".manifest" not in src:
        hits.append((script, 0, "no counts manifest next to the dump — a restore cannot be verified"))
    if not drill.exists() or "pg_restore" not in drill.read_text(encoding="utf-8", errors="replace"):
        hits.append((drill, 0, "no restore drill (gw/tools/restore_drill.sh)"))
    return hits


check(
    id="backup-encrypted-restorable", surface="gw", kind="absolute", severity="S1",
    why="a dump carries device secrets and the master token; it must be encrypted, mode 600, and "
        "carry the counts a restore drill compares against",
    hits=backup_posture,
)

# ── 8h. The offline backlog must drain in pages ──────────────────────────────
# One page of 200 per reconnect silently dropped everything past the 200th message (measured: a
# 250-message backlog delivered exactly 200). The drain must loop until the store returns a short
# page, with a page cap so a broken store cannot spin inside a handshake.
def backlog_drain_paged() -> list[tuple[Path, int, str]]:
    app_py = GW / "app.py"
    if not app_py.exists():
        return []
    src = app_py.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"async def _drain_backlog\(.*?(?=\n    async def )", src, re.S)
    body = m.group(0) if m else ""
    hits = []
    if "for page in range(" not in body:
        hits.append((app_py, 0, "_drain_backlog does not page (it will stop after the first batch)"))
    if "MAX_PAGES" not in body:
        hits.append((app_py, 0, "_drain_backlog has no page cap"))
    return hits


check(
    id="backlog-drain-paged", surface="gw", kind="absolute", severity="S1",
    why="a reconnect drain that stops after one page loses every message past it, silently",
    hits=backlog_drain_paged,
)

# ── 8i. Any connection probe must use the credential the app uses ────────────
# It probed the retired shared token, so a healthy link answered 401 and settings said
# 「令牌无效」 while the app kept working (owner, 2026-10-28). #44 (e897722) then removed the
# token-era "Save & test" button entirely, which retired the old positive assertion; the guard
# that survives is "if a probe exists, it must carry store.authToken" — the legacy shared-token
# probe must never come back (that is the regression this gate exists for).
def settings_probe_credential() -> list[tuple[Path, int, str]]:
    settings = APP / "SettingsScreen.kt"
    if not settings.exists():
        return []
    hits: list[tuple[Path, int, str]] = []
    for i, line in enumerate(
            settings.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if "Link.probe(" in line and "store.authToken" not in line:
            hits.append((settings, i, "a probe uses a credential other than store.authToken"))
    return hits


check(
    id="settings-probe-credential", surface="app", kind="absolute", severity="S2",
    why="any connection probe must exercise the same credential as real traffic, or it reports "
        "a healthy link as an invalid token",
    hits=settings_probe_credential,
)

# ── 9. Media id must be validated as a whole token ───────────────────────────
# Shipped bug (2026-10-28): `if not media_id or "/" in media_id or not media_id.isalnum()
# and "-" not in media_id and "_" not in media_id` — the `and` binds tighter than `or`, so any
# id containing "-" or "_" skipped validation entirely and `GET /m/-*` returned another chat's
# file (200, 5652 B, measured). A whole-token match is the only safe form.
def bad_media_validation() -> list[tuple[Path, int, str]]:
    hits = []
    for path, line, text in scan(py_files(GW), r"media_id"):
        pass
    app_py = GW / "app.py"
    if not app_py.exists():
        return []
    body = ""
    m = re.search(r"async def handle_media_download\(.*?(?=\n    async def |\Z)",
                  app_py.read_text(encoding="utf-8", errors="replace"), re.S)
    if m:
        body = m.group(0)
    if not re.search(r"re\.fullmatch\([^)]*media_id", body):
        hits.append((app_py, 0, "handle_media_download: media_id is not re.fullmatch-validated"))
    return hits


check(
    id="media-id-validation", surface="gw", kind="absolute", severity="S1",
    why="a media id must match ^[A-Za-z0-9_-]{1,64}$ as a WHOLE token; `and`-vs-`or` precedence "
        "let /m/-* serve an arbitrary file",
    hits=bad_media_validation,
)

# ── 9c. Media links are signed and expire ────────────────────────────────────
# Measured 2026-10-28: `/m/<id>` answered anyone holding the URL, forever — a forwarded link, a
# pasted log line, the project board. Chat attachments ride the same route. The fix is a 24h
# HMAC grant; this gate fails if the download path stops verifying, or if anything starts handing
# out a bare /m/ URL again (that is how a permanent link comes back).
def media_signing_wired() -> list[tuple[Path, int, str]]:
    app = GW / "app.py"
    sign = GW / "media_sign.py"
    if not app.exists() or not sign.exists():
        return [(app, 0, "media signing module or gateway missing")]
    text = app.read_text(encoding="utf-8", errors="replace")
    hits: list[tuple[Path, int, str]] = []
    if "media_sign.verify(" not in text:
        hits.append((app, 0, "handle_media_download no longer verifies the grant"))
    # Every issued /m/ url must carry a signature: a bare one is a permanent link.
    for i, line in enumerate(text.splitlines(), 1):
        if "add_get(" in line:
            continue  # the route pattern is not an issued URL
        signed = any(k in line for k in ("exp=", "media_sign.query(", "_signed_media_url"))
        if "/m/{" in line and not signed:
            hits.append((app, i, line.strip()[:90]))
    return hits


check(
    id="media-signed-links", surface="gw", kind="absolute", severity="S1",
    why="an unsigned /m/<id> is a permanent capability URL (leaked links never died); the download "
        "route must verify exp+sig and every issued URL must be signed",
    hits=media_signing_wired,
)

# ── 9d. Uploads accept the credential clients actually send ──────────────────
# Measured 2026-10-28: `POST /api/v1/media` compared the bearer against the shared app token only.
# Every 0.4.28+ client authenticates as `d_<id>.<secret>`, so the phone's photos got 401 and the
# App said "发送失败" with no other clue. The handler must go through `_app_identity`.
def media_upload_checks_identity() -> list[tuple[Path, int, str]]:
    app = GW / "app.py"
    if not app.exists():
        return [(app, 0, "gateway missing")]
    lines = app.read_text(encoding="utf-8", errors="replace").splitlines()
    start = next((i for i, l in enumerate(lines) if "async def handle_media_upload" in l), None)
    if start is None:
        return [(app, 0, "handle_media_upload not found")]
    body = "\n".join(lines[start:start + 30])
    if "_app_identity(" not in body:
        return [(app, start + 1, "media upload does not accept device credentials")]
    return []


def media_url_accepts_nodes() -> list[tuple[Path, int, str]]:
    """A node must be able to re-sign: a replayed attachment is older than the 24h grant."""
    app = GW / "app.py"
    if not app.exists():
        return [(app, 0, "gateway missing")]
    lines = app.read_text(encoding="utf-8", errors="replace").splitlines()
    start = next((i for i, l in enumerate(lines) if "async def handle_media_url" in l), None)
    if start is None:
        return [(app, 0, "handle_media_url not found")]
    body = "\n".join(lines[start:start + 14])
    if "_node_identity(" not in body:
        return [(app, start + 1, "media/url refuses node credentials")]
    return []


check(
    id="media-url-node-auth", surface="gw", kind="absolute", severity="S1",
    why="backlog replay hands a node a link older than its grant; only the node can ask for a "
        "fresh one, so /api/v1/media/url must accept node credentials",
    hits=media_url_accepts_nodes,
)

check(
    id="media-upload-device-auth", surface="gw", kind="absolute", severity="S1",
    why="uploads must authenticate the way clients do (device HMAC), not only via the legacy "
        "shared token — otherwise every photo is 401",
    hits=media_upload_checks_identity,
)

# ── 9e. A backup nobody restored is a rumour ────────────────────────────────
# Measured 2026-10-28: dumps were scheduled nightly for weeks and never once restored. The first
# drill that ran failed on a live-vs-restored count and then on a `sessions` table that does not
# exist in this database — i.e. the check itself was broken, so "backups work" was an assumption.
def _backup_dir() -> Path:
    # 备份与演练日志都在仓外（backup.sh 自 ed40481 起默认 ~/hermes_space/hermeslink-backups，
    # 可用 HERMESLINK_BACKUP_DIR 覆盖）。这里写死仓内 hermeslink/backups 是同一个坑的第二次：
    # 判据读错目录 → "no encrypted dump at all"，而实际最新 dump 就在仓外 20 MB 处。
    return Path(os.environ.get("HERMESLINK_BACKUP_DIR")
                or Path.home() / "hermes_space/hermeslink-backups")


def backup_missing_reason() -> str | None:
    """发版链 [S1] 环境面：依赖不存在 → 返回 SKIP 原因（不判红）；存在 → None（照旧完整判定）。

    为什么（#194 / #288 实测）：备份只在宿主机上做，lane 沙箱把 $HOME 换成空 tmpfs，读不到
    `~/hermes_space/hermeslink-backups` 就把「查不到」当成「没备份」，让发版链在沙箱里假红。
    查不到 ≠ 有问题：不可判的项 SKIP 并点名缺什么、为什么、在哪台机器上算数；依赖存在但不合规
    （无 dump / 缺 manifest / 非 0600 / 演练没通过或太旧）仍由 backup_drill_fresh 判 FAIL。
    与 tools/check_version_parity.py 的 (d) 段同源（同路径约定、同 0600/manifest/8 天阈值）。
    """
    backups = _backup_dir()
    if not backups.is_dir():
        return (f"缺依赖：备份目录 {backups} 不存在（备份/演练只在宿主机上做；"
                "lane 沙箱 $HOME 是空 tmpfs，查不到≠没备份，此项不可判，不判红）")
    return None


def gw_env_path() -> Path:
    return Path.home() / ".hermes/hermeslink-gw.env"


def gw_env_missing_reason() -> str | None:
    """网关 env 只在宿主机上；沙箱读不到 ≠ 泄漏 —— 不可判就 SKIP，不判红（#194 同口径）。"""
    p = gw_env_path()
    if not p.is_file():
        return (f"缺依赖：网关 env {p} 不存在（只在宿主机上；沙箱读不到≠泄漏，"
                "此项不可判，不判红）")
    return None


def gw_env_hits() -> list[tuple[Path, int, str]]:
    # 存在即读数：权限位由暴露面（env_perm）打印，绝不打印 env 内容。没有可判红的项。
    return []


def backup_drill_fresh() -> list[tuple[Path, int, str]]:
    backups = _backup_dir()
    if not backups.is_dir():
        return []  # 缺依赖已由 backup_missing_reason 走 SKIP，这里不再判
    log = backups / "restore-drill.log"
    hits: list[tuple[Path, int, str]] = []
    dumps = sorted(backups.glob("hermeslink-*.dump.gpg"), key=lambda p: p.stat().st_mtime)
    if not dumps:
        return [(backups, 0, "no encrypted dump at all")]
    newest = dumps[-1]
    if not newest.with_name(newest.name + ".manifest").exists():
        hits.append((newest, 0, "newest dump has no manifest — the drill can only guess"))
    if newest.stat().st_mode & 0o077:
        hits.append((newest, 0, "dump is readable by others"))
    if not log.exists():
        hits.append((log, 0, "no restore drill has ever been logged"))
        return hits
    age_days = (time.time() - log.stat().st_mtime) / 86400
    tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-12:]
    passed = any("restore drill passed" in line for line in tail)
    if not passed:
        hits.append((log, 0, "last drill did not pass"))
    elif age_days > 8:
        hits.append((log, 0, f"last drill is {age_days:.1f} days old"))
    return hits


check(
    id="backup-drill-fresh", surface="ops", kind="absolute", severity="S1",
    why="a dump that has never been restored proves nothing; the newest dump must carry a manifest, "
        "be 0600, and a passing drill must be under 8 days old",
    skip=backup_missing_reason,
    hits=backup_drill_fresh,
)

# ── 9e2. The gateway env is a host-only dependency, not a red ────────────────
# The release chain's [S1] environment face also reads ~/.hermes/hermeslink-gw.env. In the lane
# sandbox $HOME is an empty tmpfs, so the file is simply not there — 读不到≠泄漏. Missing = SKIP;
# present = a reading (its mode is printed in the exposure section below, never its contents).
check(
    id="gw-env-present", surface="ops", kind="absolute", severity="S1",
    why="the gateway env exists only on the host; not being able to read it in a sandbox is "
        "SKIP (unjudgeable), not a leak — the file itself is never printed",
    skip=gw_env_missing_reason,
    hits=gw_env_hits,
)

# ── 9f. Mini apps and the terminal must keep the states they were fixed into ───
# Both bugs were "one state where two were needed", so deleting the second state is the natural
# refactor and it silently reverts the fix: a failed mini app becomes a blank page again, and the
# SSH terminal loses the only keys a phone keyboard cannot type.
def miniapp_states() -> list[tuple[Path, int, str]]:
    src = APP / "MiniApps.kt"
    if not src.exists():
        return [(src, 0, "MiniApps.kt missing")]
    text = src.read_text(encoding="utf-8", errors="replace")
    hits: list[tuple[Path, int, str]] = []
    for needle, why in (
        ("onReceivedError", "no failure callback: a broken page shows Chromium's error page"),
        ("miniapp_retry", "no retry action in the failure state"),
        ("canGoBack", "in-page history is not walked before leaving the app"),
    ):
        if needle not in text:
            hits.append((src, 0, why))
    return hits


def terminal_keys() -> list[tuple[Path, int, str]]:
    src = APP / "TerminalScreen.kt"
    if not src.exists():
        return [(src, 0, "TerminalScreen.kt missing")]
    text = src.read_text(encoding="utf-8", errors="replace")
    hits: list[tuple[Path, int, str]] = []
    # A phone keyboard cannot produce any of these; without them vim/tmux/htop are unusable.
    for needle, why in (
        ("Ctrl-C", "no Ctrl key row: an SSH session with no way to interrupt a command"),
        ("keepScreenOn", "screen sleeps mid-command and drops the session"),
    ):
        if needle not in text:
            hits.append((src, 0, why))
    return hits


check(
    id="miniapp-two-states", surface="app", kind="absolute", severity="S2",
    why="a mini app that cannot load must say so and offer a retry, and the back button must walk "
        "in-page history first",
    hits=miniapp_states,
)

check(
    id="terminal-phone-keys", surface="app", kind="absolute", severity="S2",
    why="a soft keyboard has no Ctrl/Esc/arrows; without a send row the SSH terminal cannot run "
        "interactive tools, and without keep-screen-on a long command kills the session",
    hits=terminal_keys,
)

# ── 9g. Search stays wired end to end ───────────────────────────────────────
def search_wiring() -> list[tuple[Path, int, str]]:
    hits: list[tuple[Path, int, str]] = []
    checks = (
        (APP / "GatewayApi.kt", "fun searchMessages(", "app API has no search call"),
        (APP / "LinkGateway.kt", "suspend fun Link.searchMessages(", "no off-main search wrapper"),
        (APP / "SearchScreen.kt", "Link.searchMessages(", "search screen does not call it"),
        (APP / "ChatScreen.kt", "jumpToSeq", "chat cannot open at a search hit"),
        (GW / "app.py", "handle_search", "gateway has no search handler"),
    )
    for path, needle, why in checks:
        if not path.exists() or needle not in path.read_text(encoding="utf-8", errors="replace"):
            hits.append((path, 0, why))
    return hits


check(
    id="search-wired", surface="app", kind="absolute", severity="S2",
    why="search that cannot jump to the hit is a list, not a result",
    hits=search_wiring,
)

# ── 10. Audit arguments must be redacted at the write chokepoint ──────────────
# Measured 2026-10-28: the audit table held the live app token verbatim plus 441 `Bearer …`
# rows, and every paired device can read it via /api/v1/audit. Shapes are a net, live secrets
# are passed in as exact needles; both live in redact.py and both are asserted here.
def audit_redaction_wired() -> list[tuple[Path, int, str]]:
    store = GW / "store.py"
    if not store.exists():
        return []
    text = store.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"async def add_audit\(.*?(?=\n    async def )", text, re.S)
    body = m.group(0) if m else ""
    hits = []
    if "redact(" not in body:
        hits.append((store, 0, "add_audit does not redact args"))
    if "secrets=" not in body:
        hits.append((store, 0, "add_audit does not take exact secrets"))
    return hits


check(
    id="audit-args-redaction", surface="gw", kind="absolute", severity="S1",
    why="tool args hold credentials (Bearer …, TOKEN=…, DSN passwords); they must be redacted "
        "before the INSERT, at the single write chokepoint",
    hits=audit_redaction_wired,
)

check(
    id="unauthenticated-handler", surface="gw", kind="absolute", severity="S1",
    why="an app route that never checks identity is an unauthenticated read/write",
    hits=unauth_routes,
)


# ── dynamic: exposure facts that are cheap to read, expensive to be wrong about ──
def listening() -> str:
    try:
        out = subprocess.run(["ss", "-ltn"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return "ss unavailable"
    keep = [l for l in out.splitlines() if re.search(r":(50191|50192|8890|15433|15432)\b", l)]
    return "\n".join(keep) or "no hermeslink ports listening"


def env_perm() -> str:
    p = gw_env_path()
    try:
        return f"{oct(p.stat().st_mode & 0o777)} {p}"
    except OSError:
        return "missing"


def cert_days() -> str:
    p = Path.home() / ".hermes/hermeslink-tls/cert.pem"
    if not p.exists():
        return "missing"
    try:
        raw = subprocess.run(
            ["openssl", "x509", "-in", str(p), "-noout", "-enddate"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        end = datetime.strptime(raw.split("=", 1)[1].strip(), "%b %d %H:%M:%S %Y %Z")
        return f"{(end - datetime.now(timezone.utc).replace(tzinfo=None)).days} days left ({end.date()})"
    except Exception as exc:  # pragma: no cover - informational
        return f"unreadable: {exc}"


def main() -> int:
    update = "--update-baseline" in sys.argv
    as_json = "--json" in sys.argv
    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    findings, failures = [], []
    new_baseline = dict(baseline)

    for c in CHECKS:
        skip_reason = c["skip"]() if c.get("skip") else None
        if skip_reason:
            # 依赖不存在 = 不可判，不是有问题：打印 SKIP 并点名原因，绝不进 failures。
            findings.append({
                "id": c["id"], "surface": c["surface"], "severity": c["severity"],
                "kind": c["kind"], "why": c["why"], "count": 0, "status": "SKIP",
                "skip_reason": skip_reason, "evidence": [],
            })
            continue
        hits = c["hits"]() or []
        count = len(hits)
        if c["kind"] == "ratchet":
            was = baseline.get(c["id"])
            if update or was is None:
                new_baseline[c["id"]] = count
                status = "BASELINED" if was is None else "UPDATED"
            elif count > was:
                status = f"REGRESSED {was}->{count}"
                failures.append(c["id"])
            else:
                status = f"ok {was}->{count}"
        elif c["kind"] == "absoluted" or c["kind"] == "absolute":
            status = "ok" if count == 0 else f"FAIL {count}"
            if count:
                failures.append(c["id"])
        else:
            status = f"INFO {count}"
        findings.append({
            "id": c["id"], "surface": c["surface"], "severity": c["severity"],
            "kind": c["kind"], "why": c["why"], "count": count, "status": status,
            "evidence": [{"file": rel(p), "line": n, "text": t} for p, n, t in hits[:8]],
        })

    if update:
        BASELINE.write_text(json.dumps(new_baseline, indent=1, sort_keys=True) + "\n")

    exposure = {"listening": listening(), "env": env_perm(), "cert": cert_days()}

    if as_json:
        print(json.dumps({"checks": findings, "exposure": exposure,
                          "failed": failures}, indent=1, ensure_ascii=False))
    else:
        print("== 静态 ==")
        for f in findings:
            if f["status"] == "SKIP":
                print(f"[{f['severity']}] {f['id']:<26} {'SKIP':<16} {f['skip_reason']}")
                continue
            print(f"[{f['severity']}] {f['id']:<26} {f['status']:<16} {f['why']}")
            for e in f["evidence"][:3]:
                print(f"      {e['file']}:{e['line']}  {e['text'][:110]}")
        print("\n== 暴露面（只读实测）==")
        print(f"  监听   :\n{exposure['listening']}")
        print(f"  env    : {exposure['env']}")
        print(f"  证书   : {exposure['cert']}")
        print()
        if failures:
            print(f"{len(failures)} 项未通过: {', '.join(failures)}")
        else:
            print("静态检查全部通过")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
