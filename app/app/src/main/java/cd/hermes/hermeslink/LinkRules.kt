package cd.hermes.hermeslink

/*
 * 纯规则层：链接层要遵守的判定，全部是纯函数。
 *
 * 从 Link.kt 尾部原样搬出（原来 3348 行超过体量棘轮上限）。这里没有任何状态、没有 I/O，
 * 因此可以只靠单测验证；Link.kt 里继续持有状态与协程，规则留在这里。
 *
 * 分组的共同点：每一段都对应一次**已经发生过的真实故障**（排序错位、交接路径漂移、
 * 自动发送失控、catch-up 空转重写 200 行、状态提示被当成引用、附件名穿越、签名换到
 * Cloudflare 域导致 18 MB 下载失败）。改这些常数前先读上面的注释。
 */

/**
 * Where a chat row belongs in a newest-first list.
 *
 * Pure so it can be unit-tested without a device: the ordering rule is "how many rows are newer
 * than this one", which equals the index after the row is removed from the list.
 */
internal fun contactInsertIndex(lastSeq: Long, otherLastSeqs: List<Long>): Int =
    otherLastSeqs.count { it > lastSeq }

/**
 * Does a `HANDOFF_READY <path>` reply name a different document than the one this run asked for?
 *
 * A blank path is accepted (the agent sometimes prints the marker alone, and we know the path we
 * requested); a *different* path is not — rotating on it would carry the previous run's document
 * into a fresh session while this run's work is unrecorded.
 */
internal fun handoffPathMismatch(expected: String?, reported: String): Boolean =
    expected != null && reported.isNotBlank() && reported != expected

/**
 * Hard bounds on the automated handoff sequence.
 *
 * The sequence sends messages in the user's name, so every step needs a ceiling — 0.1.60 shipped
 * the wrong-path correction with none, and a model that repeated its stale path produced a
 * 104-message ping-pong in three minutes (2026-10-22 20:05-20:08). These numbers are the guard,
 * not a tuning knob: raising them re-opens that failure.
 */
internal const val HANDOFF_MAX_CORRECTIONS = 2
internal const val HANDOFF_CORRECTION_BACKOFF_MS = 3_000L
/** One instruction + two corrections + /new + /model + resume = 6; 8 leaves a small margin. */
internal const val HANDOFF_MAX_AUTOMATED_SENDS = 8

/** True while this run may still ask the agent to rewrite to the requested path. */
internal fun handoffCorrectionAllowed(attempts: Int): Boolean = attempts <= HANDOFF_MAX_CORRECTIONS

/** True while the automated sequence has budget left. */
internal fun handoffSendAllowed(sent: Int): Boolean = sent < HANDOFF_MAX_AUTOMATED_SENDS

/** Stable identity of a chat row, so one completion line is handled once. */
internal fun handoffRowKey(msgId: String?, seq: Long): String =
    msgId?.takeIf { it.isNotBlank() } ?: "seq:$seq"

/**
 * What the catch-up poll should do when "nothing newer than my cursor" comes back.
 *
 * The old code always re-fetched and re-merged the newest page in that case, so a session that was
 * simply up to date re-wrote 200 identical rows every 10 seconds (seen in the owner's diagnostics:
 * `catchup from=5090 got=200 newest=5090`, repeating for minutes). Deciding from the two numbers
 * makes the no-op explicit and keeps the real heal — a cursor that sits *ahead* of the server.
 */
internal enum class CatchUpFallback { NONE, MERGE_NEWER, REWIND }

internal fun catchUpFallback(cursor: Long, serverNewest: Long): CatchUpFallback = when {
    cursor <= 0L -> CatchUpFallback.NONE
    serverNewest > cursor -> CatchUpFallback.MERGE_NEWER
    serverNewest in 1 until cursor -> CatchUpFallback.REWIND
    else -> CatchUpFallback.NONE
}

/**
 * Runtime notices the agent emits around a turn (redirects, progress ticks, compression banners,
 * self-improvement reviews). They carry a `reply_to` because they arrive inside a turn, but they do
 * not ANSWER anything — rendering that anchor produced quote headers on system messages.
 */
private val STATUS_NOTICE_PREFIXES = listOf("↪ ", "💾 ", "⏳ ", "⚠ ", "🗜️ ", "📦 ", "💤 ", "🔁 ")

internal fun isStatusNotice(text: String?): Boolean {
    val trimmed = text?.trimStart() ?: return false
    return STATUS_NOTICE_PREFIXES.any { trimmed.startsWith(it) }
}

/**
 * The identity a reply travels with.
 *
 * Agent rows often carry no `msg_id` (the plugin only sets one when it has one), so quoting an
 * agent message produced `reply_to = null` and the bubble rendered no quote header at all — the
 * owner's "引用了你刚发的消息，但看不到引用". Every row has a seq, so the seq is the fallback anchor;
 * [rowMatchesAnchor] resolves both forms.
 */
internal fun quoteAnchor(message: Message): String? =
    message.msgId?.takeIf { it.isNotBlank() } ?: "seq:${message.seq}".takeIf { message.seq > 0 }

/** Does this row answer the anchor? Accepts a msg_id and the `seq:<n>` form. */
internal fun rowMatchesAnchor(row: Message, anchor: String?): Boolean {
    if (anchor.isNullOrBlank()) return false
    if (row.msgId != null && row.msgId == anchor) return true
    return anchor == "seq:${row.seq}"
}

/**
 * A filename that is safe to create in our own cache.
 *
 * Attachment names come from the sending side, so they can contain `../`, slashes or control
 * characters. Keep the base name, drop everything that is not printable, never return an empty
 * name, and truncate the stem (not the extension) so a 300-character name still opens.
 */
internal fun sanitizeAttachmentName(raw: String, fallback: String = "attachment"): String {
    val base = raw.replace('\\', '/').split('/').last()
        .filter { !it.isISOControl() && it !in "*?\"<>|:" }
        .trim()
    val cleaned = base.trimStart('.').trim().ifBlank { fallback }
    if (cleaned.length <= 96) return cleaned
    val dot = cleaned.lastIndexOf('.')
    if (dot > 0 && cleaned.length - dot <= 12) {
        val ext = cleaned.substring(dot)
        return cleaned.substring(0, 96 - ext.length) + ext
    }
    return cleaned.take(96)
}

/**
 * Borrow a fresh grant's query onto the URL the caller asked for.
 *
 * The gateway signs onto its public origin, but an APK download deliberately points at the direct
 * endpoint: taking the whole signed URL sent 18 MB through the Cloudflare tunnel and failed there
 * (measured: the tunnel answered 000 for that path while the direct host served all 18563121
 * bytes). Only the signature is new; the origin stays the caller's.
 */
internal fun applyMediaGrant(raw: String, signed: String): String {
    val query = signed.substringAfter('?', "")
    if (query.isEmpty()) return raw
    return raw.substringBefore('?') + "?" + query
}

/** `exp=<epoch>` out of a signed `/m/<id>?exp=…&sig=…` URL. */
private val mediaExpRe = Regex("[?&]exp=(\\d+)")

/**
 * Is the grant already on [raw] still fresh enough to reuse as-is?
 *
 * A message's media URL is signed when it is sent (24 h TTL). When the URL already carries a
 * `sig` and an `exp` at least a minute in the future, reusing it avoids a gateway round-trip:
 * the media may be deliberately pointed at the staging *direct* leg while the API leg (the
 * tunnel) is unreachable, and that round-trip would stall the whole fetch (A-342).
 * Pure, so the rule is unit-tested without a device.
 */
internal fun reusableMediaGrant(raw: String, nowEpochS: Long): Boolean {
    if (!raw.contains("sig=")) return false
    val exp = mediaExpRe.find(raw)?.groupValues?.getOrNull(1)?.toLongOrNull() ?: return false
    return exp - 60 > nowEpochS
}

/**
 * 诊断日志该发给谁。
 *
 * 规则（2026-10-31 定，owner 原话："只有 node-1 才是维护 agent，诊断只该给到它"）：
 *  1. **网关注明的维护 agent** —— 诊断这类"只该有一份"的东西永远归它，与用户当前在看哪个会话无关；
 *  2. 没有声明时，退到"最后打开的那个 (node, profile)"这一对；
 *  3. 两者都没有 → null（调用方提示用户，而不是替人挑一个收件人）。
 *
 * 以前是"第一个在线的 default 会话"，在多节点同名部署里会把诊断发进一条不相干的聊天。
 * 纯函数：不碰 Link 的状态，单测可以直接喂一个联系人列表。
 */
internal fun diagnosticsTarget(
    contacts: List<Contact>,
    maintenanceNode: String,
    openNode: String?,
    openProfile: String?,
    lastChatNode: String?,
    lastChatProfile: String?,
): Pair<String, String>? {
    val maint = maintenanceNode.trim()
    if (maint.isNotBlank()) {
        val candidates = contacts.filter { it.node == maint }
        val pick = candidates.firstOrNull { it.profile == "default" && it.online }
            ?: candidates.firstOrNull { it.profile == "default" }
            ?: candidates.firstOrNull()
        if (pick != null) return pick.node to pick.profile
    }
    val node = if (openProfile != null) openNode else lastChatNode
    val profile = openProfile ?: lastChatProfile
    if (node.isNullOrBlank() || profile.isNullOrBlank()) return null
    return contacts.firstOrNull { it.node == node && it.profile == profile }?.let { it.node to it.profile }
}

/**
 * #70 — where the withdraw/undo snackbar's top edge lands, in px, measured from the top of the
 * chat's content column (below the top bar, after insets).
 *
 * The snackbar host is anchored to the bottom of the messages box, and the composer (reply bar +
 * staging strip + input row) sits below that box — so the box's bottom edge is exactly the
 * composer's top edge. Floating the snackbar in the Scaffold's own `snackbarHost` slot (the old
 * code) anchored it to the Scaffold's bottom instead, which put it on top of the input row and
 * hid it while the hint showed.
 *
 * @param scaffoldHeightPx  the content column's height available to the chat
 * @param inputBarHeightPx  the total height of everything below the messages box (the composer)
 * @param snackbarHeightPx  the snackbar's measured height
 * @return the snackbar's top edge y. The invariant the unit test enforces is
 *         `top + snackbarHeightPx <= scaffoldHeightPx - inputBarHeightPx` — zero overlap.
 */
internal fun snackbarTopEdgeY(
    scaffoldHeightPx: Int,
    inputBarHeightPx: Int,
    snackbarHeightPx: Int,
): Int = scaffoldHeightPx - inputBarHeightPx - snackbarHeightPx

/**
 * Overlap between the snackbar and the input bar, in px. The invariant is `0` (the rectangles
 * share no pixel); a positive value means the snackbar covers part of the composer.
 */
internal fun snackbarInputOverlapPx(
    scaffoldHeightPx: Int,
    inputBarHeightPx: Int,
    snackbarHeightPx: Int,
): Int {
    val composerTop = scaffoldHeightPx - inputBarHeightPx
    val snackbarBottom = snackbarTopEdgeY(scaffoldHeightPx, inputBarHeightPx, snackbarHeightPx) + snackbarHeightPx
    return (snackbarBottom - composerTop).coerceAtLeast(0)
}

/**
 * 聊天状态浮层下沿与 tip 之间固定的 8dp 间距（owner 2026-11-09）。
 *
 * 所有瞬时提示（撤回撤销、交接、发送失败…）都锚在状态浮层下沿 + 8dp，而不是屏幕顶部或
 * 输入栏上方。这个数是版面契约，不是可调手感：`TipPlacementTest` 直接量它。
 */
internal const val TIP_ANCHOR_GAP_DP = 8f

/** tip 与内容区左右边缘的固定留白（12dp）。 */
internal const val TIP_SIDE_INSET_DP = 12f

/** 单位统一为 dp 的矩形，给纯几何断言用（不依赖 Compose 的 Rect）。 */
internal data class LayoutBox(
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float,
) {
    fun intersects(other: LayoutBox): Boolean =
        left < other.right && other.left < right && top < other.bottom && other.top < bottom
}

/**
 * tip（瞬时提示）的顶边 y，单位 dp。
 *
 * 锚点只有一个：状态浮层的下沿 + [TIP_ANCHOR_GAP_DP]。浮层不存在时退化为距顶部
 * [TIP_ANCHOR_GAP_DP]（绝不能用 `overlayBottom + gap` 算出一个负数）。
 *
 * [latestBubble] 是本条提示必须避开的「最新气泡」矩形；它不改变锚点（列表的 contentPadding
 * 已经让出「浮层高 + 8dp」，最新气泡从浮层下方开始），而是交给调用方/单测做相交断言。
 * [composerTopDp] 是输入栏顶边：视口极矮时把 tip 压在它上面，保证输入框永远可见。
 */
internal fun tipTopEdgeY(
    viewportHeightDp: Float,
    overlayBottomDp: Float?,
    latestBubble: LayoutBox?,
    composerTopDp: Float,
    tipHeightDp: Float,
): Float {
    if (viewportHeightDp <= 0f) return 0f
    // `latestBubble` 是断言输入，不是位移输入：锚点由浮层决定，气泡不能把提示推走。
    val anchored = if (overlayBottomDp != null && overlayBottomDp >= 0f) {
        overlayBottomDp + TIP_ANCHOR_GAP_DP
    } else {
        TIP_ANCHOR_GAP_DP
    }
    val ceiling = (composerTopDp - tipHeightDp).coerceAtLeast(TIP_ANCHOR_GAP_DP)
    return anchored.coerceIn(TIP_ANCHOR_GAP_DP, ceiling)
}
