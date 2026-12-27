"""Message store — Postgres is the authoritative record (AGENTS.md §2: server is stateful).

Everything the app, the nodes and the audit trail need survives a socket dying: the store
owns ``seq`` (the monotonic cursor behind ``since_seq`` backfill) and is the only writer.
"""

from __future__ import annotations

import json
import logging
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import asyncpg


def wire_default(o: Any) -> Any:
    """Anything JSON cannot express, on its way to a client or into a stored payload.

    Datetimes go out as ISO-8601. Python's `str(datetime)` uses a **space** where the `T` belongs
    ("2026-10-26 04:14:02.117813+00:00") and the desktop client's `Instant.parse` rejects it, so
    every message arrived without a usable timestamp and the bubbles rendered no time at all
    (owner report, 2026-10-26). Clients still tolerate the old shape for rows they already cached.
    """
    isoformat = getattr(o, "isoformat", None)
    if callable(isoformat):
        return isoformat()
    return str(o)

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema.sql"

# Handoff claim lease (minutes): a device that claimed a handoff but died before resolving
# must not brick the chat — after this long the claim reads as pending again and any device
# may re-claim. Must exceed the app's 10-minute write timeout (Link.kt HANDOFF_WRITE_TIMEOUT_MS)
# so a live owner always resolves before a take-over can fire.
HANDOFF_CLAIM_LEASE_MINUTES = 15


class Store:
    """Thin async wrapper over the gateway schema. One pool, no ORM."""

    def __init__(self, db_url: str) -> None:
        self._db_url = db_url
        self._pool: Optional[asyncpg.Pool] = None

    # ------------------------------------------------------------- lifecycle

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(self._db_url, min_size=1, max_size=8)
        await self.init_schema()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("store is not connected")
        return self._pool

    async def init_schema(self) -> None:
        sql = SCHEMA_PATH.read_text()
        async with self.pool.acquire() as conn:
            await conn.execute(sql)
            # schema.sql only creates tables that do not exist; a column added later has to be
            # migrated explicitly or an existing database silently keeps the old shape.
            await conn.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS client_at_ms BIGINT")
            # #125 显示回归（G-365）：title 曾默认写 "node · profile"，而客户端列表行又把 node
            # 单独渲染一次 → 同一行出现两个 node（owner 原话「eyuva-vps·default eyuva-vps」）。
            # 存量行按同一个形状回填成 profile，从未设过标题（NULL）的同样补上；人工改名形状不符
            # 则不动。幂等，每次连库跑一次即可，不必等有人改名或新发消息。
            # 迁移在启动时读库即时生效，写入路径（ensure_profile / upsert_node）改默认值要等本进程
            # 用新码重载；读数落 journal（`UPDATE <n>`，n=存量行数，0=无）。
            migrated = await conn.execute(
                "UPDATE profiles SET title = profile"
                " WHERE title IS NULL OR title = node_id || ' · ' || profile"
            )
            logger.info("contacts title migration: %s", migrated)
        logger.info("schema ready (%s)", SCHEMA_PATH.name)

    async def healthy(self) -> bool:
        try:
            async with self.pool.acquire() as conn:
                return await conn.fetchval("SELECT 1") == 1
        except Exception:
            logger.warning("db health check failed", exc_info=True)
            return False

    # ----------------------------------------------------------------- nodes

    async def upsert_node(
        self,
        node_id: str,
        agent_version: str = "",
        profiles: Optional[List[str]] = None,
        hermes_version: str = "",
        plugin_version: str = "",
    ) -> None:
        profiles = profiles or []
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO nodes (node_id, agent_version, profiles, hermes_version, plugin_version)
                VALUES ($1, $2, $3::jsonb, $4, $5)
                ON CONFLICT (node_id) DO UPDATE
                   SET agent_version  = EXCLUDED.agent_version,
                       profiles       = EXCLUDED.profiles,
                       -- 空值不覆盖已有读数：老插件不上报这两个字段，别把上一次的值抹掉
                       hermes_version = coalesce(nullif(EXCLUDED.hermes_version, ''), nodes.hermes_version),
                       plugin_version = coalesce(nullif(EXCLUDED.plugin_version, ''), nodes.plugin_version),
                       last_seen      = now()
                """,
                node_id, agent_version, json.dumps(profiles), hermes_version, plugin_version,
            )
            for profile in profiles:
                await conn.execute(
                    """
                    -- title 默认 = profile（#125 回归，G-365）：客户端列表行自己渲染一次 node，
                    -- title 里再带 node 就是同一行两个 node。人工改名仍不被 hello 覆盖。
                    INSERT INTO profiles (node_id, profile, title)
                    VALUES ($1, $2, $2)
                    ON CONFLICT (node_id, profile) DO UPDATE
                       SET last_active = now(),
                           title = COALESCE(profiles.title, EXCLUDED.title)
                    """,
                    node_id, profile,
                )

    async def known_nodes(self) -> List[str]:
        async with self.pool.acquire() as conn:
            return [r["node_id"] for r in await conn.fetch("SELECT node_id FROM nodes ORDER BY node_id")]

    async def touch_node(self, node_id: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET last_seen = now() WHERE node_id = $1", node_id)

    async def refresh_node_plugin_version(self, node_id: str, plugin_version: str) -> None:
        """Update a node's plugin_version from a heartbeat, but only when it actually changed.

        An in-process plugin reload does not reconnect the link, so the version a node reported in
        its original ``hello`` can be stale (A-424). The heartbeat now carries the current value;
        this writes it without touching ``last_seen`` (``touch_node`` already did) and without a
        write on every beat when nothing changed. An empty value is ignored — "not reported" must
        not erase the last reading.
        """
        if not plugin_version:
            return
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE nodes SET plugin_version = $2"
                " WHERE node_id = $1 AND coalesce(plugin_version, '') IS DISTINCT FROM $2",
                node_id, plugin_version,
            )

    async def list_nodes(self) -> List[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT node_id, agent_version, plugin_version, hermes_version, profiles, last_seen"
                " FROM nodes ORDER BY node_id"
            )
        return [dict(r) | {"profiles": json.loads(r["profiles"])} for r in rows]

    async def ensure_profile(self, node_id: str, profile: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                -- title defaults to the PROFILE name, not "node · profile": the client renders the
                -- node once on its own, so a title that repeats it prints the node twice in one row
                -- (owner: 「eyuva-vps·default eyuva-vps」). NULL was the other failure — the App
                -- printed the literal "null" for every conversation — so a real string is always
                -- written; a human rename must never be overwritten by a later hello, hence
                -- COALESCE on the existing value.
                INSERT INTO profiles (node_id, profile, title)
                VALUES ($1, $2, $2)
                ON CONFLICT (node_id, profile) DO UPDATE
                    SET last_active = now(),
                        title = COALESCE(profiles.title, EXCLUDED.title)
                """,
                node_id, profile,
            )

    async def ensure_favorites(self, node_id: str, profile: str, title: str) -> None:
        """Create the synthetic (node, profile) the favorites session lives under (M-441).

        The favorites session is a real ``(node, profile)`` row on purpose: every existing read
        path — contacts, history, replay, read state — then works unchanged, so the two clients
        need only UI work (M-442). Its ``node_id`` is reserved and is never a live node link:
        ``Gateway._handshake`` refuses a node that claims it and ``handle_app_send`` never pushes a
        favorites message to a node, so no agent is ever invoked. Idempotent; a human rename of the
        title is preserved (COALESCE), the default title is only backfilled when missing.
        """
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO nodes (node_id, agent_version, profiles)
                VALUES ($1, 'favorites', '[]'::jsonb)
                ON CONFLICT (node_id) DO NOTHING
                """,
                node_id,
            )
            await conn.execute(
                """
                INSERT INTO profiles (node_id, profile, title)
                VALUES ($1, $2, $3)
                ON CONFLICT (node_id, profile) DO UPDATE
                    SET title = COALESCE(profiles.title, EXCLUDED.title)
                """,
                node_id, profile, title,
            )

    # -------------------------------------------------------------- messages

    async def add_app_message(
        self, node_id: str, profile: str, text: str, msg_id: Optional[str] = None,
        reply_to: Optional[str] = None, media: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
        client_at_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Persist an app->node message. ``msg_id`` is idempotent: a retried send does not
        create a second row, it returns the row already stored."""
        await self.ensure_profile(node_id, profile)
        async with self.pool.acquire() as conn:
            if msg_id:
                existing = await conn.fetchrow(
                    "SELECT seq, msg_id FROM messages WHERE node_id=$1 AND msg_id=$2"
                    " AND direction='app'",
                    node_id, msg_id,
                )
                if existing is not None:
                    return {"seq": existing["seq"], "msg_id": existing["msg_id"],
                            "duplicate": True}
            row = await conn.fetchrow(
                """
                INSERT INTO messages (node_id, profile, direction, msg_id, reply_to, text, media,
                                      attachments, client_at_ms)
                VALUES ($1, $2, 'app', $3, $4, $5, $6, $7, $8)
                RETURNING seq, msg_id, client_at_ms
                """,
                node_id, profile, msg_id, reply_to, text, media,
                json.dumps(attachments) if attachments else None, client_at_ms,
            )
        return {"seq": row["seq"], "msg_id": row["msg_id"], "duplicate": False,
                "client_at_ms": row["client_at_ms"]}

    async def mark_app_receipt(
        self, node_id: str, profile: str, seq: int, state: str
    ) -> Optional[Dict[str, Any]]:
        """Stamp a receipt on one of the App's own messages.

        `state="delivered"` means the node has the frame; `"read"` means the agent has it in a turn.
        Read implies delivered, so both columns are filled in the read case — a bubble must never
        jump to ✓✓ without having passed through ✓.
        """
        # One SET per column: assigning delivered_at twice (the read case used to set both) is a
        # Postgres syntax error, not a no-op.
        stamp = ("agent_read_at = COALESCE(agent_read_at, now()), "
                 "delivered_at = COALESCE(delivered_at, now())") if state == "read" else \
                "delivered_at = COALESCE(delivered_at, now())"
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                UPDATE messages
                   SET {stamp}
                 WHERE node_id = $1 AND profile = $2 AND seq = $3 AND direction = 'app'
                RETURNING seq, delivered_at, agent_read_at
                """,
                node_id, profile, seq,
            )
            return dict(row) if row else None

    async def profile_node(self, profile: str) -> Optional[str]:
        """Which node owns this profile (profiles are keyed by (node, profile))."""
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT node_id FROM profiles WHERE profile = $1 ORDER BY last_active DESC LIMIT 1",
                profile,
            )

    async def mark_delivered(self, node_id: str, profile: str, up_to_seq: int) -> int:
        """Stamp every node message at or below [up_to_seq] as delivered. Idempotent."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                UPDATE messages SET delivered_at = now()
                WHERE node_id = $1 AND profile = $2 AND direction = 'node'
                  AND seq <= $3 AND delivered_at IS NULL
                RETURNING seq
                """,
                node_id, profile, up_to_seq,
            )
            return len(rows)

    async def add_node_message(
        self, node_id: str, profile: str, text: str, *, msg_id: Optional[str] = None,
        reply_to: Optional[str] = None, kind: str = "message", is_final: bool = True,
        media: Optional[str] = None, meta: Optional[Dict[str, Any]] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        await self.ensure_profile(node_id, profile)
        async with self.pool.acquire() as conn:
            # A node message must never share its id with another row. The agent's "↪ Redirected
            # current run" notice is emitted with the id of the app message it interrupts, and a
            # client that dedupes local outbox rows by msg_id then hides the user's own bubble
            # (measured: app row 2910 and node row 2911 shared one id). Suffix the node copy.
            if msg_id:
                base = msg_id.split(":n")[0]
                # 同一个 base id 的重发是**重试**，不是新消息：节点断线重连会把同一条再发一遍，
                # 旧实现给它加后缀再插一行，客户端就显示两条一模一样的（实测 28308/28330、
                # 30197/30202、23614/23624，文本相同、msg_id 只差 `:nxx`，间隔 1–11 分钟）。
                # 只有"base 相同但文本不同"才是真的两份东西（agent 的 ↪ Redirect 通知会复用
                # 被打断那条的 id），那种仍按旧规则加后缀。
                prior = await conn.fetchrow(
                    """
                    SELECT seq, direction, text FROM messages
                    WHERE node_id = $1 AND (msg_id = $2 OR msg_id LIKE $3)
                      AND created_at > now() - interval '30 minutes'
                    ORDER BY seq LIMIT 1
                    """,
                    node_id, base, f"{base}:n%",
                )
                if prior:
                    if prior["direction"] == "node" and prior["text"] == text:
                        return prior["seq"]      # 幂等：重试不产生第二行
                    msg_id = f"{base}:n{secrets.token_hex(3)}"
            return await conn.fetchval(
                """
                INSERT INTO messages
                    (node_id, profile, direction, msg_id, reply_to, kind, is_final, text, media,
                     meta, attachments)
                VALUES ($1, $2, 'node', $3, $4, $5, $6, $7, $8, $9, $10)
                RETURNING seq
                """,
                node_id, profile, msg_id, reply_to, kind, is_final, text, media,
                json.dumps(meta) if meta else None,
                json.dumps(attachments) if attachments else None,
            )

    async def backlog(self, node_id: str, since_seq: int, limit: int = 200) -> List[Dict[str, Any]]:
        """App messages this node has not seen yet — the reconnect drain.

        Must carry the same content the live `deliver` frame carries. It used to select only
        `seq, profile, msg_id, text`, so a picture (or an ordered attachment set) sent while
        the node was offline arrived as an empty text message: silent data loss that the user
        only notices when the agent answers about nothing.
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT seq, profile, msg_id, reply_to, text, media, attachments,
                       direction, created_at, client_at_ms FROM messages
                WHERE node_id = $1 AND direction = 'app' AND seq > $2
                ORDER BY seq LIMIT $3
                """,
                node_id, since_seq, limit,
            )
        out = []
        for r in rows:
            row = dict(r)
            # asyncpg hands JSONB back as a string; the deliver frame wants a real array.
            if isinstance(row.get("attachments"), str):
                try:
                    row["attachments"] = json.loads(row["attachments"])
                except Exception:
                    row["attachments"] = None
            out.append(row)
        return out

    async def node_message_seq(self, node_id: str, msg_id: str, kind: str) -> Optional[int]:
        """Seq of an existing node-authored row, or None.

        Exists so an approval card is idempotent on `msg_id`: the plugin re-sends cards it has
        not seen acked when it reconnects, and inserting again produced two identical cards —
        tapping the first left the second live, so a second tap hit the gateway's 409.
        """
        if not msg_id:
            return None
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                """
                SELECT seq FROM messages
                WHERE node_id = $1 AND msg_id = $2 AND kind = $3
                ORDER BY seq DESC LIMIT 1
                """,
                node_id, msg_id, kind,
            )

    async def oldest_unanswered(self, node_id: str, profile: str) -> Optional[str]:
        """msg_id of the oldest app message in this chat that has no FINAL reply yet.

        The gateway owns delivery order, so it — not the node — decides which app message a
        reply answers. ``kind='stream'`` rows deliberately do not count as answered: partials
        arrive first and must not push the anchor onto the next queued message.
        """
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                """
                SELECT m.msg_id FROM messages m
                WHERE m.node_id = $1 AND m.profile = $2 AND m.direction = 'app'
                  AND m.msg_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM messages r
                      WHERE r.node_id = m.node_id AND r.profile = m.profile
                        AND r.direction = 'node' AND r.reply_to = m.msg_id
                        -- A real answer is a `message` row, or a stream that actually finished.
                        -- `is_final` was ignored here, so a reply delivered only as the final
                        -- stream chunk left the anchor pointing at an older message and the
                        -- next reply attached to the wrong question.
                        AND (r.kind = 'message' OR (r.kind = 'stream' AND r.is_final)))
                ORDER BY m.seq LIMIT 1
                """,
                node_id, profile,
            )

    async def search_messages(
        self, query: str, *, limit: int = 50, node_id: Optional[str] = None,
        profile: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Newest-first text matches, with the owning (node, profile) so the app can jump there.

        ILIKE, not full-text: the corpus is one person's conversations (tens of thousands of rows),
        a sequential scan takes a few milliseconds, and a tsvector column would have to be kept in
        sync by every writer for a benefit nobody would feel at this size. Revisit when a search
        takes longer than ~50ms, and measure before switching.
        """
        like = f"%{query}%"
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT node_id, profile, seq, msg_id, direction, text, created_at
                  FROM messages
                 WHERE text ILIKE $1
                   AND ($2::text IS NULL OR node_id = $2)
                   AND ($3::text IS NULL OR profile = $3)
                 ORDER BY seq DESC
                 LIMIT $4
                """,
                like, node_id, profile, limit,
            )
        return [dict(r) for r in rows]

    async def history(
        self, profile: str, since_seq: int = 0, limit: int = 100, *,
        node_id: str, before_seq: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """One page of one (node, profile) chat, in three modes:

        * ``before_seq`` — the `limit` rows **older** than it, ascending. This is what lets a
          client that cold-started on "the newest N" walk back to the beginning of a long
          conversation; without it a fresh install can never see below its first page.
        * ``since_seq > 0`` — everything newer than the cursor, oldest first (catch-up).
        * neither — the newest `limit` rows (a cold start wants the tail, not the head).

        ``node_id`` is mandatory (keyword-only so no caller can pass it by accident): several
        nodes publish the same profile name (every swarm node has a ``default``), and a
        profile-only read merges those conversations into one — the multi-node crosstalk bug.
        """
        async with self.pool.acquire() as conn:
            if before_seq is not None and before_seq > 0:
                rows = await conn.fetch(
                    """
                    SELECT seq, node_id, profile, direction, msg_id, reply_to, kind, is_final,
                           text, media, attachments, meta, created_at, client_at_ms, delivered_at, agent_read_at FROM messages
                    WHERE profile = $1 AND node_id = $4 AND seq < $2
                    ORDER BY seq DESC LIMIT $3
                    """,
                    profile, before_seq, limit, node_id,
                )
                rows = list(reversed(rows))
            elif since_seq > 0:
                # Catch-up: everything newer than what the caller already has, oldest first.
                rows = await conn.fetch(
                    """
                    SELECT seq, node_id, profile, direction, msg_id, reply_to, kind, is_final,
                           text, media, attachments, meta, created_at, client_at_ms, delivered_at, agent_read_at FROM messages
                    WHERE profile = $1 AND node_id = $4 AND seq > $2
                    ORDER BY seq LIMIT $3
                    """,
                    profile, since_seq, limit, node_id,
                )
            else:
                # Cold start: the caller has nothing, so "the first N" would hand a fresh install
                # a conversation frozen at its oldest page while the newest messages never arrive
                # (the contact list preview comes from a different query, which is exactly the
                # "visible in the list, missing in the chat" split this fixes). Take the LATEST N
                # and re-order ascending for display.
                rows = await conn.fetch(
                    """
                    SELECT seq, node_id, profile, direction, msg_id, reply_to, kind, is_final,
                           text, media, attachments, meta, created_at, client_at_ms, delivered_at, agent_read_at FROM messages
                    WHERE profile = $1 AND node_id = $3
                    ORDER BY seq DESC LIMIT $2
                    """,
                    profile, limit, node_id,
                )
                rows = list(reversed(rows))
        # Normalise at the store boundary (JSONB arrives from asyncpg as a string): every caller —
        # REST history, the replay batch, the share page — must see real arrays/objects. A string
        # here reached the App as a string, whose `optJSONArray` returns null, so a picture that
        # was fine live vanished on the next cold start.
        out: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            for field in ("attachments", "meta"):
                value = item.get(field)
                if isinstance(value, str):
                    try:
                        item[field] = json.loads(value)
                    except (TypeError, ValueError):
                        item[field] = None
            # 时间字段同一个东西两个名字：库列 `created_at`，协议与实时帧用 `at`。
            # 缺别名时实测 macOS 端 1024/2003 行的 `at` 是 nil → 分组逻辑把每一行都当"跨天"，
            # 聊天里出现一长串重复的"今天"分隔；Android 的历史行也同样拿不到时间。
            # 在 store 边界补齐，所有调用方（历史、replay、分享页）一次修好。
            if item.get("at") is None and item.get("created_at") is not None:
                created = item["created_at"]
                item["at"] = created.isoformat() if hasattr(created, "isoformat") else created
            out.append(item)
        return out

    async def profile_nodes(self, profile: str) -> List[str]:
        """Every node that serves [profile]. More than one means the caller MUST name the node."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT node_id FROM profiles WHERE profile = $1 ORDER BY last_active DESC", profile)
        return [r["node_id"] for r in rows]

    async def read_seqs(self) -> Dict[str, int]:
        """"node/profile" -> highest read seq, for folding into the contacts response.

        Keyed by the PAIR: every node has a `default`, and a profile-wide cursor let a read on one
        machine clear the unread badge of another (owner, 2026-10-27).
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT node_id, profile, read_seq FROM read_state")
        return {f'{r["node_id"]}/{r["profile"]}': int(r["read_seq"]) for r in rows}

    async def report_read(self, node_id: str, profile: str, seq: int) -> int:
        """Max-wins upsert for ONE (node, profile); returns the stored value so a stale device
        cannot rewind it."""
        async with self.pool.acquire() as conn:
            return int(
                await conn.fetchval(
                    """
                    INSERT INTO read_state (node_id, profile, read_seq) VALUES ($1, $2, $3)
                    ON CONFLICT (node_id, profile) DO UPDATE
                        SET read_seq = GREATEST(read_state.read_seq, EXCLUDED.read_seq),
                            updated_at = now()
                    RETURNING read_seq
                    """,
                    node_id, profile, seq,
                )
            )

    # -------------------------------------------------------------- handoff state

    async def mark_handoff_pending(self, node_id: str, profile: str) -> None:
        """A compression warning arrived: banner should show, ready for a device to claim it.

        Idempotent — a warning re-arriving does not disturb an in-flight ``running`` handoff
        (the sequence is already under way; re-raising pending would re-enable the button).
        It also must NOT refresh ``updated_at`` of a running row: a warning that keeps
        re-firing would otherwise keep an orphaned claim fresh forever and the lease in
        [start_handoff] could never expire (owner: 认领端死了，他端永久「处理中」).
        """
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO handoff_state (node_id, profile, state) VALUES ($1, $2, 'pending')
                ON CONFLICT (node_id, profile) DO UPDATE
                    SET state = CASE WHEN handoff_state.state = 'running'
                                     THEN 'running' ELSE 'pending' END,
                        updated_at = CASE WHEN handoff_state.state = 'running'
                                          THEN handoff_state.updated_at ELSE now() END
                """,
                node_id, profile,
            )

    async def start_handoff(self, node_id: str, profile: str) -> bool:
        """CAS pending -> running. Returns True only for the ONE device that won the claim.

        Every other device's call returns False and shows "handled on another device" — this is
        what stops two phones from both firing the write-document//new sequence.

        A claim is a LEASE, not a tombstone: the claiming device can die (app killed, network
        gone) before it resolves, and a plain pending->running CAS would then brick the chat —
        every other device shows 「他端处理中」 forever and compression stays blocked (owner
        report). A running row older than the lease becomes claimable again. The lease must
        exceed the app's 10-minute write timeout so a live owner always resolves before any
        take-over can fire.
        """
        async with self.pool.acquire() as conn:
            claimed = await conn.fetchval(
                """
                UPDATE handoff_state SET state = 'running', updated_at = now()
                WHERE node_id = $1 AND profile = $2
                  AND (state = 'pending'
                       OR (state = 'running'
                           AND updated_at < now() - make_interval(mins => $3)))
                RETURNING profile
                """,
                node_id, profile, HANDOFF_CLAIM_LEASE_MINUTES,
            )
        return claimed is not None

    async def touch_handoff(self, node_id: str, profile: str) -> None:
        """Refresh the claim's lease: a long write must not look abandoned to other devices."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE handoff_state SET updated_at = now() "
                "WHERE node_id = $1 AND profile = $2 AND state = 'running'",
                node_id, profile,
            )

    async def resolve_handoff(self, node_id: str, profile: str) -> None:
        """Mark the handoff handled (completed OR dismissed) for every device."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO handoff_state (node_id, profile, state) VALUES ($1, $2, 'resolved')
                ON CONFLICT (node_id, profile) DO UPDATE
                    SET state = 'resolved', updated_at = now()
                """,
                node_id, profile,
            )

    async def handoff_states(self) -> Dict[str, str]:
        """profile -> state (only profiles that have ever been alerted).

        A stale ``running`` (claim older than the lease, owner presumed dead) reads back as
        ``pending`` so every device's banner becomes actionable again on its own — no
        sweeper, no manual DB surgery.
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT node_id, profile,
                       CASE WHEN state = 'running'
                                 AND updated_at < now() - make_interval(mins => $1)
                            THEN 'pending' ELSE state END AS state
                FROM handoff_state
                """,
                HANDOFF_CLAIM_LEASE_MINUTES,
            )
        return {f'{r["node_id"]}/{r["profile"]}': r["state"] for r in rows}

    async def meta_by_seqs(self, seqs: List[int]) -> List[Dict[str, Any]]:
        """Current (kind, meta) for the interactive rows the client asks about (report F4)."""
        if not seqs:
            return []
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT seq, kind, meta FROM messages
                WHERE seq = ANY($1::bigint[]) AND kind IN ('approval', 'card')
                """,
                seqs,
            )
        out = []
        for r in rows:
            meta = r["meta"]
            if isinstance(meta, str):
                meta = json.loads(meta)
            out.append({"seq": r["seq"], "kind": r["kind"], "meta": meta})
        return out

    async def create_pairing_code(self, code_hash: str, app_token: str, ttl_seconds: int) -> Dict[str, Any]:
        """Mint a one-shot pairing code.

        The code itself is never stored - only its hash, so a dump of this table cannot be replayed as a
        credential. Expired rows are swept on the way in rather than by a cron job.
        """
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM pairing_codes WHERE expires_at < now()")
            row = await conn.fetchrow(
                """
                INSERT INTO pairing_codes (code_hash, app_token, expires_at)
                VALUES ($1, $2, now() + ($3 || ' seconds')::interval)
                RETURNING expires_at
                """,
                code_hash, app_token, str(int(ttl_seconds)),
            )
        return {"expires_at": row["expires_at"] if row else None}

    async def redeem_pairing_code(self, code_hash: str, used_from: str) -> Optional[Dict[str, Any]]:
        """Redeem a code exactly once.

        A single UPDATE ... RETURNING does the check and the consumption in one statement: doing it in two
        (SELECT then UPDATE) lets two concurrent redemptions of the same code both succeed, which is the
        one property a pairing code must have.
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE pairing_codes
                   SET used_at = now(), used_from = $2
                 WHERE code_hash = $1
                   AND used_at IS NULL
                   AND expires_at > now()
                RETURNING app_token, expires_at
                """,
                code_hash, used_from,
            )
        return dict(row) if row else None

    # ---------------------------------------------------------------- devices

    async def create_device(
        self,
        *,
        peer: str = "",
        platform: Optional[str] = None,
        model: Optional[str] = None,
        device_name: Optional[str] = None,
        os_version: Optional[str] = None,
        app_version: Optional[str] = None,
        app_build: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Issue a new device credential. The secret is generated here and returned once.

        Why the secret is stored in plain instead of hashed: the connection handshake is
        ``HMAC(secret, nonce|ts)``, and a hash cannot verify an HMAC. The real boundary this table
        buys is "one key per device, revocable on its own", not "useless after a dump" — the same
        boundary the shared app token already had.
        """
        for _ in range(4):
            device_id = "d_" + secrets.token_urlsafe(9)[:12]
            secret = secrets.token_urlsafe(32)
            async with self.pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    INSERT INTO devices (device_id, secret, kind, platform, model, device_name,
                                         os_version, app_version, app_build, peer)
                    VALUES ($1, $2, 'device', $3, $4, $5, $6, $7, $8, $9)
                    ON CONFLICT (device_id) DO NOTHING
                    RETURNING device_id, first_seen, last_seen
                    """,
                    device_id, secret, platform, model, device_name, os_version,
                    app_version, app_build, peer,
                )
            if row:
                return {"device_id": row["device_id"], "secret": secret,
                        "first_seen": row["first_seen"], "last_seen": row["last_seen"]}
        raise RuntimeError("could not allocate a device id")

    async def device_by_id(self, device_id: str) -> Optional[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM devices WHERE device_id = $1", device_id)
        return dict(row) if row else None

    async def touch_device(
        self,
        device_id: str,
        *,
        peer: Optional[str] = None,
        platform: Optional[str] = None,
        model: Optional[str] = None,
        device_name: Optional[str] = None,
        os_version: Optional[str] = None,
        app_version: Optional[str] = None,
        app_build: Optional[int] = None,
        client_id: Optional[str] = None,
        stale_seconds: int = 60,
    ) -> None:
        """Record activity. Matches (and writes) at most once per *stale_seconds* per device.

        REST calls authenticate on every request, so an unconditional UPDATE put a row lock and a
        WAL record behind every single read: measured 2026-10-28 at 64 concurrent readers the
        gateway held ~200 rps while using 0.4 of a core — a lock queue, not CPU. The staleness
        predicate now lives in the WHERE clause, so the common case matches zero rows and takes no
        row lock at all. Cost: the device list can show activity up to a minute old.

        A call that carries DISPLAY FIELDS is a `hello`, not an activity ping, and it must land:
        the auth step has just touched the row (stale_seconds=0), so the staleness predicate was
        false for every hello that followed and a freshly paired device kept an empty model and
        platform forever — Settings showed a raw `d_xxx` row instead of the phone's name
        (measured 2026-11-01).
        """
        has_metadata = any(v is not None for v in
                           (platform, model, device_name, os_version, app_version, app_build, client_id))
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE devices
                   SET platform    = COALESCE($2, platform),
                       model       = COALESCE($3, model),
                       device_name = COALESCE($4, device_name),
                       os_version  = COALESCE($5, os_version),
                       app_version = COALESCE($6, app_version),
                       app_build   = COALESCE($7, app_build),
                       client_id   = COALESCE($8, client_id),
                       peer        = COALESCE($9, peer),
                       last_seen   = now()
                 WHERE device_id = $1 AND revoked_at IS NULL
                   AND ($11 OR last_seen < now() - ($10 || ' seconds')::interval)
                """,
                device_id, platform, model, device_name, os_version,
                app_version, app_build, client_id, peer or None, str(int(stale_seconds)),
                has_metadata,
            )

    async def node_credential_put(self, node_id: str, secret_hash: str) -> None:
        """Issue (or rotate) one node's credential. Rotation revives a revoked node."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO node_credentials (node_id, secret_hash)
                VALUES ($1, $2)
                ON CONFLICT (node_id) DO UPDATE
                   SET secret_hash = EXCLUDED.secret_hash, created_at = now(), revoked_at = NULL
                """,
                node_id, secret_hash,
            )

    async def node_credential_hash(self, node_id: str) -> Optional[str]:
        """Hash of this node's live credential, or None when missing/revoked."""
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT secret_hash FROM node_credentials WHERE node_id = $1 AND revoked_at IS NULL",
                node_id,
            )

    async def node_credential_revoke(self, node_id: str) -> bool:
        async with self.pool.acquire() as conn:
            row = await conn.fetchval(
                "UPDATE node_credentials SET revoked_at = now() "
                " WHERE node_id = $1 AND revoked_at IS NULL RETURNING node_id",
                node_id,
            )
        return bool(row)

    async def node_credentials(self) -> List[Dict[str, Any]]:
        """Who has a credential, and since when. Never returns a secret."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT node_id, created_at, revoked_at FROM node_credentials ORDER BY node_id"
            )
        return [dict(r) for r in rows]

    async def retire_same_install(self, device_id: str, client_id: str) -> List[str]:
        """Revoke this install's older device rows after a re-pair.

        Re-pairing without reinstalling keeps the app's `client_id` but mints a new device row, and
        the old row stays "connected" forever while nobody holds its secret any more. Matching on
        that id retires exactly those rows and nothing else (a different install has a different id).
        """
        if not client_id:
            return []
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                UPDATE devices SET revoked_at = now()
                 WHERE client_id = $1 AND device_id <> $2 AND revoked_at IS NULL AND kind = 'device'
                RETURNING device_id
                """,
                client_id, device_id,
            )
        return [r["device_id"] for r in rows]

    async def list_devices(self) -> List[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT device_id, kind, platform, model, device_name, os_version, app_version,
                       app_build, client_id, first_seen, last_seen, revoked_at, peer
                  FROM devices
                 WHERE revoked_at IS NULL
                 ORDER BY last_seen DESC
                """
            )
        return [dict(r) for r in rows]

    async def revoke_device(self, device_id: str) -> Optional[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE devices SET revoked_at = now()
                 WHERE device_id = $1 AND revoked_at IS NULL
                RETURNING device_id, kind, last_seen
                """,
                device_id,
            )
        return dict(row) if row else None

    async def touch_legacy_device(self, device_id: str, peer: str = "") -> None:
        """Keep the shared-token row alive without a write on every authenticated request.

        A 0.2.x client sends the same token on every call; an unconditional upsert would put a WAL
        record behind every read. One row per shared token, touched at most once a minute.
        """
        async with self.pool.acquire() as conn:
            status = await conn.execute(
                """
                UPDATE devices SET last_seen = now(), peer = COALESCE($2, peer)
                 WHERE device_id = $1 AND last_seen < now() - interval '60 seconds'
                """,
                device_id, peer or None,
            )
            if status.endswith(" 0"):
                exists = await conn.fetchval("SELECT 1 FROM devices WHERE device_id = $1", device_id)
                if exists is None:
                    await conn.execute(
                        "INSERT INTO devices (device_id, secret, kind, peer) VALUES ($1, NULL, 'legacy', $2)",
                        device_id, peer or None,
                    )

    async def add_client_event(
        self, device_id: str, kind: str, node_id: str, profile: str,
        app_version: str, app_build: int, payload: Any,
    ) -> None:
        """Store one client-reported event (see app.handle_client_report).

        Deliberately write-only: these rows answer "what did the phone actually experience" and
        are read by SQL, not by the gateway itself. Keeping them in the same database means one
        backup covers them (self-hosted, nothing leaves the owner's server).
        """
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO client_events
                       (device_id, kind, node_id, profile, app_version, app_build, payload)
                VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
                """,
                device_id, kind, node_id or None, profile or None,
                app_version or None, int(app_build or 0) or None,
                json.dumps(payload, ensure_ascii=False),
            )

    async def dismiss_pending(self, seq: int) -> Optional[Dict[str, Any]]:
        """把一条待决从队列里收掉（用户主动丢弃），返回被改的那行。

        为什么需要它：approval 的期限由节点给（`expires_at_ms`），而 chooser 卡（选模型/确认）
        节点根本不发期限 —— 一张几小时前的选模型卡会永远挂在待决里，用户点开也没有意义。
        与其编一个 TTL，不如给用户一个"这张我不要了"的动作，服务端只记录他的决定。
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE messages
                   SET meta = meta || jsonb_build_object(
                         'resolved_choice', 'dismissed',
                         'resolved_count', 0,
                         'result_text', 'Dismissed from the pending queue.')
                 WHERE seq = $1
                   AND kind IN ('approval', 'card')
                   AND coalesce((meta ->> 'deleted')::boolean, false) = false
                   AND nullif(meta ->> 'resolved_choice', '') IS NULL
                   AND nullif(meta ->> 'resolved_value', '') IS NULL
                RETURNING seq, node_id, profile, kind, text, msg_id, attachments, created_at, meta
                """,
                seq,
            )
        if row is None:
            return None
        item = dict(row)
        if isinstance(item.get("meta"), str):
            item["meta"] = json.loads(item["meta"])
        return item

    async def client_events_count(
        self, device_id: str, kind: Optional[str] = None,
        node_id: Optional[str] = None, profile: Optional[str] = None,
        seconds: int = 600,
    ) -> int:
        """How many events this device sent in the last `seconds` (dedupe + daily cap)."""
        conditions = ["device_id = $1", "created_at > now() - ($2 || ' seconds')::interval"]
        args: List[Any] = [device_id, str(int(seconds))]
        for column, value in (("kind", kind), ("node_id", node_id), ("profile", profile)):
            if value is not None:
                args.append(value)
                conditions.append(f"{column} = ${len(args)}")
        async with self.pool.acquire() as conn:
            return int(await conn.fetchval(
                "SELECT count(*) FROM client_events WHERE " + " AND ".join(conditions), *args))

    async def pending_cards(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Every card across every chat that still needs a decision, newest first (R1 queue).

        The queue is only trustworthy if its count and its rows come from the SAME predicate as the
        per-contact badge, so both are written from one definition of "pending": unresolved, not deleted.
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT seq, node_id, profile, kind, text, meta, created_at
                FROM messages
                WHERE kind IN ('approval', 'card')
                  AND coalesce((meta ->> 'deleted')::boolean, false) = false
                  AND nullif(meta ->> 'resolved_choice', '') IS NULL
                  AND nullif(meta ->> 'resolved_value', '') IS NULL
                  -- A card past the deadline Hermes itself published is not pending any more.
                  -- The window is NOT recomputed here: `expires_at_ms` is the node's number.
                  AND (
                        nullif(meta ->> 'expires_at_ms', '') IS NULL
                     OR (meta ->> 'expires_at_ms')::bigint
                        > (extract(epoch FROM clock_timestamp()) * 1000)::bigint
                  )
                ORDER BY seq DESC
                LIMIT $1
                """,
                limit,
            )
        out = []
        for r in rows:
            item = dict(r)
            if isinstance(item.get("meta"), str):
                item["meta"] = json.loads(item["meta"])
            out.append(item)
        return out

    async def supersede_cards(
        self, node_id: str, profile: str, subkind: str, session_key: str, keep_seq: int,
    ) -> List[Dict[str, Any]]:
        """Stamp older unresolved choosers of the same question as superseded; return them.

        A chooser answers exactly one question and Hermes drops it as soon as a newer one is asked
        for the same session, but nothing told the gateway that: a node sends no deadline for
        `card` frames, so an answered-by-typing (or abandoned) model picker stayed in 待决 forever
        (owner, 2026-11-01: two model cards from 20:00 were still listed at 22:45).

        No TTL is invented here. "A newer chooser for the same (node, profile, subkind, session)
        exists" is the end of the older one, which is a fact the gateway can see.
        """
        if not session_key or not subkind:
            return []
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                UPDATE messages
                   SET meta = meta || jsonb_build_object(
                         'resolved_choice', 'superseded',
                         'resolved_count', 0,
                         'result_text', 'Superseded — a newer card asked the same question.')
                 WHERE kind = 'card'
                   AND node_id = $1 AND profile = $2 AND seq < $5
                   AND meta ->> 'subkind' = $3
                   AND meta ->> 'session_key' = $4
                   AND coalesce((meta ->> 'deleted')::boolean, false) = false
                   AND nullif(meta ->> 'resolved_choice', '') IS NULL
                   AND nullif(meta ->> 'resolved_value', '') IS NULL
                RETURNING seq, node_id, profile, text, msg_id, attachments, created_at, meta
                """,
                node_id, profile, subkind, session_key, keep_seq,
            )
        out = []
        for r in rows:
            item = dict(r)
            if isinstance(item.get("meta"), str):
                item["meta"] = json.loads(item["meta"])
            out.append(item)
        return out

    async def expire_overdue_approvals(self) -> List[Dict[str, Any]]:
        """Stamp approvals whose Hermes deadline has passed; return the rows that flipped.

        Read-time only, deliberately: `expires_at_ms` is the node's own number
        (`approvals.timeout`), so no timer lives here and nothing can drift from the node's clock.
        Without the write-through, the queue would hide an expired card while the chat kept
        rendering its live buttons (owner: 待决要超时，以 hermes 为权威).
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                UPDATE messages
                   SET meta = meta || jsonb_build_object(
                         'resolved_choice', 'timeout',
                         'resolved_count', 0,
                         'result_text', 'Approval window closed before anyone answered — Hermes fails closed at approvals.timeout.')
                 WHERE kind = 'approval'
                   AND coalesce((meta ->> 'deleted')::boolean, false) = false
                   AND nullif(meta ->> 'resolved_choice', '') IS NULL
                   AND nullif(meta ->> 'resolved_value', '') IS NULL
                   AND nullif(meta ->> 'expires_at_ms', '') IS NOT NULL
                   AND (meta ->> 'expires_at_ms')::bigint
                       <= (extract(epoch FROM clock_timestamp()) * 1000)::bigint
                RETURNING seq, node_id, profile, text, msg_id, attachments, created_at,
                          meta ->> 'session_key' AS session_key, meta
                """,
            )
        # asyncpg hands JSONB back as a raw string; normalize here like every other read path
        # (pending_cards / meta_by_seqs / approval_by_session). Without this, the caller's
        # `(row["meta"] or {}).get(...)` raised AttributeError on the first overdue row and
        # /api/v1/pending answered 500 for every client — measured 2026-10-26, twice in one sweep.
        out = []
        for r in rows:
            item = dict(r)
            if isinstance(item.get("meta"), str):
                item["meta"] = json.loads(item["meta"])
            out.append(item)
        return out

    async def approval_by_session(self, session_key: str) -> Optional[Dict[str, Any]]:
        """The newest approval card for a session key — the pre-card_id route.

        Kept for clients and nodes that do not carry a card_id yet. It is a fallback only: a
        session can hold two live prompts, and "newest by session" then names whichever of them
        the tap never touched (#116). The identity key is (node, profile, card_id) — see
        `approval_by_card`.
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT seq, node_id, profile, meta, text, attachments, created_at
                FROM messages
                WHERE kind = 'approval' AND meta->>'session_key' = $1
                ORDER BY seq DESC LIMIT 1
                """,
                session_key,
            )
        if row is None:
            return None
        out = dict(row)
        # asyncpg returns JSONB as a raw string; normalize so callers can .get() on it.
        if isinstance(out.get("meta"), str):
            out["meta"] = json.loads(out["meta"])
        return out

    async def approval_by_card(
        self, card_id: str, *, node_id: str = "", profile: str = "",
    ) -> Optional[Dict[str, Any]]:
        """The approval row for one card id — the (node, profile, card_id) identity route.

        `card_id` is globally unique (the plugin mints it as a uuid), so it alone locates the row;
        node/profile are accepted as extra filters when the caller knows them, and a card_id that
        names another node's row then correctly finds nothing.
        """
        if not card_id:
            return None
        sql = """
                SELECT seq, node_id, profile, meta, text, attachments, created_at
                FROM messages
                WHERE kind = 'approval' AND meta->>'card_id' = $1
                """
        args: List[Any] = [card_id]
        if node_id:
            args.append(node_id)
            sql += f" AND node_id = ${len(args)}"
        if profile:
            args.append(profile)
            sql += f" AND profile = ${len(args)}"
        sql += " ORDER BY seq DESC LIMIT 1"
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(sql, *args)
        if row is None:
            return None
        out = dict(row)
        if isinstance(out.get("meta"), str):
            out["meta"] = json.loads(out["meta"])
        return out

    async def message_row_by_seq(self, seq: int) -> Optional[Dict[str, Any]]:
        """One stored row by its global seq — the whole row, not a meta guess.

        `_apply_approval_resolution` re-broadcasts the resolved row; reading it back BY SEQ is
        what keeps that broadcast about THIS card. Reading it back by session key returned a
        sibling card's body and meta for a two-card session, so the tap's own row broadcast a
        different card's state and other devices never healed theirs (#114/#116).
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT seq, node_id, profile, kind, meta, text, msg_id, attachments, created_at
                FROM messages WHERE seq = $1
                """,
                seq,
            )
        if row is None:
            return None
        out = dict(row)
        for key in ("meta", "attachments"):
            if isinstance(out.get(key), str):
                try:
                    out[key] = json.loads(out[key])
                except Exception:
                    out[key] = None
        return out

    async def approval_remember_tap(
        self, seq: int, tapped_choice: str, result_text: str = "",
    ) -> None:
        """Record WHICH button was pressed on a card the node could not confirm.

        `resolved=0` means Hermes had no pending prompt for this card any more: the card is NOT
        approved (#116: stamping the choice here made a dead window read as an approval). The tap
        is still worth keeping — the audit says the user answered, the row stays pending, and the
        node's own deadline turns it into a timeout exactly like an unanswered card.
        """
        patch: Dict[str, Any] = {"tapped_choice": tapped_choice}
        if result_text:
            patch["result_text"] = result_text[:1000]
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE messages
                   SET meta = coalesce(meta, '{}'::jsonb) || $2::jsonb
                 WHERE seq = $1 AND kind = 'approval'
                   AND nullif(meta ->> 'resolved_choice', '') IS NULL
                """,
                seq,
                json.dumps(patch),
            )

    async def approval_mark_resolved(
        self, seq: int, choice: str, resolved: int, result_text: str = "",
    ) -> None:
        """Stamp the tap's outcome onto the row so every device stops offering it.

        `resolved_count` and `result_text` belong in the row too: the resolution now survives a
        re-entry (P0-8), so a card that remembered *which button* was pressed but not what the
        command did looked answered-but-empty (report F7).
        """
        patch: Dict[str, Any] = {"resolved_choice": choice, "resolved_count": resolved}
        if result_text:
            patch["result_text"] = result_text
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE messages
                SET meta = meta || $2::jsonb
                WHERE seq = $1 AND kind = 'approval'
                """,
                seq,
                json.dumps(patch),
            )

    async def mark_message_deleted(self, node_id: str, profile: str, msg_id: str) -> Optional[Dict[str, Any]]:
        """Soft-delete one message: `meta.deleted = true` (report §13-① C).

        Not a withdraw: the text and attachments stay in the row (and in the audit trail), the
        client renders a 「已删除」 placeholder. Soft on purpose — a hard DELETE cannot be broadcast
        as a row, and every device already knows how to heal a row in place.
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE messages
                SET meta = coalesce(meta, '{}'::jsonb) || '{"deleted": true}'::jsonb
                WHERE node_id = $1 AND profile = $2 AND msg_id = $3 AND direction = 'app'
                RETURNING seq, msg_id, meta
                """,
                node_id, profile, msg_id,
            )
        if row is None:
            return None
        out = dict(row)
        if isinstance(out.get("meta"), str):
            out["meta"] = json.loads(out["meta"])
        return out

    async def card_by_id(self, card_id: str) -> Optional[Dict[str, Any]]:
        """The stored interactive card for `card_id` (model / slash-confirm / choice)."""
        if not card_id:
            return None
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT seq, node_id, profile, meta, text, msg_id, attachments, created_at
                FROM messages
                WHERE kind = 'card' AND meta->>'card_id' = $1
                ORDER BY seq DESC LIMIT 1
                """,
                card_id,
            )
        if row is None:
            return None
        out = dict(row)
        if isinstance(out.get("meta"), str):
            out["meta"] = json.loads(out["meta"])
        return out

    async def card_mark_resolved(
        self, seq: int, value: str, ok: bool, result_text: str
    ) -> None:
        """Stamp the tap's outcome onto the card so every device stops offering it."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE messages
                SET meta = meta || $2::jsonb
                WHERE seq = $1 AND kind = 'card'
                """,
                seq,
                json.dumps({
                    "resolved_value": value,
                    "resolve_ok": bool(ok),
                    "result_text": (result_text or "")[:1000],
                }),
            )

    async def media_by_hash(self, sha256: str) -> Optional[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT media_id, bytes FROM media_hashes WHERE sha256 = $1", sha256
            )
        return dict(row) if row else None

    async def hashes_by_media_ids(self, media_ids: List[str]) -> Dict[str, str]:
        """media_id -> sha256, for stamping attachments onto the deliver frame."""
        if not media_ids:
            return {}
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT media_id, sha256 FROM media_hashes WHERE media_id = ANY($1::text[])",
                media_ids,
            )
        return {r["media_id"]: r["sha256"] for r in rows}

    async def media_record_hash(self, sha256: str, media_id: str, nbytes: int) -> None:
        """First upload of this content. ON CONFLICT: a racing upload of the same bytes keeps
        its own file but does not take over the canonical id."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO media_hashes (sha256, media_id, bytes) VALUES ($1, $2, $3)"
                " ON CONFLICT (sha256) DO NOTHING",
                sha256, media_id, nbytes,
            )

    async def media_forget_hash(self, sha256: str) -> None:
        """Drop a hash row whose file is gone.

        A row without a file is worse than no row: dedupe hands its id to every later upload of the
        same bytes, so the link 404s forever and re-uploading cannot repair it (measured: a 67-byte
        PNG whose row existed at 03:32 and whose file no longer did - the media test went 4/7 and the
        only way back was to delete the row by hand).
        """
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM media_hashes WHERE sha256 = $1", sha256)

    async def attachments_batch(
        self, node: str, profile: str, before_seq: Optional[int] = None, limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """会话详情页的附件分页源：一批带附件的消息行，seq 倒序。

        分桶判据在网关（`Gateway._attach_bucket`），不在 SQL 里 —— 同一份判据只能有一份，
        否则扩展名规则一改就是"服务端算的和客户端筛的不是一回事"。
        """
        async with self.pool.acquire() as conn:
            if before_seq is None:
                rows = await conn.fetch(
                    "SELECT seq, created_at, attachments FROM messages"
                    " WHERE node_id = $1 AND profile = $2 AND attachments IS NOT NULL"
                    " ORDER BY seq DESC LIMIT $3",
                    node, profile, limit,
                )
            else:
                rows = await conn.fetch(
                    "SELECT seq, created_at, attachments FROM messages"
                    " WHERE node_id = $1 AND profile = $2 AND attachments IS NOT NULL"
                    " AND seq <= $3 ORDER BY seq DESC LIMIT $4",
                    node, profile, before_seq, limit,
                )
        return [dict(r) for r in rows]

    async def contacts(self) -> List[Dict[str, Any]]:
        """(node, profile) rows with a preview of the newest message — the app's chat list."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                WITH last AS (
                    SELECT DISTINCT ON (node_id, profile)
                           node_id, profile, seq, direction, text, created_at, meta
                    FROM messages ORDER BY node_id, profile, seq DESC
                )
                SELECT p.node_id, p.profile, p.title,
                       coalesce(n.last_seen, p.last_active) AS last_active,
                       l.seq AS last_seq, l.direction AS last_direction,
                       -- Whitespace is collapsed here as well as in the app: a preview with a
                       -- newline in it renders as two lines in the chat list while the same
                       -- message sent through another path renders as one.
                       left(regexp_replace(coalesce(l.text, ''), '[[:space:]]+', ' ', 'g'), 120) AS preview,
                       -- A soft-deleted newest message must not keep showing its old text in the
                       -- chat list while the bubble inside says 已删除 (the same row, two answers).
                       coalesce((l.meta ->> 'deleted')::boolean, false) AS last_deleted,
                       l.created_at AS last_message_at,
                       coalesce(r.read_seq, 0) AS read_seq,
                       -- Stale claims read as pending (same lease as start_handoff): a dead
                       -- owner's banner must become actionable again on every device.
                       CASE WHEN h.state = 'running'
                                 AND h.updated_at < now() - make_interval(mins => $1)
                            THEN 'pending' ELSE h.state END AS handoff_state,
                       -- R1: how many cards in this chat still need a decision. Two kinds resolve
                       -- with different keys (approvals record `resolved_choice`, chooser/model cards
                       -- record `resolved_value`), and a soft-deleted card is not pending either.
                       (
                           SELECT count(*) FROM messages m
                           WHERE m.node_id = p.node_id AND m.profile = p.profile
                             AND m.kind IN ('approval', 'card')
                             AND coalesce((m.meta ->> 'deleted')::boolean, false) = false
                             AND nullif(m.meta ->> 'resolved_choice', '') IS NULL
                             AND nullif(m.meta ->> 'resolved_value', '') IS NULL
                             -- Same expiry rule as pending_cards(): one definition of "pending",
                             -- so the badge can never outlive the queue row it stands for.
                             AND (
                                   nullif(m.meta ->> 'expires_at_ms', '') IS NULL
                                OR (m.meta ->> 'expires_at_ms')::bigint
                                   > (extract(epoch FROM clock_timestamp()) * 1000)::bigint
                             )
                       ) AS pending_approvals
                FROM profiles p
                LEFT JOIN nodes n ON n.node_id = p.node_id
                LEFT JOIN last l ON l.node_id = p.node_id AND l.profile = p.profile
                LEFT JOIN read_state r ON r.node_id = p.node_id AND r.profile = p.profile
                LEFT JOIN handoff_state h ON h.node_id = p.node_id AND h.profile = p.profile
                ORDER BY coalesce(l.seq, 0) DESC, p.node_id, p.profile
                """,
                HANDOFF_CLAIM_LEASE_MINUTES,
            )
        return [dict(r) for r in rows]

    # ----------------------------------------------------------------- audit

    async def add_audit(
        self, node_id: str, tool_name: str, *, profile: Optional[str] = None,
        msg_id: Optional[str] = None, args: Optional[Dict[str, Any]] = None,
        result_summary: Optional[str] = None, secrets: Optional[Sequence[str]] = None,
    ) -> int:
        """Store name + args + SUMMARY only. Full tool output is never persisted (§2).

        Args are REDACTED here, at the single write chokepoint, so no producer can leak a
        credential into the table (measured 2026-10-28: one row held the live app token, 441 held
        ``Bearer …``; every paired device can read this table through /api/v1/audit).
        """
        from .redact import redact

        if result_summary and len(result_summary) > 500:
            result_summary = result_summary[:497] + "…"
        safe_args = redact(dict(args or {}), secrets=tuple(s for s in (secrets or ()) if s))
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                """
                INSERT INTO audit (node_id, profile, msg_id, tool_name, args, result_summary)
                VALUES ($1, $2, $3, $4, $5::jsonb, $6) RETURNING seq
                """,
                node_id, profile, msg_id, tool_name,
                json.dumps(safe_args), result_summary,
            )

    async def audit_history(
        self, since_seq: int = 0, limit: int = 100, profile: Optional[str] = None,
        node: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT seq, node_id, profile, msg_id, tool_name, args, result_summary, created_at
                FROM audit
                WHERE seq > $1
                  AND ($3::text IS NULL OR profile = $3)
                  AND ($4::text IS NULL OR node_id = $4)
                ORDER BY seq LIMIT $2
                """,
                since_seq, limit, profile, node,
            )
        out = []
        for r in rows:
            row = dict(r)
            try:
                row["args"] = json.loads(row["args"]) if row["args"] else {}
            except Exception:
                pass
            out.append(row)
        return out

    # -------------------------------------------------------------- manifest

    async def upsert_manifest(self, node_id: str, apps: List[Dict[str, Any]]) -> int:
        async with self.pool.acquire() as conn:
            for app in apps:
                slug = str(app.get("slug") or "").strip()
                if not slug:
                    continue
                await conn.execute(
                    """
                    INSERT INTO manifest (node_id, slug, title, url, raw)
                    VALUES ($1, $2, $3, $4, $5::jsonb)
                    ON CONFLICT (node_id, slug) DO UPDATE
                       SET title = EXCLUDED.title, url = EXCLUDED.url,
                           raw = EXCLUDED.raw, updated_at = now()
                    """,
                    node_id, slug, app.get("title"), app.get("url"), json.dumps(app),
                )
        return len(apps)

    async def remove_manifest(self, node_id: str, slug: str) -> bool:
        async with self.pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM manifest WHERE node_id = $1 AND slug = $2", node_id, slug
            )
        return result.endswith(" 1")

    async def list_manifest(self, node_id: Optional[str] = None) -> List[Dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT node_id, slug, title, url, raw, updated_at FROM manifest
                WHERE ($1::text IS NULL OR node_id = $1) ORDER BY node_id, slug
                """,
                node_id,
            )
        out = []
        for r in rows:
            row = dict(r)
            # asyncpg hands jsonb back as text; the app expects an object (it reads raw.icon).
            raw = row.get("raw")
            if isinstance(raw, str):
                try:
                    row["raw"] = json.loads(raw)
                except (TypeError, ValueError):
                    row["raw"] = {}
            out.append(row)
        return out

    # ------------------------------------------------------------- decisions

    @staticmethod
    def _decision_row(row: Any) -> Dict[str, Any]:
        """Normalise one decisions row at the store boundary.

        asyncpg hands JSONB back as a string (same trap as meta/attachments): a caller that
        forgets to decode it ships ``"[\"a\",\"b\"]"`` to the client, whose array parse then
        returns null and the panel renders no options at all.
        """
        item = dict(row)
        options = item.get("options")
        if isinstance(options, str):
            try:
                item["options"] = json.loads(options)
            except (TypeError, ValueError):
                item["options"] = []
        elif options is None:
            item["options"] = []
        return item

    async def create_decision(
        self, *, profile: str = "", title: str, background: str = "",
        options: Optional[List[Any]] = None, recommendation: str = "",
        session_id: str = "", message_seq: Optional[int] = None,
        due_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Store one decision; the id is allocated here (``D-<n>``), never by the caller."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO decisions
                    (id, profile, title, background, options, recommendation,
                     session_id, message_seq, due_at)
                VALUES ('D-' || nextval('decisions_id_seq'), $1, $2, $3, $4::jsonb,
                        $5, $6, $7::bigint, $8::timestamptz)
                RETURNING *
                """,
                profile, title, background, json.dumps(options or []),
                recommendation, session_id, message_seq, due_at,
            )
        return self._decision_row(row)

    async def list_decisions(
        self, profile: Optional[str] = None, status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Decisions newest-first; ``profile``/``status`` are optional filters."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT * FROM decisions
                WHERE ($1::text IS NULL OR profile = $1)
                  AND ($2::text IS NULL OR status = $2)
                ORDER BY created_at DESC
                """,
                profile or None, status or None,
            )
        return [self._decision_row(r) for r in rows]

    async def decide_decision(
        self, decision_id: str, option: str, note: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Record the choice. Returns None when the id does not exist (the API maps that to 404)."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE decisions
                SET status = 'decided', decided_option = $2, decided_note = $3,
                    decided_at = now(), updated_at = now()
                WHERE id = $1
                RETURNING *
                """,
                decision_id, option, note,
            )
        return self._decision_row(row) if row is not None else None

    async def decision_by_message_seq(self, seq: int) -> Optional[Dict[str, Any]]:
        """The decision a card message stands for, or None.

        The link is ``decisions.message_seq`` = the card's message seq: one card, at most one
        decision. Used for idempotency — a node that re-sends its card on reconnect must not file
        a second decision for the same event (same rule the approval/card rows already follow).
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT * FROM decisions
                WHERE message_seq = $1
                ORDER BY created_at DESC LIMIT 1
                """,
                seq,
            )
        return self._decision_row(row) if row is not None else None

    async def decide_decision_by_message_seq(
        self, seq: int, option: str, note: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Flip the pending decision that a resolved card stands for (G-367 ③).

        The card and its decision share one event, so answering the card in the chat must also
        resolve the tracked decision — without this the owner's answer moved the card out of 待决
        while the decision row stayed pending forever. Returns None when nothing matched (an old
        node's card with no decision, or a card answered twice).
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE decisions
                SET status = 'decided', decided_option = $2, decided_note = $3,
                    decided_at = now(), updated_at = now()
                WHERE message_seq = $1 AND status = 'pending'
                RETURNING *
                """,
                seq, option, note,
            )
        return self._decision_row(row) if row is not None else None

    async def defer_decision(
        self, decision_id: str, until: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """Push the decision out. A missing ``until`` keeps whatever due_at was already set."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE decisions
                SET status = 'deferred', due_at = COALESCE($2::timestamptz, due_at),
                    updated_at = now()
                WHERE id = $1
                RETURNING *
                """,
                decision_id, until,
            )
        return self._decision_row(row) if row is not None else None

    async def pending_card_message_seqs(self, seqs: List[int]) -> set:
        """Which of these message seqs still name a *pending* card in ``messages`` (M-438).

        The panel merges server decisions with the live cards the device already knows about, so a
        pending decision that a card stands for would be listed twice. The decisions endpoint drops
        those while the card is pending; once the card is answered it is ``decided`` (see
        ``decide_decision_by_message_seq``) and the seq is no longer in this set, so the row
        reappears as the single historical record. Same "pending" rule as
        ``contacts()``/``pending_cards()``.
        """
        ids = [int(s) for s in (seqs or []) if s is not None]
        if not ids:
            return set()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT DISTINCT seq FROM messages
                WHERE seq = ANY($1::bigint[])
                  AND kind IN ('approval', 'card')
                  AND coalesce((meta ->> 'deleted')::boolean, false) = false
                  AND nullif(meta ->> 'resolved_choice', '') IS NULL
                  AND nullif(meta ->> 'resolved_value', '') IS NULL
                """,
                ids,
            )
        return {int(r["seq"]) for r in rows if r["seq"] is not None}

    # ---------------------------------------------------------------- shares

    async def add_share(
        self, node_id: str, profile: str, seq_from: int, seq_to: int, ttl_hours: int = 48,
        seqs: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        """Snapshot the selected messages into a share row (48h TTL, no token, §2).

        The payload is a copy on purpose: the share must not change if the conversation
        continues, and deleting the source rows must not silently empty a shared link.
        """
        async with self.pool.acquire() as conn:
            if seqs:
                # Exactly the messages the user ticked, in conversation order. Telegram forwards a
                # selection, not a span, so a gap must not drag in messages between the ticks.
                rows = await conn.fetch(
                    """
                    SELECT seq, direction, msg_id, reply_to, text, media, attachments, meta, created_at
                    FROM messages
                    WHERE node_id = $1 AND profile = $2 AND seq = ANY($3::bigint[])
                    ORDER BY seq
                    """,
                    node_id, profile, seqs,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT seq, direction, msg_id, reply_to, text, media, attachments, meta, created_at
                    FROM messages
                    WHERE node_id = $1 AND profile = $2 AND seq BETWEEN $3 AND $4
                    ORDER BY seq
                    """,
                    node_id, profile, seq_from, seq_to,
                )
            # Normalise JSONB columns (asyncpg hands them back as strings) before snapshotting,
            # exactly like history() does — the share page must render real arrays/objects, and a
            # string here would arrive at the page as a string the renderer cannot iterate.
            payload_rows = []
            for r in rows:
                item = dict(r)
                for field in ("attachments", "meta"):
                    value = item.get(field)
                    if isinstance(value, str):
                        try:
                            item[field] = json.loads(value)
                        except (TypeError, ValueError):
                            item[field] = None
                payload_rows.append(item)
            payload = json.dumps(payload_rows, default=wire_default)
            share_id = await conn.fetchval(
                """
                INSERT INTO shares (share_id, node_id, profile, seq_from, seq_to, payload, expires_at)
                VALUES ($1, $2, $3, $4, $5, $6::jsonb, now() + make_interval(hours => $7))
                RETURNING share_id
                """,
                secrets.token_urlsafe(16), node_id, profile, seq_from, seq_to, payload, ttl_hours,
            )
            expires = await conn.fetchval(
                "SELECT expires_at FROM shares WHERE share_id = $1", share_id
            )
        return {"share_id": share_id, "expires_at": expires, "count": len(rows)}

    async def get_share(self, share_id: str) -> Optional[Dict[str, Any]]:
        """Live share or None. Expired rows are deleted on read (lazy GC, no scheduler)."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT share_id, profile, payload, expires_at, created_at,
                       (expires_at <= now()) AS expired
                FROM shares WHERE share_id = $1
                """,
                share_id,
            )
            if row is None:
                return None
            if row["expired"]:
                await conn.execute("DELETE FROM shares WHERE share_id = $1", share_id)
                return None
        out = dict(row)
        out["payload"] = json.loads(out["payload"]) if out["payload"] else []
        return out

    async def purge_expired_shares(self) -> int:
        async with self.pool.acquire() as conn:
            result = await conn.execute("DELETE FROM shares WHERE expires_at <= now()")
        return int(result.split()[-1]) if result else 0

    async def purge_conversation(
        self, node_id: str, profile: str, drop_contact: bool = False,
    ) -> Dict[str, int]:
        """Delete one conversation's rows — the App's 删除会话 (report P1-4).

        Same effect as the `gw/tools/purge_conversation.sh` maintenance script, reachable over the
        API the App already authenticates with. Audit rows belong to the same conversation and go
        with it; the media files stay, because a stored media id may be shared elsewhere.
        """
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                msgs = await conn.execute(
                    "DELETE FROM messages WHERE node_id = $1 AND profile = $2", node_id, profile,
                )
                audit = await conn.execute(
                    "DELETE FROM audit WHERE node_id = $1 AND profile = $2", node_id, profile,
                )
                dropped = "DELETE 0"
                if drop_contact:
                    dropped = await conn.execute(
                        "DELETE FROM profiles WHERE node_id = $1 AND profile = $2", node_id, profile,
                    )
        def _count(tag: str) -> int:
            try:
                return int(tag.split()[-1])
            except (IndexError, ValueError):
                return 0
        return {
            "messages": _count(msgs), "audit": _count(audit), "contacts": _count(dropped),
        }

    async def max_seq(self, node_id: str, profile: str) -> int:
        """Highest message seq in one (node, profile) conversation — the number a polling client
        compares against. Scoped by node for the same reason history() is: profile names are
        not unique across the swarm."""
        async with self.pool.acquire() as conn:
            return int(await conn.fetchval(
                "SELECT coalesce(max(seq), 0) FROM messages WHERE node_id = $1 AND profile = $2",
                node_id, profile,
            ) or 0)

    async def stats(self) -> Dict[str, Any]:
        async with self.pool.acquire() as conn:
            return {
                "nodes": await conn.fetchval("SELECT count(*) FROM nodes"),
                "profiles": await conn.fetchval("SELECT count(*) FROM profiles"),
                "messages": await conn.fetchval("SELECT count(*) FROM messages"),
                "audit": await conn.fetchval("SELECT count(*) FROM audit"),
                "manifest": await conn.fetchval("SELECT count(*) FROM manifest"),
                "max_seq": await conn.fetchval("SELECT coalesce(max(seq), 0) FROM messages"),
            }
