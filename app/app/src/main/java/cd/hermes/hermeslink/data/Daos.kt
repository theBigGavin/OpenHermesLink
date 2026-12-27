package cd.hermes.hermeslink.data

import androidx.paging.PagingSource
import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Update
import kotlinx.coroutines.flow.Flow

@Dao
interface MessageDao {
    @Query("SELECT * FROM messages WHERE profile = :profile AND seq > :sinceSeq ORDER BY seq ASC")
    fun observeSince(profile: String, sinceSeq: Long): Flow<List<MessageEntity>>

    @Query("SELECT * FROM messages WHERE profile = :profile ORDER BY seq ASC")
    fun observeAll(profile: String): Flow<List<MessageEntity>>

    /**
     * The paged timeline: newest first, so the first page is what a chat shows on open.
     *
     * `seq` is unique per row and monotonic per profile, which makes it a stable paging key — no
     * duplicate or skipped rows when new messages land while the user is scrolling (the bug class
     * that hand-rolled offset slicing always has).
     */
    @Query("SELECT * FROM messages WHERE profile = :profile ORDER BY seq DESC")
    fun pagingByProfile(profile: String): PagingSource<Int, MessageEntity>

    @Query("SELECT * FROM messages WHERE profile = :profile ORDER BY seq ASC")
    suspend fun listByProfile(profile: String): List<MessageEntity>

    /**
     * The same page, but for ONE (node, profile) conversation.
     *
     * Profile names are not unique across nodes (every swarm node has a `default`), so a
     * name-only read merged several nodes' chats into one list (crosstalk PR-1/PR-3).
     */
    /**
     * Stamp a receipt onto one cached row. COALESCE keeps an existing stamp: a late frame with a
     * null column (delivered arriving after read) must not roll ✓✓ back to ✓.
     */
    /**
     * Existing receipt stamps for a page of rows, fetched in ONE query.
     *
     * A live `message` frame carries no receipt columns, and the cache write replaces the row
     * wholesale — so a frame arriving after the stamp (the send echo, a replay) wiped ✓✓ back to
     * ⏱. Read the old stamps before writing and carry them over.
     */
    @Query(
        "SELECT seq, deliveredAt, agentReadAt FROM messages " +
            "WHERE node = :node AND profile = :profile AND seq IN (:seqs)"
    )
    suspend fun receiptsFor(node: String, profile: String, seqs: List<Long>): List<ReceiptRow>

    @Query(
        "UPDATE messages SET deliveredAt = COALESCE(:deliveredAt, deliveredAt), " +
            "agentReadAt = COALESCE(:agentReadAt, agentReadAt) " +
            "WHERE node = :node AND profile = :profile AND seq = :seq"
    )
    suspend fun stampReceipt(
        node: String,
        profile: String,
        seq: Long,
        deliveredAt: String?,
        agentReadAt: String?,
    ): Int

    /**
     * Heal ONE interactive card's meta in the cache without loading the row into memory.
     *
     * The `approval.resolved` broadcast names the row by (node, profile, seq); when the row is
     * not in any in-memory list, merging is impossible and skipping the write used to leave the
     * cached card offering buttons after another device had answered it (#114 — one device's tap
     * healed nobody else's cache). json_patch merges the server's keys into the stored meta;
     * the row keeps its body, timestamp and identity.
     */
    @Query(
        "UPDATE messages SET metaJson = json_patch(coalesce(metaJson, '{}'), :patch) " +
            "WHERE node = :node AND profile = :profile AND seq = :seq"
    )
    suspend fun stampCardMeta(
        node: String,
        profile: String,
        seq: Long,
        patch: String,
    ): Int

    @Query("SELECT * FROM messages WHERE node = :node AND profile = :profile ORDER BY seq ASC")
    suspend fun listByConversation(node: String, profile: String): List<MessageEntity>

    /**
     * Every approval / choice card the device holds, newest first.
     *
     * The queue page's local fallback (A-279b): the rows already arrived over the socket (or a
     * replay) and are on disk, so a stalled `/api/v1/pending` must not blank the page. The
     * resolved/expired filter is applied in Kotlin with the same predicate the server uses
     * ([cachedCardIsPending]); SQL cannot see "now" or the one-way resolution rule.
     */
    @Query("SELECT * FROM messages WHERE kind IN ('approval', 'card') ORDER BY seq DESC")
    suspend fun interactiveCards(): List<MessageEntity>

    /** 只数行数，不把整段消息读进内存 —— 性能测试的"规模"统计用它。 */
    @Query("SELECT COUNT(*) FROM messages WHERE node = :node AND profile = :profile")
    suspend fun countByConversation(node: String, profile: String): Int

    /** 首屏那 200 条：`store_ms` 量的是"打开会话读一屏"，不是整段历史。 */
    @Query("SELECT * FROM messages WHERE node = :node AND profile = :profile ORDER BY seq DESC LIMIT :limit")
    suspend fun recentByConversation(node: String, profile: String, limit: Int): List<MessageEntity>

    /**
     * Newest row per chat. Used to rebuild the contact list from the cache: without it an
     * offline cold start shows an empty list, so a chat whose messages are all on disk is still
     * unreachable — you cannot tap a row that is not there.
     */
    @Query(
        """
        SELECT * FROM messages m
        WHERE m.seq = (SELECT MAX(x.seq) FROM messages x
                       WHERE x.node = m.node AND x.profile = m.profile)
        ORDER BY m.seq DESC
        """
    )
    suspend fun lastRowPerChat(): List<MessageEntity>

    @Query("SELECT COALESCE(MAX(seq), 0) FROM messages WHERE profile = :profile")
    suspend fun maxSeq(profile: String): Long

    /**
     * Highest seq held for ONE (node, profile) chat — the reconnect cursor of that single
     * conversation (crosstalk PR-3: one global cursor made node B's rows read as "new" to a
     * client that was watching node A, and vice versa).
     */
    @Query("SELECT COALESCE(MAX(seq), 0) FROM messages WHERE node = :node AND profile = :profile")
    suspend fun maxSeqOf(node: String, profile: String): Long

    /**
     * How many agent messages are newer than [readSeq] (report P0-4). The read cursor and the
     * rows are both local, so the count is exact — it was only ever the *display* that chose a
     * dot instead of a number.
     */
    @Query(
        """SELECT COUNT(*) FROM messages
           WHERE profile = :profile AND direction = 'node' AND seq > :readSeq
             AND kind != 'stream'"""
    )
    suspend fun countFromAgentAfter(profile: String, readSeq: Long): Int

    /**
     * Same count, scoped to ONE (node, profile). Two nodes can serve the same profile name, and a
     * profile-wide cursor made reading one clear the other's badge (owner, 2026-10-27).
     */
    @Query(
        """SELECT COUNT(*) FROM messages
           WHERE node = :node AND profile = :profile AND direction = 'node' AND seq > :readSeq
             AND kind != 'stream'"""
    )
    suspend fun countFromAgentAfterNode(node: String, profile: String, readSeq: Long): Int

    /**
     * Highest seq held for **any** profile — the App's reconnect cursor. `messages.seq` is global
     * on the gateway, so one number covers every chat in the single `hello`.
     */
    @Query("SELECT COALESCE(MAX(seq), 0) FROM messages")
    suspend fun maxSeqAll(): Long

    /** Confirmed rows: idempotent on the (node, profile, seq) key. */
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(message: MessageEntity): Long

    /**
     * Server rows that are allowed to change after their first write — an approval card gains
     * `resolved_choice` in `meta`. REPLACE so a reload can heal a card that arrived unresolved.
     */
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(message: MessageEntity): Long

    /** Page-sized batch (a history page is up to 200 rows) — one transaction, not 200. */
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(messages: List<MessageEntity>)

    /**
     * Delete one conversation for real. Keyed by the pair: several nodes can publish the same
     * profile name (a fixture node registering as `syslog` did exactly that), and clearing by name
     * would wipe the real chat's cache along with the impostor's.
     */
    @Query("DELETE FROM messages WHERE node = :node AND profile = :profile")
    suspend fun clearConversation(node: String, profile: String)
}

@Dao
interface OutboxDao {
    // Keyed by the PAIR: a chat screen used to observe `profile`, so an unsent message for
    // m1/default rendered as a pending bubble inside node-1/default (both are `default`).
    @Query("SELECT * FROM outbox WHERE node = :node AND profile = :profile ORDER BY createdAtMs ASC")
    fun observe(node: String, profile: String): Flow<List<OutboxEntity>>

    /**
     * Every row, newest first — the settings "发送队列" page.
     *
     * 排障时要回答的是"现在到底有什么没发出去"，跨会话。以前只有按 (node, profile) 观察，
     * 于是 outbox 里躺着一条消息时，用户在界面上完全看不到它（2026-10-31 owner 实测：
     * 诊断报 outbox=1，而 App 里没有任何地方能显示这一条）。
     */
    @Query("SELECT * FROM outbox WHERE state NOT IN ('sent', 'local_withdrawn') ORDER BY createdAtMs DESC")
    fun observeAll(): Flow<List<OutboxEntity>>

    @Query("SELECT * FROM outbox WHERE clientMsgId = :id LIMIT 1")
    suspend fun byId(id: String): OutboxEntity?

    @Query("SELECT * FROM outbox WHERE state IN (:states)")
    suspend fun listByStates(states: List<String>): List<OutboxEntity>

    /**
     * Rows the watcher is allowed to fire on this tick.
     *
     * Three distinct reasons, each with its own clock — the old single `withdrawAtMs IS NULL
     * OR withdrawAtMs <= now` predicate conflated them, which is how a `LOCAL_PENDING` row with
     * a null deadline (only produced when the window is off) became "eligible in one second",
     * and how a transient failure retried on every single 1s tick with no backoff at all:
     *
     *  * `LOCAL_PENDING` — the undo window has run out (`withdrawAtMs <= now`). A null deadline
     *    here is NOT eligible: a pending row always has a deadline, and treating null as
     *    "expired" turns a would-be-withdrawable message into an immediate send.
     *  * `FAILED_RETRYABLE` — its backoff has elapsed (`nextAttemptAtMs <= now`). The column is
     *    written by [OutboxManager.handleFailure]; null (a row written by an older build)
     *    is treated as due now so nothing is stranded.
     *  * `QUEUED_OFFLINE` — retried gently: the gateway already stored the row, so this is
     *    only a "did the node come back" probe, and it must not run at tick frequency.
     *
     * `now` is passed in rather than read from SQL so a row's deadline cannot "tick down"
     * relative to when the query was issued.
     */
    @Query(
        """
        SELECT * FROM outbox
        WHERE (state = :pendingState
               AND withdrawAtMs IS NOT NULL AND withdrawAtMs <= :nowMs)
           OR (state = :retryState
               AND (nextAttemptAtMs IS NULL OR nextAttemptAtMs <= :nowMs))
           OR (state = :queuedState
               AND (nextAttemptAtMs IS NULL OR nextAttemptAtMs <= :nowMs))
        ORDER BY createdAtMs ASC
        """
    )
    suspend fun listReady(
        pendingState: String,
        retryState: String,
        queuedState: String,
        nowMs: Long,
    ): List<OutboxEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(row: OutboxEntity)

    @Update
    suspend fun update(row: OutboxEntity)

    @Query("DELETE FROM outbox WHERE clientMsgId = :id")
    suspend fun deleteById(id: String)

    @Query("DELETE FROM outbox WHERE node = :node AND profile = :profile")
    suspend fun clearConversation(node: String, profile: String)

    /**
     * Delete only the TERMINAL, already-delivered send rows — never the live buffer.
     *
     * `SENT` means the gateway accepted the row and the messages table already has the authoritative
     * copy, so the outbox copy is pure redundancy. Leaving it accumulates an unbounded corpse pile
     * (measured: 67 rows, one per historical send) that the outbox Flow re-emits on every chat-open,
     * flashing old bubbles before the server page lands. A LOCAL_PENDING / SENDING / QUEUED_OFFLINE /
     * FAILED* row is a live send and must survive — this query only touches `SENT` older than the cutoff.
     */
    @Query("DELETE FROM outbox WHERE profile = :profile AND state = 'sent' AND createdAtMs < :beforeMs")
    suspend fun deleteStaleSent(profile: String, beforeMs: Long)

    /**
     * Drop every delivered SENT row for a profile, regardless of age. Used on chat-open: the server
     * page is about to reload, so the outbox's SENT copy is redundant no matter how fresh it is, and
     * leaving it lets a just-sent bubble flash on top of the incoming page before `seedHistory`
     * lands. Live rows (LOCAL_PENDING / SENDING / QUEUED_OFFLINE / FAILED*) are never touched here.
     */
    @Query("DELETE FROM outbox WHERE profile = :profile AND state = 'sent'")
    suspend fun deleteAllSent(profile: String)

    @Query("UPDATE outbox SET state = :state, lastAttemptAtMs = :nowMs WHERE clientMsgId = :id")
    suspend fun setState(id: String, state: String, nowMs: Long)

    /**
     * Conditional single-row transition. Returns rows changed (1 = this caller won).
     *
     * Used by withdraw/edit as well as the dispatch claim: every state change that must not
     * race is expressed as "change only if it is still in the state I observed". A plain
     * read-then-write leaves a window in which the watcher can send a message the user is
     * withdrawing at that same moment.
     */
    @Query(
        """
        UPDATE outbox SET state = :toState, lastAttemptAtMs = :nowMs
        WHERE clientMsgId = :id AND state = :fromState
        """
    )
    suspend fun transitionIf(id: String, fromState: String, toState: String, nowMs: Long): Int

    /**
     * Atomic ownership claim: move a row into SENDING **only if** it is still in one of
     * [fromStates]. Returns the number of rows changed (1 = this caller owns the send).
     *
     * This is what closes the duplicate-send race. Three callers can reach a row at once
     * (watcher tick, "send now", cold-start resume); the old code did an unconditional
     * `upsert(SENDING)` and then dispatched, so two coroutines could both dispatch — the
     * gateway's msg_id idempotency hid the duplicate row, but the attachments were uploaded
     * twice and `cleanupStaged` could delete a file the other coroutine was still reading.
     * A conditional UPDATE lets SQLite's row lock decide the single winner.
     */
    @Query(
        """
        UPDATE outbox SET state = :toState, withdrawAtMs = NULL, lastAttemptAtMs = :nowMs
        WHERE clientMsgId = :id AND state IN (:fromStates)
        """
    )
    suspend fun claimForSend(id: String, fromStates: List<String>, toState: String, nowMs: Long): Int

    /** Cold-start recovery without resurrecting a row that is still inside its undo window. */
    @Query("SELECT * FROM outbox WHERE state = :state")
    suspend fun byState(state: String): List<OutboxEntity>

    /** Rows stranded in SENDING (process died mid-POST, or the call never returned). */
    @Query("SELECT * FROM outbox WHERE state = :state AND (lastAttemptAtMs IS NULL OR lastAttemptAtMs <= :staleBeforeMs)")
    suspend fun staleSending(state: String, staleBeforeMs: Long): List<OutboxEntity>
}

@Dao
interface DraftDao {
    /** One draft per (node, profile) chat — the pair is the key (crosstalk PR-3). */
    @Query("SELECT * FROM drafts WHERE node = :node AND profile = :profile LIMIT 1")
    fun observe(node: String, profile: String): Flow<DraftEntity?>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(draft: DraftEntity)

    @Query("DELETE FROM drafts WHERE node = :node AND profile = :profile")
    suspend fun clear(node: String, profile: String)
}

/** One cached row's receipt columns, for carrying them across a cache write. */
data class ReceiptRow(
    val seq: Long,
    val deliveredAt: String?,
    val agentReadAt: String?,
)

@Dao
interface MetricsDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun put(row: MetricEntity)

    /** 仪表盘读窗口内的桶；按时间升序，折线从左到右就是时间的流向。 */
    @Query("SELECT * FROM metrics WHERE bucketMs >= :since ORDER BY bucketMs ASC")
    fun observeSince(since: Long): Flow<List<MetricEntity>>

    @Query("SELECT * FROM metrics WHERE bucketMs >= :since ORDER BY bucketMs ASC")
    suspend fun listSince(since: Long): List<MetricEntity>

    /** 只留最近 N 天：指标是诊断用的，不是档案。 */
    @Query("DELETE FROM metrics WHERE bucketMs < :before")
    suspend fun prune(before: Long)
}
