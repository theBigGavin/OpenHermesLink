package cd.hermes.hermeslink

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.ui.Ux
import kotlinx.coroutines.launch

/** Which slice of the decisions list the top filters ask the server for. */
enum class DecisionFilter(val status: String?) {
    WAITING("pending"),
    ALL(null),
}

/**
 * The one label a decision row (and the queue elsewhere) shows for a status.
 *
 * Pure so the four states are pinned by a unit test instead of being eyeballed on a device.
 * Unknown statuses are returned verbatim: the server may add a state before the app knows it,
 * and a row that prints nothing is worse than one that prints the raw token.
 */
fun decisionActionLabel(status: String, option: String?): String = when (status) {
    "pending" -> "待决策"
    "decided" -> "已决策：" + option.orEmpty()
    "deferred" -> "已延期"
    else -> status
}

/**
 * The decisions the panel can act on in place (决策/延期): real server decisions only.
 *
 * A live approval/choice card ([GatewayApi.DecisionItem.cardKind] != null) is answered in its chat
 * — that is where its command output and context live (see [PendingQueueScreen]) — so its panel row
 * carries only 看上下文. Offering 决策 there would POST to `/decisions/<card id>/decide`, which does
 * not exist for a card and would answer 404.
 */
fun decisionRowTakesAction(item: GatewayApi.DecisionItem): Boolean =
    item.status == "pending" && item.cardKind == null

/**
 * The panel's rows: the server's decisions for this profile PLUS one row per pending
 * approval/choice card the device already knows about (A-363).
 *
 * Why both sources: the server `decisions` table is only ever written by an explicit
 * `POST /api/v1/decisions`, which nothing on the real path calls — an exec-approval or a model
 * picker arrives as a `kind=approval|card` MESSAGE, and that is what the owner is actually waiting
 * on. The panel read only the (always-empty) table, so "one decision never showed up". A card row
 * names itself from its meta ([GatewayApi.PendingItem.title]) and jumps to its message; it is not
 * a decision row, so it takes no 决策/延期 action.
 */
fun decisionPanelRows(
    decisions: List<GatewayApi.DecisionItem>,
    cards: List<GatewayApi.PendingItem>,
    profile: String,
): List<GatewayApi.DecisionItem> =
    decisions + cards.filter { it.profile == profile }.map { card ->
        GatewayApi.DecisionItem(
            id = "card-" + card.seq,
            title = card.title.ifBlank { card.text }.ifBlank { card.labels.firstOrNull().orEmpty() },
            status = "pending",
            recommendation = null,
            waitingMs = 0L,
            decidedOption = null,
            options = card.labels,
            sessionId = null,
            messageSeq = card.seq,
            cardKind = card.kind,
        )
    }

/**
 * Fold the rows the user just answered locally into the list (A-363b).
 *
 * A decide/defer must be visible the instant it is tapped. The gateway round-trip can take tens of
 * seconds on a degraded link — measured on the devbox target: the server recorded the choice in ~2s
 * while the row sat in 待决策 for 26s (the panel only updated when the HTTP response finally landed).
 * [overrides] holds the row the user's tap produced, keyed by id, so a later page load carrying the
 * server's older `pending` status cannot undo it. With [onlyPending] the 待决策 tab also drops a row
 * the override has already resolved. Pure so the rule is pinned by a unit test, not the device.
 */
fun overrideResolvedRows(
    rows: List<GatewayApi.DecisionItem>,
    overrides: Map<String, GatewayApi.DecisionItem>,
    onlyPending: Boolean,
): List<GatewayApi.DecisionItem> {
    val merged = rows.map { overrides[it.id] ?: it }
    return if (onlyPending) merged.filter { it.status == "pending" } else merged
}

/**
 * The rows the 待决策 view shows, from whatever the server and the device currently know (A-368).
 *
 * One function so the panel's 待决策 tab and the handle badge can never disagree: both fold the
 * server's decisions and the live pending cards through the same merge, then keep the still-pending
 * rows. [overrides] carries the rows the user just answered locally; the badge passes none, because
 * the handle is only on screen while the panel is closed.
 */
fun pendingDecisionPanelRows(
    decisions: List<GatewayApi.DecisionItem>,
    cards: List<GatewayApi.PendingItem>,
    overrides: Map<String, GatewayApi.DecisionItem>,
    profile: String,
): List<GatewayApi.DecisionItem> =
    overrideResolvedRows(
        decisionPanelRows(decisions, cards, profile),
        overrides,
        onlyPending = true,
    )

/**
 * The number drawn on the handle badge: exactly the size of [pendingDecisionPanelRows] (A-368), so
 * "the badge says N" and "the 待决策 list shows N rows" are one fact, not two computations.
 */
fun pendingDecisionCount(
    decisions: List<GatewayApi.DecisionItem>,
    cards: List<GatewayApi.PendingItem>,
    profile: String,
): Int = pendingDecisionPanelRows(decisions, cards, emptyMap(), profile).size

/** 0 pending decisions hides the badge — a bubble reading "0" would be noise (A-368). */
fun decisionBadgeVisible(count: Int): Boolean = count > 0

/**
 * The badge's content description. The device gate (device_decision_panel.py) finds the bubble by
 * this prefix and reads the count off it, so the tag and the number must live on one node (A-368).
 */
fun decisionBadgeDescription(count: Int): String = "待决策气泡 $count"

/** The status label a panel row shows: cards read as 待审批/待选择, decisions by [decisionActionLabel]. */
fun decisionRowLabel(item: GatewayApi.DecisionItem): String = when (item.cardKind) {
    "approval" -> "待审批"
    "card" -> "待选择"
    null -> decisionActionLabel(item.status, item.decidedOption)
    else -> decisionActionLabel(item.status, item.decidedOption)
}

/**
 * A load failure as one sentence a user can act on.
 *
 * A gateway that predates P-1 answers 404 to `/api/v1/decisions`; printing `404: Not Found` there
 * looked like the panel was broken rather than the server being old. Everything else is a retryable
 * read failure, and the panel puts a 重试 button under this sentence.
 */
fun decisionLoadErrorText(statusCode: Int): String =
    if (statusCode == 404) "这个服务端还没有决策接口（版本旧）"
    else "读取失败，点这里重试"

/**
 * The edge handle that opens the decisions panel on both phone and pad. The visible bar stays
 * 8dp, but the touch/semantic target is a full 48dp wide — Android's minimum touch target.
 * The old 24dp box was below that guideline while a gate that measured the visual bar went green.
 * The clickable sits on the 48dp target so the semantic bounds match.
 *
 * A-368: when [pendingCount] is non-zero a bubble over the bar says how many decisions are waiting,
 * so the owner can see there is something to handle without opening the panel. The bubble is a
 * SIBLING of the clickable box, not a child: `clickable` merges descendant semantics, and a badge
 * inside it would fold its count into the handle's `打开决策面板` description (which the device gate
 * reads by equality). A tap on the bubble still lands on the box underneath — a Text consumes no
 * pointer events — which opens the panel at its default 待决 filter.
 */
@Composable
fun DecisionHandle(
    onToggle: () -> Unit,
    /**
     * How many decisions are still pending in this chat (A-368). Computed with the panel's own
     * merge rule ([pendingDecisionCount]); 0 hides the bubble so an idle handle stays a plain bar.
     */
    pendingCount: Int = 0,
    modifier: Modifier = Modifier,
) {
    Box(
        modifier
            .width(48.dp)
            .height(DECISION_HANDLE_HEIGHT_DP.dp),
    ) {
        Box(
            Modifier
                .fillMaxSize()
                .clickable(onClick = onToggle)
                .semantics { contentDescription = "打开决策面板" },
        ) {
            Box(
                Modifier
                    .align(Alignment.CenterEnd)
                    .width(8.dp)
                    .fillMaxHeight()
                    .clip(RoundedCornerShape(topStart = 4.dp, bottomStart = 4.dp))
                    .background(MaterialTheme.colorScheme.onSurface.copy(alpha = 0.35f)),
            )
        }
        if (decisionBadgeVisible(pendingCount)) {
            Text(
                text = if (pendingCount > 99) "99+" else pendingCount.toString(),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onError,
                textAlign = TextAlign.Center,
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .defaultMinSize(minWidth = 18.dp, minHeight = 18.dp)
                    .clip(CircleShape)
                    .background(MaterialTheme.colorScheme.error)
                    .padding(horizontal = Ux.space2xs, vertical = Ux.hairline)
                    .semantics { contentDescription = decisionBadgeDescription(pendingCount) },
            )
        }
    }
}

/**
 * The decisions side panel. P-2a listed the rows; P-2b makes each row act: decide in place (choice
 * + optional note), defer, or jump back to the message it came from.
 *
 * Successful writes fold the server's returned row into [items] instead of reloading the page —
 * the item flips to 已决策/已延期 immediately, and leaves the 待决策 tab in the same frame.
 */
@Composable
fun DecisionPanel(
    profile: String,
    onClose: (() -> Unit)? = null,
    /** Scroll the chat to the decision's source message. Null = this host cannot navigate. */
    onJumpToMessage: ((Long) -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    var filter by remember { mutableStateOf(DecisionFilter.WAITING) }
    // A-368: the server's decisions live in Link, shared with the handle badge, so the 待决策 list
    // and the bubble are literally one list (and one merge). All statuses load once; the tabs filter
    // locally, so switching to 全部 no longer costs a round-trip.
    val items = Link.serverDecisions[profile].orEmpty()
    var loading by remember { mutableStateOf(false) }
    // A failed write (decide/defer) shown as a banner over the list it did not change.
    var error by remember { mutableStateOf<String?>(null) }
    // A failed load, already turned into a human sentence. The raw exception/status code is never
    // printed as content: `404: Not Found` on a gateway without P-1 is not something a user can act
    // on, and a bare status code reads like a crash.
    var loadError by remember { mutableStateOf<String?>(null) }
    // Bumping this re-runs the load; that is the 重试 button (no reload of the whole screen).
    var reload by remember { mutableStateOf(0) }
    // Ids whose decide/defer request is still in flight. Its OWN row's buttons stay disabled so a
    // double tap cannot record two choices, but a DIFFERENT row must stay actionable: with the
    // optimistic update (A-363b) a tap resolves its row in the same frame, so answering a second
    // row is a normal next step — the old single-slot guard silently dropped that tap while the
    // first request was still in flight, leaving the second row pending on screen AND on the server.
    var busyIds by remember { mutableStateOf<Set<String>>(emptySet()) }
    // Rows the user answered locally, keyed by id (A-363b): the choice shows the instant it is
    // tapped and a later page load carrying the server's older status cannot undo it. Cleared with
    // the panel, so a fresh open reads the server again. See [overrideResolvedRows].
    var resolved by remember(profile) { mutableStateOf<Map<String, GatewayApi.DecisionItem>>(emptyMap()) }

    LaunchedEffect(profile, reload) {
        loading = true
        error = null
        // A-391: fetch on the app scope so closing the panel cannot cancel the in-flight request
        // (it used to die as `rememberCoroutineScope left the composition`, freezing the error
        // state). The result lands whenever it arrives; a disposed panel simply drops the write.
        Link.scope.launch {
            val err = Link.refreshDecisions(profile).exceptionOrNull()
                ?.let { decisionLoadErrorText((it as? GatewayException)?.statusCode ?: 0) }
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) {
                loadError = err
                loading = false
            }
        }
    }

    // The real approvals/choices the owner is waiting on are cards, not rows in the decisions table
    // (A-363). Pull them once per chat so the panel has something to show even when the server has
    // never produced a D-<n> row; [Link.pendingCards] updates the rows reactively as the fetch lands.
    LaunchedEffect(profile) { Link.refreshPendingInBackground() }

    fun markResolved(updated: GatewayApi.DecisionItem) {
        resolved = resolved + (updated.id to updated)
        // Keep the shared list (which the handle badge reads) in step, so a decision answered here
        // does not keep counting in the bubble once the panel closes (A-368).
        Link.markDecisionResolved(profile, updated)
    }

    // The write must outlive the panel: closing it (or the chat) cancels a composition-bound scope,
    // and the gateway round-trip to staging egresses overseas (measured 3-20 s/request on the devbox
    // target). A cancelled request recorded NOTHING server-side, so a decision the user saw flip
    // would silently stay pending on the server. Link.scope is the app-level scope, so the choice
    // lands even if the panel is dismissed before the response returns.
    fun decide(item: GatewayApi.DecisionItem, option: String, note: String) {
        if (item.id in busyIds) return
        // Show the choice at once; the server response only confirms it (A-363b).
        markResolved(item.copy(status = "decided", decidedOption = option))
        busyIds = busyIds + item.id
        Link.scope.launch {
            val outcome = runCatching { Link.apiOrThrow().decideDecision(item.id, option, note) }
            Link.onMain {
                outcome.fold(
                    onSuccess = { updated -> if (updated != null) markResolved(updated) },
                    // Revert the optimistic row: it must not claim an answer the server refused.
                    onFailure = { resolved = resolved - item.id; error = "操作失败，请重试" },
                )
                busyIds = busyIds - item.id
            }
        }
    }

    fun defer(item: GatewayApi.DecisionItem) {
        if (item.id in busyIds) return
        markResolved(item.copy(status = "deferred"))
        busyIds = busyIds + item.id
        Link.scope.launch {
            val outcome = runCatching { Link.apiOrThrow().deferDecision(item.id) }
            Link.onMain {
                outcome.fold(
                    onSuccess = { updated -> if (updated != null) markResolved(updated) },
                    onFailure = { resolved = resolved - item.id; error = "操作失败，请重试" },
                )
                busyIds = busyIds - item.id
            }
        }
    }

    // Server decisions + the live pending approvals/choices for THIS chat (A-363), with the rows the
    // user just answered locally folded on top (A-363b). 待决策 is the SAME merge the handle badge
    // counts ([pendingDecisionPanelRows], A-368); 全部 keeps the answered rows with their new label.
    val rows = if (filter == DecisionFilter.WAITING) {
        pendingDecisionPanelRows(items, Link.pendingCards.value, resolved, profile)
    } else {
        overrideResolvedRows(
            decisionPanelRows(items, Link.pendingCards.value, profile),
            resolved,
            onlyPending = false,
        )
    }

    // A-384: the panel used to paint `surface` with `tonalElevation = 2dp`, and that tonal overlay
    // (tinted by the accent) made it visibly darker than the list/chat, which draw on the plain page
    // background. It is the same app, so it uses the SAME background colour as the pages beside it
    // (`colorScheme.background`): no tonal tint, no separate "panel colour".
    Surface(
        modifier = modifier.fillMaxHeight(),
        color = MaterialTheme.colorScheme.background,
        shadowElevation = 8.dp,
    ) {
        Column(Modifier.fillMaxSize()) {
            Row(
                Modifier.fillMaxWidth().padding(start = Ux.spaceMd, end = Ux.spaceXs, top = Ux.spaceXs),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    // Not bare "决策": the row action button carries that same word, and a shared
                    // label makes uiautomator (and TalkBack) unable to tell the header from a tap.
                    "决策面板",
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f),
                )
                if (onClose != null) {
                    IconButton(onClick = onClose) {
                        Icon(Icons.Filled.Close, contentDescription = "关闭决策面板")
                    }
                }
            }
            Row(
                Modifier.fillMaxWidth().padding(horizontal = Ux.spaceMd),
                horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
            ) {
                DecisionFilter.entries.forEach { f ->
                    FilterTab(
                        text = if (f == DecisionFilter.WAITING) "待决策" else "全部",
                        selected = filter == f,
                        onClick = { filter = f },
                    )
                }
            }
            Spacer(Modifier.height(Ux.spaceXs))
            if (error != null && rows.isNotEmpty()) {
                Text(
                    error.orEmpty(),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(horizontal = Ux.spaceMd, vertical = Ux.space2xs),
                )
            }
            when {
                loading && rows.isEmpty() -> Box(
                    Modifier.fillMaxSize(),
                    contentAlignment = Alignment.Center,
                ) { CircularProgressIndicator(strokeWidth = 2.dp) }
                loadError != null && rows.isEmpty() -> Box(
                    Modifier.fillMaxSize().padding(Ux.spaceMd),
                    contentAlignment = Alignment.Center,
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(
                            loadError.orEmpty(),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error,
                        )
                        TextButton(onClick = {
                            loading = true
                            reload += 1
                        }) { Text("重试") }
                    }
                }
                rows.isEmpty() -> Box(
                    Modifier.fillMaxSize(),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        "没有待办",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                else -> LazyColumn(
                    Modifier.fillMaxSize(),
                    verticalArrangement = Arrangement.spacedBy(Ux.space2xs),
                ) {
                    itemsIndexed(rows, key = { _, d -> d.id }) { index, d ->
                        DecisionRow(
                            number = index + 1,
                            item = d,
                            busy = d.id in busyIds,
                            canJump = onJumpToMessage != null,
                            onDecide = { option, note -> decide(d, option, note) },
                            onDefer = { defer(d) },
                            onJump = onJumpToMessage,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun FilterTab(text: String, selected: Boolean, onClick: () -> Unit) {
    Box(
        Modifier
            .clip(RoundedCornerShape(16.dp))
            .background(
                if (selected) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent
            )
            .clickable(onClick = onClick)
            .padding(horizontal = Ux.spaceSm, vertical = Ux.space2xs),
    ) {
        Text(
            text,
            style = MaterialTheme.typography.labelLarge,
            color = if (selected) MaterialTheme.colorScheme.onSecondaryContainer
            else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun DecisionRow(
    number: Int,
    item: GatewayApi.DecisionItem,
    busy: Boolean,
    canJump: Boolean,
    onDecide: (String, String) -> Unit,
    onDefer: () -> Unit,
    onJump: ((Long) -> Unit)?,
) {
    var expanded by remember(item.id) { mutableStateOf(false) }
    var choice by remember(item.id) { mutableStateOf("") }
    var freeOption by remember(item.id) { mutableStateOf("") }
    var note by remember(item.id) { mutableStateOf("") }
    val pending = item.status == "pending"
    // Real decisions only (A-363): a card row is answered in its chat, not here.
    val takesAction = decisionRowTakesAction(item)
    val label = decisionRowLabel(item)
    // The emoji is display-only; the label helpers stay plain, testable strings.
    val shown = when (item.status) {
        "decided" -> "✅ $label"
        "deferred" -> "🕒 $label"
        else -> label
    }
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceXs),
        verticalArrangement = Arrangement.spacedBy(Ux.space2xs),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                "$number",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.width(20.dp),
            )
            Text(
                item.title.ifBlank { item.id },
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(
                shown,
                style = MaterialTheme.typography.labelSmall,
                color = if (pending) MaterialTheme.colorScheme.primary
                else MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(start = Ux.spaceXs),
            )
        }
        // A card's own deadline is the node's (and is enforced in the chat/queue); the panel does
        // not invent a waiting clock for it, so the ⏰ line is for real decisions only.
        if (pending && item.cardKind == null) {
            Text(
                "⏰ " + formatWaiting(item.waitingMs),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(start = Ux.spaceLg),
            )
        }
        item.recommendation?.takeUnless { it.isBlank() }?.let { rec ->
            Text(
                "建议 " + rec,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(start = Ux.spaceLg),
            )
        }
        Row(
            modifier = Modifier.padding(start = Ux.spaceLg),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
        ) {
            if (takesAction) {
                TextButton(enabled = !busy, onClick = { expanded = !expanded }) {
                    Text(if (expanded) "收起" else "决策")
                }
                TextButton(enabled = !busy, onClick = onDefer) { Text("延期") }
            }
            val seq = item.messageSeq
            // A null seq means the server did not record where this decision came from: the button
            // is disabled AND a hint is printed, so the tap is never silently a no-op.
            TextButton(
                enabled = canJump && seq != null,
                onClick = { seq?.let { onJump?.invoke(it) } },
            ) { Text("看上下文") }
            if (seq == null) {
                Text(
                    "无关联消息，无法定位",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        if (takesAction && expanded) {
            val options = item.options
            if (options.isEmpty()) {
                OutlinedTextField(
                    value = freeOption,
                    onValueChange = { freeOption = it },
                    label = { Text("决定") },
                    singleLine = true,
                    enabled = !busy,
                    modifier = Modifier.fillMaxWidth().padding(start = Ux.spaceLg, end = Ux.spaceXs),
                )
            } else {
                Column(
                    modifier = Modifier.padding(start = Ux.spaceLg, top = Ux.space2xs),
                    verticalArrangement = Arrangement.spacedBy(Ux.space2xs),
                ) {
                    options.forEach { option ->
                        FilterTab(
                            text = option,
                            selected = choice == option,
                            onClick = { if (!busy) choice = option },
                        )
                    }
                }
            }
            OutlinedTextField(
                value = note,
                onValueChange = { note = it },
                label = { Text("备注（可选）") },
                singleLine = true,
                enabled = !busy,
                modifier = Modifier.fillMaxWidth().padding(start = Ux.spaceLg, end = Ux.spaceXs, top = Ux.space2xs),
            )
            val chosen = if (options.isEmpty()) freeOption.trim() else choice
            TextButton(
                enabled = !busy && chosen.isNotBlank(),
                onClick = { onDecide(chosen, note.trim()) },
                modifier = Modifier.padding(start = Ux.spaceLg),
            ) { Text(if (busy) "提交中…" else "提交") }
        }
    }
}
