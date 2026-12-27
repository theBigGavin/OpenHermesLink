package cd.hermes.hermeslink.data

import cd.hermes.hermeslink.AttachmentRef
import cd.hermes.hermeslink.GatewayException
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * OutboxManager state-machine tests with fake DAOs — no Room/SQLite needed on the JVM.
 *
 * We deliberately avoid Room's SQL codepaths here (those would require sqlite-bundled or
 * Robolectric). Lock #9 covers the SQL with a JVM-only Room integration test in a future
 * PR; this test stays focused on the state transitions, which are the bit most likely to
 * regress.
 *
 * The 60s grace window itself is time-driven and left to the emulator pass — here we
 * verify the state machine with synthetic time (rewinding `withdrawAtMs` in the row
 * before calling editLocal) and direct fireNow to bypass the watcher.
 */
class OutboxManagerTest {

    private val outboxDao = FakeOutboxDao()
    private val messageDao = FakeMessageDao()
    /** Captures the messages the manager "sent" instead of POSTing to a real gateway. */
    private val sentCalls = mutableListOf<Pair<String, String>>() // (profile, msgId)

    private lateinit var manager: OutboxManager

    @Before
    fun setUp() {
        manager = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, profile, _, msgId, _, _, _, _ ->
                sentCalls += profile to msgId
                // Pretend the gateway assigned seq=1 and delivered=true on every call.
                Triple(1L, true, emptyList())
            },
        )
    }

    @After
    fun tearDown() {
        outboxDao.clear()
        messageDao.clear()
        sentCalls.clear()
    }

    @Test
    fun queueLocalInsertsRowInLocalPending() = runBlocking {
        val row = manager.queueLocal(node = "n1", profile = "ada", text = "hello")
        assertEquals(OutboxState.LOCAL_PENDING, row.state)
        assertNotNull(row.withdrawAtMs)
        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals("hello", stored.text)
        assertEquals(0, stored.attemptCount)
        // Nothing on the wire yet — that is the entire point of the window.
        assertTrue(sentCalls.isEmpty())
    }

    /**
     * §P1-3: the reply anchor has to survive the outbox and reach `sendFn`. It did not — the
     * composer set `replyTo`, the row stored it, and the dispatch lambda simply had no parameter
     * for it, so every quoted reply arrived unanchored and rendered without a quote header
     * (owner's report: "引用了你刚发的消息，但气泡看不到引用").
     */
    @Test
    fun replyAnchorReachesTheSendFunction() = runBlocking {
        val seen = mutableListOf<String?>()
        val m = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, replyTo, _ -> seen += replyTo; Triple(1L, true, emptyList()) },
            graceMsProvider = { 0L },
        )
        m.queueLocal("n1", "ada", "answering you", replyTo = "parent-msg-id")
        assertEquals(listOf("parent-msg-id"), seen)
        // A plain send must stay unanchored.
        m.queueLocal("n1", "ada", "no anchor")
        assertEquals(listOf("parent-msg-id", null), seen)
    }

    /**
     * Spec item 3, the "off" side: with the window disabled the POST fires inside queueLocal
     * and the row is never withdrawable, because by the time the UI sees it the agent has it.
     */
    @Test
    fun zeroWindowSendsImmediatelyAndIsNotWithdrawable() = runBlocking {
        val off = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, profile, _, msgId, _, _, _, _ -> sentCalls += profile to msgId; Triple(1L, true, emptyList()) },
            graceMsProvider = { 0L },
        )
        val row = off.queueLocal("n1", "ada", "no grace")
        assertEquals(1, sentCalls.size)
        assertNull("off means no withdraw deadline", row.withdrawAtMs)
        assertNull("already dispatched, so not recallable", off.withdraw(row.clientMsgId))
        assertEquals(OutboxState.SENT, outboxDao.byId(row.clientMsgId)!!.state)
    }

    /** Attachments reach dispatch in staged order (order is part of the content). */
    @Test
    fun attachmentsReachDispatchInStagedOrder() = runBlocking {
        val seen = mutableListOf<List<String>>()
        val m = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, atts, _, _ -> seen += atts.map { it.sha256 }; Triple(1L, true, emptyList()) },
            graceMsProvider = { 0L },
        )
        val atts = listOf(
            StagedAttachment(null, "aaa", "a.png", 1, "image/png"),
            StagedAttachment(null, "bbb", "b.png", 2, "image/png"),
            StagedAttachment(null, "ccc", "c.png", 3, "image/png"),
        )
        m.queueLocal("n1", "ada", "three pics", attachments = atts)
        assertEquals(listOf(listOf("aaa", "bbb", "ccc")), seen)
    }

    /** The just-sent row carries its server attachments into the cache (owner: "发完只剩文本"). */
    @Test
    fun dispatchCarriesServerAttachmentsIntoTheCache() = runBlocking {
        val refs = listOf(
            AttachmentRef("https://h/m/mid1", "aaa", "a.png", "image/png", 1),
        )
        val m = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> Triple(1L, true, refs) },
            graceMsProvider = { 0L },
        )
        val atts = listOf(StagedAttachment(null, "aaa", "a.png", 1, "image/png"))
        m.queueLocal("n1", "ada", "pic", attachments = atts)
        val cached = messageDao.listByProfile("ada")
        assertEquals(1, cached.size)
        val decoded = MessageMapper.decodeAttachments(cached[0].attachmentsJson)
        assertEquals(1, decoded.size)
        assertEquals("https://h/m/mid1", decoded[0].uri)
        assertEquals("a.png", decoded[0].name)
    }

    /**
     * A-501: a draft attachment persisted without a media id must never come back as the *string*
     * "null". org.json's `optString` turns a JSON null into the four-character string "null", and
     * `ifBlank` does not catch it. That bogus id then made the outbox worker skip the upload and
     * POST `unknown media_id 'null'` (HTTP 400 → terminal FAILED), which is why an attachment
     * message could never be sent out of the favorites session. `decodeAttachments` runs the field
     * through `Wire.id`, so the artefact reads as absent.
     */
    @Test
    fun draftAttachmentJsonNullMediaIdDecodesAsAbsent() {
        val json = """[{"path":"/data/a.png","sha256":"aaa","name":"a.png","bytes":1,"mime":"image/png","mediaId":null}]"""
        val decoded = OutboxManager.decodeAttachments(json)
        assertEquals(1, decoded.size)
        assertNull("a JSON-null mediaId must read as absent, not the string \"null\"", decoded[0].mediaId)
    }

    /** The literal string "null" a previous (buggy) encode/decode round-trip wrote must also be absent. */
    @Test
    fun draftAttachmentLiteralNullMediaIdDecodesAsAbsent() {
        val json = """[{"path":"/data/a.png","sha256":"aaa","name":"a.png","bytes":1,"mime":"image/png","mediaId":"null"}]"""
        val decoded = OutboxManager.decodeAttachments(json)
        assertEquals(1, decoded.size)
        assertNull("the literal \"null\" id must read as absent too", decoded[0].mediaId)
    }

    /** Round-trip: a staged attachment with no media id stays without one (no "null" artefact creeps in). */
    @Test
    fun stagedAttachmentRoundTripKeepsAbsentMediaIdAbsent() {
        val encoded = OutboxManager.encodeAttachments(
            listOf(StagedAttachment(null, "aaa", "a.png", 1, "image/png")))
        val decoded = OutboxManager.decodeAttachments(encoded)
        assertEquals(1, decoded.size)
        assertNull("round-tripping a null mediaId must not manufacture an id", decoded[0].mediaId)
    }

    /** A delivered send prunes stale SENT corpses but leaves the live buffer alone. */
    @Test
    fun dispatchPrunesStaleSentButKeepsLiveRows() = runBlocking {
        // A stale SENT corpse (sent long ago) + a LIVE pending row (window not elapsed).
        val sent = OutboxEntity(
            clientMsgId = "old-sent", node = "n1", profile = "ada", text = "sent a while ago",
            mediaUrl = null, replyTo = null, state = OutboxState.SENT, createdAtMs = 1L,
            withdrawAtMs = null, sentSeq = 5, sentDelivered = true, attemptCount = 1,
            lastAttemptAtMs = 1L, lastError = null,
        )
        val live = OutboxEntity(
            clientMsgId = "live-pending", node = "n1", profile = "ada", text = "not yet sent",
            mediaUrl = null, replyTo = null, state = OutboxState.LOCAL_PENDING,
            createdAtMs = System.currentTimeMillis(), withdrawAtMs = System.currentTimeMillis() + 60_000L,
            sentSeq = null, sentDelivered = null, attemptCount = 0, lastAttemptAtMs = null, lastError = null,
        )
        outboxDao.upsert(sent)
        outboxDao.upsert(live)

        val m = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> Triple(9L, true, emptyList()) },
            graceMsProvider = { 0L },
        )
        // Fire a fresh send; its dispatch must prune the stale SENT but keep the live pending row.
        m.queueLocal("n1", "ada", "fresh")
        // The stale SENT is gone; the live pending row survives (and its own SENT copy is < 60s so stays).
        assertNull(outboxDao.byId("old-sent"))
        assertNotNull(outboxDao.byId("live-pending"))
    }

    /** Send-now fires immediately and is then not recallable. */
    @Test
    fun sendNowDispatchesImmediatelyAndIsNotRecallable() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "fire now")
        assertEquals(OutboxState.LOCAL_PENDING, row.state)
        assertTrue(sentCalls.isEmpty())
        assertTrue(manager.fireNow(row.clientMsgId))
        assertEquals(1, sentCalls.size)
        assertEquals(OutboxState.SENT, outboxDao.byId(row.clientMsgId)!!.state)
        assertNull("already dispatched, so not recallable", manager.withdraw(row.clientMsgId))
    }

    /** The countdown is a per-send read, so flipping Settings needs no restart. */
    @Test
    fun windowLengthIsReadPerSendNotCaptured() = runBlocking {
        var grace = 0L
        val m = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, profile, _, msgId, _, _, _, _ -> sentCalls += profile to msgId; Triple(1L, true, emptyList()) },
            graceMsProvider = { grace },
        )
        val immediate = m.queueLocal("n1", "ada", "first")
        assertNull(immediate.withdrawAtMs)
        grace = 30_000L
        val buffered = m.queueLocal("n1", "ada", "second")
        assertNotNull(buffered.withdrawAtMs)
        assertNotNull(m.withdraw(buffered.clientMsgId))
    }

    @Test
    fun withdrawBeforeGraceMarksRowWithdrawn() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "to be withdrawn")
        assertNotNull(manager.withdraw(row.clientMsgId))
        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals(OutboxState.LOCAL_WITHDRAWN, stored.state)
    }

    @Test
    fun withdrawAfterSentIsNoOp() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "to be sent")
        // Force the local state forward — bypass the watcher by calling fireNow directly.
        assertTrue(manager.fireNow(row.clientMsgId))
        // The sendFn recorded the call and the message is now SENT.
        assertEquals(1, sentCalls.size)
        assertNull(manager.withdraw(row.clientMsgId))
    }

    @Test
    fun editDoesNotExtendTheGraceWindow() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "first")
        val firstGrace = row.withdrawAtMs!!
        // Manually rewind the grace to simulate 50s of elapsed time, then edit.
        outboxDao.upsert(row.copy(withdrawAtMs = firstGrace - 50_000))
        assertTrue(manager.editLocal(row.clientMsgId, "second"))
        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals("second", stored.text)
        // The deadline is unchanged by editing (report §14C.1): it was set at send time and must
        // not be pushed into the future, or re-editing postpones the send indefinitely.
        assertEquals(
            "editing must not extend the withdraw window",
            firstGrace - 50_000,
            stored.withdrawAtMs,
        )
    }

    @Test
    fun successfulDispatchInsertsMessageAndTerminalState() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "ping")
        manager.fireNow(row.clientMsgId)
        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals(OutboxState.SENT, stored.state)
        assertEquals(1L, stored.sentSeq)
        assertEquals(true, stored.sentDelivered)
        assertEquals(1, stored.attemptCount)
        // The confirmed row also lands in messages so the chat history is single-sourced.
        val msg = messageDao.observeAll("ada").first().single()
        assertEquals(1L, msg.seq)
        assertEquals("app", msg.direction)
        assertEquals("ping", msg.text)
    }

    @Test
    fun transientFailureStoresErrorAndStaysRetryable() = runBlocking {
        val flaky = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> throw GatewayException("boom") },
        )
        val row = flaky.queueLocal("n1", "ada", "retry me")
        flaky.fireNow(row.clientMsgId)
        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals(OutboxState.FAILED_RETRYABLE, stored.state)
        assertEquals("boom", stored.lastError)
        assertEquals(1, stored.attemptCount)
        // No message row was inserted because the POST never returned a seq.
        assertEquals(0, messageDao.observeAll("ada").first().size)
    }

    @Test
    fun queuedOfflineMarksSentWithDeliveredFalse() = runBlocking {
        val offline = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> Triple(7L, false, emptyList()) },
        )
        val row = offline.queueLocal("n1", "ada", "queued")
        offline.fireNow(row.clientMsgId)
        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals(OutboxState.QUEUED_OFFLINE, stored.state)
        assertEquals(7L, stored.sentSeq)
        assertEquals(false, stored.sentDelivered)
    }

    // ---------------------------------------------------------------------------------
    // Regression: cold start must never send a message the user could still withdraw.
    // Before this, resumeOnStart() forced every LOCAL_PENDING row straight to SENDING, so a
    // process death (routine on Android) silently sent buffered messages and closed the window.
    // ---------------------------------------------------------------------------------

    @Test
    fun resumeOnStartLeavesARowInsideItsWindowPending() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "still withdrawable")
        assertTrue(row.withdrawAtMs!! > System.currentTimeMillis())

        manager.resumeOnStart()

        assertTrue("nothing may be sent while the window is open", sentCalls.isEmpty())
        assertEquals(OutboxState.LOCAL_PENDING, outboxDao.byId(row.clientMsgId)!!.state)
        // And it is still withdrawable afterwards, which is the promise §11.10 makes.
        assertNotNull(manager.withdraw(row.clientMsgId))
    }

    @Test
    fun resumeOnStartSendsRowsWhoseWindowElapsed() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "window passed")
        outboxDao.upsert(row.copy(withdrawAtMs = System.currentTimeMillis() - 1))

        manager.resumeOnStart()

        assertEquals(1, sentCalls.size)
        assertEquals(OutboxState.SENT, outboxDao.byId(row.clientMsgId)!!.state)
    }

    @Test
    fun resumeOnStartRetriesRowsStrandedInSending() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "died mid POST")
        outboxDao.upsert(row.copy(state = OutboxState.SENDING, withdrawAtMs = null))

        manager.resumeOnStart()

        assertEquals("the gateway dedupes on msg_id, so a retried row is safe", 1, sentCalls.size)
        assertEquals(OutboxState.SENT, outboxDao.byId(row.clientMsgId)!!.state)
    }

    // ---------------------------------------------------------------------------------
    // Regression: retries need a backoff, and a permanent rejection must not loop forever.
    // ---------------------------------------------------------------------------------

    @Test
    fun transientFailureSchedulesBackoffInsteadOfRetryingEveryTick() = runBlocking {
        val flaky = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> throw GatewayException("boom") },
            graceMsProvider = { 0L },
        )
        val row = flaky.queueLocal("n1", "ada", "retry me")
        val stored = outboxDao.byId(row.clientMsgId)!!

        assertEquals(OutboxState.FAILED_RETRYABLE, stored.state)
        assertNotNull("a retry needs a due time", stored.nextAttemptAtMs)
        val now = System.currentTimeMillis()
        assertTrue("backoff must be in the future", stored.nextAttemptAtMs!! > now)

        // Not eligible on this tick...
        assertTrue(
            outboxDao.listReady(
                OutboxState.LOCAL_PENDING, OutboxState.FAILED_RETRYABLE, OutboxState.QUEUED_OFFLINE, now,
            ).isEmpty()
        )
        // ...but eligible once the backoff has elapsed.
        assertEquals(
            1,
            outboxDao.listReady(
                OutboxState.LOCAL_PENDING, OutboxState.FAILED_RETRYABLE, OutboxState.QUEUED_OFFLINE,
                stored.nextAttemptAtMs!! + 1,
            ).size,
        )
    }

    @Test
    fun permanentHttpFailureIsTerminalAndNeverRetried() = runBlocking {
        val rejected = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> throw GatewayException("HTTP 401: unauthorized", 401) },
            graceMsProvider = { 0L },
        )
        val row = rejected.queueLocal("n1", "ada", "bad token")
        val stored = outboxDao.byId(row.clientMsgId)!!

        assertEquals(OutboxState.FAILED, stored.state)
        assertNull("terminal failures carry no retry deadline", stored.nextAttemptAtMs)
        assertTrue(
            "a 401 must not be retried ten minutes later",
            outboxDao.listReady(
                OutboxState.LOCAL_PENDING, OutboxState.FAILED_RETRYABLE, OutboxState.QUEUED_OFFLINE,
                System.currentTimeMillis() + 10 * 60_000,
            ).isEmpty(),
        )
    }

    @Test
    fun queuedOfflineIsProbedSlowlyNotEveryTick() = runBlocking {
        val offline = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = kotlinx.coroutines.GlobalScope,
            sendFn = { _, _, _, _, _, _, _, _ -> Triple(7L, false, emptyList()) },
            graceMsProvider = { 0L },
        )
        val row = offline.queueLocal("n1", "ada", "queued")
        val stored = outboxDao.byId(row.clientMsgId)!!

        assertEquals(OutboxState.QUEUED_OFFLINE, stored.state)
        assertTrue(
            "an offline row must not be re-POSTed on every 1s tick",
            stored.nextAttemptAtMs!! - System.currentTimeMillis() > 30_000,
        )
    }

    // ---------------------------------------------------------------------------------
    // Regression: exactly one owner may dispatch a row.
    // ---------------------------------------------------------------------------------

    @Test
    fun onlyTheFirstClaimWinsAndWithdrawLosesToIt() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "single owner")
        val now = System.currentTimeMillis()

        assertEquals(1, outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.LOCAL_PENDING), OutboxState.SENDING, now))
        assertEquals("the second caller must lose the claim", 0, outboxDao.claimForSend(row.clientMsgId, listOf(OutboxState.LOCAL_PENDING), OutboxState.SENDING, now))
        assertNull("the sender owns it now, so withdraw must fail", manager.withdraw(row.clientMsgId))
    }

    @Test
    fun staleSendingRowsAreEligibleForRescue() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "hung POST")
        val now = System.currentTimeMillis()
        outboxDao.upsert(
            row.copy(state = OutboxState.SENDING, withdrawAtMs = null, lastAttemptAtMs = now - 6 * 60_000)
        )
        assertEquals(1, outboxDao.staleSending(OutboxState.SENDING, now - 5 * 60_000).size)
    }

    @Test
    fun draftUpsertAndClear() = runBlocking {
        val draftDao = FakeDraftDao()
        // A fresh drafts table is empty. The key is the (node, profile) pair (crosstalk PR-3):
        // same-named profiles on other nodes have their own draft rows.
        assertNull(draftDao.observe("n1", "ada").first())
        draftDao.upsert(
            DraftEntity(profile = "ada", node = "n1", text = "draft text", updatedAtMs = 1L)
        )
        val d = draftDao.observe("n1", "ada").first()
        assertNotNull(d)
        assertEquals("draft text", d!!.text)
        draftDao.clear("n1", "ada")
        assertNull(draftDao.observe("n1", "ada").first())
        // The other node's same-named chat is untouched.
        draftDao.upsert(
            DraftEntity(profile = "ada", node = "n2", text = "other node", updatedAtMs = 2L)
        )
        draftDao.clear("n1", "ada")
        assertEquals("other node", draftDao.observe("n2", "ada").first()?.text)
    }

    // ---- withdraw keeps the message recoverable (§8-① bug 5, §9-1) -----------------------

    private fun stagedFile(name: String): Pair<java.io.File, StagedAttachment> {
        val f = java.io.File.createTempFile("hl-test-", "-$name")
        f.writeText("x")
        return f to StagedAttachment(f.absolutePath, "sha-$name", name, f.length(), "image/png")
    }

    @Test
    fun withdrawKeepsStagedFilesSoReEditStillHasThePictures() = runBlocking {
        val (file, att) = stagedFile("a.png")
        try {
            val row = manager.queueLocal("n1", "ada", "look", attachments = listOf(att))
            val withdrawn = manager.withdraw(row.clientMsgId)
            assertNotNull("withdraw must report the row it pulled back", withdrawn)
            assertEquals("the attachment travels with the undo", 1,
                cd.hermes.hermeslink.data.OutboxManager.decodeAttachments(withdrawn!!.attachmentsJson).size)
            assertTrue("staged file must survive the withdraw (it is what re-edit restores)",
                file.exists())
        } finally {
            file.delete()
        }
    }

    @Test
    fun undoWithdrawPutsTheRowBackInTheWindow() = runBlocking {
        val (file, att) = stagedFile("b.png")
        try {
            val row = manager.queueLocal("n1", "ada", "back", attachments = listOf(att))
            assertNotNull(manager.withdraw(row.clientMsgId))
            assertTrue(manager.undoWithdraw(row.clientMsgId))
            val stored = outboxDao.byId(row.clientMsgId)!!
            assertEquals(OutboxState.LOCAL_PENDING, stored.state)
            assertTrue("a fresh countdown", (stored.withdrawAtMs ?: 0L) > System.currentTimeMillis())
            assertTrue(file.exists())
        } finally {
            file.delete()
        }
    }

    @Test
    fun discardWithdrawnDropsTheRowAndItsFiles() = runBlocking {
        val (file, att) = stagedFile("c.png")
        val row = manager.queueLocal("n1", "ada", "gone", attachments = listOf(att))
        assertNotNull(manager.withdraw(row.clientMsgId))
        manager.discardWithdrawn(row.clientMsgId)
        assertNull("row is gone once the undo window closed", outboxDao.byId(row.clientMsgId))
        assertFalse("and its staged file is released", file.exists())
    }

    @Test
    fun resumeOnStartPurgesWithdrawnRowsFromADeadProcess() = runBlocking {
        val (file, att) = stagedFile("d.png")
        val row = manager.queueLocal("n1", "ada", "orphan", attachments = listOf(att))
        assertNotNull(manager.withdraw(row.clientMsgId))
        // The process dies inside the undo window; the next start must not keep a tombstone.
        manager.resumeOnStart()
        assertNull(outboxDao.byId(row.clientMsgId))
        assertFalse(file.exists())
    }

    // ---------------------------------------------------------------------------------
    // A-391: ownership + cancellation semantics.
    // ---------------------------------------------------------------------------------

    /**
     * Cancellation is "not finished yet", not a failure (A-391). The old `catch (e: Exception)`
     * swallowed `CancellationException`, counted it as an attempt and (worse) ran the bookkeeping
     * on a coroutine that was already dead — leaving the row in SENDING for the 5-minute stale
     * sweep and, in the owner's field report, restarting the upload from offset 0 every time.
     */
    @Test
    fun cancellationLeavesTheRowResumableAndUnfailed() = runBlocking {
        val cancelled = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = this,
            sendFn = { _, _, _, _, _, _, _, _ ->
                throw kotlinx.coroutines.CancellationException("rememberCoroutineScope left the composition")
            },
            graceMsProvider = { 0L },
        )
        val row = cancelled.queueLocal("n1", "ada", "in flight when the page left")
        val stored = outboxDao.byId(row.clientMsgId)!!

        assertEquals(OutboxState.FAILED_RETRYABLE, stored.state)
        assertNull("a cancellation must not be recorded as an error", stored.lastError)
        assertNotNull("resumable: a retry is scheduled", stored.nextAttemptAtMs)
        assertEquals("cancellation must not consume the failure budget", 0, stored.attemptCount)
    }

    /**
     * A transient failure is retried, but only up to the ceiling — never forever (A-391). The
     * field report was "4 hours, 600+ PUTs, still a spinner"; the completion definition is a
     * reachable, visible terminal state with a manual retry.
     */
    @Test
    fun transientFailureBecomesTerminalAfterTheAttemptCeiling() = runBlocking {
        val row = manager.queueLocal("n1", "ada", "gateway keeps 500ing")
        // Pretend five automatic attempts have already burned through.
        outboxDao.upsert(
            row.copy(
                state = OutboxState.FAILED_RETRYABLE,
                attemptCount = 5,
                nextAttemptAtMs = System.currentTimeMillis() - 1,
            )
        )
        val failing = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = this,
            sendFn = { _, _, _, _, _, _, _, _ -> throw GatewayException("boom") },
        )
        assertTrue(failing.fireNow(row.clientMsgId))

        val stored = outboxDao.byId(row.clientMsgId)!!
        assertEquals(OutboxState.FAILED, stored.state)
        assertNull("terminal failures carry no retry deadline", stored.nextAttemptAtMs)
        assertTrue("the user must be able to see why we stopped", stored.lastError!!.contains("gave up"))
    }

    /**
     * An in-flight attempt must finish even if the coroutine that launched it is cancelled
     * (A-391). This is the mechanism behind "切走页面再回来必须续传而非重传": the current chunk
     * completes and the row reaches its terminal state instead of being torn down mid-PUT.
     */
    @Test
    fun anInFlightAttemptSurvivesItsLauncherBeingCancelled() = runBlocking {
        val started = java.util.concurrent.CountDownLatch(1)
        val proceed = java.util.concurrent.CountDownLatch(1)
        val m = OutboxManager(
            outboxDao = outboxDao,
            messageDao = messageDao,
            scope = this,
            sendFn = { _, profile, _, msgId, _, _, _, _ ->
                started.countDown()
                proceed.await() // block inside the transfer
                sentCalls += profile to msgId
                Triple(1L, true, emptyList())
            },
            graceMsProvider = { DEFAULT_SEND_GRACE_MS },
        )
        // Queue without dispatching (the window is open), then fire from a "page" scope.
        val row = m.queueLocal("n1", "ada", "survives the page")
        val pageScope = kotlinx.coroutines.CoroutineScope(
            kotlinx.coroutines.Job() + kotlinx.coroutines.Dispatchers.Default
        )
        val job = pageScope.launch { m.fireNow(row.clientMsgId) }
        assertTrue("the transfer must have started", started.await(5, java.util.concurrent.TimeUnit.SECONDS))

        job.cancel()      // the page leaves mid-transfer
        proceed.countDown() // let the chunk finish

        // The attempt must complete despite the cancelled launcher.
        val deadline = System.currentTimeMillis() + 5_000
        var stored = outboxDao.byId(row.clientMsgId)
        while ((stored == null || stored.state != OutboxState.SENT) && System.currentTimeMillis() < deadline) {
            kotlinx.coroutines.delay(20)
            stored = outboxDao.byId(row.clientMsgId)
        }
        assertEquals("the in-flight attempt must not be cancelled with the page", OutboxState.SENT, stored!!.state)
        assertEquals(1, sentCalls.size)
        pageScope.cancel()
    }
}

/**
 * The outbox stream belongs to ONE chat. Two nodes both have a `default`, and the screen used to
 * observe `profile` alone — so an unsent message for m1/default rendered as a pending bubble
 * inside node-1/default (owner's crosstalk report, 2026-10-27).
 */
class OutboxChatIsolationTest {
    @Test
    fun `a pending row only reaches the stream of the chat it was queued for`() = runBlocking {
        val dao = FakeOutboxDao()
        val messages = FakeMessageDao()
        val manager = OutboxManager(
            outboxDao = dao,
            messageDao = messages,
            scope = this,
            sendFn = { _, _, _, _, _, _, _, _ -> Triple(1L, true, emptyList()) },
        )
        manager.queueLocal(node = "m1", profile = "default", text = "for m1")
        manager.queueLocal(node = "node-1", profile = "default", text = "for node-1")

        val m1 = dao.observe("m1", "default").first()
        val node-1 = dao.observe("node-1", "default").first()
        assertEquals(listOf("for m1"), m1.map { it.text })
        assertEquals(listOf("for node-1"), node-1.map { it.text })
    }
}

/** Minimal in-memory OutboxDao. Synchronous storage, but coroutine Flow for observation. */
private class FakeOutboxDao : OutboxDao {
    private val store = LinkedHashMap<String, OutboxEntity>()
    // One flow per CHAT (node + profile), mirroring the SQL: a row queued for m1/default must not
    // appear in the stream node-1/default's screen collects.
    private val byChat = mutableMapOf<String, MutableStateFlow<List<OutboxEntity>>>()

    private fun rowsFor(node: String, profile: String) =
        store.values.filter { it.node == node && it.profile == profile }

    private fun flowFor(node: String, profile: String): MutableStateFlow<List<OutboxEntity>> =
        byChat.getOrPut("$node/$profile") { MutableStateFlow(rowsFor(node, profile)) }

    private fun push(node: String, profile: String) {
        byChat["$node/$profile"]?.value = rowsFor(node, profile)
    }

    override fun observe(node: String, profile: String): Flow<List<OutboxEntity>> =
        flowFor(node, profile).asStateFlow()

    /** 设置页的「发送队列」用；测试里按创建时间倒序给一份快照足够。 */
    override fun observeAll(): Flow<List<OutboxEntity>> =
        kotlinx.coroutines.flow.flowOf(store.values.sortedByDescending { it.createdAtMs })

    override suspend fun byId(id: String): OutboxEntity? = store[id]

    override suspend fun listByStates(states: List<String>): List<OutboxEntity> =
        store.values.filter { it.state in states }

    /**
     * Mirrors the real SQL: a pending row is due only once its window has elapsed (a null
     * deadline is NOT due), retryable/queued rows are due once their backoff has elapsed.
     */
    override suspend fun listReady(
        pendingState: String,
        retryState: String,
        queuedState: String,
        nowMs: Long,
    ): List<OutboxEntity> =
        store.values.filter { row ->
            when (row.state) {
                pendingState -> row.withdrawAtMs != null && row.withdrawAtMs!! <= nowMs
                retryState, queuedState ->
                    row.nextAttemptAtMs == null || row.nextAttemptAtMs!! <= nowMs
                else -> false
            }
        }.sortedBy { it.createdAtMs }

    override suspend fun upsert(row: OutboxEntity) {
        store[row.clientMsgId] = row
        push(row.node, row.profile)
    }

    override suspend fun update(row: OutboxEntity) = upsert(row)

    override suspend fun deleteById(id: String) {
        val removed = store.remove(id) ?: return
        push(removed.node, removed.profile)
    }

    override suspend fun clearConversation(node: String, profile: String) {
        store.values.removeAll { it.node == node && it.profile == profile }
        push(node, profile)
    }

    override suspend fun deleteStaleSent(profile: String, beforeMs: Long) {
        store.values.removeAll { it.profile == profile && it.state == OutboxState.SENT && it.createdAtMs < beforeMs }
        // Terminal-row housekeeping is profile-wide by design (SENT rows are already on the server).
        byChat.keys.filter { it.endsWith("/$profile") }.forEach { k ->
            val (n, pr) = k.split("/", limit = 2)
            push(n, pr)
        }
    }

    override suspend fun deleteAllSent(profile: String) {
        store.values.removeAll { it.profile == profile && it.state == OutboxState.SENT }
        byChat.keys.filter { it.endsWith("/$profile") }.forEach { k ->
            val (n, pr) = k.split("/", limit = 2)
            push(n, pr)
        }
    }

    override suspend fun setState(id: String, state: String, nowMs: Long) {
        val row = store[id] ?: return
        store[id] = row.copy(state = state, lastAttemptAtMs = nowMs)
        push(row.node, row.profile)
    }

    override suspend fun transitionIf(id: String, fromState: String, toState: String, nowMs: Long): Int {
        val row = store[id] ?: return 0
        if (row.state != fromState) return 0
        store[id] = row.copy(state = toState, lastAttemptAtMs = nowMs)
        push(row.node, row.profile)
        return 1
    }

    /** Returns 1 exactly once per row per from-state — that is the whole point of the claim. */
    override suspend fun claimForSend(
        id: String,
        fromStates: List<String>,
        toState: String,
        nowMs: Long,
    ): Int {
        val row = store[id] ?: return 0
        if (row.state !in fromStates) return 0
        store[id] = row.copy(state = toState, withdrawAtMs = null, lastAttemptAtMs = nowMs)
        push(row.node, row.profile)
        return 1
    }

    override suspend fun byState(state: String): List<OutboxEntity> =
        store.values.filter { it.state == state }

    override suspend fun staleSending(state: String, staleBeforeMs: Long): List<OutboxEntity> =
        store.values.filter {
            it.state == state && (it.lastAttemptAtMs == null || it.lastAttemptAtMs!! <= staleBeforeMs)
        }

    fun clear() {
        store.clear()
        byChat.values.forEach { it.value = emptyList() }
    }
}

private class FakeMessageDao : MessageDao {
    private val rows = mutableListOf<MessageEntity>()
    private val byProfile = mutableMapOf<String, MutableStateFlow<List<MessageEntity>>>()

    private fun flowFor(profile: String): MutableStateFlow<List<MessageEntity>> =
        byProfile.getOrPut(profile) { MutableStateFlow(rows.filter { it.profile == profile }) }

    /** Mirrors the SQL COALESCE: a null incoming stamp never clears an existing one. */
    override suspend fun stampReceipt(
        node: String,
        profile: String,
        seq: Long,
        deliveredAt: String?,
        agentReadAt: String?,
    ): Int {
        var n = 0
        for (i in rows.indices) {
            val r = rows[i]
            if (r.node != node || r.profile != profile || r.seq != seq) continue
            rows[i] = r.copy(
                deliveredAt = deliveredAt ?: r.deliveredAt,
                agentReadAt = agentReadAt ?: r.agentReadAt,
            )
            n++
        }
        return n
    }

    /** Mirrors json_patch: merge the patch's keys into metaJson, leaving the body and other keys intact. */
    override suspend fun stampCardMeta(node: String, profile: String, seq: Long, patch: String): Int {
        var n = 0
        val p = JSONObject(patch)
        for (i in rows.indices) {
            val r = rows[i]
            if (r.node != node || r.profile != profile || r.seq != seq) continue
            val merged = JSONObject(r.metaJson ?: "{}").apply {
                p.keys().forEach { k -> put(k, p.get(k)) }
            }
            rows[i] = r.copy(metaJson = merged.toString())
            n++
        }
        if (n > 0) byProfile[profile]?.value = rows.filter { it.profile == profile }
        return n
    }

    override suspend fun receiptsFor(node: String, profile: String, seqs: List<Long>): List<ReceiptRow> =
        rows.filter { it.node == node && it.profile == profile && it.seq in seqs }
            .map { ReceiptRow(it.seq, it.deliveredAt, it.agentReadAt) }

    override fun observeSince(profile: String, sinceSeq: Long): Flow<List<MessageEntity>> =
        flowFor(profile).asStateFlow()

    override fun pagingByProfile(profile: String): androidx.paging.PagingSource<Int, MessageEntity> =
        throw UnsupportedOperationException("the outbox manager never pages history")

    override fun observeAll(profile: String): Flow<List<MessageEntity>> = flowFor(profile).asStateFlow()

    override suspend fun listByProfile(profile: String): List<MessageEntity> =
        rows.filter { it.profile == profile }.sortedBy { it.seq }

    override suspend fun listByConversation(node: String, profile: String): List<MessageEntity> =
        rows.filter { it.node == node && it.profile == profile }.sortedBy { it.seq }

    // 性能探针要按会话数行（PerfProbe 的 store 指标）；假 DAO 少这一条会让整个测试源集编译失败。
    override suspend fun countByConversation(node: String, profile: String): Int =
        rows.count { it.node == node && it.profile == profile }

    override suspend fun recentByConversation(node: String, profile: String, limit: Int): List<MessageEntity> =
        rows.filter { it.node == node && it.profile == profile }.sortedByDescending { it.seq }.take(limit)

    // 队列页的本地来源（A-279b）；假 DAO 少这一条会让整个测试源集编译失败。
    override suspend fun interactiveCards(): List<MessageEntity> =
        rows.filter { it.kind == "approval" || it.kind == "card" }.sortedByDescending { it.seq }

    override suspend fun lastRowPerChat(): List<MessageEntity> =
        rows.groupBy { it.node to it.profile }.values
            .mapNotNull { g -> g.maxByOrNull { it.seq } }
            .sortedByDescending { it.seq }

    override suspend fun maxSeq(profile: String): Long =
        rows.filter { it.profile == profile }.maxOfOrNull { it.seq } ?: 0L

    override suspend fun maxSeqOf(node: String, profile: String): Long =
        rows.filter { it.node == node && it.profile == profile }.maxOfOrNull { it.seq } ?: 0L

    override suspend fun maxSeqAll(): Long = rows.maxOfOrNull { it.seq } ?: 0L

    override suspend fun countFromAgentAfter(profile: String, readSeq: Long): Int =
        rows.count {
            it.profile == profile && it.direction == "node" && it.seq > readSeq && it.kind != "stream"
        }

    override suspend fun countFromAgentAfterNode(node: String, profile: String, readSeq: Long): Int =
        rows.count {
            it.node == node && it.profile == profile && it.direction == "node" &&
                it.seq > readSeq && it.kind != "stream"
        }

    /** REPLACE semantics: an approval card may be rewritten (resolved_choice). */
    override suspend fun upsert(message: MessageEntity): Long {
        rows.removeAll { it.profile == message.profile && it.seq == message.seq && it.node == message.node }
        rows.add(message)
        byProfile[message.profile]?.value = rows.filter { it.profile == message.profile }
        return message.seq
    }

    override suspend fun upsertAll(messages: List<MessageEntity>) {
        messages.forEach { upsert(it) }
    }

    override suspend fun insert(message: MessageEntity): Long {
        // Idempotent on the (node, profile, seq) primary key — IGNORE strategy.
        val exists = rows.any { it.profile == message.profile && it.seq == message.seq && it.node == message.node }
        if (exists) return -1L
        rows.add(message)
        byProfile[message.profile]?.value = rows.filter { it.profile == message.profile }
        return message.seq
    }

    override suspend fun clearConversation(node: String, profile: String) {
        rows.removeAll { it.node == node && it.profile == profile }
        byProfile[profile]?.value = rows.filter { it.profile == profile }
    }

    fun clear() {
        rows.clear()
        byProfile.values.forEach { it.value = emptyList() }
    }
}

private class FakeDraftDao : DraftDao {
    private val rows = mutableMapOf<Pair<String, String>, DraftEntity>()
    private val flows = mutableMapOf<Pair<String, String>, MutableStateFlow<DraftEntity?>>()

    private fun key(node: String, profile: String) = node to profile

    private fun flowFor(node: String, profile: String): MutableStateFlow<DraftEntity?> =
        flows.getOrPut(key(node, profile)) { MutableStateFlow(rows[key(node, profile)]) }

    override fun observe(node: String, profile: String): Flow<DraftEntity?> =
        flowFor(node, profile).asStateFlow()

    override suspend fun upsert(draft: DraftEntity) {
        rows[draft.node to draft.profile] = draft
        flows[draft.node to draft.profile]?.value = draft
    }

    override suspend fun clear(node: String, profile: String) {
        rows.remove(key(node, profile))
        flows[key(node, profile)]?.value = null
    }
}
