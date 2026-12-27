package cd.hermes.hermeslink.data

import android.util.Log
import cd.hermes.hermeslink.AttachmentRef
import cd.hermes.hermeslink.GatewayException
import cd.hermes.hermeslink.Wire
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.UUID

private const val TAG = "HermesLink/Outbox"
/** The local buffer (lock #14) — user can withdraw or edit during this window.
 *
 * 10s, not 60s: the delay is the user's agency, but it is charged to every message as latency,
 * and 60s made every first token a minute late (report §8-①, P0-6). 10s is the Gmail undo-send
 * window — long enough to catch a mis-send, short enough that the chat still feels live. The
 * 15-300s range stays available in Settings for anyone who wants the old behaviour.
 */
const val DEFAULT_SEND_GRACE_MS = 10_000L
/** Tick resolution for the watcher. Anything finer than a second is not visible to the user. */
private const val WATCH_TICK_MS = 1_000L
/**
 * A row left in SENDING longer than this is presumed lost: the process died between the claim
 * and the POST, or the call hung somewhere without a timeout. Without this sweep SENDING was a
 * terminal black hole — the row showed no countdown, no failure note and no menu action, so the
 * only recovery was reinstalling the app.
 */
private const val STALE_SENDING_MS = 5 * 60_000L
/** Hard ceiling on the retry backoff. */
private const val MAX_RETRY_DELAY_MS = 60_000L
/**
 * A-391: how many automatic attempts a row gets before it becomes terminal [OutboxState.FAILED].
 *
 * Before this the transient path retried forever with a 60s cap — a gateway that kept answering
 * 500 produced 600+ PUTs over four hours while the bubble spun, and the promised "FAILED + tap to
 * retry" never arrived. The terminal state is reachable and visible; a manual retry resets it.
 */
private const val MAX_AUTO_ATTEMPTS = 6
/**
 * A message the gateway already stored but could not hand to an offline node. Retrying it is
 * only a "has the node come back" probe, so it runs slowly instead of on every 1s tick (which
 * used to mean one POST per second for the whole duration of an outage).
 */
private const val OFFLINE_RETRY_MS = 60_000L

/**
 * Owns the outbox state machine: queue a local message, run the undo window, fire the
 * gateway POST when it expires, persist server-confirmed rows into the messages table,
 * retry on transient failure. Pure data layer — no Compose, no Context.
 *
 * Takes DAOs (not the concrete [HermesDatabase]) so unit tests can substitute fakes
 * without spinning up Room/SQLite on the JVM. Lock #9.
 *
 * [graceMs] is the undo window. `0` means **no window**: [queueLocal] POSTs immediately
 * and the bubble is never withdrawable — that is the Settings toggle being off (recall
 * spec item 3). It is read per send from `SecureStore.sendGraceSeconds`, so changing the
 * setting applies to the next message without a restart.
 *
 * **Withdrawal is local-only and windowed** (recall spec items 1-2): [withdraw] only
 * succeeds while a row is still `LOCAL_PENDING`, i.e. before the POST has happened, so the
 * agent never sees the message and nothing has to be undone downstream. Once dispatched,
 * `withdraw` returns false — an already-sent message is not recallable.
 *
 * **Two invariants, enforced by conditional SQL rather than by convention:**
 *  1. A row inside its undo window is never dispatched. [resumeOnStart] used to force every
 *     `LOCAL_PENDING` row straight to SENDING, so a process death (routine on Android)
 *     silently sent messages the user could still have withdrawn — and the window closed for
 *     good the moment the row left that state.
 *  2. Exactly one caller moves a row into SENDING. The watcher, "send now" and cold-start
 *     recovery all race for the same row; they now go through [OutboxDao.claimForSend], whose
 *     `WHERE state IN (...)` lets SQLite pick a single winner.
 *
 * [refreshHistoryFn] is called once per successful dispatch (SENT or QUEUED_OFFLINE).
 * The chat UI today mirrors the server's history list in memory, so refreshing it from
 * the outbox side is what makes the just-sent row show up at its real seq position.
 * When the chat switches to a Room-backed Flow (lock #3 follow-up) this callback goes away.
 */
class OutboxManager(
    private val outboxDao: OutboxDao,
    private val messageDao: MessageDao,
    private val scope: CoroutineScope,
    /**
     * Throws [GatewayException] on transport failure. Returns (seq, delivered, serverAttachments) —
     * the server-attachment list is the resolved `{uri, sha256, name, mime, size}` shape the cache
     * and the chat bubble render, so a just-sent row shows its pictures without waiting for a
     * history re-sync. The STAGED entries (cache-file paths + sha256) are resolved into server
     * media_ids (秒传 check, then upload) inside this function — that is what keeps "withdraw"
     * clean: nothing is uploaded before the window ends.
     */
    private val sendFn: suspend (
        node: String, profile: String, text: String, msgId: String,
        mediaUrl: String?, attachments: List<StagedAttachment>,
        /** The message this one answers (§P1-3); null for a plain send. */
        replyTo: String?,
        /** Tap time (epoch ms) — display order, because seq is assigned after the window. */
        clientAtMs: Long,
    ) -> Triple<Long, Boolean, List<AttachmentRef>>,
    /** Called after each successful dispatch with the row's (node, profile) so the chat history refreshes. */
    private val refreshHistoryFn: suspend (node: String, profile: String) -> Unit = { _, _ -> },
    /** Reads the undo window in ms at queue time; 0 = send immediately, not withdrawable. */
    private val graceMsProvider: () -> Long = { DEFAULT_SEND_GRACE_MS },
) {

    private val graceMs: Long get() = graceMsProvider()

    /**
     * Cold-start recovery.
     *
     * - `SENDING`: the process died mid-POST. Re-sending is safe because the gateway dedupes on
     *   `msg_id`, so a POST that actually landed just returns the same `seq` again.
     * - `LOCAL_PENDING`: **only** rows whose window has already elapsed. A row still inside its
     *   window is left to the watcher; sending it here would break the withdraw promise. A null
     *   deadline means the window was off when it was queued (it should have been dispatched
     *   inline), so it counts as due.
     */
    suspend fun resumeOnStart() {
        val now = System.currentTimeMillis()
        // A withdrawn row whose undo window never got to close (process killed inside those few
        // seconds) is final: the snackbar is gone, so release its staged files and drop the row.
        // Without this sweep LOCAL_WITHDRAWN rows accumulate on disk forever (§9-1 item 3).
        for (row in outboxDao.byState(OutboxState.LOCAL_WITHDRAWN)) {
            cleanupStaged(row)
            outboxDao.deleteById(row.clientMsgId)
        }
        for (row in outboxDao.byState(OutboxState.SENDING)) {
            if (outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.SENDING), OutboxState.SENDING, now) == 1) {
                dispatch(row.copy(state = OutboxState.SENDING, withdrawAtMs = null), now)
            }
        }
        for (row in outboxDao.byState(OutboxState.LOCAL_PENDING)) {
            val deadline = row.withdrawAtMs
            if (deadline != null && deadline > now) continue  // still withdrawable — hands off
            if (outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.LOCAL_PENDING), OutboxState.SENDING, now) == 1) {
                dispatch(row.copy(state = OutboxState.SENDING, withdrawAtMs = null), now)
            }
        }
    }

    /**
     * Insert a fresh message into the undo window. No network call yet.
     *
     * When the window is disabled (`graceMs == 0`, the Settings toggle) the row is written
     * and dispatched in the same call, so the message goes out immediately and is never
     * withdrawable — that is the intended behaviour of turning the window off, not a
     * degenerate zero-length window the user would still see a countdown for.
     */
    suspend fun queueLocal(
        node: String,
        profile: String,
        text: String,
        mediaUrl: String? = null,
        replyTo: String? = null,
        attachments: List<StagedAttachment> = emptyList(),
    ): OutboxEntity {
        val now = System.currentTimeMillis()
        val grace = graceMs
        val row = OutboxEntity(
            clientMsgId = UUID.randomUUID().toString(),
            node = node,
            profile = profile,
            text = text,
            mediaUrl = mediaUrl,
            attachmentsJson = if (attachments.isEmpty()) null else encodeAttachments(attachments),
            replyTo = replyTo,
            state = OutboxState.LOCAL_PENDING,
            createdAtMs = now,
            withdrawAtMs = if (grace > 0) now + grace else null,
            sentSeq = null,
            sentDelivered = null,
            attemptCount = 0,
            lastAttemptAtMs = null,
            lastError = null,
            nextAttemptAtMs = null,
        )
        outboxDao.upsert(row)
        if (grace <= 0) {
            // Window off: send now rather than leaving a row the watcher would only pick up
            // on its next 1s tick.
            if (outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.LOCAL_PENDING), OutboxState.SENDING, now) == 1) {
                dispatch(row.copy(state = OutboxState.SENDING, withdrawAtMs = null), now)
            }
        }
        return row
    }

    /** Staged cache files are ours; delete them once the row can no longer need them. */
    private fun cleanupStaged(row: OutboxEntity) {
        decodeAttachments(row.attachmentsJson).forEach { att ->
            att.path?.let { runCatching { java.io.File(it).delete() } }
        }
    }

    companion object {
        /** JSON on the entity columns; kept tiny on purpose (no kotlinx-serialization dep). */
        fun encodeAttachments(list: List<StagedAttachment>): String {
            val arr = org.json.JSONArray()
            list.forEach { a ->
                val jo = org.json.JSONObject()
                    .put("path", a.path)
                    .put("sha256", a.sha256)
                    .put("name", a.name)
                    .put("bytes", a.bytes)
                    .put("mime", a.mime)
                // Never serialise a null media id: a JSON null round-trips back as the literal
                // string "null" (see decodeAttachments), which then reads as a real id.
                Wire.id(a.mediaId)?.let { jo.put("mediaId", it) }
                arr.put(jo)
            }
            return arr.toString()
        }

        fun decodeAttachments(json: String?): List<StagedAttachment> {
            if (json.isNullOrBlank()) return emptyList()
            val arr = runCatching { org.json.JSONArray(json) }.getOrNull() ?: return emptyList()
            return (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                StagedAttachment(
                    // `optString` on a JSON null — or on the literal string a previous encode/decode
                    // round-trip wrote — returns "null", which `ifBlank` does not catch. A bogus
                    // mediaId then makes outboxSend skip the upload and POST `unknown media_id
                    // 'null'` (HTTP 400 → terminal FAILED), so no attachment message can ever be
                    // sent. Same org.json artefact Wire already handles for titles/media ids.
                    path = Wire.id(o.optString("path")),
                    sha256 = o.optString("sha256"),
                    name = o.optString("name"),
                    bytes = o.optLong("bytes"),
                    mime = o.optString("mime"),
                    mediaId = Wire.id(o.optString("mediaId")),
                )
            }
        }

        /**
         * Delay before retry number [attempt] (1-based): 2s, 4s, 8s … capped at 60s. Exponential
         * rather than fixed because a dead tunnel must not cost one request per second for the
         * whole duration of an outage.
         */
        fun retryDelayMs(attempt: Int): Long {
            val steps = (attempt - 1).coerceIn(0, 5)
            return minOf(2_000L shl steps, MAX_RETRY_DELAY_MS)
        }
    }

    /**
     * Withdraw a message that has not been sent yet. Returns false once the POST has
     * happened — an already-sent message is not recallable (recall spec item 2).
     *
     * The transition is conditional: if the watcher claimed the row in this same instant, this
     * returns false and the staged files are left alone (deleting them would yank a file out
     * from under the upload that is reading it).
     */
    suspend fun withdraw(clientMsgId: String): OutboxEntity? {
        val row = outboxDao.byId(clientMsgId) ?: return null
        if (row.state != OutboxState.LOCAL_PENDING) return null
        val changed = outboxDao.transitionIf(
            clientMsgId, OutboxState.LOCAL_PENDING, OutboxState.LOCAL_WITHDRAWN,
            System.currentTimeMillis(),
        )
        if (changed != 1) return null
        // Staged files are deliberately NOT deleted here. Withdrawing used to wipe them at once
        // while 重新编辑 only handed back the text, so a withdrawn picture message lost its
        // pictures (§8-① bug 5). They are released by [discardWithdrawn] once the undo window is
        // over, or by the dispatch that takes them over.
        return row.copy(state = OutboxState.LOCAL_WITHDRAWN)
    }

    /**
     * Undo a withdraw (the snackbar action): the row goes back into the window with a fresh
     * countdown and its staged files untouched, so the bubble returns exactly as it was.
     */
    suspend fun undoWithdraw(clientMsgId: String): Boolean {
        val row = outboxDao.byId(clientMsgId) ?: return false
        if (row.state != OutboxState.LOCAL_WITHDRAWN) return false
        val now = System.currentTimeMillis()
        if (outboxDao.transitionIf(
                clientMsgId, OutboxState.LOCAL_WITHDRAWN, OutboxState.LOCAL_PENDING, now,
            ) != 1
        ) {
            return false
        }
        outboxDao.upsert(row.copy(state = OutboxState.LOCAL_PENDING, withdrawAtMs = now + graceMs))
        return true
    }

    /**
     * The undo window is over: the message is gone for good. Drop the row and release the files
     * it was holding. Called by the UI when its snackbar is dismissed or times out.
     */
    suspend fun discardWithdrawn(clientMsgId: String) {
        val row = outboxDao.byId(clientMsgId) ?: return
        if (row.state != OutboxState.LOCAL_WITHDRAWN) return
        cleanupStaged(row)
        outboxDao.deleteById(clientMsgId)
    }

    /** Edit a row still in its local buffer. Does NOT extend the withdraw window. */
    suspend fun editLocal(clientMsgId: String, newText: String): Boolean {
        val row = outboxDao.byId(clientMsgId) ?: return false
        if (row.state != OutboxState.LOCAL_PENDING) return false
        // The deadline is set ONCE, at send time. Editing used to reset
        // `withdrawAtMs = now + graceMs`, which let the user postpone the send indefinitely by
        // re-editing (report §14C.1) — the window is "time to change your mind", not "keep editing
        // and it never sends". Keep the original deadline; a null deadline (window was off) stays
        // null, so the watcher's next tick sends it, exactly as the old past-deadline write did.
        outboxDao.upsert(row.copy(text = newText))
        return true
    }

    /** User taps "send now" — bypass the grace, dispatch immediately. */
    suspend fun fireNow(clientMsgId: String): Boolean {
        val row = outboxDao.byId(clientMsgId) ?: return false
        val claimable = OutboxState.RETRYABLE_STATES + OutboxState.FAILED
        if (row.state !in claimable) return false
        val now = System.currentTimeMillis()
        if (outboxDao.claimForSend(clientMsgId, claimable, OutboxState.SENDING, now) != 1) return false
        dispatch(row.copy(state = OutboxState.SENDING, withdrawAtMs = null), now)
        return true
    }

    /** Retry from UI when the row hit FAILED (terminal) and the user wants a fresh attempt. */
    suspend fun retry(clientMsgId: String): Boolean = fireNow(clientMsgId)

    /**
     * A node just came back online: re-attempt its `QUEUED_OFFLINE` rows right away.
     *
     * The gateway already holds these messages, so "queued" only means "the node had not taken
     * them yet". Presence is the moment that changes; without this trigger the only wake-up was
     * the slow liveness poll, so a message could sit undelivered for up to a minute after the
     * node was demonstrably back.
     */
    suspend fun flushQueuedFor(node: String) {
        val now = System.currentTimeMillis()
        for (row in outboxDao.byState(OutboxState.QUEUED_OFFLINE).filter { it.node == node }) {
            if (outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.QUEUED_OFFLINE), OutboxState.SENDING, now) != 1) {
                continue
            }
            dispatch(row.copy(state = OutboxState.SENDING, withdrawAtMs = null), now)
        }
    }

    /**
     * Recurrent scan. Each tick:
     *
     *  1. dispatches rows whose own clock says they are due (window elapsed / backoff elapsed);
     *  2. rescues rows stuck in SENDING past [STALE_SENDING_MS];
     *  3. always sleeps — a failing tick must not become a hot loop.
     *
     * Each dispatch runs in its own coroutine so one slow POST cannot stall the tick and hold
     * up every other message in the outbox.
     */
    fun startWatcher() {
        scope.launch(Dispatchers.IO) {
            while (isActive) {
                try {
                    val now = System.currentTimeMillis()
                    val ready = outboxDao.listReady(
                        pendingState = OutboxState.LOCAL_PENDING,
                        retryState = OutboxState.FAILED_RETRYABLE,
                        queuedState = OutboxState.QUEUED_OFFLINE,
                        nowMs = now,
                    )
                    for (row in ready) {
                        // Claim from the exact state observed: a row that changed hands between
                        // the query and here loses the claim and is skipped.
                        if (outboxDao.claimForSend(row.clientMsgId, listOf(row.state), OutboxState.SENDING, now) != 1) {
                            continue
                        }
                        val claimed = row.copy(state = OutboxState.SENDING, withdrawAtMs = null)
                        scope.launch(Dispatchers.IO) { dispatch(claimed, now) }
                    }
                    for (row in outboxDao.staleSending(OutboxState.SENDING, now - STALE_SENDING_MS)) {
                        if (outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.SENDING), OutboxState.SENDING, now) != 1) {
                            continue
                        }
                        Log.w(TAG, "rescuing stale SENDING row ${row.clientMsgId.take(8)}…")
                        val claimed = row.copy(state = OutboxState.SENDING, withdrawAtMs = null)
                        scope.launch(Dispatchers.IO) { dispatch(claimed, now) }
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "watcher tick failed: ${e.message}")
                }
                delay(WATCH_TICK_MS)
            }
        }
    }

    fun observe(node: String, profile: String): Flow<List<OutboxEntity>> = outboxDao.observe(node, profile)

    /** 设置页「发送队列」用：跨会话的全量视图。 */
    fun observeAll(): Flow<List<OutboxEntity>> = outboxDao.observeAll()

    /**
     * 丢掉一条发不出去的消息（用户明确放弃）。
     *
     * 与 [withdraw] 不同：那条是"发送前撤回，还有账可对"，这条是"我认了，别再试了"。
     * 删完要让 UI 知道——观察流会自动推送。
     */
    suspend fun drop(clientMsgId: String) {
        outboxDao.deleteById(clientMsgId)
    }

    /** One network attempt. Maps exceptions onto outbox state. Caller must hold the claim. */
    private suspend fun dispatch(row: OutboxEntity, nowMs: Long) {
        // A-391: an in-flight attempt belongs to the APPLICATION, not to whoever launched it.
        // NonCancellable makes the current chunk run to completion (or fail cleanly) even if the
        // caller's scope is torn down — a half-sent chunk is exactly what the gateway records as a
        // 500 and what leaves the resumable offset at 0. Cancellation must mean "incomplete and
        // resumable", never "start over"; the gateway dedupes on msg_id, so re-claiming is safe.
        withContext(NonCancellable) {
            try {
                val (seq, delivered, serverAtts) = sendFn(
                    row.node, row.profile, row.text, row.clientMsgId, row.mediaUrl,
                    decodeAttachments(row.attachmentsJson), row.replyTo, row.createdAtMs,
                )
                // Insert into messages so the chat history is single-sourced; seq is from the
                // server so a retry can never create a duplicate row.
                messageDao.insert(
                    MessageEntity(
                        node = row.node,
                        profile = row.profile,
                        seq = seq,
                        direction = "app",
                        text = row.text,
                        replyTo = row.replyTo,
                        kind = "message",
                        mediaUrl = row.mediaUrl,
                        // The just-sent row must show its pictures immediately: without this the
                        // cache row has no attachmentsJson, the catch-up cursor already equals this
                        // seq (so the server never re-sends the row), and the bubble showed text only
                        // until a manual resync (owner-reported).
                        attachmentsJson = MessageMapper.encodeAttachments(serverAtts),
                        msgId = row.clientMsgId,
                        createdAtMs = nowMs,
                        // The tap time travels with the row: it is the display key even after the
                        // server row replaces the local one.
                        clientAtMs = row.createdAtMs,
                    )
                )
                // The staged copies existed only to be uploaded. Once the server holds the bytes they
                // are pure cache — and until now nothing ever deleted them, which is exactly how the
                // owner's cache reached 2 GB. Not at send time: the undo window still needs the files.
                if (delivered) {
                    val sentShas = serverAtts.map { it.sha256 }.toSet()
                    decodeAttachments(row.attachmentsJson)
                        .filter { sentShas.isEmpty() || it.sha256 in sentShas }
                        .forEach { att ->
                            att.path?.let { runCatching { java.io.File(it).delete() } }
                        }
                }
                cd.hermes.hermeslink.DebugLog.add(
                    "dispatch",
                    "id=${row.clientMsgId.take(8)} profile=${row.profile} seq=$seq delivered=$delivered",
                )
                val terminalState = if (delivered) OutboxState.SENT else OutboxState.QUEUED_OFFLINE
                outboxDao.upsert(
                    row.copy(
                        state = terminalState,
                        sentSeq = seq,
                        sentDelivered = delivered,
                        attemptCount = row.attemptCount + 1,
                        lastAttemptAtMs = nowMs,
                        lastError = null,
                        // A queued-offline row is retried as a slow liveness probe; a delivered one
                        // is finished and needs no next attempt at all.
                        nextAttemptAtMs = if (delivered) null else nowMs + OFFLINE_RETRY_MS,
                    )
                )
                cleanupStaged(row)
                // Prune the terminal SENT pile opportunistically: every delivered row is now
                // redundant (the server has it), so drop anything already SENT from before a minute
                // ago while we are here. Nothing live is touched — only rows past their in-flight
                // render window.
                if (delivered) {
                    runCatching { outboxDao.deleteStaleSent(row.profile, nowMs - 60_000L) }
                }
                // After a successful POST the server has the row; ask the chat list to refresh
                // so it appears at its real seq position. Lock #3 will replace this with a Flow.
                runCatching { refreshHistoryFn(row.node, row.profile) }
            } catch (e: CancellationException) {
                // Cancelled transfer = "not finished yet", NOT a failure. Leave the row claimable
                // (with a small backoff so a cancelled scope cannot hot-loop) instead of recording
                // an error or a terminal state; the next claim resumes from the server's offset.
                // Deliberately not rethrown: the state machine owns the outcome, and the outer
                // job's own cancellation still propagates when [withContext] returns.
                releaseForResume(row, nowMs)
            } catch (e: GatewayException) {
                handleFailure(row, e.message ?: "send failed", retryable = e.isTransient, nowMs = nowMs)
            } catch (e: Exception) {
                handleFailure(row, e.message ?: e::class.java.simpleName, retryable = true, nowMs = nowMs)
            }
        }
    }

    /**
     * A cancelled attempt is resumable, not failed (A-391). Put the row back into the retryable
     * state with a short backoff and no error text, so the watcher re-claims it and the resumable
     * upload continues from the gateway's byte offset instead of restarting at 0.
     */
    private suspend fun releaseForResume(row: OutboxEntity, nowMs: Long) {
        val current = outboxDao.byId(row.clientMsgId) ?: row
        if (current.state != OutboxState.SENDING) return
        outboxDao.upsert(
            current.copy(
                state = OutboxState.FAILED_RETRYABLE,
                nextAttemptAtMs = nowMs + retryDelayMs(1),
                lastError = null,
            )
        )
    }

    /**
     * Record a failed attempt. Transient failures get `FAILED_RETRYABLE` plus an exponential
     * `nextAttemptAtMs`; permanent 4xx rejections become terminal `FAILED`, which the UI turns
     * into an explicit retry action instead of an invisible infinite loop.
     *
     * A-391: a transient failure also becomes terminal once it has exhausted [MAX_AUTO_ATTEMPTS].
     * Unbounded retries are what produced "4 hours, 600+ PUTs, still spinning"; the completion
     * definition is "terminal, visible, manual retry", so the pile of attempts has to end here.
     */
    private suspend fun handleFailure(row: OutboxEntity, err: String, retryable: Boolean, nowMs: Long) {
        cd.hermes.hermeslink.DebugLog.add(
            "dispatch-fail",
            "id=${row.clientMsgId.take(8)} retryable=$retryable err=${err.take(120)}",
        )
        val current = outboxDao.byId(row.clientMsgId) ?: row
        val attempt = current.attemptCount + 1
        val exhausted = retryable && attempt >= MAX_AUTO_ATTEMPTS
        val nextState = if (retryable && !exhausted) OutboxState.FAILED_RETRYABLE else OutboxState.FAILED
        outboxDao.upsert(
            current.copy(
                state = nextState,
                attemptCount = attempt,
                lastAttemptAtMs = nowMs,
                lastError = if (exhausted) "$err (gave up after $attempt attempts)" else err,
                nextAttemptAtMs = if (nextState == OutboxState.FAILED_RETRYABLE) nowMs + retryDelayMs(attempt) else null,
            )
        )
        Log.w(
            TAG,
            "send failed (msgId=${row.clientMsgId.take(8)}…, attempt=$attempt, " +
                "${when {
                    exhausted -> "terminal after $attempt attempts"
                    retryable -> "retry in ${retryDelayMs(attempt)}ms"
                    else -> "terminal"
                }}): $err",
        )
    }
}
