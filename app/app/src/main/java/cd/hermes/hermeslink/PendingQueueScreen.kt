package cd.hermes.hermeslink

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import cd.hermes.hermeslink.ui.ChipTone
import cd.hermes.hermeslink.ui.EmptyState
import cd.hermes.hermeslink.ui.StateChip
import cd.hermes.hermeslink.ui.Ux

/** How long the queue page waits between re-fetches while the badge says work is waiting but no row has arrived. */
private const val QUEUE_RETRY_MS = 2_000L

/**
 * True while the queue page must keep re-fetching: the chat list says cards are waiting (`behind`)
 * but the page still holds no rows.
 *
 * Both numbers come from ONE server predicate (`/api/v1/contacts`'s `pending_approvals` vs
 * `/api/v1/pending`), so this disagreement can only mean the queue fetch did not land — the exact
 * state [PendingQueueScreen] renders as "Loading the queue" and, before A-279, never acted on.
 * Pure so the retry decision is unit-tested without a device.
 */
internal fun queueRowsMissing(behind: Boolean, rowCount: Int): Boolean = behind && rowCount == 0

/**
 * The client-side mirror of the server's one "pending" predicate (`store.pending_cards` and
 * `contacts.pending_approvals`): an approval/choice card still needs a decision when it is not
 * soft-deleted, not resolved (resolution is a one-way door — see [CardState]), and its
 * node-published deadline has not passed.
 *
 * The queue page applies this to the rows it already holds on disk, so the same fact the server
 * would answer with is available without a REST round-trip (A-279b). Pure, so the rule is unit
 * tested without a device.
 */
internal fun cachedCardIsPending(kind: String, meta: org.json.JSONObject?, nowMs: Long): Boolean {
    if (kind != "approval" && kind != "card") return false
    if (meta == null) return false
    if (meta.optBoolean("deleted", false)) return false
    if (CardState.isResolved(meta)) return false
    // `expires_at_ms` travels as a JSON number; absent means "no deadline" (chooser cards), which
    // the server keeps pending too. A past deadline excludes the row exactly like the server.
    val expiresAtMs = meta.optString("expires_at_ms").toLongOrNull() ?: return true
    return expiresAtMs > nowMs
}

/**
 * Union of the server list and the locally cached cards, keyed by `seq` (the gateway's identity),
 * newest first; a server entry wins a tie.
 *
 * A cache row the server did not return stays in the list. That is deliberate: while a
 * `/api/v1/pending` fetch is in flight or has timed out, an empty result must not erase rows the
 * device can already prove are waiting — the exact "badge says 1, page says Loading" state
 * `device_queue_nav` caught on the 4th consecutive run (A-279b).
 */
internal fun mergePendingItems(
    fromServer: List<GatewayApi.PendingItem>?,
    fromCache: List<GatewayApi.PendingItem>,
): List<GatewayApi.PendingItem> {
    val bySeq = LinkedHashMap<Long, GatewayApi.PendingItem>()
    fromCache.forEach { bySeq[it.seq] = it }
    fromServer?.forEach { bySeq[it.seq] = it }
    return bySeq.values.sortedByDescending { it.seq }
}

/**
 * Fold one decision the gateway just announced into the panel's shared list, keyed by id
 * (G-367 client side / #363). Pure so the live-update rule is pinned by a unit test, not a device.
 *
 * The gateway attaches the row it filed to the ask message's broadcast `meta["decision"]`
 * (`app.py: _decision_event`), the same shape `GET /api/v1/decisions` returns. A re-announce of the
 * same id replaces the row in place (newest wins) instead of listing it twice; a blank id is
 * ignored, so a malformed event can never mint a phantom row.
 */
internal fun upsertDecision(
    rows: List<GatewayApi.DecisionItem>,
    item: GatewayApi.DecisionItem,
): List<GatewayApi.DecisionItem> {
    if (item.id.isBlank()) return rows
    return rows.filterNot { it.id == item.id } + item
}

/**
 * One interactive row (a live `approval`/`card` frame, or a row out of a socket `replay` batch) ->
 * the queue row it stands for, or null when it no longer needs a decision. Pure, so the "does it
 * still belong in the queue" rule is unit-tested without a device ([cachedCardIsPending]).
 *
 * This is the ONE conversion [Link] uses both for live frames and for replayed rows: a card reaches
 * a just-installed app over the replay path (hello/subscribe replay the node's pairs), and feeding
 * the queue from it is what keeps the page off a single `/api/v1/pending` round-trip (A-279c).
 */
internal fun pendingItemFor(
    seq: Long,
    node: String,
    profile: String,
    kind: String,
    text: String,
    meta: org.json.JSONObject?,
    nowMs: Long,
): GatewayApi.PendingItem? {
    if (!cachedCardIsPending(kind, meta, nowMs)) return null
    return GatewayApi.PendingItem(
        seq = seq,
        node = node,
        profile = profile,
        kind = kind,
        text = text,
        labels = cardLabels(meta),
        createdAt = null,
        title = cardTitle(meta, text),
    )
}

/**
 * The one readable line for a pending card (A-363).
 *
 * An exec-approval frame carries an EMPTY `text`: its meaning is `meta.description` (the human
 * sentence) and `meta.command` (the shell line). A chooser card carries `meta.title`. Reading only
 * `text` is why a real approval rendered as a bare card id (`D-…`-looking token) wherever a card
 * had to name itself. First non-blank of title → description → command → body wins.
 */
internal fun cardTitle(meta: org.json.JSONObject?, text: String): String =
    listOf(
        meta?.optString("title").orEmpty(),
        meta?.optString("description").orEmpty(),
        meta?.optString("command").orEmpty(),
        text,
    ).firstOrNull { it.isNotBlank() }?.trim().orEmpty()

/** The option labels one card offers (`meta.options[].label`) — the row's fallback text. */
internal fun cardLabels(meta: org.json.JSONObject?): List<String> {
    val opts = meta?.optJSONArray("options") ?: return emptyList()
    return buildList {
        for (i in 0 until opts.length()) {
            val label = opts.optJSONObject(i)?.optString("label").orEmpty()
            if (label.isNotBlank()) add(label)
        }
    }
}

/**
 * R1: the cross-chat decision queue.
 *
 * Every card that still needs an answer, in one list, newest first — the owner's problem is that a
 * pending approval in one chat is invisible while he is reading another. Tapping a row opens the chat it
 * came from; the card is answered there, in place, because that is where its command output and context
 * live.
 *
 * The count here and the per-chat badge come from ONE server predicate (`/api/v1/pending` and
 * `contacts.pending_approvals`), so they cannot disagree.
 */
@Composable
fun PendingQueueScreen(
    onBack: () -> Unit,
    /** (node, profile) — the order `chat/<node>/<profile>` is routed with; see HomeScreen. */
    onOpenChat: (node: String, profile: String) -> Unit,
) {
    val items = Link.pendingCards.value
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val behind = Link.pendingTotal > 0
    // The rows used to arrive from a SINGLE fetch — at link-up (hello.ack) or when the chat list
    // composed — and nothing re-ran it. When that one fetch did not land, the page showed
    // "Loading the queue" forever while the chip kept counting: it named the failure and did
    // nothing about it (A-279: opening the queue 8 s into a cold start left it stuck, and the
    // run-to-run read was 6/8).
    //
    // Two independent reasons to keep asking, OR-ed (A-279c): the badge disagrees with an empty
    // list (queueRowsMissing), OR no fetch has ANSWERED yet this process (`pendingLoaded`). The
    // second one matters on a cold start: the badge can arrive before the row fetch (it rides the
    // contacts payload) and the first fetch can spend the whole 30 s read timeout, so gating the
    // retry on the badge alone could return before anything landed and leave the page stuck.
    LaunchedEffect(Unit) {
        Diagnostics.note("queue.page", "open rows=${items.size} behind=$behind loaded=${Link.pendingLoaded}")
        // A-391: run the retry loop on the app scope. On the composition scope it was cancelled the
        // moment the page closed, which is what left a failed fetch as
        // `rememberCoroutineScope left the composition`. Rows land in the shared [Link.pendingCards].
        Link.scope.launch {
            Link.refreshPending()
            while (Link.pendingCards.value.isEmpty() &&
                (queueRowsMissing(Link.pendingTotal > 0, 0) || !Link.pendingLoaded)
            ) {
                delay(QUEUE_RETRY_MS)
                Link.refreshPending()
            }
        }
    }
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(Ux.spaceXs),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.back))
            }
            Text(text = stringResource(R.string.queue_title), style = Ux.title, modifier = Modifier.weight(1f))
            if (items.isNotEmpty()) {
                StateChip(text = items.size.toString(), tone = ChipTone.Attention)
            }
        }
        // 丢弃失败内联在队列页这次操作上，不进连接面的 reason（A-272）。
        OpFailures.state[OpFailures.QUEUE_DISMISS]?.let { raw ->
            Text(
                Failures.text(androidx.compose.ui.platform.LocalContext.current, raw)
                    ?: stringResource(R.string.err_generic),
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(horizontal = Ux.spaceMd),
            )
        }
        if (items.isEmpty()) {
            // "Nothing waiting" and "the rows did not load" must not read the same: the badge is derived
            // from the chat list, so a disagreement here means the queue fetch failed, not that the work is done.
            // (The LaunchedEffect above is re-fetching while this is true — `behind` is the same fact.)
            EmptyState(
                title = if (behind) stringResource(R.string.queue_loading_title)
                else stringResource(R.string.queue_empty_title),
                reason = if (behind) stringResource(R.string.queue_loading_reason)
                else stringResource(R.string.queue_empty_reason),
            )
            return@Column
        }
        LazyColumn(Modifier.fillMaxWidth()) {
            items(items, key = { it.seq }) { item ->
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clickable { onOpenChat(item.node, item.profile) }
                        .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceSm),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = item.profile,
                            style = Ux.label,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Text(
                            text = item.text.ifBlank { item.labels.firstOrNull().orEmpty() },
                            style = Ux.body,
                            maxLines = 2,
                        )
                    }
                    StateChip(
                        text = if (item.kind == "approval") {
                            stringResource(R.string.queue_kind_approval)
                        } else {
                            stringResource(R.string.queue_kind_choice)
                        },
                        tone = ChipTone.Attention,
                    )
                    // 丢弃：approval 有节点给的期限，chooser 卡没有——几小时前的选模型卡会永远挂着。
                    // 这个按钮不答复节点，只是把这张卡从队列里收走（owner 2026-11-02）。
                    IconButton(onClick = { scope.launch { Link.dismissPending(item.seq) } }) {
                        Icon(
                            Icons.Filled.Close,
                            contentDescription = stringResource(R.string.queue_dismiss),
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}
