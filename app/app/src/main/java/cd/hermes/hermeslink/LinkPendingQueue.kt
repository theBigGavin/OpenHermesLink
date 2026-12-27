package cd.hermes.hermeslink

import android.util.Log
import cd.hermes.hermeslink.data.HermesDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/*
 * 决策面板（serverDecisions）与待决队列（pendingCards）的抓取/回填，从 Link.kt 搬出来
 * （体量棘轮：Link.kt 只许变小）。
 *
 * 这两块共用同一条服务端 predicate：面板按 profile 拉 [GatewayApi.DecisionItem]，队列拉
 * [GatewayApi.PendingItem]，而队列页的徽标又读 [pendingTotal]（来自联系人清单）。搬走的成员只
 * 借用既有的 `api`、应用上下文（经 `appCtxOrNull()`）、以及 PendingQueueScreen.kt 里的纯函数
 * （`mergePendingItems` / `cachedCardIsPending` / `pendingItemFor` / `cardLabels` / `cardTitle`），
 * 调用点不变（`Link.refreshDecisions()` / `Link.refreshPending()` 等）。
 */

private const val TAG = "HermesLink"

/**
 * Refresh [serverDecisions] for one profile. A failure keeps the last known rows (a stale badge
 * beats one that blinks to 0 on a slow tunnel) and returns the cause so the panel can print its
 * actionable sentence.
 */
suspend fun Link.refreshDecisions(profile: String): Result<List<GatewayApi.DecisionItem>> {
    val client = api ?: return Result.failure(GatewayException("link not configured"))
    return try {
        val list = client.decisions(profile, null)
        onMain { serverDecisions[profile] = list }
        Result.success(list)
    } catch (e: kotlinx.coroutines.CancellationException) {
        // A-391: cancellation is not a fetch failure — rethrow, do not record a fake error.
        throw e
    } catch (e: Exception) {
        Diagnostics.note(
            "decisions.fetch",
            "fail ${e::class.java.simpleName}: ${e.message?.take(70)}",
        )
        Result.failure(e)
    }
}

/**
 * Fold a locally answered decision into [serverDecisions] (A-368): the handle badge reads the
 * same list, so a decide/defer must drop the row there too — otherwise the badge would keep
 * counting a decision the panel has already resolved.
 */
fun Link.markDecisionResolved(profile: String, updated: GatewayApi.DecisionItem) {
    val current = serverDecisions[profile] ?: return
    if (current.none { it.id == updated.id }) return
    serverDecisions[profile] = current.map { if (it.id == updated.id) updated else it }
}

/** Refresh the queue. Cheap enough to call after every catch-up and after any card resolution. */
suspend fun Link.refreshPending() {
    // The cached cards first: the rows already arrived over the socket and are on disk, so this
    // is the one source that cannot fail on a slow tunnel. A-279b measured the fetch itself
    // timing out (`SocketTimeoutException`, 30 s) on the 4th consecutive run while the badge
    // (from the same server predicate) said 1 — the page then sat on "Loading the queue".
    val cached = pendingCardsFromCache()
    val api = api
    if (api == null) {
        Diagnostics.note("queue.fetch", "skip: not linked (cache=${cached.size})")
        onMain { pendingCards.value = mergePendingItems(null, cached) }
        return
    }
    try {
        val items = api.pending()
        markPendingLoaded()
        Diagnostics.note("queue.fetch", "ok ${items.size} cache=${cached.size}")
        onMain { pendingCards.value = mergePendingItems(items, cached) }
    } catch (e: kotlinx.coroutines.CancellationException) {
        // A-391: cancellation is not a fetch failure — rethrow, do not record a fake error.
        throw e
    } catch (e: Exception) {
        // Swallowing this was a mistake: the page said "the queue did not load" and nothing anywhere
        // said why. Every failed fetch now leaves a line the snapshot carries.
        Log.e(TAG, "pending fetch failed: ${e::class.java.simpleName} ${e.message}", e)
        Diagnostics.note("queue.fetch", "fail ${e::class.java.simpleName}: ${e.message?.take(70)} cache=${cached.size}")
        // A failed fetch must not blank a queue the cache can still render: the badge and the
        // rows come from the SAME server predicate, so a non-empty cache is the same fact.
        onMain { pendingCards.value = mergePendingItems(null, cached) }
    }
}

/** The pending cards the device already holds on disk, filtered by the server's own predicate. */
internal suspend fun Link.pendingCardsFromCache(): List<GatewayApi.PendingItem> {
    val ctx = appCtxOrNull() ?: return emptyList()
    val rows = withContext(Dispatchers.IO) {
        runCatching { HermesDatabase.get(ctx).messageDao().interactiveCards() }
            .getOrNull().orEmpty()
    }
    val now = System.currentTimeMillis()
    return rows.mapNotNull { row ->
        val meta = runCatching { row.metaJson?.let { JSONObject(it) } }
            .onFailure { e ->
                Diagnostics.note(
                    "queue.cache",
                    "bad metaJson seq=${row.seq} kind=${row.kind}: ${e.message}",
                )
            }
            .getOrNull()
        if (!cachedCardIsPending(row.kind, meta, now)) return@mapNotNull null
        GatewayApi.PendingItem(
            seq = row.seq,
            node = row.node,
            profile = row.profile,
            kind = row.kind,
            text = row.text,
            labels = cardLabels(meta),
            createdAt = null,
            title = cardTitle(meta, row.text),
        )
    }
}

/**
 * Fold ONE interactive row into the queue: add it when it still needs a decision, drop it (by
 * seq) when it does not. Shared by the live `approval`/`card` frames AND the `replay` batch —
 * a just-installed app first sees a card on the replay path, and that row used to be merged
 * into the CHAT only, leaving the queue page on one `/api/v1/pending` round-trip that a cold
 * link can miss (A-279c: install -r 后首跑卡 Loading).
 */
internal suspend fun Link.applyCardToQueue(
    seq: Long,
    node: String,
    profile: String,
    kind: String,
    text: String,
    meta: JSONObject?,
) {
    if (seq <= 0) return
    val item = pendingItemFor(seq, node, profile, kind, text, meta, System.currentTimeMillis())
    onMain {
        val others = pendingCards.value.filterNot { it.seq == seq }
        pendingCards.value = if (item != null) {
            (others + item).sortedByDescending { it.seq }
        } else {
            others
        }
    }
}

/** Fold one live `approval` / `card` frame into the queue via [applyCardToQueue]. */
internal suspend fun Link.applyCardFrameToQueue(obj: JSONObject) =
    applyCardToQueue(
        seq = obj.optLong("seq"),
        node = obj.optString("node"),
        profile = obj.optString("profile"),
        kind = obj.optString("kind"),
        text = obj.optString("text"),
        meta = obj.optJSONObject("meta"),
    )
