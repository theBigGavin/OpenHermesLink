package cd.hermes.hermeslink

import cd.hermes.hermeslink.data.OutboxEntity
import cd.hermes.hermeslink.data.OutboxState

/**
 * One row of a chat as it is drawn on screen (report §9-2).
 *
 * The chat used to be two lists stacked: confirmed messages ordered by `seq`, then every local
 * outbox row appended after them. That is why a bubble "moved" the moment it was acknowledged —
 * it jumped from the bottom section into its seq slot — and why a message sent during the undo
 * window could appear *below* an agent reply that was written after it but arrived first (with
 * the delayed-send model the seq is assigned when the window closes).
 *
 * One timeline, keyed by the message's own identity:
 *  * a confirmed row is keyed by `msgId`, so the local row and its server row are the same key
 *    and the bubble is replaced in place, never removed and re-added;
 *  * both sides sort by the moment the message happened — tap time for our messages (carried as
 *    `client_at`), server time for the agent's — with `seq` only as a tie-breaker.
 */
@androidx.compose.runtime.Immutable
internal sealed interface TimelineRow {
    /** Stable identity across the local -> confirmed handover. */
    val key: String

    /** Display key: when the message happened, as the user experienced it. */
    val sortAtMs: Long

    @androidx.compose.runtime.Immutable
    data class Confirmed(val msg: Message, private val idFallback: String? = null) : TimelineRow {
        override val key: String get() = idFallback ?: msg.msgId?.let { "m:$it" } ?: "s:${msg.seq}"
        override val sortAtMs: Long get() = msg.sortAtMs
    }

    /**
     * @param clockOffsetMs server-minus-device clock, so a local row sorts against server-stamped
     *   rows instead of against the phone's (possibly wrong) clock.
     */
    @androidx.compose.runtime.Immutable
    data class Local(val row: OutboxEntity, val clockOffsetMs: Long = 0) : TimelineRow {
        // 服务端回执的 key 是 `m:<msgId>`，而自己发的消息 msgId 就是 client_msg_id。
        // 这里必须用同一套前缀：否则"乐观行 → 回执"交接时 LazyColumn 认为 key 变了，
        // 会销毁旧 item 重建新的 —— 表现就是整块气泡闪一下、图片重载、长文重排。
        // （2026-10-30 owner 实测："聊天窗口有时候会出现整个气泡重新加载的情况"。）
        override val key: String get() = "m:${row.clientMsgId}"
        override val sortAtMs: Long get() = row.createdAtMs + clockOffsetMs
    }

    /**
     * The ephemeral typewriter bubble (§13-④): in-progress agent text that is not a message —
     * no seq, no row, no replay. It sorts by its last chunk (≈ now, so it sits at the tail),
     * and the final message replaces it in place: same tail slot, zero movement.
     */
    @androidx.compose.runtime.Immutable
    data class Stream(
        val anchor: String?,
        val text: String,
        val atMs: Long,
        /** 最终那条消息的 id（网关转发插件的预铸 id）。有它草稿与正式行同 key，就地替换。 */
        val msgId: String? = null,
    ) : TimelineRow {
        // 有 msgId 时用正式行的 key（`m:<id>`）：正式消息到达时 LazyColumn 认为"同一行内容变了"，
        // 不会销毁重建（重建 = 图片重载、长文重排，owner 说的"整个气泡重新加载"）。旧插件不带
        // msgId，则退回按 anchor 的稳定 slot key，行为和以前一致。
        override val key: String get() = msgId?.let { "m:$it" } ?: "stream:${anchor ?: "live"}"
        override val sortAtMs: Long get() = atMs
    }
}

/**
 * A server copy that can actually be drawn on screen.
 *
 * Text alone is not that test: an image-only message legitimately has blank text and carries its
 * picture in [Message.attachments] (or the older `media` URL). Treating it as "nothing to show"
 * kept the local outbox bubble alive beside its server copy, so a picture-only send rendered
 * twice (owner report 2026-10-23). The guard still has to exist — a partial row (cache or parse
 * miss) must not retire a bubble it cannot replace.
 */
internal fun Message.isRenderable(): Boolean =
    text.isNotBlank() || attachments.isNotEmpty() || !media.isNullOrBlank()

/**
 * A confirmation that arrives without text must not blank the sentence the user sent.
 *
 * The server copy of our own message can come back partial (cache/parse miss, a meta-only
 * re-broadcast, or a soft delete that carries `meta` only): its `text` is `""` while the local
 * outbox row still holds exactly what was typed. Handing that empty copy the bubble is how the
 * screen ended up with a bubble in the right place and no words in it (#135, device reading:
 * clickable right-aligned bubble, `text=''`). The confirmation may supply identity/state/time;
 * it must not supply a blank over a non-blank local text.
 */
private fun fillBlankAppText(messages: List<Message>, outbox: List<OutboxEntity>): List<Message> {
    if (outbox.isEmpty()) return messages
    return messages.map { msg ->
        if (msg.direction != "app" || msg.text.isNotBlank()) return@map msg
        val local = outbox.firstOrNull { row ->
            row.text.isNotBlank() &&
                (row.clientMsgId == msg.msgId || (row.sentSeq != null && row.sentSeq == msg.seq))
        } ?: return@map msg
        msg.copy(text = local.text)
    }
}

/**
 * The local outbox rows that still deserve their own bubble.
 *
 * A local row is retired by a server copy of the same message (same `client_msg_id`, or the seq
 * the dispatch got back), but never by a copy that cannot be drawn — that is what keeps a bubble
 * from vanishing into nothing while its server row is still partial.
 *
 * A SENT row whose server copy no longer exists (hard-deleted) must not resurrect from the outbox
 * either: that is how a storm's duplicates re-rendered after the server rows were purged. Freshness
 * is judged against the row's own last attempt — a truly in-flight SENT is seconds old.
 */
internal fun visibleOutboxRows(
    activeOutbox: List<OutboxEntity>,
    serverAppRows: List<Message>,
    nowMs: Long,
): List<OutboxEntity> = activeOutbox.filterNot { row ->
    val byId = serverAppRows.any { it.msgId == row.clientMsgId && it.isRenderable() }
    val bySeq = row.state == OutboxState.SENT && row.sentSeq != null &&
        serverAppRows.any { it.seq == row.sentSeq && it.isRenderable() }
    val staleSent = row.state == OutboxState.SENT && row.sentSeq != null &&
        (nowMs - (row.lastAttemptAtMs ?: row.createdAtMs)) > 60_000L &&
        serverAppRows.none { it.seq == row.sentSeq }
    byId || bySeq || staleSent
}

/**
 * The node re-delivered the same sentence under the same base `msg_id`.
 *
 * The gateway keeps both inserts and only suffixes the id (`<base>:nxxxxxx`), so one sentence
 * arrives as N rows with different `msgId`s — the chat then draws N identical bubbles. Root cause
 * was the plugin reusing the *user's* msg_id for every message of a turn (fixed in
 * `plugin/hermeslink/adapter.py`), but the history rows stay, so both clients fold them for
 * display: same base id + same direction + same text + same media = one row.
 *
 * Same rule as the mac client (`MsgThreads.deduped`). Text alone is NOT the test — two pictures
 * with blank captions are legitimately two messages, so the media signature is part of the key.
 * The **earliest** row wins (lowest seq), which is the one the other client shows too.
 */
internal fun baseMsgId(id: String): String = id.substringBefore(":n")

private fun mediaSignature(m: Message): String {
    val atts = m.attachments.joinToString(",") { "${it.sha256}:${it.uri}" }
    return "${m.media.orEmpty()}\u0001$atts"
}

internal fun dedupeRedelivered(messages: List<Message>): List<Message> {
    if (messages.size < 2) return messages
    val seen = HashSet<String>()
    val out = ArrayList<Message>(messages.size)
    for (m in messages.sortedBy { it.seq }) {
        val id = m.msgId.orEmpty()
        if (id.isEmpty()) {     // no identity to compare: never fold, losing a row is worse
            out.add(m)
            continue
        }
        val key = baseMsgId(id) + "\u0001" + m.direction + "\u0001" + m.text + "\u0001" + mediaSignature(m)
        if (seen.add(key)) out.add(m)
    }
    return out
}

/**
 * Merge server rows and local outbox rows into one chronological list.
 *
 * Rows without any usable timestamp keep their seq order at the end rather than jumping to 1970.
 */
internal fun buildTimeline(
    messages: List<Message>,
    outbox: List<OutboxEntity>,
    clockOffsetMs: Long = 0,
    live: TimelineRow? = null,
    nowMs: Long = System.currentTimeMillis(),
): List<TimelineRow> {
    // 先补文本再去重：空文本的确认行拿到本地行的话之后，才可能与同一条重投行合并；
    // 也才会被 isRenderable() 认成"能画"，从而真正接替本地行（而不是把句子留在本地行里藏起来）。
    val messages = dedupeRedelivered(fillBlankAppText(messages, outbox))
    // 本地行只能被**能画出来的服务端副本**顶掉，而且配对身份不止 msg_id：自己发的行在服务端
    // 落库后 msg_id 可能不是 client_msg_id（重投会加 `:nxxxxxx` 后缀），`sentSeq` 才是两个
    // 客户端都认的回执。两个判据缺一，就会出现「本地行被删、确认行没顶上」——回执到达后刚发的
    // 那条从时间线上消失（#135，设备实测 sent_nodes=0）。这层必须与 visibleOutboxRows 同一套规则。
    val serverAppRows = messages.filter { it.direction == "app" }
    val renderableAppRows = serverAppRows.filter { it.isRenderable() }
    val surviving = visibleOutboxRows(outbox, serverAppRows, nowMs)
    val survivingIds = surviving.mapTo(HashSet()) { it.clientMsgId }
    // 确认行走本地行的 key：LazyColumn 才会把它当"同一行内容变了"而原地替换。key 一变就是
    // 删旧行 + 插新行，新行可能落在视口外（反序布局里 index 0 在底部），看上去就是消息消失。
    val localKeyBySeq = HashMap<Long, String>()
    outbox.forEach { row ->
        val copy = renderableAppRows.firstOrNull {
            it.msgId == row.clientMsgId || (row.sentSeq != null && it.seq == row.sentSeq)
        } ?: return@forEach
        localKeyBySeq[copy.seq] = "m:${row.clientMsgId}"
    }
    // 本地行还在（确认行画不出来）时，那条空白确认行不能占位：否则屏幕上是一条空气泡 + 本地行，
    // 而空气泡会吞掉刚发的那句话的位置。软删除是例外 —— 它的占位符本来就是空文本。
    val shadowedByLocal = surviving.mapNotNullTo(HashSet()) { row ->
        messages.firstOrNull {
            it.direction == "app" && !it.deleted && it.seq > 0 &&
                (it.msgId == row.clientMsgId || (row.sentSeq != null && it.seq == row.sentSeq))
        }?.takeIf { !it.isRenderable() }?.seq
    }
    val rows = ArrayList<TimelineRow>(messages.size + surviving.size + 1)
    // A msg_id is meant to be unique, but the history contains rows whose id never got set — and
    // the wire sent JSON null, which `optString` turns into the string "null" (see Wire.id).
    // LazyColumn keys must be unique or the chat screen crashes with "Key was already used"
    // (measured on the emulator). Duplicates fall back to the seq, which always is unique.
    val idCounts = messages.mapNotNull { it.msgId }.groupingBy { it }.eachCount()
    messages.forEach { msg ->
        if (msg.seq in shadowedByLocal) return@forEach
        val id = msg.msgId
        val fallback = localKeyBySeq[msg.seq]
            ?: if (id != null && (idCounts[id] ?: 0) > 1) "s:${msg.seq}" else null
        rows.add(TimelineRow.Confirmed(msg, fallback))
    }
    // 服务端已经有同一条消息（同一个 client_msg_id，或回执里的 seq）时，本机行不再单独占一行：
    // key 统一之后两者同名，同时存在会让 LazyColumn 撞 key。
    outbox.forEach { row ->
        if (row.clientMsgId in survivingIds) rows.add(TimelineRow.Local(row, clockOffsetMs))
    }
    if (live != null) rows.add(live)
    val sorted = rows.sortedWith(
        compareBy<TimelineRow>(
            // A row whose timestamp could not be parsed must NOT sort to the end. Sorting it last
            // parks it at the bottom of the chat, where the auto-scroll lands — the owner's new
            // bubble was pushed above two of my messages that had no timestamp. Unknown times sort
            // first (into the history area) instead.
            { if (it.sortAtMs > 0) it.sortAtMs else Long.MIN_VALUE },
            { (it as? TimelineRow.Confirmed)?.msg?.seq ?: Long.MAX_VALUE },
        )
    )
    return replyAfterParent(sorted)
}

/**
 * A reply never renders above the message it answers.
 *
 * Timestamps cannot guarantee that: the gateway stamped "♻ Restarting gateway…" 333 ms EARLIER than
 * the tap it answers (measured: sort keys 1792820735643 vs 1792820735976), so a pure time sort put
 * the reply above the `/restart` bubble it quotes — the owner saw the answer before the question
 * twice. `reply_to` is the authoritative statement about order among these two rows, so it wins over
 * both the clock and the seq.
 */
internal fun replyAfterParent(rows: List<TimelineRow>): List<TimelineRow> {
    val out = ArrayList(rows)
    // Repeat until stable: moving one reply can expose another (a chain answers a chain), and the
    // parent of a reply is often LATER in the time-sorted list than the reply itself — the case that
    // produced the bug, so a single forward pass finds nothing to do.
    var moved = true
    var passes = 0
    while (moved && passes++ < 50) {
        moved = false
        for (i in out.indices) {
            val parentId = (out[i] as? TimelineRow.Confirmed)?.msg?.replyTo ?: continue
            val parentIndex = out.indexOfFirst { candidate ->
                (candidate as? TimelineRow.Confirmed)?.msg?.msgId == parentId
            }
            if (parentIndex > i) {
                val row = out.removeAt(i)
                // After the removal the parent sits one slot earlier, so inserting AT parentIndex
                // puts the reply directly after it.
                out.add(parentIndex, row)
                moved = true
                break
            }
        }
    }
    return out
}

/**
 * The snapshot a forward actually sends (§13-① B).
 *
 * A forward is not a re-send: the target must receive the original text *exactly*, plus one marker
 * line naming where it came from, so a human reader is not misled about who wrote it. The marker is
 * a parameter rather than a literal because the UI owns the wording (and its translation) — the
 * pure part is only "one line, then the original untouched, and an empty original sends the marker
 * alone rather than a blank message the gateway would drop".
 */
internal fun forwardedText(text: String, fromLabel: String, markerFormat: String): String {
    val marker = markerFormat.format(fromLabel)
    val body = text.trimEnd()
    return if (body.isEmpty()) marker else marker + "\n" + body
}

/**
 * Where a forward may go: every other chat, never the (node, profile) it came from.
 *
 * Forwarding "to the same chat" is a no-op the user cannot tell apart from a failed send. The
 * source must be excluded by the full chat identity: comparing only the profile name also hides
 * every other node's `default`, leaving only profiles like `syslog` (issue #111).
 */
internal fun forwardTargets(contacts: List<Contact>, fromNode: String, fromProfile: String): List<Contact> =
    contacts.filterNot { it.node == fromNode && it.profile == fromProfile }

/**
 * Attachments as the bubble must draw them, including the legacy single-`media` shape.
 *
 * A node running protocol v1 sends `media`, not `attachments`. Two ways to render it were measured:
 * the dedicated legacy branch produced nothing on screen (a 120x90 magenta picture, zero magenta
 * pixels), while synthesising one attachment and drawing it through the image branch renders it. So
 * the v1 field is normalised here instead of getting its own code path.
 */
internal fun drawnAttachments(attachments: List<AttachmentRef>, mediaUrl: String?): List<AttachmentRef> =
    if (attachments.isNotEmpty()) attachments
    else mediaUrl?.takeIf { it.isNotBlank() }?.let {
        // `/m/<id>` carries no suffix, so the type cannot be read off the URL; `media` only ever held
        // pictures, and without a mime the bubble drew a FILE chip with the media id instead.
        val ext = it.substringBefore('?').lowercase().substringAfterLast('.', "")
        val mime = when (ext) {
            "png" -> "image/png"
            "jpg", "jpeg" -> "image/jpeg"
            "webp" -> "image/webp"
            "gif" -> "image/gif"
            else -> "image/*"
        }
        listOf(AttachmentRef(uri = it, sha256 = "", mime = mime))
    } ?: emptyList()

/**
 * Is the published debug build something this install should offer?
 *
 * Two channels are published with the SAME versionCode so they can replace each other without an
 * uninstall. That makes a bare code comparison wrong in one direction: a debug build whose code equals
 * the published debug channel is ALREADY that build, and prompting "install" is a prompt to install
 * itself (owner: "当前版本和服务器版本一致，还提示 安装？"). A release build with the same code is a
 * different build, so the switch stays on offer.
 */
internal fun debugChannelInstallable(uiDebug: Boolean, runningCode: Int, channelCode: Int): Boolean {
    if (channelCode <= 0) return false
    // On a debug build the same code IS this build (never offer it); a newer one is an upgrade.
    // On a release build the same code is a different build, so the switch stays on offer - but an
    // older one would be a downgrade the system refuses, so it is not offered either.
    return if (uiDebug) channelCode > runningCode else channelCode >= runningCode
}
