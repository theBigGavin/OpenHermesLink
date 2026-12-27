#!/usr/bin/env python3
"""miniapp_register_proxy —— 网关代理「已认证节点」到本机小程序登记服务（G-417）的判据本体。

背景：``ops/miniapp_registry.py`` 已经把「改转发 unit 的 -L + 改 nginx 映射 + 端到端验证」包成
本地服务，但它只绑 127.0.0.1，节点不 ssh 进来就触发不了。缺的一环是网关这条已认证链路：把节点的
登记/注销/查询请求代理到 127.0.0.1:8892，登记服务的令牌由网关侧从文件读，节点侧永不接触。

判据用**真 aiohttp**（真网关 app 工厂 + 本机假上游：一个照登记服务契约应答的假服务，不必真改
nginx）钉住行为，每项都行为化、可复跑：

  A 无节点身份 -> 401；
  B 共享节点令牌（不绑定某一台节点）-> 401：不能替谁登记无从判定；
  C 身份与自称 node 不一致 -> 403（不能替别的节点登记），且请求不到上游；
  D 有 per-node 身份 -> 代理成功：上游收到请求，回体带回 ok / url / output；
  E /list、/unregister 同样放行，且各自打到对应动作；
  F 上游挂掉 -> 503，原因（upstream_unreachable）写进读数，不静默吞；
  G 未放行路径 -> 404：只放行三条固定动作，透传任意路径即判红；
  H 缺令牌文件 -> 503 no_credential；登记服务的令牌不出现在节点收到的响应里；
  K 缺 node -> 400。

能红能绿：把 ``app.py`` 里三条 ``add_post`` 注掉（T1 静态项即红），或把上游关掉（F 红）；
恢复即绿。

跑法（与门禁壳 ops/checks/miniapp_register_proxy.sh 一致）：

    <repo>/.venv/bin/python gw/hermeslink_gateway/tests/miniapp_register_proxy_selftest.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve()
GW = HERE.parents[2]              # <repo>/gw —— 让 `import hermeslink_gateway` 成立
APP_PY = HERE.parents[1] / "app.py"
sys.path.insert(0, str(GW))

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402

from hermeslink_gateway.app import Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402

NODE = "selftest-node"
SECRET = "s3cr3t-miniapp-selftest"
GOOD_CRED = f"nk.{NODE}.{SECRET}"
SHARED_APP_TOKEN = "app-credential-selftest"
SHARED_NODE_TOKEN = "shared-node-credential-selftest"
REGISTRY_CRED = "registry-credential-selftest"

_results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeStore:
    """只实现本代理用到的 node_credential_hash：per-node 凭据成立与否由它决定。"""

    def __init__(self) -> None:
        self._hashes = {NODE: hashlib.sha256(SECRET.encode()).hexdigest()}

    async def node_credential_hash(self, node_id: str):
        return self._hashes.get(node_id)


class FakeRegistry:
    """照 ops/miniapp_registry.py 的契约应答：无 X-Registry-Token 即 401。"""

    def __init__(self, credential: str) -> None:
        self.credential = credential
        self.calls: list[dict] = []

    async def handle(self, request: web.Request) -> web.Response:
        if request.headers.get("X-Registry-Token", "") != self.credential:
            return web.json_response({"error": "unauthorized", "reason": "bad_token"}, status=401)
        action = request.path.lstrip("/")
        body = json.loads(await request.read() or b"{}")
        self.calls.append({"action": action, "body": body})
        host = body.get("host")
        return web.json_response({
            "ok": True, "action": action, "node": body.get("node"), "host": host,
            "url": (f"https://{host}.d.example.com:50191/" if action == "register" else None),
            "exit_code": 0, "output": "fake registry ok",
        })


async def _start(app: web.Application):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, port


async def _post(session: aiohttp.ClientSession, base: str, path: str, *,
                credential: str | None = None, body: dict | None = None):
    headers = {"Authorization": f"Bearer {credential}"} if credential is not None else {}
    async with session.post(base + path, json=body, headers=headers) as resp:
        raw = await resp.read()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"_raw": raw.decode("utf-8", "replace")}
        return resp.status, payload


def _settings(registry_base: str, token_file: Path) -> Settings:
    env_file = Path(tempfile.mkdtemp(prefix="hl-miniapp-proxy-selftest-")) / "gateway.env"
    env_file.write_text("\n".join([
        "HERMESLINK_DB_URL=postgres://miniapp-proxy-selftest/local",
        f"HERMESLINK_APP_TOKEN={SHARED_APP_TOKEN}",
        f"HERMESLINK_NODE_TOKEN={SHARED_NODE_TOKEN}",
        f"HERMESLINK_MINIAPP_REGISTRY_BASE={registry_base}",
        f"HERMESLINK_MINIAPP_REGISTRY_TOKEN_FILE={token_file}",
    ]) + "\n")
    return Settings(env_file=env_file)


def _gateway_app(settings: Settings, store) -> web.Application:
    gateway = Gateway(settings=settings, store=store)
    app = gateway.build()
    # 判据不连 Postgres：清掉启动/关闭/清理信号，只留路由。
    app.on_startup.clear()
    app.on_shutdown.clear()
    app.on_cleanup.clear()
    return app


def static_wiring() -> None:
    # 只认未注释的行：把路由注掉（实现被拿掉）时这条也必须红，不能靠注释里的字符串蒙混。
    live = [ln for ln in APP_PY.read_text(encoding="utf-8").splitlines()
            if not ln.lstrip().startswith("#")]
    src = "\n".join(live)
    for action, handler in (
        ("register", "handle_miniapp_register"),
        ("unregister", "handle_miniapp_unregister"),
        ("list", "handle_miniapp_list"),
    ):
        check(f"T1 route /api/v1/miniapp/{action} wired",
              f'add_post("/api/v1/miniapp/{action}", self.{handler})' in src)


async def main() -> int:
    static_wiring()

    tmp = Path(tempfile.mkdtemp(prefix="hl-miniapp-proxy-token-"))
    token_file = tmp / "registry.token"
    token_file.write_text(REGISTRY_CRED + "\n")

    registry = FakeRegistry(REGISTRY_CRED)
    up_app = web.Application()
    up_app.router.add_post("/{action}", registry.handle)
    up_runner, up_port = await _start(up_app)

    gw_runner = None
    try:
        settings = _settings(f"http://127.0.0.1:{up_port}", token_file)
        app = _gateway_app(settings, FakeStore())
        gw_runner, gw_port = await _start(app)
        base = f"http://127.0.0.1:{gw_port}"

        async with aiohttp.ClientSession() as session:
            # A. 无身份
            status, _ = await _post(session, base, "/api/v1/miniapp/register",
                                    body={"node": NODE, "host": "demo", "port": 8100})
            check("A no identity -> 401", status == 401, f"status={status}")

            # B. 共享节点令牌不绑定某一台节点
            status, body = await _post(session, base, "/api/v1/miniapp/register",
                                       credential=SHARED_NODE_TOKEN,
                                       body={"node": NODE, "host": "demo", "port": 8100})
            check("B shared node token -> 401 (per-node required)", status == 401,
                  f"status={status} body={body}")

            # C. 身份与自称不一致
            status, body = await _post(session, base, "/api/v1/miniapp/register",
                                       credential=GOOD_CRED,
                                       body={"node": "other-node", "host": "demo", "port": 8100})
            check("C node mismatch -> 403", status == 403,
                  f"status={status} reason={body.get('reason')}")
            check("C mismatch never reached upstream", registry.calls == [],
                  f"calls={registry.calls}")

            # K. 缺 node
            status, body = await _post(session, base, "/api/v1/miniapp/register",
                                       credential=GOOD_CRED, body={"host": "demo", "port": 8100})
            check("K missing node -> 400", status == 400, f"status={status} body={body}")

            # D. 正常登记
            status, body = await _post(session, base, "/api/v1/miniapp/register",
                                       credential=GOOD_CRED,
                                       body={"node": NODE, "host": "demo", "port": 8100,
                                             "title": "demo page"})
            check("D register -> 200", status == 200, f"status={status} body={body}")
            check("D response carries ok/url/output",
                  body.get("ok") is True and isinstance(body.get("url"), str) and "output" in body,
                  f"body={body}")
            check("D upstream saw the action with the node bound",
                  bool(registry.calls) and registry.calls[-1]["action"] == "register"
                  and registry.calls[-1]["body"].get("node") == NODE,
                  f"last={registry.calls[-1:]}")
            check("H registry credential never in the node's response",
                  REGISTRY_CRED not in json.dumps(body), f"body={body}")

            # E. list / unregister
            status, _ = await _post(session, base, "/api/v1/miniapp/list",
                                    credential=GOOD_CRED, body={"node": NODE, "host": "demo"})
            check("E list -> 200", status == 200 and registry.calls[-1]["action"] == "list",
                  f"status={status} last={registry.calls[-1:]}")
            status, _ = await _post(session, base, "/api/v1/miniapp/unregister",
                                    credential=GOOD_CRED, body={"node": NODE, "host": "demo"})
            check("E unregister -> 200",
                  status == 200 and registry.calls[-1]["action"] == "unregister",
                  f"status={status} last={registry.calls[-1:]}")

            # G. 未放行动作不透传
            status, body = await _post(session, base, "/api/v1/miniapp/exec",
                                       credential=GOOD_CRED, body={"node": NODE})
            check("G unlisted action -> 404", status == 404, f"status={status} body={body}")

            # H. 缺令牌文件
            saved = token_file.read_text()
            token_file.write_text("")
            try:
                status, body = await _post(session, base, "/api/v1/miniapp/register",
                                           credential=GOOD_CRED,
                                           body={"node": NODE, "host": "demo", "port": 8100})
                check("H missing credential -> 503 no_credential",
                      status == 503 and body.get("reason") == "no_credential",
                      f"status={status} body={body}")
            finally:
                token_file.write_text(saved)

        # F. 上游挂掉
        await up_runner.cleanup()
        up_runner = None
        async with aiohttp.ClientSession() as session:
            status, body = await _post(session, base, "/api/v1/miniapp/register",
                                       credential=GOOD_CRED,
                                       body={"node": NODE, "host": "demo", "port": 8100})
            check("F upstream down -> 503 upstream_unreachable",
                  status == 503 and body.get("reason") == "upstream_unreachable",
                  f"status={status} detail={body.get('detail')}")
    finally:
        if up_runner is not None:
            await up_runner.cleanup()
        if gw_runner is not None:
            await gw_runner.cleanup()

    failed = _results.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
