#!/usr/bin/env python3
"""Refuse to ship a handoff sequence that has no ceiling.

Why this exists
---------------
0.1.60 added the "the agent wrote a different document path" correction with no attempt cap, no
backoff and no dedupe: a model that kept repeating its stale path turned it into a ~1 msg/second
ping-pong (104 messages in three minutes, 2026-10-22), and the owner saw hundreds of identical
bubbles. The lesson is mechanical: **any code that sends messages in the user's name needs a
ceiling** — a maximum number of attempts, a bounded wait, and one driver per chat.

Where the ceiling lives changed on 2026-10-28: the sequence moved from the App into the GATEWAY
(a tap is the authorisation; a phone killed mid-way must not strand the claim). The ceilings moved
with it, so this gate checks the gateway for them — and checks that the App no longer keeps a
second copy, which is exactly how every step once fired twice.

Usage: python3 tools/check_auto_message_gates.py [appRoot]   (default: the cwd)
"""
import re
import sys
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
LINK = APP / "app/src/main/java/cd/hermes/hermeslink/Link.kt"
CHAT = APP / "app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt"
GW = APP.parent / "gw/hermeslink_gateway/app.py"
STORE = APP.parent / "gw/hermeslink_gateway/store.py"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str) -> None:
    results.append((bool(ok), name, detail))


for path in (LINK, GW):
    if not path.exists():
        print(f"FAIL cannot read {path}")
        sys.exit(1)
src = LINK.read_text(encoding="utf-8")
gw = GW.read_text(encoding="utf-8")
store = STORE.read_text(encoding="utf-8") if STORE.exists() else ""
executor = gw.split("async def _run_handoff", 1)[-1] if "_run_handoff" in gw else ""

# 1) The correction loop must be bounded, and the bound checked BEFORE sending.
check("HANDOFF_MAX_CORRECTIONS" in gw, "gateway correction cap",
      "the gateway must define how many wrong-path corrections it will send")
check(re.search(r"corrections\s*>=\s*self\.HANDOFF_MAX_CORRECTIONS", gw) is not None,
      "correction cap checked first",
      "the cap must gate the correction send, not follow it")

# 2) Waiting for the document must have a deadline, and a timeout must abort AND resolve.
check("HANDOFF_WRITE_TIMEOUT_S" in gw, "gateway write timeout",
      "waiting for HANDOFF_READY must have a deadline")
check(re.search(r"async def _handoff_abort\(.*?resolve_handoff", gw, re.S) is not None,
      "abort resolves the claim",
      "_handoff_abort() must resolve the server state, or every device keeps 「他端处理」")

# 3) One driver per chat.
check("self._handoff_tasks.get(key)" in gw, "single executor per chat",
      "a second /handoff/start must not spawn a parallel sequence")

# 4) Stop the turn first, or the instruction queues behind work that may never end.
check('"op": "stop"' in executor, "stops the turn first",
      "the executor must stop the running turn before sending the write instruction")

# 5) Exactly one owner: the App must not run its own copy.
check("onHandoffReady(row.node" not in src, "app does not trigger the sequence",
      "merge() must not call onHandoffReady(): the gateway owns the sequence")
start_fn = re.search(r"suspend fun startHandoff\(.*?\n    \}", src, re.S)
check(bool(start_fn) and "sendImmediate(" not in start_fn.group(0), "app only claims",
      "startHandoff() must stop after the claim; sending the instruction is the gateway's job")

# 6) The banner stays server-authoritative: claim through the CAS, resolve on the gateway.
check(re.search(r"client\.startHandoff\(", src) is not None, "handoff claimed via server CAS",
      "startHandoff() must call /handoff/start before showing progress")
check(re.search(r"api\?\.resolveHandoff\(", src) is not None, "handoff resolved server-side",
      "dismiss must clear the state on the gateway so every device agrees")
check("touch_handoff" in store, "lease refreshed while writing",
      "a long document must not look abandoned to the other devices")

# 7) The banner cannot outlive the server's `resolved`. The banner renders while state OR step OR
#    note exists, but the contacts poll used to reconcile only the state: a step claimed on this
#    device and never terminated (the terminal broadcast is missed on reconnect/doze) pinned
#    「交接进行中…」 to the chat until the process was killed (owner, 2026-10-28).
poll = src.split("fresh.forEach { row ->", 1)[-1][:1400] if "fresh.forEach { row ->" in src else ""
check(poll.count("handoffStep.remove") >= 1 and poll.count("handoffNote.remove") >= 1,
      "resolved clears local step and note",
      "the contacts poll must drop handoffStep AND handoffNote when the server says resolved, "
      "or a missed terminal broadcast leaves the banner on screen forever")
chat = CHAT.read_text(encoding="utf-8") if CHAT.exists() else ""
check("handoffNote.remove(profile)" not in chat, "no bare-profile note removal",
      "handoff maps are keyed by (node, profile); a bare profile removes a key that never exists")
# The reconciliation above only runs where there IS a poll. The contacts screen ticks every 15s,
# but that screen is not on top while you read a chat — so an open chat needs its own tick, or the
# banner waits for a navigation the user may never make.
check("Link.refreshContacts()" in chat, "open chat reconciles handoff state",
      "ChatScreen must refresh contacts on its own tick (TTL-gated): the contacts screen's poll "
      "never runs while a chat is open, which is exactly where a stuck banner lives")

failed = [r for r in results if not r[0]]
for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if not ok else ""))
if failed:
    print(f"\n{len(failed)} automated-message gate(s) missing: refusing to release.")
    sys.exit(1)
print(f"\nall {len(results)} automated-message gates present")
