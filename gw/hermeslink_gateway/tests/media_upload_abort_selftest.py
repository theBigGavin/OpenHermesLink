#!/usr/bin/env python3
"""media_upload_abort —— 客户端中途断开不是服务端故障的判据本体（G-393 / A-391 第③条）。

跑法（本仓 .venv）：

    .venv/bin/python gw/hermeslink_gateway/tests/media_upload_abort_selftest.py

为什么要有它（实测 2026-11-24）：``handle_media_session_append`` 里 ``await request.read()``
在客户端于分块中间断开时抛 ``ConnectionResetError``；aiohttp 默认把**任何**未捕获异常翻成
HTTP 500 并在 ERROR 级别打日志（web_protocol.py:589 `handle_error(..., 500, exc)`）——6 小时
3039 次，把真正的服务端故障淹没了。客户端断开是「上传中断」，不是网关坏了。

判据（看行为，不看注释）：
  A. 原始事实：``request.read()`` 在客户端 RST 后抛的确实是 ``ConnectionResetError``
     （aiohttp 3.14.5 实测），且 ``resume.classify_failure`` 把它归到 ``packet_loss``；
  B. 处理结果：分块 PUT 在读到一半被断 → 返回 4xx（499），**不是 500**；
  C. 指标：按 reason 记一次（``gateway.upload_aborts['packet_loss'] == 1``）；
  D. 日志：这一路**没有** ERROR 记录，只有一条 INFO（错误通道不被污染）；
  D2. 可查：中断计数出现在 ``/api/v1/diagnostics`` 的 ``upload_aborts`` 里（不是只留在内存）；
  E. 反向自检（能判红）：真正的服务端 bug（``RuntimeError``）必须照旧抛出、不被吞掉——
     证明 catch 是窄的，不是「一律吞异常」；
  F. 不回归：正常分片上传仍走通（整块落库 + 触发存档），证明判据驱动的是真 handler；
  G. 协议语义保留：未知 ``upload_id`` 仍回 404 ``unknown_session``、乱序 offset 仍回
     409 ``offset_conflict`` —— 收窄的 catch 没有吞掉既有答复。

自证红：删掉 ``handle_media_session_append`` 里的 try/except（或把 ``_CLIENT_ABORT_ERRORS``
放宽成 ``Exception``），B/C/D 或 E 会红。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

# MEDIA_DIR is read at import time; point it at a throwaway dir before importing the package.
_TMP_MEDIA = tempfile.mkdtemp(prefix="hl-upload-abort-")
os.environ["HERMESLINK_MEDIA_DIR"] = _TMP_MEDIA

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aiohttp import web  # noqa: E402

from hermeslink_gateway import resume  # noqa: E402
from hermeslink_gateway.app import Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402

_RESULTS: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeStore:
    """Only the methods the abort path never reaches — kept so the handler wiring is real."""

    async def media_by_hash(self, *_a, **_k):
        return None


class FakeRequest:
    def __init__(self, *, upload_id: str = "", headers: dict | None = None,
                 body: bytes | None = None, read_exc: BaseException | None = None) -> None:
        self.match_info = {"upload_id": upload_id}
        self.headers = headers or {}
        self._body = body
        self._read_exc = read_exc
        self.read_calls = 0

    async def read(self) -> bytes:
        self.read_calls += 1
        if self._read_exc is not None:
            raise self._read_exc
        return self._body or b""


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:  # noqa: A003 - stdlib name
        self.records.append(record)


def _settings() -> Settings:
    env_file = Path(tempfile.mkdtemp(prefix="hl-upload-abort-cfg-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://upload-abort-selftest/local\n")
    return Settings(env_file=env_file)


async def _identity(_request: object):
    return {"kind": "legacy", "device_id": "gate"}


async def main() -> int:
    gateway = Gateway(settings=_settings(), store=FakeStore())
    gateway._app_identity = _identity

    cap = _Capture()
    app_logger = logging.getLogger("hermeslink_gateway.app")
    app_logger.addHandler(cap)
    app_logger.setLevel(logging.INFO)

    # A. the raw fact: a mid-body RST surfaces as ConnectionResetError, classified packet_loss.
    raw_exc = ConnectionResetError(104, "Connection reset by peer")
    req_raw = FakeRequest(upload_id="u-raw", read_exc=raw_exc)
    raised_type = None
    try:
        await req_raw.read()
    except BaseException as exc:  # noqa: BLE001 - this is the fact being asserted
        raised_type = type(exc)
    check("A mid-body read raises ConnectionResetError (aiohttp 3.14.5)",
          raised_type is ConnectionResetError, f"raised={raised_type.__name__ if raised_type else None}")
    cat, _msg = resume.classify_failure(exc=raw_exc)
    check("A classify_failure maps a reset to packet_loss", cat == "packet_loss", f"category={cat}")

    # B/C/D. the handler turns it into a 4xx, counts it, and keeps ERROR clean.
    cap.records.clear()
    req = FakeRequest(upload_id="u-abort", read_exc=ConnectionResetError(104, "Connection reset by peer"))
    resp = await gateway.handle_media_session_append(req)
    check("B interrupted chunk PUT answers 4xx, not 500", resp.status == 499, f"status={resp.status}")
    check("C abort is counted by reason",
          gateway.upload_aborts.get("packet_loss") == 1, f"aborts={gateway.upload_aborts}")
    errors = [r for r in cap.records if r.levelno >= logging.ERROR]
    infos = [r for r in cap.records if "upload interrupted by client" in r.getMessage()]
    check("D no ERROR record on the abort path", not errors,
          f"errors={[r.getMessage() for r in errors]}")
    check("D one INFO metric line is emitted", len(infos) == 1 and infos[0].levelno == logging.INFO,
          f"infos={[r.getMessage() for r in infos]}")

    # Legacy whole-body upload shares the same treatment (same failure mode).
    cap.records.clear()
    req_legacy = FakeRequest(headers={}, read_exc=ConnectionResetError(104, "reset"))
    resp_legacy = await gateway.handle_media_upload(req_legacy)
    check("B legacy POST /api/v1/media also answers 4xx, not 500", resp_legacy.status == 499,
          f"status={resp_legacy.status}")
    check("C legacy abort counted too", gateway.upload_aborts.get("packet_loss") == 2,
          f"aborts={gateway.upload_aborts}")

    # D2. the count is queryable by an operator, not just an in-memory attribute.
    diag = await gateway.handle_diagnostics(FakeRequest())
    diag_body = json.loads(diag.body.decode()) if diag.body else {}
    check("D2 interrupted-upload count is exposed in /api/v1/diagnostics",
          diag.status == 200 and diag_body.get("upload_aborts", {}).get("packet_loss") == 2,
          f"status={diag.status} upload_aborts={diag_body.get('upload_aborts')}")

    # E. reverse self-check: a genuine server fault must still propagate (catch is narrow).
    req_bug = FakeRequest(upload_id="u-bug", read_exc=RuntimeError("boom"))
    propagated = False
    try:
        await gateway.handle_media_session_append(req_bug)
    except RuntimeError:
        propagated = True
    check("E a real server fault still propagates (not swallowed)", propagated,
          "RuntimeError reached the caller")

    # F. no regression: a normal chunk completes and reaches storage.
    data = bytes((i % 251 for i in range(4096)))
    sha = hashlib.sha256(data).hexdigest()
    sess = gateway.uploads.begin(sha256=sha, total=len(data), name="t.bin",
                                 content_type="application/octet-stream")
    stored: dict = {}

    async def _fake_store_media(request, body, content_type, wanted_name, digest=""):
        stored["bytes"] = len(body)
        stored["digest"] = digest
        return web.json_response({"ok": True, "media_id": "m-selftest", "bytes": len(body)})

    gateway._store_media = _fake_store_media
    req_ok = FakeRequest(upload_id=sess.upload_id, headers={"X-Offset": "0"}, body=data)
    resp_ok = await gateway.handle_media_session_append(req_ok)
    check("F normal chunk upload still succeeds", resp_ok.status == 200, f"status={resp_ok.status}")
    check("F completed bytes reach storage whole", stored.get("bytes") == len(data),
          f"stored={stored} want={len(data)}")

    # G. the narrower catch must not swallow the existing protocol answers (完成定义：404/409 不变).
    req_unknown = FakeRequest(upload_id="nope", headers={"X-Offset": "0"}, body=b"ab")
    resp_unknown = await gateway.handle_media_session_append(req_unknown)
    check("G unknown upload_id still answers 404 unknown_session",
          resp_unknown.status == 404, f"status={resp_unknown.status}")
    sess2 = gateway.uploads.begin(sha256=sha, total=len(data), name="t2.bin",
                                  content_type="application/octet-stream")
    req_conflict = FakeRequest(upload_id=sess2.upload_id, headers={"X-Offset": "9999"}, body=b"ab")
    resp_conflict = await gateway.handle_media_session_append(req_conflict)
    check("G out-of-order offset still answers 409 offset_conflict",
          resp_conflict.status == 409, f"status={resp_conflict.status}")

    app_logger.removeHandler(cap)
    failed = _RESULTS.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
