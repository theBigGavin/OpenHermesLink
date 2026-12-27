"""HermesLink gateway — HTTP + WebSocket surface.

Layout (all on 127.0.0.1:8890, the Cloudflare tunnel is the only public entrance):

    GET  /                     status page (this is what https://gateway.example.com/ serves)
    GET  /healthz              liveness + db + live nodes
    GET  /node                 node WebSocket (Bearer <node token>) — nodes dial OUT
    POST /api/v1/send          app -> node message  (Bearer <app token>)
    GET  /api/v1/messages      history / backlog   (Bearer <app token>)
    GET  /api/v1/nodes         known nodes
    GET  /api/v1/manifest      published mini apps
    POST /api/v1/miniapp/register     node self-registers a page's public host (Bearer <node credential>)
    POST /api/v1/miniapp/unregister   node removes a page's public host
    POST /api/v1/miniapp/list         node reads its current registrations
      (body {node,host,port,title}; the node's claimed `node` must equal its credential's node;
       proxied to the local registry on 127.0.0.1:8892 whose credential the gateway reads from a
       file — the node never sees it. Reply relays the registry's {ok,url,output}.)

Protocol v1 is defined in AGENTS.md §4.5. Two invariants worth restating because both have
already caused silent data loss in this project:

  * ``ws.send_str()`` must be awaited — see :class:`hermeslink_gateway.hub.NodeLink`.
  * a node frame that fails to process must never kill the node's link.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone
from urllib.parse import unquote
import contextlib
import hashlib
import hmac
import html
import os
import pathlib
import json
import re
import logging

from . import media_sign, resume, vnc_direct
import secrets
import uuid
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from aiohttp import WSMsgType, web

from .config import Settings
from .handoff_signal import SignalGate, classify as classify_handoff_signal
from .readonly_cmd import is_read_only
from .hub import Hub, NodeLink
from . import markdown
from . import markdown_blocks
from .plugin_expected import read_expected
from . import message_format
from . import decision_merge
from . import prose_ask
from . import miniapp_urls
from .store import Store, wire_default


class AppClient:
    """One App WebSocket. The App holds a single link for every contact (PLAN.md §App↔服务器),
    so a client subscribes to (node, profile) pairs and the gateway fans out per-chat events.

    Writes are split in two on purpose:

    * ``send()`` — awaits the socket. Control frames (auth, hello.ack, pong, error) are
      request/response: the caller needs them ordered and, for the handshake, already gone out.
    * ``offer()`` — enqueues and returns at once. Everything broadcast goes through here, so a
      phone that stops reading can only lose **its own** frames. Measured 2026-11-03: with
      broadcast awaiting each socket, one backgrounded emulator pushed the node ingest path from
      40 ms/message to 1–3 s/message and 100 seeded messages landed 9 times.
    """

    # Bounded per-client queue. Full = this client is not consuming; drop the oldest and count.
    QUEUE_MAX = int(os.environ.get("HERMESLINK_APP_QUEUE", "256"))

    def __init__(self, ws: Any) -> None:
        self.ws = ws
        # Subscribed (node, profile) pairs. EMPTY MEANS NOTHING: the old "empty = every
        # profile" rule turned a forgotten (or legacy, name-only) subscribe into a full
        # cross-node feed — the WS half of the crosstalk bug, since every node publishes a
        # profile called "default".
        self.subscriptions: set[tuple[str, str]] = set()
        # Stable per-install id from the app's hello. The send endpoint uses it to skip the
        # sender when echoing a message back to the user's own devices — without it, the phone
        # that pressed send also receives its own message and renders it twice (once from the
        # socket, once from its own outbox row) until the POST returns.
        self.client_id: str = ""
        # The build this device is running, from `hello`. Populated only by clients that send it
        # (0.1.63+): an empty value means "old client", not "unknown server state".
        self.app_version: str = ""
        self.app_build: int = 0
        # Who this socket belongs to, decided by the handshake — never by a frame field. Empty
        # until the credential (device HMAC or the legacy shared token) has been accepted.
        self.device_id: str = ""
        self.device_kind: str = ""
        self._lock = asyncio.Lock()
        self.closed = False
        # 连接标识：只用于日志关联。客户端说"我收到/没收到"时，靠它把 app 侧的
        # socket 与网关侧的 hello/投递/discard 一一对上（2026-11-03 那次两边日志对不齐，
        # 就是因为日志里没有任何"哪条连接"的字段）。
        self.cid = secrets.token_hex(3)
        # Fan-out state: bounded queue + the single writer that owns outbound broadcast frames.
        # The writer is started on first ``offer()`` so constructing an AppClient never needs a
        # running loop (tests build them directly).
        self._q: asyncio.Queue = asyncio.Queue(maxsize=self.QUEUE_MAX)
        self._writer: Optional[asyncio.Task] = None
        # Diagnostics: dropped>0 means this device could not keep up; /health reports both.
        self.dropped = 0
        self.queued_total = 0

    def wants(self, profile: str | None, node: str | None = None) -> bool:
        # Global events (presence, device lifecycle, server.restarting, manifest, models)
        # carry no profile: they are operational, not chat content, and go to every link.
        if profile is None:
            return True
        if not self.subscriptions:
            return False
        if node is None:
            # Chat content MUST name its node: a profile name alone matches the same-named chat on
            # every node (the crosstalk bug). This branch used to fan out to all of them because the
            # read/handoff stores were profile-keyed — they are (node, profile) now, so a missing
            # node is a caller bug, and dropping the frame is safer than cross-node delivery.
            logger.warning("broadcast without node for profile=%r — dropped (see crosstalk)", profile)
            return False
        return (node, profile) in self.subscriptions

    def apply_subscription_frame(self, op: str, raw_profiles: Any) -> Optional[set]:
        """Parse one ``hello``/``subscribe`` frame's pair list and update ``subscriptions``.

        ``hello`` **seeds** this connection's set once; a ``subscribe`` is an **additive delta**,
        never a replacement. A partial ``subscribe`` (only the pairs a client adds) must not drop
        the pairs it does not repeat: a replaced-out pair then failed the ``wants()`` fan-out
        filter, so a card for it was stored but never delivered to the App (M-808
        ``device_approval_shade`` read ``actions=0`` for exactly this). The union is also what
        ``added = subscriptions - prev_pairs`` below assumes ("a subscribe replays only the pairs
        this frame adds"). (The App currently resends its whole pair set on a ``subscribe``
        — ``Link.kt`` ``pushSubscriptions`` — but the gateway must not depend on that.)

        Returns the parsed (node, profile) pairs, or ``None`` when the frame is malformed (a bare
        profile-name list): the caller rejects it with a fatal ``error`` frame rather than widening
        an empty subscription into a cross-node feed.
        """
        if any(not isinstance(p, dict) for p in raw_profiles):
            return None
        # Entries missing either half are dropped, not widened.
        incoming = {
            (str(p.get("node") or "").strip(), str(p.get("profile") or "").strip())
            for p in raw_profiles
        }
        incoming = {(n, p) for n, p in incoming if n and p}
        if op == "hello":
            self.subscriptions = incoming
        else:
            self.subscriptions |= incoming
        return incoming

    async def send(self, payload: Dict[str, Any]) -> bool:
        if self.closed or self.ws.closed:
            return False
        frame = json.dumps(payload, ensure_ascii=False, default=wire_default)
        async with self._lock:
            try:
                await self.ws.send_str(frame)
                return True
            except Exception:
                self.closed = True
                logger.debug("app client write failed", exc_info=True)
                return False

    # ------------------------------------------------------- fan-out (non-blocking)

    def _ensure_writer(self) -> bool:
        """Start this client's writer on first use; False when there is no running loop."""
        if self._writer is not None and not self._writer.done():
            return True
        try:
            self._writer = asyncio.create_task(self._drain(), name=f"app-drain-{self.cid}")
        except RuntimeError:
            self._writer = None
            return False
        return True

    async def _drain(self) -> None:
        """One writer per client: queue order in, socket order out. Ends with the connection."""
        while True:
            payload = await self._q.get()
            if payload is None:
                return
            if self.closed or self.ws.closed:
                return
            frame = json.dumps(payload, ensure_ascii=False, default=wire_default)
            async with self._lock:
                try:
                    await self.ws.send_str(frame)
                except Exception:
                    self.closed = True
                    logger.debug("app client write failed (cid=%s)", self.cid, exc_info=True)
                    return

    def pending(self) -> int:
        return self._q.qsize()

    def offer(self, payload: Dict[str, Any]) -> bool:
        """Queue one broadcast frame and return immediately — never awaits the socket.

        This is the whole point of the queue: the caller is the **node ingest path**, so it may
        not wait on any phone's TCP window. A full queue means this client stopped consuming
        (backgrounded device, minutes of history re-rendering), so the oldest frame is dropped
        and counted; the hole is repaired by the client's own cursor (`since_seq` on hello, or
        the catch-up poll). Returns False only when the socket is already gone.
        """
        if self.closed or self.ws.closed:
            return False
        if not self._ensure_writer():
            return False
        try:
            self._q.put_nowait(payload)
        except asyncio.QueueFull:
            self.dropped += 1
            with contextlib.suppress(asyncio.QueueEmpty):
                self._q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                self._q.put_nowait(payload)
            # Observable, not silent: "a phone misses frames" used to look like a rendering bug.
            if self.dropped == 1 or self.dropped % 100 == 0:
                logger.warning(
                    "app fanout: cid=%s client=%s dropped=%d queue=%d/%d — client not reading",
                    self.cid, (self.client_id or "-")[:8], self.dropped,
                    self._q.qsize(), self.QUEUE_MAX,
                )
        self.queued_total += 1
        return True

    def stop_writer(self) -> None:
        """The connection is going away: drop what is queued and end the writer."""
        self.closed = True
        with contextlib.suppress(asyncio.QueueEmpty):
            while True:
                self._q.get_nowait()
        task, self._writer = self._writer, None
        if task is not None and not task.done():
            task.cancel()

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
# Rows replayed per profile when an App reconnects. Small on purpose: the tail is what the user
# needs on screen immediately, and anything older is one `before_seq` page away (§8-④).
REPLAY_LIMIT = int(os.environ.get("HERMESLINK_REPLAY_LIMIT", "50"))
# POST-body limit (see the 413 in `handle_send`). NOT a WebSocket frame cap.
MAX_TEXT_LEN = 65536
# WebSocket frame cap for the device / relay / node sockets. `MAX_TEXT_LEN` (64 KB) is the *POST
# body* limit and was misused here. The build on the target (0.7.102/419, this tree's `Link.kt:1225`)
# sends its whole subscribed `(node, profile)` set in ONE `hello` frame — M-812's `chunkSubscriptions`
# is not in it. With a large chat set that frame exceeds 64 KB, aiohttp answers 1009 ("message too
# big") before the handler runs, the App never reaches `hello.ack`, and every device gate reads "not
# ready" (M-808: `device_approval_shade` actions=0; staging logcat loops on `link ended: closed 1009`).
# Newer builds chunk the set, so this cap only ever needs to fit one frame; a few MB is generous and
# stays bounded (not 0) so the public socket is not an unbounded-buffer sink.
MAX_WS_MSG = int(os.environ.get("HERMESLINK_MAX_WS_MSG", str(8 * 1024 * 1024)))

# Where relayed media lives. Outside the repo's tracked files on purpose (see .gitignore).
MEDIA_DIR = Path(os.environ.get("HERMESLINK_MEDIA_DIR", "/home/user/hermeslink/media"))
MAX_MEDIA_BYTES = int(os.environ.get("HERMESLINK_MAX_MEDIA_BYTES", str(25 * 1024 * 1024)))

# A phone on a flaky/tunneled uplink walking away mid-body is a normal event, not a gateway fault.
# `await request.read()` raises one of these when the peer is gone (measured on aiohttp 3.14.5: a
# mid-body RST surfaces as a plain `ConnectionResetError`); anything else from the same call is a
# real server bug and must keep surfacing as a 500. See `_client_upload_abort` (G-393).
_CLIENT_ABORT_ERRORS = (
    ConnectionResetError, ConnectionAbortedError, BrokenPipeError, asyncio.IncompleteReadError,
)
_MEDIA_SUFFIX = {
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif",
    "video/mp4": ".mp4", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/ogg": ".ogg",
    "application/pdf": ".pdf", "text/plain": ".txt", "application/zip": ".zip",
    # The agent sends markdown documents; without a mapping they landed as ".bin" attachments.
    "text/markdown": ".md", "text/csv": ".csv",
    # Android package: without this the upload is stored as .bin and served as octet-stream, which
    # stops browsers from handing the file to the package installer.
    "application/vnd.android.package-archive": ".apk",
    # Audio the phone can record or the agent can produce; `.bin` made it unplayable after download.
    "audio/wav": ".wav", "audio/flac": ".flac", "audio/aac": ".aac", "audio/opus": ".opus",
    # Images: browsers render all four, so the link should open instead of downloading.
    "image/svg+xml": ".svg", "image/bmp": ".bmp", "image/avif": ".avif", "image/heic": ".heic",
    # Video containers that are not `.mp4`.
    "video/quicktime": ".mov", "video/x-matroska": ".mkv", "video/webm": ".webm",
    # Office / ebook documents: all three OOXML formats are zip containers, so the declared type
    # (or the name) must win before magic sniffing turns them into `application/zip`.
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/epub+zip": ".epub",
    # Archives: `.gz` also covers `foo.tar.gz` (the last suffix is what we keep).
    "application/gzip": ".gz", "application/x-tar": ".tar", "application/x-7z-compressed": ".7z",
    # Source files travel as text; keeping the real suffix means an editor opens them normally.
    "application/javascript": ".js", "application/x-sh": ".sh", "application/json": ".json",
    "application/yaml": ".yaml",
}

_GENERIC_TYPES = {"", "application/octet-stream", "application/x-www-form-urlencoded",
                  "binary/octet-stream", "application/binary"}

# Magic bytes for the formats that actually travel through this gateway. A declared type is not
# always true: a shell upload with `--data-binary @x.png` and no Content-Type arrives as
# form-urlencoded, and storing that as ".bin" made pictures download as an opaque blob instead of
# opening (owner-reported: the link would not open).
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
)


def _upgrade_stored_type(media_id: str, resolved: str) -> None:
    """Fix a record whose file was stored as `.bin` because its uploader lied about the type.

    The hash is the identity, so correcting the type cannot create a duplicate — and without this
    the early bad uploads stay un-openable forever, since dedupe keeps handing back their id.
    """
    wanted = _MEDIA_SUFFIX.get(resolved)
    if not wanted or wanted == ".bin":
        return
    for path in MEDIA_DIR.glob(f"{media_id}.*"):
        if path.suffix == ".name":
            continue            # the download hint lives beside the file, it is not the file
        if path.suffix == wanted:
            return              # already stored correctly
        if path.suffix != ".bin":
            return              # a different real type: leave it alone
        try:
            path.rename(path.with_suffix(wanted))
            logger.info("media %s upgraded from .bin to %s (%s)", media_id, wanted, resolved)
        except OSError:
            logger.warning("media %s type upgrade failed", media_id, exc_info=True)
        return


def _media_file_exists(media_id: str) -> bool:
    """Is the stored body still on disk? The hash row alone does not prove a working link."""
    return any(p.is_file() and p.suffix != ".name" for p in MEDIA_DIR.glob(f"{media_id}.*"))


def _stored_type(media_id: str, fallback: str) -> str:
    """The type this id was actually stored as (a dedupe hit must not echo a caller's guess)."""
    for path in MEDIA_DIR.glob(f"{media_id}.*"):
        if path.suffix == ".name":
            continue
        return _MEDIA_TYPE.get(path.suffix.lower(), fallback)
    return fallback


def _sniff_type(body: bytes) -> str:
    for magic, ctype in _MAGIC:
        if body.startswith(magic):
            return ctype
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    return ""


_SUFFIX_SAFE = re.compile(r"[A-Za-z0-9]{1,8}")


def _clean_suffix(filename: str) -> str:
    """A suffix we are willing to append to a stored file, or "".

    Only the last path component is considered, and only `[A-Za-z0-9]{1,8}` survives (lowercased).
    That rejects `..`, `/`, empty names and over-long tails; callers fall back to `.bin`. Keeping
    the real suffix matters because without it every unknown type downloads as an opaque blob.
    """
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(name).suffix
    if not suffix and name.startswith(".") and name.count(".") == 1:
        suffix = name            # a dotfile (`a.env` has a suffix, `.env` does not)
    candidate = suffix.lstrip(".")
    if candidate and _SUFFIX_SAFE.fullmatch(candidate):
        return "." + candidate.lower()
    return ""


def _resolve_content_type(declared: str, filename: str, body: bytes) -> str:
    """The type the store should use: trust a specific declaration, otherwise work it out."""
    declared = (declared or "").split(";")[0].strip().lower()
    if declared not in _GENERIC_TYPES and declared in _MEDIA_SUFFIX:
        return declared
    suffix = _clean_suffix(filename)
    if suffix:
        for ctype, known in _MEDIA_SUFFIX.items():
            if known == suffix:
                return ctype
    sniffed = _sniff_type(body)
    if sniffed:
        return sniffed
    return declared or "application/octet-stream"


_MEDIA_TYPE = {v: k for k, v in _MEDIA_SUFFIX.items()}
_MEDIA_TYPE.update({".apk": "application/vnd.android.package-archive"})

_SHARE_CSS = """<style>
body{background:#111318;color:#e6e8ee;font:16px/1.55 -apple-system,system-ui,sans-serif;
  margin:0;padding:16px;max-width:760px}
.m{margin:0 0 10px;padding:10px 14px;border-radius:12px;word-break:break-word;overflow-wrap:anywhere}
.app{background:#7fd1ae26;margin-left:12%}
.node{background:#181b21;margin-right:12%}
.meta{color:#e6e8ee88;font-size:12px;margin:6px 0 16px}
p{margin:0 0 8px}p:last-child{margin-bottom:0}
h1,h2,h3,h4,h5,h6{margin:10px 0 6px;line-height:1.3}
h1{font-size:20px}h2{font-size:18px}h3{font-size:16px}h4,h5,h6{font-size:15px}
ul,ol{margin:6px 0;padding-left:22px}li{margin:2px 0}
ul.task{list-style:none;padding-left:2px}ul.task li{display:flex;gap:6px}
ul.task .cb{color:#7fd1ae;flex:none}
blockquote{margin:8px 0;padding:2px 0 2px 10px;border-left:3px solid #7fd1ae88;color:#e6e8eebb}
hr{border:0;border-top:1px solid #ffffff1f;margin:10px 0}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;
  background:#ffffff12;border-radius:4px;padding:1px 4px}
.code{background:#20242c;border-radius:8px;margin:8px 0;overflow:hidden}
.code-head{display:flex;align-items:center;justify-content:space-between;
  background:#ffffff08;padding:4px 8px;font-size:11px;color:#e6e8ee99}
.code-head .copy{background:#ffffff14;color:#e6e8eecc;border:0;border-radius:4px;
  font-size:11px;padding:2px 8px;cursor:pointer}
.code pre{margin:0;padding:8px;overflow-x:auto;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
  font-size:13px;line-height:1.45}
.code pre.short{border-bottom:1px solid #ffffff12}
.code details summary{cursor:pointer;font-size:12px;color:#7fd1ae;padding:4px 8px;
  border-top:1px solid #ffffff12;list-style:none}
.table{overflow-x:auto;margin:8px 0;background:#20242c;border-radius:8px;padding:6px 8px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:left;padding:4px 8px;vertical-align:top;border-bottom:1px solid #ffffff10}
th{font-weight:600;color:#e6e8eedd}
a{color:#7fd1ae}
img{max-width:100%;border-radius:10px;display:block;margin-top:6px}
.quote{border-left:3px solid #7fd1ae88;padding:2px 10px;margin:0 0 6px;color:#e6e8ee99;font-size:12px;line-height:1.4}
.quote .who{color:#7fd1ae;font-weight:600;margin-right:4px}
.deleted{color:#e6e8ee88;font-style:italic}
.file{display:block;margin-top:6px;font-size:13px;color:#e6e8eecc}
.file a{color:#7fd1ae;text-decoration:none}
.imgs{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.imgs img{max-width:130px;max-height:130px;margin:0;border-radius:8px}
</style>"""

_SHARE_GONE_HTML = (
    "<!doctype html><meta charset=utf-8><meta name=robots content=noindex>"
    "<title>HermesLink share</title>"
    "<body style='background:#111318;color:#e6e8ee;font:16px system-ui;padding:40px'>"
    "<h1>Link expired or not found</h1>"
    "<p>HermesLink share links last 48 hours.</p>"
)


def _bearer(request: web.Request) -> str:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


def _token_ok(candidate: str, expected: str) -> bool:
    if not candidate or not expected:
        return False
    return hmac.compare_digest(candidate, expected)


# Device credentials (v0.3 §1). Two shapes, on purpose:
#   * REST  -> ``Bearer <device_id>.<secret>``: the secret rides every request under TLS.
#   * WS    -> ``Bearer <device_id>``: the secret never leaves the device; the socket proves
#              possession with HMAC(secret, nonce|ts) inside a ±60 s window.
# A device id is exactly 14 chars ("d_" + 12); the legacy shared token is 43 and can never be
# mistaken for one.
# Where a handoff document is written. Shared with the App so either side can name the path.
# Node-LOCAL by default: the agent that writes the document may be a Mac, a laptop, anything —
# `/home/user/...` only exists on the gateway host. `~` is expanded by the agent's own shell.
# Override with HERMESLINK_HANDOFF_DIR when a fleet standardises on one location.
HANDOFF_DIR = os.environ.get("HERMESLINK_HANDOFF_DIR", "~/.hermes_space")


def _handoff_file_ready(path: str, since: float, min_bytes: int = 200) -> bool:
    """Did the agent actually write the document in this run? (fresh mtime + a non-empty body)"""
    try:
        st = os.stat(os.path.expanduser(path))
    except OSError:
        return False
    return st.st_size >= min_bytes and st.st_mtime >= since - 5


def _handoff_instruction(path: str, manual: bool = False) -> str:
    """The instruction the agent reads. Chinese on purpose: it is conversation content, not UI.

    ``manual`` = 用户在详情页主动点的「立即交接」。这时**不能**写"上下文已超过压缩阈值且
    压缩被阻塞"—— 那句话是压缩告警的口径，主动交接时它是假的（owner 2026-11-02 在截图里
    一眼看出：明明没有告警，气泡却说超阈值）。原因不同，指令开头就不同，其余步骤完全一样。
    """
    why = ("用户要求现在交接（不是压缩告警触发的）。" if manual
           else "上下文已超过压缩阈值且压缩被阻塞。")
    return (
        f"【自动交接】{why}请现在做工作交接：\n"
        f"1) 把当前工作的完整状态写到 {path}\n"
        "   （目标、已完成的改动与真实读数、未完成项、踩过的坑、关键命令、给新会话的启动话术）；\n"
        "2) 不要做别的事；\n"
        f"3) 最后一行只输出：HANDOFF_READY {path}"
    )


def handoff_model_command(spec: str) -> str:
    """交接配置值 → 重钉命令。

    裸 `<model>` → `/model <model>`；`<provider>|<model>` → `/model <model> --provider <provider>`；
    空/纯空白 → ""。

    必须显式判分隔符（#105/#87）：`str.partition("|")` 在无分隔符时返回 `(整串, "", "")`，
    provider 恒真、model 恒空，裸值会生成 `/model  --provider <model>`（空槽），被 Hermes
    当未知 provider 拒掉，新会话留在配置默认模型上。
    """
    parts = str(spec or "").split("|", 1)
    if len(parts) == 2:
        provider, model = parts[0].strip(), parts[1].strip()
        if not provider or not model:
            return ""
        return f"/model {model} --provider {provider}"
    model = parts[0].strip()
    return f"/model {model}" if model else ""


DEVICE_ID_LEN = 14
LEGACY_PREFIX = "legacy-"
AUTH_SKEW_MS = 60_000

# A read-only collector proves it is not a user's client with this header; the shared-token path
# then skips the device row (see _app_identity). It grants nothing — the token check is unchanged.
COLLECTOR_HEADER = "X-HermesLink-Collector"
COLLECTOR_DASHBOARD = "dashboard"

# 客户端事件上报的白名单与额度。kind 是枚举而不是自由字符串：一张只会长大的表如果连
# "这条是什么类型"都不受控，几个月后就没人能回答"这些行是谁写的"。
CLIENT_EVENT_KINDS = {
    "chat.load",        # 进入会话：冷/热、缓存行数、首帧毫秒、本轮重组总数/无变化数
    "render.anomaly",   # 气泡重组异常（unchanged > 0 或 total > 行数）
    "link.reconnect",   # 掉线重连（原因、时长）
    "window.insets",    # 旋转/分屏/刘海变化时的 inset 读数
    "ui.jank",          # 掉帧窗口
}
CLIENT_EVENT_MAX_BYTES = 8_192
CLIENT_EVENT_DAILY_CAP = 200


def _split_credential(candidate: str) -> tuple[str, str]:
    """``<device_id>.<secret>`` → (id, secret); anything else → ("", "")."""
    device_id, dot, secret = candidate.partition(".")
    if not dot or len(device_id) != DEVICE_ID_LEN or not device_id.startswith("d_"):
        return "", ""
    return device_id, secret


def _query_int(request: web.Request, name: str, default: int, lo: int = 0,
               hi: int = 1_000_000) -> tuple[int, "web.Response | None"]:
    """Parse an integer query parameter, or return a 400 instead of raising.

    Measured 2026-10-28: `/api/v1/messages?...&limit=abc`, `limit=-1`, `since_seq=zz` and
    `/api/v1/audit?since_seq=abc` each answered **500** — one bad parameter turned a client bug
    into "server error", indistinguishable from an auth failure and invisible in the UI.
    """
    raw = request.query.get(name)
    if raw is None or raw == "":
        return default, None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default, _json({"error": f"{name} must be an integer"}, 400)
    if value < lo or value > hi:
        return default, _json({"error": f"{name} must be between {lo} and {hi}"}, 400)
    return value, None


def _parse_when(value: Any) -> Optional[datetime]:
    """Epoch milliseconds or ISO-8601 → aware datetime; anything unparseable → None.

    A malformed date must not 500 the endpoint: the row still belongs on the panel, it just has
    no due date. The clients send epoch ms (same unit as ``client_at``) or an ISO string.
    """
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value) / 1000, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        try:
            return datetime.fromtimestamp(int(text) / 1000, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _device_id_from_bearer(candidate: str) -> str:
    if len(candidate) == DEVICE_ID_LEN and candidate.startswith("d_"):
        return candidate
    return ""


def _hmac_hex(secret: str, message: str) -> str:
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def _legacy_device_id(app_token: str) -> str:
    """Stable id for the shared-token client, derived from the token itself.

    Rotating the app token mints a new legacy row; that is correct — it is a different credential.
    """
    return LEGACY_PREFIX + hashlib.sha256(app_token.encode()).hexdigest()[:8]


# The Hermes core's compression-blocked warning (conversation_compression.py's
# CONTEXT_OVERFLOW_BLOCKED_WARNING_TEMPLATE) starts "⚠ Context is over the compression threshold
# (...)". Match BOTH phrases: a device that merely quotes the sentence (or an agent that discusses
# the bug, as happened during this very fix) must not re-raise the banner.

def _public_origin(request: web.Request, settings: Optional[Settings] = None) -> str:
    """Scheme+host a client can actually use.

    The Cloudflare tunnel terminates TLS in front of the gateway, so ``request.url`` is
    plainly ``http://127.0.0.1:8890`` — a share link built from it is unusable outside this
    host. The proxy's forwarding headers are authoritative when present.
    """
    if settings is not None and settings.public_url:
        return settings.public_url
    proto = (request.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip()
    host = (request.headers.get("X-Forwarded-Host") or "").split(",")[0].strip()
    if not proto:
        # cloudflared does not always set X-Forwarded-Proto; CF-Visitor is its documented
        # equivalent: {"scheme":"https"}
        try:
            proto = str(json.loads(request.headers.get("CF-Visitor") or "{}").get("scheme") or "")
        except Exception:
            proto = ""
    if not proto and (request.headers.get("X-Forwarded-Ssl") or "").lower() == "on":
        proto = "https"
    if host:
        return f"{proto or 'https'}://{host}"
    # no proxy in front of us (direct local call): keep the real origin
    return str(request.url.origin())


def _media_meta(media_id: str) -> Dict[str, Any]:
    """name / mime / size for one stored media id.

    Attachments carried only `{media_id, uri, sha256}`, so a client could not tell a PDF from a
    picture and rendered every attachment as an image (report §9-3). The store already knows all
    three, so the gateway hands them out with every attachment.
    """
    for path in MEDIA_DIR.glob(f"{media_id}.*"):
        if path.suffix == ".name":
            continue
        if path.parent != MEDIA_DIR or not path.is_file():
            continue
        name_file = path.with_suffix(".name")
        try:
            name = name_file.read_text().strip()
        except Exception:
            name = ""
        return {
            "name": name or f"hermeslink-{media_id}{path.suffix}",
            "mime": _MEDIA_TYPE.get(path.suffix.lower()) or "application/octet-stream",
            "size": path.stat().st_size,
        }
    return {}


def _share_quote(row: Dict[str, Any], rows: List[Dict[str, Any]], profile: str) -> str:
    """§13-① A: the quote header for a shared row, when its parent is also in the share.

    ``reply_to`` is the parent's msg_id, or ``seq:<n>`` when the agent row had no id. The header
    names WHO this answers plus a one-line excerpt, so a reply never reads as a non-sequitur;
    when the parent is outside the share the header is omitted (the App does the same).
    """
    anchor = (row.get("reply_to") or "").strip()
    if not anchor:
        return ""
    parent: Optional[Dict[str, Any]] = None
    if anchor.startswith("seq:"):
        try:
            want = int(anchor[4:])
        except ValueError:
            return ""
        parent = next((r for r in rows if r.get("seq") == want), None)
    else:
        parent = next((r for r in rows if r.get("msg_id") == anchor), None)
    if parent is None:
        return ""
    who = "你" if parent.get("direction") == "app" else html.escape(profile)
    if (parent.get("meta") or {}).get("deleted"):
        excerpt = "这条消息已删除"
    else:
        excerpt = html.escape(markdown.preview(parent.get("text") or ""))
    return f'<div class="quote"><span class="who">{who}</span>{excerpt}</div>'


def _media_id_from_url(url: str) -> str:
    """media id from `/m/<id>` (with or without a query) — "" when the url is not one of ours."""
    m = re.search(r"/m/([A-Za-z0-9_-]{1,64})(?:[?#]|$)", url or "")
    return m.group(1) if m else ""


def _attachments_html(atts: List[Dict[str, Any]]) -> str:
    """§9-3: pictures as a grid, everything else as a tappable file row."""
    images = [a for a in atts if str(a.get("mime") or "").startswith("image/")]
    files = [a for a in atts if not str(a.get("mime") or "").startswith("image/")]
    parts: List[str] = []
    if images:
        imgs = "".join(
            f"<img src='{html.escape(str(a.get('uri') or ''))}' alt='attachment'>"
            for a in images
        )
        parts.append(f"<div class='imgs'>{imgs}</div>")
    for a in files:
        uri = html.escape(str(a.get("uri") or ""))
        name = html.escape(str(a.get("name") or "attachment"))
        size = a.get("size") or a.get("bytes") or 0
        suffix = f" · {_fmt_size(size)}" if size else ""
        parts.append(
            f"<div class='file'><a href='{uri}' rel='noopener noreferrer'>{name}</a>{suffix}</div>"
        )
    return "".join(parts)


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _pair_hash(code: str) -> str:
    """Pairing codes are stored hashed: the table must not contain a usable credential."""
    return hashlib.sha256(("hermeslink-pair:" + code).encode()).hexdigest()


def _json(body: Any, status: int = 200) -> web.Response:
    return web.json_response(body, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=wire_default))


def _decision_event(row: Dict[str, Any]) -> Dict[str, Any]:
    """The decision fields a client needs to render a panel row live (G-367 client side / #363).

    The gateway announces the row it just filed by attaching this to the ask's broadcast ``meta``;
    the app folds it into the panel's shared list so the badge/row appear without waiting for the
    next REST round-trip. Only the fields the clients' decision parser reads are carried (id, title,
    status, options, link), so the announcement is the same shape as ``GET /api/v1/decisions``
    returns — one parser, two transports.
    """
    return {
        "id": row.get("id"),
        "title": row.get("title"),
        "status": row.get("status"),
        "recommendation": row.get("recommendation"),
        "options": row.get("options") or [],
        "decided_option": row.get("decided_option"),
        "session_id": row.get("session_id"),
        "message_seq": row.get("message_seq"),
        "profile": row.get("profile"),
        "created_at": row.get("created_at"),
    }


def _iso_utc(ts: Any) -> Optional[str]:
    """ISO8601 for a node's last-activity stamp, whether it is a datetime (store) or an epoch float
    (the live link's ``last_hb_wall``). ``None`` in, ``None`` out. Contract field ``last_active_at``.
    """
    if ts is None:
        return None
    if hasattr(ts, "isoformat"):
        return ts.isoformat()
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


# The card subkinds that stand for an owner DECISION (G-367 / M-496), so the gateway files a
# decision the moment it ingests such a card — no separate node frame required. An exec-approval
# (`op=approval`) always is one; of the `op=card` choosers only `choice` (an `offer_choices`
# question / a pick-one prompt) is: a `model` picker is a UI control, not a decision, and filing
# one would pollute the panel.
DECISION_CARD_SUBKINDS = frozenset({"choice"})


class Gateway:
    """Application state + handlers (aiohttp app factory)."""

    def __init__(self, settings: Settings, store: Store, hub: Optional[Hub] = None) -> None:
        # Pending /api/v1/stop requests, keyed "<node>:<profile>", resolved by the node's stop.ack.
        self._stop_waiters: Dict[str, asyncio.Future] = {}
        # Pairing-code redemption attempts, per client address: [window_start, count].
        self._pair_attempts: Dict[str, list] = {}
        self.settings = settings
        self.store = store
        self.hub = hub or Hub()
        # Resumable upload sessions (A-377). Framework-free and on disk next to the media it
        # becomes, so a gateway restart mid-upload does not throw away the bytes already sent.
        self.uploads = resume.UploadSessions(
            resume.default_upload_dir(MEDIA_DIR), max_bytes=self.settings.max_body_bytes,
        )
        self.app_clients: set[AppClient] = set()
        # "<device_id>|<client_id>" -> epoch times of recent supersedes, for the flap guard below.
        self._supersede_times: Dict[str, list[float]] = {}
        # Resolutions that arrive before their card row is stored (report F6). The plugin can
        # report `approval.resolved` a beat ahead of the `approval` frame; dropping it left every
        # device showing an unanswered card until someone tapped it again.
        self._pending_resolutions: Dict[str, Dict[str, Any]] = {}
        # node_id -> {"providers": [...], "at": epoch}. Each Hermes reports its own catalogue; a
        # swarm has several and they differ. In memory on purpose: it is cheap to rebuild on the
        # next hello and never has to survive a restart.
        self.node_models: Dict[str, Dict[str, Any]] = {}
        # device -> 直连（IPv6）VNC 入口，由提供中继的节点自己上报（见 vnc_direct.py）。
        # 内存里放：地址是易变事实（手机重新拨号即变），写库只会留一堆过期行；
        # 网关重启后节点下一次心跳（≤300s）就把它带回来，期间客户端走网关那条链路。
        self.vnc_direct: Dict[str, Dict[str, Any]] = {}
        # Handoff executor state, keyed (node_id, profile). The SEQUENCE runs here, not in the app:
        # a tap is the authorisation, and a phone killed mid-way used to leave the claim running
        # with nobody driving it (owner, 2026-10-28). Lost on restart on purpose — the claim lease
        # then expires and any device can take over.
        self._handoff_ready: Dict[Any, asyncio.Event] = {}
        self._handoff_ready_text: Dict[Any, str] = {}
        # 交接提示的节流：压缩"失败"偶发一次不值得打扰，连续两次才弹；"上下文超阈值且压缩被禁止"
        # 立刻弹（见 handoff_signal.py，判据有用真实日志文案钉住的单测）。
        self._handoff_signals = SignalGate()
        self._handoff_tasks: Dict[Any, asyncio.Task] = {}
        # Node-presence watchdog: marks links that stopped heartbeating as offline (a half-open
        # TCP never fires a close event, so nothing else can). Started in _on_startup.
        self._presence_task: Optional[asyncio.Task] = None
        # Client aborts mid-upload, by classified reason (A-391 #3 / G-393): a socket that dies
        # during a chunk read is an interrupted upload, not a server fault. Counting it here keeps
        # it out of the ERROR log (measured: 3039 times in six hours) and out of the 5xx signal a
        # real failure needs to stand out against. Surfaced in /api/v1/diagnostics.
        self.upload_aborts: Dict[str, int] = {}
        # 出站统一格式化（M-440 / #362）的 24h 读数：规范化 N · 未通过 M。所有 node → app 文本
        # 都在出站这一处过同一个 normalizer（见 _normalize_outbound_text），本对象只记账。
        self.message_format_stats = message_format.NormalizeStats()
        # 收藏夹会话（M-441）读数：ingested = 落库并广播的收藏条数；node_deliveries = 曾经把它
        # 投给节点的次数，**按构造恒为 0**（见 handle_app_send 的收藏分支）。放进 /api/v1/diagnostics，
        # 让"不转发给节点 / 不触发 LLM"是可读的服务端读数，而不是一句承诺。
        self.favorites_stats: Dict[str, int] = {"ingested": 0, "node_deliveries": 0}
        # App→节点派发失败的归因计数（M-463）：按 reason（offline/superseded/write_failed）分开。
        # 以前这条路径失败是静默的（只体现在客户端的"连接反复中断（5 次）"），这里让"链被顶替"
        # 与服务端写故障、节点离线在读数上可分辨。
        self.dispatch_failures: Dict[str, int] = {}
        # ensure_favorites 只做一次（每次 contacts 都写一次是白费的 DB 写）。
        self._favorites_ready = False

    # ------------------------------------------------------------- favorites (M-441)

    def _is_favorites(self, node_id: str) -> bool:
        """Is this the reserved, node-less favorites conversation?"""
        return bool(node_id) and node_id == self.settings.favorites_node

    async def _ensure_favorites(self) -> None:
        """Make sure the synthetic favorites (node, profile) exists; idempotent, once per process."""
        if self._favorites_ready:
            return
        await self.store.ensure_favorites(
            self.settings.favorites_node,
            self.settings.favorites_profile,
            self.settings.favorites_title,
        )
        self._favorites_ready = True

    def _normalize_outbound_text(self, frame: Dict[str, Any]) -> message_format.NormResult:
        """网关出站唯一格式化入口：一条 node 帧的 text → 规范化结果（并计入 24h 读数）。

        只读 `frame["text"]`；不碰 meta/attachments/任何既有字段。调用方用 `.text` 落库并下发，
        用 `.compliant` 决定是否回帧告知节点（"不通过也要可见"，见 op=message）。
        """
        result = message_format.normalize(frame.get("text"))
        self.message_format_stats.note(result)
        return result

    async def broadcast(
        self, payload: Dict[str, Any], profile: Optional[str] = None,
        node: Optional[str] = None, exclude_client: str = "",
    ) -> int:
        """Push one event to every interested App link. Best-effort: a dead socket is dropped.

        Never awaits a client write: each link takes the frame into its own bounded queue
        (``AppClient.offer``), so one stalled phone cannot slow the node ingest path that
        called us. The count returned is "links that accepted the frame", not "bytes landed".

        ``profile`` + ``node`` are the fan-out key: chat content must pass both (a profile
        name alone matches the same-named chat on EVERY node — the crosstalk bug).
        ``profile=None`` marks an operational event every link receives.

        *exclude_client* skips the device that caused the event (its own echo).
        """
        if not self.app_clients:
            return 0
        sent = 0
        for client in list(self.app_clients):
            if exclude_client and client.client_id and client.client_id == exclude_client:
                continue
            if not client.wants(profile, node):
                continue
            if client.offer(payload):
                sent += 1
            else:
                self.app_clients.discard(client)
        return sent

    # ------------------------------------------------------------- identity

    @staticmethod
    def _verify_device_auth(frame: Dict[str, Any], challenge: Dict[str, Any],
                            row: Optional[Dict[str, Any]]) -> bool:
        """HMAC(secret, nonce|ts) with a ±60 s window.

        The nonce is signed along with the timestamp so a proof captured on one connection cannot
        be lifted onto another; the window is what keeps a replay from working an hour later.
        """
        if not row or not row.get("secret"):
            return False
        nonce = str(frame.get("nonce") or "")
        mac = str(frame.get("mac") or "")
        try:
            ts = int(frame.get("ts") or 0)
        except (TypeError, ValueError):
            return False
        if not mac or nonce != challenge.get("nonce"):
            return False
        if abs(int(time.time() * 1000) - ts) > AUTH_SKEW_MS:
            return False
        return hmac.compare_digest(mac, _hmac_hex(row["secret"], f"{nonce}|{ts}"))

    @staticmethod
    async def _close_unauthenticated(ws: Any, client: AppClient, seconds: float) -> None:
        """No credential proof within the window → the socket is not a client, it is a stranger."""
        await asyncio.sleep(seconds)
        if not client.device_id:
            logger.warning("app link: no auth proof within %.0fs, closing", seconds)
            with contextlib.suppress(Exception):
                await ws.close(code=4408, message=b"auth timeout")

    async def _app_identity(self, request: web.Request) -> Optional[Dict[str, Any]]:
        """Who is calling: a paired device, or the legacy shared token.

        Identity comes from the credential and nothing else — a body field or a frame field that
        claims to be some device is display data, never a reason to trust it. The legacy path stays
        open for 0.2.x installs and lands in the same table as a `kind='legacy'` row, so those
        clients are visible in the device list and can be retired on a date instead of by surprise.
        """
        candidate = _bearer(request)
        if not candidate:
            return None
        device_id, secret = _split_credential(candidate)
        if device_id:
            row = await self.store.device_by_id(device_id)
            if (row is None or row.get("kind") != "device" or row.get("revoked_at")
                    or not row.get("secret")):
                return None
            if not hmac.compare_digest(secret, row["secret"]):
                return None
            # Off the request path and off the row lock: this is bookkeeping, and a reader should
            # not queue behind it (measured: it was the read throughput ceiling).
            asyncio.create_task(self.store.touch_device(device_id, peer=request.remote or ""))
            return {"device_id": device_id, "kind": "device"}
        if _token_ok(candidate, self.settings.app_token):
            legacy_id = _legacy_device_id(candidate)
            # A read-only collector (the project dashboard) authenticates with the same shared
            # token but is not a client the owner can see or sign out. Recording it minted a
            # phantom `legacy` device row that never went away, could not be revoked by design,
            # and carried a stale phone name from whatever 0.2.x install wrote it last
            # (owner, 2026-10-27: 「清掉那个使用共享令牌的旧客户端」).
            if request.headers.get(COLLECTOR_HEADER) != COLLECTOR_DASHBOARD:
                await self.store.touch_legacy_device(legacy_id, request.remote or "")
            return {"device_id": legacy_id, "kind": "legacy"}
        return None

    async def handle_pending_dismiss(self, request: web.Request) -> web.Response:
        """Drop one pending card from the queue (a user decision, not a timeout).

        The client sends the row's seq; identity decides nothing about which rows exist, so a
        device can only dismiss what it can already see. Every other device is told, so the badge
        and the chat bubble stop offering it too.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
            seq = int(body.get("seq") or 0)
        except Exception:
            return _json({"error": "seq required"}, 400)
        if seq <= 0:
            return _json({"error": "seq required"}, 400)
        row = await self.store.dismiss_pending(seq)
        if row is None:
            return _json({"error": "not pending"}, 404)
        await self.broadcast({
            "op": "message", "profile": row["profile"], "seq": row["seq"],
            "direction": "node", "text": row["text"], "kind": row["kind"],
            "meta": row["meta"], "node": row["node_id"],
            "at": row["created_at"].isoformat() if row.get("created_at") else None,
            "msg_id": row.get("msg_id"),
        }, profile=row["profile"], node=row["node_id"])
        return _json({"ok": True, "seq": seq})

    async def handle_client_report(self, request: web.Request) -> web.Response:
        """Store a client-side event ("what the phone actually experienced").

        The owner's question that produced this endpoint: a chat window reloads/repaints and there
        is no server-side trace of it. The client already measures it (BubbleRenderProbe, the
        cold-start trace), so it reports the numbers instead of the owner describing symptoms.

        Contract, deliberately forgiving on purpose: a diagnostics report must never break the
        thing it measures. Every failure except a missing identity answers 200 with a reason —
        401 is the only error a client can act on (re-pair), and anything stricter turns a
        telemetry bug into a user-visible failure.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"ok": True, "dropped": "bad-json"})
        if not isinstance(body, dict):
            return _json({"ok": True, "dropped": "bad-body"})
        kind = str(body.get("kind") or "").strip()
        if kind not in CLIENT_EVENT_KINDS:
            return _json({"ok": True, "dropped": "kind"})
        payload = body.get("payload") or {}
        try:
            raw = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError):
            return _json({"ok": True, "dropped": "payload"})
        if len(raw.encode("utf-8")) > CLIENT_EVENT_MAX_BYTES:
            return _json({"ok": True, "dropped": "too-big"})

        device_id = identity["device_id"]
        node = str(body.get("node") or "")[:64]
        profile = str(body.get("profile") or "")[:64]
        # One event per (device, kind, chat) per 10 minutes: a reload storm must not become a
        # database storm, and the first one is the interesting one.
        if await self.store.client_events_count(device_id, kind, node, profile, seconds=600) >= 1:
            return _json({"ok": True, "deduped": True})
        if await self.store.client_events_count(device_id, seconds=86_400) >= CLIENT_EVENT_DAILY_CAP:
            return _json({"ok": True, "dropped": "daily-cap"})
        try:
            await self.store.add_client_event(
                device_id, kind, node, profile,
                str(body.get("app_version") or "")[:32], int(body.get("app_build") or 0), payload,
            )
        except Exception:  # noqa: BLE001 - telemetry must not 500 at the caller
            logger.warning("client report failed", exc_info=True)
            return _json({"ok": True, "dropped": "store"})
        return _json({"ok": True, "stored": True})

    async def handle_endpoints(self, request: web.Request) -> web.Response:
        """Where this gateway can be reached without the tunnel, for a device that already paired.

        `direct[]` and `cert_pin` used to exist only in the pairing response, i.e. they were frozen
        into every credential at the moment it was minted. Move the gateway's LAN address, add a
        tailnet route, or change the certificate, and every already-paired device keeps probing an
        address that is gone — the phone was still holding a LAN IP from its original pairing while
        the Macs used the tailnet one, which reads like "two different configurations" (owner,
        2026-10-26). Same values as the pairing response, so there is one source for both.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        # Per-platform: the Mac runs inside a .app and cannot use the IP endpoints (see
        # settings.direct_macos), while the phone must keep the IP list it has always had.
        platform = (request.query.get("platform") or "").strip().lower()
        direct = self.settings.direct_urls
        if platform == "macos" and self.settings.direct_macos:
            direct = self.settings.direct_macos
        return _json({
            "platform": platform or "android",
            "direct": direct,
            "cert_pin": self.settings.cert_pin,
            "cert_pins": list(self.settings.cert_pins) or ([self.settings.cert_pin] if self.settings.cert_pin else []),
        })

    async def handle_devices(self, request: web.Request) -> web.Response:
        """The list behind Settings → 设备. Counts only devices that could still connect.

        `count` is the number of devices with activity inside 30 days; a row that has not been seen
        for longer stays listed (that is what "signed in from" pages do) but does not inflate the
        headline number.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        rows = await self.store.list_devices()
        now = datetime.now(timezone.utc)
        items = []
        for row in rows:
            # A `legacy` row is the shared token's footprint, not a client: it is minted by ANY
            # request that uses that token — an old build, a dashboard poll, one curl. It cannot
            # be revoked (that would break every shared-token client at once) and it carries a
            # stale device name, so Settings showed a row the owner could neither use nor delete
            # (owner, 2026-10-27). The row stays in the table for operator queries; it is not a
            # device, so it is not listed as one.
            if row["kind"] != "device":
                continue
            last_seen = row.get("last_seen")
            active = bool(last_seen and (now - last_seen).days < 30)
            items.append({
                "device_id": row["device_id"],
                "kind": row["kind"],
                "platform": row.get("platform") or "",
                "model": row.get("model") or "",
                "name": row.get("device_name") or "",
                "os_version": row.get("os_version") or "",
                "app_version": row.get("app_version") or "",
                "app_build": row.get("app_build") or 0,
                "first_seen": last_seen.isoformat() if last_seen else None,
                "last_seen": last_seen.isoformat() if last_seen else None,
                "first_seen_at": row["first_seen"].isoformat() if row.get("first_seen") else None,
                "active": active,
                "current": row["device_id"] == identity["device_id"],
                "revocable": row["kind"] == "device" and row["device_id"] != identity["device_id"],
            })
        # The headline counts real devices only. The `legacy` row is the shared token's placeholder:
        # listed so the operator can see old builds exist, but counting it would make an upgraded
        # phone occupy two slots ("已连接 2 台" on a phone that is one).
        return _json({
            "count": sum(1 for i in items if i["active"] and i["kind"] == "device"),
            "devices": items,
        })

    async def handle_device_revoke(self, request: web.Request) -> web.Response:
        """Sign one device out.

        The current device cannot revoke itself (that would leave the app holding a dead credential
        with no way to explain it), and a legacy row cannot be revoked at all: it is the shared
        token every 0.2.x install uses, so "revoke" there means "break them all", which is a
        decision, not a tap.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return _json({"error": "bad json"}, 400)
        target = str(body.get("device_id") or "").strip()
        if not target:
            return _json({"error": "device_id is required"}, 400)
        if target == identity["device_id"]:
            return _json({"error": "cannot revoke the current device"}, 400)
        row = await self.store.device_by_id(target)
        if row is None or row.get("revoked_at"):
            return _json({"error": "no such device"}, 404)
        if row["kind"] != "device":
            return _json({"error": "legacy clients share one token; revoking one breaks all"}, 400)
        await self.store.revoke_device(target)
        # Every other device hears about it, and the revoked one is cut off immediately rather than
        # at its next request: a live socket would otherwise keep receiving messages after the tap.
        await self.broadcast({"op": "device.revoked", "device_id": target})
        for client in list(self.app_clients):
            if client.device_id == target:
                with contextlib.suppress(Exception):
                    await client.send({"op": "device.revoked", "device_id": target})
                with contextlib.suppress(Exception):
                    await client.ws.close(code=4403, message=b"device revoked")
        logger.info("device revoked: %s (by %s)", target, identity["device_id"])
        return _json({"ok": True, "device_id": target})

    # ------------------------------------------------------------- app factory

    def build(self) -> web.Application:
        # aiohttp caps request bodies at 1MB by default, which silently made the media endpoint
        # refuse anything useful (413 "Maximum request body size ... exceeded", not our own error).
        app = web.Application(client_max_size=max(self.settings.max_body_bytes, 1024 * 1024))
        app["gateway"] = self
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/healthz", self.handle_health)
        app.router.add_get("/node", self.handle_node_ws)
        app.router.add_get("/app", self.handle_app_ws)
        app.router.add_post("/api/v1/send", self.handle_app_send)
        app.router.add_get("/api/v1/messages", self.handle_history)
        app.router.add_get("/api/v1/messages/search", self.handle_search)
        app.router.add_post("/api/v1/messages/meta-check", self.handle_meta_check)
        app.router.add_post("/api/v1/messages/delete", self.handle_message_delete)
        app.router.add_get("/api/v1/models", self.handle_models)
        app.router.add_get("/api/v1/chats/{node}/{profile}", self.handle_chat_detail)
        app.router.add_get(
            "/api/v1/chats/{node}/{profile}/attachments", self.handle_chat_attachments,
        )
        app.router.add_get("/api/v1/handoff-config", self.handle_handoff_get)
        app.router.add_post("/api/v1/handoff-config", self.handle_handoff_put)
        app.router.add_post("/api/v1/handoff/start", self.handle_handoff_start)
        app.router.add_post("/api/v1/handoff/resolve", self.handle_handoff_resolve)
        app.router.add_get("/api/v1/nodes", self.handle_nodes)
        app.router.add_get("/api/v1/nodes/credentials", self.handle_node_credentials)
        app.router.add_post("/api/v1/nodes/credential", self.handle_node_credential_issue)
        app.router.add_post("/api/v1/nodes/credential/revoke", self.handle_node_credential_revoke)
        app.router.add_get("/api/v1/node/messages/lookup", self.handle_node_message_lookup)
        app.router.add_get("/api/v1/manifest", self.handle_manifest)
        app.router.add_get("/api/v1/decisions", self.handle_decisions_list)
        app.router.add_post("/api/v1/decisions", self.handle_decision_create)
        app.router.add_post("/api/v1/decisions/{decision_id}/decide", self.handle_decision_decide)
        app.router.add_post("/api/v1/decisions/{decision_id}/defer", self.handle_decision_defer)
        app.router.add_get("/api/v1/contacts", self.handle_contacts)
        app.router.add_get("/api/v1/pending", self.handle_pending)
        app.router.add_post("/api/v1/pairing", self.handle_pairing_create)
        app.router.add_post("/api/v1/pairing/redeem", self.handle_pairing_redeem)
        app.router.add_get("/api/v1/devices", self.handle_devices)
        app.router.add_get("/api/v1/endpoints", self.handle_endpoints)
        app.router.add_post("/api/v1/devices/revoke", self.handle_device_revoke)
        # The v0.2 project board lives on the same hostname under /status (see tools/dashboard).
        # Proxied here rather than opening a second public port: one entry point, one TLS setup,
        # and the board's own bind address stays off the public interface.
        app.router.add_get("/status", self.handle_status_root)
        app.router.add_route("*", "/status/{tail:.*}", self.handle_status_proxy)
        app.router.add_get("/api/v1/audit", self.handle_audit)
        app.router.add_post("/api/v1/shares", self.handle_create_share)
        app.router.add_post("/api/v1/media", self.handle_media_upload)
        app.router.add_post("/api/v1/media/check", self.handle_media_check)
        # Resumable chunked upload (A-377): begin -> query offset -> PUT chunks -> done.
        app.router.add_post("/api/v1/media/session", self.handle_media_session_begin)
        app.router.add_get("/api/v1/media/session/{upload_id}", self.handle_media_session_status)
        app.router.add_put("/api/v1/media/session/{upload_id}", self.handle_media_session_append)
        app.router.add_get("/m/{media_id}", self.handle_media_download)
        app.router.add_get("/miniapp/selftest", self.handle_miniapp_selftest)
        app.router.add_get("/miniapp/{slug}/", self.handle_miniapp_page)
        app.router.add_get("/miniapp/{slug}/index.html", self.handle_miniapp_page)
        # 小程序登记代理（G-417）：节点在网关上已有身份，用它把登记/注销/列出现状三类动作代理到
        # 本机登记服务（默认 127.0.0.1:8892，只绑本机）。登记服务的令牌由网关从文件读并随请求带上
        # （节点侧永不接触）；只放行这三条固定路径，不透传任意路径。实现见 handle_miniapp_*。
        app.router.add_post("/api/v1/miniapp/register", self.handle_miniapp_register)
        app.router.add_post("/api/v1/miniapp/unregister", self.handle_miniapp_unregister)
        app.router.add_post("/api/v1/miniapp/list", self.handle_miniapp_list)
        # VNC（远程桌面）：noVNC 静态页 + WS 桥。入口是 /vnc/?k=<key>，k 换成 cookie 供
        # 页面里那几十个 ES 模块与 WS 继续用；未配置 key 时只认设备身份，绝不裸奔。
        app.router.add_get("/vnc/", self.handle_vnc_index)
        app.router.add_get("/vnc/ws", self.handle_vnc_ws)
        app.router.add_post("/vnc/probe", self.handle_vnc_probe)
        app.router.add_get("/api/v1/vnc/url", self.handle_vnc_url)
        app.router.add_post("/api/v1/vnc/announce", self.handle_vnc_announce)
        app.router.add_get("/vnc/{tail:.+}", self.handle_vnc_asset)

        app.router.add_get("/api/v1/media/url", self.handle_media_url)
        app.router.add_get("/relay", self.handle_relay_ws)
        app.router.add_get("/api/v1/relay/targets", self.handle_relay_targets)
        app.router.add_get("/api/v1/app-version", self.handle_app_version)
        app.router.add_get("/api/v1/diagnostics", self.handle_diagnostics)
        # 客户端自采事件（渲染/加载），只写不读；读走 SQL，见 store.add_client_event。
        app.router.add_post("/api/v1/diagnostics/report", self.handle_client_report)
        app.router.add_post("/api/v1/pending/dismiss", self.handle_pending_dismiss)
        app.router.add_post("/api/v1/read", self.handle_report_read)
        app.router.add_post("/api/v1/messages/delivered", self.handle_report_delivered)
        app.router.add_delete("/api/v1/conversation", self.handle_delete_conversation)
        app.router.add_post("/api/v1/approval", self.handle_approval_resolve)
        app.router.add_post("/api/v1/card", self.handle_card_resolve)
        app.router.add_post("/api/v1/stop", self.handle_stop_turn)
        app.router.add_get("/s/{share_id}", self.handle_share_page)
        app.on_startup.append(self._on_startup)
        app.on_shutdown.append(self._on_shutdown)
        app.on_cleanup.append(self._on_cleanup)
        return app

    async def _on_startup(self, app: web.Application) -> None:
        await self.store.connect()
        # 收藏夹会话的行要在服务列表里可见，即使还没人丢过东西（M-441 要求①）。一次性建好，
        # 之后 handle_app_send / handle_contacts 用缓存布尔短路，不重复写库。
        try:
            await self._ensure_favorites()
        except Exception:  # noqa: BLE001 - a missing favorites row must not keep the gateway down
            logger.exception("favorites session bootstrap failed; will retry lazily")
        self._presence_task = asyncio.create_task(
            self._presence_loop(), name="node-presence-watchdog")
        logger.info("gateway ready: %s", self.settings.describe())

    async def _on_shutdown(self, app: web.Application) -> None:
        # Stop the presence watchdog first: it broadcasts/writes, and the rest of shutdown is
        # tearing those surfaces down.
        if self._presence_task is not None:
            self._presence_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._presence_task
            self._presence_task = None
        # Warn app links before the sockets close: the seconds of "offline" that follow are
        # expected and self-healing, and the app says 「网关重启中」 instead of 「已断开」(N10).
        # on_shutdown runs BEFORE aiohttp closes websockets; on_cleanup would be too late.
        try:
            sent = await self.broadcast({"op": "server.restarting", "at": time.time()})
            if sent:
                await asyncio.sleep(0.4)  # let the frames flush before the sockets die
                logger.info("restart notice sent to %d app link(s)", sent)
        except Exception:
            logger.exception("restart notice failed")
        # Close every long-lived socket ourselves: leaving it to aiohttp's connection reaper
        # held the last shutdown for the full systemd timeout (measured: SIGKILL after 89s,
        # and a restart that slow outlives the app's restart-notice window).
        for client in list(self.app_clients):
            # The restart notice sits in the fan-out queue now, not on the wire: give the writer a
            # bounded moment to flush it before the socket goes away (otherwise the app never
            # learns the disconnect was a restart).
            deadline = time.monotonic() + 0.5
            while client.pending() and not client.closed and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            client.stop_writer()
            with contextlib.suppress(Exception):
                await client.ws.close()
        for node_id in self.hub.all_ids():
            link = self.hub.get(node_id)
            if link is not None:
                link.closed = True
                with contextlib.suppress(Exception):
                    await link.ws.close()

    async def _on_cleanup(self, app: web.Application) -> None:
        for node_id in self.hub.all_ids():
            link = self.hub.get(node_id)
            if link is not None:
                link.closed = True
                try:
                    await link.ws.close()
                except Exception:
                    pass
        await self.store.close()

    # ------------------------------------------------------------- node presence
    # Why this exists: a node's TCP can go black with no FIN (phone lost signal / rebooted) —
    # the socket stays open here, no close event fires, and the node read as online for over 20
    # minutes while the App drew a green light (owner, 2026-11-14). WS-level heartbeats are off
    # (control-frame pings get no pong through the Cloudflare tunnel), so the plugin sends an
    # application-level op=ping and this watchdog turns last-frame age into the three states
    # online → stale → offline. The 90–300s stale band is the broadcast hysteresis: a link stays
    # stale (and its socket stays open) until 300s, so a beat near the 90s deadline cannot flap
    # every App. Thresholds, the adaptive interval it advertises, and the per-sweep transitions
    # live in hub.py; each changed link emits exactly one presence event (事件化).

    async def _presence_loop(self) -> None:
        interval = max(1.0, min(self.hub.ttl / 3.0, 30.0))
        while True:
            await asyncio.sleep(interval)
            try:
                await self._presence_sweep()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a sweep failure must not kill the watchdog
                logger.exception("presence watchdog sweep failed")

    async def _presence_sweep(self) -> List[str]:
        """Advance every link's presence state and broadcast the transitions (G-363).

        The broadcast is the point: ``handle_node_ws``'s finally block only runs when the socket
        actually errors, which a half-open TCP never does, so without this the app is never told.
        Each transition carries its three-state value (``state``: online/stale/offline) alongside
        the legacy boolean ``online`` (``online == (state == "online")``). A link in the 90–300s
        band only turns ``stale`` — its socket is KEPT, and an unchanged state is never
        re-broadcast; only past ``hub.stale_s`` does it turn ``offline`` and get force-closed.
        """
        events = self.hub.sweep()
        offline: List[str] = []
        for event in events:
            node_id = event["node"]
            if event["state"] == "offline":
                offline.append(node_id)
                link = self.hub.get(node_id)
                logger.warning(
                    "node %s: no frame for >%.0fs — offline (half-open link)",
                    node_id, self.hub.stale_s)
                if link is not None:
                    await self.hub.unregister(link)
                    link.closed = True
                    with contextlib.suppress(Exception):
                        link.ws.force_close()
            await self.broadcast({
                "op": "presence", "node": node_id,
                "state": event["state"], "online": event["online"],
                "last_seen": event["last_seen"],
            })
        return offline

    # ------------------------------------------------------------- read-only

    async def handle_index(self, request: web.Request) -> web.Response:
        """Plain status page: the tunnel probe (and a human) lands here."""
        try:
            stats = await self.store.stats()
            db_ok = True
        except Exception:
            stats, db_ok = {}, False
        body = (
            "<!doctype html><meta charset=utf-8><title>HermesLink gateway</title>"
            "<h1>HermesLink gateway</h1>"
            f"<p>db: {'up' if db_ok else 'down'} · nodes online: {len(self.hub.online())} · "
            f"messages: {stats.get('messages', '?')} · max_seq: {stats.get('max_seq', '?')}</p>"
            "<p>protocol v1 · /node (WS) · /api/v1/send · /healthz</p>"
        )
        return web.Response(text=body, content_type="text/html")

    async def handle_health(self, request: web.Request) -> web.Response:
        """Liveness only — three fields, no inventory.

        This endpoint is reachable without a token from the public internet (it is the thing a
        tunnel probe and an uptime check hit). It used to answer with the node list, every
        connected client's id prefix and version, and the profile names each one subscribes to:
        an anonymous map of the whole deployment (measured 2026-10-28). The inventory moved to
        /api/v1/diagnostics, which requires an app identity.
        """
        db_ok = await self.store.healthy()
        return _json(
            {"ok": db_ok, "protocol": PROTOCOL_VERSION, "db": "up" if db_ok else "down"},
            status=200 if db_ok else 503,
        )

    async def handle_diagnostics(self, request: web.Request) -> web.Response:
        """The operational inventory: nodes online, connected builds, per-device profile lists.

        Answers "did the update install?" and "which profiles is this phone subscribed to?"
        without needing a screenshot from the device — behind the same identity check as every
        other /api/v1 route.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        stats: Dict[str, Any] = {}
        try:
            stats = await self.store.stats()
        except Exception:  # noqa: BLE001 - diagnostics must answer even with the DB half down
            stats = {}
        return _json(
            {
                "ok": True,
                "protocol": PROTOCOL_VERSION,
                "nodes_online": self.hub.online(),
                "app_clients": len(self.app_clients),
                # Interrupted uploads by reason (G-393): a rising count here is a flaky uplink,
                # not a 5xx — the ERROR log no longer carries them.
                "upload_aborts": dict(self.upload_aborts),
                # In-flight resumable uploads (M-464): "开始/已传字节" while it is still running,
                # so a stalled attachment is visible as a session stuck at an offset, not a blank.
                "uploads_in_flight": self.uploads.progress(),
                # 出站统一格式化（M-440 / #362）24h 读数：规范化 N · 未通过 M。gov 汇报据此增一行
                # 「消息格式化（24h）：规范化 N · 未通过 M」。
                "message_format": self.message_format_stats.snapshot(24),
                # 收藏夹（M-441）读数：ingested 随每次收藏递增；node_deliveries 按构造恒为 0，
                # 它是"不转发给节点"的可读证据（若有人把收藏分支接回 deliver，这里会先动）。
                "favorites": dict(self.favorites_stats),
                # App→节点派发失败按原因分开（M-463）：superseded = 链被新链顶替（我们自己的重连）；
                # offline = 节点不在线（正常排队）；write_failed = 服务端写故障。三者混在一个
                # "发不出去"里时不可诊断，这里把它们拆开。
                "dispatch_failures": dict(self.dispatch_failures),
                # 节点链抖动（M-463 §4）：近 60 分钟每节点被新链顶替的次数 —— "哪个节点开始抖"
                # 在 owner 撞上之前就能读出来。
                "node_churn_60m": self.hub.churn_counts(3600.0),
                "clients": sorted(
                    (
                        {
                            "id": (c.client_id or "-")[:8],
                            # 哪个设备：没有它，门禁只能验证"某台 App 订阅了"，
                            # 而 owner 的手机常在线 —— 探针会以为被测那台也已经订阅上（实测踩过）。
                            "device": c.device_id or None,
                            "version": c.app_version or None,
                            "build": c.app_build or None,
                            "profiles": [f"{n}/{p}" for n, p in sorted(c.subscriptions)],
                            # Fan-out health: a device that cannot keep up shows up here instead
                            # of as "messages arrive late/never" on the phone.
                            "dropped": c.dropped,
                            "queue": c.pending(),
                        }
                        for c in self.app_clients
                    ),
                    key=lambda d: str(d["id"]),
                ),
                "stats": stats,
            }
        )

    async def handle_nodes(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        # 收藏夹的合成 node 不是一台机器：它是会话的载体，没有版本、没有在线状态，不该出现在
        # 「节点」清单里（它会被 /api/v1/contacts 当会话暴露，那才是它该出现的地方）。
        nodes = [n for n in await self.store.list_nodes()
                 if n["node_id"] != self.settings.favorites_node]
        # One source, three states (G-363): ``node_state`` is online/stale/offline, and the legacy
        # ``online`` boolean is exactly ``node_state == "online"`` so an App that only knows
        # green/grey keeps its old meaning (green iff fresh). ``last_active_at`` is the last frame
        # of any kind. Judging on the live set alone is what let a half-open node stay "online".
        states = self.hub.states()
        for node in nodes:
            link = self.hub.get(node["node_id"])
            state = states.get(node["node_id"], "offline")
            node["node_state"] = state
            node["online"] = state == "online"
            node["last_active_at"] = _iso_utc(
                link.last_hb_wall if link is not None else node.get("last_seen"))
        return _json({"nodes": nodes})

    async def handle_manifest(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        # Every app leaves here on the client's pinned direct leg (M-433). A node may declare the
        # public tunnel URL by mistake (`stockscan` = https://ss.example.com); the App's WebView
        # only trusts the *.d leaf, so an uncanonicalised entry is a blank page — and the field
        # judge then probes a foreign leaf that must never enter the trust set. Canonicalise once,
        # here, and keep the declared tunnel URL as public_url for the system browser.
        apps = []
        for row in await self.store.list_manifest():
            app, changed = miniapp_urls.canonical_app(row)
            if changed:
                logger.warning(
                    "miniapp %s/%s declared on the tunnel leg (%s) — serving direct leg %s",
                    row.get("node_id"), row.get("slug"), row.get("url"), app.get("url"),
                )
            apps.append(app)
        return _json({
            "apps": apps,
            # 交付事实，不是偏好：客户端据此把诊断发给这一个节点，而不是"上次打开的会话"。
            "maintenance_node": self.settings.maintenance_node,
            # 收藏夹会话（M-441）的坐标：两端不硬编码，按这个声明订阅 {node, profile} 并显示 title。
            # 它也在 /api/v1/contacts 里（带 favorites=true），这里只是给 UI 一个明确的一等入口。
            "favorites": {
                "node": self.settings.favorites_node,
                "profile": self.settings.favorites_profile,
                "title": self.settings.favorites_title,
            },
        })

    async def handle_decisions_list(self, request: web.Request) -> web.Response:
        """Open/decided/deferred decisions, newest first. `profile` and `status` are filters.

        A decision the node filed for a card it posted (M-438) is hidden while that card is still
        pending: both clients already merge the live card into the panel, so returning the row too
        would list one decision twice. The row reappears once the card is answered (the gateway then
        flips it to `decided`). Merge rule and trigger conditions: gw/hermeslink_gateway/decision_merge.py
        and plugin/hermeslink/choices.py (`decision_frame`).
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        profile = (request.query.get("profile") or "").strip() or None
        status = (request.query.get("status") or "").strip() or None
        rows = await self.store.list_decisions(profile, status)
        seqs = [r.get("message_seq") for r in rows if r.get("message_seq") is not None]
        hidden = await self.store.pending_card_message_seqs(seqs) if seqs else set()
        return _json({"decisions": decision_merge.panel_decisions(rows, hidden)})

    async def handle_decision_create(self, request: web.Request) -> web.Response:
        """Create a decision. The id (`D-<n>`) is allocated by the server, never sent by the client."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        title = str(body.get("title") or "").strip()
        if not title:
            return _json({"error": "title required"}, 400)
        options = body.get("options")
        if options is None:
            options = []
        if not isinstance(options, list):
            return _json({"error": "options must be an array"}, 400)
        message_seq = body.get("message_seq")
        if message_seq is not None:
            try:
                message_seq = int(message_seq)
            except (TypeError, ValueError):
                return _json({"error": "message_seq must be an integer"}, 400)
            # Idempotent on the message seq (G-367): the gateway files a prose-ask decision the
            # moment it ingests the ask, so a client that also detected it (the App's
            # DecisionProducer) may POST the same link. One seq → one row, like the card path
            # (`_file_card_decision`); returning the existing row is not an error.
            existing = await self.store.decision_by_message_seq(message_seq)
            if existing is not None:
                return _json({"decision": existing}, 200)
        row = await self.store.create_decision(
            profile=str(body.get("profile") or "").strip(),
            title=title,
            background=str(body.get("background") or ""),
            options=options,
            recommendation=str(body.get("recommendation") or ""),
            session_id=str(body.get("session_id") or ""),
            message_seq=message_seq,
            due_at=_parse_when(body.get("due_at")),
        )
        return _json({"decision": row}, 201)

    async def handle_decision_decide(self, request: web.Request) -> web.Response:
        """Record the user's choice. Unknown id answers 404 (a tap on a stale panel)."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        decision_id = str(request.match_info.get("decision_id") or "").strip()
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        option = str(body.get("option") or "").strip()
        if not option:
            return _json({"error": "option required"}, 400)
        note = str(body.get("note") or "")
        row = await self.store.decide_decision(decision_id, option, note)
        if row is None:
            return _json({"error": "no such decision"}, 404)
        return _json({"ok": True, "decision": row})

    async def handle_decision_defer(self, request: web.Request) -> web.Response:
        """Push a decision out. No body (or no `until`) keeps the existing due date."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        decision_id = str(request.match_info.get("decision_id") or "").strip()
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        row = await self.store.defer_decision(decision_id, _parse_when(body.get("until")))
        if row is None:
            return _json({"error": "no such decision"}, 404)
        return _json({"ok": True, "decision": row})

    async def _file_card_decision(
        self, *, seq: Optional[int], profile: str, title: str, background: str = "",
        options: Optional[List[Any]] = None, recommendation: str = "",
        card_kind: str = "card", card_id: str = "", node_id: str = "",
    ) -> Optional[Dict[str, Any]]:
        """File the owner decision a card MESSAGE stands for (G-367 / M-496).

        The gateway — not the node/plugin — is the production end: this is called the moment the
        gateway ingests the card an owner must answer, so the panel's `/api/v1/decisions` source is
        populated by the same event that drew the card. Before this a decision only landed if the
        node *also* sent a separate `op=decision` frame; a node that skipped it (an older plugin, or
        a best-effort announce that was dropped) left the table empty for the owner — #363.

        The row is linked to the card by its message seq (``decisions.message_seq``), which is what
        lets answering the card in the chat flip the decision (``decide_decision_by_message_seq``).
        Idempotent on that seq: a card re-sent on reconnect — or the node's `op=decision` frame
        arriving afterwards — finds the row and files nothing.
        """
        title = str(title or "").strip()
        if seq is None or not title:
            return None
        if await self.store.decision_by_message_seq(int(seq)):
            return None
        row = await self.store.create_decision(
            profile=profile,
            title=title,
            background=background or "",
            options=list(options or []),
            recommendation=recommendation or "",
            message_seq=int(seq),
        )
        logger.info("gateway filed decision %s for %s card %s (seq=%s) on node %s",
                    row.get("id"), card_kind or "card", card_id or "-", seq, node_id or "-")
        return row

    async def _file_prose_ask_decision(
        self, *, node_id: str, profile: str, seq: Optional[int], text: str,
    ) -> Optional[Dict[str, Any]]:
        """File the decision a node PROSE ask stands for (G-367 ②).

        An agent that asks "要不要我继续？你定" draws no card and no `op=decision` frame, so before
        this nothing wrote the table and the panel stayed empty (#363). The gateway is already the
        ingest point for every node message, so it is the production end that can notice the ask
        without a second frame — the same "the gateway, not the node/client, is the production end"
        rule M-496 set for cards. The row is linked to the ask's message seq, which is what lets
        answering it flip the decision (``decide_decision_by_message_seq``). Idempotent on that seq:
        a reconnect re-send, or a client that also files the same ask, finds the row and files
        nothing.
        """
        if seq is None or not prose_ask.is_ask(text):
            return None
        if await self.store.decision_by_message_seq(int(seq)):
            return None
        row = await self.store.create_decision(
            profile=profile,
            title=prose_ask.title_for(text),
            background=text or "",
            message_seq=int(seq),
        )
        logger.info("gateway filed prose-ask decision %s for node %s profile %s (seq=%s)",
                    row.get("id"), node_id or "-", profile or "-", seq)
        return row

    async def _flip_decision_on_reply(
        self, *, node_id: str, profile: str, reply_to: Optional[str], text: str,
    ) -> Optional[Dict[str, Any]]:
        """Flip the pending prose-ask decision the owner answered in the chat (G-367 ③).

        A card is answered by tapping it; a prose ask is answered by typing a reply. The reply
        carries the ask's anchor in ``reply_to`` (its ``msg_id`` or ``seq:<n>``), so that anchor is
        resolved back to the ask's message seq and the linked decision is marked answered — the
        same ``decide_decision_by_message_seq`` the card path uses. Deliberately precise: only an
        explicit reply to the ask flips it, so unrelated chatter never resolves a tracked decision.
        """
        if not reply_to:
            return None
        anchor = str(reply_to).strip()
        seq: Optional[int] = None
        if anchor.startswith("seq:"):
            try:
                seq = int(anchor[4:])
            except ValueError:
                seq = None
        if seq is None:
            seq = await self.store.node_message_seq(node_id, anchor, "message")
        if seq is None:
            return None
        row = await self.store.decide_decision_by_message_seq(
            int(seq), prose_ask.reply_option(text), (text or "").strip())
        if row is not None:
            logger.info("gateway flipped prose-ask decision %s on owner reply (seq=%s, node=%s)",
                        row.get("id"), seq, node_id or "-")
        return row

    async def handle_node_decision(self, frame: Dict[str, Any], link: Any) -> None:
        """File the owner decision a card the node posted stands for (G-367 / M-438).

        The node raises this frame right after it writes an approval card or an `offer_choices`
        card (see `plugin/hermeslink/choices.py:decision_frame`). It is kept for nodes that speak
        it, but the gateway no longer *depends* on it: ingesting the card itself already files the
        decision (see ``_file_card_decision``), and the two share one idempotency key (the card's
        message seq), so both arriving together yields a single row.
        """
        profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
        card_id = str(frame.get("card_id") or "")
        card_kind = str(frame.get("card_kind") or "card").strip().lower() or "card"
        message_seq: Optional[int] = None
        if card_id:
            message_seq = await self.store.node_message_seq(link.node_id, card_id, card_kind)
        options = frame.get("options")
        if not isinstance(options, list):
            options = []
        await self._file_card_decision(
            seq=message_seq,
            profile=profile,
            title=str(frame.get("title") or ""),
            background=str(frame.get("background") or ""),
            options=options,
            recommendation=str(frame.get("recommendation") or ""),
            card_kind=card_kind,
            card_id=card_id,
            node_id=link.node_id,
        )

    async def handle_search(self, request: web.Request) -> web.Response:
        """Message search. Empty/one-character queries are refused: scrolling is better than a
        result list that matches half the conversation."""
        if await self._app_identity(request) is None:
            return _json({"error": "unauthorized"}, 401)
        query = (request.query.get("q") or "").strip()
        if len(query) < 2:
            return _json({"error": "query must be at least 2 characters"}, 400)
        limit, bad = _query_int(request, "limit", 50, lo=1, hi=200)
        if bad is not None:
            return bad
        rows = await self.store.search_messages(
            query, limit=limit,
            node_id=(request.query.get("node") or "").strip() or None,
            profile=(request.query.get("profile") or "").strip() or None,
        )
        return _json({"results": [
            {
                "node": r["node_id"], "profile": r["profile"], "seq": r["seq"],
                "msg_id": r["msg_id"], "direction": r["direction"],
                "text": r["text"][:400],
                "at": r["created_at"].isoformat() if r.get("created_at") else None,
            }
            for r in rows
        ]})

    async def handle_contacts(self, request: web.Request) -> web.Response:
        """Contact list for the app: every (node, profile) the store has seen, with the state
        the app needs to render a chat row. Derived from real traffic, not from a guess."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        await self._expire_due_approvals()
        # 收藏夹会话必须在列表里可见，哪怕还没丢过东西（M-441 要求①）。懒建一次。
        await self._ensure_favorites()
        rows = await self.store.contacts()
        # Same single source as /api/v1/nodes: the three-state judgment in hub.states(). The
        # extra fields are the G-363 contract: ``node_state`` (online/stale/offline),
        # ``last_active_at`` (last frame of any kind), and ``online == (node_state == "online")``.
        states = self.hub.states()
        for row in rows:
            link = self.hub.get(row["node_id"])
            state = states.get(row["node_id"], "offline")
            row["node_state"] = state
            row["online"] = state == "online"
            row["last_active_at"] = _iso_utc(
                link.last_hb_wall if link is not None else row.get("last_active"))
            # 收藏夹是本地会话，没有节点可言：给它一个显式标记，M-442 据此把它固定/置顶并隐藏
            # 在线灯（它按定义永远"offline"，但那不代表掉线）。普通会话该字段恒为 False。
            row["favorites"] = self._is_favorites(row["node_id"])
        return _json({"contacts": rows})


    # ── VNC（远程桌面）─────────────────────────────────────────────────────────────────────
    # 为什么要有：owner 要在客户端里看/操作 m1 的桌面。链路是
    #   客户端 WebView → 网关 /vnc/ → WebSocket → websockify(127.0.0.1:5902) →
    #   SSH 本地转发(127.0.0.1:5901) → m1:5900。
    # m1 不开放任何入站端口；网关也不需要知道它的内网地址（转发由 hermes-vnc-tunnel 维持）。
    VNC_COOKIE = "hl_vnc"

    # 能去哪些机器：每台一条本地转发 + 一个 websockify（见 ~/.config/systemd/user/
    # hermes-vnc-m4-*.service）。取值是 **websockify 的端口**，不是 VNC 端口 ——
    # 网关只跟 websockify 说话。
    # 为什么是白名单而不是把 target 当端口透传：这个参数来自 URL，透传等于允许任何
    # 本机端口被外部用户当代理用（5903 的 ssh 转发、5900 的裸 VNC 都会被摸到）。
    VNC_TARGETS = {
        "m1": ("HERMESLINK_VNC_PORT", "5902"),
        "m4": ("HERMESLINK_VNC_PORT_M4", "5904"),
    }
    VNC_DEFAULT_TARGET = "m1"

    def _vnc_target(self, request: web.Request) -> str:
        """URL 里的 `target` → 白名单里的机器名；认不出来的一律回到默认那台。

        认不出来就报错会把老页面（不带 target）打死；静默回默认则是"点了 m4 却看到 m1"。
        所以：只接受白名单里的名字，其余按默认处理，并在 probe/日志里留下真实用的值。
        """
        raw = (request.query.get("target") or "").strip().lower()
        return raw if raw in self.VNC_TARGETS else self.VNC_DEFAULT_TARGET

    def _vnc_upstream_port(self, target: str) -> str:
        env_name, fallback = self.VNC_TARGETS.get(target, self.VNC_TARGETS[self.VNC_DEFAULT_TARGET])
        return os.environ.get(env_name, fallback)

    def _vnc_cookie(self, key: str) -> str:
        return hashlib.sha256(("vnc:" + key).encode()).hexdigest()[:32]

    def _vnc_key(self) -> str:
        return (os.environ.get("HERMESLINK_VNC_KEY") or "").strip()

    def _vnc_ticket(self, exp: int) -> str:
        """短线票据：`hmac(sha256, key, "vnc-ticket:<exp>")`。

        为什么不是把长期 key 塞进 URL：客户端换一个 5 分钟有效的票据，页面把票据换成
        cookie 供 ES 模块与 WS 使用；票据过期后即便 URL 被转发也没用。
        """
        key = self._vnc_key().encode()
        return hmac.new(key, f"vnc-ticket:{exp}".encode(), hashlib.sha256).hexdigest()[:40]

    def _vnc_ticket_ok(self, ticket: str, exp: int) -> bool:
        if exp <= int(time.time()):
            return False
        return hmac.compare_digest(ticket, self._vnc_ticket(exp))

    async def _vnc_allowed(self, request: web.Request) -> bool:
        if await self._app_identity(request) is not None:
            return True
        key = self._vnc_key()
        if not key:
            return False
        cookie = request.cookies.get(self.VNC_COOKIE, "")
        if cookie and hmac.compare_digest(cookie, self._vnc_cookie(key)):
            return True
        given = (request.query.get("k") or "").strip()
        if given and hmac.compare_digest(given, key):
            return True
        t = (request.query.get("t") or "").strip()
        exp_raw = (request.query.get("exp") or "").strip()
        if t and exp_raw.isdigit() and self._vnc_ticket_ok(t, int(exp_raw)):
            return True
        return False

    async def handle_vnc_url(self, request: web.Request) -> web.Response:
        """给 App 换一张短线门票（Bearer 设备身份）。插件/小程序都走这条路，URL 里不含长期 key。

        除网关这条链路的 `url`，还下发 `direct`：节点上报的**直连（IPv6）入口**，绕开 VPS 与
        前置代理两跳（见 docs/REMOTE-DESKTOP.md 的延迟矩阵）。客户端要**实测**再选，不能只看
        有没有条目 —— 上报过的地址也会因为手机重新拨号或允许列表变化而连不上。
        """
        if await self._app_identity(request) is None:
            return _json({"error": "unauthorized"}, 401)
        if not self._vnc_key():
            return _json({"error": "vnc disabled (HERMESLINK_VNC_KEY is empty)"}, 403)
        exp = int(time.time()) + 300
        # 绝对地址：客户端（Android/mac）各自拼 origin 会拼错（直连 IP、隧道域名、自签证书
        # 三种可达路径），这里按**请求方自己的 origin** 签，和更新清单同一条规矩。
        host = request.headers.get("X-Forwarded-Host") or request.host or ""
        proto = request.headers.get("X-Forwarded-Proto") or request.scheme or "https"
        origin = f"{proto}://{host}" if host else (self.settings.public_url or "")
        ticket = self._vnc_ticket(exp)
        # target 原样带回页面：页面据此把 WS 也指到同一台机器（`/vnc/ws?target=m4`）。
        # 默认那台不带参数，老页面/老链接因此仍然有效。
        target = self._vnc_target(request)
        tq = "" if target == self.VNC_DEFAULT_TARGET else f"&target={target}"
        direct = vnc_direct.entries_for(self.vnc_direct)
        return _json({
            "url": f"{origin}/vnc/?t={ticket}&exp={exp}{tq}",
            "target": target,
            "expires_in": 300,
            "direct": direct,
            "direct_ttl_s": vnc_direct.TTL_S,
        })

    async def handle_vnc_announce(self, request: web.Request) -> web.Response:
        """节点上报"我的直连入口在哪"（X-App-Token 或 Bearer，认节点凭据）。

        为什么是独立 HTTP 回调而不是塞进 plugin 的 hello：hello 是 app↔网关的长连接帧，
        改协议要三端一起改（protocol.json 生成三端类型），而地址变化是低频事件，不值得
        动协议；这条回调机器对机器，失败只记日志。
        正文里的 device 只是显示数据 —— 身份一律以凭据为准（每节点凭据只能代表自己）。
        """
        token = (request.headers.get("X-App-Token") or "").strip() or _bearer(request)
        identity = await self._node_token_identity(token)
        if identity is None:
            logger.warning("vnc announce rejected: bad credential from %s",
                           request.headers.get("X-Forwarded-For", "?"))
            return _json({"error": "unauthorized"}, 401)
        bound_node = identity[0]  # 共享节点令牌时为空：此时正文的 device 才被采信
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - 坏请求不该写进会话日志
            return _json({"error": "bad json"}, 400)
        entry, why = vnc_direct.parse_announce(
            body, bound_node=bound_node, default_pin=self.settings.cert_pin,
        )
        if entry is None:
            return _json({"error": why}, 400)
        self.vnc_direct[entry["device"]] = entry
        logger.info(
            "vnc announce: device=%s url=%s pin=%s maps=%s",
            entry["device"], vnc_direct.ws_for(entry), entry["pin"][:8] or "-", entry["maps"],
        )
        return _json({"ok": True, "ttl_s": vnc_direct.TTL_S, "entries": len(self.vnc_direct)})

    async def handle_vnc_probe(self, request: web.Request) -> web.Response:
        """页面把自己的会话读数报回来：画面尺寸、收到几帧、最后的错误。

        为什么需要：远程桌面黑屏时，服务端日志只说明"连上了"，分不清是**画面没送到**
        （服务端没发帧）还是**送到了没画出来**（客户端问题）。这两个方向的修法完全相反，
        所以在客户端加一个只读的上报点，而不是靠人描述屏幕。
        """
        if not await self._vnc_allowed(request):
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - 坏请求不该写进会话日志
            return _json({"error": "bad json"}, 400)
        # 全文落到一个固定文件里，日志只留摘要：日记截断成 400 字符时，
        # 越靠后的字段（抽屉几何、走的哪条腿）恰好是被切掉的那一段 —— 排查时等于没记。
        try:
            pathlib.Path(os.path.expanduser("~/.hermes/hermeslink-vnc-probe.json")).write_text(
                json.dumps({"at": time.time(), **body}, ensure_ascii=False)
            )
        except Exception:  # noqa: BLE001 - 诊断写不进去不该影响会话
            logger.warning("vnc probe: could not persist the full body", exc_info=True)
        logger.info("vnc probe: %s", json.dumps(body, ensure_ascii=False)[:400])
        return web.Response(status=204)

    def _vnc_dir(self) -> pathlib.Path:
        return pathlib.Path(__file__).resolve().parent.parent / "vnc"   # gw/vnc

    async def handle_vnc_index(self, request: web.Request) -> web.StreamResponse:
        if not await self._vnc_allowed(request):
            return _json({"error": "unauthorized"}, 401)
        page = self._vnc_dir() / "index.html"
        if not page.exists():
            return _json({"error": "noVNC 未安装（gw/vnc 缺失）"}, 500)
        resp = web.FileResponse(page)
        key = (request.query.get("k") or "").strip()
        ticket = (request.query.get("t") or "").strip()
        if ticket and self._vnc_allowed(request):
            resp.set_cookie(self.VNC_COOKIE, self._vnc_cookie(self._vnc_key()),
                            max_age=12 * 3600, path="/vnc", httponly=True, samesite="Lax",
                            secure=request.scheme == "https")
        if key:
            resp.set_cookie(self.VNC_COOKIE, self._vnc_cookie(self._vnc_key()),
                            max_age=12 * 3600, path="/vnc", httponly=True, samesite="Lax",
                            secure=request.scheme == "https")
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        # 这个页面的脚本决定了认证方式（见 index.html 的 PasswordOnlyRFB）；手机 WebView 缓存住
        # 旧页面时，修好的逻辑不会生效，而症状和"没修"完全一样。每次都回来问一句。
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    async def handle_vnc_asset(self, request: web.Request) -> web.StreamResponse:
        if not await self._vnc_allowed(request):
            return _json({"error": "unauthorized"}, 401)
        tail = request.match_info.get("tail", "")
        base = self._vnc_dir().resolve()
        # 路径穿越防护：解析后必须仍在 gw/vnc 里（`..` 与符号链接都算）。
        target = (base / tail).resolve()
        if base not in target.parents and target != base:
            return _json({"error": "not found"}, 404)
        if not target.is_file():
            return _json({"error": "not found"}, 404)
        ctype = {".js": "text/javascript", ".css": "text/css", ".html": "text/html",
                 ".json": "application/json", ".svg": "image/svg+xml"}.get(target.suffix, None)
        resp = web.FileResponse(target)
        if ctype:
            resp.content_type = ctype
        return resp

    async def handle_vnc_ws(self, request: web.Request) -> web.StreamResponse:
        """把客户端的 WS 原样接到 websockify：两边都是二进制帧，不做解释。"""
        if not await self._vnc_allowed(request):
            return _json({"error": "unauthorized"}, 401)
        client = web.WebSocketResponse(max_msg_size=0, heartbeat=30)
        await client.prepare(request)
        target = self._vnc_target(request)
        upstream_url = (f"http://127.0.0.1:{self._vnc_upstream_port(target)}/websockify")
        logger.info("vnc ws: target=%s upstream=%s", target, upstream_url)
        try:
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(upstream_url, max_msg_size=0) as upstream:
                    async def pump(src, dst, name: str) -> None:
                        try:
                            async for msg in src:
                                if msg.type == aiohttp.WSMsgType.BINARY:
                                    await dst.send_bytes(msg.data)
                                elif msg.type == aiohttp.WSMsgType.TEXT:
                                    await dst.send_str(msg.data)
                                else:
                                    break
                        except Exception as exc:
                            logger.info("vnc pump %s stopped: %s", name, exc)
                        finally:
                            with contextlib.suppress(Exception):
                                await dst.close()

                    await asyncio.gather(
                        pump(client, upstream, "client→vnc"),
                        pump(upstream, client, "vnc→client"),
                    )
        except Exception as exc:
            logger.warning("vnc ws upstream failed: %s", exc)
            with contextlib.suppress(Exception):
                await client.send_json({"error": str(exc)})
        finally:
            with contextlib.suppress(Exception):
                await client.close()
        return client

    # ── project board proxy ────────────────────────────────────────────────────────────────
    # The board answers with commit subjects, the plan, test results and — worst of all — the
    # release URL, whose /m/<id> path is itself unauthenticated. Anonymous access to it was a
    # free map of the whole deployment (measured 2026-10-28: 29,632 B of JSON with no credentials).
    # Two ways in, both explicit: an app identity (Bearer), or a board key in the URL that trades
    # itself for a cookie so the board's own asset requests keep working. No key configured =
    # app identity only, never open.
    BOARD_COOKIE = "hl_board"

    def _board_cookie(self, key: str) -> str:
        return hashlib.sha256(("board:" + key).encode()).hexdigest()[:32]

    async def _board_allowed(self, request: web.Request) -> bool:
        if await self._app_identity(request) is not None:
            return True
        key = (os.environ.get("HERMESLINK_BOARD_KEY") or "").strip()
        if not key:
            return False
        cookie = request.cookies.get(self.BOARD_COOKIE, "")
        if cookie and hmac.compare_digest(cookie, self._board_cookie(key)):
            return True
        given = (request.query.get("k") or "").strip()
        return bool(given) and hmac.compare_digest(given, key)

    async def handle_status_root(self, request: web.Request) -> web.Response:
        """A relative-path build needs the trailing slash, or `api/status` resolves above /status."""
        if not await self._board_allowed(request):
            return _json({"error": "unauthorized"}, 401)
        k = (request.query.get("k") or "").strip()
        raise web.HTTPFound("/status/" + (f"?k={k}" if k else ""))

    async def handle_status_proxy(self, request: web.Request) -> web.StreamResponse:
        """Reverse-proxy the read-only project board.

        Only GET/HEAD: the board has no write path, and a proxy that forwards arbitrary methods to it
        would be a second, unlogged way to reach the host.
        """
        if not await self._board_allowed(request):
            return _json({"error": "unauthorized"}, 401)
        if request.method not in ("GET", "HEAD"):
            raise web.HTTPMethodNotAllowed(request.method, ["GET", "HEAD"])
        tail = request.match_info.get("tail", "")
        upstream = f"{self.settings.dashboard_base}/{tail}"
        if request.query_string:
            upstream += "?" + request.query_string
        timeout = aiohttp.ClientTimeout(total=20)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(request.method, upstream,
                                           headers={"Accept": request.headers.get("Accept", "*/*")},
                                           allow_redirects=False) as resp:
                    body = await resp.read()
                    out = web.Response(body=body, status=resp.status)
                    out.headers["Content-Type"] = resp.headers.get("Content-Type", "application/octet-stream")
                    # Project internals (commit subjects, file paths) must not end up in a search index.
                    out.headers["X-Robots-Tag"] = "noindex, nofollow"
                    for h in ("Cache-Control", "Content-Security-Policy"):
                        if h in resp.headers:
                            out.headers[h] = resp.headers[h]
                    # A key in the URL is a one-time trade: it becomes a cookie so every asset the
                    # board loads (CSS/JS/API) keeps working without a secret in each request.
                    board_key = (os.environ.get("HERMESLINK_BOARD_KEY") or "").strip()
                    if board_key and (request.query.get("k") or "").strip():
                        out.set_cookie(
                            self.BOARD_COOKIE, self._board_cookie(board_key),
                            max_age=30 * 24 * 3600, path="/status",
                            httponly=True, samesite="Lax",
                            secure=request.scheme == "https",
                        )
                    return out
        except Exception as e:  # noqa: BLE001 - the board being down must not take the gateway down
            await asyncio.sleep(0)
            return web.Response(status=502, content_type="text/plain",
                                text=f"project board unavailable: {type(e).__name__}: {e} (upstream {upstream})")

    # ── R5 pairing -------------------------------------------------------------------------
    # Brute force on a 6-character code is only interesting if attempts are free, so redeeming is
    # rate-limited per client address. In-memory is enough: the gateway is a single process and a
    # restart merely resets a counter that starts at five.
    PAIR_ATTEMPT_LIMIT = 5
    PAIR_WINDOW_SECONDS = 300
    PAIR_TTL_SECONDS = 600

    def _pair_blocked(self, request: web.Request) -> bool:
        """Rate-limit the *failures*, not the attempts.

        Counting every attempt made a legitimate run of the gate fail: five successful redemptions from the
        same address exhausted the window, and the next tests were refused by a limiter that had never seen
        a wrong guess. Only a rejected code is evidence of guessing, so only that is counted - and a
        successful pairing clears the bucket.
        """
        key = request.remote or "?"
        bucket = self._pair_attempts.get(key)
        if not bucket or time.time() - bucket[0] > self.PAIR_WINDOW_SECONDS:
            return False
        return bucket[1] >= self.PAIR_ATTEMPT_LIMIT

    def _pair_failed(self, request: web.Request) -> None:
        key = request.remote or "?"
        now = time.time()
        bucket = self._pair_attempts.get(key)
        if not bucket or now - bucket[0] > self.PAIR_WINDOW_SECONDS:
            self._pair_attempts[key] = [now, 1]
        else:
            bucket[1] += 1

    def _pair_clear(self, request: web.Request) -> None:
        self._pair_attempts.pop(request.remote or "?", None)

    @staticmethod
    def _pair_code() -> str:
        # Crockford-ish alphabet: no I, L, O, U, so a code read off a screen cannot be mistyped as 1/0.
        alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
        return "".join(secrets.choice(alphabet) for _ in range(6))

    async def handle_pairing_create(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        code = self._pair_code()
        await self.store.create_pairing_code(_pair_hash(code), self.settings.app_token, self.PAIR_TTL_SECONDS)
        # Minting requires the app token, so it is not something a guesser can do; clearing this
        # address's failure bucket here gives the operator a way out of a lockout that does not
        # weaken the limiter (an attacker has no token to mint with).
        self._pair_clear(request)
        base = self.settings.public_url or ""
        return _json({
            "code": code,
            "expires_in": self.PAIR_TTL_SECONDS,
            "server": base,
        })

    async def handle_pairing_redeem(self, request: web.Request) -> web.Response:
        if self._pair_blocked(request):
            return _json({"error": "too many attempts"}, 429)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return _json({"error": "bad json"}, 400)
        code = str(body.get("code", "")).strip().upper().replace(" ", "")
        if len(code) != 6:
            return _json({"error": "invalid code"}, 400)
        peer = request.remote or "?"
        code_hash = _pair_hash(code)
        device = None
        # Consume the code, mint the device and write the `pair.redeem` audit row in ONE
        # transaction. Half a success is worse than a failure: a device without its audit row
        # cannot be traced after the code row expires, and a consumed code with no device leaves
        # the client unable to retry (the same code can only ever answer 404). If the audit insert
        # fails, the whole thing rolls back and aiohttp returns 500, so the client can retry.
        async with self.store.pool.acquire() as conn:
            async with conn.transaction():
                found = await conn.fetchrow(
                    """
                    UPDATE pairing_codes
                       SET used_at = now(), used_from = $2
                     WHERE code_hash = $1
                       AND used_at IS NULL
                       AND expires_at > now()
                    RETURNING expires_at
                    """,
                    code_hash, peer,
                )
                if found:
                    for _ in range(4):
                        device_id = "d_" + secrets.token_urlsafe(9)[:12]
                        secret = secrets.token_urlsafe(32)
                        row = await conn.fetchrow(
                            """
                            INSERT INTO devices (device_id, secret, kind, peer)
                            VALUES ($1, $2, 'device', $3)
                            ON CONFLICT (device_id) DO NOTHING
                            RETURNING device_id, first_seen, last_seen
                            """,
                            device_id, secret, peer,
                        )
                        if row:
                            device = {"device_id": row["device_id"], "secret": secret,
                                      "first_seen": row["first_seen"], "last_seen": row["last_seen"]}
                            break
                    if device is None:
                        raise RuntimeError("could not allocate a device id")
                    # What the audit remembers: device_id, peer, an 8-char prefix of the code
                    # hash and when. Never the secret and never the full code — a dump of `audit`
                    # is readable by every paired device through /api/v1/audit.
                    # A device row carrying only a secret and no platform/model metadata is the
                    # normal path where redeem succeeded but the device's hello never arrived
                    # (e.g. the user closed the app before it connected). That is not a partial
                    # write; the audit row above is what makes the difference visible.
                    await conn.execute(
                        """
                        INSERT INTO audit (node_id, tool_name, args, result_summary)
                        VALUES ('gateway', 'pair.redeem', $1::jsonb, $2)
                        """,
                        json.dumps({
                            "device_id": device["device_id"],
                            "peer": peer,
                            "code_hash_prefix": code_hash[:8],
                            "at": datetime.now(timezone.utc).isoformat(),
                        }, ensure_ascii=False),
                        f"paired {device['device_id']} from {peer}",
                    )
        if found is None:
            # One message for "wrong", "used" and "expired": telling them apart would turn a 2-billion
            # space into a much smaller one for someone guessing.
            self._pair_failed(request)
            return _json({"error": "code not valid"}, 404)
        self._pair_clear(request)
        # Every redemption mints its own device identity. The response deliberately carries NO
        # shared app token: handing it out made every pairing a permanent, unrevocable owner
        # credential (/api/v1/devices cannot revoke a legacy identity), so "remove this device"
        # left the phone fully authorised (assessed 2026-10-28). Clients from 0.4.27 up store
        # device_id/device_secret and prefer them (SecureStore.authToken).
        logger.info("paired device %s (kind=device, peer=%s)", device["device_id"], peer)
        return _json({
            "server": self.settings.public_url or "",
            # Where this gateway can be reached WITHOUT the tunnel, and the pin that makes the
            # direct TLS verifiable. Clients try these first and fall back to `server`.
            "direct": self.settings.direct_urls,
            "cert_pin": self.settings.cert_pin,
            "cert_pins": list(self.settings.cert_pins) or ([self.settings.cert_pin] if self.settings.cert_pin else []),
            "device_id": device["device_id"],
            "device_secret": device["secret"],
            "expires_at": found["expires_at"],
        })

    async def handle_pending(self, request: web.Request) -> web.Response:
        """Every card across every chat that still needs a decision (R1's queue page).

        Same predicate as the per-contact badge, so the badge and the queue can never disagree - a queue
        that says "3" over a list of 2 destroys trust in the whole surface.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        limit, bad = _query_int(request, "limit", 100, lo=1, hi=500)
        if bad is not None:
            return bad
        await self._expire_due_approvals()
        items = await self.store.pending_cards(limit)
        # Group by the PAIR: two nodes serving the same profile name are two queues.
        by_profile: dict = {}
        for item in items:
            key = f'{item["node_id"]}/{item["profile"]}'
            by_profile[key] = by_profile.get(key, 0) + 1
        return _json({"count": len(items), "by_profile": by_profile, "items": items})

    async def handle_message_delete(self, request: web.Request) -> web.Response:
        """Soft-delete one of the user's own messages (report §13-① C).

        The row keeps its text and attachments (and the audit trail keeps them too); `meta.deleted`
        is what clients render as 「已删除」. Idempotent: deleting twice returns the same seq, so a
        retry after a dropped response cannot fail.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        node_id = str(body.get("node") or "").strip()
        profile = str(body.get("profile") or "").strip()
        msg_id = str(body.get("msg_id") or "").strip()
        if not node_id or not profile or not msg_id:
            return _json({"error": "node, profile and msg_id are required"}, 400)
        row = await self.store.mark_message_deleted(node_id, profile, msg_id)
        if row is None:
            # Either no such message or not the user's own: both are "cannot delete this".
            return _json({"error": "not found or not yours"}, 404)
        await self.broadcast({
            "op": "message.deleted", "node": node_id, "profile": profile,
            "seq": row["seq"], "msg_id": msg_id,
        }, profile=profile, node=node_id)
        logger.info("message deleted: %s/%s seq=%s msg_id=%s", node_id, profile, row["seq"], msg_id[:8])
        return _json({"ok": True, "seq": row["seq"]})

    async def handle_delete_conversation(self, request: web.Request) -> web.Response:
        """Delete one conversation's history (report P1-4: 删除会话).

        `DELETE` rather than a soft flag: the owner asked for the rows to be gone, and the App
        drops its cached copy on `conversation.deleted`, so a tombstone would only be a row nobody
        renders. `drop_contact=0` keeps the profile (an endpoint the node still publishes).
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        node_id = str(request.query.get("node") or "").strip()
        profile = str(request.query.get("profile") or "").strip()
        drop = (request.query.get("drop_contact") or "1").lower() not in ("0", "false", "no")
        if not node_id or not profile:
            return _json({"error": "node and profile are required"}, 400)
        counts = await self.store.purge_conversation(node_id, profile, drop_contact=drop)
        await self.broadcast(
            {"op": "conversation.deleted", "node": node_id, "profile": profile},
            profile=profile, node=node_id,
        )
        logger.info(
            "conversation deleted: %s/%s messages=%s audit=%s contacts=%s",
            node_id, profile, counts["messages"], counts["audit"], counts["contacts"],
        )
        return _json({"ok": True, **counts})

    async def _node_for(self, profile: str, requested: str) -> tuple[str, str | None]:
        """(node_id, error). A profile name is NOT unique across nodes — every node has `default`
        — so anything that keys state by profile has to name the node, or prove it is unambiguous.
        """
        if requested:
            return requested, None
        known = await self.store.profile_nodes(profile)
        if len(known) == 1:
            return known[0], None
        if not known:
            return "", "unknown profile"
        return "", f"node required: profile {profile!r} exists on {len(known)} nodes"

    async def handle_report_read(self, request: web.Request) -> web.Response:
        """One device reports "read up to seq N" for a profile; every other device learns it.

        Max-wins in the store (a stale device cannot rewind the cursor), then broadcast so
        online devices clear their unread badge immediately rather than on the next contacts
        refresh. Offline devices pick it up from /api/v1/contacts on cold start.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        profile = str(body.get("profile") or "").strip()
        seq = int(body.get("seq") or 0)
        if not profile:
            return _json({"error": "profile required"}, 400)
        node_id, err = await self._node_for(profile, str(body.get("node") or "").strip())
        if err:
            return _json({"error": err}, 409)
        stored = await self.store.report_read(node_id, profile, seq)
        await self.broadcast({"op": "read", "node": node_id, "profile": profile, "seq": stored},
                             profile=profile, node=node_id)
        return _json({"ok": True, "read_seq": stored})

    async def handle_report_delivered(self, request: web.Request) -> web.Response:
        """The App acknowledges receiving node messages up to seq N for a profile.

        Delivery is a fact only the client can report (it means "this device has the bytes"), so it
        is an explicit ack instead of being inferred from a read cursor: read is a cursor and can be
        rewound by a stale device, delivered is a one-way stamp. Nothing is broadcast — the sender's
        tick is for this device's own bubbles.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        profile = str(body.get("profile") or "").strip()
        node_id = str(body.get("node") or "").strip()
        up_to = int(body.get("up_to_seq") or 0)
        if not profile or up_to <= 0:
            return _json({"error": "profile and up_to_seq required"}, 400)
        if not node_id:
            # A profile can be served by exactly one node in practice; fall back to it so an old
            # client that does not send `node` still gets receipts.
            known = await self.store.profile_node(profile)
            node_id = known or ""
        if not node_id:
            return _json({"ok": True, "delivered": 0, "note": "unknown node for profile"})
        stamped = await self.store.mark_delivered(node_id, profile, up_to)
        return _json({"ok": True, "delivered": stamped})

    async def handle_approval_resolve(self, request: web.Request) -> web.Response:
        # A button tap on an approval card. The card row — found by its identity
        # (node, profile, card_id), with session_key only as the pre-card_id fallback — knows
        # which node owns the pending prompt; the tap is forwarded there and the plugin calls
        # resolve_gateway_approval. The app token IS the owner, so the tap needs no further authz.
        #
        # This handler answers "handed over", it does NOT decide the card: the row turns resolved
        # only when the node's `approval.resolved` arrives (#113 — a tap the node never saw must
        # not read as approved anywhere, and the App must not mark it answered on its own).
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        card_id = str(body.get("card_id") or "").strip()
        session_key = str(body.get("session_key") or "").strip()
        choice = str(body.get("choice") or "")
        if choice not in ("once", "session", "always", "deny"):
            return _json({"error": "bad choice"}, 400)
        if not card_id and not session_key:
            return _json({"error": "card_id or session_key required"}, 400)
        row = await self.store.approval_by_card(card_id) if card_id else None
        if row is None and session_key:
            row = await self.store.approval_by_session(session_key)
        if row is None:
            logger.info("approval tap refused: no card for card_id=%s session=%s",
                        card_id or "-", session_key or "-")
            return _json({"error": "no such approval"}, 404)
        meta = row.get("meta") or {}
        if meta.get("resolved_choice"):
            return _json({"error": "already resolved", "choice": meta["resolved_choice"]}, 409)
        link = self.hub.get(row["node_id"])
        if link is None:
            logger.warning("approval tap refused: node=%s offline (card=%s)",
                           row["node_id"], card_id or meta.get("card_id") or "-")
            return _json({"error": "node offline"}, 409)
        ok = await link.send({
            "op": "approval.resolve",
            "card_id": str(meta.get("card_id") or card_id),
            "session_key": session_key or str(meta.get("session_key") or ""),
            "choice": choice,
        })
        # One line per tap: "did the resolve reach the node" is the question #113 was filed
        # against, and a 200 here only means the frame was written to the node's socket.
        logger.info("approval tap forwarded node=%s profile=%s card=%s choice=%s landed=%s",
                    row["node_id"], row["profile"],
                    card_id or meta.get("card_id") or "-", choice, ok)
        return _json({"ok": ok}, 200 if ok else 502)

    async def handle_stop_turn(self, request: web.Request) -> web.Response:
        """Stop whatever turn is running in this chat (§15 A2).

        The node is the only side that knows whether anything is running, and a stop that silently
        did nothing is worse than one that says so — so this waits for the node's `stop.ack` instead
        of answering as soon as the frame is written.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        profile = str(body.get("profile") or "").strip()
        node = str(body.get("node") or "").strip()
        if not profile:
            return _json({"error": "profile required"}, 400)

        link = self.hub.get(node) if node else None
        if link is None:
            for nid in self.hub.online():
                candidate = self.hub.get(nid)
                if candidate is not None and profile in (candidate.profiles or []):
                    link = candidate
                    break
        if link is None:
            return _json({"ok": False, "error": "node offline"}, 409)

        key = f"{link.node_id}:{profile}"
        waiter: asyncio.Future = asyncio.get_running_loop().create_future()
        self._stop_waiters[key] = waiter
        try:
            if not await link.send({"op": "stop", "target": {"profile": profile}}):
                return _json({"ok": False, "error": "node unreachable"}, 502)
            stopped = await asyncio.wait_for(waiter, timeout=3.0)
        except asyncio.TimeoutError:
            # The node is connected but did not answer: it may be mid-restart. Say so instead of
            # pretending the stop landed.
            return _json({"ok": False, "error": "no answer from the node"}, 504)
        finally:
            self._stop_waiters.pop(key, None)
        return _json({"ok": True, "stopped": bool(stopped)})

    async def handle_node_stop_ack(self, frame: Dict[str, Any], link: Any) -> None:
        profile = self._profile_of(frame) or ""
        waiter = self._stop_waiters.get(f"{link.node_id}:{profile}")
        if waiter is not None and not waiter.done():
            waiter.set_result(bool(frame.get("stopped")))

    async def handle_card_resolve(self, request: web.Request) -> web.Response:
        """A tap on a model / slash-command / choice card.

        The card row knows which node owns the pending prompt; the tap is forwarded there and
        the plugin completes it in-process (the callback lives in the node's memory). The card is
        only marked resolved when the node answers with `card.resolved` — this handler returning
        ok means "handed over", which is exactly what the app shows the user.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        card_id = str(body.get("card_id") or "").strip()
        value = str(body.get("value") or "").strip()
        if not card_id or not value:
            return _json({"error": "card_id and value required"}, 400)
        row = await self.store.card_by_id(card_id)
        if row is None:
            return _json({"error": "no such card"}, 404)
        meta = row.get("meta") or {}
        if meta.get("resolved_value"):
            return _json({"error": "already resolved", "value": meta.get("resolved_value")}, 409)
        link = self.hub.get(row["node_id"])
        if link is None:
            return _json({"error": "node offline"}, 409)
        ok = await link.send({"op": "card.resolve", "card_id": card_id, "value": value})
        return _json({"ok": ok}, 200 if ok else 502)

    async def handle_media_check(self, request: web.Request) -> web.Response:
        # 秒传 pre-check: the client hashes the file locally and asks before spending the
        # upload. A hit means zero bytes cross the (slow, tunneled) uplink — this is what
        # collapses duplicate sends of the same photo to a reference.
        identity = await self._app_identity(request)
        if identity is None:
            return self._media_fail(401, "unauthorized", "unauthorized")
        try:
            body = await request.json()
        except Exception:
            return self._media_fail(400, "bad_request", "invalid json")
        digest = str(body.get("sha256") or "").strip().lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            return self._media_fail(400, "bad_request", "sha256 must be 64 lowercase hex chars")
        hit = await self.store.media_by_hash(digest)
        if hit and not _media_file_exists(hit["media_id"]):
            # The hash row outlived its file. Same self-heal as the upload path: drop the row and tell
            # the client to upload, instead of vouching for an id that will 404 forever (measured: a
            # 416-byte PNG whose row existed and whose blob did not — every later send of those bytes
            # skipped the upload and produced a dead link).
            logger.warning("stale media hash row: %s -> %s has no file; forget",
                           digest[:12], hit["media_id"])
            await self.store.media_forget_hash(digest)
            hit = None
        if not hit:
            return _json({"exists": False})
        return _json({
            "exists": True, "media_id": hit["media_id"],
            "url": self._signed_media_url(request, hit["media_id"]),
        })

    # A supersede landing within this many seconds of an upload abort is what cut the transfer
    # (M-464 「链被顶替」). Wide enough to cover the socket teardown after a 4409 close, narrow enough
    # that an unrelated drop minutes later is still plain packet loss.
    SUPERSEDED_ABORT_WINDOW_S = 15.0

    def _recent_supersede(self, device_id: str) -> bool:
        """Did this install's app link get superseded just now? (best-effort, M-464)

        ``_retire_superseded_app_clients`` already stamps every genuine supersede into
        ``_supersede_times`` keyed ``<device_id>|<client_id>``. The upload request carries the
        device credential but not the client_id, so match on the device prefix. Heuristic on
        purpose: the abort arrives on the HTTP socket, not the WS one, but the two are the same
        install and the same instant — the strongest signal available without threading the WS
        identity through HTTP.
        """
        if not device_id:
            return False
        now = time.time()
        prefix = device_id + "|"
        for key, times in self._supersede_times.items():
            if key != device_id and not key.startswith(prefix):
                continue
            if any(now - t < self.SUPERSEDED_ABORT_WINDOW_S for t in times):
                return True
        return False

    def _media_fail(self, status: int, reason: str, message: str, **extra: Any) -> web.Response:
        """The single exit for every media/upload failure (M-464 "唯一出口").

        One spelling of ``reason`` (from ``resume.UPLOAD_REASONS``) on every branch is what lets the
        phone tell "链被顶替/超时/大小超限/节点拒收" apart instead of a bare 「上传失败」. The media
        handlers below never build an error body by hand, so a reason cannot be forgotten on one path.
        """
        body: Dict[str, Any] = {"error": message, "reason": reason}
        body.update(extra)
        return _json(body, status)

    def _resume_offset(self, upload_id: str) -> Optional[int]:
        """The durable offset for a session, or ``None`` when it is already gone/unknown."""
        if not upload_id:
            return None
        try:
            return self.uploads.status(upload_id).offset
        except Exception:  # noqa: BLE001 - a missing session must not mask the abort itself
            return None

    def _client_upload_abort(
        self, upload_id: str, exc: BaseException, offset: Optional[int] = None,
        *, device_id: str = "",
    ) -> web.Response:
        """A client that drops mid-body is an interrupted upload, not a server fault (G-393).

        ``await request.read()`` raises ``ConnectionResetError`` when the phone walks away in the
        middle of a body; aiohttp's default handler would turn that into a 500 and log it at ERROR
        (measured 2026-11-24: 3039 times in six hours), which buries the real failures. Classify it
        like every other transport failure, count it by reason, and log at INFO so the ERROR channel
        stays about server faults. The 499 answers a client that did not in fact die.

        M-464: when the session is known, the reply also carries ``offset`` — the durable breakpoint
        — so a resuming client need not spend another round-trip querying it while the link is flaky.
        And when the abort coincides with a supersede of this install's link, the reason is
        ``chain_superseded`` (not ``packet_loss``) so the phone can say 「链路被新连接顶替」.
        """
        superseded = self._recent_supersede(device_id)
        reason, _message = resume.classify_failure(exc=exc, superseded=superseded)
        self.upload_aborts[reason] = self.upload_aborts.get(reason, 0) + 1
        logger.info("upload interrupted by client: upload_id=%s reason=%s offset=%s (%s)",
                    upload_id or "-", reason, offset if offset is not None else "-",
                    type(exc).__name__)
        body: Dict[str, Any] = {"error": "upload interrupted", "reason": reason}
        if offset is not None:
            body["offset"] = offset
        return _json(body, 499)

    async def handle_media_upload(self, request: web.Request) -> web.Response:
        """Store one whole-body upload and return its id.

        This is the legacy one-shot path (A-377 H4): every 0.7.x client and the node still use it,
        so it must keep working unchanged. Large files on a congested link go through
        ``/api/v1/media/session`` instead, which resumes from a byte offset.

        Media goes through the server on purpose (PLAN.md: relayed, P2P is optional and not
        on the main path): the node may sit behind NAT, and a share link must keep working
        after the phone is gone.

        Both tokens are accepted: the app uploads what the user picked, and the **node** uploads
        what the agent produced (report §9-3 — a generated report or screenshot had no way to reach
        the phone). Same dedupe, same size ceiling, same store.
        """
        # Any authenticated app identity (device HMAC or the legacy shared token) may upload, plus
        # a node that produced a file. This used to compare against the shared app token alone —
        # which every 0.4.28+ client stopped sending (it authenticates as `d_<id>.<secret>`), so the
        # phone's photos were answered 401 and the App showed "发送失败" (reported 2026-10-28).
        identity = await self._app_identity(request)
        if identity is None and await self._node_identity(request) is None:
            return self._media_fail(401, "unauthorized", "unauthorized")
        try:
            body = await request.read()
        except _CLIENT_ABORT_ERRORS as exc:
            return self._client_upload_abort(
                "", exc, device_id=str((identity or {}).get("device_id") or ""))
        if not body:
            return self._media_fail(400, "bad_request", "empty upload")
        if len(body) > self.settings.max_body_bytes:
            return self._media_fail(413, "too_large",
                                    f"too large (>{self.settings.max_body_bytes} bytes)")
        declared = (request.headers.get("Content-Type") or "").split(";")[0].strip()
        # 头里只能放 ASCII：客户端把文件名百分号编码后再传（中文名直接进头会被 OkHttp 拒掉，
        # 报 "Unexpected char 0x5ba3 at 10 in X-Filename value"）。这里解开，兼容旧的 ASCII 名。
        wanted_name = unquote((request.headers.get("X-Filename") or "").strip())
        content_type = _resolve_content_type(declared, wanted_name, body)

        # The hash is both the integrity proof and the dedup key: a client that claims one but
        # sends different bytes is rejected, and content already stored is not written again.
        digest = hashlib.sha256(body).hexdigest()
        claimed = (request.headers.get("X-SHA256") or "").strip().lower()
        if claimed and claimed != digest:
            return self._media_fail(409, "integrity", "sha256 mismatch", computed=digest)
        return await self._store_media(request, body, content_type, wanted_name, digest)

    async def _store_media(
        self, request: web.Request, body: bytes, content_type: str, wanted_name: str,
        digest: str = "",
    ) -> web.Response:
        """Dedupe + store bytes; shared by the whole-body and resumable completion paths (A-377)."""
        if not digest:
            digest = hashlib.sha256(body).hexdigest()
        existing = await self.store.media_by_hash(digest)
        if existing and not _media_file_exists(existing["media_id"]):
            # The row outlived its file (a pruning mistake, a restore, a dir move). Dedupe would keep
            # handing out a dead id, so drop the row and store the bytes again - the client's upload is
            # the only copy that can repair this link.
            logger.warning("stale media hash row: %s -> %s has no file; re-storing",
                           digest[:12], existing["media_id"])
            await self.store.media_forget_hash(digest)
            existing = None
        if existing:
            # Byte-identical content already lives here (the client usually knows via
            # /media/check and skips the upload entirely; this is the belt for the client
            # that uploaded anyway, and for two devices racing the same new file).
            logger.info("media dedup hit: %s -> %s (%d bytes)", digest[:12], existing["media_id"], len(body))
            _upgrade_stored_type(existing["media_id"], content_type)
            return _json({
                "ok": True, "media_id": existing["media_id"], "bytes": len(body),
                "content_type": _stored_type(existing["media_id"], content_type), "sha256": digest,
                "deduped": True,
                "url": self._signed_media_url(request, existing["media_id"]),
            })

        suffix = _MEDIA_SUFFIX.get(content_type) or _clean_suffix(wanted_name) or ".bin"
        media_id = secrets.token_urlsafe(18)
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        path = MEDIA_DIR / f"{media_id}{suffix}"
        path.write_bytes(body)
        await self.store.media_record_hash(digest, media_id, len(body))
        if wanted_name:
            # Keep only the base name; the id stays the identity, this is just a download hint.
            safe = "".join(c for c in wanted_name.replace("\\", "/").split("/")[-1] if c.isprintable())
            if safe:
                path.with_suffix(".name").write_text(safe[:120])
        logger.info("media stored: %s (%d bytes, %s)", media_id, len(body), content_type)
        return _json({
            "ok": True, "media_id": media_id, "bytes": len(body),
            "content_type": content_type, "sha256": digest, "deduped": False,
            "url": self._signed_media_url(request, media_id),
        })

    # ------------------------------------------------------- resumable upload (A-377)

    async def handle_media_session_begin(self, request: web.Request) -> web.Response:
        """Open a resumable upload: answer the byte offset to continue from.

        The client hashes the file first and asks here; if a previous attempt died at 30% the
        answer is ``offset == 0.3 * total`` and only the remaining 70% crosses the link.
        """
        if await self._app_identity(request) is None and await self._node_identity(request) is None:
            return self._media_fail(401, "unauthorized", "unauthorized")
        try:
            body = await request.json()
        except Exception:
            return self._media_fail(400, "bad_request", "invalid json")
        sha = str(body.get("sha256") or "").strip().lower()
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            return self._media_fail(400, "bad_request", "sha256 must be 64 lowercase hex chars")
        try:
            total = int(body.get("total"))
        except (TypeError, ValueError):
            return self._media_fail(400, "bad_request", "total (bytes) required")
        name = unquote(str(body.get("name") or "").strip())
        content_type = str(body.get("content_type") or "").strip()
        try:
            sess = self.uploads.begin(sha256=sha, total=total, name=name, content_type=content_type)
        except resume.TooLarge as exc:
            return self._media_fail(413, "too_large", str(exc), limit=exc.limit)
        except resume.ResumableError as exc:
            return self._media_fail(400, "bad_request", str(exc))
        logger.info("upload session begin: %s offset=%d/%d", sess.upload_id, sess.offset, sess.total)
        return _json(sess.as_dict())

    async def handle_media_session_status(self, request: web.Request) -> web.Response:
        """How far did this upload get? The client asks before resuming after a drop."""
        if await self._app_identity(request) is None and await self._node_identity(request) is None:
            return self._media_fail(401, "unauthorized", "unauthorized")
        try:
            sess = self.uploads.status(request.match_info.get("upload_id", ""))
        except resume.UnknownSession:
            return self._media_fail(404, "unknown_session", "unknown upload_id")
        return _json(sess.as_dict())

    async def handle_media_session_append(self, request: web.Request) -> web.Response:
        """Store one chunk; when the last byte lands, finish exactly like the legacy upload."""
        identity = await self._app_identity(request)
        if identity is None and await self._node_identity(request) is None:
            return self._media_fail(401, "unauthorized", "unauthorized")
        device_id = str((identity or {}).get("device_id") or "")
        upload_id = request.match_info.get("upload_id", "")
        raw_offset = request.headers.get("X-Offset")
        try:
            offset = int(raw_offset) if raw_offset else 0
        except ValueError:
            return self._media_fail(400, "bad_offset", "X-Offset must be an integer")
        # Content-Range is the standard spelling; X-Offset is the simple one the phone uses.
        cr = request.headers.get("Content-Range")
        if cr:
            m = re.match(r"bytes\s+(\d+)-(\d+)/", cr.strip())
            if m:
                offset = int(m.group(1))
        try:
            data = await request.read()
        except _CLIENT_ABORT_ERRORS as exc:
            # The phone tore the socket down mid-chunk (A-391 #3): an interrupted upload, not a
            # gateway fault. The client resumes from the offset it already reached — which the
            # reply now carries (M-464), so it need not spend another query while the link is cut.
            return self._client_upload_abort(upload_id, exc, self._resume_offset(upload_id),
                                              device_id=device_id)
        if len(data) > resume.MAX_CHUNK_BYTES:
            return self._media_fail(413, "too_large", "chunk too large")
        try:
            sess = self.uploads.append(upload_id, offset, data)
        except resume.UnknownSession:
            return self._media_fail(404, "unknown_session", "unknown upload_id")
        except resume.OffsetConflict as exc:
            return self._media_fail(409, "offset_conflict", str(exc), offset=exc.offset)
        except resume.IntegrityError as exc:
            return self._media_fail(409, "integrity", str(exc))
        if sess.completed:
            # The file already finished and was stored (the final ACK was lost). Hand back the same
            # media_id instead of re-assembling — the append above was a no-op (idempotent, M-464).
            return _json({"upload_id": upload_id, "offset": sess.total, "total": sess.total,
                          "received": sess.received, "done": True, "media_id": sess.media_id})
        if not sess.done:
            return _json({"upload_id": upload_id, "offset": sess.offset, "total": sess.total,
                          "received": sess.received, "done": False})
        try:
            part, digest, sess = self.uploads.finish(upload_id)
        except resume.IntegrityError as exc:
            return self._media_fail(409, "integrity", str(exc))
        body = part.read_bytes()
        content_type = _resolve_content_type(sess.content_type, sess.name, body)
        logger.info("upload session done: %s (%d bytes, received=%d, ratio=%.3f)",
                    upload_id, len(body), sess.received, sess.received / max(1, sess.total))
        resp = await self._store_media(request, body, content_type, sess.name, digest)
        # Keep the session (tiny done.json, no part body) for its TTL so a retry of the last chunk
        # or a re-begin gets the same media_id back; the sweep reclaims it like any finished upload.
        try:
            media_id = str(json.loads(resp.body).get("media_id") or "")
        except Exception:  # noqa: BLE001 - a malformed store response must not lose the upload
            media_id = ""
        self.uploads.mark_completed(upload_id, media_id)
        return resp

    def _signed_media_url(self, request: web.Request, media_id: str, ttl_s: int = media_sign.DEFAULT_TTL_S) -> str:
        """`/m/<id>?exp=…&sig=…` — the only form the download route accepts."""
        exp, sig = media_sign.sign(media_id, ttl_s)
        return f"{_public_origin(request, self.settings)}/m/{media_id}?exp={exp}&sig={sig}"

    async def handle_media_url(self, request: web.Request) -> web.Response:
        """Re-sign an existing media id for a client whose link has expired.

        Images live in old messages forever; their links last 24h. Rather than a long-lived
        fallback (which is the leak we are closing), the App asks for a fresh one when a load
        fails — this is that endpoint.
        """
        # Nodes re-sign too: a replayed backlog attachment is older than the 24h grant, and the
        # node is the one that has to fetch it.
        if await self._app_identity(request) is None and await self._node_identity(request) is None:
            return self._media_fail(401, "unauthorized", "unauthorized")
        media_id = (request.query.get("media_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", media_id):
            return self._media_fail(400, "bad_request", "bad media_id")
        if not _media_file_exists(media_id):
            return self._media_fail(404, "unknown_session", "unknown media_id")
        exp, sig = media_sign.sign(media_id)
        return _json({
            "media_id": media_id,
            "url": f"{_public_origin(request, self.settings)}/m/{media_id}?exp={exp}&sig={sig}",
            "expires_at": exp,
        })

    async def handle_media_download(self, request: web.Request) -> web.StreamResponse:
        """Tokenless by design: the id is unguessable and the link is what the user shared.

        Bind it to the same 48h window as share pages would need bookkeeping; media is
        deleted by the retention sweep instead (see README).
        """
        media_id = request.match_info.get("media_id", "")
        # A whole-token match, not a character check. The previous form was
        #   not media_id or "/" in media_id or not media_id.isalnum() and "-" not in ...
        # where `and` binds tighter than `or`: any id containing "-" or "_" skipped the rest of
        # the condition entirely, so `GET /m/-*` globbed the media directory and served another
        # file (measured 2026-10-28: 200, 5652 B). Uploaded ids are secrets.token_urlsafe
        # (base64url), so this charset is exactly what a real id can contain.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", media_id or ""):
            return web.Response(status=400, text="bad id")
        # Signed links only (owner decision 2026-10-28): a bare /m/<id> answered anyone who had the
        # URL, forever. 24h window, no unsigned fallback.
        try:
            ok = media_sign.verify(media_id, request.query.get("exp", ""), request.query.get("sig", ""))
        except RuntimeError as exc:
            logger.error("media signing key missing: %s", exc)
            return web.Response(status=503, text="media links are not configured")
        if not ok:
            # Strict by default. The only reason to run non-strict is a client fleet that predates
            # signed links: flipping it off is a deploy-order decision, not a security one, and it
            # must be turned back on as soon as the last client can re-sign.
            if (os.environ.get("HERMESLINK_MEDIA_STRICT", "1") or "1").strip() == "1":
                return web.Response(status=403, text="link expired or unsigned — ask the app for a fresh one")
            logger.warning("unsigned media link served (HERMESLINK_MEDIA_STRICT=0): %s", media_id)
        for path in MEDIA_DIR.glob(f"{media_id}.*"):
            if path.suffix == ".name":
                continue
            # Browsers save without an extension when Content-Disposition is absent — the APK
            # arrived as an extensionless blob. Prefer the name given at upload time.
            name_file = path.with_suffix(".name")
            filename = (
                name_file.read_text().strip()
                if name_file.exists()
                else f"hermeslink-{media_id}{path.suffix}"
            )
            ctype = _MEDIA_TYPE.get(path.suffix.lower()) or "application/octet-stream"
            # A picture the user taps is meant to be SEEN. Forcing "attachment" made every media
            # link download a file instead of opening (owner: "the link will not open"), so only
            # the types a browser cannot render natively stay attachments.
            inline = ctype.startswith(("image/", "video/", "audio/")) or ctype in (
                "application/pdf", "text/plain",
            )
            headers = {
                "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{filename}"',
                "Content-Type": ctype,
                # Content-addressed: the id is derived from the bytes and never reused, so the body for
                # this URL cannot change. `no-store` made the App re-download every picture on every
                # open (measured: two views, two fetches, and Coil's disk cache stayed empty), which on
                # a thin link also pushed 2 MB pictures past the read timeout.
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
                # Telling the client resume is possible is what lets a download that dies at 70% pick
                # up at 70% instead of restarting (A-377, the download half of the story).
                "Accept-Ranges": "bytes",
            }
            total = path.stat().st_size
            try:
                span = resume.parse_range(request.headers.get("Range", ""), total)
            except ValueError:
                return web.Response(
                    status=416, text="range not satisfiable",
                    headers={"Content-Range": f"bytes */{total}", "Accept-Ranges": "bytes"},
                )
            if span is None:
                return web.FileResponse(path, headers=headers)
            start, end = span  # end is exclusive
            part_headers = {
                **headers,
                "Content-Range": f"bytes {start}-{end - 1}/{total}",
                "Content-Length": str(end - start),
            }
            resp = web.StreamResponse(status=206, headers=part_headers)
            await resp.prepare(request)
            remaining = end - start
            with path.open("rb") as fh:
                fh.seek(start)
                while remaining > 0:
                    block = fh.read(min(256 * 1024, remaining))
                    if not block:
                        break
                    await resp.write(block)
                    remaining -= len(block)
            await resp.write_eof()
            return resp
        return web.Response(status=404, text="not found")

    async def handle_create_share(self, request: web.Request) -> web.Response:
        """Create a read-only share link for a slice of one conversation (agreed design: the
        user selects the range, the link is tokenless, it expires in 48h, and nothing is
        redacted automatically — the owner decides what to share)."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        profile = str(body.get("profile") or "").strip()
        node_id = str(body.get("node") or "").strip()
        if not profile or not node_id:
            return _json({"error": "node and profile required"}, 400)

        # Two ways to choose scope: an explicit list (what the App sends once the user ticks
        # messages) or a contiguous range (kept for older clients and scripts).
        seqs: List[int] = []
        raw_seqs = body.get("seqs")
        if isinstance(raw_seqs, list):
            try:
                seqs = sorted({int(v) for v in raw_seqs})
            except (TypeError, ValueError):
                return _json({"error": "seqs must be integers"}, 400)
        if seqs:
            seq_from, seq_to = seqs[0], seqs[-1]
        else:
            try:
                seq_from = int(body.get("seq_from"))
                seq_to = int(body.get("seq_to", seq_from))
            except (TypeError, ValueError):
                return _json({"error": "seqs, or seq_from/seq_to, required"}, 400)
            if seq_to < seq_from:
                seq_from, seq_to = seq_to, seq_from

        info = await self.store.add_share(
            node_id, profile, seq_from, seq_to, seqs=seqs or None
        )
        if info["count"] == 0:
            return _json({"error": "no messages in that range"}, 404)
        url = f"{_public_origin(request, self.settings)}/s/{info['share_id']}"
        logger.info("share created: %s (%d msgs, profile=%s)", info["share_id"], info["count"], profile)
        return _json({"ok": True, "url": url, **info})

    async def handle_share_page(self, request: web.Request) -> web.Response:
        """The public page. No token, no API, no script — a plain read-only document."""
        share_id = request.match_info.get("share_id", "")
        share = await self.store.get_share(share_id)
        if share is None:
            return web.Response(
                text=_SHARE_GONE_HTML, content_type="text/html", status=404
            )
        rows = share["payload"]
        parts = [
            "<!doctype html><meta charset=utf-8>",
            "<meta name=robots content=noindex>",
            "<meta name=viewport content='width=device-width,initial-scale=1'>",
            "<title>HermesLink share</title>",
            _SHARE_CSS,
            f"<div class=meta>{html.escape(share['profile'])} · "
            f"{len(rows)} messages · expires {share['expires_at']:%Y-%m-%d %H:%M} UTC</div>",
        ]
        for row in rows:
            text = row.get("text") or ""
            media = row.get("media")
            side = "app" if row.get("direction") == "app" else "node"
            deleted = bool((row.get("meta") or {}).get("deleted"))
            if deleted:
                # §13-① C: the row stays, the content does not — a delete, not a withdraw.
                inner = '<span class="deleted">这条消息已删除</span>'
            else:
                if side == "app":
                    # Verbatim, like the client: text the user typed is not formatting, but a bare URL
                    # they typed still opens (link recognition, not Markdown).
                    inner = markdown.linkify(html.escape(text)).replace("\n", "<br>")
                else:
                    inner = markdown.render(text)
                # §13-① A: the quote header, when the parent is also in the share.
                inner = _share_quote(row, rows, share["profile"]) + inner
                # §9-3: multiple attachments — pictures as a grid, files as tappable rows.
                atts = row.get("attachments") or []
                if atts:
                    # The stored uri is a link that expired within a day; the page is rendered now,
                    # so sign now.
                    signed = []
                    for a in atts:
                        a = dict(a)
                        mid = str(a.get("media_id") or "")
                        if mid:
                            a["uri"] = self._signed_media_url(request, mid)
                        signed.append(a)
                    inner += _attachments_html(signed)
                elif media:
                    mid = _media_id_from_url(str(media))
                    src = self._signed_media_url(request, mid) if mid else str(media)
                    inner += f"<img src='{html.escape(src)}' alt='attachment'>"
            parts.append(f"<div class='m {side}'>{inner}</div>")
        return web.Response(text="".join(parts), content_type="text/html")

    async def handle_audit(self, request: web.Request) -> web.Response:
        """Audit log for the app: tool name, args, result summary — never full output."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        since_seq, bad = _query_int(request, "since_seq", 0, lo=0)
        if bad is not None:
            return bad
        limit, bad = _query_int(request, "limit", 100, lo=1, hi=500)
        if bad is not None:
            return bad
        profile = (request.query.get("profile") or "").strip() or None
        node = (request.query.get("node") or "").strip() or None
        rows = await self.store.audit_history(since_seq, limit, profile, node)
        return _json({"since_seq": since_seq, "entries": rows})

    # ------------------------------------------------------------- handoff config
    def _handoff_path(self):
        return Path(os.environ.get(
            "HERMESLINK_HANDOFF_CONFIG",
            str(Path.home() / ".hermes" / "hermeslink-handoff.json"),
        ))

    def _read_handoff(self) -> Dict[str, Any]:
        try:
            return json.loads(self._handoff_path().read_text())
        except Exception:
            return {"enabled": False, "models": {}}

    async def handle_handoff_get(self, request: web.Request) -> web.Response:
        """Smart-handoff settings.

        Server-side on purpose: the switch decides what the node does to its own session, so it
        cannot live in one phone's encrypted preferences — a second device (or a reinstall) must
        see the same state.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        return _json(self._read_handoff())

    async def handle_handoff_put(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        enabled = bool(body.get("enabled"))
        raw_models = body.get("models") or {}
        models: Dict[str, str] = {}
        if isinstance(raw_models, dict):
            for node, model in raw_models.items():
                node_s, model_s = str(node).strip(), str(model).strip()
                if node_s and model_s:
                    models[node_s] = model_s
        cfg = {"enabled": enabled, "models": models, "updated_at": int(time.time())}
        path = self._handoff_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1))
        tmp.chmod(0o600)
        tmp.replace(path)
        logger.info("handoff config updated: enabled=%s nodes=%d", enabled, len(models))
        # Every app client follows the change, not just the device that made it.
        await self.broadcast({"op": "handoff.config", **cfg})
        return _json(cfg)

    # ------------------------------------------------------------ handoff executor
    HANDOFF_WRITE_TIMEOUT_S = 600
    HANDOFF_MAX_CORRECTIONS = 2
    HANDOFF_CORRECTION_BACKOFF_S = 20

    async def _handoff_note(self, node_id: str, profile: str, step: str, note: str) -> None:
        """Progress for every device + lease refresh (a long write must not look abandoned)."""
        await self.store.touch_handoff(node_id, profile)
        await self.broadcast(
            {"op": "handoff.progress", "node": node_id, "profile": profile,
             "step": step, "note": note},
            profile=profile, node=node_id,
        )

    async def _handoff_say(self, node_id: str, profile: str, text: str) -> None:
        """Send one message to the node AS the owner, and echo it to the other devices."""
        stored = await self.store.add_app_message(
            node_id, profile, text, msg_id=f"handoff-{uuid.uuid4().hex[:12]}",
        )
        await self._deliver_to_node(node_id, stored["seq"], {
            "op": "deliver", "seq": stored["seq"], "msg_id": stored["msg_id"],
            "from": "owner", "target": {"profile": profile}, "text": text,
        })
        await self.broadcast({
            "op": "message", "profile": profile, "seq": stored["seq"], "direction": "app",
            "text": text, "kind": "message", "msg_id": stored["msg_id"], "node": node_id,
            "at": datetime.now(timezone.utc).isoformat(),
        }, profile=profile, node=node_id)

    def _handoff_ready_hook(self, node_id: str, profile: str, text: str) -> None:
        """Called for every node message: the document's completion line resolves the wait."""
        if "HANDOFF_READY" not in text:
            return
        key = (node_id, profile)
        event = self._handoff_ready.get(key)
        if event is None:
            return
        self._handoff_ready_text[key] = text
        event.set()

    async def _wait_handoff_ready(self, key, timeout_s: float) -> str:
        event = asyncio.Event()
        self._handoff_ready[key] = event
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout_s)
            return self._handoff_ready_text.get(key, "")
        except asyncio.TimeoutError:
            return ""
        finally:
            self._handoff_ready.pop(key, None)
            self._handoff_ready_text.pop(key, None)

    async def _run_handoff(self, node_id: str, profile: str, manual: bool = False) -> None:
        """Stop the turn, write the document, rotate the session, resume from it.

        Every step is broadcast as ``handoff.progress`` so any device can show where it is; the
        sequence keeps running when the phone that tapped it goes away, which is the whole point.
        """
        import re as _re

        key = (node_id, profile)
        started_at = time.time()
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        path = f"{HANDOFF_DIR}/{profile}-HANDOFF-{stamp}.md"
        try:
            await self._handoff_note(node_id, profile, "stopping", "正在停止 agent 当前工作…")
            link = self.hub.get(node_id)
            if link is not None:
                await link.send({"op": "stop", "target": {"profile": profile}})
            await asyncio.sleep(1.0)

            await self._handoff_note(node_id, profile, "writing", "正在让 agent 写交接文档…")
            await self._handoff_say(node_id, profile, _handoff_instruction(path, manual))

            text = await self._wait_handoff_ready(key, self.HANDOFF_WRITE_TIMEOUT_S)
            corrections = 0
            while True:
                reported = _re.search(r"HANDOFF_READY\s+(\S+)", text or "")
                # One run names exactly ONE path, so a bare `HANDOFF_READY` is enough: the echo's
                # path has been stripped in transit (2026-10-28) and the file lives on the node's
                # disk, which the gateway cannot stat when the node is remote.
                if "HANDOFF_READY" in (text or ""):
                    if not reported or reported.group(1) == path or reported.group(1).endswith(path.rsplit("/", 1)[-1]):
                        break
                # The completion line is transport-fragile: the channel has delivered
                # `HANDOFF_READY` with the path stripped (measured 2026-10-28 — the stored row was
                # 13 chars, which triggered a second, identical correction round). The document is
                # the ground truth: if the expected file exists and was written during this run,
                # accept it.
                if _handoff_file_ready(path, started_at):
                    logger.info("handoff ready by file presence: %s", path)
                    break
                if corrections >= self.HANDOFF_MAX_CORRECTIONS:
                    await self._handoff_abort(
                        node_id, profile,
                        f"agent 连续 {corrections + 1} 次写到别的路径"
                        f"（最后回报 {(reported.group(1) if reported else '空')}），已停止以免刷屏",
                    )
                    return
                corrections += 1
                await self._handoff_note(
                    node_id, profile, "writing",
                    f"agent 写了别的路径，正在要求它写到指定文件（第 {corrections} 次）…",
                )
                await asyncio.sleep(self.HANDOFF_CORRECTION_BACKOFF_S)
                await self._handoff_say(
                    node_id, profile,
                    f"交接文档必须写到这次的指定路径：{path}\n"
                    f"刚才的 {(reported.group(1) if reported else '路径')} 不算，请重写到指定路径，"
                    f"完成后最后一行只输出：HANDOFF_READY {path}",
                )
                text = await self._wait_handoff_ready(key, self.HANDOFF_WRITE_TIMEOUT_S)
                if not text:
                    await self._handoff_abort(node_id, profile, "等待交接文档超时")
                    return

            await self._handoff_note(node_id, profile, "rotating", "交接文档已就绪，正在开新会话…")
            await self._handoff_say(node_id, profile, "/new")
            await asyncio.sleep(3.0)
            stored = self._read_handoff().get("models") or {}
            # 键是 (node, profile) 复合键（#104）；老客户端只发裸 node 键时退回它，行为不变。
            spec = stored.get(f"{node_id}/{profile}") or stored.get(node_id, "")
            cmd = handoff_model_command(spec)
            if cmd:
                # 值可带 provider（`provider|model`）；裸值退回 `/model <id>`（#105/#87）。
                await self._handoff_say(node_id, profile, cmd)
                await asyncio.sleep(3.0)

            await self._handoff_note(node_id, profile, "resuming", "新会话已开，正在让它读交接文档…")
            await self._handoff_say(
                node_id, profile,
                f"读取交接文档 {path}，先用一句话复述当前目标和下一步，然后继续工作。",
            )
            await asyncio.sleep(2.0)
            await self._handoff_note(node_id, profile, "done", "交接完成")
            await self.store.resolve_handoff(node_id, profile)
            await self.broadcast({"op": "handoff.resolved", "node": node_id, "profile": profile},
                                 profile=profile, node=node_id)
            logger.info("handoff done: %s/%s", node_id, profile)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a sequence must never take the gateway down
            logger.exception("handoff failed: %s/%s", node_id, profile)
            await self._handoff_abort(node_id, profile, "交接序列异常，已停止")

    async def _handoff_abort(self, node_id: str, profile: str, reason: str) -> None:
        await self._handoff_note(node_id, profile, "aborted", f"交接中止：{reason}")
        await self.store.resolve_handoff(node_id, profile)
        await self.broadcast({"op": "handoff.resolved", "node": node_id, "profile": profile},
                             profile=profile, node=node_id)
        logger.warning("handoff aborted: %s/%s — %s", node_id, profile, reason)

    async def handle_handoff_start(self, request: web.Request) -> web.Response:
        """One device claims the pending handoff. The CAS is the whole point: only the device that
        flips pending->running may fire the write-document//new sequence. Every other device gets
        ``started=False`` and must switch its banner to "handled on another device" instead of
        letting the user click 立即交接 again.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        profile = str(body.get("profile") or "").strip()
        if not profile:
            return _json({"error": "profile required"}, 400)
        node_id, err = await self._node_for(profile, str(body.get("node") or "").strip())
        if err:
            return _json({"error": err}, 409)
        # 「立即交接」是用户主动发起，**不该**要求先有上下文告警 —— 那是智能交接的触发条件
        # （owner 2026-11-02：主动权在用户手里，只要这一对没在跑，点了就该交接）。
        # 主动发起时先把这一对置为 pending，再走同一个 CAS：两台设备同时点，仍然只有一台抢到。
        if bool(body.get("manual")):
            await self.store.mark_handoff_pending(node_id, profile)
        started = await self.store.start_handoff(node_id, profile)
        if not started:
            # "抢输"有两种完全不同的真相，界面上必须分开说：
            #   * 另一台设备正在跑（running）→ 用户什么都不用做，等它跑完；
            #   * 这个会话**根本没有待交接**（resolved / 从来没 pending）→ 说明点错了地方，
            #     以前两种情况都只回 started=false，界面一律显示"交接已在其他端处理"
            #     （owner 2026-11-02 实测：在详情页点了立即交接，看到"已在其他端处理"，
            #     聊天里却一条交接消息都没有 —— 因为什么都没发生）。
            states = await self.store.handoff_states()
            current = states.get(f"{node_id}/{profile}")
            why = "no_pending" if current in (None, "resolved") else "claimed_elsewhere"
            logger.info("handoff claim refused: %s/%s why=%s state=%s", node_id, profile, why, current)
            return _json({"started": False, "why": why, "state": current})
        if started:
            key = (node_id, profile)
            task = self._handoff_tasks.get(key)
            if task is None or task.done():
                self._handoff_tasks[key] = asyncio.create_task(
                    self._run_handoff(node_id, profile, manual=bool(body.get("manual"))))
            await self.broadcast({"op": "handoff.running", "node": node_id, "profile": profile},
                                 profile=profile, node=node_id)
            logger.info("handoff claimed: %s/%s", node_id, profile)
        return _json({"started": started})

    async def handle_handoff_resolve(self, request: web.Request) -> web.Response:
        """The handoff finished (or the user dismissed the banner) — clear it on every device."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        profile = str(body.get("profile") or "").strip()
        if not profile:
            return _json({"error": "profile required"}, 400)
        node_id, err = await self._node_for(profile, str(body.get("node") or "").strip())
        if err:
            return _json({"error": err}, 409)
        await self.store.resolve_handoff(node_id, profile)
        await self.broadcast({"op": "handoff.resolved", "node": node_id, "profile": profile},
                             profile=profile, node=node_id)
        logger.info("handoff resolved: %s/%s", node_id, profile)
        return _json({"ok": True})

    async def handle_models(self, request: web.Request) -> web.Response:
        """Model catalogues reported by the nodes (App: per-node handoff config)."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        node = (request.query.get("node") or "").strip()
        if node:
            return _json({"node": node, **(self.node_models.get(node) or {"providers": []})})
        return _json({"nodes": self.node_models})

    #: 附件分桶的判据：扩展名优先于 MIME（`application/octet-stream` 不能把 .md 判出文档桶）。
    ATTACH_BUCKETS = {
        "image": {"jpg", "jpeg", "png", "gif", "webp", "heic", "bmp"},
        "video": {"mp4", "mov", "m4v", "webm", "mkv"},
        "archive": {"zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz"},
    }

    @classmethod
    def _attach_bucket(cls, name: str, mime: str = "") -> str:
        ext = str(name).rsplit(".", 1)[-1].lower() if "." in str(name) else ""
        for bucket, exts in cls.ATTACH_BUCKETS.items():
            if ext in exts:
                return bucket
        if mime.startswith("image/"):
            return "image"
        if mime.startswith("video/"):
            return "video"
        return "document"

    async def handle_chat_detail(self, request: web.Request) -> web.Response:
        """One chat's facts for the profile page: identity, link, model catalogue, attachment counts.

        Read-only aggregation on purpose: the page must not stitch three endpoints together, or the
        numbers show states from three different moments. Attachments are counted from the stored
        message rows (server truth), never from a client's cache directory — two clients counting
        their own cache would both be "right" and disagree.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        node = str(request.match_info.get("node") or "").strip()
        profile = str(request.match_info.get("profile") or "").strip()
        if not node or not profile:
            return _json({"error": "node and profile required"}, 400)
        if node not in await self.store.profile_nodes(profile):
            return _json({"error": "unknown node/profile pair"}, 404)

        link = self.hub.get(node)
        cat = self.node_models.get(node) or {}
        counts = await self._attachment_counts(node, profile)
        # 最近活动时间与未读游标来自同一张 contacts 视图 —— 页面要显示"最后一次活动"，而
        # hub 只知道此刻在不在线。同一份 store.contacts() 里取，不另写一条 SQL。
        row = next(
            (r for r in await self.store.contacts()
             if r["node_id"] == node and r["profile"] == profile),
            None,
        )
        # 组件版本在 nodes 表里（contacts 视图没有这两列）——单独取一行，别拿 contacts 行糊过去。
        node_row = next(
            (r for r in await self.store.list_nodes() if r["node_id"] == node),
            None,
        )
        return _json({
            "node": node,
            "profile": profile,
            "online": link is not None,
            # 详情页的「立即交接」是可点还是禁用，取决于这个会话此刻有没有待交接。把它放进
            # 详情响应里，页面打开时就拿到权威状态 —— 广播可能发生在**本设备订阅这一对之前**
            # （owner 2026-11-02：详情页说"没有待交接"，网关那边明明 pending）。
            "handoff_state": (row or {}).get("handoff_state"),
            "last_seen": (row or {}).get("last_active"),
            "last_seq": (row or {}).get("last_seq") or 0,
            "read_seq": (row or {}).get("read_seq") or 0,
            "model": {
                "providers": cat.get("providers") or [],
                "fetched_at": cat.get("at"),
            },
            # 组件版本：节点跑的 Hermes 与 HermesLink 插件。`plugin_expected` 是**仓库这一份**插件
            # 会报的版本号，两者不同就是"这台节点该升级插件了"——客户端据此给更新提示，不再靠人记。
            "versions": {
                "hermes": (node_row or {}).get("hermes_version") or "",
                "plugin": ((node_row or {}).get("plugin_version")
                           or (node_row or {}).get("agent_version") or ""),
                "plugin_expected": self._expected_plugin_version(),
            },
            "counts": {"attachments": counts},
        })

    async def _attachment_counts(self, node: str, profile: str) -> Dict[str, int]:
        out = {"image": 0, "video": 0, "document": 0, "archive": 0}
        async with self.store.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT attachments FROM messages WHERE node_id = $1 AND profile = $2"
                " AND attachments IS NOT NULL", node, profile,
            )
        for row in rows:
            atts = row["attachments"]
            if isinstance(atts, str):
                try:
                    atts = json.loads(atts)
                except (TypeError, ValueError):
                    continue
            for att in atts or []:
                if not isinstance(att, dict):
                    continue
                name = att.get("name") or att.get("uri") or att.get("media_id") or ""
                out[self._attach_bucket(str(name), str(att.get("type") or ""))] += 1
        return out


    ATTACH_BUCKET_NAMES = ("image", "video", "document", "archive")

    @staticmethod
    def _expected_plugin_version() -> str:
        """已下发批次里插件的版本号（A-424）。

        `plugin_expected` 以前实时哈希**开发主仓**里那份插件源码，于是任何 lane 合并都把期望值
        抬高一档、全节点立刻显示「可升级」——开发中间态被当成了「应该装上的版本」。现在读的是
        下发流程写的 expected 源（`~/.hermes/hermeslink-plugin-expected`，由
        `tools/deploy_plugin_all.sh` / `tools/sync-plugin.sh` 落盘）。没有下发记录时返回空串，
        客户端不会亮提示（「从没发过」不等于「落后」）。
        """
        try:
            return read_expected()
        except Exception:  # noqa: BLE001 - 版本号不该弄坏端点
            return ""

    async def handle_chat_attachments(self, request: web.Request) -> web.Response:
        """会话附件的一页（设计 S3）：按桶筛、seq 倒序、游标分页。

        桶判据与计数共用 `_attach_bucket` —— 计数说 77 张图，翻页就真的能翻到 77 张，
        两处各写一套判据时这两个数字必然在某天开始打架。

        游标是 `seq:index`（`附件在那一行里的序号`），不是裸 seq：一条消息带多个附件时，
        只按 seq 分页会在页边界上漏或重。
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        node = str(request.match_info.get("node") or "").strip()
        profile = str(request.match_info.get("profile") or "").strip()
        if not node or not profile:
            return _json({"error": "node and profile required"}, 400)
        if node not in await self.store.profile_nodes(profile):
            return _json({"error": "unknown node/profile pair"}, 404)
        bucket = request.query.get("bucket", "").strip()
        if bucket and bucket not in self.ATTACH_BUCKET_NAMES:
            return _json({"error": "unknown bucket"}, 400)
        # 畸形查询参数一律 400，不静默退回默认值：`?limit=abc` 拿到"看起来成功"的一页，
        # 客户端会以为翻页到底了（审计 query-int-validation 守的就是这条）。
        raw_limit = request.query.get("limit", "60")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return _json({"error": "bad limit"}, 400)
        if not 1 <= limit <= 200:
            return _json({"error": "bad limit"}, 400)
        before_seq: Optional[int] = None
        skip = 0
        raw_cursor = request.query.get("cursor", "").strip()
        if raw_cursor:
            head, _, tail = raw_cursor.partition(":")
            try:
                before_seq = int(head)
                skip = max(0, int(tail or "0"))
            except ValueError:
                return _json({"error": "bad cursor"}, 400)

        items, nxt = await self._attachment_page(node, profile, bucket, before_seq, skip, limit)
        return _json({
            "node": node, "profile": profile, "bucket": bucket or "all",
            "items": items, "next": nxt,
        })

    async def _attachment_page(
        self, node: str, profile: str, bucket: str,
        before_seq: Optional[int], skip: int, limit: int,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        items: List[Dict[str, Any]] = []
        cursor_seq = before_seq
        skip_idx = skip
        while len(items) < limit:
            rows = await self.store.attachments_batch(node, profile, cursor_seq, 200)
            if not rows:
                return items, None
            for row in rows:
                seq = int(row["seq"])
                atts = row["attachments"]
                if isinstance(atts, str):
                    try:
                        atts = json.loads(atts)
                    except (TypeError, ValueError):
                        continue
                for idx, att in enumerate(atts or []):
                    if not isinstance(att, dict):
                        continue
                    if cursor_seq is not None and seq == cursor_seq and idx < skip_idx:
                        continue
                    name = str(att.get("name") or att.get("uri") or "")
                    kind = self._attach_bucket(name, str(att.get("type") or att.get("mime") or ""))
                    if bucket and kind != bucket:
                        continue
                    at = row["created_at"]
                    items.append({
                        "seq": seq,
                        "index": idx,
                        "at": at.isoformat() if hasattr(at, "isoformat") else str(at),
                        "name": name,
                        "mime": att.get("mime") or att.get("type") or "",
                        "size": att.get("size"),
                        "sha256": att.get("sha256") or "",
                        "uri": att.get("uri") or "",
                        "bucket": kind,
                    })
                    if len(items) >= limit:
                        return items, f"{seq}:{idx + 1}"
            if len(rows) < 200:
                return items, None
            cursor_seq = int(rows[-1]["seq"])
            skip_idx = 0
        return items, None

    async def handle_meta_check(self, request: web.Request) -> web.Response:
        """Current meta for a batch of interactive rows (report F4).

        Mutable rows change exactly once, by broadcast. A device that missed that broadcast has
        no way back on its own: its cursor says "everything below is already mine". This is that
        way back — the client asks about the rows it still shows as unresolved whenever a chat is
        opened.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        seqs = [int(s) for s in (body.get("seqs") or []) if str(s).isdigit()][:200]
        if not seqs:
            return _json({"rows": []})
        return _json({"rows": await self.store.meta_by_seqs(seqs)})

    async def handle_history(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        profile = (request.query.get("profile") or "").strip()
        if not profile:
            return _json({"error": "profile required"}, 400)
        since_seq, bad = _query_int(request, "since_seq", 0, lo=0)
        if bad is not None:
            return bad
        limit, bad = _query_int(request, "limit", 100, lo=1, hi=500)
        if bad is not None:
            return bad
        # node is mandatory: profile names repeat across the swarm (every node has a
        # "default"), and a profile-only read merges those chats into one — the crosstalk bug.
        # Refuse loudly instead of serving a merged history.
        node_id = (request.query.get("node") or "").strip()
        if not node_id:
            return _json({"error": "node required"}, 400)
        # Backward cursor: "the page just older than this". Without it a client that starts on
        # the newest page can never reach the beginning of a long conversation.
        raw_before = (request.query.get("before_seq") or "").strip()
        before_seq = int(raw_before) if raw_before.isdigit() else None
        rows = await self.store.history(
            profile, since_seq, limit, node_id=node_id, before_seq=before_seq,
        )
        # `max_seq` lets a polling client tell "up to date" from "my cursor is ahead of the server"
        # without fetching the newest page to find out. Without it, every idle poll cost a 200-row
        # download (measured in the owner's diagnostics: 138 KB every 10s, forever).
        max_seq = await self.store.max_seq(node_id, profile)
        # `server_time` is free to include and it is the only clock the ordering can trust: the
        # client sorts its own pending bubbles with server-minus-device, and an offset learned once
        # at connect goes stale (owner: a message rendered ABOVE the reply that answered it).
        return _json({
            "profile": profile, "since_seq": since_seq, "max_seq": max_seq,
            "server_time": int(time.time() * 1000), "messages": rows,
        })

    # ------------------------------------------------------------- app -> node

    async def handle_app_send(self, request: web.Request) -> web.Response:
        """The app's only write path. The row is stored BEFORE any push attempt, so a node
        that is offline loses nothing — it drains the row on reconnect (``since_seq``)."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        try:
            body = await request.json()
        except Exception:
            return _json({"error": "invalid json"}, 400)
        text = str(body.get("text") or "").strip()
        profile = str(body.get("profile") or "").strip()
        media = str(body.get("media") or "").strip() or None

        # Message v2: ordered attachments. Each entry is {"media_id": ...} from the client's
        # earlier uploads (or dedup checks); the gateway resolves them to canonical
        # {"uri", "sha256"} pairs so the node never sees a client-supplied hash it cannot trust.
        raw_atts = body.get("attachments")
        attachments: List[Dict[str, Any]] = []
        if isinstance(raw_atts, list):
            if len(raw_atts) > 9:
                return _json({"error": "at most 9 attachments"}, 413)
            ids: List[str] = []
            for item in raw_atts:
                if not isinstance(item, dict):
                    return _json({"error": "attachment entries must be objects"}, 400)
                mid = str(item.get("media_id") or "").strip()
                if not mid:
                    return _json({"error": "attachment missing media_id"}, 400)
                ids.append(mid)
            # A media_id the server never issued is rejected: otherwise a client could attach
            # a URL-shaped string that 404s for everyone else in the conversation.
            known = await self.store.hashes_by_media_ids(ids)
            for mid in ids:
                if mid not in known:
                    return _json({"error": f"unknown media_id {mid!r}"}, 400)
            origin = _public_origin(request, self.settings)
            attachments = [
                {"media_id": mid, "uri": self._signed_media_url(request, mid), "sha256": known[mid],
                 **_media_meta(mid)}
                for mid in ids
            ]
            # The legacy single-media column mirrors the first attachment so old app builds
            # (which only render `media`) still show something.
            if media is None:
                media = attachments[0]["uri"]

        if (not text and not media and not attachments) or not profile:
            return _json({"error": "profile and (text or attachments) are required"}, 400)
        if len(text) > MAX_TEXT_LEN:
            return _json({"error": f"text too long (>{MAX_TEXT_LEN})"}, 413)

        requested_node = str(body.get("node") or "").strip()
        # 收藏夹（M-441）：合成的 (node, profile) 行可能还没建（懒建），先确保它在 nodes 里，
        # 否则 _resolve_target 会把它当"未知节点"。一次建好后 _favorites_ready 短路。
        if self._is_favorites(requested_node):
            await self._ensure_favorites()
        node_id, error = await self._resolve_target(requested_node, profile)
        if node_id is None:
            return _json({"error": error}, 409)

        # client_at = when the user pressed send (epoch ms). With the delayed-send model the seq
        # is assigned when the window expires, so display order has to come from the tap, not the
        # arrival (§9-2). Ignored if malformed — the client then falls back to server time.
        try:
            client_at_ms = int(body.get("client_at") or 0) or None
        except (TypeError, ValueError):
            client_at_ms = None
        stored = await self.store.add_app_message(
            node_id, profile, text,
            msg_id=str(body.get("msg_id") or "") or None,
            reply_to=str(body.get("reply_to") or "") or None,
            media=media,
            attachments=attachments or None,
            client_at_ms=client_at_ms,
        )
        # G-367 ③: an owner replying to a prose ask answers the decision it stands for. The reply
        # carries the ask's anchor in `reply_to`, so the linked decision is flipped here — the
        # chat answer now moves the row, not only a tap in the panel. Idempotent (pending-only).
        await self._flip_decision_on_reply(
            node_id=node_id, profile=profile,
            reply_to=str(body.get("reply_to") or "") or None, text=text)
        if self._is_favorites(node_id):
            # 收藏夹：消息已经落库，下面照常广播给订阅该会话的设备，但**绝不**投给任何节点。
            # 没有 deliver 帧就没有 agent turn，所以不建 run、不耗 token —— 这正是本单的硬要求
            # （owner 原话「不需要 llm 处理」）。delivered=True 是对的：内容已在权威库里，不存在
            # "排队等节点"这回事，客户端不该显示未送达。node_deliveries 按构造保持 0。
            self.favorites_stats["ingested"] += 1
            delivered = True
        else:
            # A duplicate that was already handed to the *current* link is not re-pushed (the node
            # has it). But a duplicate whose earlier hand-off died with a socket a reconnect was
            # closing MUST be pushed again: trusting "a duplicate already reached the node once"
            # was the in-flight loss — the first `deliver` went to the superseded socket (send
            # returned False), the retry was then suppressed, and the row stayed undelivered with
            # the App told "delivered" (M-463, owner's intermittent m1 sends).
            if stored["duplicate"] and self.hub.dispatched_on_current(node_id, stored["seq"]):
                delivered = self.hub.get(node_id) is not None
            else:
                delivered, _reason = await self._deliver_to_node(node_id, stored["seq"], {
                    "op": "deliver",
                    "seq": stored["seq"],
                    "msg_id": stored["msg_id"],
                    "from": str(body.get("from") or "owner"),
                    "from_name": str(body.get("from_name") or "owner"),
                    "target": {"profile": profile},
                    "text": text,
                    "media": media,
                    # The slim structure Hermes asked for: attachment URIs + server-verified hashes
                    # + the gateway's receive time — never the client's self-reported metadata.
                    "attachments": attachments or None,
                    "at": datetime.now(timezone.utc).isoformat(),
                })
        # Echo to the user's other devices: a message sent from the phone must appear on the
        # tablet without waiting for a cold start. The sender dedupes against its own outbox
        # row by seq; a duplicate (idempotent retry) does not echo twice, same as the node push.
        if not stored["duplicate"]:
            await self.broadcast({
                "op": "message", "profile": profile, "seq": stored["seq"], "direction": "app",
                "text": text, "kind": "message", "msg_id": stored["msg_id"],
                "reply_to": str(body.get("reply_to") or "") or None,
                "media": media, "attachments": attachments or None,
                "node": node_id, "at": datetime.now(timezone.utc).isoformat(),
                "client_at": stored.get("client_at_ms") or client_at_ms,
            }, profile=profile, node=node_id,
               exclude_client=str(body.get("client_id") or "").strip()[:64])
        return _json({
            "ok": True, "node": node_id, "profile": profile,
            "seq": stored["seq"], "msg_id": stored["msg_id"],
            # Echoed back so a client that lost its local row can still order it correctly.
            "client_at": stored.get("client_at_ms") or client_at_ms,
            "delivered": delivered, "duplicate": stored["duplicate"],
            "queued": not delivered and not stored["duplicate"],
        })

    async def _deliver_to_node(self, node_id: str, seq: int,
                               payload: Dict[str, Any]) -> tuple[bool, str]:
        """Hand one app `deliver` frame to the node's live link; never lose it on a supersede.

        The old call site resolved the link once and ``await link.send(...)`` — if a reconnect
        superseded that socket mid-write, the frame was dropped and the row stayed undelivered
        while the App was told "queued" and retried (M-463). Here a supersede detected under the
        write is retried **once on the current link**, so the dispatch moves to the new socket
        instead of dying with the old one. The reason is logged on the single delivery exit, so
        "it was our own supersede" is separable from a real write fault or an offline node.

        Returns ``(delivered, reason)`` with reason in ``delivered|offline|superseded|write_failed``.
        """
        for attempt in (1, 2):
            link = self.hub.get(node_id)
            if link is None:
                logger.info("dispatch node=%s seq=%s deferred: reason=offline", node_id, seq)
                return False, "offline"
            if await link.send(payload):
                self.hub.note_dispatched(node_id, seq)
                return True, "delivered"
            superseded = not self.hub.is_current(link)
            reason = "superseded" if superseded else "write_failed"
            logger.warning(
                "dispatch node=%s seq=%s failed: reason=%s (attempt %d/2)",
                node_id, seq, reason, attempt,
            )
            self.dispatch_failures[reason] = self.dispatch_failures.get(reason, 0) + 1
            # A supersede is not a node failure: the newer socket is already live, so hand the
            # frame to it. A plain write fault on a still-current link is reported, not retried
            # here (the store keeps the row and the reconnect drain or the client's retry covers).
            if superseded and attempt == 1:
                continue
            return False, reason
        return False, "superseded"

    async def _resolve_target(self, requested: str, profile: str = "") -> tuple[Optional[str], str]:
        """Which node this message is for.

        2026-10-30 的串台：客户端发来了一条**没有 node** 的消息，旧逻辑回退成
        `hub.any_online()` —— 于是"发给 devbox 的一句话"落到了恰好在线排第一的 node-1 上，
        另一个 agent 当真去做了一遍（实测 seq 30376 存在 node-1，同一句话 5 分钟后
        才又出现在 devbox 的 30382）。没写收件人的消息**不能猜**。

        现在的规则：点名就按点名（在线或已知即可）；没点名就按 profile 唯一确定
        （每个节点都有一个 `default`，所以 profile 往往不唯一），不唯一就 409 让调用方补，
        绝不挑一个"在线的"顶上。
        """
        if requested:
            if self.hub.get(requested) is not None:
                return requested, ""
            if requested in await self.store.known_nodes():
                return requested, ""  # stored now, drained when it reconnects
            return None, f"unknown node {requested!r}"
        logger.warning("app send without node; resolving by profile=%r", profile)
        if not profile:
            return None, "node required: this gateway serves several nodes"
        nodes = await self.store.profile_nodes(profile)
        if len(nodes) == 1:
            return nodes[0], ""
        if not nodes:
            return None, f"unknown profile {profile!r}"
        return None, f"ambiguous target: profile {profile!r} is served by {nodes}; name a node"

    # ---------------------------------------------------------------- app WS

    # The gateway's own close code for "a newer socket of this install took over": the App's dial
    # loop reconnects on any close except HTTP 401, so the code exists for the log, not for control.
    SUPERSEDED_CLOSE_CODE = 4409

    async def _retire_superseded_app_clients(self, client: AppClient) -> List[AppClient]:
        """Close the older sockets of the same install so one link handles the inbound frames.

        Keyed on ``(device_id, client_id)``: two *different* installs must both stay open (a phone
        and a tablet can share the legacy row, but never the client_id), and a client that sends no
        client_id is left alone rather than kicked on a guess.
        """
        if not client.device_id or not client.client_id:
            return []
        key = f"{client.device_id}|{client.client_id}"
        now = time.time()
        if len(self._supersede_times) > 200:
            # Keys are (device, install) — one per app install ever seen, so this only ever grows
            # with reinstalls. Drop the ones whose window has already closed.
            self._supersede_times = {
                k: v for k, v in self._supersede_times.items() if any(now - t < 60.0 for t in v)
            }
        recent = [t for t in self._supersede_times.get(key, []) if now - t < 60.0]
        if len(recent) >= 5:
            # Two live processes claim the same install and kick each other back and forth:
            # closing again turns it into a reconnect storm. So stop closing — but do NOT leave the
            # older links in the registry: `app_clients` is the fan-out recipient list, so leaving
            # them means every message is handed to two sockets of one install (measured 2026-11-04:
            # after the guard tripped 5 times, the emulator's install stayed at 2 registrations for
            # as long as the gateway lived — the storm stopped at 21:21 and the stale link never got
            # reaped, because nothing reconnects again to trigger a supersede).
            # Detach them from the registry without closing: fan-out goes to the newest only, and the
            # old socket dies when the peer finally drops it.
            detached = 0
            for other in list(self.app_clients):
                if other is client or other.closed:
                    continue
                if other.device_id == client.device_id and other.client_id == client.client_id:
                    self.app_clients.discard(other)
                    detached += 1
            self._supersede_times[key] = recent
            logger.error("app socket flap: install %s superseded %d times/60s — keeping newest only "
                         "(detached %d stale link(s) from fan-out, sockets left alone)",
                         client.client_id[:8], len(recent), detached)
            return []
        retired: List[AppClient] = []
        for other in list(self.app_clients):
            if other is client or other.closed:
                continue
            if other.device_id != client.device_id or other.client_id != client.client_id:
                continue
            self.app_clients.discard(other)
            other.stop_writer()
            retired.append(other)
            with contextlib.suppress(Exception):
                await other.ws.close(code=self.SUPERSEDED_CLOSE_CODE,
                                     message=b"superseded by a newer connection")
        if retired:
            recent.append(now)
            self._supersede_times[key] = recent
            logger.info("app socket superseded: install=%s device=%s — %d older link(s) closed",
                        client.client_id[:8], client.device_id, len(retired))
        return retired

    async def handle_app_ws(self, request: web.Request) -> web.StreamResponse:
        """The App's single WebSocket: it carries every contact's events over one link.

        Uplink ops: ``hello`` / ``subscribe`` / ``ping``. Downlink ops: ``hello.ack`` /
        ``message`` / ``audit`` / ``presence`` / ``pong``. Sending stays REST
        (``POST /api/v1/send``) — writes belong on the idempotent path, not on the socket.
        """
        candidate = _bearer(request)
        device_id = _device_id_from_bearer(candidate)
        device_row: Optional[Dict[str, Any]] = None
        if device_id:
            device_row = await self.store.device_by_id(device_id)
            if (device_row is None or device_row.get("kind") != "device"
                    or device_row.get("revoked_at") or not device_row.get("secret")):
                logger.warning("app link rejected: unknown or revoked device %s", device_id)
                return _json({"error": "unauthorized"}, 401)
        elif not _token_ok(candidate, self.settings.app_token):
            logger.warning("app link rejected: bad token")
            return _json({"error": "unauthorized"}, 401)

        # No WS-level heartbeat: through the Cloudflare tunnel the control-frame pings do not get a
        # pong back, so aiohttp closed healthy sockets every ~30-45s (measured: one client
        # re-helloing every 15-20s, each reconnect replaying history and rebuilding the chat). Both
        # ends now do an application-level `op=ping` / `op=pong` instead, which survives the proxy.
        ws = web.WebSocketResponse(heartbeat=None, max_msg_size=MAX_WS_MSG)
        await ws.prepare(request)
        client = AppClient(ws)
        # Who this socket is: a device proves possession of its secret with HMAC (the id in the
        # header is a lookup key, not a claim we believe); the legacy shared token is accepted as
        # itself and recorded as a `legacy` row.
        challenge: Optional[Dict[str, Any]] = None
        if device_id:
            challenge = {"nonce": secrets.token_urlsafe(18), "ts": int(time.time() * 1000)}
        else:
            legacy_id = _legacy_device_id(candidate)
            await self.store.touch_legacy_device(legacy_id, request.remote or "")
            client.device_id, client.device_kind = legacy_id, "legacy"
        # Raw TCP pipes multiplexed on this socket (see ops relay.*). One socket carries
        # everything: a second WebSocket from the phone proved unreliable on mobile networks.
        relays: Dict[int, asyncio.StreamWriter] = {}
        relay_tasks: Dict[int, asyncio.Task] = {}
        watchdog: Optional[asyncio.Task] = None
        try:
            if challenge:
                await client.send({"op": "auth.challenge", **challenge})
                watchdog = asyncio.create_task(self._close_unauthenticated(ws, client, 20))
            async for msg in ws:
                if msg.type == WSMsgType.ERROR:
                    break
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    frame = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(frame, dict):
                    continue
                op = str(frame.get("op") or "").strip().lower()
                if challenge and not client.device_id:
                    if op != "auth":
                        # Before the handshake nothing else is meaningful; hello sent too early is
                        # dropped here and re-sent by the client after auth.ok, so nothing is lost.
                        continue
                    if not self._verify_device_auth(frame, challenge, device_row):
                        logger.warning("app link: HMAC rejected for device %s", device_id)
                        await ws.close(code=4401, message=b"auth failed")
                        break
                    client.device_id, client.device_kind = device_id, "device"
                    # stale_seconds=0: a connection is the event we want recorded, not a read.
                    await self.store.touch_device(device_id, peer=request.remote or "", stale_seconds=0)
                    await client.send({"op": "auth.ok", "device_id": device_id})
                    continue
                try:
                    if op in ("hello", "subscribe"):
                        prev_pairs = set(client.subscriptions)
                        raw_profiles = frame.get("profiles") or []
                        # Subscriptions are {node, profile} objects. The pre-PR-2 format (a bare
                        # list of profile names) is REJECTED, not coerced: treating "default" as
                        # "every node's default" is exactly the crosstalk this change removes,
                        # and a client that never hears about the rejection keeps rendering
                        # other nodes' rows.
                        #
                        # `hello` seeds the set; `subscribe` unions it in — see
                        # `AppClient.apply_subscription_frame` for why a partial subscribe must not
                        # replace the pairs it does not repeat (M-808).
                        incoming = client.apply_subscription_frame(op, raw_profiles)
                        if incoming is None:
                            await client.send({
                                "op": "error", "fatal": True,
                                "error": "profiles must be objects: "
                                         '[{"node": "<node>", "profile": "<profile>"}]',
                            })
                            continue
                        since_seq = int(frame.get("since_seq") or 0)
                        client_id = str(frame.get("client_id") or "").strip()
                        if client_id:
                            client.client_id = client_id[:64]
                        # Only set when the client actually sends it, so a 0.1.62 client does not
                        # overwrite a version learned from a later hello with an empty string.
                        version = str(frame.get("app_version") or "").strip()
                        if version:
                            client.app_version = version[:32]
                        try:
                            build = int(frame.get("app_build") or 0)
                        except (TypeError, ValueError):
                            build = 0
                        if build > 0:
                            client.app_build = build
                        # Display-only fields for Settings → 设备. They never decide who this is;
                        # a spoofed model name only mislabels a row the user already paired.
                        if client.device_id:
                            await self.store.touch_device(
                                client.device_id,
                                peer=request.remote or "",
                                platform=str(frame.get("platform") or "").strip()[:32] or None,
                                model=str(frame.get("model") or "").strip()[:64] or None,
                                device_name=str(frame.get("device_name") or "").strip()[:64] or None,
                                os_version=str(frame.get("os_version") or "").strip()[:32] or None,
                                app_version=client.app_version or None,
                                app_build=client.app_build or None,
                                client_id=client.client_id or None,
                                stale_seconds=0,
                            )
                        if client.device_kind == "device" and client.client_id:
                            retired = await self.store.retire_same_install(
                                client.device_id, client.client_id)
                            for gone in retired:
                                logger.info("device %s retired: same install %s re-paired",
                                            gone, client.client_id[:8])
                                await self.broadcast({"op": "device.revoked", "device_id": gone})
                                for other in list(self.app_clients):
                                    if other.device_id == gone:
                                        other.stop_writer()
                                        with contextlib.suppress(Exception):
                                            await other.ws.close(code=4403, message=b"device revoked")
                        # One install, one socket. A reconnect can overlap the old connection: the
                        # phone notices silence after ~50 s, dials again, while the previous TCP is
                        # half-open on our side and never gets a write to fail on. Both then handle
                        # the same inbound frames — the owner saw two `receipt persist` / `cache
                        # write` lines for one message. The newest hello wins: retire the older
                        # socket for this (device, install) pair before registering the new one.
                        await self._retire_superseded_app_clients(client)
                        self.app_clients.add(client)
                        await client.send({
                            "op": "hello.ack", "protocol": PROTOCOL_VERSION,
                            "since_seq": since_seq,
                            "profiles": [
                                {"node": n, "profile": p}
                                for n, p in sorted(client.subscriptions)
                            ],
                            "nodes_online": self.hub.online(),
                            # Server clock, so a client whose clock drifts can still order its
                            # own messages correctly against agent replies (§9-2). Epoch ms.
                            "server_time": int(time.time() * 1000),
                        })
                        # Which device connected, from where in the log, and against which cursor:
                        # a phone that keeps re-helloing shows up here within seconds.
                        logger.info("app hello: cid=%s client=%s device=%s since_seq=%s subscriptions=%s version=%s build=%s",
                                    client.cid, (client.client_id or "-")[:8], (client.device_id or "-")[:12], since_seq,
                                    len(client.subscriptions),
                                    client.app_version or "?", client.app_build or "?")
                        # `hello` 回放全部订阅；`subscribe` **只回放这次新增的那几对**。
                        #
                        # 原来两者都走 `_replay_for_app(client, since_seq)`，而 subscribe 帧不带游标 →
                        # since_seq 恒为 0 → 每次联系人刷新都把 69 个会话各重放 50 条（实测：同一 socket
                        # 0.5 秒内两次 hello，第二次 since_seq=0）。整屏重组、live 帧被挤在后面，
                        # 这就是 owner 报的「聊天窗在狂刷」+「消息晚几秒才上屏」。
                        # 但协议承诺"订阅了就补历史"（app_ws_test 依赖它），所以不能一刀切掉：
                        # 只补新增的 pair，已订阅的不重复回放。
                        if op == "hello":
                            await self._replay_for_app(client, since_seq)
                        else:
                            added = sorted(client.subscriptions - prev_pairs)
                            if added:
                                await self._replay_for_app(client, since_seq, pairs=added)
                    elif op == "ping":
                        await client.send({"op": "pong"})
                    elif op == "runtime.get":
                        # issue #21: the App asks one node what model a chat is using. Forward to
                        # the node; the answer comes back as an `op=runtime` frame (handled in
                        # `_on_frame`) and fans out to every subscribed device — so one device's
                        # pull also refreshes the badge on the others.
                        node = str(frame.get("node") or "").strip()
                        profile = str(frame.get("profile") or "").strip()
                        if not profile:
                            continue
                        link = self.hub.get(node) if node else None
                        if link is None:
                            # A profile is unambiguous on a single-node home; resolve it the way
                            # the REST send path does.
                            link = self.hub.any_online()
                        if link is not None:
                            await link.send({"op": "runtime.get", "target": {"profile": profile}})
                    elif op == "relay.open":
                        rid = int(frame.get("id") or 0)
                        target = str(frame.get("target") or "").strip()
                        if rid <= 0:
                            continue
                        if target not in self.settings.relay_targets:
                            await client.send({
                                "op": "relay.error", "id": rid,
                                "error": f"target {target!r} is not allowed",
                            })
                            continue
                        host, _, port = target.rpartition(":")
                        try:
                            reader, writer = await asyncio.open_connection(host, int(port))
                        except Exception as exc:
                            await client.send({"op": "relay.error", "id": rid, "error": str(exc)})
                            continue
                        relays[rid] = writer
                        logger.info("relay(mux) open #%d -> %s", rid, target)

                        async def pump(rid: int = rid, reader=reader) -> None:
                            total = 0
                            try:
                                while True:
                                    chunk = await reader.read(8192)
                                    if not chunk:
                                        break
                                    total += len(chunk)
                                    await client.send({
                                        "op": "relay.data", "id": rid,
                                        "data": base64.b64encode(chunk).decode("ascii"),
                                    })
                            except Exception as exc:
                                logger.warning("relay(mux) #%d upstream failed: %s", rid, exc)
                            finally:
                                relays.pop(rid, None)
                                relay_tasks.pop(rid, None)
                                with contextlib.suppress(Exception):
                                    await client.send({"op": "relay.closed", "id": rid})
                                logger.info("relay(mux) closed #%d (%d bytes in)", rid, total)

                        relay_tasks[rid] = asyncio.create_task(pump())
                    elif op == "relay.data":
                        rid = int(frame.get("id") or 0)
                        writer = relays.get(rid)
                        if writer is None:
                            continue
                        raw = base64.b64decode(frame.get("data") or "")
                        logger.debug("relay(mux) #%d ← app %d bytes", rid, len(raw))
                        writer.write(raw)
                        await writer.drain()
                    elif op == "relay.close":
                        rid = int(frame.get("id") or 0)
                        writer = relays.pop(rid, None)
                        task = relay_tasks.pop(rid, None)
                        if task:
                            task.cancel()
                        if writer is not None:
                            with contextlib.suppress(Exception):
                                writer.close()
                    else:
                        logger.debug("app link: unhandled op=%r", op)
                except Exception:
                    logger.exception("app frame failed (op=%r); link kept", op)
        finally:
            client.stop_writer()
            if watchdog is not None:
                watchdog.cancel()
            self.app_clients.discard(client)
            for rid, task in list(relay_tasks.items()):
                task.cancel()
            for rid, writer in list(relays.items()):
                with contextlib.suppress(Exception):
                    writer.close()
            relays.clear()
            relay_tasks.clear()
            logger.info("app link closed (%d still connected, client=%s)",
                        len(self.app_clients), (client.client_id or "-")[:8])
        return ws

    async def _expire_due_approvals(self) -> int:
        """Flip approvals past Hermes' deadline and tell every device, before anyone reads counts.

        Runs at read time on the two endpoints that answer "what is pending" — no sweeper task,
        no second clock: the deadline itself came from the node.
        """
        try:
            rows = await self.store.expire_overdue_approvals()
        except Exception:
            logger.exception("expiring overdue approvals failed")
            return 0
        for row in rows:
            profile = row["profile"]
            row_meta = row.get("meta") or {}
            await self.broadcast({
                "op": "approval.resolved", "seq": row["seq"], "profile": profile,
                "node": row["node_id"], "card_id": str(row_meta.get("card_id") or ""),
                "session_key": str(row_meta.get("session_key") or ""),
                "choice": "timeout", "resolved": 0,
                "result_text": row_meta.get("result_text") or "",
            }, profile=profile, node=row["node_id"])
            await self.broadcast({
                "op": "message", "profile": profile, "seq": row["seq"],
                "direction": "node", "kind": "approval",
                "text": row.get("text") or "", "meta": row.get("meta"),
                "msg_id": row.get("msg_id"), "attachments": row.get("attachments"),
                "node": row["node_id"],
                "at": row["created_at"].isoformat() if row.get("created_at") else None,
            }, profile=profile, node=row["node_id"])
        if rows:
            logger.info("expired %d overdue approval(s) by node deadline", len(rows))
        return len(rows)

    async def _apply_approval_resolution(
        self, row: Dict[str, Any], pend_key: str,
        choice: str, resolved: int, result_text: str,
    ) -> None:
        """Persist one tap's outcome and tell every device — as a full row, not just an event.

        (report P0-8 + F7: the App needs the whole row to write through to its cache, and the
        row has to remember the result text or a re-entry shows an answered-but-empty card.)

        The card identity (node, card_id) rides on the event frame too: a device whose in-memory
        list does not hold this row yet must still heal its CACHED row, and doing that needs the
        node and the id, not just a profile name — which is how one device's tap left every other
        device with an unanswered card (#114).
        """
        await self.store.approval_mark_resolved(row["seq"], choice, resolved, result_text)
        # The approval card and its decision are one event: answering the card in the chat also
        # resolves the tracked decision (G-367 ③). No-op when no decision was filed for the card.
        await self.store.decide_decision_by_message_seq(row["seq"], choice, result_text)
        row_meta = row.get("meta") or {}
        card_id = str(row_meta.get("card_id") or "")
        await self.broadcast({
            "op": "approval.resolved", "seq": row["seq"], "profile": row["profile"],
            "node": row["node_id"], "card_id": card_id,
            "session_key": str(row_meta.get("session_key") or ""),
            "choice": choice, "resolved": resolved, "result_text": result_text,
        }, profile=row["profile"], node=row["node_id"])
        # Read THIS row back (by seq), not "the newest approval of this session": two live cards
        # of one session re-broadcast each other's state through the session route (#114/#116).
        fresh = await self.store.message_row_by_seq(row["seq"]) or {}
        await self.broadcast({
            "op": "message", "profile": row["profile"], "seq": row["seq"],
            "direction": "node", "kind": "approval",
            "text": fresh.get("text") or "",
            "meta": fresh.get("meta"),
            "msg_id": fresh.get("msg_id"),
            "attachments": fresh.get("attachments"),
            "node": row["node_id"],
            "at": (fresh.get("created_at").isoformat() if fresh.get("created_at") else None),
        }, profile=row["profile"], node=row["node_id"])
        self._pending_resolutions.pop(pend_key, None)

    async def _replay_for_app(self, client: AppClient, since_seq: int,
                              pairs: Optional[list] = None) -> None:
        """Drain what the App missed while its socket was down — one batch frame per
        (node, profile) pair.

        Two things used to make this the "first screen churns for half a minute" bug (report
        §8-④): the App's cursor was a process-memory variable (so it sent `since_seq=0` on every
        start and got the newest 200 per profile), and the gateway sent those rows as **one frame
        each**, so the client did a Room write, a full-list sort and a contact-row update per
        message. Now: the App persists its cursor, and each chat arrives as a single `replay`
        frame the client can apply in one transaction.

        The batch key is (node, profile), never the profile name alone: several nodes publish a
        profile called ``default``, and one merged batch per name *was* the crosstalk bug. The
        pairs replayed are exactly the client's subscriptions — an empty subscription list
        means no replay at all (PR-2: empty is a choice, not "everything").
        """
        try:
            for node_id, profile in (sorted(pairs) if pairs is not None
                                     else sorted(client.subscriptions)):
                rows = await self.store.history(
                    profile, since_seq, limit=REPLAY_LIMIT, node_id=node_id,
                )
                if not rows:
                    continue
                await client.send({
                    "op": "replay",
                    "node": node_id,
                    "profile": profile,
                    "count": len(rows),
                    # True means the gap was wider than the cap: the rest is still on the server
                    # and the chat's backward paging reaches it when the user scrolls up.
                    "more": len(rows) >= REPLAY_LIMIT,
                    "messages": [
                        {
                            "seq": row["seq"],
                            "direction": row["direction"],
                            "text": row["text"],
                            "kind": row["kind"],
                            "msg_id": row["msg_id"],
                            "reply_to": row["reply_to"],
                            "media": row["media"],
                            # Approval cards (meta) and multi-attachment messages (attachments)
                            # must survive replay: without them a card reload loses its buttons
                            # and a picture message its images.
                            "attachments": row.get("attachments"),
                            "meta": row.get("meta"),
                            "client_at": row.get("client_at_ms"),
                            "node": row["node_id"],
                            "at": row["created_at"].isoformat() if row["created_at"] else None,
                        }
                        for row in rows
                    ],
                })
                # Acceptance reading for §8-④: one line per profile per reconnect. Without it the
                # gateway side has no way to prove "cold start replayed one batch, not the newest
                # 200 rows re-fetched every poll" — the storm was invisible in the log.
                logger.info(
                    "app replay: client=%s node=%s profile=%s since_seq=%s rows=%d more=%s",
                    client.client_id, node_id, profile, since_seq, len(rows),
                    len(rows) >= REPLAY_LIMIT,
                )
        except Exception:
            logger.exception("app backlog replay failed")

    async def handle_app_version(self, request: web.Request) -> web.Response:
        """Latest published release, for the app's self-update badge.

        The manifest is a small JSON file written by app/tools/publish.sh — not a DB row,
        because the release tooling runs outside the gateway and a file is the simplest thing
        both sides can share without a migration. Missing file = nothing published yet.
        """
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        # `?platform=macos` etc. Unknown platforms fall back to android only because that is
        # the historical behaviour the shipped phone clients depend on; a fresh client always
        # sends its own platform.
        platform = (request.query.get("platform") or "android").strip().lower()
        path = self.settings.app_latest_files.get(platform, self.settings.app_latest_file)
        if not path.exists():
            return _json({"version_code": 0, "platform": platform})
        try:
            data = json.loads(path.read_text())
        except Exception as e:
            logger.error("app-version manifest unreadable: %s", e)
            return _json({"error": "manifest unreadable"}, 500)
        url = str(data.get("url") or "")
        # A relative media path only resolves against the gateway's public URL; publish.sh
        # normally stores the absolute one, so this is just the belt for the hand-edited case.
        if url and not url.startswith("http") and self.settings.public_url:
            url = self.settings.public_url + url
        # The manifest stores a link that was valid when it was published. Re-sign the media id
        # here so the badge never hands out an expired grant (and never a permanent one).
        # 主地址（直连）与备用地址（公网隧道）指向同一个 media，两个都要重签：
        # 直连端点是自签证书，某些环境下（打进 .app 之后）系统会在握手前就拒绝，
        # 那时客户端必须能退回隧道 —— 隧道走公信 CA，没有这个问题。
        pub = str(data.get("url_public") or "")
        if pub and self.settings.public_url and not pub.startswith("http"):
            pub = self.settings.public_url + pub
        m = re.search(r"/m/([A-Za-z0-9_-]{1,64})", url)
        if m:
            # 下载地址必须落在**这个客户端刚刚连上的那个 origin** 上。
            #
            # 原来签的是 manifest 里写死的 origin（直连 IP，自签证书）。手机上 directServer 为空时，
            # 客户端不会给这个 IP 配指纹，TLS 握手直接失败 —— 服务器日志里连一条请求都没有，
            # 界面上只有"下载失败"（owner 的 0.4.38 → 0.4.48 就是这么卡住的）。
            # 反过来说，客户端能请求到 /api/v1/app-version，就说明这个 origin 的可达性和证书它都接受，
            # 把下载链接放在同一个 origin 上，就不存在"连得上但下不动"。
            host = request.headers.get("X-Forwarded-Host") or request.host or ""
            proto = request.headers.get("X-Forwarded-Proto") or request.scheme or "https"
            origin = f"{proto}://{host}" if host else url.split("/m/", 1)[0]
            data["url"] = f"{origin}/m/{m.group(1)}?{media_sign.query(m.group(1))}"
        elif url:
            data["url"] = url
        if pub:
            mp = re.search(r"/m/([A-Za-z0-9_-]{1,64})", pub)
            if mp:
                base = pub.split("?", 1)[0]
                exp, sig = media_sign.sign(mp.group(1))
                data["url_public"] = f"{base}?exp={exp}&sig={sig}"
            else:
                data["url_public"] = pub
        # 增量补丁：与主包同一条规矩 —— 链接签在请求方 origin 上，客户端能取到清单就一定能下补丁。
        patch = data.get("patch")
        if isinstance(patch, dict):
            pu = str(patch.get("url") or "")
            mp = re.search(r"/m/([A-Za-z0-9_-]{1,64})", pu)
            if mp:
                head = pu.split("/m/", 1)[0] if pu.startswith("http") else origin
                exp2, sig2 = media_sign.sign(mp.group(1))
                patch["url"] = f"{head}/m/{mp.group(1)}?exp={exp2}&sig={sig2}"
        data["platform"] = platform
        self._normalize_release(data)
        if isinstance(data.get("debug"), dict):
            self._normalize_release(data["debug"])
        return _json(data)

    @staticmethod
    def _normalize_release(data: dict) -> None:
        """把两种历史字段名补齐成超集（协议见 `protocol/protocol.json` 的 `Release`）。

        两端各写一套是漂移的源头：Android 读 `version_code` + 整型 `published_at`，macOS 读
        `build` + `size` + `notes` + ISO 字符串。谁改一个字段，另一边就静默拿到 0/空串
        （macOS 的更新提示因此整块不出现，而不是报错）。

        这里不删任何旧键 —— 已装机的客户端必须继续能读 —— 只是补上别名并把时间统一成 ISO。
        """
        size = data.get("size")
        if size is None:
            size = data.get("bytes")
        if size is not None:
            try:
                value = int(size)
                data["size"] = data["bytes"] = value
            except (TypeError, ValueError):
                pass
        code = data.get("version_code")
        if code is None:
            code = data.get("build")
        if code is not None:
            try:
                value = int(code)
                data["version_code"] = data["build"] = value
            except (TypeError, ValueError):
                pass
        published = data.get("published_at")
        if isinstance(published, (int, float)):
            # 该文件顶部是 `from datetime import datetime, timezone`，这里只能直接用这两个名字
            data["published_at"] = datetime.fromtimestamp(published, timezone.utc).isoformat()



    # ------------------------------------------------------- mini-app runtime selftest

    async def handle_miniapp_selftest(self, request: web.Request) -> web.Response:
        """小程序 Bridge 的自检页：一次跑通 context / request / storage / toast。

        为什么放在网关而不是打进 App：同一份页面要能被五个端的宿主加载，判定标准才对得上；
        打进 App 就成了"只测 Android WebView"。
        """
        return web.Response(text=_MINIAPP_SELFTEST_HTML, content_type="text/html", charset="utf-8")

    async def handle_miniapp_page(self, request: web.Request) -> web.StreamResponse:
        """网页小程序：`<web_apps_dir>/<slug>/index.html` 原样下发。

        为什么放在网关而不是各端打包：同一份页面要给 Android / macOS / 未来的 iOS·Windows·Linux
        加载，打进客户端就成了"五份可能不同步的副本"。数据仍走页面里的 `hermeslink.request`，
        由宿主带上设备凭据 —— 页面本身不接触 token。

        slug 走严格白名单，路径解析后必须仍落在根目录内：这个端点从手机可达，
        路径穿越在这里等于把整个文件系统挂出去。
        """
        slug = (request.match_info.get("slug") or "").strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", slug):
            return _json({"error": "bad slug"}, 400)
        root = self.settings.web_apps_dir.resolve()
        path = (root / slug / "index.html").resolve()
        if root not in path.parents or not path.is_file():
            return _json({"error": f"web app {slug!r} not found"}, 404)
        body = path.read_bytes()
        # 短缓存：改一版立刻生效，又能让 WebView 的二次打开走本地副本。
        return web.Response(
            body=body,
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "public, max-age=60", "X-MiniApp-Slug": slug},
        )

    # ------------------------------------------------------- 小程序登记代理（G-417）
    # 节点自己托管的小程序页面要在网关上改两处：转发 unit 的 -L 与 nginx 的 host 映射。这些动作
    # 已由 ops/miniapp_registry.py（只绑 127.0.0.1:8892）封装好；本代理把「已认证节点」的请求
    # 转给它 —— 节点在网关上已有身份，而登记服务绝不能对外监听，所以只能由网关这台代触发。
    #
    # 三条固定路径各对应一个动作；请求体的 `node` 必须与调用者的节点身份一致（不能替别的节点登记）；
    # 登记服务的令牌由网关从文件读、放进 X-Registry-Token，节点既不发也不收；上游不可达/超时 503
    # 并把原因写进诊断，不静默吞掉。

    MINIAPP_REGISTRY_TIMEOUT_S = 30.0
    MINIAPP_REGISTRY_BODY_MAX = 64 * 1024

    async def handle_miniapp_register(self, request: web.Request) -> web.Response:
        """POST /api/v1/miniapp/register —— 节点自助登记一个页面的公开域名。"""
        identity = await self._node_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        return await self._miniapp_registry_proxy(request, identity, "register")

    async def handle_miniapp_unregister(self, request: web.Request) -> web.Response:
        """POST /api/v1/miniapp/unregister —— 撤掉本节点某个页面的公开域名。"""
        identity = await self._node_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        return await self._miniapp_registry_proxy(request, identity, "unregister")

    async def handle_miniapp_list(self, request: web.Request) -> web.Response:
        """POST /api/v1/miniapp/list —— 回显本节点当前的登记状态（只读，不改动）。"""
        identity = await self._node_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        return await self._miniapp_registry_proxy(request, identity, "list")

    async def _miniapp_registry_body(self, request: web.Request) -> dict:
        raw = await request.read()
        if len(raw) > self.MINIAPP_REGISTRY_BODY_MAX:
            raise ValueError("body too large")
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("body must be a JSON object")
        return data

    def _miniapp_registry_credential(self) -> str:
        """登记服务的本地令牌，只在网关侧读；值不打印、不进日志、不进响应。"""
        try:
            return self.settings.miniapp_registry_token_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    async def _miniapp_registry_proxy(
        self, request: web.Request, identity: tuple[str, str], action: str,
    ) -> web.Response:
        node_id = identity[0]
        if not node_id:
            # 共享节点令牌不绑定到某一台节点，"替谁登记"无从判定 —— 与消息回执同口径，拒。
            return _json({"error": "per-node credential required"}, 401)
        try:
            body = await self._miniapp_registry_body(request)
        except ValueError as exc:
            return _json({"error": f"bad request body: {exc}"}, 400)
        claimed = str(body.get("node") or "").strip()
        if not claimed:
            return _json({"error": "node is required"}, 400)
        if claimed != node_id:
            # 身份与自称不一致：不能借本节点的凭据替别的节点登记。
            logger.warning(
                "miniapp registry proxy refused: identity=%s claimed=%s action=%s",
                node_id, claimed, action,
            )
            return _json({"error": "node mismatch", "reason": "node_mismatch"}, 403)
        credential = self._miniapp_registry_credential()
        if not credential:
            logger.warning(
                "miniapp registry proxy: registry credential file %s missing or empty",
                self.settings.miniapp_registry_token_file,
            )
            return _json({"error": "registry not configured", "reason": "no_credential"}, 503)
        upstream = f"{self.settings.miniapp_registry_base}/{action}"
        timeout = aiohttp.ClientTimeout(total=self.MINIAPP_REGISTRY_TIMEOUT_S)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    upstream, json=body, headers={"X-Registry-Token": credential},
                ) as resp:
                    payload = await resp.read()
                    out = web.Response(body=payload, status=resp.status)
                    out.headers["Content-Type"] = resp.headers.get(
                        "Content-Type", "application/json; charset=utf-8")
                    return out
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            # 上游（本机登记服务）不可达/超时：503 并把原因写进读数与诊断，绝不静默吞掉。
            logger.warning(
                "miniapp registry proxy: upstream %s unavailable: %s: %s",
                upstream, type(exc).__name__, exc,
            )
            return _json({
                "error": "registry unavailable",
                "reason": "upstream_unreachable",
                "detail": f"{type(exc).__name__}: {exc}",
                "upstream": upstream,
                "ok": False,
            }, 503)

    async def handle_relay_targets(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        return _json({"targets": sorted(self.settings.relay_targets)})

    # --------------------------------------------------------------- TCP relay

    async def handle_relay_ws(self, request: web.Request) -> web.StreamResponse:
        """Raw byte pipe to an allow-listed host:port (PLAN.md: the SSH private key stays on
        the client; the server only moves bytes).

        The target allowlist is mandatory: without it this endpoint is an open TCP proxy from
        the phone into the LAN. Binary frames carry payload; text frames carry control JSON.
        """
        logger.info(
            "relay request: target=%r upgrade=%r ua=%s",
            request.query.get("target"), request.headers.get("Upgrade"),
            request.headers.get("User-Agent"),
        )
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        target = (request.query.get("target") or "").strip()
        allowed = self.settings.relay_targets
        if not allowed:
            return _json({"error": "relay disabled (HERMESLINK_RELAY_TARGETS is empty)"}, 403)
        if target not in allowed:
            logger.warning("relay refused: %r not in allowlist", target)
            return _json({"error": f"target {target!r} is not allowed"}, 403)

        host, _, port = target.rpartition(":")
        ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=MAX_WS_MSG)
        await ws.prepare(request)
        try:
            reader, writer = await asyncio.open_connection(host, int(port))
        except Exception as exc:
            logger.warning("relay connect failed to %s: %s", target, exc)
            await ws.send_str(json.dumps({"op": "error", "error": str(exc)}))
            await ws.close()
            return ws

        logger.info("relay open -> %s", target)

        async def pump_upstream() -> None:
            total = 0
            try:
                while True:
                    chunk = await reader.read(8192)
                    if not chunk:
                        logger.info("relay upstream EOF after %d bytes", total)
                        break
                    await ws.send_bytes(chunk)
                    total += len(chunk)
            except Exception as exc:
                # Swallowing this is how a relay looks "connected but silent"; log it.
                logger.warning("relay upstream failed after %d bytes: %s", total, exc)
            finally:
                with contextlib.suppress(Exception):
                    await ws.close()

        pump = asyncio.create_task(pump_upstream())
        bytes_in = bytes_out = 0
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    writer.write(msg.data)
                    await writer.drain()
                    bytes_in += len(msg.data)
                elif msg.type == WSMsgType.TEXT:
                    try:
                        frame = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if frame.get("op") == "resize":
                        continue  # a raw pipe has no pty; ignored by design
                elif msg.type == WSMsgType.ERROR:
                    break
        except Exception:
            logger.debug("relay loop ended", exc_info=True)
        finally:
            pump.cancel()
            with contextlib.suppress(Exception):
                writer.close()
            logger.info("relay closed: %s (%d bytes in)", target, bytes_in)
        return ws

    # --------------------------------------------------------------- node WS

    async def _node_identity(self, request: web.Request) -> tuple[str, str] | None:
        """Who is connecting: ("<node>", "per-node") or ("", "shared"), None when refused.

        `nk.<node_id>.<secret>` is a per-node credential — one machine can be revoked without
        rotating the others. The shared HERMESLINK_NODE_TOKEN still works as the migration
        fallback; HERMESLINK_NODE_TOKEN_STRICT=1 turns it off once every node carries its own.
        """
        return await self._node_token_identity(_bearer(request))

    async def _node_token_identity(self, token: str) -> tuple[str, str] | None:
        """Same rules as `_node_identity`, for callers that carry the token somewhere else
        (the VNC announce hook posts it as `X-App-Token`, per the reporter's contract)."""
        if not token:
            return None
        if token.startswith("nk."):
            parts = token.split(".", 2)
            if len(parts) != 3 or not parts[1] or not parts[2]:
                return None
            node_id, secret = parts[1], parts[2]
            stored = await self.store.node_credential_hash(node_id)
            if stored and hmac.compare_digest(stored, hashlib.sha256(secret.encode()).hexdigest()):
                return node_id, "per-node"
            return None
        if _token_ok(token, self.settings.node_token):
            if (os.environ.get("HERMESLINK_NODE_TOKEN_STRICT", "0") or "0").strip() == "1":
                logger.warning("shared node token refused (HERMESLINK_NODE_TOKEN_STRICT=1)")
                return None
            return "", "shared"
        return None

    async def handle_node_message_lookup(self, request: web.Request) -> web.Response:
        """A node asks "did MY message actually land?" (story #48).

        Node identity, not app identity: a node carries its own ``nk.*`` credential and no app
        token, so the reconcile read must not require one. The answer is scoped to the caller's
        node — a msg_id that belongs to another node is a plain 404, never 403, because "exists
        but not yours" is itself a leak. The plugin uses this to reconcile an ack lost to a
        reconnect race (#45) instead of re-sending the frame.
        """
        identity = await self._node_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        node_id = identity[0]
        if not node_id:
            # A shared node token is not bound to one node, so "my row" is undecidable — and
            # trusting a query param would let one shared-token holder read any node's messages.
            return _json({"error": "per-node credential required"}, 401)
        msg_id = (request.query.get("msg_id") or "").strip()
        profile = (request.query.get("profile") or "").strip()
        if not msg_id or not profile:
            return _json({"error": "msg_id and profile are required"}, 400)
        # Scoped to the caller's node in the WHERE clause: another node's row can never match,
        # so "not yours" and "does not exist" are the same 404. Read-only, single-row, follows
        # the inline-read precedent of _attachment_counts (this is a tiny lookup, not a shared
        # store concern).
        async with self.store.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT seq, profile, direction, created_at,
                       COALESCE(jsonb_array_length(attachments), 0) AS attachment_count
                  FROM messages
                 WHERE node_id = $1 AND msg_id = $2 AND profile = $3
                 ORDER BY seq DESC
                 LIMIT 1
                """,
                node_id, msg_id, profile,
            )
        if row is None:
            return _json({"error": "not found"}, 404)
        return _json({
            "seq": row["seq"],
            "profile": row["profile"],
            "direction": row["direction"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "attachment_count": row["attachment_count"],
        })

    async def handle_node_credential_issue(self, request: web.Request) -> web.Response:
        """Mint one node's credential. The secret is returned once and only its hash is kept."""
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        body = await request.json() if request.can_read_body else {}
        node_id = str((body or {}).get("node_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", node_id):
            return _json({"error": "bad node_id"}, 400)
        # 收藏夹的 node id 是保留的（M-441）：给一个真进程发它的凭据，等于允许一台机器变成收藏
        # 会话的节点 —— 正是本单要排除的事。拒绝越早越好。
        if self._is_favorites(node_id):
            return _json({"error": "reserved node id (favorites)"}, 400)
        secret = secrets.token_hex(24)
        await self.store.node_credential_put(node_id, hashlib.sha256(secret.encode()).hexdigest())
        await self.store.add_audit("gateway", "node_credential_issue", args={"node_id": node_id})
        return _json({"node_id": node_id, "credential": f"nk.{node_id}.{secret}"})

    async def handle_node_credential_revoke(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        body = await request.json() if request.can_read_body else {}
        node_id = str((body or {}).get("node_id") or "").strip()
        if not node_id:
            return _json({"error": "node_id required"}, 400)
        revoked = await self.store.node_credential_revoke(node_id)
        await self.store.add_audit("gateway", "node_credential_revoke", args={"node_id": node_id})
        return _json({"node_id": node_id, "revoked": revoked})

    async def handle_node_credentials(self, request: web.Request) -> web.Response:
        identity = await self._app_identity(request)
        if identity is None:
            return _json({"error": "unauthorized"}, 401)
        return _json({"credentials": [
            {"node_id": r["node_id"],
             "created_at": r["created_at"].isoformat() if r["created_at"] else None,
             "revoked": r["revoked_at"] is not None}
            for r in await self.store.node_credentials()
        ]})

    async def handle_node_ws(self, request: web.Request) -> web.StreamResponse:
        identity = await self._node_identity(request)
        if identity is None:
            logger.warning(
                "node link rejected: bad credential from %s", request.headers.get("X-Forwarded-For", "?")
            )
            return _json({"error": "unauthorized"}, 401)
        bound_node = identity[0]  # a per-node credential may only claim its own node id

        # Same reason as the app socket above: the plugin runs its own op=ping loop.
        ws = web.WebSocketResponse(heartbeat=None, max_msg_size=MAX_WS_MSG)
        await ws.prepare(request)

        link: Optional[NodeLink] = None
        try:
            async for msg in ws:
                if msg.type == WSMsgType.ERROR:
                    logger.warning("node socket error: %s", ws.exception())
                    break
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    frame = json.loads(msg.data)
                except json.JSONDecodeError:
                    logger.warning("node sent non-JSON frame; ignored")
                    continue
                if not isinstance(frame, dict):
                    continue
                try:
                    if link is None:
                        link = await self._handshake(
                            ws, frame, bound_node=bound_node, auth_kind=identity[1]
                        )
                        if link is None:
                            await ws.close()
                            break
                    else:
                        # Any frame from the node proves the wire is alive on this end: the
                        # periodic op=ping is the declared heartbeat, but a node busy sending
                        # messages must not read as offline if a ping was merely late.
                        link.heartbeat()
                        await self._on_frame(link, frame)
                except Exception:
                    # Never let one bad frame take the node's link down with it.
                    logger.exception("node frame failed (op=%r); link kept", frame.get("op"))
        finally:
            if link is not None:
                await self._retire_node_link(link)
        return ws

    async def _retire_node_link(self, link: NodeLink) -> bool:
        """Close-out for a node socket; returns whether it was the node's live link.

        Splitting this out keeps the "who closed first" decision in one place (G-388):
          * a transient sender (cron borrower) was never registered — just log and leave;
          * a link still owned by the node (``unregister`` True) is a real close and is announced
            ``offline`` once, unless the watchdog already did;
          * a ``False`` return means the socket was already superseded by a newer one (or evicted
            by the watchdog). Announcing offline for that was the grey flash the App drew on
            every reconnect, so it is skipped — the direction is now visible in the log line.
        """
        if link.transient:
            logger.info("node %s transient sender closed", link.node_id)
            return False
        was_current = await self.hub.unregister(link)
        if was_current:
            logger.info("node %s link closed", link.node_id)
        elif link.marked_offline:
            logger.info("node %s link closed (already announced offline by the watchdog)",
                        link.node_id)
        else:
            logger.info("node %s superseded link closed (a newer link owns the node)",
                        link.node_id)
        # The watchdog already broadcast this death (and set the flag); only a real socket close
        # that the watchdog did NOT see still needs the offline frame.
        if was_current and not link.marked_offline:
            link.state = "offline"
            link.marked_offline = True
            await self.broadcast({
                "op": "presence", "node": link.node_id, "online": False,
                "state": "offline", "last_seen": link.last_hb_wall,
            })
        return was_current

    async def _handshake(
        self, ws: Any, frame: Dict[str, Any], bound_node: str = "", auth_kind: str = ""
    ) -> Optional[NodeLink]:
        """First frame must be ``hello`` with a protocol we speak.

        When the credential is per-node, the hello frame may not claim a different node: otherwise
        one machine's credential could impersonate another's (and read its conversations).
        """
        op = str(frame.get("op") or "").strip().lower()
        if op != "hello":
            await ws.send_str(json.dumps({"op": "error", "error": "expected hello"}))
            logger.warning("node link opened without hello (op=%r)", op)
            return None
        version = frame.get("protocol")
        if version != PROTOCOL_VERSION:
            await ws.send_str(json.dumps({
                "op": "error",
                "error": f"protocol mismatch: gateway={PROTOCOL_VERSION} node={version}",
            }))
            logger.warning("node rejected: protocol %r != %s", version, PROTOCOL_VERSION)
            return None

        node_id = str(frame.get("node") or "").strip() or "unknown-node"
        # 收藏夹的 node id 是保留的合成值，不是一台机器（M-441）。一个真节点若自称它，就会成为
        # 收藏消息的投递目标 —— 那会把"不触发 LLM"变成空话。这里直接将这种声明拒掉。
        if self._is_favorites(node_id):
            await ws.send_str(json.dumps({"op": "error", "error": "reserved node id (favorites)"}))
            logger.warning("node rejected: claimed the reserved favorites node id %s", node_id)
            return None
        if bound_node and node_id != bound_node:
            await ws.send_str(json.dumps({"op": "error", "error": "credential is bound to another node"}))
            logger.warning("node rejected: credential for %s claimed %s", bound_node, node_id)
            return None
        profiles = [str(p) for p in (frame.get("profiles") or []) if str(p).strip()]
        since_seq = int(frame.get("since_seq") or 0)
        link = NodeLink(node_id, ws, profiles)
        link.instance_id = str(frame.get("instance") or "")
        link.since_seq = since_seq
        # A transient sender borrows the node id for a frame or two — the plugin's cron
        # standalone sender opens a short-lived socket, declares `cron: true` and an EMPTY
        # profile list, writes one `message`, and closes. Installing it as the node's link
        # evicts the persistent one (measured 2026-11-23: the gateway logged "reconnected;
        # closing the superseded socket" for its own cron send), the node reads the close as a
        # drop, reconnects, and supersedes the cron socket back — a self-inflicted reconnect
        # every cron run (G-388), plus a grey flash and a full backlog re-drain. So a transient
        # sender is NOT registered, does NOT overwrite the node's advertised profiles, does NOT
        # drain the app backlog, and does NOT announce presence; it only carries its own frames.
        link.transient = bool(frame.get("cron")) or not profiles
        if not link.transient:
            await self.hub.register(link)

            await self.store.upsert_node(
                node_id,
                str(frame.get("agent_version") or ""),
                profiles,
                hermes_version=str(frame.get("hermes_version") or ""),
                plugin_version=str(frame.get("plugin_version") or frame.get("agent_version") or ""),
            )
        known = list(profiles)
        logger.info(
            "node %s %s (protocol=%s profiles=%s since_seq=%s auth=%s)",
            node_id, "transient sender linked" if link.transient else "linked",
            version, profiles, since_seq, auth_kind or "unknown",
        )
        await ws.send_str(json.dumps({
            "op": "hello.ack", "protocol": PROTOCOL_VERSION,
            "node": node_id, "profiles": known, "since_seq": since_seq,
            # 直连地址与证书 pin。节点上传/拉取媒体时优先走它们：大 body 走公网隧道会被
            # Cloudflare 的 100 秒源站超时掐掉（实测 20MiB → 524 @126.6s；同文件直连 0.2s）。
            # 这和 App 在 /api/v1/endpoints、配对响应里拿到的是同一份事实，节点以前没有这条路。
            "direct": self.settings.direct_urls,
            "cert_pin": self.settings.cert_pin,
            "cert_pins": list(self.settings.cert_pins)
                          or ([self.settings.cert_pin] if self.settings.cert_pin else []),
            # 心跳自适应（G-363）：网关把"这个节点该多久 beat 一次"和判定阈值一起通告，节点不再
            # 自己拍一个常数。节点按这个间隔发 op=ping；迟到的 beat 也走 pong 再通告一次。
            # heartbeat_online_s（<此值=online）/ heartbeat_stale_s（≥此值=offline）是判定的两个
            # 阈值，App 与节点据此对齐（契约：node_state 的 90s / 300s 边界）。
            "heartbeat_interval": self.hub.advised_heartbeat_s(link),
            "heartbeat_online_s": self.hub.ttl,
            "heartbeat_stale_s": self.hub.stale_s,
        }))
        if link.transient:
            # A transient sender is not the node coming online: no backlog, no presence frame.
            return link
        await self._drain_backlog(link)
        link.state = "online"
        await self.broadcast({"op": "presence", "node": node_id, "online": True,
                              "state": "online", "last_seen": link.last_hb_wall,
                              "profiles": known})
        return link

    async def _drain_backlog(self, link: NodeLink) -> None:
        """Re-deliver app messages the node has not acknowledged (offline backlog).

        Drains until the store stops handing out a full page. It used to send ONE page of 200 and
        stop: everything past the 200th message was never requested again (the next drain only
        happened on a reconnect), so a node offline for a long stretch silently lost the rest —
        the app showed "sent", the agent never saw it (assessed 2026-10-28).

        The bound is a page count, not a message count: a hostile/broken store that keeps returning
        full pages must not spin forever inside a handshake.
        """
        MAX_PAGES = 50  # 50 * 200 = 10,000 messages per reconnect; beyond that, log loudly
        sent_total = 0
        since = link.since_seq
        for page in range(MAX_PAGES):
            try:
                pending = await self.store.backlog(link.node_id, since)
            except Exception:
                logger.exception("backlog read failed for %s", link.node_id)
                return
            if not pending:
                break
            for row in pending:
                await link.send({
                    "op": "deliver",
                    "seq": row["seq"],
                    "msg_id": row["msg_id"],
                    "from": "owner",
                    "target": {"profile": row["profile"]},
                    "text": row["text"],
                    # The backlog frame must be content-identical to the live one: a message that
                    # arrived while the node was offline carries the same pictures/order.
                    "media": row.get("media"),
                    "attachments": row.get("attachments") or None,
                    "reply_to": row.get("reply_to"),
                    "at": row["created_at"].isoformat() if row.get("created_at") else None,
                    "replay": True,
                })
            sent_total += len(pending)
            since = pending[-1]["seq"]  # never re-send a page we already delivered
            if len(pending) < 200:
                break
        else:
            logger.warning(
                "node %s: backlog still not empty after %d pages (%d messages) — the rest waits "
                "for the next reconnect", link.node_id, MAX_PAGES, sent_total,
            )
        if sent_total:
            logger.info("node %s: drained %d backlog message(s)", link.node_id, sent_total)

    async def _on_frame(self, link: NodeLink, frame: Dict[str, Any]) -> None:
        op = str(frame.get("op") or "").strip().lower()

        if op in ("ping", "pong"):
            try:
                awaited = int(frame.get("since_seq") or link.since_seq)
            except (TypeError, ValueError):
                awaited = link.since_seq
            if awaited > link.since_seq:
                link.since_seq = awaited
            await self.store.touch_node(link.node_id)
            # The plugin carries its version on every beat (A-424): an in-process `reload-plugins`
            # re-discovers code without reconnecting, so the version captured at hello would go
            # stale and the client would show a false "upgrade available". Store it when it changes.
            reported_pv = str(frame.get("plugin_version") or "").strip()
            if reported_pv:
                await self.store.refresh_node_plugin_version(link.node_id, reported_pv)
            # Hand back the (possibly adapted) interval on every beat, so a node whose cadence
            # changed is nudged without needing to reconnect (心跳自适应).
            await link.send({
                "op": "pong",
                "heartbeat_interval": self.hub.advised_heartbeat_s(link),
            })
            return

        if op == "stop.ack":
            await self.handle_node_stop_ack(frame, link)
            return

        if op == "ack":
            msg_id = str(frame.get("msg_id") or "")
            # Only an ack for the newest delivered row advances the cursor; advancing past
            # unseen rows would silently drop them on the next reconnect.
            seq = int(frame.get("seq") or 0)
            if seq and seq > link.since_seq:
                link.since_seq = seq
            logger.debug("node %s acked %s (since_seq=%s)", link.node_id, msg_id, link.since_seq)
            return

        if op == "receipt":
            # v0.4 UI-1.3: the node reports "I have this message" / "the agent has read it" for one
            # of the App's own rows. Stored on the row and pushed to the App so its bubble can move
            # ✓ → ✓✓ live; a cold start reads the same two columns from history.
            # The node sends `profile` at the top level for receipts (not inside `target`), so read
            # both shapes before falling back to its first profile.
            profile = (str(frame.get("profile") or "").strip()
                       or self._profile_of(frame) or (link.profiles[0] if link.profiles else ""))
            try:
                seq = int(frame.get("seq") or 0)
            except (TypeError, ValueError):
                seq = 0
            state = str(frame.get("state") or "").strip().lower()
            if profile and seq > 0 and state in ("delivered", "read"):
                stamped = await self.store.mark_app_receipt(link.node_id, profile, seq, state)
                if stamped:
                    await self.broadcast({
                        "op": "receipt", "profile": profile, "seq": seq, "state": state,
                        "node": link.node_id,
                        "delivered_at": stamped.get("delivered_at"),
                        "agent_read_at": stamped.get("agent_read_at"),
                    }, profile=profile, node=link.node_id)
            return

        if op == "message":
            profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
            # Attachments from the node (report §9-3, the outbound half): the agent produced a
            # file, uploaded it with its own token, and names the media_id here. Resolve it the
            # same way the app's sends are resolved — server-issued ids only, metadata from the
            # store — so a node cannot attach a URL that 404s for everyone else.
            node_atts: List[Dict[str, Any]] = []
            raw_atts = frame.get("attachments")
            if isinstance(raw_atts, list) and raw_atts:
                if len(raw_atts) > 9:
                    await link.send({"op": "ack", "msg_id": frame.get("msg_id"), "error": "too many attachments"})
                    return
                ids = [
                    str((a or {}).get("media_id") or "").strip()
                    for a in raw_atts if isinstance(a, dict)
                ]
                if not all(ids):
                    await link.send({"op": "ack", "msg_id": frame.get("msg_id"), "error": "attachment missing media_id"})
                    return
                known = await self.store.hashes_by_media_ids(ids)
                origin = (self.settings.public_url or "").rstrip("/")
                node_atts = [
                    {
                        "media_id": mid,
                        # Signed, like every other /m/ link. The frame is delivered live, so the
                        # 24h window covers the download; a node that sits on it longer must re-sign.
                        "uri": f"{origin}/m/{mid}?{media_sign.query(mid)}" if origin else f"/m/{mid}?{media_sign.query(mid)}",
                        "sha256": known.get(mid, ""),
                        **_media_meta(mid),
                    }
                    for mid in ids if mid in known
                ]
                if len(node_atts) != len(ids):
                    await link.send({"op": "ack", "msg_id": frame.get("msg_id"), "error": "unknown media_id"})
                    return
            media = str(frame.get("media") or "") or None
            if media is None and node_atts:
                media = node_atts[0]["uri"]
            # Every stored row gets an id, even when the plugin sent none: the id is what a reply
            # anchors to (and what a client caches), so agent messages used to be unquotable after
            # a restart — only 8% of them had one, purely by accident of how the plugin sends.
            incoming_id = str(frame.get("msg_id") or "").strip() or None
            row_id = incoming_id or f"n-{secrets.token_hex(8)}"
            # One anchor, two consumers: the stored row AND the live broadcast must carry the
            # SAME value. The broadcast used to forward frame.get("reply_to") — the node's raw
            # field, which the plugin never sets — so the stored row answered the user's message
            # (quote back after re-enter, where history re-reads the DB) while the live bubble
            # rendered bare. The stream draft showed the quote the whole time (its frame carries
            # the computed anchor), which made the loss look like the swap ate it (owner, 10-23).
            anchor = await self._anchor_for(link, profile, frame)
            # 服务端一次解析（M-429·阶段一）：把这条 agent 消息解析成块树，随 meta 下发。
            # 块树只附加、不改 text、不改任何既有字段 —— 缺 meta.blocks 就是老客户端行为，
            # 客户端不认这个键就按未知键忽略（消费与回退见 M-430）。为什么放 meta：它是
            # protocol.json 里既有的 any? 字段，不新增顶层字段、不动两端生成代码；且随 meta
            # 一起落库，历史/replay 也带上。契约见 protocol/markdown_blocks.json。
            # 网关出站统一格式化（M-440 / #362）：所有 node → app 文本在这一处收口，纯文本多行块
            # 规范化成段落 + 列表项。幂等（已合规逐字节不变），代码围栏/行内代码/表格/URL 一字不动。
            # 落库与下发用**同一份**规范化文本，所以历史 / replay / 两端渲染读到的是同一段。
            fmt = self._normalize_outbound_text(frame)
            node_text = fmt.text
            message_meta = markdown_blocks.with_blocks(None, node_text)
            seq = await self.store.add_node_message(
                link.node_id, profile, node_text,
                msg_id=row_id,
                reply_to=anchor,
                media=media,
                meta=message_meta,
                attachments=node_atts or None,
            )
            # G-367 ②: an agent that asks "要不要我继续？你定" in prose draws no card, so nothing
            # else writes the decisions table for it — the gateway, which already ingests the
            # message, files the row here (linked to `seq`, idempotent). A card carries its own
            # decision (M-496) and is a different op, so only plain `message` frames are checked.
            ask_decision = await self._file_prose_ask_decision(
                node_id=link.node_id, profile=profile, seq=seq, text=node_text)
            # G-367 (client side, #363): 落表 ≠ 可见. The panel/badge only refetch decisions on a
            # chat re-entry or panel-open REST round-trip, so a prose ask filed mid-conversation
            # would otherwise never render. Announce the row the gateway just filed on the ask's own
            # broadcast `meta` — the protocol's open extension point (`meta` is `any?`, so no new
            # op/frame and the generated clients/parsers stay untouched). Cards are already pushed
            # live as `approval`/`card` frames (which the app merges into the panel), so announcing a
            # card-backed decision too would double-list it; only the prose path is announced here.
            # Rebuild rather than index: ``with_blocks`` returns None when the text carries no block
            # tree, and ``meta`` is the broadcast's own dict, so a bare ``message_meta["decision"]``
            # assignment would crash the ingest path on any such row.
            if ask_decision is not None:
                message_meta = {**(message_meta or {}), "decision": _decision_event(ask_decision)}
            # A handoff document's last line is the only completion signal the executor trusts.
            self._handoff_ready_hook(link.node_id, profile, str(frame.get("text") or ""))
            # The ack echoes what the node itself sent — inventing an id here would make its
            # in-flight bookkeeping see an answer to a message it never sent.
            await link.send({"op": "ack", "msg_id": incoming_id, "seq": seq})
            if not fmt.compliant:
                # 不通过也要可见（#362）：规范化后仍不合规 → 回帧给该节点 + 计数（已由 note 记），
                # 绝不静默放行。节点据此可自查自己发的文本形状。
                await link.send({
                    "op": "format.warn", "msg_id": incoming_id or None,
                    "reason": fmt.reason or "message not compliant after normalization",
                })
                logger.warning("node %s -> app text not compliant after normalization "
                               "profile=%s seq=%s: %s",
                               link.node_id, profile, seq, fmt.reason)
            # Log the fan-out, not just the store: "no new messages on my phone" is otherwise
            # indistinguishable from "nobody was connected" (the owner lost hours to that).
            sent = await self.broadcast({
                "op": "message", "profile": profile, "seq": seq, "direction": "node",
                "text": node_text, "kind": "message",
                "msg_id": row_id, "reply_to": anchor,
                "media": media,
                "meta": message_meta,
                "attachments": node_atts or None,
                "node": link.node_id,
                # The chat list shows a relative time per row; without it the App can only guess.
                "at": datetime.now(timezone.utc).isoformat(),
            }, profile=profile, node=link.node_id)
            # 收件人连接 id 一起打出来：app 侧说"没收到"时，拿这里的 cid 与它自己的 socket
            # 对一下，就能判定是"没订阅""发给了别的连接"还是"到了但没渲染"。
            recips = ",".join(c.cid for c in self.app_clients if c.wants(profile, link.node_id)) or "-"
            logger.info("node %s -> app: profile=%s seq=%s (%d chars, %d att) -> %d client(s) [%s]",
                        link.node_id, profile, seq, len(str(frame.get("text") or "")),
                        len(node_atts), sent, recips)
            # 压缩被禁止 / 压缩失败都可能是"该交接了"的信号（判据与节流见 handoff_signal.py）。
            # 这里只负责广播一个权威状态：多台设备看到同一个 pending，谁先点由 /start 的 CAS 决定。
            _signal = classify_handoff_signal(str(frame.get("text") or ""))
            if self._handoff_signals.note(link.node_id, profile, _signal):
                await self.store.mark_handoff_pending(link.node_id, profile)
                await self.broadcast(
                    {"op": "handoff.alert", "node": link.node_id, "profile": profile,
                     "reason": _signal},
                    profile=profile, node=link.node_id,
                )
                logger.info("handoff pending: profile=%s node=%s (signal=%s)",
                            profile, link.node_id, _signal)
            return

        if op == "models":
            # A node's model catalogue (for the App's per-node handoff config). Stored and pushed to
            # app clients; never written to the database.
            providers = frame.get("providers") or []
            self.node_models[link.node_id] = {
                "providers": providers,
                "at": int(time.time()),
            }
            total = sum(len(p.get("models") or []) for p in providers if isinstance(p, dict))
            logger.info("node %s reported %d model(s) in %d provider(s)",
                        link.node_id, total, len(providers))
            await self.broadcast({
                "op": "models", "node": link.node_id, "providers": providers,
            })
            return

        if op == "runtime":
            # issue #21: the node reports the CURRENT model of one chat (`sessions.model`, not the
            # profile default). Not stored, not a message: it is a per-chat hint, like `typing`, and
            # the App re-pulls it whenever it needs (the node answers `runtime.get`). Fans out to the
            # subscribed pair only — the same crosstalk rule every chat frame obeys.
            profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
            await self.broadcast({
                "op": "runtime", "node": link.node_id, "profile": profile,
                "model": str(frame.get("model") or ""),
                "provider": str(frame.get("provider") or ""),
                "base_url": str(frame.get("base_url") or ""),
            }, profile=profile, node=link.node_id)
            return

        if op == "typing":
            # A "the agent is working" hint, not a message: never stored, never in history, no
            # seq. The core refreshes it every ~2s while a turn runs and sends active=false at the
            # end; the App also expires it on its own, so a dropped frame or a dead link can never
            # leave a chat permanently claiming the agent is busy.
            profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
            await self.broadcast({
                "op": "typing", "profile": profile,
                "active": bool(frame.get("active")),
                "node": link.node_id,
            }, profile=profile, node=link.node_id)
            return

        if op == "approval":
            # An interactive exec-approval card: stored like a message (so history and cold
            # starts render it) and pushed live; the tap comes back via POST /api/v1/approval.
            profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
            # 出站统一格式化（M-440 / #362）：卡片的 text 两端都会按 markdown 画（Mac 直接
            # MarkdownText，Android 卡片描述也走 MarkdownText），所以与普通消息同一口径规范化。
            approval_text = self._normalize_outbound_text(frame).text
            # The identity key of an approval is (node, profile, card_id) — delivery, dedupe,
            # resolve, status and broadcast all route by it. A node that predates card_id sent
            # only msg_id, and an EMPTY msg_id (the plugin used to mirror `_current_msg_id`, the
            # id of the inbound user message, which is empty for a mid-tools prompt) turned the
            # idempotency key off: every reconnect inserted a second row and the Mac rendered the
            # same approval twice (#115). The id falls back to msg_id, never to a per-turn id.
            card_id = str(frame.get("card_id") or "") or str(frame.get("msg_id") or "")
            meta = {
                "subkind": str(frame.get("subkind") or "exec"),
                "card_id": card_id,
                "session_key": str(frame.get("session_key") or ""),
                "command": str(frame.get("command") or ""),
                "description": str(frame.get("description") or ""),
                "smart_denied": bool(frame.get("smart_denied")),
                "actions": frame.get("actions") or [],
            }
            # Hermes' own deadline (epoch ms), mirrored verbatim. The node owns the clock
            # (`approvals.timeout`, fail-closed); the gateway only refuses to keep calling a card
            # pending past it, and the App hides it then too. No second window is invented here.
            try:
                expires_at_ms = int(frame.get("expires_at_ms") or 0)
            except (TypeError, ValueError):
                expires_at_ms = 0
            if expires_at_ms > 0:
                meta["expires_at_ms"] = expires_at_ms
            # R2 §13-③: the gateway decides whether this approval may be answered from the
            # notification shade. One classifier, server-side, deny-by-default — if the app decided
            # for itself, a stale app version would be the one holding the security boundary.
            readonly, readonly_why = is_read_only(meta["command"])
            meta["readonly"] = readonly
            meta["readonly_reason"] = readonly_why
            incoming_msg_id = card_id or None
            # Idempotent on the card id: a plugin that never saw the ack re-sends the same card on
            # reconnect, and two live copies of one approval is a UI that can be tapped twice.
            existing_seq = await self.store.node_message_seq(
                link.node_id, incoming_msg_id, "approval",
            ) if incoming_msg_id else None
            if existing_seq is not None:
                seq = existing_seq
                logger.info("approval card %s re-sent; reusing seq=%s", incoming_msg_id, seq)
                # A re-send must not resurrect a decided card: the stored row is the truth, and
                # the broadcast below carries ITS meta (status one-way, #116).
                stored = await self.store.message_row_by_seq(seq) or {}
                if stored.get("meta"):
                    meta = stored["meta"]
            else:
                seq = await self.store.add_node_message(
                    link.node_id, profile, approval_text,
                    msg_id=incoming_msg_id,
                    kind="approval", meta=meta,
                )
            # F6: a resolution that arrived ahead of this row is stamped BEFORE the card is
            # broadcast, so no device ever sees it flash as pending. (Applying it afterwards left
            # the first frame unresolved — measured.) The buffer is keyed by the card id, so a
            # resolution for one card can never be stamped onto a sibling of the same session.
            pend_key = card_id or meta["session_key"]
            pending = self._pending_resolutions.pop(pend_key, None) if pend_key else None
            if pending:
                await self.store.approval_mark_resolved(
                    seq, pending["choice"], pending["resolved"], pending.get("result_text") or "",
                )
                fresh = await self.store.message_row_by_seq(seq)
                if fresh and fresh.get("meta"):
                    meta = fresh["meta"]
            # G-367 / M-496: an exec-approval IS the owner being asked to decide. File it here —
            # the gateway is the production end, so the panel's decisions source is written by the
            # same event that drew the card (no plugin frame required). Idempotent on the card seq.
            await self._file_card_decision(
                seq=seq, profile=profile,
                title=meta.get("description") or meta.get("command") or approval_text or "Approval",
                background=approval_text,
                options=[{"value": a.get("choice"), "label": a.get("label")}
                         for a in (meta.get("actions") or []) if a.get("choice")],
                card_kind="approval", card_id=card_id, node_id=link.node_id,
            )
            await self.broadcast({
                "op": "approval", "profile": profile, "seq": seq, "direction": "node",
                "text": approval_text, "kind": "approval",
                "meta": meta, "node": link.node_id, "card_id": card_id,
                "at": datetime.now(timezone.utc).isoformat(),
            }, profile=profile, node=link.node_id)
            return

        if op == "card":
            # An interactive card (model picker / slash confirm / choice picker). Stored like a
            # message so history and cold starts render it, with the option list in `meta` so the
            # app can draw exactly what Hermes offered.
            profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
            # 出站统一格式化（M-440 / #362）：与普通消息、审批卡同一口径（见 _normalize_outbound_text）。
            card_text = self._normalize_outbound_text(frame).text
            meta = {
                "subkind": str(frame.get("subkind") or "generic"),
                "card_id": str(frame.get("card_id") or ""),
                "title": str(frame.get("title") or ""),
                "options": frame.get("options") or [],
                "payload": frame.get("payload") or {},
                "session_key": str(frame.get("session_key") or ""),
            }
            incoming = str(frame.get("card_id") or "") or None
            existing_seq = await self.store.node_message_seq(
                link.node_id, incoming, "card",
            ) if incoming else None
            if existing_seq is not None:
                seq = existing_seq
            else:
                seq = await self.store.add_node_message(
                    link.node_id, profile, card_text,
                    msg_id=incoming, kind="card", meta=meta,
                )
                # A chooser answers one question: a newer one for the same session ends the older
                # one. Nodes send no deadline for `card` frames, so without this an abandoned (or
                # answered-by-typing) model picker stayed in 待决 forever — owner reported two of
                # them four hours later (2026-11-01). No TTL is invented: "a newer question exists"
                # is the fact the gateway can see.
                superseded = await self.store.supersede_cards(
                    link.node_id, profile, meta["subkind"], meta["session_key"], seq,
                )
                for old in superseded:
                    await self.broadcast({
                        "op": "message", "profile": old["profile"], "seq": old["seq"],
                        "direction": "node", "text": old["text"], "kind": "card",
                        "meta": old["meta"], "node": old["node_id"],
                        "at": old["created_at"].isoformat() if old.get("created_at") else None,
                        "msg_id": old.get("msg_id"),
                    }, profile=old["profile"], node=old["node_id"])
            # G-367 / M-496: a pick-one card (an agent `offer_choices` question) is the owner being
            # asked to decide — file it the moment the gateway ingests it, so the panel's decisions
            # source no longer waits on the node's optional `op=decision` frame. A `model` picker is
            # a UI control, not a decision, so it files nothing (DECISION_CARD_SUBKINDS).
            if meta["subkind"] in DECISION_CARD_SUBKINDS:
                await self._file_card_decision(
                    seq=seq, profile=profile,
                    title=meta["title"] or card_text or "Choose",
                    background=card_text, options=meta["options"],
                    card_kind="card", card_id=meta["card_id"], node_id=link.node_id,
                )
            await self.broadcast({
                "op": "card", "profile": profile, "seq": seq, "direction": "node",
                "text": card_text, "kind": "card", "meta": meta,
                "node": link.node_id,
                "at": datetime.now(timezone.utc).isoformat(),
            }, profile=profile, node=link.node_id)
            return

        if op == "decision":
            # The owner decision a card stands for (G-367 / M-438). Sent by the plugin after an
            # approval card or an agent choice card; filed here so the panel's `/api/v1/decisions`
            # source is populated by the node itself, not by a human running ask_decision.sh.
            await self.handle_node_decision(frame, link)
            return

        if op == "card.resolved":
            # The node finished the prompt. Stamp the outcome and re-broadcast the row as a
            # message so every open device updates in place (and a cold start replays it).
            card_id = str(frame.get("card_id") or "")
            row = await self.store.card_by_id(card_id) if card_id else None
            if row:
                await self.store.card_mark_resolved(
                    row["seq"], str(frame.get("value") or ""),
                    bool(frame.get("ok")), str(frame.get("result_text") or ""),
                )
                # The card and its decision are one event: answering the card in the chat answers
                # the tracked decision too (G-367 ③). No-op when no decision was filed for it.
                await self.store.decide_decision_by_message_seq(
                    row["seq"], str(frame.get("value") or ""), str(frame.get("result_text") or ""),
                )
                fresh = await self.store.card_by_id(card_id) or {}
                # The whole row, not just (seq, meta): the App replaces rows wholesale, so a
                # frame with `text: ""` and no `at`/`msg_id` erased the card's body, timestamp
                # and identity from both memory and Room (report F3).
                await self.broadcast({
                    "op": "message", "profile": row["profile"], "seq": row["seq"],
                    "direction": "node",
                    "text": fresh.get("text") or "",
                    "kind": "card", "meta": fresh.get("meta"),
                    "msg_id": fresh.get("msg_id"),
                    "attachments": fresh.get("attachments"),
                    "node": row["node_id"],
                    "at": (fresh.get("created_at").isoformat()
                           if fresh.get("created_at") else None),
                }, profile=row["profile"], node=row["node_id"])
            return

        if op == "approval.resolved":
            # The node reports the tap's outcome; every device updates its card. The row is found
            # by the card's identity (node, profile, card_id) — a session key alone can name a
            # sibling card of the same chat and stamp the wrong row (#116).
            card_id = str(frame.get("card_id") or "")
            session_key = str(frame.get("session_key") or "")
            choice = str(frame.get("choice") or "")
            # An older node omits `resolved` entirely; that meant "the tap landed" (the frame only
            # existed on success). A node that sends resolved=0 says "no pending prompt matched" —
            # that is NOT an approval, and stamping it as one is #116's "resolved=0 记成已审批".
            has_resolved = "resolved" in frame
            try:
                resolved = int(frame.get("resolved") or 0)
            except (TypeError, ValueError):
                resolved = 0
            confirmed = bool(resolved) or choice == "timeout" or not has_resolved
            result_text = str(frame.get("result_text") or "")
            row = await self.store.approval_by_card(card_id, node_id=link.node_id) if card_id else None
            if row is None and session_key:
                row = await self.store.approval_by_session(session_key)
            if row:
                if confirmed:
                    await self._apply_approval_resolution(
                        row, card_id or session_key, choice, resolved, result_text,
                    )
                else:
                    # The tap reached a node that no longer has this prompt: the card stays
                    # PENDING (the node's deadline closes it fail-closed like any unanswered card),
                    # the button the user pressed is remembered for the audit, and every device
                    # hears why its spinner ended. A silent "approved" here is what #113 looked
                    # like from the owner's side: the card timed out locally while Hermes never
                    # saw the resolve.
                    logger.warning(
                        "approval.resolved card=%s session=%s choice=%s resolved=0: no pending "
                        "prompt on node=%s; card stays undecided",
                        card_id or "-", session_key, choice, link.node_id,
                    )
                    await self.store.approval_remember_tap(row["seq"], choice, result_text)
                    await self.broadcast({
                        "op": "approval.resolved", "seq": row["seq"], "profile": row["profile"],
                        "node": row["node_id"], "card_id": card_id,
                        "session_key": session_key,
                        "choice": choice, "resolved": 0, "result_text": result_text,
                    }, profile=row["profile"], node=row["node_id"])
                    fresh = await self.store.message_row_by_seq(row["seq"]) or {}
                    await self.broadcast({
                        "op": "message", "profile": row["profile"], "seq": row["seq"],
                        "direction": "node", "kind": "approval",
                        "text": fresh.get("text") or "",
                        "meta": fresh.get("meta"),
                        "msg_id": fresh.get("msg_id"),
                        "attachments": fresh.get("attachments"),
                        "node": row["node_id"],
                        "at": (fresh.get("created_at").isoformat()
                               if fresh.get("created_at") else None),
                    }, profile=row["profile"], node=row["node_id"])
            elif card_id or session_key:
                # F6: the resolution beat its card row. Hold it and stamp it when the row lands,
                # instead of dropping it and leaving every device with an unanswered card.
                self._pending_resolutions[card_id or session_key] = {
                    "choice": choice, "resolved": resolved, "result_text": result_text,
                }
                logger.info("approval.resolved for %s arrived before its card; buffered",
                            card_id or session_key)
            return

        if op == "stream":
            # §11.12 / §13-④: a stream chunk is ephemeral by contract — it is NOT stored and
            # does NOT take a seq (the final answer arrives as an `op=message` frame and is the
            # only persisted row). Storing chunks here used to violate that invariant; it was
            # harmless only because no node ever emitted stream frames until the typewriter
            # wired the node side. `kind` must be on the frame: the App's parser defaults a
            # missing kind to "message", so an unlabelled chunk would render as a real bubble
            # on every installed build.
            profile = self._profile_of(frame) or (link.profiles[0] if link.profiles else "default")
            anchor = await self._anchor_for(link, profile, frame)
            if frame.get("final"):
                # One acceptance line per streamed answer (same discipline as the replay log):
                # "the node's stream hooks are live" must be readable from the server, not only
                # from a phone screen. Partial flushes stay silent — they are per ~0.8s.
                logger.info("stream final: node=%s profile=%s chars=%d",
                            link.node_id, profile, len(str(frame.get("text") or "")))
            await self.broadcast({
                "op": "stream", "profile": profile, "direction": "node", "kind": "stream",
                "text": str(frame.get("text") or ""), "final": bool(frame.get("final")),
                "reply_to": anchor, "node": link.node_id,
                # 这条回答最终那条消息的 id（插件在开流时铸好、发送时沿用）。客户端用它当草稿气泡的
                # key：正式行到达时 key 相同，LazyColumn 就地替换内容而不是销毁重建（"整个气泡重新
                # 加载"的根因）。旧插件不带这个字段，缺省时客户端退回 `stream:<anchor>`，行为不变。
                "msg_id": str(frame.get("msg_id") or "") or None,
            }, profile=profile, node=link.node_id)
            return

        if op == "audit":
            # Tool NAME + ARGS + a result SUMMARY. The full tool output is never stored (§2);
            # call ids/status ride along inside args so a turn can be reconstructed.
            args = dict(frame.get("args") or {}) if isinstance(frame.get("args"), dict) else {}
            for key in ("session", "tool_call_id", "status", "duration_ms"):
                if frame.get(key) not in (None, ""):
                    args[f"_{key}"] = frame.get(key)
            audit_seq = await self.store.add_audit(
                link.node_id, str(frame.get("tool_name") or "unknown"),
                profile=self._profile_of(frame),
                msg_id=str(frame.get("msg_id") or "") or None,
                args=args,
                result_summary=str(frame.get("result_summary") or "") or None,
                # The live credentials as exact needles: a shape match is a net, this is the
                # guarantee that neither token can ever be persisted or shipped to a device.
                secrets=(self.settings.app_token, self.settings.node_token, self.settings.db_url),
            )
            await self.broadcast({
                "op": "audit", "seq": audit_seq, "node": link.node_id,
                "profile": self._profile_of(frame),
                "tool_name": str(frame.get("tool_name") or "unknown"),
                "result_summary": str(frame.get("result_summary") or ""),
                "status": frame.get("status"),
            }, profile=self._profile_of(frame), node=link.node_id)
            return

        if op == "manifest.upsert":
            apps = frame.get("apps") or []
            if not isinstance(apps, list):
                logger.warning("manifest.upsert from %s: apps is not a list", link.node_id)
                return
            count = await self.store.upsert_manifest(link.node_id, apps)
            logger.info("node %s published %d mini app(s)", link.node_id, count)
            # Tell every connected App to re-read /api/v1/manifest: a node that publishes after
            # the App said hello would otherwise stay invisible until the next reconnect.
            await self.broadcast({"op": "manifest", "node": link.node_id})
            return

        if op == "manifest.remove":
            slug = str(frame.get("slug") or "").strip()
            if slug:
                await self.store.remove_manifest(link.node_id, slug)
                logger.info("node %s removed mini app %s", link.node_id, slug)
                await self.broadcast({"op": "manifest", "node": link.node_id})
            return

        if op == "hello":
            logger.warning("node %s sent hello on a live link; ignored", link.node_id)
            return

        logger.debug("node %s: unhandled op=%r", link.node_id, op)

    async def _anchor_for(self, link: NodeLink, profile: str, frame: Dict[str, Any]) -> Optional[str]:
        """The app message this node row answers: the node's own value wins, else the oldest
        app message in the chat still without a final reply. Never invented beyond that."""
        explicit = str(frame.get("reply_to") or "").strip()
        if explicit:
            return explicit
        try:
            return await self.store.oldest_unanswered(link.node_id, profile)
        except Exception:
            logger.debug("anchor resolution failed for %s/%s", link.node_id, profile, exc_info=True)
            return None

    @staticmethod
    def _profile_of(frame: Dict[str, Any]) -> Optional[str]:
        target = frame.get("target") or {}
        if isinstance(target, dict):
            profile = str(target.get("profile") or "").strip()
            if profile:
                return profile
        return None


def create_app(settings: Settings, store: Optional[Store] = None) -> web.Application:
    store = store or Store(settings.db_url)
    return Gateway(settings, store).build()

_MINIAPP_SELFTEST_HTML = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>mini-app bridge selftest</title>
<style>
 body{font:14px/1.5 -apple-system,system-ui,sans-serif;margin:0;padding:16px;background:#111;color:#eee}
 h1{font-size:16px;margin:0 0 12px} pre{white-space:pre-wrap;word-break:break-all;margin:0 0 10px}
 .box{background:#1b1b1b;border:1px solid #333;border-radius:10px;padding:12px;margin-bottom:10px}
 .ok{color:#7ddc7d} .bad{color:#ff8b8b} .k{color:#9ab}
</style></head><body>
<h1>mini-app bridge selftest</h1>
<div class="box" id="ctx"><span class="k">context</span><pre>…</pre></div>
<div class="box" id="req"><span class="k">request /api/v1/app-version</span><pre>…</pre></div>
<div class="box" id="sto"><span class="k">storage</span><pre>…</pre></div>
<script>
function show(id, ok, text){
  var el = document.getElementById(id);
  el.querySelector('pre').className = ok ? 'ok' : 'bad';
  el.querySelector('pre').textContent = text;
}
(async function(){
  if (!window.hermeslink) { show('ctx', false, 'bridge missing: window.hermeslink undefined'); return; }
  try {
    var c = await hermeslink.ready();
    show('ctx', true, JSON.stringify(c, null, 1));
  } catch (e) { show('ctx', false, 'ready() failed: ' + e.message); }
  try {
    var r = await hermeslink.request('/api/v1/app-version');
    show('req', r.status === 200, 'HTTP ' + r.status + '  ' + String(r.body).slice(0, 160));
  } catch (e) { show('req', false, 'request() failed: ' + e.message); }
  try {
    await hermeslink.storage.set('probe', String(Date.now()));
    var v = await hermeslink.storage.get('probe');
    show('sto', !!v.value, 'round-trip: ' + v.value);
  } catch (e) { show('sto', false, 'storage failed: ' + e.message); }
  try { await hermeslink.toast('bridge ok'); } catch (e) {}
})();
</script></body></html>"""
