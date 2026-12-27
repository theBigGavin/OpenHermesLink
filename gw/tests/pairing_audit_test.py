#!/usr/bin/env python3
"""配对兑换必须留下可追的审计行（#47）。

配对码过期后被 janitor 清掉，「这个码用过没有」就只剩审计能回答。配对成功也不等于设备真的
上线过：实测出现过两条只有 secret、没有任何元数据、从未再连的设备行 —— 它们是「兑换成功但
hello 没到」，属于正常可达路径，审计行是唯一能把两者区分开的记录。

本门禁只断言库里的行，不看日志：

  * 兑换一个一次性码 -> devices 多一行，audit 多一行 tool_name='pair.redeem'，
    且 args.device_id 与设备行一致；
  * 同一码第二次兑换 -> 404，且不新增审计行、不新增设备行；
  * args 里只有 device_id / peer / 8 位哈希前缀 / at，没有 secret、没有完整 code。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/pairing_audit_test.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devhost  # noqa: E402

BASE = devhost.gw_base()
ENV_FILE = devhost.gw_env_file()
results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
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
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body or b"{}")
        except json.JSONDecodeError:
            return exc.code, {}


def pair_hash_prefix(code: str) -> str:
    return hashlib.sha256(("hermeslink-pair:" + code).encode()).hexdigest()[:8]


async def main() -> int:
    try:
        cfg = env()
    except OSError as exc:
        print(f"FAIL  cannot read gateway env {ENV_FILE}: {exc}")
        print("0/1 passed")
        return 1
    token = cfg.get("HERMESLINK_APP_TOKEN", "")
    if not token or not cfg.get("HERMESLINK_DB_URL"):
        print(f"FAIL  {ENV_FILE} has no HERMESLINK_APP_TOKEN / HERMESLINK_DB_URL")
        print("0/1 passed")
        return 1

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            audit_before = await conn.fetchval(
                "SELECT count(*) FROM audit WHERE tool_name = 'pair.redeem'")
            devices_before = await conn.fetchval("SELECT count(*) FROM devices")

        status, minted = post("/api/v1/pairing", {}, token=token)
        code = str(minted.get("code", ""))
        check("a pairing code is minted", status == 200 and len(code) == 6, f"{status} {code}")

        status, redeemed = post("/api/v1/pairing/redeem", {"code": code})
        device_id = str(redeemed.get("device_id", ""))
        device_secret = str(redeemed.get("device_secret", ""))
        check("redeem succeeds and returns a device credential",
              status == 200 and bool(device_id) and bool(device_secret), str(status))

        async with store.pool.acquire() as conn:
            device = await conn.fetchrow(
                "SELECT device_id, peer, secret FROM devices WHERE device_id = $1", device_id)
            audit_after = await conn.fetchval(
                "SELECT count(*) FROM audit WHERE tool_name = 'pair.redeem'")
            row = await conn.fetchrow(
                """
                SELECT args, result_summary FROM audit
                 WHERE tool_name = 'pair.redeem' AND args ->> 'device_id' = $1
                 ORDER BY seq DESC LIMIT 1
                """,
                device_id,
            )
        args = json.loads(row["args"]) if row and isinstance(row["args"], str) else (row["args"] if row else {})

        check("the device row exists", device is not None, device_id)
        check("audit gained exactly one pair.redeem row", audit_after == audit_before + 1,
              f"{audit_before} -> {audit_after}")
        check("the audit row names the same device", row is not None, device_id)
        check("args.device_id matches the device row",
              bool(row) and args.get("device_id") == device["device_id"],
              str(args.get("device_id") if args else None))
        check("args.peer matches the device row",
              bool(row) and args.get("peer") == device["peer"], str(args.get("peer") if args else None))
        check("args carries an 8-char code hash prefix, not the full hash",
              bool(row) and args.get("code_hash_prefix") == pair_hash_prefix(code)
              and len(str(args.get("code_hash_prefix", ""))) == 8,
              str(args.get("code_hash_prefix") if args else None))
        check("args carries when it happened", bool(row) and bool(args.get("at")),
              str(args.get("at") if args else None))
        rendered = json.dumps(args, ensure_ascii=False)
        check("audit does not store the device secret", bool(device_secret) and device_secret not in rendered)
        check("audit does not store the full pairing code", code not in rendered)

        status, _ = post("/api/v1/pairing/redeem", {"code": code})
        check("the same code cannot be redeemed twice", status == 404, str(status))
        async with store.pool.acquire() as conn:
            audit_twice = await conn.fetchval(
                "SELECT count(*) FROM audit WHERE tool_name = 'pair.redeem'")
            devices_twice = await conn.fetchval("SELECT count(*) FROM devices")
        check("a failed second redeem adds no audit row", audit_twice == audit_after,
              f"{audit_after} -> {audit_twice}")
        check("a failed second redeem adds no device row", devices_twice == devices_before + 1,
              f"{devices_before} -> {devices_twice}")
    finally:
        await store.close()

    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
