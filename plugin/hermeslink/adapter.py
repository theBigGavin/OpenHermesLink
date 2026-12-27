"""HermesLink platform adapter: persistent WebSocket channel to the HermesLink gateway.

This is a **channel-first** adapter, structurally identical to the bundled Telegram /
buzz adapters: Hermes never opens a listening port here. This node dials OUT to the
gateway and holds one multiplexed WebSocket for all traffic. That means

  * no inbound port on the node, no firewall change, no NAT/port-forward requirement
  * one link carries every profile on the node (application-layer ``target`` routing)
  * Hermes version differences are absorbed *here*, not by the gateway
  * reconnect is the adapter's own job; the gateway only sees "node offline/online"

Protocol (HermesLink internal protocol v1, JSON frames both directions)::

    node  -> gateway   {"op":"hello","node":..., "agent_version":..., "profiles":[...]}
    node  -> gateway   {"op":"message","target":{"profile":...},"msg_id":...,"text":...}
    node  -> gateway   {"op":"typing","target":{"profile":...},"active":true}
    node  -> gateway   {"op":"manifest.upsert","apps":[...]}     # see hermeslink-miniapp skill
    node  -> gateway   {"op":"manifest.remove","slug":...}
    gateway -> node    {"op":"deliver","msg_id":...,"target":{"profile":...},"text":...}
    gateway -> node    {"op":"ack","msg_id":...}
    gateway -> node    {"op":"pull","since_seq":...}            # offline backlog drain

Every inbound gateway frame is dispatched to Hermes as a normal platform message, so
streaming replies, tool approvals, media and slash commands all work through the same
code path they do on Telegram — this adapter does not reimplement any of it.

config.yaml ``platforms.hermeslink.extra``:
    server   (required) gateway base URL, e.g. ``wss://<public-ip>:50191`` (直连端点，自签证书)
    token    (required) shared secret; this node's credential to the gateway
    node     (optional) stable node id; defaults to the hostname
    reconnect_backoff  (optional) comma-separated seconds ladder, default "2,5,10,30,60"

Env equivalents (read at construct time; ``extra`` wins): HERMESLINK_SERVER,
HERMESLINK_TOKEN, HERMESLINK_NODE.
"""

import asyncio
import contextvars
import socket
import contextlib
import hashlib
import re
import json
import logging
import mimetypes
from urllib.parse import quote, parse_qsl, urlencode, urlsplit, urlunsplit
import os
import sqlite3
import threading
import time
import uuid
import weakref
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

try:
    import aiohttp
    AIOHTTP_AVAILABLE = True
except ImportError:
    AIOHTTP_AVAILABLE = False
    aiohttp = None  # type: ignore[assignment]

from gateway.config import Platform, PlatformConfig
from gateway.platforms.base import BasePlatformAdapter, ExecApprovalPrompt, SendResult
from gateway.platforms.event import MessageEvent, MessageType

from . import runtime as _runtime
# One definition of the plugin version string, shared with the gateway-side expectation source and
# the hermetic freshness test (A-424).
from . import version as _version
# One definition of "looks like a Hermes session id" for every path: the card router (choices) and
# the audit/stream uplinks below must agree that a session is not a profile (G-366).
from .choices import is_session_id as _is_session_id

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
DEFAULT_RECONNECT_BACKOFF = [2, 5, 10, 30, 60]
# HermesLink is not a chat platform with a hard message cap: the gateway accepts 64 KB
# (MAX_TEXT_LEN) and the clients render long bubbles fine. The old 4096 was inherited from
# Telegram-style ergonomics and silently cut agent replies mid-sentence (owner, 2026-10-30:
# "最后出现了「，都要长…」显然没显示完"). Keep a ceiling below the gateway's, and SPLIT
# anything longer instead of truncating — a dropped tail is worse than two bubbles.
DEFAULT_MAX_MESSAGE_LENGTH = 60000
# Heartbeat cadence (G-363). The link used to beat every 30s whether or not anything was
# happening — pure idle traffic (~0.25 MB/day/node) that also told the gateway nothing new. Now
# the cadence follows activity: fast while frames are moving (so the App's lamp stays green
# through a live turn), slower once the node has been idle. The gateway also advertises a
# per-node ceiling in hello.ack/pong; the node never beats slower than that. All overridable.
HEARTBEAT_INTERVAL = 30.0        # nominal, kept for back-compat/logging
HEARTBEAT_ACTIVE_S = float(os.environ.get("HERMESLINK_HB_ACTIVE_S", "20"))      # 15–30s
HEARTBEAT_IDLE_S = float(os.environ.get("HERMESLINK_HB_IDLE_S", "90"))          # 60–120s
HEARTBEAT_IDLE_AFTER_S = float(os.environ.get("HERMESLINK_HB_IDLE_AFTER_S", "120"))
# Servers/proxies commonly idle a socket out at 60s; stay under that with headroom.
STREAM_IDLE_TIMEOUT = 50.0
# How long send_document waits for the gateway's ack (msg_id -> seq) before treating the
# delivery as unconfirmed. The ack is sent right after the row is stored, so this is generous.
ACK_TIMEOUT_S = 15.0

# ACK 超时 ≠ 没落库。网关先落库再回 ack，而落库可能晚于 ACK 超时：实测 devbox 2026-11-25，插件
# 08:18:04.977 单次回查判 not_stored 时，那条消息 08:18:08.633 才落库（差 3.6s）；两边 msg_id
# 完全一致、库里 media_id/attachments 都在，却因为「那一刻查不到」被判失败，弹出
# 「Failed to send media: delivery unconfirmed」（A-420）。所以 ACK 超时后进入一段**独立**的
# 有界回查窗口，专门覆盖这个时序竞态：每 RECONCILE_RETRY_INTERVAL_S 回查一次，最多
# RECONCILE_WINDOW_S 秒。窗口大小与 ACK 超时各自独立——调 ACK 等多久，不该顺带决定"回查几次"。
RECONCILE_WINDOW_S = float(os.environ.get("HERMESLINK_RECONCILE_WINDOW_S", "30"))
RECONCILE_RETRY_INTERVAL_S = float(os.environ.get("HERMESLINK_RECONCILE_INTERVAL_S", "2"))

# M-455：前台窗口耗尽**不是**投递失败的证据。实测（2026-11-26 15:09 devbox）：那条 6.8MB 附件
# 在插件发出 message 帧后 ≈65s 才落库（`messages.created_at` 15:11:02 对发送 15:09:57），比
# ACK 15s + 窗口 30s 的 ≈45s 还长；旧代码在窗口耗尽时直接断言失败，于是对一条**已经送达**的
# 消息弹出「Couldn't deliver the file attachment」。口径（技能已写死）：只有「帧写 socket 失败」
# 或「对端明确拒绝」才算失败；「回查不到」只是「还没确认」。所以窗口耗尽后，前台如实按
# 「帧写成功 = 送达」返回成功，把这条消息交给一段**后台核对**继续只读回查：命中就把 seq 静默
# 记进 `_bg_outcomes`（不再反向报错），后台也超时只记日志。600s ≈ 9×观测到的 65s 落库延迟，
# 给 WAN 慢上传留足余量；5s 间隔让迟到落库尽早被记到。
RECONCILE_BACKGROUND_S = float(os.environ.get("HERMESLINK_RECONCILE_BACKGROUND_S", "600"))
RECONCILE_BACKGROUND_INTERVAL_S = float(
    os.environ.get("HERMESLINK_RECONCILE_BACKGROUND_INTERVAL_S", "5")
)

# Media upload is the one call that sends the WHOLE body in a single `data=` shot, so its
# wall-clock cost grows with the file and the link. aiohttp's session default is
# ClientTimeout(total=300): an 84.8 MB mp4 over the self-hosted WAN link took ~330s and the
# client tore the socket down itself (P-314, 2026-11-16) — the gateway then logged
# ConnectionResetError. That 300s is a client-side default, not a gateway/nginx limit.
# Scope the override to ONLY the media-upload request: total=None removes the overall cap,
# sock_connect=15 still bounds a dead handshake, sock_read=120 bounds an idle transfer.
# Every other call (ws uplink / heartbeat / ack / reconcile) keeps its own existing timeout.
MEDIA_UPLOAD_TIMEOUT = (
    aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=120)
    if AIOHTTP_AVAILABLE else None
)

_TRUTHY = ("1", "true", "yes", "on")

# Live adapter instances in this process (one node = one gateway process = one adapter).
# The post_tool_call hook is global, so it needs a way back to the link that should carry
# the audit frame.
_LIVE_ADAPTERS: "weakref.WeakSet[Any]" = weakref.WeakSet()

AUDIT_SUMMARY_LIMIT = 400


def _audit_summary(result: Any, limit: int = AUDIT_SUMMARY_LIMIT) -> str:
    """One-line summary of a tool result. Never the full body (AGENTS.md §2)."""
    if isinstance(result, str):
        text = result
    else:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except Exception:
            text = str(result)
    text = " ".join(text.split())
    return text[: limit - 1] + "…" if len(text) > limit else text


def _split_message(text: str, limit: int) -> list[str]:
    """Split on paragraph, then line, then hard boundary — never inside a code fence if avoidable.

    A reply that must be cut is better delivered as two bubbles than as one truncated sentence:
    the reader cannot tell a transport cap from the agent's own ellipsis.
    """
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = window.rfind("\n\n")
        if cut < limit // 2:
            cut = window.rfind("\n")
        if cut < limit // 2:
            cut = limit
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip("\n")
    if rest:
        parts.append(rest)
    return parts


_SESSION_MAP_TTL = 15.0
_session_map: Dict[str, Any] = {"at": 0.0, "map": {}}


def _session_lookup(session_id: Any) -> Optional[Dict[str, str]]:
    """Resolve a Hermes session id to its routing entry (``platform`` / ``chat_id``).

    The hook only gives a session id (``20261020_180656_73c37786``), not a session key, so
    the platform cannot be read from the string itself. The authoritative reverse map is
    the ``gateway_routing`` table in each profile's ``state.db`` (the ``sessions.json``
    mirror can lag). Cached briefly because tool calls fire far more often than the map
    changes. Unknown id → ``None``: the caller then sends nothing rather than guessing.
    """
    if not session_id:
        return None
    now = time.time()
    if now - _session_map["at"] > _SESSION_MAP_TTL:
        mapping: Dict[str, Dict[str, str]] = {}
        homes = [Path.home() / ".hermes"]
        homes += sorted((Path.home() / ".hermes" / "profiles").glob("*"))
        for home in homes:
            db = home / "state.db"
            if not db.exists():
                continue
            try:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
                try:
                    for key, entry in con.execute("SELECT session_key, entry_json FROM gateway_routing"):
                        try:
                            data = json.loads(entry)
                        except Exception:
                            continue
                        sid = str(data.get("session_id") or "")
                        if not sid:
                            continue
                        origin = data.get("origin") or {}
                        mapping[sid] = {
                            "session_key": str(key),
                            "platform": str(data.get("platform") or origin.get("platform") or ""),
                            "chat_id": str(origin.get("chat_id") or ""),
                        }
                finally:
                    con.close()
            except Exception:
                logger.debug("hermeslink: could not read %s", db, exc_info=True)
        _session_map["map"] = mapping
        _session_map["at"] = now
    return _session_map["map"].get(str(session_id))


def _profile_from_session(session_id: Any) -> Optional[str]:
    """HermesLink chat (= profile) that owns this tool call, or None for other platforms.

    A session is not a profile: if the routing map ever answers with a value the app would filter
    out (a session id — G-366), refuse it instead of filing the turn under an id nobody can see.
    """
    entry = _session_lookup(session_id)
    if not entry or entry.get("platform") != "hermeslink":
        return None
    profile = str(entry.get("chat_id") or "")
    if not profile:
        return None
    if _is_session_id(profile):
        logger.warning(
            "hermeslink: gateway_routing maps session %s to chat_id %s, which is itself a session "
            "id; refusing it as a profile (G-366)",
            session_id, profile,
        )
        return None
    return profile


def _on_post_tool_call(**kwargs: Any) -> None:
    """``post_tool_call`` hook: publish tool name + args + a result SUMMARY to the gateway.

    Runs synchronously inside the agent turn, so it only hands the frame to each live
    adapter (which schedules the socket write on its own loop) and never blocks.
    """
    tool = str(kwargs.get("tool_name") or kwargs.get("function_name") or "").strip()
    if not tool:
        return
    args = kwargs.get("args")
    session_id = kwargs.get("session_id")
    summary = _audit_summary(kwargs.get("result"))
    profile = _profile_from_session(session_id)
    if profile is None:
        # Not one of our chats (Telegram/CLI/another profile): nothing to publish. Sending it
        # anyway with a default profile would file other platforms' tool calls under this one.
        return
    for adapter in list(_LIVE_ADAPTERS):
        try:
            adapter.submit_audit(
                tool, args if isinstance(args, dict) else {"value": str(args)},
                summary,
                profile=profile,
                session_id=session_id,
                tool_call_id=kwargs.get("tool_call_id"),
                status=kwargs.get("status"),
                duration_ms=kwargs.get("duration_ms"),
            )
        except Exception:
            logger.debug("hermeslink: audit submit failed", exc_info=True)


# ------------------------------------------------------------------ streaming (§13-④)
#
# The typewriter: the App renders a temporary bubble that grows while the model answers, and the
# final `op=message` frame replaces it in place. The frames carry the CUMULATIVE text, not deltas:
# the core's plugin-stream dispatcher drops the oldest event when its queue is full, so a lost
# delta would corrupt the bubble forever, while a lost cumulative flush self-heals on the next
# one. Flushing is throttled (one frame per ~0.8 s per turn, not per token) and capped — past the
# cap the bubble simply stops growing; the final message still arrives whole.

_STREAM_FLUSH_S = 0.8
_STREAM_MAX_CHARS = 64_000
_STREAM_STALE_S = 600.0  # a turn whose end never fired must not pin its buffer forever

_stream_lock = threading.Lock()
_stream_turns: "dict[str, dict[str, Any]]" = {}  # turn key -> {profile, parts, chars, last_flush, at}

# The stream guard (2026-10-23): only turns triggered by an incoming chat frame may render
# in the chat. A stream that STARTS after this window expires belongs to an internal run
# (self-improvement review, cron, subagent) — it accumulates silently and is filed to the
# syslog profile at stream end, never rendered as a chat bubble.
# One-shot arming: set when a chat message is delivered, consumed by the FIRST stream that
# starts afterwards — that stream is the reply's. A stream whose turn key matches the live
# turn is the same reply continuing across tool calls. Anything else (self-improvement
# review fork, cron, subagent) is internal: it accumulates silently and is filed to the
# syslog profile at stream end, never rendered as a chat bubble. The time window this
# replaces (600 s from delivery) broke BOTH ways on long turns: model calls past the window
# lost the typewriter mid-reply, and a review forked inside the window still leaked (16:0x).
# Which inbound message the CURRENT task is answering. A single instance field was shared by every
# concurrent turn on this node (owner runs several profiles on one Hermes), so a reply could inherit
# another chat's msg_id. ContextVar follows the task, not the object.
def _plugin_version() -> str:
    """`<plugin.yaml version>+<8-char code hash>`, read **fresh** every call.

    The gateway shows it under /api/v1/nodes. Without it "which machine is running the new plugin"
    was unanswerable, and a two-day-old install on one node silently lacked receipts while every
    other node had them (2026-10-27).

    It is deliberately not cached in a module global (A-424, 2026-11-25): Hermes' in-process
    ``reload-plugins`` re-discovers the plugin code without reconnecting the link, so a value
    frozen at import kept the gateway showing the *previous* deploy's hash. Reading it at every
    report means a reload — or even just the periodic heartbeat — publishes the version of the
    code that is now on disk.
    """
    return _version.plugin_version()

#: Hermes 核心版本，懒取一次。`agent_version` 一直装的是**插件**版本（`<plugin.yaml>+<代码哈希>`），
#: 于是"这台节点跑的 Hermes 是哪个版本"在客户端里根本看不到 —— 详情页要显示它，就必须真的上报。
#: 用 `hermes --version` 而不是猜文件路径：安装方式有 git/pip 两种，只有 CLI 自己知道答案。
_HERMES_VERSION: Optional[str] = None


def hermes_core_version() -> str:
    """节点跑的 Hermes 核心版本。

    首选**进程内**的 `get_version_info()`（core 自己的取数，不需要起子进程，也不会因为 PATH
    里没有 `hermes` 而拿不到）；`derived_version` 才是带距离/提交号的那串（`0.21.5+7347.gb3943cb.dirty`），
    `base_version` 只有主干号。两条都失败再退回解析 `hermes --version`。
    """
    global _HERMES_VERSION
    if _HERMES_VERSION is not None:
        return _HERMES_VERSION
    try:
        from hermes_cli.version_info import get_version_info  # type: ignore

        info = get_version_info()
        derived = getattr(info, "derived_version", "") or ""
        base = getattr(info, "base_version", "") or ""
        dirty = bool(getattr(info, "dirty", False))
        value = derived or base
        if value and dirty and ".dirty" not in value:
            value = f"{value}.dirty"
        if value:
            _HERMES_VERSION = value
            return _HERMES_VERSION
    except Exception:  # noqa: BLE001 - 版本号永远不该弄坏链路
        pass
    import shutil
    import subprocess
    exe = shutil.which("hermes")
    if not exe:
        _HERMES_VERSION = ""
        return _HERMES_VERSION
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=8).stdout
        # 形如 `Hermes Agent v0.22.0+1.ge082111.dirty (2026.9.24) · stable · local e082111876dc`
        m = re.search(r"\bv(\d[^\s()]*)", out)
        _HERMES_VERSION = m.group(1) if m else ""
    except Exception:  # noqa: BLE001
        _HERMES_VERSION = ""
    return _HERMES_VERSION

_INSTANCE_ID = uuid.uuid4().hex[:12]
_current_msg_id: "contextvars.ContextVar[str]" = contextvars.ContextVar(
    "hermeslink_current_msg_id", default="")

_expect_reply: "dict[str, float]" = {}      # profile -> monotonic at delivery; popped on arm
_live_turn: "dict[str, str]" = {}           # profile -> turn key of the streaming reply


def _stream_key(kwargs: Dict[str, Any]) -> str:
    return str(kwargs.get("turn_id") or kwargs.get("session_id") or "")


def _broadcast_stream(profile: str, text: str, *, final: bool, msg_id: str = "") -> None:
    for adapter in list(_LIVE_ADAPTERS):
        try:
            adapter.submit_stream(profile, text, final=final, msg_id=msg_id)
        except Exception:
            logger.debug("hermeslink: stream submit failed", exc_info=True)


def _take_streamed_answer_id(profile: str, content: str) -> str:
    """开流时铸的那条 id，交给紧接着落地的最终消息。

    为什么需要：草稿气泡和正式消息只有在**同一个 LazyColumn key**（`m:<id>`）上才是"就地替换"，
    否则每条回答结束时那个气泡被销毁重建一次（图片重载、长文重排 —— owner 的"整个气泡重新加载"）。
    流帧在最终消息之前发出，客户端只能靠流帧得知这个 id，所以 id 必须在开流时就铸好。

    只在"这条出站消息就是这个流"时才让出 id：文本是流式累计文本的前缀（或反之），且长度接近。
    对不上就返回空串 —— 调用方照旧铸新 id，行为与今天完全一致（宁可保留一次重建，也不能撞 id）。
    """
    if not content:
        return ""
    with _stream_lock:
        key = _live_turn.get(profile)
        st = _stream_turns.get(key) if key else None
        if not st or st.get("internal"):
            return ""
        claimed = str(st.get("msg_id") or "")
        if not claimed:
            return ""
        streamed = "".join(st.get("parts") or []).strip()
        if not streamed:
            return ""
        body = content.strip()
        a, b = streamed, body
        close = min(len(a), len(b)) / max(1, max(len(a), len(b)))
        if close < 0.6:
            return ""
        if not (b.startswith(a[:120]) or a.startswith(b[:120])):
            return ""
        st["msg_id"] = ""          # 只让一次：下一帧/下一条消息自己铸 id
        return claimed


# ------------------------------------------------------------------ 静默投递（cron 空输出）
# cron 脚本什么都没打印时，Hermes 仍会送来一份"文档"给适配器：`# Cron Job: …`、
# `**Job ID:** …`、`**Status:** silent (empty output)`。渲染层把它当空状态行丢掉，最后只剩
# 一个游离的 `-`，于是在 App 里变成每五分钟一条只有一个破折号的消息（devbox，2026-11-02：
# proxy-autofix / wuxian-watchdog / binance-engine-watchdog）。根治在 hermes 核心（空输出该返回
# 空字符串），这里是适配器侧的兜底：这种纯元数据文档根本不投递。
_CRON_HEADING = re.compile(r"^#{1,6}\s")
_CRON_LABEL = re.compile(r"^\*\*([^*:\n]{1,40}):\*\*")
_CRON_DIVIDER = re.compile(r"^(?:-{3,}|\*{3,}|_{3,}|[-*_])$")
# 只有这些标签算元数据。普通消息以 `**Done:** 修好了` 开头时它是正文，不是头部字段。
_CRON_LABEL_KEYS = frozenset({
    "job id", "job", "run time", "mode", "status", "id", "name", "cron", "schedule", "next run",
    "duration", "created", "updated", "attempt", "exit code", "exit status", "output", "prompt",
    "model", "session", "profile", "node", "script", "result", "summary", "tokens", "cost",
})
_STATUS_SILENT = re.compile(r"\*\*\s*status\s*\*\*\s*:?\s*silent", re.I)
_CRON_TITLE = re.compile(r"^#{1,6}\s*cron\s+job", re.I)


def _silent_delivery_reason(text: Any) -> str:
    """这次投递里没有给人看的东西吗（空串 = 照常发）。

    刻意保守：只剥**开头那一段头部块**，块后面任何一行都算正文，有一行就发；`- a` 这种列表
    也不是分隔线（分隔线要求整行只有一个 `-`/`---`/`***`）。只有在拿到明确的 cron 信号
    （`# Cron Job` 标题、`**Status:** silent`、或两条以上元数据字段）时才判定静默 ——
    一条只有 `## 标题` 的消息仍然要发。
    """
    raw = "" if text is None else str(text)
    if not raw.strip():
        return "empty"
    lines = raw.splitlines()
    i = 0
    labels = 0
    heading_cron = False
    while i < len(lines):
        s = lines[i].strip()
        if not s or _CRON_DIVIDER.match(s):
            i += 1
            continue
        if _CRON_HEADING.match(s):
            if _CRON_TITLE.match(s):
                heading_cron = True
            i += 1
            continue
        m = _CRON_LABEL.match(s)
        if m and m.group(1).strip().lower() in _CRON_LABEL_KEYS:
            labels += 1
            i += 1
            continue
        break
    body = [l for l in lines[i:] if l.strip() and not _CRON_DIVIDER.match(l.strip())]
    if body:
        return ""
    has_content_line = any(l.strip() and not _CRON_DIVIDER.match(l.strip()) for l in lines)
    if _STATUS_SILENT.search(raw):
        return "cron header, status=silent, no body"
    if heading_cron:
        return "cron header with no body"
    if labels >= 2:
        return f"metadata-only document ({labels} fields, no body)"
    # 整篇真的只有分隔线/空白才算静默。只有一个标题（`## 明天的计划`）或一个字段的消息照发 ——
    # "看起来像头部"不等于"没有内容"。
    return "" if has_content_line else "separators only"


def _file_syslog(text: str) -> None:
    """Hand an internal run's full output to every live adapter for the syslog profile."""
    for adapter in list(_LIVE_ADAPTERS):
        try:
            adapter.submit_syslog(text)
        except Exception:
            logger.debug("hermeslink: syslog submit failed", exc_info=True)


def _on_stream_start(**kwargs: Any) -> None:
    profile = _profile_from_session(kwargs.get("session_id"))
    if profile is None:
        return  # a Telegram/CLI/cron turn: not our chat, not our bubble
    key = _stream_key(kwargs)
    now = time.monotonic()
    with _stream_lock:
        stale = [k for k, st in _stream_turns.items() if now - st["at"] > _STREAM_STALE_S]
        for k in stale:
            _stream_turns.pop(k, None)
        # The guard: live only if a delivered message ARMED this stream (first stream of the
        # reply), the turn ANSWERS an injected message (has_user_message: platform delivery or
        # a queued async event — delegation result, cron prompt), or it continues the
        # registered live turn (same turn key across tool calls). A self-review fork replays
        # history without persisting a user message, so it stays internal.
        # A redirect re-arms, so the interrupting turn takes the bubble and the interrupted
        # one files to syslog — its tail is superseded text either way.
        if _expect_reply.pop(profile, None) is not None or kwargs.get("has_user_message"):
            _live_turn[profile] = key
        internal = _live_turn.get(profile) != key
        _stream_turns[key] = {"profile": profile, "parts": [], "chars": 0, "last_flush": 0.0,
                              "at": now, "internal": internal,
                              # 这条回答最终那条消息的 id：开流就定下来，流帧带出去，最终消息沿用。
                              # 客户端靠它让草稿气泡与正式气泡同 key（就地替换，不销毁重建）。
                              "msg_id": f"n-{uuid.uuid4().hex[:12]}"}


def _on_stream_delta(**kwargs: Any) -> None:
    # kind="reasoning" deltas are the model's private scratchpad — the bubble shows the answer.
    if str(kwargs.get("kind") or "text") != "text":
        return
    key = _stream_key(kwargs)
    with _stream_lock:
        st = _stream_turns.get(key)
        if st is None:
            return
        delta = str(kwargs.get("delta") or "")
        if not delta or st["chars"] >= _STREAM_MAX_CHARS:
            return
        st["parts"].append(delta)
        st["chars"] += len(delta)
        st["at"] = time.monotonic()
        if st.get("internal"):
            return  # accumulate only; the whole text is filed to syslog at stream end
        now = st["at"]
        due = now - st["last_flush"] >= _STREAM_FLUSH_S
        text = "".join(st["parts"]) if due else ""
        if due:
            st["last_flush"] = now
    if due:
        _broadcast_stream(st["profile"], text, final=False, msg_id=str(st.get("msg_id") or ""))


def _on_stream_end(**kwargs: Any) -> None:
    key = _stream_key(kwargs)
    with _stream_lock:
        st = _stream_turns.pop(key, None)
        if st is None:
            return
        text = "".join(st["parts"])
        internal = bool(st.get("internal"))
        # NB: stream_end fires per MODEL CALL, not per turn — do NOT clear the live
        # registration here, or the second model call of a tool-loop turn would classify
        # itself internal. Staleness is harmless: arming replaces the registration, and an
        # internal fork's key never matches it.
    if internal:
        clean = text.strip()
        if len(clean) >= 80:
            logger.info("hermeslink: internal run filed to syslog profile (chars=%d)", len(clean))
            _file_syslog(clean)
        return
    if text:
        # final=True only closes the growth window; the persisted answer is the message frame.
        # 带上开流时铸的 id：客户端用它当草稿 key，正式消息沿用同一个 id 才能就地替换。
        _broadcast_stream(st["profile"], text, final=True, msg_id=str(st.get("msg_id") or ""))

try:  # scope-aware credential reader used by every bundled platform adapter
    from gateway.platforms._shared import get_scoped_secret as _scoped_secret
except Exception:  # pragma: no cover - older Hermes without _shared
    _scoped_secret = None


def _secret(name: str, default: str = "") -> str:
    """Read a credential the way the gateway expects.

    ``.env`` is loaded into Hermes' own secret scope, **not** exported into
    ``os.environ`` — verified: ``/proc/<gateway>/environ`` contains no platform vars. A bare
    ``os.environ.get(...)`` therefore returns ``''``, the platform looks unconfigured, and
    ``_enable_plugin_platform`` skipped it at startup with no error anywhere. Read the scoped
    secret first and keep ``os.environ`` as the last resort (tests, cron, plain scripts).
    """
    value = None
    if _scoped_secret is not None:
        try:
            value = _scoped_secret(name, None, external_fallback=True)
        except Exception:
            value = None
    if value is None:
        value = os.environ.get(name)
    return str(value).strip() if value is not None else default


def _versioned_icon(app: Dict[str, Any]) -> Dict[str, Any]:
    """Cache-bust a mini-app icon URL with the icon file's content digest (#5).

    The icon URL used to be frozen at publish time, so a favicon whose *bytes* changed stayed
    cached on the device — Coil (Android) and WKWebView (macOS) key an image by its URL, so the
    same URL never re-fetches. When the node tells us where the icon's source lives
    (``icon_file``, or an ``icon`` that is itself a local ``file:`` path) fold the digest into
    the URL as a ``v=`` query parameter: identical content keeps the same URL, changed content
    gets a new one.
    """
    out = dict(app)
    icon = str(out.get("icon") or "").strip()
    if not icon:
        return out
    src = str(out.get("icon_file") or "").strip()
    if not src and icon.startswith("file:"):
        src = icon[len("file:"):]
    if not src:
        return out
    try:
        payload = Path(src).expanduser().read_bytes()
    except Exception:
        return out
    digest = hashlib.sha256(payload).hexdigest()[:12]
    parts = urlsplit(icon)
    if not parts.scheme:
        # A glyph / relative icon has no URL to cache-bust; leave it untouched.
        return out
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["v"] = digest
    out["icon"] = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return out


def _manifest_fingerprint(apps: List[Dict[str, Any]]) -> str:
    """Stable digest of the manifest content the App renders (slug/title/url/icon/raw).

    Tells a real content change apart from a no-op poll: identical content must not re-push
    every heartbeat, or the gateway would broadcast a ``manifest`` event to every App every
    30s. The icon digest folded in by :func:`_versioned_icon` is part of the content, so a
    changed favicon counts as a change.
    """
    canonical = json.dumps(apps, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _direct_tls_ready() -> bool:
    """直连端点用自签证书：只有明确信任它时才走直连，否则一次上传要先白付一次握手失败。

    两种配法：``HERMESLINK_CA_FILE`` 指向网关证书的副本（推荐），或 ``HERMESLINK_INSECURE=1``
    （有日志警告，仅供临时排障）。
    """
    import os as _os
    if _os.environ.get("HERMESLINK_INSECURE") == "1":
        return True
    ca = _os.environ.get("HERMESLINK_CA_FILE", "").strip()
    return bool(ca and Path(ca).is_file())


def _ssl_context():
    """TLS for the gateway link.

    The gateway's direct endpoint (``https://<public-ip>:50191``) is self-signed on purpose — the App
    pins that leaf cert and the tunnel hostname has its own public cert. A node that must reach the
    gateway WITHOUT the tunnel (the VPN-less path) has to trust that cert explicitly: either point
    ``HERMESLINK_CA_FILE`` at a copy of it, or accept the risk with ``HERMESLINK_INSECURE=1``
    (logged loudly).

    Both hosts must stay trusted at the same time. ``ssl.create_default_context(cafile=ca)`` does
    **not** add to the default store — it *replaces* it, so a node configured for the direct path
    immediately lost the tunnel: ``wss://gateway.example.com`` is signed by a public CA that is not in
    the self-signed file, and the failed handshake surfaced as ``connect timed out after 30s``
    (not a certificate error), which reads like a dead network. Build the system-trust context
    first and *append* the extra CA with ``load_verify_locations`` so tunnel + direct both verify.
    """
    ca = _secret("HERMESLINK_CA_FILE")
    if ca:
        try:
            import ssl as _ssl
            ctx = _ssl.create_default_context()   # system trust store (tunnel hostname)
            ctx.load_verify_locations(cafile=ca)  # append: direct self-signed CA stays trusted too
            return ctx
        except Exception:
            logger.warning("hermeslink: HERMESLINK_CA_FILE=%s could not be loaded", ca, exc_info=True)
    if _env_flag("HERMESLINK_INSECURE"):
        import ssl as _ssl
        ctx = _ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = _ssl.CERT_NONE
        logger.warning("hermeslink: TLS verification DISABLED by HERMESLINK_INSECURE=1")
        return ctx
    return None


def _proxy_url() -> Optional[str]:
    """Outbound HTTP proxy for the gateway link, when the host has no direct egress.

    Some hosts reach the internet only through a proxy (the Telegram channel already uses
    TELEGRAM_PROXY there). Without this the adapter dials direct, fails with a bare
    "Connect call failed" that looks like a dead gateway, and the node stays offline forever.
    """
    val = _secret("HERMESLINK_PROXY")
    return val or None


def _env_flag(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in _TRUTHY


def _default_node_id() -> str:
    try:
        host = socket.gethostname().split(".")[0]
    except Exception:
        host = "unknown-node"
    return host.strip().lower() or "unknown-node"


class _FatalLinkError(Exception):
    """Unrecoverable link error (bad token, rejected protocol version)."""


def _resolve_platform() -> Any:
    """Return a Platform member for this plugin — never ``None``.

    ``Platform("hermeslink")`` only resolves once the platform plugin is registered
    (``Platform._missing_`` consults ``platform_registry``). Adapters are also built
    outside that path — direct construction in tests, and the cron standalone sender —
    and a ``None`` platform is not cosmetic: ``gateway/session.py`` derives the session
    key with ``source.platform.value``, so ``None`` raises ``AttributeError`` *inside*
    inbound dispatch. That exception used to unwind the reader loop, which looked like a
    reconnect storm while every delivered message was silently dropped.
    """
    try:
        platform = Platform("hermeslink")
    except Exception:
        platform = None
    if platform is not None:
        return platform
    # Same member _missing_ would create; caching it makes later lookups identity-stable.
    with contextlib.suppress(Exception):
        return Platform._add_pseudo_member("hermeslink")
    return "hermeslink"


# Reconciliation states for a send that timed out waiting for the gateway's ack (#45/#48).
_RECONCILE_STORED = "stored"        # the message is stored, with this seq
_RECONCILE_NOT_STORED = "not_stored"  # the gateway answered 404: definitively not stored
_RECONCILE_UNKNOWN = "unknown"      # the read could not be made (no session / 401 / error)


def _reconcile_success(msg_id: Optional[str], seq: Optional[int]) -> SendResult:
    """A success ``SendResult`` carrying the gateway's stored seq (#45/#48, P-379).

    ``seq`` is the gateway's stored cursor — the delivery proof. It comes from the ack when
    there is one, or from the read-only reconcile when the ack was lost; it is ``None`` when
    neither could supply it (the frame was still written, which P-379 treats as delivered).
    Defensive: an older core whose ``SendResult`` has no ``seq`` field degrades to
    ``message_id``-only instead of raising, so the caller still sees ``success=True`` (no
    re-send).
    """
    try:
        return SendResult(success=True, message_id=msg_id, seq=seq)
    except TypeError:
        result = SendResult(success=True, message_id=msg_id)
        with contextlib.suppress(Exception):
            result.seq = seq  # type: ignore[attr-defined]
        return result


def _direct_first_media_urls(server: str, direct_urls: List[str], media_id: str,
                             uri: str = "") -> List[str]:
    """附件下载的候选 URL，**直连端点优先**（owner 硬口径 2026-11-23：节点一律 IP 直连）。

    网关在 attachments 帧里签发的 ``uri`` 用的是它的**公网域名**（Cloudflare 隧道）——旧
    代码把它排在第一位，于是"配置已直连"的节点取附件仍绕海外 CF 边缘。签名只绑 ``media_id``
    + ``exp``（``media_sign._mac``，与 origin 无关），所以把同一段 ``exp=…&sig=…`` 查询原样
    搬到本节点真正在用的端点上，签名照样有效。

    顺序：广播的直连地址（装/信了 CA 才敢试，与上传同口径）→ ``server``（本节点自己的端点）
    → 原 ``uri``（最后兜底，只有直连全挂时才会走到）。

    放在模块级（不挂实例）是刻意的：``_ensure_local_media`` 会被只带了若干 ``self`` 字段的
    测试替身调用（见 gw/tests/node_media_fetch_test.py 的 ``Node``），替身没有 ``_direct_urls``，
    用 ``getattr`` 取值才不会把"没有这条链路的替身"判成缺陷。
    """
    signature = ("?" + urlsplit(uri).query) if (uri and urlsplit(uri).query) else ""
    out: List[str] = []
    if direct_urls and _direct_tls_ready():
        for base in direct_urls:
            out.append(f"{str(base).rstrip('/')}/m/{media_id}{signature}")
    if server:
        base = server.replace("wss://", "https://").replace("ws://", "http://").rstrip("/")
        out.append(f"{base}/m/{media_id}{signature}")
    if uri:
        out.append(uri)
    return list(dict.fromkeys(u for u in out if u))


class HermesLinkAdapter(BasePlatformAdapter):
    """Channel adapter: this node's outbound, always-on link to the gateway."""

    #: 本平台**没有消息编辑能力**（网关只接受新消息，没有 edit 端点）。如实声明，core 的流式
    #: consumer 就不会走"先发一条带游标 ▉ 的预览、最后再 edit 成完整答案"的兜底路径 ——
    #: 那条路径在我们这里会把预览当普通消息永久落库，于是"一段回答变两个气泡"（38643/38645）。
    #: 流式体验由本适配器自己的打字机（op=stream 帧，客户端只画草稿）提供，不依赖 core 的 consumer。
    SUPPORTS_MESSAGE_EDITING = False

    def __init__(self, config: PlatformConfig):
        super().__init__(config=config, platform=_resolve_platform())
        extra = dict(getattr(config, "extra", None) or {})

        self.server = str(extra.get("server") or _secret("HERMESLINK_SERVER")).strip().rstrip("/")
        self.token = str(extra.get("token") or _secret("HERMESLINK_TOKEN")).strip()
        self.node_id = str(
            extra.get("node") or _secret("HERMESLINK_NODE") or _default_node_id()
        ).strip()

        backoff = extra.get("reconnect_backoff") or _secret("HERMESLINK_RECONNECT_BACKOFF")
        self._backoff: List[float] = self._parse_backoff(backoff)

        self.max_message_length = int(
            extra.get("max_message_length") or DEFAULT_MAX_MESSAGE_LENGTH
        )

        # Connection state
        self._ws: Any = None
        self._session: Any = None
        self._reader_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._reconnect_task: Optional[asyncio.Task] = None
        self._connected = False
        self._closing = False
        # The hook fires from the agent turn; the socket write must run on this loop.
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        # Cursor for offline backlog draining (monotonic per gateway). Persisted on every ack:
        # without that, any process restart replays the WHOLE backlog as if it were new
        # (measured: a restart re-delivered the entire day as fresh user turns).
        #
        # The file carries the node it belongs to. One file per machine is the common case, but a
        # cursor is only meaningful for the identity that earned it: two nodes on one box (a test
        # node next to the real one, or the same profile under a new name) share the path, and a
        # fresh node inheriting a large cursor skips its ENTIRE backlog — measured 2026-11-04, e2e
        # reconnected with since_seq=73903 and replayed nothing, which read as "backlog is broken".
        # A file without the field predates this check; it is claimed, so existing single-node
        # installs keep their cursor instead of replaying a day of history.
        self._state_file = Path(
            os.environ.get("HERMESLINK_NODE_STATE")
            or "~/.hermes/hermeslink-node-state.json"
        ).expanduser()
        persisted = 0
        try:
            state = json.loads(self._state_file.read_text())
            owner = str(state.get("node") or "")
            if not owner or owner == self.node_id:
                persisted = int(state.get("since_seq") or 0)
        except Exception:
            pass
        self._since_seq = max(int(extra.get("since_seq") or 0), persisted)
        # 网关在 hello.ack 里通告的直连端点（大 body 不能走 Cloudflare 隧道）。
        self._direct_urls: List[str] = []
        # 心跳自适应（G-363）：节点按自身活跃度选节奏（有帧 → HEARTBEAT_ACTIVE_S；空闲超
        # HEARTBEAT_IDLE_AFTER_S → HEARTBEAT_IDLE_S），网关在 hello.ack / pong 里通告的上限
        # （不慢于它的 stale 窗口）作为天花板，绝不比它更慢。`_last_activity` 由任意收发帧刷新
        # （心跳本身除外），这正是"空闲"的定义。
        # Ceiling on the effective cadence; before the gateway's first hello.ack it is the idle
        # cadence, so a node that has not yet been told anything still beats (never slower than
        # its own idle rate).
        self._heartbeat_interval: float = HEARTBEAT_IDLE_S
        self._last_activity: float = time.monotonic()
        # Fingerprint of the last mini-app manifest this node pushed (#4): the heartbeat
        # re-publishes only when the content changed, so an edited manifest reaches the App
        # without a reconnect while an idle node stays silent.
        self._manifest_fp: str = ""

        # msg_id of the gateway frame currently being delivered, so a send() during
        # streaming can be attributed (and so replies thread onto the right message).
        self._active_msg_id: Optional[str] = None
        # The chat whose turn is running. A tool called during that turn (offer_choices) gets no
        # chat_id in its kwargs, and the card must land in the conversation the user is looking at.
        # ...but a tool runs LATER than the dispatch that started the turn, and by then the field
        # above is already cleared. So remember the last chat an inbound frame named, with a
        # timestamp: a card posted minutes after the message is still for that conversation.
        self._last_chat_id: Optional[str] = None
        self._last_chat_at: float = 0.0

        # Live interactive cards (model picker / slash-command confirm / choice picker) whose
        # tap must call back into *this process*. Keyed by card_id; a card whose entry is gone
        # (gateway restarted, prompt expired) is reported as expired instead of silently doing
        # nothing — a dead button that claims success is worse than an honest "rerun the command".
        self._cards: Dict[str, Dict[str, Any]] = {}

        # In-flight message frames awaiting the gateway's ack (msg_id -> asyncio.Future resolving
        # to the ack frame). Only `message` frames are acked; send_document waits on this to obtain
        # the stored seq — the delivery proof that the attachment is actually referenced by
        # messages.attachments, not merely "uploaded".
        self._pending_acks: Dict[str, "asyncio.Future[Any]"] = {}

        # Background delivery verification tasks (M-455). When the ack-timeout reconcile window is
        # exhausted without a definitive "stored", the send is still a success (the frame write is
        # the delivery proof) but we keep checking in the background so a row that lands much later
        # is recorded instead of silently lost. The set keeps strong refs so the tasks are not
        # garbage-collected mid-flight; each task discards itself when done.
        self._bg_verifications: "set[asyncio.Task[Any]]" = set()
        # Last outcome each background verifier reached, keyed by msg_id (observability/tests):
        # ("stored", seq) once the row is seen, else ("not_stored"/"unknown", None) at the deadline.
        self._bg_outcomes: Dict[str, "tuple[str, Optional[int]]"] = {}

        # Approvals we have posted and are still waiting on, keyed by session_key.
        #
        # Hermes has its own clock: `approvals.timeout` (default 300s) fail-closed. When it expires,
        # the turn runner posts the "APPROVAL_TIMED_OUT_NOTICE" text through `send()` — but nothing
        # ever told the gateway the card was dead, so the row stayed unresolved and the owner's
        # Decisions queue filled with cards nobody can answer (measured: 9 pending, 4 of them
        # approvals whose timeout notice is sitting in the chat at seq 13196 / 14995).
        # The gate for this dict is `send()`: the notice arriving for a profile that has a live
        # approval IS the timeout signal, and it is turned into a real resolution frame.
        self._live_approvals: Dict[str, Dict[str, Any]] = {}

        # Profiles this node publishes as contacts. v1 serves ONE profile per adapter
        # instance: the source carries no profile, so `build_source` resolves the owning
        # profile (gateway.profile_routes aside — not verified for this platform yet).
        # Do not auto-discover ~/.hermes/profiles here: claiming a profile this adapter does
        # not route would put a contact in the app that answers with the wrong agent.
        self._profiles: List[str] = [
            str(p).strip()
            for p in (extra.get("profiles")
                      or _secret("HERMESLINK_PROFILES", "default").split(","))
            if str(p).strip()
        ]

        _LIVE_ADAPTERS.add(self)
        logger.info(
            "hermeslink adapter constructed: server=%s node=%s backoff=%s",
            self.server or "<unset>", self.node_id, self._backoff,
        )

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _parse_backoff(raw: Any) -> List[float]:
        if not raw:
            return list(DEFAULT_RECONNECT_BACKOFF)
        if isinstance(raw, (list, tuple)):
            items = raw
        else:
            items = str(raw).replace(";", ",").split(",")
        out: List[float] = []
        for item in items:
            item = str(item).strip()
            if not item:
                continue
            try:
                value = float(item)
            except ValueError:
                continue
            if value > 0:
                out.append(value)
        return out or list(DEFAULT_RECONNECT_BACKOFF)

    @property
    def name(self) -> str:
        return "hermeslink"

    def normalize_user_id(self, user_id: str) -> Optional[str]:
        """The gateway is a single trusted peer; identity is the node itself."""
        return (user_id or "").strip() or None

    def _ws_url(self) -> str:
        if not self.server:
            raise _FatalLinkError("no server configured (extra.server / HERMESLINK_SERVER)")
        url = self.server
        parsed = urlparse(url)
        if parsed.scheme in ("http", ""):
            url = "ws://" + url.split("://", 1)[-1]
        elif parsed.scheme == "https":
            url = "wss://" + url.split("://", 1)[-1]
        if not url.endswith("/node"):
            url = url.rstrip("/") + "/node"
        return url

    async def _send_frame(self, payload: Dict[str, Any]) -> None:
        """Write one JSON frame. Raises if the link is down."""
        if self._ws is None or self._ws.closed:
            raise ConnectionError("hermeslink link is not open")
        # aiohttp's send_str is a coroutine — awaiting it is what actually writes the frame.
        await self._ws.send_str(json.dumps(payload, ensure_ascii=False))
        # Any frame but the heartbeat itself counts as activity for the adaptive cadence (G-363).
        if payload.get("op") != "ping":
            self._note_activity()

    def _ping_frame(self) -> Dict[str, Any]:
        """Heartbeat payload, carrying the plugin version read fresh.

        The version used to travel only in ``hello`` (sent once per connection). A node whose
        plugin was reloaded in-process kept the old link, so the gateway never learned the new
        hash and the client showed "upgrade available" forever (A-424). Piggybacking it on every
        beat makes a reload visible within one heartbeat, no reconnect required; the gateway
        updates the stored value only when it actually changes.
        """
        return {
            "op": "ping",
            "node": self.node_id,
            "since_seq": self._since_seq,
            "plugin_version": _plugin_version(),
        }

    def request_version_announce(self) -> None:
        """Publish the current plugin version now, if the link is up.

        Hermes calls this plugin's ``register()`` again when it re-discovers code on
        ``reload-plugins`` (``gateway.run_plugin_rewire``); ringing the live adapters here means a
        reload is reflected on the gateway immediately instead of at the next heartbeat.
        Thread-safe by design: it may be called from the discovery thread, so it hops onto the
        adapter's event loop.
        """
        loop = self._loop
        if loop is None or loop.is_closed() or not self._connected or self._closing:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._send_frame(self._ping_frame()), loop)
        except Exception:  # noqa: BLE001 - an announce must never take the link down
            logger.debug("hermeslink: version announce failed", exc_info=True)

    def _on_ack(self, frame: Dict[str, Any]) -> None:
        """Resolve the send_document delivery proof for the acked msg_id.

        The gateway acks every node `message` frame with `{"op":"ack","msg_id":...,"seq":N}` on
        success or `{"op":"ack","msg_id":...,"error":...}` on rejection (unknown media_id, too many
        attachments …). The future only exists while a send_document is waiting, so a stray ack is
        dropped silently — it is not a message and must not be mistaken for one.
        """
        msg_id = str(frame.get("msg_id") or "")
        fut = self._pending_acks.get(msg_id)
        if fut is not None and not fut.done():
            fut.set_result(frame)

    async def _send_frame_await_ack(
        self, payload: Dict[str, Any], timeout: float = ACK_TIMEOUT_S
    ) -> Optional[Dict[str, Any]]:
        """Send one message frame and wait for the gateway's ack; returns the ack frame or None.

        The future is registered BEFORE the write so the ack cannot slip in between. A None return
        means the frame went out but no ack arrived within `timeout` — the caller decides whether
        that counts as delivered.
        """
        msg_id = str(payload.get("msg_id") or "")
        loop = asyncio.get_running_loop()
        fut: "asyncio.Future[Any]" = loop.create_future()
        self._pending_acks[msg_id] = fut
        try:
            await self._send_frame(payload)
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._pending_acks.pop(msg_id, None)

    # ---------------------------------------------------------------- typing

    async def send_typing(self, chat_id: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        """Tell the App the agent is working — the equivalent of Telegram's typing bubble.

        Hermes calls this once when the message arrives and then every ~2s from ``_keep_typing``
        until the turn ends, where ``stop_typing`` clears it. The frames are hints, not messages:
        the gateway relays them without storing anything (no seq, never in history), and the App
        expires them by itself after a few seconds of silence.
        """
        await self._typing_frame(chat_id, metadata, True)

    async def stop_typing(self, chat_id: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        await self._typing_frame(chat_id, metadata, False)

    async def _report_models(self, providers: Optional[list] = None) -> None:
        """Send this node's model catalogue to the gateway (`op=models`)."""
        if providers is not None:
            payload = {
                "providers": [
                    {
                        "slug": str(p.get("slug") or ""),
                        "label": str(p.get("label") or p.get("name") or p.get("slug") or ""),
                        "models": [str(m) for m in (p.get("models") or [])],
                    }
                    for p in providers
                    if isinstance(p, dict) and p.get("slug")
                ],
            }
            await self._send_models(payload)
            return

        def collect() -> Dict[str, Any]:
            from hermes_cli.model_switch_providers import list_picker_providers
            from gateway.run import _load_gateway_config
            from hermes_cli.config import get_compatible_custom_providers
            # The App's per-node handoff dropdown must show the FULL catalogue the moment the node
            # connects — not after the user happens to type /model. So build the same listing the
            # /model picker builds, from the same source (config.yaml's providers/custom endpoints).
            # Cache-only + probe_current_custom_provider=True mirrors /model's listing_kwargs: live
            # probes dropped the Copilot catalogue entirely (3 models instead of 35), so a full
            # probe here is strictly worse.
            cfg = _load_gateway_config() or {}
            model_cfg = cfg.get("model", {})
            if not isinstance(model_cfg, dict):
                model_cfg = {}
            providers = list_picker_providers(
                current_provider=model_cfg.get("provider", "openrouter"),
                current_base_url=model_cfg.get("base_url", ""),
                current_model=model_cfg.get("default", ""),
                user_providers=cfg.get("providers"),
                custom_providers=get_compatible_custom_providers(cfg),
                excluded_providers=cfg.get("model_catalog", {}).get("excluded_providers"),
                max_models=50, include_moa=True,
                non_blocking_catalogs=True, probe_custom_providers=False,
                probe_current_custom_provider=True,
            )
            return {
                "providers": [
                    {
                        "slug": str(p.get("slug") or p.get("provider") or ""),
                        "label": str(p.get("label") or p.get("name") or p.get("slug") or ""),
                        "models": [str(m) for m in (p.get("models") or [])],
                    }
                    for p in providers
                ],
            }

        try:
            payload = await asyncio.to_thread(collect)
        except Exception as exc:
            logger.debug("hermeslink: model catalogue unavailable: %s", exc)
            return
        await self._send_models(payload)

    async def _send_models(self, payload: Dict[str, Any]) -> None:
        try:
            await self._send_frame({"op": "models", "node": self.node_id, **payload})
            total = sum(len(p["models"]) for p in payload.get("providers") or [])
            logger.info("hermeslink: reported %d model(s) in %d provider(s)",
                        total, len(payload.get("providers") or []))
        except Exception as exc:
            logger.debug("hermeslink: models frame dropped: %s", exc)

    async def _typing_frame(self, chat_id: str, metadata: Optional[Dict[str, Any]], active: bool) -> None:
        profile = str((metadata or {}).get("profile") or chat_id or self._default_profile())
        try:
            await self._send_frame({"op": "typing", "target": {"profile": profile}, "active": active})
        except Exception as exc:  # a UI hint must never be the reason a turn fails
            logger.debug("hermeslink: typing frame dropped (%s): %s", profile, exc)

    # ------------------------------------------------------------- lifecycle

    async def connect(self, *, is_reconnect: bool = False) -> bool:
        """Dial the gateway and start the reader. Returns True once linked."""
        if not AIOHTTP_AVAILABLE:
            logger.error("hermeslink: aiohttp unavailable — cannot connect")
            return False
        if self._closing:
            return False
        if self._connected and not is_reconnect:
            return True

        try:
            url = self._ws_url()
        except _FatalLinkError as exc:
            logger.error("hermeslink: %s", exc)
            return False

        if self._session is None or self._session.closed:
            # A connector of our own, on purpose: the gateway patches the process-wide TLS stack
            # (truststore), and a session built from defaults then failed to connect on macOS with
            # nothing but "Connect call failed" — while the very same interpreter could open the same
            # URL standalone. Pinning AF_INET + our own ssl context + trust_env=False removes both
            # the resolver and the ambient-trust variables from the path.
            connector = aiohttp.TCPConnector(
                ssl=_ssl_context(), family=socket.AF_INET, force_close=True,
            )
            self._session = aiohttp.ClientSession(connector=connector, trust_env=False)

        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        attempt = 0
        while not self._closing:
            try:
                self._ws = await self._session.ws_connect(
                    url, headers=headers, heartbeat=None, timeout=30, proxy=_proxy_url()
                )
                self._connected = True
                self._loop = asyncio.get_running_loop()
                attempt = 0
                logger.info("hermeslink: link open -> %s", url)

                _pv = _plugin_version()  # fresh at connect: a reload since the last link is published here
                await self._send_frame({
                    "op": "hello",
                    "instance": _INSTANCE_ID,
                    # 兼容：`agent_version` 历史上装的是插件版本，老网关照旧能读。
                    "agent_version": _pv,
                    "plugin_version": _pv,
                    "hermes_version": hermes_core_version(),
                    "protocol": PROTOCOL_VERSION,
                    "node": self.node_id,
                    "profiles": self._profiles,
                    "since_seq": self._since_seq,
                })

                self._reader_task = asyncio.create_task(self._read_loop())
                self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
                # Publish this Hermes' own model catalogue so the App can offer a real dropdown when
                # configuring per-node handoff models (a swarm's nodes have different catalogues).
                # Best-effort: a failure here only leaves the App on its free-text fallback.
                asyncio.create_task(self._report_models())
                return True

            except _FatalLinkError:
                raise
            except Exception as exc:
                delay = self._backoff[min(attempt, len(self._backoff) - 1)]
                attempt += 1
                if self._closing:
                    return False
                logger.warning(
                    "hermeslink: connect failed (%s); retry in %.0fs (attempt %d)",
                    exc, delay, attempt,
                )
                await asyncio.sleep(delay)

        return False

    def submit_audit(
        self,
        tool_name: str,
        args: Dict[str, Any],
        result_summary: str,
        *,
        profile: Optional[str] = None,
        session_id: Any = None,
        tool_call_id: Any = None,
        status: Any = None,
        duration_ms: Any = None,
    ) -> None:
        """Hand one audit frame to this link without blocking the agent turn."""
        if not self._connected or self._loop is None or self._loop.is_closed():
            return
        frame = {
            "op": "audit",
            "node": self.node_id,
            "target": {"profile": profile or (self._profiles[0] if self._profiles else "default")},
            "tool_name": tool_name,
            "args": args,
            "result_summary": result_summary,
            "session": session_id,
            "tool_call_id": tool_call_id,
            "status": status,
            "duration_ms": duration_ms,
        }
        try:
            asyncio.run_coroutine_threadsafe(self._send_frame(frame), self._loop)
        except Exception:
            logger.debug("hermeslink: could not schedule audit frame", exc_info=True)

    def submit_stream(self, profile: str, text: str, *, final: bool, msg_id: str = "") -> None:
        """Hand one cumulative stream chunk to this link without blocking the token path.

        Same marshalling discipline as ``submit_audit``: the hook fires on a dispatcher
        thread, the socket write belongs to the adapter's loop. No frame is worth a stall.

        ``msg_id`` 是这条回答**最终那条消息**的 id（开流时铸好）。以前这里发的是
        `_current_msg_id` —— 那是入站用户消息的 id，客户端拿它当草稿 key 会和用户自己的气泡撞 key。
        """
        if not self._connected or self._loop is None or self._loop.is_closed():
            return
        frame = {
            "op": "stream",
            "target": {"profile": profile},
            "node": self.node_id,
            "text": text,
            "final": bool(final),
            "msg_id": str(msg_id or ""),
        }
        try:
            asyncio.run_coroutine_threadsafe(self._send_frame(frame), self._loop)
        except Exception:
            logger.debug("hermeslink: could not schedule stream frame", exc_info=True)

    def submit_syslog(self, text: str) -> None:
        """File an internal run's full output to the syslog profile (the stream guard's sink).

        Same dispatcher discipline as submit_stream: the hook fires on a dispatcher thread,
        the send belongs to the adapter's loop. The syslog profile is an ordinary chat —
        the entry persists, gets a seq, and stays searchable like any other message.
        """
        if not self._connected or self._loop is None or self._loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self.send("syslog", "💾 Internal run log\n\n" + text), self._loop)
        except Exception:
            logger.debug("hermeslink: could not schedule syslog entry", exc_info=True)

    async def disconnect(self) -> None:
        self._closing = True
        self._connected = False
        _LIVE_ADAPTERS.discard(self)
        for task in (self._reader_task, self._heartbeat_task, self._reconnect_task):
            if task is not None and not task.done():
                task.cancel()
        self._reader_task = self._heartbeat_task = self._reconnect_task = None
        if self._ws is not None and not self._ws.closed:
            try:
                await self._ws.close()
            except Exception:
                pass
        self._ws = None
        if self._session is not None and not self._session.closed:
            try:
                await self._session.close()
            except Exception:
                pass
        self._session = None

    # ----------------------------------------------------------------- loops

    async def _read_loop(self) -> None:
        """Consume gateway frames; dispatch payload frames into Hermes."""
        assert self._ws is not None
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        frame = json.loads(msg.data)
                    except json.JSONDecodeError:
                        logger.warning("hermeslink: non-JSON frame ignored")
                        continue
                    # One bad frame must not tear down the link: dispatch errors are logged
                    # and the loop keeps reading. (Before this guard a dispatch exception
                    # ended the loop, so every dropped message masqueraded as a reconnect.)
                    try:
                        await self._dispatch(frame)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception(
                            "hermeslink: dispatch failed for op=%r; frame dropped, link kept",
                            frame.get("op") if isinstance(frame, dict) else type(frame).__name__,
                        )
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.warning("hermeslink: socket error: %s", self._ws.exception())
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("hermeslink: read loop ended: %s", exc)
        finally:
            self._connected = False
            if not self._closing:
                logger.info("hermeslink: link dropped; scheduling reconnect")
                # Tracked so disconnect() can cancel it instead of leaking a pending task.
                self._reconnect_task = asyncio.create_task(self._reconnect())

    async def _heartbeat_loop(self) -> None:
        """Keep the link provably alive; also nudges backlog drains.

        The cadence is re-read every beat (G-363): fast while frames are moving, slower once the
        node has been idle for HEARTBEAT_IDLE_AFTER_S, and never slower than the ceiling the
        gateway advertises (``_heartbeat_interval``).
        """
        try:
            while self._connected:
                idle = (time.monotonic() - self._last_activity) >= HEARTBEAT_IDLE_AFTER_S
                interval = HEARTBEAT_IDLE_S if idle else HEARTBEAT_ACTIVE_S
                await asyncio.sleep(max(1.0, min(interval, self._heartbeat_interval)))
                if not self._connected:
                    return
                try:
                    await self._send_frame(self._ping_frame())
                except Exception:
                    return
                # Re-check the manifest while the link is up: a node whose inventory changed
                # (a re-written HERMESLINK_MINIAPPS_FILE, a new favicon) pushes it here, so the
                # App's foreground rebuilds without waiting for a reconnect (#4 #5). The
                # fingerprint guard means an unchanged manifest sends nothing.
                try:
                    await self.refresh_miniapps()
                except Exception:
                    logger.debug("hermeslink: manifest refresh failed", exc_info=True)
        except asyncio.CancelledError:
            raise

    async def _reconnect(self) -> None:
        if self._closing:
            return
        # A fresh session per attempt keeps the old socket fully released.
        try:
            if self._session is not None and not self._session.closed:
                await self._session.close()
        except Exception:
            pass
        self._session = None
        self._ws = None
        self._closing = False  # allow connect() to retry
        try:
            await self.connect(is_reconnect=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Never let the reconnect task die silently: the link must keep trying.
            logger.warning("hermeslink: reconnect task ended: %s", exc)

    def _note_activity(self) -> None:
        """Reset the idle clock: any frame (in or out, heartbeat excepted) is activity (G-363)."""
        self._last_activity = time.monotonic()

    def _apply_heartbeat_interval(self, frame: Dict[str, Any]) -> None:
        """Adopt the gateway's adaptive heartbeat ceiling (G-363), clamped to a sane band.

        The gateway sends it in ``hello.ack`` and in every ``pong``; a missing or unusable value
        leaves the ceiling untouched (older gateways simply do not send it). It is a *ceiling*:
        the node may still beat faster while it is carrying traffic.
        """
        raw = frame.get("heartbeat_interval")
        try:
            value = float(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return
        if value <= 0:
            return
        self._heartbeat_interval = max(1.0, min(value, 3600.0))

    # -------------------------------------------------------------- dispatch

    async def _dispatch(self, frame: Dict[str, Any]) -> None:
        op = str(frame.get("op") or frame.get("type") or "").strip().lower()
        # Any inbound frame but the heartbeat's own pong is activity (G-363).
        if op != "pong":
            self._note_activity()

        if op == "hello.ack":
            self._since_seq = int(frame.get("since_seq") or self._since_seq)
            # 网关通告的直连地址（与 App 拿到的是同一份事实）。大 body 走公网隧道会被
            # Cloudflare 的 100 秒源站超时掐掉，所以上传优先走这些地址。
            direct = frame.get("direct")
            if isinstance(direct, list):
                self._direct_urls = [str(u).rstrip("/") for u in direct if str(u).strip()]
                if self._direct_urls:
                    logger.info("hermeslink: gateway direct endpoints: %s", ", ".join(self._direct_urls))
            profiles = frame.get("profiles")
            if isinstance(profiles, list) and profiles:
                self._profiles = [str(p) for p in profiles]
            self._apply_heartbeat_interval(frame)
            logger.info(
                "hermeslink: gateway ack (protocol=%s profiles=%s hb=%.0fs)",
                frame.get("protocol"), self._profiles, self._heartbeat_interval,
            )
            await self._publish_miniapps()
            return

        if op == "ack":
            self._on_ack(frame)
            return

        if op == "pong":
            # The gateway re-advertises the adapted interval on every beat (G-363).
            self._apply_heartbeat_interval(frame)
            return

        if op == "deliver":
            await self._on_deliver(frame)
            return

        if op == "approval.resolve":
            await self._on_approval_resolve(frame)
            return

        if op == "card.resolve":
            await self._on_card_resolve(frame)
            return

        if op == "stop":
            await self._on_stop(frame)
            return

        if op == "runtime.get":
            await self._on_runtime_get(frame)
            return

        if op == "pull":
            # Gateway telling us to drain our backlog; nothing to do client-side,
            # the gateway decides what to resend based on our since_seq.
            return

        logger.debug("hermeslink: unhandled op=%r", op)

    async def _on_deliver(self, frame: Dict[str, Any]) -> None:
        text = str(frame.get("text") or "").strip()
        # Message v2: ordered attachments [{"media_id","uri","sha256"}]. The legacy single
        # "media" field (a full URL) still arrives from old app builds.
        attachments = [
            a for a in (frame.get("attachments") or [])
            if isinstance(a, dict) and a.get("media_id")
        ]
        legacy_media = str(frame.get("media") or "").strip()
        if not text and not attachments and not legacy_media:
            return
        target = frame.get("target") or {}
        chat_id = str(target.get("profile") or self._default_profile())
        msg_id = str(frame.get("msg_id") or "")

        seq = frame.get("seq")
        if isinstance(seq, int):
            self._since_seq = max(self._since_seq, seq)
            self._persist_since_seq()
        if isinstance(seq, int):
            await self._send_receipt(chat_id, seq, "delivered")

        # Hermes wants local file paths for vision. The gateway is co-located on this host, so
        # a media_id resolves straight to the media dir — no HTTP fetch, no second copy. The URI
        # stays in raw_message for anything that wants the canonical reference.
        media_urls: list[str] = []
        media_types: list[str] = []
        for att in attachments:
            path = await self._ensure_local_media(str(att["media_id"]), str(att.get("uri") or ""))
            if path:
                media_urls.append(str(path))
                media_types.append(self._media_mime(path))
        if not media_urls and legacy_media:
            # Legacy URL: /m/<id> tail is the id.
            mid = legacy_media.rsplit("/m/", 1)[-1].split("?")[0]
            if mid and "/" not in mid:
                path = await self._ensure_local_media(mid, legacy_media)
                if path:
                    media_urls.append(str(path))
                    media_types.append(self._media_mime(path))

        msg_type = MessageType.TEXT
        if media_urls and any(t.startswith("image/") for t in media_types):
            msg_type = MessageType.PHOTO
        elif media_urls:
            msg_type = MessageType.DOCUMENT

        self._active_msg_id = msg_id or None
        _msg_token = _current_msg_id.set(msg_id or "")
        self._last_chat_id = chat_id
        self._last_chat_at = time.monotonic()
        try:
            # One profile per chat_id — that is what makes (node, profile) a persistent
            # contact with its own conversation history, exactly like a Telegram chat.
            source = self.build_source(
                chat_id=chat_id,
                chat_name=chat_id,
                chat_type="dm",
                user_id=str(frame.get("from") or "owner"),
                user_name=str(frame.get("from_name") or "owner"),
                message_id=msg_id or None,
            )
            # A real chat frame arrived: arm the stream guard for this chat (see
            # _on_stream_start) — the first stream that starts afterwards is its reply.
            _expect_reply[chat_id] = time.monotonic()
            # Also emit the typing hint from HERE, not only from the core's send_typing hook: if the
            # hook is not called (version drift), the App silently loses "agent is working" while
            # everything else still looks fine. Cheap, idempotent, and it stops in `finally`.
            await self._typing_frame(chat_id, None, True)
            await self.handle_message(MessageEvent(
                text=text,
                message_type=msg_type,
                source=source,
                message_id=msg_id or None,
                media_urls=media_urls,
                media_types=media_types,
                raw_message=frame,
            ))
        finally:
            await self._typing_frame(chat_id, None, False)
            try:
                _current_msg_id.reset(_msg_token)
            except (NameError, ValueError):
                pass
            self._active_msg_id = None

        if isinstance(seq, int):
            # The agent has the message in its turn now — that is the closest observable thing to
            # "read" this node can honestly claim.
            await self._send_receipt(chat_id, seq, "read")

        if msg_id:
            try:
                await self._send_frame({"op": "ack", "msg_id": msg_id})
            except Exception:
                pass

    async def _send_receipt(self, profile: str, seq: int, state: str) -> None:
        """v0.4 UI-1.3: tell the gateway this node has the message (delivered) / handed it to the
        agent (read). Without it the App's own bubbles can never show more than "queued"."""
        if seq <= 0 or not profile:
            return
        try:
            await self._send_frame({"op": "receipt", "profile": profile, "seq": seq, "state": state})
        except Exception:
            logger.debug("hermeslink: receipt send failed (%s)", state, exc_info=True)

    def _default_profile(self) -> str:
        """A frame that names no profile belongs to this node's first profile.

        The old fallback was `self.node_id`, which registered a PROFILE NAMED AFTER THE NODE
        (`devbox/devbox`) every time a frame arrived without a target — four such phantom chats sat in
        the App's new-conversation list with zero messages, and the owner read them as a scrolling
        bug (2026-10-27). A node id is not a profile.
        """
        return self._profiles[0] if self._profiles else "default"

    def profile_for_session(self, session_id: Any) -> Optional[str]:
        """Public seam for the card router: which profile owns this turn's session (G-366).

        Thin delegation to the module lookup so ``choices`` can resolve a session id to its
        conversation without importing the gateway-typed adapter in tests.
        """
        return _profile_from_session(session_id)

    def _persist_since_seq(self) -> None:
        try:
            self._state_file.write_text(json.dumps({"node": self.node_id, "since_seq": self._since_seq}))
        except Exception:
            # A failed write only means the next restart replays a little too much — never
            # worth dropping the ack over.
            logger.debug("hermeslink: since_seq persist failed", exc_info=True)

    @staticmethod
    def _media_dir() -> Path:
        # Same default as the gateway (app.py MEDIA_DIR); overridable for a split-host deploy.
        return Path(os.environ.get("HERMESLINK_MEDIA_DIR", "/home/user/hermeslink/media"))

    def _media_path(self, media_id: str) -> Optional[Path]:
        for path in self._media_dir().glob(f"{media_id}.*"):
            if path.suffix != ".name":
                return path
        return None

    def _media_cache_dir(self) -> Path:
        """Where a node keeps media it had to fetch over the network.

        Only the gateway's own host shares MEDIA_DIR with it. Every other node used to resolve a
        media_id, find nothing, and hand Hermes a message with no picture attached — the phone
        showed the photo, the agent never saw it (found 2026-10-28 while checking backlog replay).
        """
        path = Path(os.environ.get("HERMESLINK_MEDIA_CACHE", str(Path.home() / ".hermes" / "hermeslink-media")))
        path.mkdir(parents=True, exist_ok=True)
        return path

    async def _ensure_local_media(self, media_id: str, uri: str = "") -> Optional[Path]:
        """Local path for a media_id, downloading it when this host does not hold the file.

        The uri that arrived with the frame may be a signed link that has since expired (24h TTL,
        and backlog replay can be much later), so a 403 is answered by asking the gateway to
        re-sign the id and retrying once — never by giving up on the picture.
        """
        local = self._media_path(media_id)
        if local is not None:
            return local
        cached = self._media_path_in(self._media_cache_dir(), media_id)
        if cached is not None:
            return cached
        session = getattr(self, "_session", None)
        if session is None:
            return None

        async def fetch(url: str):
            async with session.get(url, headers={"Authorization": f"Bearer {self.token}"}) as resp:
                if resp.status != 200:
                    return resp.status, b"", resp.headers.get("Content-Type", "")
                return 200, await resp.read(), resp.headers.get("Content-Type", "")

        urls = _direct_first_media_urls(self.server, getattr(self, "_direct_urls", None) or [],
                                        media_id, uri)
        data = b""
        mime = ""
        for url in urls:
            try:
                status, data, mime = await fetch(url)
            except Exception as exc:
                logger.debug("media fetch failed for %s: %s", media_id, exc)
                continue
            if status == 200 and data:
                break
            if status in (401, 403, 410):
                # Expired or unsigned link: re-sign by id and retry once.
                try:
                    signed = await self._resign_media(media_id)
                    if signed:
                        status, data, mime = await fetch(signed)
                        if status == 200 and data:
                            break
                except Exception as exc:
                    logger.debug("media re-sign failed for %s: %s", media_id, exc)
            data = b""
        if not data:
            logger.warning("media %s could not be fetched on this node", media_id)
            return None

        suffix = {
            "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
            "image/webp": ".webp", "video/mp4": ".mp4",
            "application/vnd.android.package-archive": ".apk",
        }.get((mime or "").split(";")[0].strip().lower(), ".bin")
        target = self._media_cache_dir() / f"{media_id}{suffix}"
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)
        return target

    async def _resign_media(self, media_id: str) -> str:
        session = getattr(self, "_session", None)
        if session is None:
            return ""
        url = f"{self.server}/api/v1/media/url?media_id={media_id}"
        async with session.get(url, headers={"Authorization": f"Bearer {self.token}"}) as resp:
            if resp.status != 200:
                return ""
            payload = await resp.json()
            signed = str(payload.get("url") or "")
        # Keep the path + signature, but stay on the endpoint this node is already talking to: the
        # gateway signs with its PUBLIC origin, which for a node on the direct path means a detour
        # through the tunnel (slow inside China, and bot walls in front of it).
        if "/m/" in signed:
            base = self.server.replace("wss://", "https://").replace("ws://", "http://").rstrip("/")
            return f"{base}/m/{signed.split('/m/', 1)[1]}"
        return signed

    @staticmethod
    def _media_path_in(directory: Path, media_id: str) -> Optional[Path]:
        for path in directory.glob(f"{media_id}.*"):
            if path.suffix != ".name" and path.suffix != ".part":
                return path
        return None

    @staticmethod
    def _media_mime(path: Path) -> str:
        return {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".gif": "image/gif", ".webp": "image/webp", ".mp4": "video/mp4",
            ".apk": "application/vnd.android.package-archive",
        }.get(path.suffix.lower(), "application/octet-stream")

    # ----------------------------------------------------------------- approvals

    async def _send_exec_approval_prompt(self, prompt: ExecApprovalPrompt) -> SendResult:
        """Render an exec-approval as an interactive card on the app.

        The default base implementation reports "Not supported", which is why approvals never
        surfaced here while Telegram could tap them. We ship the whole prompt (text + action
        set + session key) to the gateway; the app renders the buttons, and the tap comes back
        as an ``approval.resolve`` frame which :meth:`_on_approval_resolve` answers via
        ``tools.approval.resolve_gateway_approval``.
        """
        if not self._connected:
            return SendResult(success=False, error="hermeslink link offline", retryable=True)
        # Hermes' own deadline travels with the card so every surface can expire it without a
        # second clock of its own (owner: 待决的超时要对齐 hermes，以 hermes 为权威). The App and the
        # gateway only mirror this number; `approvals.timeout` stays the single authority.
        try:
            from gateway.platforms.base_exec_approval import approval_timeout_seconds
            expires_at_ms = int((time.time() + approval_timeout_seconds()) * 1000)
        except Exception:
            expires_at_ms = 0
        # The card's identity is its OWN id, never `_current_msg_id`: that ContextVar names the
        # inbound user message of the turn, and an approval raised mid-tools has no such message —
        # the old `msg_id: _current_msg_id.get() or ""` shipped an empty id, the gateway's
        # idempotency key silently switched off, and every reconnect re-inserted the card, so the
        # Mac showed the same approval twice (#115). (node, profile, card_id) is the identity key
        # every side routes by: delivery, dedupe, resolve, status, broadcast.
        card_id = uuid.uuid4().hex[:16]
        frame = {
            "op": "approval",
            "target": {"profile": str(prompt.chat_id or self._default_profile())},
            "msg_id": card_id,
            "card_id": card_id,
            "session_key": prompt.session_key,
            "expires_at_ms": expires_at_ms,
            "command": prompt.command,
            "text": prompt.text,
            # The app renders a *command card* from these three fields: a monospace command
            # block, the reason, and a risk hint. Without them the card could only show the
            # formatted sentence, so the user had to approve a command it never displayed.
            "subkind": "exec",
            "description": getattr(prompt, "description", "") or "",
            "smart_denied": bool(getattr(prompt, "smart_denied", False)),
            "actions": [
                {"label": label, "choice": choice, "style": style}
                for label, choice, style in prompt.actions
            ],
        }
        try:
            await self._send_frame(frame)
        except Exception as exc:
            logger.warning("hermeslink: approval card send failed: %s", exc)
            return SendResult(success=False, error=str(exc), retryable=True)
        self._live_approvals[str(prompt.session_key or "")] = {
            "profile": str(prompt.chat_id or self._default_profile()),
            "card_id": card_id,
            "at": time.time(),
        }
        # M-438: an exec-approval IS the owner being asked to decide. File it so the panel's
        # `/api/v1/decisions` source is populated automatically (nothing on the real path wrote it).
        await self._announce_decision(
            profile=frame["target"]["profile"], card_kind="approval", card_id=card_id,
            title=(getattr(prompt, "description", "") or prompt.command or prompt.text or "Approval"),
            background=str(prompt.text or ""),
            options=[{"value": choice, "label": label} for label, choice, _style in prompt.actions],
        )
        logger.info(
            "hermeslink: approval card %s posted (session=%s profile=%s expires_at_ms=%d)",
            card_id, prompt.session_key, frame["target"]["profile"], expires_at_ms,
        )
        return SendResult(success=True, message_id=card_id)

    def _is_approval_timeout_notice(self, content: str, profile: str) -> bool:
        """True when `content` is the approval-window notice for a live approval on `profile`.

        Compared against the SAME formatter Hermes uses to build it (never against hand-typed
        prose), and only when an approval for that profile is still live — a normal chat message
        that happens to quote the sentence therefore cannot resolve anything.
        """
        live = [(sk, v) for sk, v in self._live_approvals.items() if v.get("profile") == profile]
        if not live:
            return False
        try:
            from gateway.platforms.base_exec_approval import (
                approval_timeout_seconds,
                format_approval_timed_out_notice,
            )
            notice = format_approval_timed_out_notice(approval_timeout_seconds())
        except Exception:
            return False
        # The window text can differ if the config changed mid-run; the head is stable across
        # windows and locales only in the shipped English wording, so require the notice prefix.
        head = notice.strip()[:16]
        return bool(head) and content.strip().startswith(head)

    async def _report_timed_out_approval(self, profile: str, notice: str) -> None:
        """Stamp every live approval of `profile` as resolved-by-timeout."""
        for session_key, entry in list(self._live_approvals.items()):
            if entry.get("profile") != profile:
                continue
            self._live_approvals.pop(session_key, None)
            try:
                await self._send_frame({
                    "op": "approval.resolved",
                    "card_id": str(entry.get("card_id") or ""),
                    "session_key": session_key,
                    "choice": "timeout",
                    "resolved": 0,
                    "result_text": notice.strip()[:200],
                })
                logger.info("hermeslink: approval %s (card %s) expired locally -> reported timeout",
                            session_key, entry.get("card_id") or "-")
            except Exception as exc:
                logger.warning("hermeslink: timeout report failed for %s: %s", session_key, exc)

    async def _on_approval_resolve(self, frame: Dict[str, Any]) -> None:
        """A button tap from the app. Resolve exactly the pending prompt it names — the choice
        vocabulary is already the one resolve_gateway_approval accepts (once/session/always/deny).

        The card is identified by (node, profile, card_id) like every other approval frame:
        `session_key` alone is a fallback for cards posted before card_id existed, and two live
        approvals of one session must not resolve each other (#116). The outcome ALWAYS travels
        back as `approval.resolved` — even resolved=0, which tells the gateway "no pending prompt
        matched this card": the gateway keeps the card undecided and the Hermes window closes it
        fail-closed. Swallowing that case left every device showing an approved card for a tap
        that never landed (#113: the card timed out locally while Hermes never saw the resolve).
        """
        card_id = str(frame.get("card_id") or "")
        session_key = str(frame.get("session_key") or "")
        choice = str(frame.get("choice") or "")
        if not session_key or choice not in ("once", "session", "always", "deny"):
            logger.warning("hermeslink: approval.resolve dropped (card=%s session=%r choice=%r)",
                           card_id or "-", session_key, choice)
            return
        if card_id:
            # The card names the prompt. Answer the entry the card_id actually points at, not
            # whatever else shares this session key — two live cards of one session resolving
            # each other is exactly the cross-card mix-up #116 is about.
            by_card = next(
                (sk for sk, e in self._live_approvals.items()
                 if str(e.get("card_id") or "") == card_id),
                "",
            )
            if by_card:
                session_key = by_card
            elif session_key in self._live_approvals:
                # A live entry under this session key carries a different card: the tap is for a
                # card the node no longer tracks (expired mid-turn). Refuse it honestly.
                logger.warning("hermeslink: approval.resolve card mismatch: tap=%s live=%s (session=%s)",
                               card_id,
                               self._live_approvals[session_key].get("card_id") or "-", session_key)
                self._live_approvals.pop(session_key, None)
                session_key = ""
        if not session_key:
            logger.info("hermeslink: approval.resolve for card %s has no live prompt on this node",
                        card_id or "-")
            try:
                await self._send_frame({
                    "op": "approval.resolved",
                    "card_id": card_id,
                    "session_key": str(frame.get("session_key") or ""),
                    "choice": "timeout",
                    "resolved": 0,
                    "result_text": "This prompt is no longer live on the node — run the command again.",
                })
            except Exception as exc:
                logger.warning("hermeslink: approval.resolved report failed for %s: %s",
                               card_id or "-", exc)
            return
        from tools.approval import resolve_gateway_approval
        resolved = resolve_gateway_approval(session_key, choice)
        self._live_approvals.pop(session_key, None)
        logger.info("hermeslink: approval tap %s on card %s session %s -> resolved=%d",
                    choice, card_id or "-", session_key, resolved)
        try:
            await self._send_frame({
                "op": "approval.resolved",
                "card_id": card_id,
                "session_key": session_key,
                "choice": choice,
                "resolved": resolved,
                # resolved=0 means Hermes had no pending prompt under this session any more —
                # the window closed before the tap landed. Say so in the row, not in silence.
                "result_text": "" if resolved else (
                    "The approval window had already closed on the node when this tap arrived — "
                    "Hermes fails closed at approvals.timeout."),
            })
        except Exception as exc:
            logger.warning("hermeslink: approval.resolved report failed for %s: %s",
                           card_id or session_key, exc)

    # -------------------------------------------------------------- rich cards
    #
    # Hermes offers three interactive prompts to any button-capable platform. Telegram renders
    # them as inline keyboards; here they become stored messages of kind='card', rendered by the
    # app, and a tap comes back as `card.resolve` because the callback that completes the prompt
    # lives in *this* process — the gateway only carries bytes.
    #
    #   send_model_picker   /model          provider → model rows
    #   send_slash_confirm  /reload-mcp ... Approve once / Always / Cancel
    #   send_choice_picker  /reasoning ...  one tap = one value
    #
    # Each card carries an explicit `options` array so the app never has to know Hermes'
    # vocabulary: it renders what it is given and posts back the option's `value`.

    async def _send_card(
        self, *, subkind: str, chat_id: str, title: str, text: str,
        options: List[Dict[str, Any]], payload: Optional[Dict[str, Any]] = None,
        session_key: str = "",
    ) -> SendResult:
        if not self._connected:
            return SendResult(success=False, error="hermeslink link offline", retryable=True)
        card_id = uuid.uuid4().hex[:16]
        frame = {
            "op": "card",
            "target": {"profile": str(chat_id or self._default_profile())},
            "msg_id": _current_msg_id.get() or "",
            "card_id": card_id,
            "subkind": subkind,
            "title": title,
            "text": text,
            "options": options,
            "payload": payload or {},
            "session_key": session_key,
        }
        try:
            await self._send_frame(frame)
        except Exception as exc:
            logger.warning("hermeslink: %s card send failed: %s", subkind, exc)
            return SendResult(success=False, error=str(exc), retryable=True)
        return SendResult(success=True, message_id=card_id)

    async def _announce_decision(
        self, *, profile: str, card_kind: str, card_id: str, title: str,
        background: str = "", options: Optional[List[Dict[str, Any]]] = None,
        recommendation: str = "",
    ) -> None:
        """File the owner decision this card stands for (G-367 / M-438).

        Called immediately after an approval card or an `offer_choices` card is written, so the
        panel's `/api/v1/decisions` source is populated by the node itself — no one runs
        `ask_decision.sh` by hand. The gateway links the row to the card's message seq, so answering
        the card in the chat flips this decision (G-367 ③).

        Best-effort on purpose: a decision that could not be filed must never fail the prompt it
        belongs to. The card is already on the user's screen, and the core's own approval window /
        the tap path do not depend on this frame.
        """
        if not self._connected or not title:
            return
        from . import choices as _choices

        try:
            await self._send_frame(_choices.decision_frame(
                profile=profile, card_kind=card_kind, card_id=card_id, title=title,
                background=background, options=options, recommendation=recommendation,
            ))
        except Exception:
            logger.debug("hermeslink: decision announce failed", exc_info=True)

    async def send_model_picker(
        self, chat_id: str, providers: list, current_model: str, current_provider: str,
        session_key: str, on_model_selected, metadata: Optional[dict[str, Any]] = None,
    ) -> SendResult:
        """/model as a card: one section per provider, one row per model.

        The list is capped so the frame stays well under the gateway's 64KB frame limit; the
        payload carries the real totals so the app can say "showing X of Y" instead of lying
        about what exists.
        """
        # The core's own catalogue is the truth (it enumerates custom endpoints: q.lqai.cn has 22
        # models, while a standalone listing guesses 1). Report it — uncapped — so the App's
        # per-node dropdown matches what /model shows.
        asyncio.create_task(self._report_models(providers=providers))
        max_providers, max_models = 8, 25
        sections: List[Dict[str, Any]] = []
        total_models = 0
        for p in providers or []:
            if not isinstance(p, dict):
                continue
            slug = str(p.get("slug") or "")
            if not slug:
                continue
            models = [str(m) for m in (p.get("models") or [])]
            total_models += int(p.get("total_models") or len(models))
            if len(sections) >= max_providers:
                continue
            sections.append({
                "provider": slug,
                "label": str(p.get("label") or p.get("name") or slug),
                "models": [
                    {"model": m, "current": m == current_model and slug == current_provider}
                    for m in models[:max_models]
                ],
                "total_models": int(p.get("total_models") or len(models)),
            })
        if not sections:
            return SendResult(success=False, error="No models to offer")
        res = await self._send_card(
            subkind="model",
            chat_id=chat_id,
            title="Choose a model",
            text=f"Current: {current_model or 'unknown'} · {current_provider or 'unknown'}",
            # No top-level options: the choice is (provider, model), so the rows live in payload.
            options=[],
            payload={
                "current_model": current_model,
                "current_provider": current_provider,
                "providers": sections,
                "total_models": total_models,
            },
            session_key=session_key,
        )
        if res.success and res.message_id:
            self._cards[res.message_id] = {
                "kind": "model",
                "callback": on_model_selected,
                "chat_id": chat_id,
                "session_key": session_key,
            }
        return res

    async def send_slash_confirm(
        self, chat_id: str, title: str, message: str, session_key: str, confirm_id: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> SendResult:
        """Slash-command confirmation (`/reload-mcp` and friends) as a three-button card."""
        options = [
            {"value": "once", "label": "Approve once", "style": "primary"},
            {"value": "always", "label": "Always approve", "style": ""},
            {"value": "cancel", "label": "Cancel", "style": "danger"},
        ]
        res = await self._send_card(
            subkind="slash_confirm",
            chat_id=chat_id,
            title=title or "Confirm command",
            text=message or "",
            options=options,
            session_key=session_key,
        )
        if res.success and res.message_id:
            self._cards[res.message_id] = {
                "kind": "slash_confirm",
                "session_key": session_key,
                "confirm_id": confirm_id,
            }
        return res

    async def send_choice_picker(
        self, chat_id: str, title: str, choices: list, session_key: str, on_choice_selected,
        metadata: Optional[dict[str, Any]] = None,
    ) -> SendResult:
        """Flat picker (one tap = one value) for /reasoning, /fast, etc."""
        options = []
        for c in choices or []:
            if not isinstance(c, dict):
                continue
            value = str(c.get("value") or "")
            if not value:
                continue
            is_current = bool(c.get("is_current"))
            label = str(c.get("label") or value)
            options.append({
                "value": value,
                "label": ("✓ " if is_current else "") + label,
                "style": "primary" if is_current else "",
                "current": is_current,
            })
        if not options:
            return SendResult(success=False, error="No choices")
        res = await self._send_card(
            subkind="choice", chat_id=chat_id, title=title or "Choose",
            text="", options=options, session_key=session_key,
        )
        if res.success and res.message_id:
            self._cards[res.message_id] = {
                "kind": "choice",
                "callback": on_choice_selected,
                "chat_id": chat_id,
            }
        return res

    async def send_choice_options(
        self, *, chat_id: str, title: str, text: str, options: List[Dict[str, Any]],
    ) -> SendResult:
        """Post an agent-authored choice card (§8-②).

        Unlike `send_choice_picker` (which builds its options from Hermes' own vocabulary with a
        "current" mark), the options here are the agent's: value/label/style pass straight through,
        so the app renders exactly what the model asked for. A tap comes back through the normal
        inbound path as a user message, which is what lets the conversation continue in a fresh turn.
        """
        res = await self._send_card(
            subkind="choice", chat_id=chat_id, title=title or "Choose",
            text=text or "", options=list(options), session_key="",
        )
        if res.success and res.message_id:
            self._cards[res.message_id] = {
                "kind": "agent_choice",
                "chat_id": chat_id,
                "callback": self._inject_choice,
                "labels": {str(o.get("value")): str(o.get("label") or o.get("value")) for o in options},
            }
            # M-438: the agent asked the owner to pick — file it so the question shows up in the
            # decision panel (and flips to 已决策 when the tap is answered).
            await self._announce_decision(
                profile=chat_id, card_kind="card", card_id=res.message_id,
                title=title or "Choose", background=text or "", options=list(options),
            )
        return res

    async def _inject_choice(self, chat_id: str, value: str) -> str:
        """Turn a button tap into a normal user message in that chat.

        The label is what the user saw on screen, so it is what the transcript should read — the
        agent can map it back to the option it offered, and nothing else about the turn changes
        (history, streaming, the read cursor, the undo window all behave as if it had been typed).
        """
        label = value
        for entry in self._cards.values():
            labels = entry.get("labels") or {}
            if value in labels:
                label = labels[value]
                break
        source = self.build_source(
            chat_id=chat_id, chat_name=chat_id, chat_type="dm",
            user_id="owner", user_name="owner",
        )
        self._active_chat_id = chat_id
        try:
            _expect_reply[chat_id] = time.monotonic()
            await self.handle_message(MessageEvent(
                text=label,
                message_type=MessageType.TEXT,
                source=source,
                message_id=None,
                media_urls=[],
                media_types=[],
                raw_message={"op": "card.choice", "value": value, "label": label},
            ))
        finally:
            self._active_chat_id = None
        return f"Selected: {label}"

    async def _on_stop(self, frame: Dict[str, Any]) -> None:
        """Stop the turn running in this chat (§15 A2), and say whether there was one.

        The core already knows how: every session runs under an `asyncio.Event` in
        `_active_sessions`, and `interrupt_session_activity` sets it — the same path `/stop`-like
        controls use. The session key is derived exactly as the inbound path derives it, so the
        stop lands on THIS chat's turn and not on a neighbour's in a multiplexed gateway.
        """
        target = frame.get("target") or {}
        chat_id = str(target.get("profile") or (self._profiles[0] if self._profiles else ""))
        stopped = False
        try:
            if chat_id:
                source = self.build_source(
                    chat_id=chat_id, chat_name=chat_id, chat_type="dm",
                    user_id="owner", user_name="owner",
                )
                key = self._source_session_key(source)
                if key in getattr(self, "_active_sessions", {}):
                    await self.interrupt_session_activity(key, chat_id)
                    stopped = True
                else:
                    logger.info("hermeslink: stop for %s with nothing running", chat_id)
        except Exception:
            logger.warning("hermeslink: stop failed for %s", chat_id, exc_info=True)
        try:
            await self._send_frame({
                "op": "stop.ack", "target": {"profile": chat_id}, "stopped": stopped,
            })
        except Exception:
            pass

    # ------------------------------------------------------------- current model (runtime op)

    def _runtime_config(self) -> Dict[str, Any]:
        """The profile config (``model`` section), lazily — it pulls in the Hermes core, which a
        node that never answers a model query should not be forced to import on startup."""
        try:
            from gateway.run import _load_gateway_config
            return _load_gateway_config() or {}
        except Exception:
            logger.debug("hermeslink: gateway config unavailable", exc_info=True)
            return {}

    def _state_dbs(self) -> List[Path]:
        """The node's session stores, default home first then each routed profile's own home.

        A routed profile keeps its ``sessions`` rows in ``~/.hermes/profiles/<name>/state.db``,
        not the default one — reading only the default home would report "no override" for a chat
        that really switched models.
        """
        home = Path.home() / ".hermes"
        dbs = [home / "state.db"]
        profiles = sorted((home / "profiles").glob("*"))
        dbs += [p / "state.db" for p in profiles]
        return dbs

    def _session_key_for(self, chat_id: str) -> str:
        """The Hermes session key for one chat, derived exactly like the stop path derives it.

        ``_source_session_key`` is the core's own derivation (platform + chat_id), so the key we
        read ``sessions.model`` by is the same key ``/model`` wrote — not a guess.
        """
        if not chat_id:
            return ""
        try:
            source = self.build_source(
                chat_id=chat_id, chat_name=chat_id, chat_type="dm",
                user_id="owner", user_name="owner",
            )
            return str(self._source_session_key(source) or "")
        except Exception:
            logger.debug("hermeslink: session key resolution failed for %s", chat_id, exc_info=True)
            return ""

    async def _push_runtime(self, profile: str, session_key: str) -> None:
        """Publish the current model for one chat as an ``op=runtime`` frame.

        Single source of truth: the frame reads ``sessions.model`` (fallback ``model.default``),
        the same data ``/model``'s picker already reports — so the badge and the picker can never
        disagree. A failed read still sends the frame (with an empty model) rather than staying
        silent: "unknown" on screen is a real answer.
        """
        try:
            info = await asyncio.to_thread(
                _runtime.resolve_runtime, session_key, self._state_dbs(), self._runtime_config()
            )
        except Exception:
            logger.debug("hermeslink: runtime resolve failed for %s", profile, exc_info=True)
            info = {"model": "", "provider": "", "base_url": ""}
        try:
            await self._send_frame({
                "op": "runtime", "node": self.node_id,
                "target": {"profile": str(profile or self._default_profile())},
                "model": str(info.get("model") or ""),
                "provider": str(info.get("provider") or ""),
                "base_url": str(info.get("base_url") or ""),
            })
        except Exception as exc:
            logger.debug("hermeslink: runtime frame dropped (%s): %s", profile, exc)

    async def _on_runtime_get(self, frame: Dict[str, Any]) -> None:
        """The App asked for the current model of one chat. Answer with ``op=runtime``."""
        target = frame.get("target") or {}
        chat_id = str(target.get("profile") or self._default_profile())
        await self._push_runtime(chat_id, self._session_key_for(chat_id))

    async def _on_card_resolve(self, frame: Dict[str, Any]) -> None:
        """A tap on a model / slash-confirm / choice card. Complete the prompt, then report.

        The reply frame is what makes the app stop spinning: it carries whether the callback
        actually ran, so a card whose in-process entry is gone says "expired" instead of
        pretending the tap worked.
        """
        card_id = str(frame.get("card_id") or "")
        value = str(frame.get("value") or "")
        entry = self._cards.get(card_id)
        ok, result_text = False, ""
        if entry is None:
            result_text = "This prompt is no longer live — run the command again."
            logger.info("hermeslink: card %s tapped with no local handler (expired)", card_id)
        else:
            try:
                if entry["kind"] == "slash_confirm":
                    from tools import slash_confirm as _slash_confirm
                    result_text = await _slash_confirm.resolve(
                        entry["session_key"], entry["confirm_id"], value
                    ) or ""
                    ok = True
                elif entry["kind"] == "model":
                    provider, _, model = value.partition("|")
                    result_text = await entry["callback"](entry["chat_id"], model, provider) or ""
                    ok = True
                elif entry["kind"] == "choice":
                    result_text = await entry["callback"](entry["chat_id"], value) or ""
                    ok = True
                elif entry["kind"] == "agent_choice":
                    result_text = await entry["callback"](entry["chat_id"], value) or ""
                    ok = True
            except Exception as exc:
                result_text = f"{entry['kind']} failed: {exc}"
                logger.warning("hermeslink: card %s (%s) resolve failed: %s", card_id, entry.get("kind"), exc)
            if ok:
                # One tap per card: a second tap from another device must not re-run the switch.
                self._cards.pop(card_id, None)
                if entry.get("kind") == "model":
                    # The switch is applied — every device's badge must follow without a restart.
                    # Re-read the SAME source the picker reported (sessions.model), not the tap
                    # value: the DB row is what the next turn will actually use.
                    session_key = str(entry.get("session_key") or self._session_key_for(entry.get("chat_id") or ""))
                    await self._push_runtime(str(entry.get("chat_id") or self._default_profile()), session_key)
        try:
            await self._send_frame({
                "op": "card.resolved", "card_id": card_id, "value": value,
                "ok": ok, "result_text": result_text,
            })
        except Exception:
            pass

    # ----------------------------------------------------------------- send

    async def send(
        self,
        chat_id: str,
        content: str,
        reply_to: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> SendResult:
        """Deliver a Hermes reply up to the gateway."""
        metadata = metadata or {}
        # 静默投递拦截：cron 脚本没有输出时 Hermes 仍会送来一份纯元数据文档，渲染后只剩一个
        # `-`。必须在**分段之前**判 —— 长文本切段后再判会只丢其中几段，剩下的照样投递。
        silent = _silent_delivery_reason(content)
        if silent:
            logger.info(
                "hermeslink: silent delivery dropped (%s, %d chars) chat=%s",
                silent, len(content or ""), chat_id,
            )
            return SendResult(success=True)
        if not self._connected:
            # retryable=True lets the base retry after a reconnect instead of losing the reply.
            return SendResult(
                success=False, error="hermeslink link offline", retryable=True
            )

        profile = str(metadata.get("profile") or chat_id or self._default_profile())
        if len(content) > self.max_message_length:
            # 分段发，不截断：每段带自己的 msg_id 后缀，客户端按 msg_id 去重不会互吞。
            parts = _split_message(content, self.max_message_length)
            logger.info("hermeslink: reply %d chars → %d parts", len(content), len(parts))
            base_id = str(metadata.get("msg_id") or f"n-{uuid.uuid4().hex[:12]}")
            for index, part in enumerate(parts[:-1], start=1):
                frame_i: Dict[str, Any] = {
                    "op": "message",
                    "target": {"profile": profile},
                    "node": self.node_id,
                    "text": part,
                }
                if base_id:
                    frame_i["msg_id"] = f"{base_id}-p{index}"
                await self._send_frame(frame_i)
            content = parts[-1]
            if base_id:
                metadata = dict(metadata)
                metadata["msg_id"] = f"{base_id}-p{len(parts)}"

        # Hermes' approval window ran out: the prompt is dead, so say so on the card too.
        #
        # The notice is a plain message; without this the row stayed `unresolved` forever and the
        # app kept offering buttons for a command that will never run. Resolving here uses the same
        # `approval.resolved` frame a tap produces, so the gateway stamps + broadcasts through the
        # one write path — no second timer, no sweeper, Hermes' own 300s clock is the only clock.
        if self._is_approval_timeout_notice(content, profile):
            await self._report_timed_out_approval(profile, content)

        frame: Dict[str, Any] = {
            "op": "message",
            "target": {"profile": profile},
            "node": self.node_id,
            "text": content,
        }
        # 每条 node 消息必须有自己的 id。
        # 旧实现回落到 `_current_msg_id`（本轮**用户那条**消息的 id），同一轮里
        # Working/Reasoning/回执/最终答案都顶着用户的 msg_id 发出去；网关撞 id 就给后面的
        # 加 `:nxx` 后缀 —— DB 里表现成一串不同文本共享同一个 base id（实测 m1/default
        # 30450…30459：一条 app + 四条 node 同一个 id），节点重发那次再撞一次，就是两条
        # 内容相同的消息。Android 只收到一次所以看不到；mac 缓存里这类有 38 组。
        msg_id = str(metadata.get("msg_id") or "")
        if not msg_id:
            # 这条消息如果就是刚才流式输出的那条，沿用开流时铸的 id：客户端据此让草稿气泡就地
            # 变成正式气泡（同 key），而不是销毁重建（图片重载、长文重排）。对不上就铸新的。
            msg_id = _take_streamed_answer_id(profile, content)
        if not msg_id:
            msg_id = f"n-{uuid.uuid4().hex[:12]}"
        frame["msg_id"] = msg_id
        # Only an explicit caller anchor travels. This adapter cannot know which queued turn
        # a reply belongs to (handle_message() returns immediately and several turns can be in
        # flight), so the gateway assigns the anchor in delivery order — it owns the history.
        if reply_to:
            frame["reply_to"] = str(reply_to)
        media = metadata.get("media") or metadata.get("media_path")
        if media:
            frame["media"] = str(media)

        try:
            await self._send_frame(frame)
        except Exception as exc:
            logger.warning("hermeslink: send failed: %s", exc)
            return SendResult(success=False, error=str(exc), retryable=True)
        return SendResult(success=True, message_id=msg_id or None)

    # --------------------------------------------------------------- media (report §9-3)

    async def _upload_media(self, file_path: str) -> Dict[str, Any]:
        """Upload one local file to the gateway's media store; returns its record.

        The node token is accepted there for exactly this case: the agent produced the file, so
        the agent uploads it. The phone then downloads from the gateway, which keeps working when
        this host is behind NAT or asleep, and the same hash-dedupe the app uses applies here.
        """
        if not self.server:
            raise RuntimeError("no server configured (extra.server / HERMESLINK_SERVER)")
        if not self.token:
            raise RuntimeError("no node token configured (extra.token / HERMESLINK_TOKEN)")
        if self._session is None:
            raise RuntimeError("HTTP session not ready (link connecting)")
        path = Path(file_path)
        if not path.is_file():
            raise RuntimeError(f"not a file: {file_path}")
        data = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": mime,
            # The gateway recomputes this and rejects a mismatch: the hash is the integrity proof
            # and the dedupe key, so a node cannot claim bytes it is not sending.
            "X-SHA256": hashlib.sha256(data).hexdigest(),
            # 头只能放 ASCII：中文文件名直接进头会被编码层拒掉，百分号编码传，网关 unquote 还原
            "X-Filename": quote(path.name, safe=""),
        }
        # 走哪个口：直连优先。公网口是 Cloudflare 隧道，对源站响应有 100 秒硬上限 ——
        # 实测 20MiB 上传 → 524 @126.6s，同一个文件直连 0.2s 就过。直连是自签证书，
        # 只有配了 HERMESLINK_CA_FILE（或显式 INSECURE）时才试：否则每次都要白付一次握手失败。
        bases: list[str] = []
        if self._direct_urls and _direct_tls_ready():
            bases.extend(self._direct_urls)
        public_base = self.server.rstrip("/")
        bases.append(public_base)
        last_error: Optional[BaseException] = None
        record: Optional[Dict[str, Any]] = None
        for base in dict.fromkeys(bases):
            try:
                async with self._session.post(
                    f"{base}/api/v1/media", data=data, headers=headers,
                    timeout=MEDIA_UPLOAD_TIMEOUT,
                ) as resp:
                    body = await resp.json(content_type=None)
                if resp.status == 200 and isinstance(body, dict) and body.get("ok"):
                    record = body
                    if base != public_base:
                        logger.info("hermeslink: uploaded %s (%d bytes) via direct endpoint %s",
                                    path.name, len(data), base)
                    break
                if resp.status == 524:
                    # Cloudflare 的源站超时。说人话，别让上层只看到 "HTTP 524"。
                    raise RuntimeError(
                        f"{base} timed out behind the tunnel (Cloudflare 524): "
                        f"{len(data)} bytes is too large for the public origin")
                raise RuntimeError(f"upload rejected by {base}: {resp.status} {body}")
            except Exception as exc:      # 换下一个口，全失败才抛
                last_error = exc
                # P-314: aiohttp timeout errors stringify to "" — log the type and the payload
                # size too, or the operator sees "failed: " with nothing after it.
                logger.warning(
                    "hermeslink: upload via %s failed: %s: %s (payload=%d bytes)",
                    base, type(exc).__name__, exc or "<no message>", len(data),
                )
        if record is None:
            raise RuntimeError(
                f"upload failed on every endpoint ({', '.join(bases)}): "
                f"{type(last_error).__name__}: {last_error or '<no message>'}"
            )
        logger.info(
            "hermeslink: uploaded %s (%d bytes) -> media_id=%s",
            path.name, len(data), record.get("media_id"),
        )
        return record

    async def _reconcile_sent_message(self, profile: str, msg_id: str) -> "tuple[str, Optional[int]]":
        """Read-only delivery check for a message whose ack never arrived (#45/#48).

        The ack can be lost without the delivery being lost: the gateway stores the row and
        fans it out to the app clients, then writes the ack onto a socket a reconnect is about
        to supersede — the plugin's future never resolves even though the message is live.
        Rather than report "failed" (which makes the agent re-send and the owner see the same
        picture twice), ask the gateway — with this node's OWN credential — whether ``msg_id``
        actually landed.

        Returns ("stored", seq) / ("not_stored", None) / ("unknown", None). Never writes.
        """
        if not self.server or not msg_id or not profile or not self.token:
            return _RECONCILE_UNKNOWN, None
        session = getattr(self, "_session", None)
        if session is None or session.closed:
            return _RECONCILE_UNKNOWN, None
        try:
            async with session.get(
                f"{self.server}/api/v1/node/messages/lookup",
                params={"msg_id": msg_id, "profile": profile},
                headers={"Authorization": f"Bearer {self.token}"},
            ) as resp:
                if resp.status == 200:
                    body = await resp.json(content_type=None)
                    seq = (body or {}).get("seq") if isinstance(body, dict) else None
                    if isinstance(seq, int) and seq > 0:
                        return _RECONCILE_STORED, seq
                    return _RECONCILE_NOT_STORED, None
                if resp.status == 404:
                    return _RECONCILE_NOT_STORED, None
                logger.warning(
                    "hermeslink: reconcile lookup http %s (%s/%s)",
                    resp.status, self.node_id, profile,
                )
                return _RECONCILE_UNKNOWN, None
        except Exception as exc:
            logger.debug("hermeslink: reconcile lookup failed (%s/%s): %s", self.node_id, profile, exc)
            return _RECONCILE_UNKNOWN, None

    async def _reconcile_within_window(
        self, profile: str, msg_id: str
    ) -> "tuple[str, Optional[int]]":
        """有界重试的回查（A-420）——覆盖「落库晚于 ACK 超时」的时序竞态。

        ACK 超时（``ACK_TIMEOUT_S``）只说明「还没收到 ack」，**不**说明「没落库」。单次回查会把
        「那一刻还没入库」误判成 ``not_stored``（实测 devbox 2026-11-25：08:18:04.977 判 not_stored，
        消息 08:18:08.633 才落库，差 3.6s，msg_id 两边一致、media_id 也在）。所以超时后不立刻下结论，
        而是进一段**与 ACK 超时分开**的有界回查窗口：

          * ``stored``     → 立刻返回（带上 seq）；
          * ``unknown``    → 立刻返回（读不出来**不是**「没落库」的证据，P-379；不空转到窗口耗尽）；
          * ``not_stored`` → 隔 ``RECONCILE_RETRY_INTERVAL_S`` 再查，直到 ``RECONCILE_WINDOW_S``
                             用完仍 404 才返回 —— 这只是「窗口内没查到」，M-455 明确它**不是**失败
                             （调用方转后台核对，不报错）。
        """
        loop = asyncio.get_running_loop()
        window = max(0.0, float(RECONCILE_WINDOW_S))
        interval = max(0.0, float(RECONCILE_RETRY_INTERVAL_S))
        deadline = loop.time() + window
        attempts = 0
        while True:
            attempts += 1
            state, seq = await self._reconcile_sent_message(profile, msg_id)
            if state != _RECONCILE_NOT_STORED:
                if state == _RECONCILE_STORED:
                    logger.info(
                        "hermeslink: send reconcile hit on attempt %d after %.1fs "
                        "(msg_id=%s seq=%s)",
                        attempts, window, msg_id, seq,
                    )
                return state, seq
            now = loop.time()
            if now >= deadline:
                logger.info(
                    "hermeslink: send reconcile still not_stored after %d attempt(s)/%.1fs "
                    "(msg_id=%s) — window exhausted, handing off to background verification",
                    attempts, window, msg_id,
                )
                return _RECONCILE_NOT_STORED, None
            await asyncio.sleep(min(interval, deadline - now))

    def _spawn_background_verify(
        self, profile: str, msg_id: str, media_id: str, file_path: str
    ) -> None:
        """Schedule the M-455 background verification for a frame whose row is not yet visible.

        The send has already returned success (a written frame is the delivery proof); this does
        NOT re-open that verdict. It only keeps asking the gateway, up to ``RECONCILE_BACKGROUND_S``,
        so a late-landing row is recorded — and a genuinely missing one is visible in the log
        instead of disappearing. No-op without a running loop (pure-sync callers in tests).
        """
        try:
            task = asyncio.get_running_loop().create_task(
                self._verify_delivery_in_background(profile, msg_id, media_id, file_path)
            )
        except RuntimeError:      # no running loop — nothing to schedule onto
            return
        self._bg_verifications.add(task)
        task.add_done_callback(self._bg_verifications.discard)

    async def _verify_delivery_in_background(
        self, profile: str, msg_id: str, media_id: str, file_path: str
    ) -> None:
        """M-455 background reconcile: keep checking a late/unconfirmed attachment, never fail it.

        Mirrors `_reconcile_within_window` but on the background clock: poll every
        ``RECONCILE_BACKGROUND_INTERVAL_S`` until the row is seen or ``RECONCILE_BACKGROUND_S`` is
        spent. The outcome is recorded (log + ``_bg_outcomes``); the return value never reaches the
        caller, so it cannot resurrect the ``⚠️ Couldn't deliver`` notice this change removes.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, float(RECONCILE_BACKGROUND_S))
        interval = max(0.0, float(RECONCILE_BACKGROUND_INTERVAL_S))
        attempts = 0
        while True:
            attempts += 1
            state, seq = await self._reconcile_sent_message(profile, msg_id)
            self._bg_outcomes[msg_id] = (state, seq)
            if state != _RECONCILE_NOT_STORED:
                if state == _RECONCILE_STORED:
                    logger.info(
                        "hermeslink: background delivery verification confirmed stored "
                        "msg_id=%s seq=%s attempts=%d (media_id=%s)",
                        msg_id, seq, attempts, media_id,
                    )
                else:
                    logger.info(
                        "hermeslink: background delivery verification unreadable "
                        "msg_id=%s state=%s (media_id=%s) — cannot prove either way",
                        msg_id, state, media_id,
                    )
                return
            now = loop.time()
            if now >= deadline:
                logger.warning(
                    "hermeslink: background delivery verification gave up after %.1fs/%d attempt(s) "
                    "msg_id=%s (media_id=%s) — no such row on the gateway; delivery genuinely "
                    "unconfirmed (no send failure was reported: frame write is the proof)",
                    float(RECONCILE_BACKGROUND_S), attempts, msg_id, media_id,
                )
                return
            await asyncio.sleep(min(interval, deadline - now))

    async def send_document(
        self,
        chat_id: str,
        file_path: str,
        caption: Optional[str] = None,
        file_name: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SendResult:
        """Send a local file as an attachment (upload first, then one message frame).

        Before this, `send_document` fell through to the base class's "native file send
        unavailable" notice, so a report the agent wrote could only reach the phone as a path in
        prose. The app renders name/mime/size from the attachment record (0.1.64+).

        Return contract (P-379, tightened by A-420/M-455): a **successful frame write is the
        delivery**. The ack only supplies the stored seq; a lost ack is reconciled read-only across
        a bounded window (`RECONCILE_WINDOW_S`, separate from `ACK_TIMEOUT_S`) so a row that lands
        after the ack timeout is still recognised, and a reconcile that cannot be read (`unknown`)
        never turns a delivered attachment into a failure. Only two things are failures: a **frame
        write that raises** (the socket write itself failed) and an **explicit gateway rejection**
        (`ack.error`). A window that ends without a "stored" answer is **not** a failure (M-455):
        the frame write stands, the send reports success, and the message is handed to background
        verification (`_spawn_background_verify`) rather than surfacing the old false
        `⚠️ Couldn't deliver …` notice. `send_video` / `send_voice` / `send_image_file` are thin
        wrappers over this method and share the contract.
        """
        metadata = metadata or {}
        if not self._connected:
            return SendResult(success=False, error="hermeslink link offline", retryable=True)
        profile = str(metadata.get("profile") or chat_id or self._default_profile())
        try:
            record = await self._upload_media(file_path)
        except Exception as exc:
            logger.warning("hermeslink: send_document failed to upload %s: %s", file_path, exc)
            return SendResult(success=False, error=str(exc), retryable=True)
        media_id = str(record.get("media_id") or "")
        frame: Dict[str, Any] = {
            "op": "message",
            "target": {"profile": profile},
            "node": self.node_id,
            "text": (caption or "").strip(),
            "attachments": [{"media_id": media_id}],
        }
        # 同 send()：附件消息也要有自己的 id，不能沿用本轮用户消息的 id。
        msg_id = str(metadata.get("msg_id") or "")
        if not msg_id:
            msg_id = f"n-{uuid.uuid4().hex[:12]}"
        frame["msg_id"] = msg_id
        if reply_to:
            frame["reply_to"] = str(reply_to)
        try:
            # 送达证明：等网关 ack 拿到 seq —— 有 seq 才证明附件这条消息真正落了 messages 表，
            # 而不是"上传成功"那句假话（issue #27：文件躺在 media 目录却没有任何消息引用）。
            ack = await self._send_frame_await_ack(frame)
        except Exception as exc:
            logger.warning("hermeslink: send_document frame failed: %s", exc)
            return SendResult(success=False, error=str(exc), retryable=True)
        if ack is None:
            # 帧发出去了但没等到 ack。acked 超时只是「还没收到 ack」，落库可能晚于超时（A-420）——
            # 先在有界窗口里回查：ack 可能发往了一条正在被 supersede 的链路（消息已入库并推给
            # 客户端，future 却永不 resolve），也可能只是落库慢了几秒。直接判失败会让 agent 重发，
            # 用户看到两张一样的图。对账是只读的（用节点自己的凭据查 lookup），不重发。
            state, reconciled_seq = await self._reconcile_within_window(profile, msg_id)
            if state == _RECONCILE_STORED and reconciled_seq is not None:
                logger.info(
                    "hermeslink: send_document %s reconciled after ack timeout: "
                    "msg_id=%s seq=%s (media_id=%s)",
                    file_path, msg_id, reconciled_seq, media_id,
                )
                return _reconcile_success(msg_id or None, reconciled_seq)
            if state == _RECONCILE_NOT_STORED:
                # M-455：窗口都查不到**不等于**没送到，更**不许**升级成失败。帧已经写进打开的
                # WS —— 网关先落库再回 ack，落库可能晚于整段前台窗口（owner 据报：库已入库、晚
                # 65s，而插件在 45s = ACK 15 + 窗口 30 就把附件判失败并弹「Couldn't deliver」）。
                # 口径：只有「帧写 socket 失败」或「网关明确拒绝」才报错。这里把这条消息交给
                # **后台核对**继续查，前台按「帧写成功 = 送达」如实返回成功（补不到 seq 就留空）。
                logger.info(
                    "hermeslink: send_document %s not visible after %.1fs reconcile window "
                    "(media_id=%s msg_id=%s) — frame write succeeded, treating as delivered and "
                    "handing to background verification",
                    file_path, RECONCILE_WINDOW_S, media_id, msg_id,
                )
                self._spawn_background_verify(profile, msg_id, media_id, file_path)
                return _reconcile_success(msg_id or None, None)
            # P-379：**对账读不出来 ≠ 没送达**。`_send_frame_await_ack` 只有在 `_send_frame`
            # 写成功之后才可能返回 None —— 写异常会在上面就抛出、落进 send_document 的 except
            # （那条才是真·没送到）。帧既然写进了打开的 WS，网关就是先落库、再回 ack；ack 丢失
            # 是重连竞态（#45：ack 被写到一条正在被 supersede 的链路上），而这里对账返回
            # `unknown`（无会话 / 网关不可达 / 共享 token 的 lookup 是 401）只是**读不到**，
            # 不是"没落库"的证据。
            #
            # 旧代码把这层"读不到"直接判成失败：用户明明在 App 里看到了视频，核心却收到
            # `success=False`，于是把 `⚠️ Couldn't deliver the video attachment.` 写进对话、
            # 还可能再发一遍（devbox 2026-11-21，P-379）。这里与纯文本 `send()` 对齐口径：
            # **写成功 = 送达**；ack / 对账只用来补 seq（拿得到就带回去，拿不到就如实记日志），
            # 绝不把一次"读不到"升级成故障。log 用 info（这是状态，不是错误）。
            logger.info(
                "hermeslink: send_document %s delivered without an ack (reconcile=%s) — the "
                "frame write succeeded, treating it as delivered; delivery unconfirmed "
                "(may be in transit); media_id=%s msg_id=%s",
                file_path, state, media_id, msg_id,
            )
            return _reconcile_success(msg_id or None, None)
        error = str(ack.get("error") or "")
        if error:
            # 网关明确拒绝（unknown media_id / too many attachments …），这不是重试能救的。
            logger.warning(
                "hermeslink: send_document %s rejected by gateway: %s (media_id=%s msg_id=%s)",
                file_path, error, media_id, msg_id,
            )
            return SendResult(success=False, error=f"gateway rejected: {error}", retryable=False)
        seq = int(ack.get("seq") or 0)
        logger.info(
            "hermeslink: delivered %s (%s bytes) -> media_id=%s seq=%s msg_id=%s",
            Path(file_path).name, record.get("bytes"), media_id, seq, msg_id,
        )
        # 健康的 ack 也把 seq 带回去：与对账路径同形，调用方拿到的"送达证明"始终一致。
        return _reconcile_success(msg_id or None, seq or None)

    async def send_image_file(
        self,
        chat_id: str,
        image_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SendResult:
        """A local picture goes through the same upload path; the app draws it as a picture
        because the gateway records `image/<subtype>` in the attachment metadata."""
        return await self.send_document(
            chat_id, image_path, caption, reply_to=reply_to, metadata=metadata, **kwargs
        )

    async def send_video(
        self,
        chat_id: str,
        video_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SendResult:
        """A local video goes through the same upload path as a document.

        ！这一条不是可选的：基类 `send_video` 只回一句"native video send unavailable"，
        用户看到的是 `⚠️ Couldn't deliver the video attachment.`（devbox 2026-11-03 实测日志
        `[hermeslink] send_video fallback`）。图片和文件早就有转发实现，视频漏了 —— agent 在这台
        机器上生成的产品片一条都发不出去。上传路径与 send_document 完全一致（`_upload_media`
        + 一帧 `attachments`），网关按扩展名记 `video/mp4`，App 按 mime 渲染。
        """
        return await self.send_document(
            chat_id, video_path, caption, reply_to=reply_to, metadata=metadata, **kwargs
        )

    async def send_voice(
        self,
        chat_id: str,
        audio_path: str,
        caption: Optional[str] = None,
        is_voice_note: bool = False,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SendResult:
        """A local audio file goes through the same upload path as a document.

        核心把音频附件路由到 `send_voice`（`gateway/platforms/base.py:4332`）。插件原先没有
        这个方法，于是落到基类的 "native audio send unavailable"，用户看到
        `⚠️ Couldn't deliver the audio attachment.`（devbox 2026-11-08 实测，6 个 wav 全发不出）。
        与 `send_video` 同一个坑：上传路径就是 `send_document` + 一帧 attachments，
        网关按扩展名记 `audio/wav`，App 按 mime 渲染语音条。
        """
        return await self.send_document(
            chat_id, audio_path, caption, reply_to=reply_to, metadata=metadata, **kwargs
        )

    async def send_streaming_update(
        self,
        chat_id: str,
        content: str,
        *,
        is_final: bool = False,
        metadata: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SendResult:
        """Partial/final reply chunks for token streaming."""
        metadata = metadata or {}
        if not self._connected:
            return SendResult(
                success=False, error="hermeslink link offline", retryable=True
            )
        frame_profile = str(metadata.get("profile") or chat_id or self._default_profile())
        frame = {
            "op": "stream",
            "target": {"profile": frame_profile},
            "node": self.node_id,
            "text": content,
            "final": bool(is_final),
            "msg_id": str(metadata.get("msg_id") or _current_msg_id.get() or ""),
        }
        try:
            await self._send_frame(frame)
        except Exception as exc:
            return SendResult(success=False, error=str(exc), retryable=True)
        return SendResult(success=True)

    async def get_chat_info(self, chat_id: str) -> Dict[str, Any]:
        return {
            "id": chat_id,
            "type": "private",
            "name": f"{self.node_id}/{chat_id}" if chat_id else self.node_id,
            "platform": "hermeslink",
        }

    # -------------------------------------------------------- mini app manifests

    def _configured_miniapps(self) -> List[Dict[str, Any]]:
        """Mini apps this node advertises (see the hermeslink-miniapp skill).

        Accepts a real list from ``extra.miniapps``, a JSON array file named by
        HERMESLINK_MINIAPPS_FILE, or a JSON array in HERMESLINK_MINIAPPS — so the inventory can
        live in a file the node can re-write, which is what makes a change reach the App without
        a restart: the heartbeat re-reads it and pushes when the content differs.
        """
        raw: Any = None
        extra = dict(getattr(self.config, "extra", None) or {})
        if extra.get("miniapps"):
            raw = extra.get("miniapps")
        else:
            path = _secret("HERMESLINK_MINIAPPS_FILE")
            if path:
                try:
                    raw = json.loads(Path(path).expanduser().read_text())
                except Exception:
                    logger.warning("hermeslink: HERMESLINK_MINIAPPS_FILE=%s unreadable", path)
                    raw = None
            if raw is None:
                text = _secret("HERMESLINK_MINIAPPS")
                if text:
                    try:
                        raw = json.loads(text)
                    except json.JSONDecodeError:
                        logger.warning("hermeslink: HERMESLINK_MINIAPPS is not valid JSON; ignored")
                        return []
        if not isinstance(raw, list):
            return []
        return [
            _versioned_icon(dict(app))
            for app in raw
            if isinstance(app, dict) and app.get("slug")
        ]

    async def refresh_miniapps(self, force: bool = False) -> bool:
        """Push the current mini-app manifest, but only when its content changed (#4 #5).

        ``force=True`` is the connect-time publish (from ``hello.ack``). Afterwards the
        heartbeat calls this with ``force=False``: a manifest edited on the node while the link
        stayed up is pushed as a fresh ``manifest.upsert``, which the gateway broadcasts as the
        global ``manifest`` event the foreground rebuilds its list from. Returns True iff a
        frame was actually sent.
        """
        apps = self._configured_miniapps()
        fingerprint = _manifest_fingerprint(apps)
        if not force and fingerprint == self._manifest_fp:
            return False
        if not apps:
            # An empty inventory is a real state, not "every app removed": record it so we do
            # not retry the same empty list every heartbeat. Removal stays explicit
            # (manifest.remove) rather than implied by a missing entry.
            self._manifest_fp = fingerprint
            return False
        sent = await self.upsert_manifest(apps)
        if sent:
            self._manifest_fp = fingerprint
            logger.info(
                "hermeslink: published %d mini app(s) (manifest fp=%s)", len(apps), fingerprint
            )
        return sent

    async def _publish_miniapps(self) -> None:
        await self.refresh_miniapps(force=True)

    async def upsert_manifest(self, apps: List[Dict[str, Any]]) -> bool:
        """Publish this node's mini apps to the gateway (see hermeslink-miniapp)."""
        try:
            await self._send_frame({"op": "manifest.upsert", "node": self.node_id, "apps": apps})
            return True
        except Exception as exc:
            logger.warning("hermeslink: manifest.upsert failed: %s", exc)
            return False

    async def remove_manifest(self, slug: str) -> bool:
        try:
            await self._send_frame({"op": "manifest.remove", "node": self.node_id, "slug": slug})
            return True
        except Exception as exc:
            logger.warning("hermeslink: manifest.remove failed: %s", exc)
            return False


# ---------------------------------------------------------------- registration

def check_requirements() -> bool:
    return AIOHTTP_AVAILABLE


def config_problem(config: PlatformConfig) -> Optional[str]:
    """Human-readable reason this node is not configured yet (None when it is)."""
    extra = dict(getattr(config, "extra", None) or {})
    server = str(extra.get("server") or _secret("HERMESLINK_SERVER")).strip()
    token = str(extra.get("token") or _secret("HERMESLINK_TOKEN")).strip()
    if not server:
        return "hermeslink: set platforms.hermeslink.extra.server (or HERMESLINK_SERVER)"
    if not token:
        return "hermeslink: set platforms.hermeslink.extra.token (or HERMESLINK_TOKEN)"
    return None


def validate_config(config: PlatformConfig) -> bool:
    """``PlatformEntry.validate_config`` contract is ``-> bool``.

    This used to return ``(bool, detail)`` — a non-empty tuple is always truthy, so the
    registry considered every half-configured setup valid. Detail lives in
    :func:`config_problem`.
    """
    return config_problem(config) is None


def is_connected(config: PlatformConfig) -> bool:
    """CONFIGURED — not "socket is up".

    ``gateway/config_env._enable_plugin_platform`` calls this as the enablement gate for
    env-only setups: returning ``False`` makes the platform silently never start, even
    though ``hermes plugins enable`` reported success. Every bundled adapter answers
    ``validate_config(...)`` here for the same reason.
    """
    return validate_config(config)


async def _standalone_send(
    pconfig: Any = None,
    chat_id: Optional[str] = None,
    text: Optional[str] = None,
    thread_id: Optional[str] = None,
    media_files: Optional[Any] = None,
    force_document: bool = False,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Out-of-process cron / `hermes send` delivery.

    The core calls this as ``(pconfig, chat_id, text, media_files=..., force_document=...)``
    and requires a **dict** with ``success`` or ``error`` — returning a ``SendResult`` is
    rejected by ``send_message_tool`` as "returned an invalid result" (#63). The config is
    the passed ``PlatformConfig`` (``pconfig.extra``), not ``kwargs["config"]``: that key is
    not present at the core call site.

    Cron jobs run without the gateway's platform adapters, so a short-lived link is
    opened, the frames are written, and it is closed. This is the only place that opens
    a connection outside the long-lived gateway path. The old ``(chat_id, text,
    config=...)`` shape still works so direct callers/tests do not break.
    """
    # Legacy call shape (pre-#63): first positional arg is the chat id, config in kwargs.
    if isinstance(pconfig, str):
        pconfig, chat_id, text = kwargs.pop("config", None), pconfig, chat_id
    if pconfig is None:
        pconfig = kwargs.pop("config", None)
    if chat_id is None:
        chat_id = kwargs.pop("chat_id", None) or kwargs.pop("profile", None) or ""
    if text is None:
        text = kwargs.pop("text", None) or kwargs.pop("content", None) or ""
    chat_id = str(chat_id or "")
    text = str(text or "")

    if isinstance(pconfig, dict):
        extra = dict(pconfig.get("extra") or pconfig)
    else:
        extra = dict(getattr(pconfig, "extra", None) or {})
    server = str(extra.get("server") or _secret("HERMESLINK_SERVER")).strip()
    token = str(extra.get("token") or _secret("HERMESLINK_TOKEN")).strip()
    node = str(extra.get("node") or _secret("HERMESLINK_NODE") or _default_node_id()).strip()
    if not AIOHTTP_AVAILABLE or not server:
        return {"success": False, "error": "hermeslink: aiohttp/server unavailable"}

    media = media_files
    if media is None:
        for key in ("media_files", "media_paths", "media", "attachments"):
            if kwargs.get(key) is not None:
                media = kwargs.get(key)
                break
    if isinstance(media, (str, bytes, Path)):
        media = [media]
    media_list = list(media or [])

    url = server.rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme in ("http", ""):
        url = "ws://" + url.split("://", 1)[-1]
    elif parsed.scheme == "https":
        url = "wss://" + url.split("://", 1)[-1]
    if not url.endswith("/node"):
        url += "/node"

    http_base = server.rstrip("/")
    http_parsed = urlparse(http_base)
    if http_parsed.scheme == "wss":
        http_base = "https://" + http_base.split("://", 1)[-1]
    elif http_parsed.scheme == "ws":
        http_base = "http://" + http_base.split("://", 1)[-1]
    elif http_parsed.scheme == "":
        http_base = "http://" + http_base

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    session = aiohttp.ClientSession()
    try:
        attachments: List[Dict[str, str]] = []
        for item in media_list:
            if isinstance(item, dict):
                media_id = str(item.get("media_id") or "")
                if media_id:
                    attachments.append({"media_id": media_id})
                    continue
                item = item.get("path") or item.get("uri") or ""
            path = Path(str(item))
            if not path.is_file():
                return {"success": False, "error": f"not a file: {item}"}
            data = path.read_bytes()
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            upload_headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": mime,
                "X-SHA256": hashlib.sha256(data).hexdigest(),
                "X-Filename": quote(path.name, safe=""),
            }
            async with session.post(
                f"{http_base}/api/v1/media", data=data, headers=upload_headers,
                timeout=MEDIA_UPLOAD_TIMEOUT,
                ssl=_ssl_context() if http_base.startswith("https://") else None,
            ) as resp:
                body = await resp.json(content_type=None)
            if resp.status != 200 or not isinstance(body, dict) or not body.get("ok"):
                return {
                    "success": False,
                    "error": f"media upload rejected: HTTP {resp.status} {body}",
                }
            media_id = str(body.get("media_id") or "")
            if not media_id:
                return {"success": False, "error": f"upload returned no media_id: {body}"}
            attachments.append({"media_id": media_id})

        frame: Dict[str, Any] = {
            "op": "message", "target": {"profile": chat_id}, "node": node, "text": text,
        }
        if attachments:
            frame["attachments"] = attachments
        async with session.ws_connect(
            url, headers=headers, timeout=20,
            ssl=_ssl_context() if url.startswith("wss://") else None,
        ) as ws:
            # ``cron: True`` + an EMPTY profile list is the contract that tells the gateway this
            # is a transient borrower of the node id, NOT the node reconnecting (G-388): the
            # gateway must not let this short-lived socket supersede the persistent link. Drop
            # either marker and the gateway closes the real link on every cron run — the node
            # then reconnects, a self-inflicted reconnect storm with a grey flash and a full
            # backlog re-drain. Keep both.
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": PROTOCOL_VERSION, "node": node,
                "profiles": [], "since_seq": 0, "cron": True,
            }))
            await ws.send_str(json.dumps(frame))
            await asyncio.sleep(0.5)  # let the gateway ACK before teardown
        return {"success": True}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    finally:
        await session.close()


def _env_enablement(config: Optional[PlatformConfig] = None) -> Optional[dict]:
    """``env_enablement_fn``: seed ``PlatformConfig.extra`` from env before adapter creation.

    Must return a dict (or None) — ``gateway/config_env._plugin_probe_seed`` only accepts a
    non-empty **dict**; returning ``True`` (as this used to) discards the seed, leaves
    ``extra`` empty, and the platform is then judged unconfigured. ``None`` = not set up.
    """
    server = _secret("HERMESLINK_SERVER")
    token = _secret("HERMESLINK_TOKEN")
    if not server or not token:
        return None
    seed: Dict[str, Any] = {"server": server, "token": token}
    node = _secret("HERMESLINK_NODE")
    if node:
        seed["node"] = node
    profiles = _secret("HERMESLINK_PROFILES")
    if profiles:
        seed["profiles"] = [p.strip() for p in profiles.split(",") if p.strip()]
    # Home = one profile; the core lifts this dict into a HomeChannel. Without it every new
    # conversation opens with the "No home channel is set" nudge and cron results have
    # nowhere to go.
    home = _secret("HERMESLINK_HOME_CHANNEL") or _secret("HERMESLINK_HOME_PROFILE")
    if home:
        seed["home_channel"] = {
            "chat_id": home,
            "name": _secret("HERMESLINK_HOME_CHANNEL_NAME", "Home") or "Home",
        }
    return seed


def register(ctx) -> None:
    """Plugin entry point — called by the Hermes plugin system at startup."""
    # Audit uplink: tool name + args + a result SUMMARY only, never the full body.
    try:
        ctx.register_hook("post_tool_call", _on_post_tool_call)
    except Exception:
        logger.warning("hermeslink: post_tool_call hook unavailable; audit uplink disabled")

    # §13-④ typewriter: observe the token stream of OUR chats (observer-only — registering
    # these hooks does not change how the core calls the model, it only mirrors deltas).
    for _hook, _cb in (
        ("on_stream_start", _on_stream_start),
        ("on_stream_delta", _on_stream_delta),
        ("on_stream_end", _on_stream_end),
    ):
        try:
            ctx.register_hook(_hook, _cb)
        except Exception:
            logger.warning("hermeslink: %s hook unavailable; typewriter disabled", _hook)

    # §8-②: the agent can ask with buttons. Registered here (not in core) because this plugin owns
    # the card machinery; check_fn keeps the tool invisible on platforms whose picker means
    # something else, and in a process where the link never came up.
    try:
        from . import choices as _choices

        ctx.register_tool(
            name="offer_choices",
            toolset="hermeslink",
            schema=_choices.CHOICE_SCHEMA,
            handler=_choices.offer_choices,
            is_async=True,
            check_fn=_choices.available,
            description="Ask the user to pick one of a few options with tappable buttons.",
            emoji="🔘",
        )
    except Exception:
        logger.warning("hermeslink: offer_choices tool unavailable", exc_info=True)

    ctx.register_platform(
        name="hermeslink",
        label="HermesLink",
        adapter_factory=lambda cfg: HermesLinkAdapter(cfg),
        check_fn=check_requirements,
        validate_config=validate_config,
        is_connected=is_connected,
        required_env=["HERMESLINK_SERVER", "HERMESLINK_TOKEN"],
        install_hint="pip install aiohttp   # already a Hermes dependency",
        env_enablement_fn=_env_enablement,
        cron_deliver_env_var="HERMESLINK_HOME_CHANNEL",
        standalone_sender_fn=_standalone_send,
        allowed_users_env="HERMESLINK_ALLOWED_USERS",
        allow_all_env="HERMESLINK_ALLOW_ALL_USERS",
        max_message_length=DEFAULT_MAX_MESSAGE_LENGTH,
        emoji="🔗",
        pii_safe=False,  # chat text may contain credentials/PII — redaction is server-side
        allow_update_command=True,
        platform_hint=(
            "You are communicating through HermesLink, the owner's private app for talking "
            "to this Hermes node. Each profile is a long-lived contact (like Telegram): "
            "conversation history persists and there is no 'new chat' action. Markdown is "
            "rendered by the app, so tables and fenced code blocks work. Do not invent "
            "links or attachment URLs — media is delivered through the app itself. When the "
            "owner needs to decide between options, ask with the offer_choices tool: the "
            "question then also lands in their decision panel, where it is tracked until "
            "answered."
        ),
    )

    # A re-discovery (Hermes' `reload-plugins`, A-424) re-enters register() while the existing
    # links stay open. Ring them so the new plugin version reaches the gateway now: otherwise the
    # gateway keeps the hash captured when the link opened and the client shows a false upgrade.
    for _adapter in list(_LIVE_ADAPTERS):
        try:
            _adapter.request_version_announce()
        except Exception:  # noqa: BLE001
            logger.debug("hermeslink: version announce on reload failed", exc_info=True)
