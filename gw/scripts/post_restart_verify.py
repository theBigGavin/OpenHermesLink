#!/usr/bin/env python3
"""Post-restart verification: close the last hop of App -> gateway -> plugin -> Hermes.

Run by systemd-run (outside the gateway cgroup, so the restart it triggers cannot kill it):

    systemd-run --user --unit=hermeslink-postverify --on-active=15s \
        /usr/bin/python3 ~/hermes_space/hermeslink/gw/scripts/post_restart_verify.py

It (1) restarts hermes-gateway.service, (2) waits for this node to link up to the gateway,
(3) sends an app message through the gateway REST API, (4) waits for the REAL Hermes agent
reply to land in the store, (5) reports readings to Telegram via `hermes send`.

Readings are written to ~/hermes_space/hermeslink/post-restart-verify.log. Token values are
read from the env file and never printed.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

GW = "http://127.0.0.1:8890"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw.env")
LOG = Path("/home/user/hermes_space/hermeslink/post-restart-verify.log")
HERMES = "/home/user/.hermes/hermes-agent/venv/bin/hermes"
NODE = "node-1"
PROFILE = "default"
PROMPT = "HermesLink 全链路自测：只回复两个字：pong"
REPLY_WAIT_S = 300
LINK_WAIT_S = 180

lines: list[str] = []


def say(text: str) -> None:
    print(text, flush=True)
    lines.append(text)


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


def http(path: str, token: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        GW + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def wait_for(what: str, fn, timeout: int, interval: float = 2.0):
    deadline = time.time() + timeout
    last: object = None
    while time.time() < deadline:
        try:
            done, last = fn()
            if done:
                return last
        except Exception as exc:  # transient during startup
            last = exc
        time.sleep(interval)
    raise TimeoutError(f"{what} not reached within {timeout}s (last: {last!r})")


def main() -> int:
    cfg = env()
    app_token = cfg["HERMESLINK_APP_TOKEN"]
    started = time.time()

    if "--dry" in sys.argv:
        # Plumbing check only: no restart, no waiting. Safe to run any time.
        health = http("/api/v1/diagnostics", app_token)
        say(f"[dry] gateway: ok={health['ok']} protocol={health['protocol']} "
            f"nodes_online={health['nodes_online']}")
        contacts = http("/api/v1/contacts", app_token)
        say(f"[dry] app token accepted; contacts={len(contacts['contacts'])}")
        say("[dry] OK — scheduling is safe (no restart performed)")
        return 0

    say(f"[{time.strftime('%H:%M:%S')}] restarting hermes-gateway.service")
    subprocess.run(["systemctl", "--user", "restart", "hermes-gateway.service"], check=False)
    time.sleep(5)

    def gateway_up():
        try:
            with urllib.request.urlopen(GW + "/healthz", timeout=5) as resp:
                return True, json.loads(resp.read())
        except Exception as exc:
            return False, exc

    health = wait_for("hermeslink gateway", gateway_up, 60)
    say(f"gateway: db={health['db']} protocol={health['protocol']}")

    def node_linked():
        # The node inventory is no longer on /healthz (it was an anonymous deployment map);
        # it lives behind app identity at /api/v1/diagnostics.
        state = http("/api/v1/diagnostics", app_token)
        return NODE in state["nodes_online"], state["nodes_online"]

    online = wait_for(f"node {NODE} link", node_linked, LINK_WAIT_S)
    say(f"node linked: {online} (+{time.time() - started:.0f}s)")

    msg_id = f"verify-{int(started)}"
    sent = http("/api/v1/send", app_token, {
        "node": NODE, "profile": PROFILE,
        "text": PROMPT, "msg_id": msg_id,
    })
    say(f"app->gateway: seq={sent['seq']} delivered={sent['delivered']} msg_id={msg_id}")
    if not sent.get("delivered"):
        say("❌ gateway did not push the message to the node")

    def reply_landed():
        hist = http(f"/api/v1/messages?profile={PROFILE}&since_seq=0&limit=200", app_token)
        for row in hist["messages"]:
            if row["direction"] == "node" and row.get("reply_to") == msg_id:
                return True, row
        return False, None

    try:
        reply = wait_for("Hermes agent reply", reply_landed, REPLY_WAIT_S)
    except TimeoutError as exc:
        say(f"❌ {exc}")
        say("   排查：journalctl --user -u hermes-gateway.service | grep -i hermeslink")
        say("        journalctl --user -u hermeslink-gw.service -n 50")
        report(False, started)
        return 1

    assert reply is not None
    text = (reply["text"] or "").strip().replace("\n", " ")
    say(f"agent reply: seq={reply['seq']} len={len(reply['text'] or '')} reply_to={reply['reply_to']}")
    say(f"  text: {text[:200]}")
    say(f"✅ FULL CHAIN OK in {time.time() - started:.0f}s "
        f"(app -> gateway -> plugin -> Hermes -> reply -> store) msg_id={msg_id}")
    report(True, started)
    return 0


def report(ok: bool, started: float) -> None:
    LOG.write_text("\n".join(lines) + "\n")
    head = "✅ HermesLink 全链路打通" if ok else "⚠️ HermesLink 全链路未打通"
    body = "\n".join(lines)
    message = f"{head}（重启后自检）\n\n{body}\n\n日志：{LOG}"
    try:
        subprocess.run([HERMES, "send", "-t", "telegram", message], check=False, timeout=60)
    except Exception as exc:
        print(f"report send failed: {exc}", file=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        import traceback
        say("❌ verification crashed:")
        say(traceback.format_exc())
        report(False, time.time())
        sys.exit(1)
