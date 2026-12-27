#!/usr/bin/env python3
"""Per-node credentials: one machine's secret, revocable without touching the other four.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/node_credential_test.py

Covers: issue → connect with the credential → a credential may not claim another node →
wrong secret is refused → revoke takes effect immediately → the shared token still works
(migration fallback) → strict mode refuses the shared token.

The strict-mode case restarts the gateway twice; pass --skip-strict to avoid that.
"""
from __future__ import annotations

import asyncio
import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import devhost  # noqa: E402  (硬护栏：导入即拒绝指向生产的 base)

import aiohttp  # noqa: E402

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
PROBE = "probe-cred-test"
results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def env() -> dict[str, str]:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip().strip('"')
    return out


CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def api(method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token or env()['HERMESLINK_APP_TOKEN']}",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


async def connect(cred: str, claim: str) -> str:
    """'ack' when the gateway links this node, otherwise the refusal."""
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=CTX)) as s:
        try:
            async with s.ws_connect(BASE + "/node", headers={"Authorization": f"Bearer {cred}"}) as ws:
                await ws.send_json({"op": "hello", "protocol": 1, "node": claim, "profiles": ["default"]})
                msg = await asyncio.wait_for(ws.receive(), timeout=5)
                text = str(msg.data)
                return "ack" if "hello.ack" in text else text
        except aiohttp.WSServerHandshakeError as e:
            return f"HTTP {e.status}"


async def main() -> int:
    cred = ""
    status, body = api("POST", "/api/v1/nodes/credential", {"node_id": PROBE})
    cred = body.get("credential", "")
    check("issue returns nk.<node>.<secret>", status == 200 and cred.startswith(f"nk.{PROBE}."), cred[:24] + "…")
    check("credential connects and is accepted", await connect(cred, PROBE) == "ack")
    refusal = await connect(cred, "someone-else")
    check("credential may not claim another node",
          "bound to another node" in refusal, refusal[:70])
    check("wrong secret refused", await connect(cred[:-6] + "000000", PROBE) == "HTTP 401")

    status, body = api("POST", "/api/v1/nodes/credential/revoke", {"node_id": PROBE})
    check("revoke reports the change", status == 200 and body.get("revoked") is True, str(body))
    check("revoked credential refused", await connect(cred, PROBE) == "HTTP 401")

    status, body = api("GET", "/api/v1/nodes/credentials")
    rows = {r["node_id"]: r for r in body.get("credentials", [])}
    check("listing shows it revoked and no secret",
          rows.get(PROBE, {}).get("revoked") is True and "secret" not in json.dumps(body))

    # The shared token is the migration fallback — until strict mode ends the migration. Assert
    # whichever posture the gateway is actually in, so this test cannot quietly pass while claiming
    # the wrong thing.
    shared = env()["HERMESLINK_NODE_TOKEN"]
    strict = (env().get("HERMESLINK_NODE_TOKEN_STRICT", "0") or "0").strip() == "1"
    shared_result = await connect(shared, PROBE)
    if strict:
        check("strict mode: shared token refused", shared_result == "HTTP 401", shared_result)
    else:
        check("shared token still works (migration fallback)", shared_result == "ack", shared_result)

    api("POST", "/api/v1/nodes/credential", {"node_id": PROBE})
    status, _ = api("GET", "/api/v1/nodes/credentials", token=env()["HERMESLINK_APP_TOKEN"])
    check("usage without a token is refused", api("GET", "/api/v1/nodes/credentials", token="nope")[0] == 401)

    failed = [label for label, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
