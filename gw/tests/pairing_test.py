#!/usr/bin/env python3
"""R5 配对码的服务器侧门禁：一次性、会过期、只存哈希、限速。

这条门禁守的是「码」这个凭据本身的性质——它比令牌短得多，所以它的每一条约束都必须被机器证明，不能
靠代码读起来像是对的：

  * 造码要 app token（不然谁都能给别人发码）；
  * 码是 6 位、10 分钟有效；
  * 兑换一次就作废（同一码第二次 404），错的码 404；
  * 数据库里查不到明文码，只有哈希；
  * 连续猜错会被限速（429），不是无限次免费试。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/pairing_test.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tree under test: the worktree this file lives in, so a lane worktree exercises its own
# gateway/store instead of a hardcoded main-repo checkout (same 口径 as e2e_test.py:35-42).
REPO = HERE.parent.parent
GW = REPO / "gw"
VENV_PY = REPO / ".venv" / "bin" / "python"
# Complete checkout kept only as an interpreter fallback (see _bootstrap).
SRC_REPO = Path("/home/user/hermes_space/hermeslink")


def _deps_ok(python: str) -> bool:
    """Can *python* import what the store section needs? `hermeslink_gateway.store` pulls aiohttp
    in through the package `__init__` (app.py:49), and the pool needs asyncpg."""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """Re-exec under an interpreter that can import the gateway chain, however we were launched.

    `ops/checks/pairing_test.sh` picks the *tree's* `.venv` and falls back to `command -v python3`
    when it is missing. A lane worktree has no `.venv`, so the fallback python3 then lacks aiohttp
    and the store section dies with `ModuleNotFoundError: No module named 'aiohttp'` — a red shaped
    like a product failure that is really the launch interpreter (measured: run 20261203-094358).
    Same class/fix as e2e_test.py (M-786, run 20261202-161307).
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_PAIRING_BOOTSTRAPPED") == "1":
        return  # already re-exec'd once — never loop
    # Compare the venv *bin path*, not realpath: both venvs symlink to the same base interpreter,
    # so realpath() collapses them and wrongly skips the fallback.
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_PAIRING_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # an inherited PYTHONPATH is what mis-resolves the tree
        sys.stderr.write(f"pairing_test: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import devhost  # 硬护栏：导入即拒绝指向生产的 base

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def post(path: str, payload: dict, token: str | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"{}")
        except json.JSONDecodeError:
            return e.code, {}


async def main() -> int:
    cfg = env()
    token = cfg["HERMESLINK_APP_TOKEN"]

    status, body = post("/api/v1/pairing", {}, token=None)
    check("minting a code requires the app token", status == 401, f"{status} {body}")

    # A successful redemption clears the per-address failure bucket, so the run starts from a known
    # state: without this the "guessing is rate-limited" step of the previous run left five failures
    # behind and the next run's legitimate checks were refused by the limiter (measured).
    warm, warm_body = post("/api/v1/pairing", {}, token=token)
    if warm == 200:
        post("/api/v1/pairing/redeem", {"code": str(warm_body.get("code", ""))})

    status, body = post("/api/v1/pairing", {}, token=token)
    code = str(body.get("code", ""))
    check("a code is minted", status == 200 and len(code) == 6, f"{status} {code}")
    check("it says how long it lives", int(body.get("expires_in", 0)) == 600, str(body.get("expires_in")))
    check("it tells the client which server to use against", bool(body.get("server")), str(body.get("server")))

    status, redeemed = post("/api/v1/pairing/redeem", {"code": code})
    # 2026-10-28 起：兑换**不再**下发共享 app token，而是每台设备自己的身份
    # （shared token 一旦给出就是一把不可撤销的长期凭据，/api/v1/devices 也吊销不了它）。
    # 所以这里要断言的是"拿到了一套设备凭据"，不是"拿到的等于共享 token"。
    check("redeeming mints a per-device credential (not the shared token)",
          status == 200 and bool(redeemed.get("device_id")) and bool(redeemed.get("device_secret"))
          and redeemed.get("token") != token,
          f"{status} token {'match' if redeemed.get('token') == token else 'MISMATCH'}")

    status, _ = post("/api/v1/pairing/redeem", {"code": code})
    check("the same code cannot be used twice", status == 404, str(status))

    status, _ = post("/api/v1/pairing/redeem", {"code": "ZZZZZZ"})
    check("a wrong code is refused", status == 404, str(status))

    # Only a hash may be on disk: a dump of this table must not be replayable.
    sys.path.insert(0, str(GW))
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            plain = await conn.fetchval("SELECT count(*) FROM pairing_codes WHERE code_hash = $1", code)
            hashed = await conn.fetchval(
                "SELECT count(*) FROM pairing_codes WHERE code_hash = encode(sha256($1::bytea), 'hex')",
                ("hermeslink-pair:" + code).encode(),
            )
        check("the plaintext code is not stored", plain == 0, f"rows={plain}")
        check("the stored hash matches the code", hashed == 1, f"rows={hashed}")
    finally:
        await store.close()

    # Brute force must cost something: six wrong attempts inside the window, the last one is refused.
    codes = [post("/api/v1/pairing/redeem", {"code": "AAAAA" + c})[0] for c in "BCDEFG"]
    check("guessing is rate-limited", 429 in codes, str(codes))

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
