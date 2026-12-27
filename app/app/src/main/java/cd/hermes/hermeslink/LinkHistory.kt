package cd.hermes.hermeslink

import android.util.Log
import cd.hermes.hermeslink.data.HermesDatabase
import cd.hermes.hermeslink.data.MessageMapper
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/*
 * 会话历史的装载 / 追赶 / 重同步，从 Link.kt 搬出来（体量棘轮：Link.kt 只许变小）。
 *
 * 自成一体：这一块只回答"一个聊天窗口怎么把它的消息填满、落后了怎么追、缓存坏了怎么从头拉"。
 * 网络读写全走 `api`，落库走 HermesDatabase，合并进内存列表走 `merge`，其它模块都不碰它。
 * 搬过来的成员只借用既有的 `api` / 应用上下文 / `histories`（经 `messagesFor`），
 * 因此能整体搬走而不改调用点（`Link.seedHistory(...)` / `Link.catchUp(...)` 等）。
 */

private const val TAG = "HermesLink"

/** History page size for catch-up and backfill (the gateway caps `limit` at 500). */
private const val PAGE_SIZE = 200

/**
 * Rows fetched for a COLD open.
 *
 * One page has to paint the screen and a bit more; 200 rows meant 200 bubbles composed before the
 * first frame could settle (measured cold start: 0ms enter → 389ms full page, and the row count was
 * the cost). Anything older is already reached by [loadOlder] with a backward cursor, so this number
 * only trades first-paint cost against one extra fetch when the user scrolls up.
 */
private const val INITIAL_PAGE_SIZE = 60

/** Newest rows re-fetched on every chat open, so mutable columns (receipts, card state) heal. */
private const val TAIL_RECONCILE_SIZE = 40
/** Ceiling on catch-up pages per chat open: 200 x 25 = 5000 messages. */
private const val MAX_CATCHUP_PAGES = 25

suspend fun Link.catchUp(node: String, profile: String) {
    val client = api ?: return
    val local = messagesFor(node, profile)
    val cursor = local.maxOfOrNull { it.seq } ?: 0L
    val page = runCatching { client.messages(node, profile, cursor, limit = PAGE_SIZE) }
        .onFailure { Diagnostics.frameFailed(it) }
        .getOrNull() ?: return
    var rows = page.rows
    if (rows.isEmpty() && cursor > 0L) {
        // The cursor may be *ahead* of the server (rows restored from a backup, a merge that
        // took a bogus seq). The response already carries max_seq precisely so we can decide
        // from it WITHOUT fetching the newest page — the old shape did exactly that on every
        // idle poll and re-downloaded 200 rows each time (the §8-④ storm).
        when (catchUpFallback(cursor, page.maxSeq)) {
            CatchUpFallback.MERGE_NEWER -> {
                // max_seq is ahead but since_seq=cursor returned nothing: adopt the newest page.
                val newestPage = runCatching { client.messages(node, profile, 0, limit = PAGE_SIZE) }
                    .onFailure { Diagnostics.frameFailed(it) }
                    .getOrNull()
                rows = newestPage?.rows.orEmpty().filter { it.seq > cursor }
            }
            CatchUpFallback.REWIND -> {
                // Drop the impossible rows and adopt the page; otherwise the cursor stays
                // ahead forever and this branch re-fetches the same 200 rows every poll
                // (measured in the owner's diagnostics: "catchup from=5090 got=200" every
                // 10s for minutes — the §8-④ storm, one branch away from where it was fixed).
                onMain { local.removeAll { it.seq > page.maxSeq } }
                rows = emptyList()
            }
            CatchUpFallback.NONE -> rows = emptyList()
        }
    }
    Diagnostics.pollOk()
    if (rows.isNotEmpty()) {
        merge(profile, rows)
        val newest = rows.maxByOrNull { it.seq } ?: return
        touchContact(profile, newest.seq, newest.direction, newest.text, newest.at, newest.node)
        DebugLog.add(
            "catchup",
            "profile=$profile from=$cursor got=${rows.size} newest=${newest.seq} " +
                "listNow=${messagesFor(node, profile).size}",
        )
    } else {
        // Empty catch-up is the normal no-op, but it is ALSO the silent failure mode behind
        // "chat stuck on old messages": cursor == server max means nothing fetches, and without
        // this line there is no record that the poll ran at all. Log it with the numbers so a
        // stuck cursor is distinguishable from "no messages yet".
        DebugLog.add(
            "catchup",
            "profile=$profile from=$cursor got=0 maxSeq=${page.maxSeq} " +
                "listNow=${messagesFor(node, profile).size} (no-op)",
        )
    }
}

/**
 * Drop the local message cache and pull it all again.
 *
 * The escape hatch for a cache or a cursor that got into a bad state: the gateway is the source
 * of truth and re-sends on demand, so nothing is lost by throwing the local copy away. Also
 * resets the reconnect cursor, which is the part a user cannot fix by reinstalling without
 * losing settings.
 */
suspend fun Link.resyncAll(): Int {
    val ctx = appCtxOrNull() ?: return 0
    val db = HermesDatabase.get(ctx)
    refreshContacts(force = true)
    // (node, profile) pairs, not names: clearing/reseeding by name alone would wipe and
    // re-pull every same-named chat on the other nodes too (crosstalk PR-3).
    val pairs = contacts.map { it.node to it.profile }.distinct()
    withContext(Dispatchers.IO) {
        for ((node, profile) in pairs) {
            try {
                db.messageDao().clearConversation(node, profile)
            } catch (e: Exception) {
                Log.w(TAG, "clearing $node/$profile failed: ${e.message}")
            }
        }
    }
    // Drop the in-memory lists entirely rather than just clearing them: the histories map is
    // a process-level singleton, and a storm's rows (owner: yesterday's 892 duplicates) lived
    // there long after the server rows were deleted. clearProfile only touches the DB; the
    // stale in-memory tail is what made "重新同步后进聊天还是停在旧消息" persist. Removing the
    // entry forces messagesFor() to hand back a fresh empty list on the next open.
    onMain {
        pairs.forEach { (node, profile) -> histories.remove(chatKey(node, profile)) }
        unreadCounts.clear()
    }
    lastSeenSeq = 0
    for ((node, profile) in pairs) {
        try {
            seedHistory(node, profile)
        } catch (e: Exception) {
            Log.w(TAG, "reseed $node/$profile failed: ${e.message}")
        }
    }
    refreshUnreadCounts()
    return pairs.size
}

/**
 * Prepare a chat that is being opened: drop this profile's SENT outbox rows, synchronously.
 *
 * It deliberately does **not** clear the Room message cache. The open path only calls this when the
 * in-memory list is empty — i.e. on a COLD open — which is exactly when the disk cache is the only
 * thing that can paint the first frame before the network answers. Clearing the conversation there
 * threw that cache away and forced every cold open back onto a REST round trip: the
 * `device_cold_start_long_chat` gate seeded a chat whose rows were cached during the contact phase
 * (`cache write … n=25`), then the open logged `seed … cached=0` and the first page waited on the
 * network (seededAtMs measured up to 13557 ms against a 2500 ms budget). `loadCachedHistory()` now
 * paints the cache and `seedHistory()` reconciles.
 *
 * Only SENT rows are dropped: a re-open means the authoritative copy is about to (re)load, so
 * keeping them flashed a stale bubble. Live rows (LOCAL_PENDING / SENDING / QUEUED_OFFLINE /
 * FAILED*) are genuinely unsent and must survive.
 */
suspend fun Link.dropSentOutbox(profile: String) {
    withContext(Dispatchers.IO) {
        appCtxOrNull()?.let { ctx ->
            runCatching { HermesDatabase.get(ctx).outboxDao().deleteAllSent(profile) }
        }
    }
}

/**
 * 只读本地缓存并合并进内存（L1）。**不联网**。
 *
 * 从 [seedHistory] 里拆出来的原因：打开会话时先跑这一步就能立刻有内容、立刻锚定位置，
 * 网络对账随后在后台合并。原来它们串在一条链上，跳转要等网络回来才发生 ——
 * 用户看到的是"进去先空一两秒，然后突然滚到底"。
 */
suspend fun Link.loadCachedHistory(node: String, profile: String): Int {
    val cached = withContext(Dispatchers.IO) {
        appCtxOrNull()?.let { HermesDatabase.get(it).messageDao().listByConversation(node, profile) }
    }.orEmpty()
    if (cached.isNotEmpty()) {
        merge(profile, cached.map { MessageMapper.toMessage(it) })
        val missingTs = cached.count { it.createdAtMs <= 0 }
        DebugLog.add(
            "cache",
            "profile=$profile cached=${cached.size} missingTs=$missingTs " +
                "range=${cached.firstOrNull()?.seq ?: "-"}..${cached.lastOrNull()?.seq ?: "-"}",
        )
    }
    return cached.size
}

suspend fun Link.seedHistory(node: String, profile: String, forceFresh: Boolean = false) {
    val client = api ?: return
    val list = messagesFor(node, profile)

    // forceFresh: drop BOTH the in-memory tail and the DB cache before reading. A chat that
    // was open during a server-side purge (owner's 892-message storm) otherwise re-merges the
    // stale DB rows back into memory, the cursor lands on the old tail, and entering the chat
    // shows yesterday's messages (owner: "进聊天停在旧消息"). Clearing both forces a clean
    // cold-start: newest page from the server, nothing of the previous open.
    if (forceFresh) {
        withContext(Dispatchers.IO) {
            appCtxOrNull()?.let { runCatching { HermesDatabase.get(it).messageDao().clearConversation(node, profile) } }
        }
        onMain { list.clear() }
    }

    // 1) L1：本地缓存先上屏（不联网）。
    val cachedCount = loadCachedHistory(node, profile)
    DebugLog.add(
        "seed",
        "profile=$profile forceFresh=$forceFresh cached=$cachedCount memBefore=${list.size}",
    )

    // Reconcile the TAIL from the server — but only when something mutable can actually be
    // missing. Receipts (`delivered_at` / `agent_read_at`) and card state are mutable columns:
    // the cached copy can only be as fresh as the last frame, and the catch-up below asks for
    // rows NEWER than the cursor — which by definition excludes the rows we already hold. That
    // is why ✓✓ fell back to ⏱ after a cold start even though the server had stamped the row
    // (2026-10-27). M-1333: this pass ran UNCONDITIONALLY, so every cached open paid a 40-row
    // download before the first frame settled — on a warm cache every one of those rows is
    // already on screen. The only real gap is a self-sent row whose receipt never landed (the
    // socket was down when it stamped); that is what the tail heals, so ask for it exactly then.
    // Card state is healed by [resyncInteractiveRows] (its meta-check only runs when an
    // unresolved card is on the list), and an empty cache goes through the cold-start page
    // below, which already returns the newest page — a tail fetch there is a duplicate page.
    val needsTail = list.any { it.direction == "app" && it.deliveredAt == null }
    if (needsTail) {
        runCatching {
            val tail = client.messages(node, profile, 0, limit = TAIL_RECONCILE_SIZE).rows
            if (tail.isNotEmpty()) {
                merge(profile, tail)
                DebugLog.add("seed", "profile=$profile tail reconciled n=${tail.size}")
            }
        }.onFailure { DebugLog.add("seed", "profile=$profile tail reconcile failed: ${it.message}") }
    } else {
        DebugLog.add("seed", "profile=$profile tail skipped cached=$cachedCount unsealed=0")
    }

    // 2) Catch up from the highest seq we now hold.
    try {
        var cursor = list.maxOfOrNull { it.seq } ?: 0L
        DebugLog.add(
            "seed",
            "profile=$profile catchup start cursor=$cursor mem=${list.size}",
        )
        if (cursor == 0L) {
            // Nothing cached: one call returns the newest page. Anything older is reached
            // with [loadOlder] — that is what the backward cursor is for.
            val page = client.messages(node, profile, 0, limit = INITIAL_PAGE_SIZE).rows
            merge(profile, page)
            DebugLog.add(
                "seed",
                "profile=$profile cold-start page=${page.size} " +
                    "range=${page.firstOrNull()?.seq ?: "-"}..${page.lastOrNull()?.seq ?: "-"}",
            )
            resyncInteractiveRows(node, profile)
            return
        }
        var pages = 0
        while (pages < MAX_CATCHUP_PAGES) {
            val rows = client.messages(node, profile, cursor, limit = PAGE_SIZE).rows
            if (rows.isEmpty()) {
                DebugLog.add("seed", "profile=$profile catchup done pages=$pages (empty)")
                break
            }
            merge(profile, rows)
            val newest = rows.maxOf { it.seq }
            DebugLog.add(
                "seed",
                "profile=$profile page$pages from=$cursor got=${rows.size} " +
                    "newest=$newest",
            )
            if (rows.size < PAGE_SIZE || newest <= cursor) break
            cursor = newest
            pages++
        }
    } catch (e: kotlinx.coroutines.CancellationException) {
        // A-391: cancellation is not a fetch failure. Rethrow so structured concurrency unwinds
        // cleanly instead of writing a fake "chat.seed.fail" into the diagnostics.
        throw e
    } catch (e: Exception) {
        val message = e.message ?: e::class.java.simpleName
        // 非链路失败：本地缓存已经上屏，抓取失败只落诊断，不进 reason（A-272）。
        Diagnostics.note("chat.seed.fail", message)
    }
    resyncInteractiveRows(node, profile)
}

/**
 * Ask the gateway for the current state of any card this device still shows as unresolved
 * (report F4).
 *
 * Cursors make missed broadcasts permanent: history only returns rows **newer** than what we
 * hold, and a resolution never creates a new row. Without this pass, one missed broadcast
 * means the card is wrong forever — which is exactly "approve it, leave, come back, it is
 * pending again".
 */
private suspend fun Link.resyncInteractiveRows(node: String, profile: String) {
    val client = api ?: return
    val pending = messagesFor(node, profile).filter {
        (it.kind == "approval" || it.kind == "card") && !CardState.isResolved(it.meta)
    }
    if (pending.isEmpty()) return
    val current = runCatching { client.metaCheck(pending.map { it.seq }) }.getOrNull()
        ?: return
    val updates = pending.mapNotNull { msg ->
        val meta = current[msg.seq] ?: return@mapNotNull null
        // Only a resolved server state is interesting; an unresolved answer changes nothing.
        if (!CardState.isResolved(meta)) null else msg.copy(meta = meta)
    }
    if (updates.isNotEmpty()) merge(profile, updates)
}

/**
 * Pull one page *older* than the oldest row on screen. Returns how many rows arrived; fewer
 * than [PAGE_SIZE] means the chat has reached its beginning.
 */
/**
 * 取"包含 [seq] 的那一页"（搜索跳转用）。
 *
 * 跳转以前靠反复 `loadOlder()`：它从**本地最老一条**往前翻，一次失败（网络抖、并发、慢客户端）
 * 就返回 0，调用方只能放弃 —— 扫描负载下实测就是这样停在会话底部。命中 seq 已知，直接请求
 * "seq 之前的一页"是确定的一步，不依赖已经翻到第几页。
 */
suspend fun Link.loadAround(node: String, profile: String, seq: Long): Int {
    val client = api ?: return 0
    return try {
        val rows = client.messages(node, profile, 0, beforeSeq = seq + 1, limit = PAGE_SIZE).rows
        if (rows.isNotEmpty()) merge(profile, rows)
        OpFailures.clear(OpFailures.CHAT_LOAD_OLDER)
        rows.size
    } catch (e: Exception) {
        // 非链路失败：内联在聊天页「加载更早」，不进 reason（A-272）。
        OpFailures.note(OpFailures.CHAT_LOAD_OLDER, e.message ?: e::class.java.simpleName)
        0
    }
}

suspend fun Link.loadOlder(node: String, profile: String): Int {
    val client = api ?: return 0
    val oldest = messagesFor(node, profile).minOfOrNull { it.seq } ?: return 0
    return try {
        val rows = client.messages(node, profile, 0, beforeSeq = oldest, limit = PAGE_SIZE).rows
        if (rows.isNotEmpty()) merge(profile, rows)
        OpFailures.clear(OpFailures.CHAT_LOAD_OLDER)
        rows.size
    } catch (e: Exception) {
        // 非链路失败：内联在聊天页「加载更早」，不进 reason（A-272）。
        OpFailures.note(OpFailures.CHAT_LOAD_OLDER, e.message ?: e::class.java.simpleName)
        0
    }
}
