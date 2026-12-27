#!/usr/bin/env python3
"""attachment_resume —— 附件分片上传 / 断点续传 + 下载 Range（A-377）的判据本体。

跑法（与门禁壳 ops/checks/attachment_resume.sh 一致）：

    <repo>/.venv/bin/python gw/hermeslink_gateway/tests/attachment_resume_selftest.py

自证（先红后绿、能判红）——H1/H2 是同一段客户端逻辑，差别只在续传开/关：

    H1 续传有效：模拟 10% 丢包的拥塞链路，60 MB 上传在第 1/2 次于 ~30%/60% 处断开，第 3 次
       完整落库且 sha256 与源文件一致；网关收到的字节总量 < 1.3× 文件大小。贴三次尝试的读数。
    H2 反向自检：关掉续传（清掉 offset 记录 = 每次都从 0 重来）时同一场景 **必须判红**
       （收到字节 ≥ 1.3×），证明 H1 的绿不是"测试没跑到续传路径"。
    H3 失败可诊断：链路不可用时给出分类原因（限流/丢包/超时/离线…），不是仅「失败」。
    H4 兼容退化：老协议整包路径仍在；整包单块走同一条存档核心也能上传成功。

为什么不用 `tc netem`：本沙箱无 CAP_NET_ADMIN（实测 `tc qdisc add dev lo root netem loss 10%`
→ `RTNETLINK answers: Operation not permitted`），于是用**确定性的传输层截断**复刻同样的语义
——服务端先收到一个前缀再断连，客户端据此续传。判据仍驱动产品真码 `hermeslink_gateway/resume.py`，
不依赖 Postgres / aiohttp / 设备。

本文件按 story 约定属于产品仓 `gw/hermeslink_gateway/tests/`（治理仓 ops/checks 的壳转发到这里）。
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import random
import re
import sys
import tempfile
from pathlib import Path

FAILS = 0
HERE = Path(__file__).resolve()
RESUME_PY = HERE.parents[1] / "resume.py"
APP_PY = HERE.parents[1] / "app.py"
SIZE_MB = int(os.environ.get("HERMESLINK_RESUME_MB", "60"))
SIZE = SIZE_MB * 1024 * 1024


def load_resume():
    """Import resume.py by path.

    The package ``__init__`` eagerly imports aiohttp (the aiohttp handlers), which the gate must
    not need; loading the framework-free module directly keeps this judgment runnable with a bare
    ``python3``.
    """
    spec = importlib.util.spec_from_file_location("hl_resume", RESUME_PY)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl_resume"] = mod  # dataclasses resolves cls.__module__ through sys.modules
    spec.loader.exec_module(mod)
    return mod


def check(label: str, ok: bool, detail: str = "") -> None:
    global FAILS
    if not ok:
        FAILS += 1
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def source_sample(total: int) -> bytes:
    # Deterministic so two runs read the same; fast enough at 60 MB.
    rng = random.Random(0x377)
    return rng.randbytes(total)


def drive_lossy(resume_mod, sessions, data, sha, drops, *, resume):
    """The client half of the protocol, over a link that truncates at each fraction in ``drops``.

    Returns ``(session, total_received_bytes)``. This is *deliberately* written only against the
    public API (begin/status/append/finish), so the H2 run really is "the same client with resume
    switched off".
    """
    received = 0
    # Each drop fraction ends one broken attempt; the final leg (1.0) runs to completion.
    plan = list(drops) + [1.0]
    sess = None
    for i, frac in enumerate(plan):
        if sess is None or not resume:
            sess = sessions.begin(sha256=sha, total=len(data), name="big.bin",
                                  content_type="application/octet-stream")
        else:
            sess = sessions.status(sess.upload_id)
        start = sess.offset if resume else 0
        target = min(len(data), int(len(data) * frac))
        step = 1024 * 1024
        while start < target:
            n = min(step, target - start)
            sessions.append(sess.upload_id, start, data[start:start + n])
            received += n
            start += n
        # connection dropped here (no offset write-back needed: the part file already holds it)
    part, digest, final = sessions.finish(sess.upload_id)
    return final, received, digest


def h1_h2(resume_mod) -> None:
    data = source_sample(SIZE)
    sha = hashlib.sha256(data).hexdigest()
    drops = [0.30, 0.60]

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / ".uploads"
        sessions = resume_mod.UploadSessions(base, max_bytes=200 * 1024 * 1024, resume=True)
        final, received, digest = drive_lossy(resume_mod, sessions, data, sha, drops, resume=True)
        ratio = received / len(data)
        print(f"      H1 readings: size={len(data)} received={received} ratio={ratio:.3f} "
              f"offset={final.offset}/{final.total} sha256={digest[:16]}…")
        check("H1 sha256 matches source", digest == sha, f"{digest[:16]}… vs {sha[:16]}…")
        check("H1 upload complete", final.offset == final.total, f"{final.offset}/{final.total}")
        check("H1 gateway received < 1.3x file size", ratio < 1.3, f"ratio={ratio:.3f} (<1.30)")

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / ".uploads"
        # resume=False == "清掉网关 offset 记录 / 关掉续传"
        sessions = resume_mod.UploadSessions(base, max_bytes=200 * 1024 * 1024, resume=False)
        final, received, digest = drive_lossy(resume_mod, sessions, data, sha, drops, resume=False)
        ratio = received / len(data)
        print(f"      H2 readings: size={len(data)} received={received} ratio={ratio:.3f} "
              f"offset={final.offset}/{final.total} sha256={digest[:16]}…")
        check("H2 no-resume run still completes (scenario is valid)", digest == sha,
              f"{digest[:16]}…")
        check("H2 efficiency bar goes RED without resume (>=1.3x)",
              ratio >= 1.3, f"ratio={ratio:.3f} (>=1.30)")


def h1_duplicate_retry(resume_mod) -> None:
    """A re-sent (lost-ACK) chunk must not be charged to the link twice."""
    data = source_sample(4 * 1024 * 1024)
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        sessions = resume_mod.UploadSessions(Path(tmp) / ".uploads", max_bytes=64 * 1024 * 1024)
        sess = sessions.begin(sha256=sha, total=len(data), name="d.bin")
        sessions.append(sess.upload_id, 0, data[: 2 * 1024 * 1024])
        before = sessions.received_total(sess.upload_id)
        # the client never saw the ACK, resends the same 2 MB
        sessions.append(sess.upload_id, 0, data[: 2 * 1024 * 1024])
        after = sessions.received_total(sess.upload_id)
        check("H1b duplicate chunk not counted twice", before == after and after == 2 * 1024 * 1024,
              f"before={before} after={after}")


def h3(resume_mod) -> None:
    cases = [
        ("rate limit", resume_mod.classify_failure(status=429), "rate_limited"),
        ("packet loss", resume_mod.classify_failure(exc=ConnectionResetError("reset")), "packet_loss"),
        ("timeout", resume_mod.classify_failure(exc=TimeoutError("timed out")), "timeout"),
        ("offline", resume_mod.classify_failure(exc=ConnectionRefusedError()), "offline"),
        ("too large", resume_mod.classify_failure(status=413), "too_large"),
        ("offset conflict", resume_mod.classify_failure(status=409), "offset_conflict"),
        ("unauthorized", resume_mod.classify_failure(status=401), "unauthorized"),
    ]
    seen = set()
    for label, (cat, msg), want in cases:
        seen.add(cat)
        ok = cat == want and msg and msg != "上传失败"
        check(f"H3 {label} classified", ok, f"{cat} / {msg}")
    check("H3 categories are distinct", len(seen) == len(cases), f"{len(seen)} categories")


def h4(resume_mod) -> None:
    # Functional: a single whole-body chunk through the same store core.
    data = source_sample(3 * 1024 * 1024)
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        sessions = resume_mod.UploadSessions(Path(tmp) / ".uploads", max_bytes=64 * 1024 * 1024)
        sess = sessions.begin(sha256=sha, total=len(data), name="whole.bin")
        sessions.append(sess.upload_id, 0, data)
        part, digest, final = sessions.finish(sess.upload_id)
        check("H4 single-shot whole-body upload succeeds", digest == sha and final.offset == len(data),
              f"offset={final.offset}/{final.total} received={final.received}")
    # Static: the legacy one-shot route and the new session routes must both be wired.
    src = APP_PY.read_text()
    check("H4 legacy POST /api/v1/media still wired",
          'add_post("/api/v1/media", self.handle_media_upload)' in src)
    check("H4 session routes wired",
          'add_post("/api/v1/media/session"' in src
          and 'add_put("/api/v1/media/session/{upload_id}"' in src)


def h_range(resume_mod) -> None:
    cases = [
        ("bytes=0-4", 100, (0, 5)),
        ("bytes=-5", 100, (95, 100)),
        ("bytes=50-", 100, (50, 100)),
        ("bytes=0-99", 100, (0, 100)),
    ]
    for header, total, want in cases:
        got = resume_mod.parse_range(header, total)
        check(f"H5 Range {header}", got == want, f"{got} (want {want})")
    check("H5 no Range header means full body", resume_mod.parse_range("", 100) is None)
    for bad in ("bytes=200-300", "items=0-1", "bytes=5-3"):
        try:
            resume_mod.parse_range(bad, 100)
            check(f"H5 reject {bad}", False, "no error raised")
        except ValueError:
            check(f"H5 reject {bad}", True)


def main() -> int:
    if not RESUME_PY.is_file():
        print(f"FAIL script_present — missing {RESUME_PY}")
        print("fails=1")
        return 1
    resume_mod = load_resume()
    print(f"== attachment_resume selftest (size={SIZE} bytes) ==")
    h1_h2(resume_mod)
    h1_duplicate_retry(resume_mod)
    h3(resume_mod)
    h4(resume_mod)
    h_range(resume_mod)
    print(f"fails={FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
