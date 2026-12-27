package cd.hermes.hermeslink.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.R
import cd.hermes.hermeslink.data.OutboxEntity
import cd.hermes.hermeslink.data.OutboxState
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * A message the user has sent but the gateway has not acknowledged yet, plus the states
 * that follow. WeChat-shaped (recall spec):
 *
 *  - The bubble carries **no button row**. Withdrawal is a long-press menu action, the way
 *    every other message action in this app works, so the chat has one long-press meaning
 *    instead of two.
 *  - The **countdown only exists while the message is still withdrawable** (`LOCAL_PENDING`)
 *    and hides itself at zero (recall spec item 2). A bubble whose POST has gone out shows
 *    no countdown, because at that point there is nothing left to recall.
 *  - **Withdrawing is local-only** (item 1): the POST never happened, so nothing has to be
 *    undone on the gateway and the agent never sees the text. After a withdrawal the chat
 *    keeps a grey 「你撤回了一条消息 · 重新编辑」 line in the row's place; tapping 重新编辑
 *    puts the original text back in the composer.
 *
 * The bubble is right-aligned to match the rest of the app's outgoing messages.
 */
@Composable
fun OutboxBubble(
    outbox: OutboxEntity,
    /** The message this pending row answers, resolved by the caller (§P1-3). */
    quoted: cd.hermes.hermeslink.Message? = null,
    /** Set when the original is not in the loaded window: still name who is answered. */
    quoteFallbackName: String? = null,
    /** True when Settings has the undo window enabled — decides whether a countdown shows. */
    showCountdown: Boolean,
    onWithdraw: suspend (String) -> Unit,
    /** Send right now instead of waiting out the countdown. */
    onSendNow: suspend (String) -> Unit,
    onRetry: suspend (String) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var menuOpen by remember(outbox.clientMsgId) { mutableStateOf(false) }
    // Clock time inside the bubble: for a pending row it is the moment you hit send, for a sent row
    // the moment it landed. Same HH:mm convention as MessageBubble.
    val stampMs = if (outbox.state == OutboxState.SENT) {
        outbox.lastAttemptAtMs ?: outbox.createdAtMs
    } else {
        outbox.createdAtMs
    }

    // The container is ui/AppBubble (R4 step 3). The menu still has to be created inside the bubble's
    // own layout: a DropdownMenu anchors to its parent, so one declared outside the row opened in the
    // screen's top-left corner instead of under the bubble.
    AppBubble(
        fromMe = true,
        // Lighter than a confirmed bubble on purpose: "still recallable" must be visible without
        // reading the countdown.
        fill = MaterialTheme.colorScheme.primary.copy(alpha = 0.10f),
        // Long-press is the only gesture here: it opens the recall menu, matching MessageBubble so
        // long-press means one thing across the whole chat.
        bubbleModifier = Modifier.combinedClickable(onClick = {}, onLongClick = { menuOpen = true }),
        contentModifier = Modifier.width(IntrinsicSize.Max),
        contentPadding = BubbleChatPadding,
        footer = {
            Text(
                outboxTimestamp(stampMs, stringResource(R.string.yesterday)),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        },
    ) {
        // The quote header belongs to the pending row too: without it a quoted reply
        // looked unquoted for the whole undo window and only gained its header after
        // dispatch (owner: "为什么立即发送之后才显示引用、缓存期间没有").
        if (quoted != null || quoteFallbackName != null) {
            cd.hermes.hermeslink.ui.QuoteHeader(
                author = when {
                    quoted == null -> quoteFallbackName.orEmpty()
                    quoted.direction == "app" -> stringResource(R.string.you)
                    else -> outbox.profile
                },
                text = quoted?.text,
                accent = quoted != null,
            )
        }
        // An image-only message still has to look like something while it waits in the
        // undo window — without this the bubble was an empty frame and the user resent
        // the picture, which is how five copies of the same upload landed in the store.
        val staged = remember(outbox.clientMsgId, outbox.attachmentsJson) {
            cd.hermes.hermeslink.data.OutboxManager.decodeAttachments(outbox.attachmentsJson)
        }
        if (staged.isNotEmpty()) {
            // Local cache files while pending; order is the staged order.
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                staged.take(3).forEach { att ->
                    coil.compose.AsyncImage(
                        model = att.path?.let { java.io.File(it) },
                        contentDescription = att.name,
                        modifier = Modifier.size(56.dp).clip(RoundedCornerShape(6.dp)),
                        contentScale = androidx.compose.ui.layout.ContentScale.Crop,
                    )
                }
                if (staged.size > 3) {
                    Text(
                        "+${staged.size - 3}",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.align(Alignment.CenterVertically),
                    )
                }
            }
            if (outbox.text.isNotBlank()) Spacer(Modifier.height(6.dp))
        } else outbox.mediaUrl?.let { url ->
            coil.compose.AsyncImage(
                model = url,
                contentDescription = null,
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(8.dp))
                    .padding(bottom = if (outbox.text.isBlank()) 0.dp else Ux.spaceXs),
            )
        }
        if (outbox.text.isNotBlank()) {
            Text(
                text = outbox.text,
                // Always verbatim — own text is never markdown (see MessageBubble).
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        // The countdown is the withdrawable-window's affordance, so it renders only
        // while the row is still LOCAL_PENDING and the feature is on.
        if (showCountdown && outbox.state == OutboxState.LOCAL_PENDING) {
            val secs by rememberSecondsRemaining(outbox.withdrawAtMs ?: 0L)
            Spacer(Modifier.height(Ux.space2xs))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    stringResource(R.string.send_countdown, secs.toInt()),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                // "Send now" is a first-class button, not a long-press secret (§9-2).
                // The delayed-send model's whole selling point is that the user chooses
                // between undo-ability and speed; if speed costs a hidden gesture, the
                // model reads as latency instead of agency.
                Spacer(Modifier.width(Ux.spaceXs))
                Text(
                    stringResource(R.string.send_now),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier
                        .clip(RoundedCornerShape(4.dp))
                        .clickable { scope.launch { onSendNow(outbox.clientMsgId) } }
                        .padding(horizontal = Ux.space2xs, vertical = 2.dp),
                )
            }
        }
        DeliveryNote(state = outbox.state, attemptCount = outbox.attemptCount)
        RecallMenu(
            expanded = menuOpen,
            state = outbox.state,
            onDismiss = { menuOpen = false },
            onWithdraw = { scope.launch { onWithdraw(outbox.clientMsgId) } },
            onSendNow = { scope.launch { onSendNow(outbox.clientMsgId) } },
            onRetry = { scope.launch { onRetry(outbox.clientMsgId) } },
        )
    }
}

/**
 * The long-press menu. Only actions that make sense for the row's state are offered:
 *
 *  - withdraw and send-now exist while the row is still in its undo window (Withdraw is the
 *    action; Send now is the escape hatch for a user who wrote it right the first time and does
 *    not want to wait out the countdown — without it, "send immediately" would mean turning the
 *    feature off in Settings and reloading the chat);
 *  - retry appears once the message is past the window and something went wrong.
 *
 * A sent message gets an empty menu rather than a withdrawn one: it is no longer recallable
 * (the agent already has it) and pretending otherwise would be a lie.
 */
@Composable
private fun RecallMenu(
    expanded: Boolean,
    state: String,
    onDismiss: () -> Unit,
    onWithdraw: () -> Unit,
    onSendNow: () -> Unit,
    onRetry: () -> Unit,
) {
    val withdrawable = state == OutboxState.LOCAL_PENDING
    val retryable = state == OutboxState.FAILED || state == OutboxState.QUEUED_OFFLINE ||
        state == OutboxState.FAILED_RETRYABLE
    if (!withdrawable && !retryable) return

    DropdownMenu(expanded = expanded, onDismissRequest = onDismiss) {
        if (withdrawable) {
            DropdownMenuItem(
                text = { Text(stringResource(R.string.withdraw_message)) },
                onClick = { onDismiss(); onWithdraw() },
            )
            DropdownMenuItem(
                text = { Text(stringResource(R.string.send_now)) },
                onClick = { onDismiss(); onSendNow() },
            )
        }
        if (retryable) {
            DropdownMenuItem(
                text = { Text(stringResource(R.string.retry_action)) },
                onClick = { onDismiss(); onRetry() },
            )
        }
    }
}

/**
 * Why a message has not landed, for rows past the withdrawable window. Silent for `SENDING`
 * (a "sending" line is noise on a 20ms direct link) and for the healthy terminal state,
 * which the server row already represents.
 */
@Composable
private fun DeliveryNote(state: String, attemptCount: Int) {
    val label = when (state) {
        OutboxState.QUEUED_OFFLINE -> stringResource(R.string.outbox_queued_offline)
        OutboxState.FAILED_RETRYABLE -> stringResource(R.string.send_retrying, attemptCount + 1)
        OutboxState.FAILED -> stringResource(R.string.send_failed_retry)
        else -> null
    } ?: return
    Spacer(Modifier.height(Ux.space2xs))
    Text(
        label,
        style = MaterialTheme.typography.labelSmall,
        color = if (state == OutboxState.FAILED) {
            MaterialTheme.colorScheme.error
        } else {
            MaterialTheme.colorScheme.onSurfaceVariant
        },
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
}

/**
 * Seconds remaining until [targetMs] (epoch ms), updated every second and clamped at zero.
 * A non-positive target yields 0 without starting a ticker, which is what keeps the
 * countdown out of the bubble when the window is disabled.
 */
@Composable
private fun rememberSecondsRemaining(targetMs: Long): androidx.compose.runtime.State<Long> {
    val state = remember(targetMs) {
        mutableStateOf(
            if (targetMs <= 0L) 0L
            else ((targetMs - System.currentTimeMillis()) / 1000L).coerceAtLeast(0L)
        )
    }
    LaunchedEffect(targetMs) {
        if (targetMs <= 0L) return@LaunchedEffect
        while (true) {
            val diffMs = (targetMs - System.currentTimeMillis()).coerceAtLeast(0L)
            state.value = diffMs / 1000L
            if (diffMs == 0L) break
            delay(1_000)
        }
    }
    return state
}

/**
 * Outbox rows hold epoch ms (not the gateway's ISO string), so this formats directly from a
 * Long instead of parsing. Today shows HH:mm, yesterday 昨天 HH:mm, older MM-dd HH:mm — the
 * same convention as [Screens.messageTimestamp], kept as a separate function because the two
 * data models disagree on the unit (String ISO vs Long epoch).
 */
private fun outboxTimestamp(epochMs: Long, yesterday: String): String {
    val dt = java.time.Instant.ofEpochMilli(epochMs)
        .atZone(java.time.ZoneId.systemDefault())
        .toLocalDateTime()
    val now = java.time.LocalDateTime.now()
    val hm = "%02d:%02d".format(dt.hour, dt.minute)
    return when {
        dt.toLocalDate() == now.toLocalDate() -> hm
        dt.toLocalDate() == now.toLocalDate().minusDays(1) -> "$yesterday $hm"
        else -> "%02d-%02d %s".format(dt.monthValue, dt.dayOfMonth, hm)
    }
}