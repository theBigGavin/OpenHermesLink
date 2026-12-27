#!/usr/bin/env python3
"""§8-②: the agent can offer choices as buttons, and a tap continues the conversation.

The card pipeline (render, multi-device sync, `card.resolve`) shipped long ago; what was missing was
anything producing a card except a slash command. This gate covers the new half — the `offer_choices`
tool — and proves the wiring in both directions:

  * option normalisation (a blank value is a dead button; duplicates and unknown styles are dropped);
  * the tool refuses honestly when no link is up, instead of dropping the card;
  * with a real adapter attached to the live gateway the tool posts a choice card to the ACTIVE chat
    (the tool gets no chat_id in its kwargs — it has to find the conversation itself);
  * tapping that card (`POST /api/v1/card`) resolves it through the adapter and re-enters the
    inbound path as a normal user message carrying the label the user saw.

Run it as:
    cd ~/hermes_space/hermeslink/gw/tests
    HERMES_DISABLE_LAZY_INSTALLS=1 ~/hermes_space/hermeslink/.venv/bin/python offer_choices_test.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERMES = "/home/user/.hermes/hermes-agent"
sys.path.insert(0, HERMES)
sys.path.insert(0, "/home/user/hermes_space/hermeslink/plugin")

import aiohttp  # noqa: E402

from hermeslink import adapter as adapter_module  # noqa: E402
from hermeslink import choices  # noqa: E402
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"oc-node-{RUN}"
PROFILE = f"oc-{RUN}"

results = []


def _node_cred() -> str:
    """本测试的一次性节点凭据（共享 node token 在 STRICT=1 下被拒）。

    缓存一次：重复 mint 会轮换同一个 node_id 的 secret，第一次拿到的 token 立刻失效。
    """
    global __NODE_CRED
    try:
        return __NODE_CRED
    except NameError:
        pass
    __NODE_CRED = devhost.node_credential(NODE)
    return __NODE_CRED


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


def test_normalisation() -> None:
    opts = choices.normalize_options([
        "plain",
        {"value": "a", "label": "Option A", "style": "primary"},
        {"value": "  ", "label": "dead"},
        {"value": "a", "label": "duplicate"},
        {"value": "b", "style": "nonsense"},
        {"label": "no value"},
        None, 7,
    ])
    check("option normalisation", [o["value"] for o in opts] == ["plain", "a", "b"],
          json.dumps(opts, ensure_ascii=False))
    check("labels default to the value and unknown styles are dropped",
          opts[0]["label"] == "plain" and opts[2]["label"] == "b" and opts[2]["style"] == "",
          json.dumps(opts, ensure_ascii=False))
    capped = choices.normalize_options([{"value": f"v{i}"} for i in range(10)])
    check("at most six options are shown", len(capped) == choices.MAX_OPTIONS, str(len(capped)))


async def test_without_a_link() -> None:
    saved = adapter_module._LIVE_ADAPTERS
    adapter_module._LIVE_ADAPTERS = type(saved)()          # empty weak set
    try:
        out = json.loads(await choices.offer_choices({"title": "t", "options": [{"value": "x"}]}))
        check("no live link is reported, not swallowed", out.get("ok") is False, str(out))
    finally:
        adapter_module._LIVE_ADAPTERS = saved


async def main() -> int:
    cfg = env()
    app_hdr = {"Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"}

    test_normalisation()
    await test_without_a_link()

    adapter = adapter_module.HermesLinkAdapter(FakeConfig({
        "server": BASE.replace("http://", "ws://"),
        "token": _node_cred(),
        "node": NODE,
        "profiles": [PROFILE],
        "reconnect_backoff": "0.5",
    }))

    injected = []
    original_handle = adapter.handle_message

    async def capture(event):
        injected.append(event)
        return None

    async with aiohttp.ClientSession() as session:
        assert await adapter.connect(), "adapter failed to connect"
        await asyncio.sleep(0.8)

        # A turn is running in this chat: that is how the tool learns where the card goes.
        adapter._active_chat_id = PROFILE
        # ...and the tool runs AFTER that dispatch returned, so the remembered chat is what saves it.
        adapter._last_chat_id = PROFILE
        adapter._last_chat_at = time.monotonic()
        out = json.loads(await choices.offer_choices({
            "title": "选一个方案",
            "text": "两个都能跑通，区别在成本",
            "options": [
                {"value": "A", "label": "方案 A：省时", "style": "primary"},
                {"value": "B", "label": "方案 B：省钱"},
            ],
        }))
        check("the tool posts a card and returns its id", out.get("ok") is True and out.get("card_id"),
              str(out))
        card_id = str(out.get("card_id") or "")

        # The card must be stored against this profile with the agent's own options. The write is
        # the gateway's, not the node's: the frame is handed over, so give it a moment to land.
        await asyncio.sleep(1.2)
        async with session.get(f"{BASE}/api/v1/messages", params={"profile": PROFILE, "node": NODE},
                               headers=app_hdr) as resp:
            body = await resp.json()
        card_row = next((r for r in body.get("messages", []) if r.get("kind") == "card"), None)
        check("the card reached the app's history", card_row is not None,
              str([(r.get("kind"), r.get("text")) for r in body.get("messages", [])][:3]))
        meta = (card_row or {}).get("meta") or {}
        values = [o.get("value") for o in (meta.get("options") or [])]
        check("the card carries the model's options", values == ["A", "B"], str(values))
        check("the card is addressed to the active chat", (card_row or {}).get("profile") in (PROFILE, None),
              str((card_row or {}).get("profile")))

        # The tap: same endpoint the app calls.
        adapter.handle_message = capture
        try:
            async with session.post(f"{BASE}/api/v1/card", headers=app_hdr,
                                    json={"card_id": card_id, "value": "B"}) as resp:
                handed = await resp.json()
            check("the gateway hands the tap to the node", handed.get("ok") is True, str(handed)[:160])
            await asyncio.sleep(1.5)
        finally:
            adapter.handle_message = original_handle

        check("the tap comes back as a user message", len(injected) == 1,
              f"injected={[getattr(e, 'text', None) for e in injected]}")
        text = getattr(injected[0], "text", "") if injected else ""
        check("the message carries the label the user saw, not the raw value",
              text == "方案 B：省钱", f"text={text!r}")
        check("it arrives as a text message from that chat",
              getattr(getattr(injected[0], "source", None), "chat_id", None) == PROFILE,
              str(getattr(getattr(injected[0], "source", None), "chat_id", None)))

        # A second tap on the same card must not run twice.
        async with session.post(f"{BASE}/api/v1/card", headers=app_hdr,
                                json={"card_id": card_id, "value": "A"}) as resp:
            again = await resp.json()
        check("a repeat tap is refused", again.get("ok") is not True, str(again)[:120])

        # The realistic ordering: dispatch done, active field cleared, tool still has to find the chat.
        adapter._active_chat_id = None
        injected.clear()
        adapter.handle_message = capture
        try:
            out2 = json.loads(await choices.offer_choices({
                "title": "第二次提问",
                "options": [{"value": "yes", "label": "好"}, {"value": "no", "label": "不用"}],
            }))
            check("a later tool call still finds the chat that just spoke", out2.get("ok") is True, str(out2))
        finally:
            adapter.handle_message = original_handle

        # A stale memory must NOT be used when the node serves SEVERAL chats — a card in yesterday's
        # conversation is worse than an error. (With exactly one profile there is nothing to guess:
        # that fallback is deliberate and stays.)
        adapter._last_chat_at = time.monotonic() - (choices.LAST_CHAT_WINDOW_S + 60)
        saved_profiles = adapter._profiles
        adapter._profiles = [PROFILE, "another"]
        try:
            out3 = json.loads(await choices.offer_choices({
                "title": "过期提问", "options": [{"value": "x"}],
            }))
        finally:
            adapter._profiles = saved_profiles
        check("a stale chat is refused rather than guessed", out3.get("ok") is False, str(out3))

        await adapter.disconnect()

    # cleanup — psql, not the store: importing the plugin pulls Hermes' own path setup, after which
    # this project's venv modules are no longer importable in the same process.
    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
         f"DELETE FROM messages WHERE node_id = '{NODE}';"
         f"DELETE FROM profiles WHERE node_id = '{NODE}';"
         f"DELETE FROM manifest WHERE node_id = '{NODE}';"
         f"DELETE FROM nodes WHERE node_id = '{NODE}';"],
        check=False, capture_output=True,
    )
    print("cleanup: probe rows removed")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
