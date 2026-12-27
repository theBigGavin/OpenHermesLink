package cd.hermes.hermeslink.data

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * A message that the server (or app, post-ack) has confirmed. The PK is the gateway's
 * monotonic seq cursor (`(node, profile)` is the chat, `seq` orders messages within it) —
 * receiving the same `seq` twice is a no-op, so the table is naturally idempotent against
 * a reconnect that replays since_seq.
 */
@Entity(
    tableName = "messages",
    primaryKeys = ["node", "profile", "seq"],
    indices = [Index(value = ["profile", "seq"], name = "ix_profile_seq")],
)
data class MessageEntity(
    @ColumnInfo val node: String,
    @ColumnInfo val profile: String,
    @ColumnInfo val seq: Long,
    /** "app" = sent by this device, "node" = came from the agent. */
    @ColumnInfo val direction: String,
    @ColumnInfo val text: String,
    @ColumnInfo val replyTo: String?,
    /** message / stream / etc — the gateway tag, kept verbatim. */
    @ColumnInfo val kind: String,
    @ColumnInfo val mediaUrl: String?,
    @ColumnInfo val createdAtMs: Long,
    /**
     * Message v2 attachments as the server sent them (`[{media_id,uri,sha256}]`). Persisted so a
     * chat re-opened with no network still shows its pictures; rendering straight from a live
     * WebSocket frame used to mean the image was gone the moment the process was.
     */
    @ColumnInfo val attachmentsJson: String? = null,
    /** Approval-card meta (actions / session_key / resolved_choice). Mutable: a tap rewrites it. */
    @ColumnInfo val metaJson: String? = null,
    /**
     * When the sender pressed send (epoch ms, from the wire `client_at`). Display ordering uses
     * this for the App's own messages: with the delayed-send model `seq` is assigned when the
     * window expires, so seq order is not tap order (report §9-2). Null for older rows and for
     * agent messages (which order by server time).
     */
    @ColumnInfo val clientAtMs: Long? = null,
    /**
     * The gateway's msg_id for this row. Persisted because a reply anchor IS a msg_id: with the
     * cached copy dropping it, every quote of a message that came back from the cache resolved to
     * nothing and rendered 「原文未加载」 (owner: "出现的也太高频了").
     */
    @ColumnInfo val msgId: String? = null,
    /**
     * v0.4 UI-1.3 receipts, persisted. They used to live only in the in-memory frame patch, so a
     * cold start re-rendered every own row as ⏱ even though the server had stamped it —
     * "the read tick survives a restart" was false (measured 2026-10-27 on device_receipts).
     */
    @ColumnInfo val deliveredAt: String? = null,
    @ColumnInfo val agentReadAt: String? = null,
)

/**
 * A message that has not yet been confirmed by the server — the 60s local buffer (#14),
 * an in-flight POST, or a queued offline / failed message. The PK is the client UUID
 * that doubles as the gateway's idempotency key on retry.
 *
 * Lifecycle: `LOCAL_PENDING → (window expires) → SENDING → SENT | QUEUED_OFFLINE | FAILED_RETRYABLE`
 * `→ (backoff elapses) → SENDING`, plus `FAILED` for permanent 4xx errors and
 * `LOCAL_WITHDRAWN` for messages the user pulled back during the window.
 *
 * Two invariants the state machine has to hold, both of which were broken before:
 *  1. A row inside its undo window (`LOCAL_PENDING` with a future `withdrawAtMs`) is **never**
 *     dispatched — not by the watcher, not by cold-start recovery.
 *  2. Only one caller at a time may move a row into `SENDING`; the transition is a conditional
 *     UPDATE, not a read-then-write.
 */
@Entity(tableName = "outbox")
data class OutboxEntity(
    @PrimaryKey val clientMsgId: String,
    @ColumnInfo val node: String,
    @ColumnInfo val profile: String,
    @ColumnInfo val text: String,
    @ColumnInfo val mediaUrl: String?,
    @ColumnInfo val replyTo: String?,
    @ColumnInfo val state: String,
    @ColumnInfo val createdAtMs: Long,
    /** When the 60s local-buffer window expires and the real send fires (lock #14). */
    @ColumnInfo val withdrawAtMs: Long?,
    @ColumnInfo val sentSeq: Long?,
    @ColumnInfo val sentDelivered: Boolean?,
    @ColumnInfo val attemptCount: Int,
    @ColumnInfo val lastAttemptAtMs: Long?,
    @ColumnInfo val lastError: String?,
    /**
     * Earliest moment the watcher may retry this row (epoch ms). Written on failure as
     * `now + backoff(attemptCount)`; null means "no backoff recorded" and is treated as due.
     *
     * Separate from [withdrawAtMs] on purpose: that column is the *user's* undo deadline and
     * must not be overloaded as a scheduler clock. Conflating them is what made a retry fire
     * on every 1s tick, and would otherwise let a retry backoff silently shorten a window.
     */
    @ColumnInfo val nextAttemptAtMs: Long? = null,
    /**
     * Set once the withdrawn row's text has been handed back to the composer via 重新编辑.
     * The placeholder stays (it marks where the message was) but its action link is consumed —
     * leaving it tappable would let the same text be restored over and over, each time
     * silently replacing whatever the user has since typed into the composer.
     */
    @ColumnInfo val reeditConsumed: Boolean = false,
    /**
     * JSON array of [StagedAttachment] — the message's attachments in the order the user
     * staged them (order is part of the content). Null/empty for text-only messages.
     */
    @ColumnInfo val attachmentsJson: String? = null,
)

/**
 * One staged attachment, as stored JSON-encoded on outbox/draft rows (message v2).
 *
 * Lifecycle: picked (content://) → COPIED into the app cache at stage time (a content URI's
 * read permission does not reliably survive process death; the cache file does) → dispatched
 * (uploaded or dedup-referenced, gains mediaId/uri) → the cache file is deleted at the
 * terminal state. `sha256` is computed at stage time and serves both the 秒传 check and the
 * upload integrity proof — the gateway recomputes and rejects a mismatch.
 */
data class StagedAttachment(
    /** Cache-file path while staged; null once it only exists server-side. */
    val path: String?,
    val sha256: String,
    val name: String,
    val bytes: Long,
    val mime: String,
    /** Server id once uploaded/verified; null while still local. */
    val mediaId: String? = null,
)

/**
 * One draft per (node, profile) chat; cleared as soon as the message is sent.
 *
 * The pair is the key, not the profile name alone: every swarm node publishes a `default`,
 * and a draft keyed by name only followed the user into the OTHER node's same-named chat
 * (crosstalk PR-3). Migrated by HermesDatabase.MIGRATION_7_8 (table rebuild — SQLite cannot
 * alter a primary key in place).
 */
@Entity(tableName = "drafts", primaryKeys = ["node", "profile"])
data class DraftEntity(
    @ColumnInfo val node: String,
    @ColumnInfo val profile: String,
    @ColumnInfo val text: String,
    /** JSON array of [StagedAttachment]; staged pictures survive an app restart with the draft. */
    @ColumnInfo val attachmentsJson: String? = null,
    @ColumnInfo val updatedAtMs: Long,
)

object OutboxState {
    /** Local buffer (#14): in-app only, on the screen, not yet POSTed. Withdrawable + editable. */
    const val LOCAL_PENDING = "local_pending"
    /** User withdrew in the 60s window — never sent; bubble stays as "已撤回" for context. */
    const val LOCAL_WITHDRAWN = "local_withdrawn"
    /** POST in flight; do not retry until it returns. */
    const val SENDING = "sending"
    /** Gateway accepted (seq assigned) but the node was offline. Will be drained on reconnect. */
    const val QUEUED_OFFLINE = "queued_offline"
    /** delivered=true; terminal success. */
    const val SENT = "sent"
    /** Transient failure; the watcher retries with backoff. */
    const val FAILED_RETRYABLE = "failed_retryable"
    /** Permanent failure; user must tap retry. */
    const val FAILED = "failed"

    val RETRYABLE_STATES = listOf(LOCAL_PENDING, FAILED_RETRYABLE, QUEUED_OFFLINE)
}

/**
 * 15 分钟一桶的长期指标 —— 维护页仪表盘的数据源（owner: "把维护页做成 APP 的仪表盘"）。
 *
 * 只在本机、只留 14 天：这些是"我自己用得怎么样"的读数，不是要同步给别人的数据。
 * 主键是**桶起点**而不是采集时刻：同一桶内多次采样只更新同一行，图表的时间轴才不会被
 * 采样频率撑变形（采样次数变化不该改变图形）。
 *
 * 每个字段都允许 null：读不到就是读不到（例如后台两次采样之间没有一次 ping，pingP50Ms 为
 * null，热力图据此画"无数据"格，而不是画成"很快"）。
 */
@Entity(tableName = "metrics")
data class MetricEntity(
    /** 桶起点，按 [Metrics.BUCKET_MS] 向下对齐的 epoch ms。 */
    @PrimaryKey val bucketMs: Long,
    @ColumnInfo val batteryPct: Int?,
    @ColumnInfo val charging: Boolean,
    /** 该桶内链路往返的 p50（ms）；null = 这个窗口一次都没连上。 */
    @ColumnInfo val pingP50Ms: Int?,
    /** 该桶内重新建链的次数。 */
    @ColumnInfo val reconnects: Int,
    /** 该桶内发件箱积压的峰值条数。 */
    @ColumnInfo val outboxPeak: Int,
    /** 采样时仍在跑的小程序 WebView 数（收起后应当回落到 0）。 */
    @ColumnInfo val webviewsRunning: Int,
    /** 最近一次打开会话的首屏耗时；null = 这个窗口没开过会话。 */
    @ColumnInfo val firstRowsMs: Int?,
    /** 进程 RSS（MB），内存压力先于掉帧出现。 */
    @ColumnInfo val rssMb: Int,
)
