#!/usr/bin/env python3
"""M-441 收藏夹会话（网关侧）门禁 —— 全部用**服务端读数**，不依赖客户端 UI。

owner 2026-11-06 原话：hermeslink 要有一个「收藏夹会话」（类似微信的文件传输助手），
把不需要 LLM 处理的文字/链接/图片丢进去，多端共享、长期留存。

本单只做**网关侧**：收藏夹是一个合成的 `(node, profile)` 会话，消息进既有的 `messages` 表、
照常广播给订阅它的设备；附件走既有媒体链路（media_id + /m/ 直连腿）；但网关**从不**把它投给
节点 —— 没有 `deliver` 帧就没有 agent turn，也就不可能有 run 或 token 消耗。

本门禁自建一台临时网关进程（worktree 里的新代码）+ 一个临时 Postgres 库 + 临时媒体目录，
跑完即拆（不碰生产/暂存的任何数据、不重启任何 systemd 服务）。三段实测对应 story 的判据：

  ① 向收藏夹 POST 一条文本 + 一条带图附件 → 库里有行（profile=favorites）且广播帧发出；
  ② 订阅该会话的读端（WS 广播帧 + GET /api/v1/messages）都能看到这两条；
  ③ 不触发 LLM：丢前后**没有任何节点收到帧**（fake node 收帧=0、诊断 node_deliveries=0）——
     顺带证明保留 node id 不能被真节点占用（否则"不触发 LLM"就是空话）。

持久化：拆掉网关进程后再起一个（同一临时库），GET /api/v1/messages 仍在。

    ~/hermes_space/wt/gw-plugin/.venv/bin/python gw/tests/favorites_session_test.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

# --- 环境必须在 import 网关模块之前定好（MEDIA_DIR 等是 import 期常量）-------------------
# 选一台网关的 env 文件拿凭据：暂存优先（与设备门禁同源），退化到生产 env 文件（值不打印）。
_ENV_CANDIDATES = [
    Path.home() / ".hermes" / "hermeslink-gw-staging.env",
    Path.home() / ".hermes" / "hermeslink-gw.env",
]
ENV_FILE = next((p for p in _ENV_CANDIDATES if p.exists()), None)

_TMP_MEDIA = tempfile.mkdtemp(prefix="hl-fav-media-")
_DB_NAME = f"hermeslink_favtest_{os.getpid()}"
_TMP_DB_URL = ""


def _read_env(path: Path) -> dict:
    out = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


if ENV_FILE is not None:
    _CFG = _read_env(ENV_FILE)
    os.environ["HERMESLINK_GW_ENV"] = str(ENV_FILE)          # Settings 用这台网关的凭据
    # 这台临时网关以文件为 EnvironmentFile（systemd 在真服务上做的同一件事）：把该文件的
    # HERMESLINK_* 灌进进程环境（值不打印），否则 media_sign / TLS / VNC 这类直接读 os.environ
    # 的模块拿不到配置 —— 真服务不会遇到，因为 systemd 已经灌过。
    for _k, _v in _CFG.items():
        if _k.startswith("HERMESLINK_"):
            os.environ.setdefault(_k, _v)
    os.environ["HERMESLINK_MEDIA_DIR"] = _TMP_MEDIA           # 媒体只落临时目录
    _BASE_DB_URL = _CFG.get("HERMESLINK_DB_URL", "")
else:  # pragma: no cover - 正常宿主上两个文件至少有一个
    _BASE_DB_URL = ""

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # gw/ 在路径里

import aiohttp  # noqa: E402

from hermeslink_gateway import PROTOCOL_VERSION, Settings, create_app  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


# ----------------------------------------------------------------- 临时库

async def _make_temp_db() -> str:
    import asyncpg

    admin = await asyncpg.connect(_BASE_DB_URL, timeout=10)
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{_DB_NAME}"')
        await admin.execute(f'CREATE DATABASE "{_DB_NAME}"')
    finally:
        await admin.close()
    return _BASE_DB_URL.rsplit("/", 1)[0] + "/" + _DB_NAME


async def _drop_temp_db() -> None:
    import asyncpg

    admin = await asyncpg.connect(_BASE_DB_URL, timeout=10)
    try:
        await admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=$1 AND pid<>pg_backend_pid()",
            _DB_NAME,
        )
        await admin.execute(f'DROP DATABASE IF EXISTS "{_DB_NAME}"')
    finally:
        await admin.close()


# ----------------------------------------------------------------- 服务器脚手架

async def _serve(settings: Settings):
    from aiohttp import web

    app = create_app(settings)
    runner = web.AppRunner(app, shutdown_timeout=5)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, port


def _new_settings() -> Settings:
    return Settings()


# ----------------------------------------------------------------- WS 辅助

async def _app_hello(session, ws_base: str, app_token: str, profiles: list[dict]):
    """Open the App's single WS, subscribe, wait for hello.ack; return (ws, frames, task)."""
    ws = await session.ws_connect(f"{ws_base}/app",
                                  headers={"Authorization": f"Bearer {app_token}"}, heartbeat=None)
    frames: list[dict] = []

    async def reader():
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                frames.append(json.loads(msg.data))

    task = asyncio.create_task(reader())
    await ws.send_str(json.dumps({"op": "hello", "profiles": profiles, "since_seq": 0,
                                  "client_id": f"favtest-{int(time.time())}"}))
    deadline = time.time() + 10
    while time.time() < deadline:
        if any(f.get("op") == "hello.ack" for f in frames):
            return ws, frames, task
        await asyncio.sleep(0.05)
    raise TimeoutError("no hello.ack")


async def _node_hello(session, ws_base: str, token: str, node_id: str, profiles: list[str]):
    """Open a node WS, declare it; return (ws, frames, task) after hello.ack."""
    ws = await session.ws_connect(f"{ws_base}/node",
                                  headers={"Authorization": f"Bearer {token}"}, heartbeat=None)
    frames: list[dict] = []

    async def reader():
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                frames.append(json.loads(msg.data))

    task = asyncio.create_task(reader())
    await ws.send_str(json.dumps({"op": "hello", "protocol": PROTOCOL_VERSION, "node": node_id,
                                  "profiles": profiles, "since_seq": 0}))
    deadline = time.time() + 10
    while time.time() < deadline:
        if any(f.get("op") == "hello.ack" for f in frames):
            return ws, frames, task
        await asyncio.sleep(0.05)
    raise TimeoutError("node got no hello.ack")


async def _wait_for(frames: list[dict], pred, timeout: float):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for f in list(frames):
            if pred(f):
                return f
        await asyncio.sleep(0.05)
    return None


async def _get_json(session, url: str, token: str):
    async with session.get(url, headers={"Authorization": f"Bearer {token}"}) as r:
        return r.status, json.loads(await r.text() or "{}")


async def _post_json(session, url: str, token: str, body: dict):
    async with session.post(url, headers={"Authorization": f"Bearer {token}"},
                            data=json.dumps(body).encode()) as r:
        return r.status, json.loads(await r.text() or "{}")


# ----------------------------------------------------------------- 主流程

async def run() -> int:
    global _TMP_DB_URL
    _TMP_DB_URL = await _make_temp_db()
    os.environ["HERMESLINK_DB_URL"] = _TMP_DB_URL
    settings = _new_settings()
    app_token = settings.app_token
    node_token = settings.node_token
    fav_node, fav_profile = settings.favorites_node, settings.favorites_profile
    print(f"[gw/tests] temp db = {_DB_NAME}, favorites = {fav_node}/{fav_profile}, "
          f"media dir = {_TMP_MEDIA}", file=sys.stderr)

    runner, port = await _serve(settings)
    http = f"http://127.0.0.1:{port}"
    ws_base = f"ws://127.0.0.1:{port}"
    guest_node = f"favtest-guest-{int(time.time())}"

    try:
        async with aiohttp.ClientSession() as session:
            # ---- 发现：收藏夹在 contacts 里，且 manifest 声明了坐标 ----------------------
            st, body = await _get_json(session, f"{http}/api/v1/contacts", app_token)
            fav = next((c for c in body.get("contacts", [])
                        if c.get("node_id") == fav_node and c.get("profile") == fav_profile), None)
            check("[1] 收藏夹会话在 /api/v1/contacts 里可见（favorites=true）",
                  st == 200 and fav is not None and fav.get("favorites") is True,
                  f"status={st} row={ {k: fav.get(k) for k in ('node_id', 'profile', 'title', 'favorites')} if fav else None }")

            st, body = await _get_json(session, f"{http}/api/v1/manifest", app_token)
            favm = (body.get("favorites") or {})
            check("[2] /api/v1/manifest 声明收藏夹坐标（M-442 读这里，不硬编码）",
                  st == 200 and favm.get("node") == fav_node and favm.get("profile") == fav_profile,
                  f"status={st} favorites={favm}")

            # 合成 node 不该混进「节点」清单（它不是一台机器）
            st, body = await _get_json(session, f"{http}/api/v1/nodes", app_token)
            check("[3] 合成的收藏夹 node 不出现在 /api/v1/nodes",
                  all(n.get("node_id") != fav_node for n in body.get("nodes", [])),
                  f"nodes={[n.get('node_id') for n in body.get('nodes', [])]}")

            # ---- 订阅读端 + 一个会偷偷等投递的 fake node --------------------------------
            app_ws, app_frames, app_task = await _app_hello(
                session, ws_base, app_token,
                [{"node": fav_node, "profile": fav_profile}])
            check("[4] App 订阅收藏夹会话并拿到 hello.ack", True,
                  f"profiles={len(app_frames)} frame(s)")
            st, cred = await _post_json(session, f"{http}/api/v1/nodes/credential", app_token,
                                        {"node_id": guest_node})
            guest_tok = cred.get("credential", "")
            node_ws, node_frames, node_task = await _node_hello(
                session, ws_base, guest_tok, guest_node, ["default"])
            check("[5] 探针节点（guest）已上线（它必须收不到任何收藏帧）", True, guest_node)

            # ---- ① 丢一条文本 ----------------------------------------------------------
            st, sent = await _post_json(session, f"{http}/api/v1/send", app_token, {
                "node": fav_node, "profile": fav_profile,
                "text": "收藏夹文本·不需要 LLM", "client_at": int(time.time() * 1000),
            })
            check("[6] POST 文本 → 落库并报告已送达（delivered=true，不排队等节点）",
                  st == 200 and sent.get("delivered") is True and sent.get("queued") is False
                  and int(sent.get("seq") or 0) > 0,
                  f"status={st} body={sent}")
            text_seq = int(sent.get("seq") or 0)

            live = await _wait_for(app_frames,
                                   lambda f: f.get("op") == "message" and f.get("seq") == text_seq, 10)
            check("[7] 订阅端收到实时广播帧（op=message，profile=favorites）",
                  live is not None and live.get("profile") == fav_profile
                  and live.get("direction") == "app" and live.get("node") == fav_node,
                  f"frame={ {k: live.get(k) for k in ('op', 'profile', 'node', 'direction', 'seq')} if live else None }")

            # ---- ①b 丢一条带图附件 -----------------------------------------------------
            png = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
                   + b"\x00\x00\x00\x0dIHDR" + b"\x00" * 64)  # 内容不合法无所谓：只要有字节
            sha = hashlib.sha256(png).hexdigest()
            async with session.post(f"{http}/api/v1/media",
                                    headers={"Authorization": f"Bearer {app_token}",
                                             "Content-Type": "image/png",
                                             "X-SHA256": sha, "X-Filename": "fav.png"},
                                    data=png) as r:
                up = json.loads(await r.text() or "{}")
            media_id = str(up.get("media_id") or "")
            check("[8] 图片走既有媒体链路上传成功（拿到 media_id）", bool(media_id),
                  f"media_id={media_id[:10]}… bytes={up.get('bytes')}")

            st, sent2 = await _post_json(session, f"{http}/api/v1/send", app_token, {
                "node": fav_node, "profile": fav_profile,
                "text": "收藏夹图片", "attachments": [{"media_id": media_id}],
                "client_at": int(time.time() * 1000),
            })
            att_seq = int(sent2.get("seq") or 0)
            check("[9] POST 带图附件 → 落库并报告已送达", st == 200 and sent2.get("delivered") is True
                  and att_seq > text_seq, f"status={st} seq={att_seq}")
            live2 = await _wait_for(app_frames,
                                    lambda f: f.get("op") == "message" and f.get("seq") == att_seq, 10)
            check("[10] 账户端收到第二条实时帧", live2 is not None, f"seq={att_seq}")

            # ---- ② 读端：GET /api/v1/messages 看得到这两条 -----------------------------
            st, hist = await _get_json(
                session, f"{http}/api/v1/messages?node={fav_node}&profile={fav_profile}", app_token)
            rows = hist.get("messages", [])
            seqs = {r.get("seq") for r in rows}
            att_row = next((r for r in rows if r.get("seq") == att_seq), {})
            atts = att_row.get("attachments") or []
            check("[11] GET /api/v1/messages 返回这两条（文本 + 带图）",
                  st == 200 and text_seq in seqs and att_seq in seqs,
                  f"status={st} rows={len(rows)} seqs={sorted(seqs)[-3:]}")
            check("[12] 附件经媒体链路解析（media_id + 签名 uri，与普通会话同一套）",
                  atts and atts[0].get("media_id") == media_id and "/m/" in (atts[0].get("uri") or ""),
                  f"attachments={ [{k: a.get(k) for k in ('media_id', 'sha256')} for a in atts] }")

            # ---- ③ 不触发 LLM：没有任何节点收到帧 --------------------------------------
            await asyncio.sleep(0.8)  # 给任何"错误的投递"足够时间到达探针节点
            delivers = [f for f in node_frames if f.get("op") == "deliver"]
            fav_deliver = [f for f in node_frames
                           if (f.get("target") or {}).get("profile") == fav_profile]
            check("[13] 探针节点收到 0 条 deliver 帧（收藏消息从不投给节点 ⇒ 不建 run/不耗 token）",
                  not delivers and not fav_deliver,
                  f"guest frames={ [f.get('op') for f in node_frames] }")
            st, diag = await _get_json(session, f"{http}/api/v1/diagnostics", app_token)
            favstats = diag.get("favorites") or {}
            check("[14] 诊断读数：ingested≥2 且 node_deliveries=0",
                  st == 200 and int(favstats.get("ingested", 0)) >= 2
                  and int(favstats.get("node_deliveries", 0)) == 0,
                  f"favorites={favstats}")

            # ---- 保留 node id：真节点不许占用它 ---------------------------------------
            # 用共享 node token（不绑定具体节点）去冒充收藏夹 node；无论被 401 拦下还是被
            # _handshake 以 "reserved node id" 拒掉，结论都一样：它不能成为收藏夹的投递目标。
            reserved_rejected = False
            detail = ""
            try:
                async with session.ws_connect(
                        f"{ws_base}/node", headers={"Authorization": f"Bearer {node_token}"},
                        heartbeat=None) as ws_r:
                    await ws_r.send_str(json.dumps({
                        "op": "hello", "protocol": PROTOCOL_VERSION, "node": fav_node,
                        "profiles": [fav_profile], "since_seq": 0}))
                    deadline = time.time() + 5
                    while time.time() < deadline:
                        msg = await asyncio.wait_for(ws_r.receive(), timeout=5)
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            break
                        fr = json.loads(msg.data)
                        if fr.get("op") == "error":
                            reserved_rejected = "reserved" in (fr.get("error") or "")
                            detail = f"error={fr.get('error')}"
                            break
                        if fr.get("op") == "hello.ack":
                            detail = "ACCEPTED as a node — 保留 id 被占用"
                            break
            except aiohttp.WSServerHandshakeError as exc:
                reserved_rejected = exc.status == 401
                detail = f"handshake refused status={exc.status}（共享 token 被拒/严格模式）"
            check("[15] 真节点不能自称收藏夹 node（保留 id 被拒 ⇒ 无人能接收藏消息）",
                  reserved_rejected, detail)
            # 直接读网关的 live 链接表：收藏夹 node 必须**没有**链接 —— 有链接才有投递，
            # 没链接就不可能触发 agent/LLM。这是 [13]/[14] 之外的第二条独立读数。
            gateway = runner.app["gateway"]
            check("[16] 网关 live 链接表里没有收藏夹 node（无链接 ⇒ 不可能触发 agent/LLM）",
                  gateway.hub.get(fav_node) is None,
                  f"hub_ids={gateway.hub.all_ids()}")

            # 收拾 WS
            app_task.cancel()
            node_task.cancel()
            await app_ws.close()
            await node_ws.close()

        # ---- 持久化：拆掉网关进程，用同一临时库再起一个，内容仍在 ---------------------
        await runner.cleanup()
        runner2, port2 = await _serve(_new_settings())
        try:
            async with aiohttp.ClientSession() as session:
                st, hist = await _get_json(
                    session, f"http://127.0.0.1:{port2}/api/v1/messages"
                             f"?node={fav_node}&profile={fav_profile}", app_token)
                seqs = {r.get("seq") for r in hist.get("messages", [])}
                check("[17] 网关进程重启后收藏内容仍在（同一 Postgres 权威库）",
                      st == 200 and text_seq in seqs and att_seq in seqs,
                      f"status={st} rows={len(hist.get('messages', []))} seqs={sorted(seqs)[-3:]}")
        finally:
            await runner2.cleanup()
    finally:
        try:
            await runner.cleanup()
        except Exception:
            pass

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


def main() -> int:
    if ENV_FILE is None or not _BASE_DB_URL:
        print(f"FAIL  gateway env not found — looked for {[str(p) for p in _ENV_CANDIDATES]}")
        return 2
    try:
        return asyncio.run(run())
    finally:
        try:
            asyncio.run(_drop_temp_db())
        except Exception as exc:  # noqa: BLE001
            print(f"(temp db drop failed: {exc})", file=sys.stderr)
        shutil.rmtree(_TMP_MEDIA, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
