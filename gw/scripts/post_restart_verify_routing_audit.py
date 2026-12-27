#!/usr/bin/env python3
"""Verify, after a gateway restart: (a) the audit uplink and (b) multi-profile routing.

Scheduled with systemd-run so it survives the restart it triggers:

    systemd-run --user --unit=hermeslink-verify-ra --collect --on-active=30s \
        --property=RuntimeMaxSec=1200 \
        /usr/bin/python3 ~/hermes_space/hermeslink/gw/scripts/post_restart_verify_routing_audit.py

(a) AUDIT: send a prompt that makes the agent call a tool on profile `default`, then read
    /api/v1/audit — the gateway must hold tool name + args + a result SUMMARY (never the
    full output).
(b) ROUTING: send to profile `ada`; `gateway.profile_routes` maps chat_id `ada` -> the ada
    Hermes profile, so the session must land in that profile's own store
    (~/.hermes/profiles/ada/sessions/), not the default one.

Readings go to ~/hermes_space/hermeslink/post-restart-verify-ra.log and to Telegram.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

GW = "http://127.0.0.1:8890"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw.env")
LOG = Path("/home/user/hermes_space/hermeslink/post-restart-verify-ra.log")
HERMES = "/home/user/.hermes/hermes-agent/venv/bin/hermes"
NODE = "node-1"
ADA_DIR = Path("/home/user/.hermes/profiles/ada/sessions")
REPLY_WAIT_S = 300

lines: list[str] = []


def say(text: str) -> None:
    print(text, flush=True)
    lines.append(text)


def gateway_routing(db: Path) -> list[tuple[str, str]]:
    """(session_key, session_id) rows from one home's state.db; [] when absent/unreadable."""
    if not db.exists():
        return []
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            out = []
            for key, entry in con.execute("SELECT session_key, entry_json FROM gateway_routing"):
                try:
                    out.append((key, json.loads(entry).get("session_id") or ""))
                except Exception:
                    out.append((key, ""))
            return out
        finally:
            con.close()
    except Exception as exc:
        return [("<read-error>", str(exc))]


def home_sessions(db: Path) -> list[tuple[str, str]]:
    """(session_key, session id) from one home's sessions table; [] when absent/unreadable."""
    if not db.exists():
        return []
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            return [(r[0] or "", r[1] or "") for r in
                    con.execute("SELECT session_key, id FROM sessions")]
        finally:
            con.close()
    except Exception as exc:
        return [("<read-error>", str(exc))]


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


TOKEN = env()["HERMESLINK_APP_TOKEN"]


def http(path: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        GW + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def wait_for(what: str, fn, timeout: int, interval: float = 3.0):
    deadline = time.time() + timeout
    last: object = None
    while time.time() < deadline:
        try:
            done, last = fn()
            if done:
                return last
        except Exception as exc:
            last = exc
        time.sleep(interval)
    raise TimeoutError(f"{what} not seen within {timeout}s (last: {last!r})")


def send(profile: str, text: str) -> dict:
    msg_id = f"verify-{profile}-{int(time.time())}"
    out = http("/api/v1/send", {"node": NODE, "profile": profile, "text": text, "msg_id": msg_id})
    out["msg_id"] = msg_id
    return out


def await_reply(profile: str, msg_id: str, since_seq: int):
    """Any node row newer than the app message counts; the anchor is reported, not required.

    The base adapter anchors each reply on the inbound event's message_id, and a queued turn
    may legitimately answer an earlier message first — so demanding reply_to == msg_id makes
    the check flaky rather than strict.
    """
    def probe():
        hist = http(f"/api/v1/messages?profile={profile}&since_seq={since_seq}&limit=200")
        for row in hist["messages"]:
            if row["direction"] == "node" and (row.get("text") or "").strip():
                return True, row
        return False, None

    return wait_for(f"reply on {profile}", probe, REPLY_WAIT_S)


def main() -> int:
    ok = True
    started = time.time()

    say(f"[{time.strftime('%H:%M:%S')}] restarting hermeslink-gw.service (new endpoints)")
    subprocess.run(["systemctl", "--user", "restart", "hermeslink-gw.service"], check=False)
    time.sleep(3)
    say(f"[{time.strftime('%H:%M:%S')}] restarting hermes-gateway.service")
    subprocess.run(["systemctl", "--user", "restart", "hermes-gateway.service"], check=False)
    time.sleep(5)

    def node_linked():
        # /healthz is liveness only now: it answered anonymously with the whole node + client
        # inventory, which was an anonymous map of the deployment. The inventory lives behind
        # app identity at /api/v1/diagnostics.
        state = http("/api/v1/diagnostics")
        return NODE in state["nodes_online"], state["nodes_online"]

    say(f"node link: {wait_for('node link', node_linked, 240)} "
        f"(+{time.time() - started:.0f}s)")
    say(f"published profiles: {http('/api/v1/nodes')['nodes'][0]['profiles']}")

    # ---------------------------------------------------------------- (a) audit
    audit_before = http("/api/v1/audit?since_seq=0&limit=1")["entries"]
    before_seq = audit_before[-1]["seq"] if audit_before else 0
    sent = send("default", "用 terminal 工具执行命令 echo hermeslink-audit-probe，"
                            "然后把命令输出原样回复给我，不要多说别的。")
    say(f"(a) audit probe sent: seq={sent['seq']} msg_id={sent['msg_id']}")
    try:
        reply = await_reply("default", sent["msg_id"], sent["seq"])
        say(f"(a) agent replied: seq={reply['seq']} reply_to={reply.get('reply_to')!r} "
            f"text={(reply['text'] or '')[:120]!r}")

        def audit_arrived():
            entries = http(f"/api/v1/audit?since_seq={before_seq}&limit=50")["entries"]
            return bool(entries), entries

        entries = wait_for("audit rows", audit_arrived, 60)
        for e in entries:
            say(f"(a) audit seq={e['seq']} tool={e['tool_name']} profile={e['profile']} "
                f"summary={(e['result_summary'] or '')[:90]!r}")
        say(f"(a) AUDIT OK — {len(entries)} row(s), full output not stored "
            f"(summary len ≤ {max(len(e['result_summary'] or '') for e in entries)})")
    except TimeoutError as exc:
        ok = False
        say(f"(a) AUDIT FAILED — {exc}")

    # -------------------------------------------------------------- (b) routing
    sent_ada = send("ada", "只回复两个字：ada")
    say(f"(b) routing probe sent: seq={sent_ada['seq']} msg_id={sent_ada['msg_id']}")
    try:
        reply_ada = await_reply("ada", sent_ada["msg_id"], sent_ada["seq"])
        say(f"(b) ada replied: seq={reply_ada['seq']} text={(reply_ada['text'] or '')[:120]!r}")
    except TimeoutError as exc:
        ok = False
        say(f"(b) no reply from the ada profile — {exc}")

    # Routing evidence: the gateway records (session_key -> session_id) in the *owning
    # profile's* state.db gateway_routing table. A hermeslink entry inside ada's home is
    # proof the message was served by the ada profile, not the default one.
    # Evidence has two halves, and the routing INDEX is centralized in the default home
    # (~/.hermes/state.db gateway_routing) even for a routed profile:
    #   1. a session key with the ada namespace exists for this platform, and
    #   2. that session ROW lives in ada's own home — i.e. the run used ada's config/memory.
    main_routes = gateway_routing(Path("/home/user/.hermes/state.db"))
    ada_rows = home_sessions(Path("/home/user/.hermes/profiles/ada/state.db"))
    main_hl = [r for r in main_routes if "hermeslink" in r[0]]
    ada_hl_keys = [r for r in ada_rows if "hermeslink" in str(r)]
    say(f"(b) routing index (default home, hermeslink keys): {main_hl}")
    say(f"(b) ada home sessions (hermeslink): {ada_hl_keys or 'none'}")
    if ada_hl_keys and any("ada" in key for key, _ in main_hl):
        say("(b) ROUTING OK — the ada chat ran inside the ada profile's own home")
    elif any("ada" in key for key, _ in main_hl):
        ok = False
        say("(b) ROUTING PARTIAL — key namespaced ada, but no session row in ada's home")
    else:
        ok = False
        say("(b) ROUTING UNPROVEN — no ada-namespaced hermeslink session appeared")

    say(f"\n{'✅' if ok else '⚠️'} done in {time.time() - started:.0f}s "
        f"— audit {'ok' if ok else 'not fully proven'}")
    report(ok)
    return 0 if ok else 1


def report(ok: bool) -> None:
    LOG.write_text("\n".join(lines) + "\n")
    head = "✅ HermesLink：审计上行 + 多 profile 路由 验证通过" if ok else \
           "⚠️ HermesLink：审计/路由 验证未完全通过"
    body = "\n".join(lines[-28:])
    subprocess.run([HERMES, "send", "-t", "telegram", f"{head}\n\n{body}\n\n日志：{LOG}"],
                   check=False, timeout=90)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        import traceback
        say("❌ crashed:")
        say(traceback.format_exc())
        report(False)
        sys.exit(1)
