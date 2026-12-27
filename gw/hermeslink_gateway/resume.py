"""Resumable, chunked attachment uploads + Range downloads (A-377).

Why this exists
---------------
A phone on a congested, tunneled uplink cannot push a 60 MB attachment through one POST. A
connection that dies at 30% used to mean starting over: every retry re-sent every byte, so a flaky
link either never finished a large file or burned several times the file size of uplink -- exactly
the hard requirement the story calls out ("拥塞链路下的硬要求").

This module keeps the bytes that already arrived and tells the client a byte offset to continue
from, so the total the gateway receives stays at ~the file size instead of a multiple of it. It is
deliberately **framework free** (stdlib only, no asyncio/aiohttp): the handlers in ``app.py`` are a
thin shell over it, which is also what lets the acceptance gate
(``tests/attachment_resume_selftest.py``) drive the same code the product runs.

Wire shape (see docs/PROTOCOL.md):

    POST /api/v1/media/session          -> {"upload_id", "offset", "total"}
    GET  /api/v1/media/session/{id}     -> {"upload_id", "offset", "total", "received"}
    PUT  /api/v1/media/session/{id}     body=chunk, X-Offset: <start>  -> progress or final
    (legacy) POST /api/v1/media         whole body, unchanged             -> final
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

# A chunk bigger than this is a client bug (or an attacker); the aiohttp layer caps the whole body
# anyway, this is the second belt for the on-disk session.
MAX_CHUNK_BYTES = int(os.environ.get("HERMESLINK_MAX_CHUNK_BYTES", str(32 * 1024 * 1024)))
# Sessions that never finish are garbage; the retention sweep reuses this window.
SESSION_TTL_S = int(os.environ.get("HERMESLINK_UPLOAD_SESSION_TTL_S", str(48 * 3600)))

_READ_CHUNK = 1024 * 1024


class ResumableError(Exception):
    """Base for the failures a client is expected to be able to act on."""


class UnknownSession(ResumableError):
    pass


class OffsetConflict(ResumableError):
    """The client sent a chunk starting somewhere other than where the file currently ends."""

    def __init__(self, offset: int) -> None:
        super().__init__(f"offset conflict, expected {offset}")
        self.offset = offset


class IntegrityError(ResumableError):
    """The assembled bytes do not match the hash the client claimed up front."""


class TooLarge(ResumableError):
    def __init__(self, total: int, limit: int) -> None:
        super().__init__(f"upload of {total} bytes exceeds the {limit} byte ceiling")
        self.total = total
        self.limit = limit


@dataclass
class Session:
    upload_id: str
    sha256: str
    total: int
    name: str
    content_type: str
    received: int          # cumulative bytes ever written (>= offset once a retry restarted)
    created_at: float
    # How far the client got: the part file is the truth, `received` is only for the efficiency
    # reading (bytes actually charged to the link).
    offset: int = 0
    # Set once the assembled bytes were handed to the media store. A completed session stays
    # queryable for its TTL so a client that lost the final ACK gets the *same* media_id back
    # instead of a 404 and a full re-upload (idempotent finalize, M-464).
    media_id: str = ""

    @property
    def done(self) -> bool:
        return bool(self.media_id) or (self.total > 0 and self.offset >= self.total)

    @property
    def completed(self) -> bool:
        return bool(self.media_id)

    def as_dict(self) -> Dict[str, object]:
        return {
            "upload_id": self.upload_id,
            "offset": self.offset,
            "total": self.total,
            "received": self.received,
            "sha256": self.sha256,
            "name": self.name,
            "content_type": self.content_type,
            "done": self.done,
            "media_id": self.media_id,
        }


def _hash_file(path: Path) -> Tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    with path.open("rb") as fh:
        while True:
            block = fh.read(_READ_CHUNK)
            if not block:
                break
            h.update(block)
            n += len(block)
    return h.hexdigest(), n


class UploadSessions:
    """On-disk store of in-flight uploads, keyed by an unguessable ``upload_id``.

    One directory per session: ``<base>/<upload_id>/part`` holds the bytes that arrived,
    ``<base>/<upload_id>/meta.json`` holds the claimed hash, the expected total and the running
    byte count. A restart loses nothing a retry cannot re-derive: ``begin`` finds the half-finished
    session again by hash, so the client is handed the offset it reached before the drop.
    """

    def __init__(self, base_dir: Path, *, max_bytes: int, resume: bool = True) -> None:
        self.base = Path(base_dir)
        self.max_bytes = int(max_bytes) if max_bytes else 0
        # `resume=False` is the H2 reverse switch: the gate proves the efficiency bar *fails* once
        # offsets are not carried over, so a green reading cannot come from a test that never ran
        # the resume path at all.
        self.resume = bool(resume)

    # ------------------------------------------------------------- paths

    def _dir(self, upload_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", upload_id or ""):
            raise UnknownSession(f"bad upload_id {upload_id!r}")
        return self.base / upload_id

    def _part(self, upload_id: str) -> Path:
        return self._dir(upload_id) / "part"

    def _load(self, upload_id: str) -> Session:
        d = self._dir(upload_id)
        meta_file = d / "meta.json"
        if not meta_file.is_file():
            raise UnknownSession(upload_id)
        meta = json.loads(meta_file.read_text())
        total = int(meta.get("total") or 0)
        media_id = ""
        done_file = d / "done.json"
        if done_file.is_file():
            media_id = str(json.loads(done_file.read_text()).get("media_id") or "")
        part = d / "part"
        offset = part.stat().st_size if part.is_file() else (total if media_id else 0)
        return Session(
            upload_id=upload_id,
            sha256=str(meta.get("sha256") or ""),
            total=total,
            name=str(meta.get("name") or ""),
            content_type=str(meta.get("content_type") or ""),
            received=int(meta.get("received") or offset),
            created_at=float(meta.get("created_at") or time.time()),
            offset=offset,
            media_id=media_id,
        )

    def _save(self, s: Session) -> None:
        meta = {
            "sha256": s.sha256,
            "total": s.total,
            "name": s.name,
            "content_type": s.content_type,
            "received": s.received,
            "created_at": s.created_at,
        }
        tmp = self._dir(s.upload_id) / "meta.json.tmp"
        tmp.write_text(json.dumps(meta))
        tmp.replace(self._dir(s.upload_id) / "meta.json")

    # ------------------------------------------------------------- api

    def begin(self, *, sha256: str, total: int, name: str = "", content_type: str = "") -> Session:
        """Open (or reopen) an upload for a claimed hash+size and report the resume offset."""
        if total <= 0:
            raise ResumableError("total must be a positive byte count")
        if self.max_bytes and total > self.max_bytes:
            raise TooLarge(total, self.max_bytes)
        self.base.mkdir(parents=True, exist_ok=True)
        if self.resume:
            existing = self._find_incomplete(sha256, total)
            if existing is not None:
                return existing
        upload_id = secrets.token_urlsafe(18)
        d = self._dir(upload_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "part").write_bytes(b"")
        s = Session(upload_id=upload_id, sha256=sha256, total=total, name=name,
                    content_type=content_type, received=0, created_at=time.time(), offset=0)
        self._save(s)
        return s

    def _find_incomplete(self, sha256: str, total: int) -> Optional[Session]:
        if not self.base.is_dir():
            return None
        for meta_file in sorted(self.base.glob("*/meta.json")):
            try:
                s = self._load(meta_file.parent.name)
            except Exception:
                continue
            # Match on "not yet stored", NOT "not yet all-received": a session whose part file
            # holds every byte but which was never finalized (the store call / final ACK died on
            # a congested link) must be handed back so the client's 0-byte finalize chunk turns
            # the received bytes into one media — otherwise they are stranded and a fresh
            # 0-offset session is opened, re-sending the whole file (M-776 半成品丢失).
            if s.sha256 == sha256 and s.total == total and not s.completed:
                return s
        return None

    def status(self, upload_id: str) -> Session:
        return self._load(upload_id)

    def append(self, upload_id: str, offset: int, data: bytes) -> Session:
        """Append a chunk at ``offset``. Idempotent for a re-sent overlapping chunk.

        The lost-ACK retry is the normal case on a bad link: the client resends the chunk the
        server already stored. We accept it as long as the bytes agree, instead of double counting
        it against the efficiency budget or failing the whole upload.
        """
        if len(data) > MAX_CHUNK_BYTES:
            raise TooLarge(len(data), MAX_CHUNK_BYTES)
        s = self._load(upload_id)
        if s.media_id:
            # Already assembled and stored: a retried chunk (the ACK was lost) is a no-op that
            # reports the original media_id, never a second copy (idempotent finalize, M-464).
            return s
        part = self._part(upload_id)
        cur = part.stat().st_size
        if offset > cur:
            raise OffsetConflict(cur)
        if offset + len(data) > s.total:
            raise IntegrityError("chunk runs past the declared total")
        if offset < cur:
            with part.open("rb") as fh:
                fh.seek(offset)
                have = fh.read(len(data))
            if have == data:
                return s                       # exact duplicate: already counted
            if data.startswith(have):
                data = data[len(have):]        # partial overlap: keep only what is new
                offset = cur
            else:
                raise IntegrityError("resumed bytes disagree with what was already stored")
        if data:
            with part.open("ab") as fh:
                fh.write(data)
            s.received += len(data)
            s.offset = part.stat().st_size
            self._save(s)
        return s

    def finish(self, upload_id: str) -> Tuple[Path, str, Session]:
        """Verify the assembled file and hand back (part_path, sha256, session).

        The caller owns storage (dedup + hash row); this module owns only the bytes and the
        integrity proof, which keeps it free of the message store.
        """
        s = self._load(upload_id)
        part = self._part(upload_id)
        digest, size = _hash_file(part)
        if size != s.total:
            raise IntegrityError(f"assembled {size} bytes but {s.total} were declared")
        if s.sha256 and digest != s.sha256:
            raise IntegrityError("assembled bytes do not match the claimed sha256")
        s.offset = size
        return part, digest, s

    def mark_completed(self, upload_id: str, media_id: str) -> None:
        """Remember the media a finished session became, then drop the now-duplicate part bytes.

        The store owns the bytes from here; the tiny marker is what lets a client that lost the
        final ACK ask again and get the *same* id rather than 404 + re-upload (M-464). The sweep
        reclaims it by the session's TTL like any other finished upload.
        """
        d = self._dir(upload_id)
        tmp = d / "done.json.tmp"
        tmp.write_text(json.dumps({"media_id": media_id, "at": time.time()}))
        tmp.replace(d / "done.json")
        (d / "part").unlink(missing_ok=True)

    def discard(self, upload_id: str) -> None:
        shutil.rmtree(self._dir(upload_id), ignore_errors=True)

    def sweep(self, *, ttl_s: int = SESSION_TTL_S, now: Optional[float] = None) -> int:
        """Drop sessions older than ``ttl_s``; returns how many went."""
        if not self.base.is_dir():
            return 0
        now = now if now is not None else time.time()
        gone = 0
        for meta_file in list(self.base.glob("*/meta.json")):
            try:
                s = self._load(meta_file.parent.name)
            except Exception:
                continue
            if now - s.created_at > ttl_s:
                self.discard(s.upload_id)
                gone += 1
        return gone

    def received_total(self, upload_id: str) -> int:
        return self._load(upload_id).received

    def progress(self) -> list:
        """Not-yet-finished sessions, oldest first — the operator's upload reading.

        M-464 requirement 3: the phone/operator must be able to see "开始/已传字节" while an upload
        is in flight, not just a bare failure afterwards. Reuses the same on-disk truth ``status``
        serves one session at a time (offset = the part file, so a gateway restart does not lose it).

        M-776: "not finished" means *not stored* (no media_id), not "offset < total". A session
        whose bytes all arrived but whose finalize was cut off (offset == total, ``done`` True,
        no media) is exactly the stranded 半成品 the owner could not see; it stays listed, with
        ``done`` so the reader can tell "finalize pending" from "still uploading".
        """
        out: list = []
        if not self.base.is_dir():
            return out
        now = time.time()
        for meta_file in sorted(self.base.glob("*/meta.json")):
            try:
                s = self._load(meta_file.parent.name)
            except Exception:  # noqa: BLE001 - a corrupt meta file is skipped, not fatal
                continue
            if s.completed:
                continue
            out.append({
                "upload_id": s.upload_id,
                "offset": s.offset,
                "total": s.total,
                "received": s.received,
                "done": s.done,
                "age_s": round(now - s.created_at, 1),
            })
        return out


# --------------------------------------------------------------------- helping hands

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def parse_range(header: str, total: int) -> Optional[Tuple[int, int]]:
    """Parse a single-range ``Range: bytes=a-b`` into an inclusive ``(start, end)``.

    Returns ``None`` when the client asked for the whole file (no header). Raises ``ValueError``
    for a range that cannot be satisfied, which the handler answers 416 (a cache or a resuming
    downloader that gets a wrong 200 then restarts from zero — the exact waste this story removes).
    """
    if not header:
        return None
    m = _RANGE_RE.match(header.strip())
    if not m:
        raise ValueError("unsupported range unit")
    start_s, end_s = m.group(1), m.group(2)
    if start_s == "" and end_s == "":
        raise ValueError("empty range")
    if start_s == "":
        n = int(end_s)
        if n <= 0:
            raise ValueError("zero-length suffix range")
        start = max(0, total - n)
        end = total - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s != "" else total - 1
    if total <= 0 or start >= total or start > end:
        raise ValueError("range not satisfiable")
    return start, end + 1  # half-open, what HTTP Content-Range wants


# What the phone can say to the user. Every branch here is a *different action*: retry now
# (transient), wait (rate limit), pick a smaller file, re-pair — never a bare "失败".
_REASONS: Tuple[Tuple[str, str], ...] = (
    ("rate_limited", "网关限流，稍后自动重试"),
    ("packet_loss", "连接中断（丢包/拥塞），将从断点续传"),
    # A newer link from the same install took over the app socket mid-upload. Distinct from a plain
    # packet drop because the *cause* is our own supersede, not the carrier: the bytes are safe and
    # a resume is all that is needed (M-464 「链被顶替」).
    ("chain_superseded", "链路被新连接顶替，已从断点续传"),
    # The tunnel/proxy on the way to the node dropped us (broken pipe / 502 / 504), not the phone.
    ("proxy_interrupted", "网关到节点的代理中断，将从断点续传"),
    ("timeout", "传输超时，将从断点续传"),
    ("offline", "连不上网关（离线或通道未起）"),
    ("too_large", "文件超过网关上限"),
    ("offset_conflict", "续传位置不一致，已按服务端位置重试"),
    ("unauthorized", "身份失效，需要重新配对"),
    ("server_error", "网关内部错误"),
    ("integrity", "内容校验失败，需重新上传"),
    ("unknown", "上传失败"),
)


# The one vocabulary every media/upload failure body draws from (M-464 "唯一出口"). The first ten
# are the client-readable transport reasons (kept byte-compatible with `MediaResume.classify`); the
# last three are the resumable-session protocol answers. New spelling = add it here, nowhere else.
UPLOAD_REASONS: Tuple[str, ...] = tuple(k for k, _ in _REASONS) + (
    "bad_request", "unknown_session", "bad_offset",
)


def classify_failure(
    *, status: Optional[int] = None, exc: Optional[BaseException] = None, short_body: bool = False,
    superseded: bool = False,
) -> Tuple[str, str]:
    """Map a transport/HTTP failure to ``(category, human_message)``.

    H3: when the link is unusable the phone must say *why* (rate limit / loss / timeout), not just
    "失败". Kept here (not only in the Kotlin client) so the wire contract has one spelling and the
    gate can assert it without a device.

    ``superseded=True`` means the gateway *knows* a newer link of the same install took over around
    this abort (M-464): the failure is then attributed to our own supersede, not to generic packet
    loss, so the client's reason and the operator's log both say 「链被顶替」.
    """
    if short_body and exc is None and status is None:
        exc = ConnectionResetError("short body")
    if superseded:
        return "chain_superseded", dict(_REASONS)["chain_superseded"]
    if isinstance(exc, TimeoutError) or "timed out" in str(exc or "").lower():
        return "timeout", dict(_REASONS)["timeout"]
    if isinstance(exc, BrokenPipeError):
        # The *peer's write* stopped: on this hop that is the tunnel/proxy, not the phone. Kept
        # apart from a client reset so the operator can tell "our relay died" from "the phone left".
        return "proxy_interrupted", dict(_REASONS)["proxy_interrupted"]
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, EOFError)):
        return "packet_loss", dict(_REASONS)["packet_loss"]
    if isinstance(exc, (ConnectionRefusedError,)) or type(exc).__name__ in (
        "gaierror", "socket.gaierror",
    ):
        return "offline", dict(_REASONS)["offline"]
    if status is not None:
        if status == 429:
            return "rate_limited", dict(_REASONS)["rate_limited"]
        if status == 413:
            return "too_large", dict(_REASONS)["too_large"]
        if status == 409:
            return "offset_conflict", dict(_REASONS)["offset_conflict"]
        if status in (401, 403):
            return "unauthorized", dict(_REASONS)["unauthorized"]
        if status in (502, 504):
            return "proxy_interrupted", dict(_REASONS)["proxy_interrupted"]
        if status >= 500:
            return "server_error", dict(_REASONS)["server_error"]
        if status == 0:
            return "offline", dict(_REASONS)["offline"]
    return "unknown", dict(_REASONS)["unknown"]


def reason_message(category: str) -> str:
    return dict(_REASONS).get(category, category)


def default_upload_dir(media_dir: Path) -> Path:
    """Where in-flight sessions live: a sibling of the media dir, NOT a subdirectory.

    The retention/janitor scripts glob the media directory; a subdirectory there is read as one
    more orphan file (the same reason `media-quarantine/` sits outside it). Keeping sessions
    beside the media they become means the final rename is on one filesystem.
    """
    media_dir = Path(media_dir)
    return media_dir.parent / (media_dir.name + "-uploads")
