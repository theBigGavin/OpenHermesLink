#!/usr/bin/env python3
"""Device check: 收藏夹会话不该有 LLM 装饰（A-502）。

Owner 报（2026-11-29）：收藏夹是一条**本地、无节点、不接 LLM** 的会话，可它在屏幕上长得跟
普通 agent 会话一样 —— 消息视口顶部挂着「模型 · provider」状态浮层（没有模型就写
「Unknown — send /model to see」），点标题还能进详情页，详情页里是合成节点 `_favorites`、
`offline` 在线态、`Switch model`、`Start handoff`。这些全是 LLM 装饰，收藏夹根本不该有。

M-442 只修了标题栏（书签图标 + 本地副标题）与会话列表（不画在线灯）。本门禁把剩下的两处钉住：
  ① 消息视口顶部的**模型状态浮层**；
  ② 标题可点进的**详情页**（LLM profile 页）。

判据走真实用户路径（打开会话 → 读屏），只认读数、不看代码：

  收藏夹：打开 `manifest.favorites` 指的那条会话 → 断言屏幕上**没有**模型状态浮层文案、
          标题栏**没有**合成 node id；再点标题 → 断言**没有**进入 LLM 详情页
          （不出现 `Switch model` / `Current model`）。
  普通会话对照组：种一个一次性 node/profile（节点桩在线）→ 打开会话 → 断言模型状态浮层**在**、
                点标题**能**进详情页。对照组证明「模型浮层 / 详情页」这套夹具本身是通的，
                也挡住「把模型/详情页从全 App 删光」这条假绿。

为什么要对照组：只有「对照组有、收藏夹没有」才能把「收藏夹漏装 LLM 装饰」与「夹具/靶坏了」
分开。对照组红时本门禁如实报环境类红，不把收藏夹结论当产品红。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_favorites_no_llm_chrome.py

需要 staging 网关（:9890）+ 靶上 App 指向 staging；用一次性 node/profile 做对照，跑完删自己的行。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import urllib.request

import aiohttp

import devhost
import device_ui as ui

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"favchrome-node-{RUN}"
PROFILE = f"favchrome-{RUN}"

# English文案（门禁把界面语言固定成 en，见 device_ui.launch_app）。模型状态浮层在没有模型时
# 渲染 `profile_model_unknown`；详情页的入口动作是 `profile_switch_model`。这两个串就是 LLM 装饰
# 的读数锚点 —— 收藏夹整屏都不该出现它们。
MODEL_UNKNOWN_EN = "Unknown — send /model to see"
SWITCH_MODEL_EN = "Switch model"

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def token() -> str:
    return devhost.env_value("HERMESLINK_APP_TOKEN")


def screen() -> str:
    """On-screen text as one string (device_ui.screen joins rows with ` | `)."""
    return ui.screen()


def wait_screen(pred, timeout: float, what: str) -> tuple[bool, str]:
    end = time.time() + timeout
    text = ""
    while time.time() < end:
        text = screen()
        if pred(text):
            return True, text
        time.sleep(1.5)
    print(f"    (timed out after {timeout:.0f}s waiting for {what})", flush=True)
    return False, text


def manifest() -> dict:
    req = urllib.request.Request(BASE + "/api/v1/manifest",
                                 headers={"Authorization": f"Bearer {token()}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read() or b"{}")


def chat_open_logged(node: str, profile: str) -> bool:
    """Did the App itself log 'chat open node=<node> profile=<profile>' since the last clear?

    A composer alone is not proof on the shared AVD: the App can be sitting in another lane's chat
    with a composer up, so a deep link that did not navigate would read as "our chat opened".
    """
    out = ui.adb("logcat", "-d", "-s", "HermesLink:V")
    return f"chat open node={node} profile={profile}" in out


def open_chat(node: str, profile: str) -> tuple[bool, str]:
    """Cold-start the app deep-linked into (node, profile); prove THAT chat + composer are up.

    Retries: on the loaded/long-running AVD `am start -S` occasionally lands on the list instead of
    the chat, which must not be read as a product defect (`chat_open_logged` is the identity check).
    """
    text = ""
    for attempt in range(1, 4):
        ui.adb("shell", "am", "force-stop", PKG)
        # A leftover system photo picker / keyguard shade survives the app's force-stop and sits on
        # top, so the deep link opens behind it and the composer never shows (measured 2026-11-29).
        ui.adb("shell", "am", "force-stop", "com.google.android.providers.media.module")
        for _ in range(2):
            ui.adb("shell", "input", "keyevent", "KEYCODE_BACK")
            time.sleep(0.4)
        time.sleep(1.0)
        ui.adb("logcat", "-c")
        ui.adb("shell", "am", "start", "-S", "-n", f"{PKG}/.MainActivity",
               "--es", "hl_locale", "en",
               "--es", "hl_open_profile", profile, "--es", "hl_open_node", node)
        time.sleep(2.0)
        ui.adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
        ui.adb("shell", "wm", "dismiss-keyguard")
        end = time.time() + 45
        while time.time() < end:
            text = screen()
            if chat_open_logged(node, profile) and "Attach image" in text and "Send" in text:
                return True, text
            time.sleep(1.5)
        print(f"    (open attempt {attempt}/3: {node}/{profile} composer not up, retrying)", flush=True)
    return False, text


async def seed_control_node(node_tok: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.4)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": f"favchrome seed {RUN}", "msg_id": f"favchrome-seed-{RUN}",
        }))
        await asyncio.sleep(0.5)
        await ws.close()


def tap_title(title: str) -> str:
    """Tap the AppTopBar title. Compose renders the title as text; exact-tap the owner title.

    Favorites renders ONE text node (the owner title), so an exact tap works. A normal chat renders
    the title as separate `profile` / ` · ` / `node` nodes, so callers pass a substring and this
    falls back to a contains-tap.
    """
    hit = ui.ui("tap", title)
    if hit == "tapped":
        return hit
    return ui.ui("tap-contains", title)


async def favorites_case(fav_node: str, fav_profile: str, fav_title: str) -> None:
    opened, text = open_chat(fav_node, fav_profile)
    check("favorites: the favorites conversation opens with a composer", opened, text[:160])
    if not opened:
        return
    # ① 模型状态浮层：收藏夹整屏都不该有模型装饰（含「未知模型」占位）。
    check("favorites: no model status chrome on the chat screen",
          MODEL_UNKNOWN_EN not in text, text[:200])
    # 收藏夹标题栏是书签名，不该把合成 node id 画出来。
    check("favorites: the header does not print the synthetic node id",
          fav_node not in text, text[:200])
    # ② 详情页：点标题不该进 LLM profile 页（收藏夹没有模型/在线态/交接可谈）。
    before = text
    tap_title(fav_title)
    time.sleep(3.0)
    after = screen()
    check("favorites: tapping the title does not open the LLM detail page",
          SWITCH_MODEL_EN not in after and MODEL_UNKNOWN_EN not in after and fav_node not in after,
          f"title={fav_title!r} after={after[:220]}")
    print(f"    favorites before={before[:80]!r}", flush=True)


async def control_group() -> bool:
    """Run the normal-conversation control; True only when its LLM chrome really shows."""
    tok = devhost.node_credential(NODE)
    await seed_control_node(tok)
    ui.adb("logcat", "-c")
    opened, text = open_chat(NODE, PROFILE)
    check("control: normal conversation opens with a composer", opened, text[:160])
    if not opened:
        print("    control could not even open — 夹具/环境红，收藏夹结论不成立", flush=True)
        return False
    # 模型状态浮层必须在：这正是「把模型/详情页从全 App 删光」会打破的那格。
    ok, text = wait_screen(lambda t: MODEL_UNKNOWN_EN in t, 20, "the model status chrome")
    check("control: the model status chrome is present on a normal conversation", ok, text[:200])
    # 详情页必须能进：点标题出现 Switch model。
    # The non-favorites header renders the title as separate text nodes (`profile` / ` · ` / `node`),
    # so tap the profile substring, not the composed "node · profile" string.
    tap_title(PROFILE)
    ok2, after = wait_screen(lambda t: SWITCH_MODEL_EN in t, 20, "the LLM detail page")
    check("control: tapping the title opens the LLM detail page", ok2,
          f"profile={PROFILE!r} after={after[:220]}")
    return ok and ok2


async def cleanup_control() -> None:
    import asyncpg
    conn = await asyncpg.connect(devhost.db_url())
    try:
        await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    finally:
        await conn.close()


async def main() -> int:
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    try:
        fav = (manifest().get("favorites") or {})
    except Exception as exc:
        print(f"!! fixture: cannot read /api/v1/manifest favorites: {exc}")
        return 1
    fav_node = str(fav.get("node") or "").strip()
    fav_profile = str(fav.get("profile") or "").strip()
    fav_title = str(fav.get("title") or "").strip() or fav_profile
    check("the gateway declares a favorites session (manifest.favorites)", bool(fav_node and fav_profile),
          f"{fav_node}/{fav_profile} title={fav_title!r} — 缺了是夹具/网关前置，不是产品缺陷")
    if not fav_node or not fav_profile:
        return 1

    control_ok = False
    try:
        control_ok = await control_group()
        await favorites_case(fav_node, fav_profile, fav_title)
    finally:
        try:
            await cleanup_control()
        except Exception as exc:
            print(f"cleanup control failed (ignored): {exc}")

    print(f"\ncontrol_ok={control_ok}", flush=True)
    bad = results.count(False)
    print(f"{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
