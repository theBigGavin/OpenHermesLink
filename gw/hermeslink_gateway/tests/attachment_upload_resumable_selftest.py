#!/usr/bin/env python3
"""attachment_upload_resumable —— 附件上传在「链抖动/被顶替」下可续传 + 幂等 + 失败可归因（M-464）。

跑法（与门禁壳 ops/checks/attachment_upload_resumable.sh 一致）：

    <repo>/.venv/bin/python gw/hermeslink_gateway/tests/attachment_upload_resumable_selftest.py

为什么要有它（owner 现场 2026-11-27 10:30–10:45）
------------------------------------------------
纯文字能发、带图不行：app 只给一句「连接反复中断（5 次），稍后自动重试」。这条判据把"上传到
一半链路被切断"的场景**跑在真 handler 上**（begin → 逐块 PUT → 中途断 → 查偏移 → 从断点续 →
落库），断言 M-464 的三条硬要求，而不是只看 `resume.py` 的纯函数：

  R1 可续传：中途被切断的那一块，已进网关的字节**留在会话里**（`status` 报回断点偏移，
     `begin` 复用同一会话），下一次只补剩下的字节。
  R2 幂等：重发已落块（丢 ACK 的正常情形）**不重复计入**；最终落库**只调用一次**存档、
     只产生一个 media_id（不产生重复副本）。
  R3 失败可归因（唯一出口）：每个 media 失败响应都带 `reason`，且取值来自**同一张词表**
     `resume.UPLOAD_REASONS`；被切断的分块响应还要带回**断点偏移**，让客户端不必再多发一次
     查询就能接着发。反向自检：没有 `reason`（或不在词表里）即判红。
  R4 半成品不丢（M-776）：字节已收齐但还没落库（最后一块的 ACK/存储步骤被切断）的会话**不能
     被当成 done 丢掉**。`begin` 必须把同一会话按 `offset == total` 交回（客户端用一个 0 字节
     收尾块落库），且这段已收字节要留在 `uploads_in_flight` 里可见。修前 `_find_incomplete`
     以 `not done` 过滤，收齐未落库的会话被跳过、新会话从 0 重来（读数：4 条 R4 判红）。

先红后绿：`R3` 的「每个失败响应都带 reason」与「中断响应带 offset」在修前不成立（begin 段的
`bad_json`/`bad_sha`/`bad_total`、append 的 `bad_offset` 等只有 `error`、没有 `reason`；`_client_upload_abort`
不回 offset）——修前这些断言判红，补齐「唯一出口 + 可归因 + 断点偏移」后转绿。

本文件按 story 约定属于产品仓 `gw/hermeslink_gateway/tests/`（治理仓 ops/checks 的壳转发到这里）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

# MEDIA_DIR is read at import time; point it at a throwaway dir before importing the package.
_TMP_MEDIA = tempfile.mkdtemp(prefix="hl-upload-resumable-")
os.environ["HERMESLINK_MEDIA_DIR"] = _TMP_MEDIA

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aiohttp import web  # noqa: E402

from hermeslink_gateway import resume  # noqa: E402
from hermeslink_gateway.app import Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402

_RESULTS: list[bool] = []
CHUNK = 4 * 1024 * 1024
TOTAL = 3 * CHUNK


def check(label: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def _vocabulary() -> set[str]:
    vocab = getattr(resume, "UPLOAD_REASONS", None)
    try:
        return set(vocab) if vocab else set()
    except TypeError:
        return set()


class FakeStore:
    """Minimal store: only the media-hash + diagnostics surface the handlers reach."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    async def media_by_hash(self, digest: str):
        return self.rows.get(digest)

    async def media_record_hash(self, digest: str, media_id: str, size: int) -> None:
        self.rows[digest] = {"media_id": media_id, "sha256": digest, "bytes": size}

    async def media_forget_hash(self, digest: str) -> None:
        self.rows.pop(digest, None)

    async def healthy(self) -> bool:
        return True

    async def stats(self) -> dict:
        return {}


class Req:
    def __init__(self, *, upload_id: str = "", headers: dict | None = None,
                 body: bytes | None = None, read_exc: BaseException | None = None,
                 json_body: object = None, json_exc: BaseException | None = None) -> None:
        self.match_info = {"upload_id": upload_id}
        self.headers = headers or {}
        self._body = body
        self._read_exc = read_exc
        self._json = json_body
        self._json_exc = json_exc

    async def read(self) -> bytes:
        if self._read_exc is not None:
            raise self._read_exc
        return self._body or b""

    async def json(self):
        if self._json_exc is not None:
            raise self._json_exc
        return self._json


def _body(resp) -> dict:
    return json.loads(resp.body.decode()) if resp.body else {}


def _settings() -> Settings:
    env_file = Path(tempfile.mkdtemp(prefix="hl-upload-resumable-cfg-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://upload-resumable-selftest/local\n")
    return Settings(env_file=env_file)


async def _identity(_request: object):
    return {"kind": "legacy", "device_id": "gate"}


async def _nobody(_request: object):
    return None


def make_data(total: int) -> bytes:
    return bytes((i * 31 + 7) % 251 for i in range(total))


async def r1_r2(gateway: Gateway) -> None:
    """Cut mid-flight, resume from the reported offset, deliver once, stay idempotent."""
    data = make_data(TOTAL)
    sha = hashlib.sha256(data).hexdigest()
    store = gateway.store
    stored: dict = {}
    store_calls = {"n": 0}

    async def fake_store_media(request, body, content_type, wanted_name, digest=""):
        store_calls["n"] += 1
        stored["bytes"] = len(body)
        stored["digest"] = digest
        store.media_id = "m-resumable"
        return web.json_response({"ok": True, "media_id": "m-resumable", "bytes": len(body)})

    gateway._store_media = fake_store_media  # type: ignore[assignment]

    resp = await gateway.handle_media_session_begin(
        Req(json_body={"sha256": sha, "total": TOTAL, "name": "big.bin"}))
    uid = _body(resp).get("upload_id", "")
    check("R1 begin opens an upload session", resp.status == 200 and bool(uid),
          f"status={resp.status} upload_id={uid[:10]}")
    if not uid:
        return

    for off in (0, CHUNK):
        r = await gateway.handle_media_session_append(
            Req(upload_id=uid, headers={"X-Offset": str(off)}, body=data[off:off + CHUNK]))
        check(f"R1 chunk@{off} accepted", r.status == 200, f"status={r.status} {_body(r)}")

    # The link is cut mid-chunk at 8 MiB: the read raises a peer reset (the supersede signature).
    cut = await gateway.handle_media_session_append(
        Req(upload_id=uid, headers={"X-Offset": str(2 * CHUNK)},
            read_exc=ConnectionResetError(104, "Connection reset by peer")))
    cut_body = _body(cut)
    check("R1 interrupted chunk answers 4xx, not 500", cut.status == 499, f"status={cut.status}")
    check("R3 interrupted chunk carries a reason from the one vocabulary",
          cut_body.get("reason") in _vocabulary(),
          f"reason={cut_body.get('reason')!r} vocab={sorted(_vocabulary())}")
    check("R1 interrupted chunk reports the durable resume offset",
          cut_body.get("offset") == 2 * CHUNK, f"offset={cut_body.get('offset')}")

    status = _body(await gateway.handle_media_session_status(Req(upload_id=uid)))
    check("R1 the bytes already accepted survive the cut",
          status.get("offset") == 2 * CHUNK, f"offset={status.get('offset')}/{TOTAL}")

    again = _body(await gateway.handle_media_session_begin(
        Req(json_body={"sha256": sha, "total": TOTAL, "name": "big.bin"})))
    check("R1 re-begin reuses the same session at the same offset",
          again.get("upload_id") == uid and again.get("offset") == 2 * CHUNK,
          f"upload_id={again.get('upload_id') == uid} offset={again.get('offset')}")

    # A lost-ACK resend of an already-stored chunk must not be counted twice.
    before = gateway.uploads.received_total(uid)
    dup = await gateway.handle_media_session_append(
        Req(upload_id=uid, headers={"X-Offset": str(CHUNK)}, body=data[CHUNK:2 * CHUNK]))
    after = gateway.uploads.received_total(uid)
    check("R2 duplicate re-sent chunk is not charged twice",
          dup.status == 200 and before == after == 2 * CHUNK,
          f"before={before} after={after} status={dup.status}")

    # Resume from the breakpoint and finish.
    final = await gateway.handle_media_session_append(
        Req(upload_id=uid, headers={"X-Offset": str(2 * CHUNK)}, body=data[2 * CHUNK:]))
    final_body = _body(final)
    check("R1 resume completes and the whole file reaches storage",
          final.status == 200 and stored.get("bytes") == TOTAL and stored.get("digest") == sha,
          f"status={final.status} stored={stored.get('bytes')} media_id={final_body.get('media_id')}")
    check("R2 the upload is stored exactly once (one media_id, no duplicate copy)",
          store_calls["n"] == 1,
          f"store_calls={store_calls['n']} rows={list(gateway.store.rows)}")
    check("R2 the link carried ~the file size (no chunk re-sent from zero)",
          before == 2 * CHUNK, f"received_before_finish={before} file={TOTAL}")

    # The final ACK is the most loss-prone one on a bad link. After a completed upload the same
    # session must keep answering with the same media_id — no second copy, no full re-upload.
    after = _body(await gateway.handle_media_session_status(Req(upload_id=uid)))
    check("R2 status still hands back the same media_id after completion (idempotent finalize)",
          after.get("media_id") == "m-resumable" and after.get("done") is True,
          f"media_id={after.get('media_id')!r} done={after.get('done')}")
    dup_final = await gateway.handle_media_session_append(
        Req(upload_id=uid, headers={"X-Offset": str(2 * CHUNK)}, body=data[2 * CHUNK:]))
    check("R2 re-sending the final chunk is a no-op (no second store call)",
          dup_final.status == 200 and _body(dup_final).get("media_id") == "m-resumable"
          and store_calls["n"] == 1,
          f"status={dup_final.status} store_calls={store_calls['n']}")


async def r4_unfinalized_resume(gateway: Gateway) -> None:
    """A finished-in-bytes but not-yet-stored upload must not be abandoned (M-776).

    The most common cut on a congested link lands *after* the last byte reached the gateway but
    *before* it was assembled into a media row (the store call or the final ACK dies). The bytes
    sit in the session's ``part`` file; the client still has no media_id. Treating "all bytes
    received" as "done" made ``begin`` skip that session and hand back a brand-new 0-offset one,
    so the received bytes were stranded and the attachment never landed — exactly the owner's
    「附件上传一阵就没了」. Re-``begin`` must hand the *same* session back at ``offset == total`` so
    the client's 0-byte finalize chunk (Android ``MediaResume.uploadLoop``) turns it into exactly
    one media, and the stranded upload must stay visible to the operator meanwhile.
    """
    data = make_data(TOTAL)
    sha = hashlib.sha256(data).hexdigest()
    calls = {"n": 0}

    async def fake_store_media(request, body, content_type, wanted_name, digest=""):
        calls["n"] += 1
        gateway.store.media_id = "m-unfinalized"
        return web.json_response({"ok": True, "media_id": "m-unfinalized", "bytes": len(body)})

    gateway._store_media = fake_store_media  # type: ignore[assignment]

    # All bytes on disk, but the handler's finish/store step deliberately not run — the exact
    # state after an interruption between "last byte received" and "stored".
    sess = gateway.uploads.begin(sha256=sha, total=TOTAL, name="late.bin")
    gateway.uploads.append(sess.upload_id, 0, data)
    disk = gateway.uploads.status(sess.upload_id)
    check("R4 all bytes reached the gateway before the cut",
          disk.offset == TOTAL and not disk.media_id,
          f"offset={disk.offset}/{TOTAL} media_id={disk.media_id!r}")

    rows = {r.get("upload_id"): r for r in gateway.uploads.progress()}
    check("R4 the received-but-unstored upload is visible in diagnostics (has not vanished)",
          rows.get(sess.upload_id, {}).get("offset") == TOTAL,
          f"progress_rows={sorted(rows)}")

    again = _body(await gateway.handle_media_session_begin(
        Req(json_body={"sha256": sha, "total": TOTAL, "name": "late.bin"})))
    check("R4 re-begin hands the received bytes back (same session at offset==total, not a fresh 0)",
          again.get("upload_id") == sess.upload_id and again.get("offset") == TOTAL,
          f"upload_id={again.get('upload_id') == sess.upload_id} offset={again.get('offset')}")

    # The Android client's 0-byte finalize chunk must still turn it into exactly one media.
    fin = _body(await gateway.handle_media_session_append(
        Req(upload_id=sess.upload_id, headers={"X-Offset": str(TOTAL)}, body=b"")))
    check("R4 the 0-byte finalize chunk stores exactly one media (no full re-upload)",
          fin.get("media_id") == "m-unfinalized" and calls["n"] == 1,
          f"media_id={fin.get('media_id')!r} store_calls={calls['n']}")


async def r3_attribution(gateway: Gateway) -> None:
    """Every media failure body must name a `reason` from the one vocabulary (single exit)."""
    vocab = _vocabulary()
    check("R3 the upload reason vocabulary is present (resume.UPLOAD_REASONS)",
          bool(vocab), f"vocab={sorted(vocab)}")

    data = make_data(CHUNK)
    sha = hashlib.sha256(data).hexdigest()
    too_big = gateway.settings.max_body_bytes + 1
    cases: list[tuple[str, object]] = []

    # begin: bad json / bad sha / missing total / over the ceiling
    cases.append(("begin bad json", await gateway.handle_media_session_begin(
        Req(json_exc=ValueError("no json")))))
    cases.append(("begin bad sha", await gateway.handle_media_session_begin(
        Req(json_body={"sha256": "zz", "total": CHUNK}))))
    cases.append(("begin bad total", await gateway.handle_media_session_begin(
        Req(json_body={"sha256": sha, "total": "x"}))))
    cases.append(("begin too large", await gateway.handle_media_session_begin(
        Req(json_body={"sha256": sha, "total": too_big}))))

    # status: unknown session
    cases.append(("status unknown session",
                  await gateway.handle_media_session_status(Req(upload_id="nope"))))

    # append: bad offset / unknown / conflict
    sess = gateway.uploads.begin(sha256=sha, total=CHUNK, name="x.bin")
    cases.append(("append bad offset", await gateway.handle_media_session_append(
        Req(upload_id=sess.upload_id, headers={"X-Offset": "abc"}, body=b"ab"))))
    cases.append(("append unknown session", await gateway.handle_media_session_append(
        Req(upload_id="nope", headers={"X-Offset": "0"}, body=b"ab"))))
    cases.append(("append offset conflict", await gateway.handle_media_session_append(
        Req(upload_id=sess.upload_id, headers={"X-Offset": "9999"}, body=b"ab"))))

    for label, resp in cases:
        body = _body(resp)
        check(f"R3 {label} carries a reason in the vocabulary",
              body.get("reason") in vocab,
              f"status={resp.status} reason={body.get('reason')!r} error={body.get('error')!r}")


async def r3_chain_supersede(gateway: Gateway) -> None:
    """An abort that coincides with a supersede of this install is named `chain_superseded` (M-464).

    The gateway already stamps `_supersede_times` when it retires an older app link; an upload
    abort inside that window must say 「链被顶替」 rather than a generic `packet_loss`, so the owner
    can tell our own supersede apart from a carrier drop.
    """
    import time as _time

    gateway._supersede_times["gate|install"] = [_time.time()]
    try:
        resp = await gateway.handle_media_session_append(
            Req(upload_id="gone", headers={"X-Offset": "0"},
                read_exc=ConnectionResetError(104, "Connection reset by peer")))
        body = _body(resp)
        check("R3 an abort inside the supersede window is named chain_superseded",
              body.get("reason") == "chain_superseded",
              f"status={resp.status} reason={body.get('reason')!r}")
    finally:
        gateway._supersede_times.clear()


async def r3_unauthorized(gateway: Gateway) -> None:
    """No identity at all → unauthorized, still attributed (single exit)."""
    gateway._app_identity = _nobody  # type: ignore[assignment]
    gateway._node_identity = _nobody  # type: ignore[assignment]
    resp = await gateway.handle_media_session_begin(Req(json_body={}))
    body = _body(resp)
    check("R3 unauthenticated begin carries reason=unauthorized",
          resp.status == 401 and body.get("reason") in _vocabulary(),
          f"status={resp.status} reason={body.get('reason')!r}")


async def r_progress(gateway: Gateway) -> None:
    """In-flight uploads must be readable (start / bytes-so-far), not just a global counter."""
    progress = getattr(gateway.uploads, "progress", None)
    check("R3 UploadSessions exposes in-flight progress()",
          callable(progress), f"type={type(progress).__name__}")
    if not callable(progress):
        return
    data = make_data(2 * CHUNK)
    sha = hashlib.sha256(data).hexdigest()
    sess = gateway.uploads.begin(sha256=sha, total=2 * CHUNK, name="inflight.bin")
    gateway.uploads.append(sess.upload_id, 0, data[:CHUNK])
    rows = {r.get("upload_id"): r for r in gateway.uploads.progress()}
    row = rows.get(sess.upload_id, {})
    check("R3 an in-flight upload shows offset/total/age",
          row.get("offset") == CHUNK and row.get("total") == 2 * CHUNK and "age_s" in row,
          f"row={row}")
    gateway.uploads.discard(sess.upload_id)


async def main() -> int:
    gateway = Gateway(settings=_settings(), store=FakeStore())
    gateway._app_identity = _identity  # type: ignore[assignment]
    gateway._node_identity = _nobody  # type: ignore[assignment]

    print("== attachment_upload_resumable selftest ==")
    await r1_r2(gateway)
    await r4_unfinalized_resume(gateway)
    await r3_attribution(gateway)
    await r3_chain_supersede(gateway)
    await r3_unauthorized(gateway)
    await r_progress(gateway)

    failed = _RESULTS.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
