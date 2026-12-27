#!/usr/bin/env python3
"""Device check: a reply never renders above the message it answers.

Owner's `/restart` exchange came out inverted twice: the gateway stamped "♻ Restarting gateway…"
333 ms EARLIER than the tap it answered, so a time-ordered list put the answer above the question
(measured sort keys 1792820735643 vs 1792820735976). The fix makes `reply_to` beat the clock.

This gate builds that exact shape on purpose — a reply whose timestamp precedes its parent — because
it cannot be produced by sending messages normally:

  * an app row at T+333 ms (its tap time) and a node reply at T that quotes it;
  * the app must draw the parent first, then the reply;
  * a third, unrelated row keeps its chronological place (the reorder must not scramble the rest).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_reply_order.py
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import asyncpg

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"ro-node-{RUN}"
PROFILE = f"ro-{RUN}"
PARENT = f"parent-{RUN}"
REPLY = f"reply-{RUN}"
OTHER = f"other-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def db_url() -> str:
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_DB_URL="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("HERMESLINK_DB_URL missing")


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def screen_lines() -> list[str]:
    return [t for t in ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && "
                           "python3 emu_ui.py dump", 120).splitlines() if t.strip()]


async def main() -> int:
    conn = await asyncpg.connect(db_url())
    now_ms = int(time.time() * 1000)

    try:
        await conn.execute(
            "INSERT INTO nodes (node_id, agent_version, profiles) VALUES ($1, 'test', $2::jsonb) "
            "ON CONFLICT (node_id) DO UPDATE SET profiles = EXCLUDED.profiles",
            NODE, f'["{PROFILE}"]',
        )
        # parent: the user's own message, stamped at its tap time
        await conn.execute(
            """INSERT INTO messages (node_id, profile, direction, msg_id, kind, text, client_at_ms, created_at)
               VALUES ($1, $2, 'app', $3, 'message', $4, $5, now())""",
            NODE, PROFILE, PARENT, f"question {RUN}", now_ms + 333,
        )
        # reply: stamped 333 ms BEFORE the message it answers — the exact real-world shape
        await conn.execute(
            """INSERT INTO messages (node_id, profile, direction, msg_id, kind, text, reply_to, created_at)
               VALUES ($1, $2, 'node', $3, 'message', $4, $5, to_timestamp($6 / 1000.0))""",
            NODE, PROFILE, REPLY, f"answer {RUN}", PARENT, now_ms,
        )
        # an unrelated, later message
        await conn.execute(
            """INSERT INTO messages (node_id, profile, direction, msg_id, kind, text, created_at)
               VALUES ($1, $2, 'node', $3, 'message', $4, to_timestamp($5 / 1000.0))""",
            NODE, PROFILE, OTHER, f"later {RUN}", now_ms + 5000,
        )

        adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
        await asyncio.sleep(1.0)
        adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
            "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
        await asyncio.sleep(7.0)
        rows = screen_lines()
        joined = " | ".join(rows)

        parent_at = next((i for i, t in enumerate(rows) if f"question {RUN}" in t), -1)
        reply_at = next((i for i, t in enumerate(rows) if f"answer {RUN}" in t), -1)
        other_at = next((i for i, t in enumerate(rows) if f"later {RUN}" in t), -1)

        check("both rows are on screen", parent_at >= 0 and reply_at >= 0, joined[:200])
        check("the question is drawn above the answer to it",
              parent_at >= 0 and reply_at > parent_at, f"q={parent_at} a={reply_at}")
        check("the unrelated message keeps its place below them",
              other_at > reply_at > parent_at, f"q={parent_at} a={reply_at} o={other_at}")
    finally:
        await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM manifest WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await conn.close()
        print("cleanup: probe rows removed")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
