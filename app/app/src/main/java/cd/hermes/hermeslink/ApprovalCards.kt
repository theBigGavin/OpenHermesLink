package cd.hermes.hermeslink

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/**
 * Every interactive prompt the agent can raise, rendered as one card with a real submit
 * lifecycle.
 *
 * Why one composable: all four shapes (`exec` approval, `model` picker, `slash_confirm`,
 * `choice`) share the same problem — a tap has to travel app → gateway → node → agent → back,
 * which is tens of seconds through the tunnel. The old card did nothing visible during that
 * window, so the user tapped again (or assumed it was broken) and then the server resolution
 * arrived for a prompt that had already been answered.
 *
 * The lifecycle here is deliberate:
 *  1. tap → that button immediately shows a spinner and **every** button disables (no double tap);
 *  2. success → buttons are replaced by 「已提交给后台：<choice>」 right away, before the server
 *     broadcast arrives (the decision is made; there is nothing left to withdraw);
 *  3. failure → the buttons come back with the reason, so the user can retry;
 *  4. server truth (`resolved_value` / `result_text`) always wins when it lands, on every device.
 *
 * The tap is a direct POST (`/api/v1/card`, `/api/v1/approval`). It does **not** go through the
 * outbox, so the 60s undo window never applies to an approval — a decision that sat in a queue
 * for a minute while the agent waited would be a bug, not a feature.
 */
@Composable
fun InteractiveCard(
    msg: Message,
    /** POSTs the choice; returns failure (with a message) when the gateway refused it. */
    resolve: suspend (value: String) -> Result<Unit>,
) {
    val meta = msg.meta
    val subkind = meta?.optString("subkind")?.ifBlank { null }
        ?: if (msg.kind == "approval") "exec" else "generic"

    val serverResolved = meta?.optString("resolved_value")?.ifBlank { null }
        ?: meta?.optString("resolved_choice")?.ifBlank { null }
    // A tap this device (or an earlier process of it) already handed to the gateway, before the
    // gateway's confirmation exists. Visible, never terminal: only `serverResolved` — which only
    // the gateway's row can carry — replaces the buttons for good (#113: "本地已审批" while the
    // node never saw the resolve is exactly what this marker must not become).
    val handedOver = meta?.optString("submitted_choice")?.ifBlank { null }
    val resultText = meta?.optString("result_text")?.ifBlank { null }

    var submitting by remember(msg.seq, serverResolved) { mutableStateOf<String?>(null) }
    var submitted by remember(msg.seq, serverResolved) { mutableStateOf(handedOver) }
    var failure by remember(msg.seq) { mutableStateOf<String?>(null) }
    // A tap that loses the race (already answered elsewhere) is a resolved card, not an error.
    var resolvedElsewhere by remember(msg.seq) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    // N6: an approved card is the third haptic spot — a confirm tick when the gateway accepts.
    val haptics = androidx.compose.ui.platform.LocalHapticFeedback.current

    val chosen = serverResolved ?: submitted

    fun tap(value: String, label: String) {
        if (submitting != null || chosen != null) return
        submitting = value
        failure = null
        scope.launch {
            resolve(value).fold(
                onSuccess = {
                    haptics.performHapticFeedback(
                        androidx.compose.ui.hapticfeedback.HapticFeedbackType.Confirm,
                    )
                    // Optimistic: the gateway accepted the hand-over. Keep it even if the
                    // broadcast is slow, otherwise the card looks unanswered for a minute.
                    submitted = value
                    submitting = null
                },
                onFailure = { e ->
                    val message = e.message ?: e::class.java.simpleName
                    if (CardState.isAlreadyResolvedError(message)) {
                        // P0-8: this card was answered on another device while the tap was in
                        // flight. Showing "already resolved" in red reads as a failure.
                        resolvedElsewhere = true
                    } else {
                        failure = message
                    }
                    submitting = null
                },
            )
        }
    }

    val maxWidth = approvalMaxWidth()
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Ux.spaceSm),
        horizontalArrangement = Arrangement.Start,
    ) {
        Column(
            Modifier
                .widthIn(max = maxWidth)
                .clip(RoundedCornerShape(12.dp))
                .background(MaterialTheme.colorScheme.surfaceVariant)
                .border(
                    1.dp,
                    if (chosen != null) MaterialTheme.colorScheme.primary.copy(alpha = 0.4f)
                    else MaterialTheme.colorScheme.outlineVariant,
                    RoundedCornerShape(12.dp),
                )
                .padding(Ux.spaceSm)
        ) {
            // Debug builds only: names the card row and its identity.
            DebugRowTag("Card\u00b7$subkind", msg.seq, msg.sortAtMs, msg.direction)
            when (subkind) {
                "model" -> ModelCardBody(meta, chosen, submitting, resultText, ::tap)
                "slash_confirm" -> SlashConfirmBody(msg, meta, chosen, submitting, resultText, ::tap)
                "choice" -> ChoiceBody(meta, chosen, submitting, resultText, ::tap)
                else -> ExecCardBody(msg, meta, chosen, submitting, resultText, ::tap)
            }

            failure?.let {
                Spacer(Modifier.height(6.dp))
                Text(
                    stringResource(R.string.card_submit_failed, it),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            if (resolvedElsewhere && chosen == null) {
                Spacer(Modifier.height(2.dp))
                Text(
                    stringResource(R.string.card_handled_elsewhere),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (chosen != null && failure == null) {
                // shown below ChosenLine; deliberately worded as a hand-over, not "done"
                Spacer(Modifier.height(2.dp))
                Text(
                    stringResource(R.string.card_submitted),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
    messageStampRow(msg)
}

// ------------------------------------------------------------------ exec / command

@Composable
private fun ExecCardBody(
    msg: Message,
    meta: JSONObject?,
    chosen: String?,
    submitting: String?,
    resultText: String?,
    onTap: (String, String) -> Unit,
) {
    val command = meta?.optString("command").orEmpty()
    val description = meta?.optString("description").orEmpty()
    val smartDenied = meta?.optBoolean("smart_denied") == true
    val ctx = LocalContext.current

    Text(
        stringResource(R.string.card_exec_title),
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary,
    )
    Spacer(Modifier.height(Ux.space2xs))
    if (command.isNotBlank()) {
        // The command IS the thing being approved. Showing only a formatted sentence meant the
        // user was approving a shell command the card never displayed.
        Column(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(8.dp))
                .background(MaterialTheme.colorScheme.surface)
                .padding(Ux.spaceXs)
        ) {
            Text(
                command,
                style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                maxLines = 8,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Row(horizontalArrangement = Arrangement.End, modifier = Modifier.fillMaxWidth()) {
            TextButton(
                contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                onClick = {
                    val clipboard = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                            as android.content.ClipboardManager
                    clipboard.setPrimaryClip(android.content.ClipData.newPlainText("command", command))
                    android.widget.Toast.makeText(ctx, ctx.getString(R.string.copied), android.widget.Toast.LENGTH_SHORT).show()
                },
            ) { Text(stringResource(R.string.card_copy_command), style = MaterialTheme.typography.labelSmall) }
        }
    }
    if (description.isNotBlank()) {
        // §13-②: the description is agent-written Markdown (and may carry a URL), so render it the
        // same way a chat bubble does instead of as a plain Text that cannot linkify.
        MarkdownText(text = description, style = MaterialTheme.typography.bodySmall)
        Spacer(Modifier.height(6.dp))
    } else if (msg.text.isNotBlank() && msg.text != command) {
        MarkdownText(text = msg.text, style = MaterialTheme.typography.bodySmall)
        Spacer(Modifier.height(6.dp))
    }
    if (smartDenied) {
        Text(
            stringResource(R.string.card_smart_denied),
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.error,
        )
        Spacer(Modifier.height(6.dp))
    }

    // Once a choice exists the buttons are GONE, not disabled: the decision cannot be withdrawn,
    // so leaving greyed buttons on screen only invites a second tap that would 409.
    if (chosen == null) {
        CardButtons(
            items = actionItems(meta?.optJSONArray("actions")),
            chosen = chosen,
            submitting = submitting,
            onTap = onTap,
        )
    } else {
        ChosenLine(chosen, meta)
    }
    resultText?.let {
        Spacer(Modifier.height(6.dp))
        Text(it, style = MaterialTheme.typography.labelSmall)
    }
}

private fun actionItems(actions: JSONArray?): List<CardOption> {
    if (actions == null) return emptyList()
    return (0 until actions.length()).mapNotNull { i ->
        val a = actions.optJSONObject(i) ?: return@mapNotNull null
        val choice = a.optString("choice")
        if (choice.isBlank()) return@mapNotNull null
        CardOption(value = choice, label = a.optString("label").ifBlank { choice }, style = a.optString("style"))
    }
}

// ------------------------------------------------------------------ model picker

@Composable
private fun ModelCardBody(
    meta: JSONObject?,
    chosen: String?,
    submitting: String?,
    resultText: String?,
    onTap: (String, String) -> Unit,
) {
    val payload = meta?.optJSONObject("payload")
    val currentModel = payload?.optString("current_model").orEmpty()
    val currentProvider = payload?.optString("current_provider").orEmpty()
    val providers = payload?.optJSONArray("providers")
    val total = payload?.optInt("total_models") ?: 0

    Text(
        stringResource(R.string.card_model_title),
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary,
    )
    Spacer(Modifier.height(2.dp))
    Text(
        stringResource(R.string.card_model_current, currentModel.ifBlank { "—" }, currentProvider.ifBlank { "—" }),
        style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    Spacer(Modifier.height(Ux.spaceXs))

    Column(
        Modifier.heightIn(max = 360.dp).verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        if (providers == null || providers.length() == 0) {
            Text(stringResource(R.string.card_model_empty), style = MaterialTheme.typography.bodySmall)
            return@Column
        }
        for (i in 0 until providers.length()) {
            val p = providers.optJSONObject(i) ?: continue
            val label = p.optString("label").ifBlank { p.optString("provider") }
            val slug = p.optString("provider")
            val models = p.optJSONArray("models") ?: continue
            val shown = models.length()
            val totalForProvider = p.optInt("total_models", shown)

            // Each provider is a card of its own: header (label + count) and a hairline, then its
            // models indented in a monospace font. The old flat list made "GitHub Copilot" look
            // exactly like a model name (owner-reported).
            Column(
                Modifier
                    .fillMaxWidth()
                    .padding(top = Ux.spaceXs)
                    .clip(RoundedCornerShape(10.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f))
                    .padding(horizontal = Ux.spaceXs, vertical = 6.dp),
            ) {
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        label,
                        style = MaterialTheme.typography.titleSmall,
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        if (totalForProvider > shown) "$shown/$totalForProvider" else shown.toString(),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                HorizontalDivider(
                    thickness = 1.dp,
                    color = MaterialTheme.colorScheme.outlineVariant,
                    modifier = Modifier.padding(vertical = Ux.space2xs),
                )
                for (j in 0 until shown) {
                    val m = models.optJSONObject(j) ?: continue
                    val model = m.optString("model")
                    if (model.isBlank()) continue
                    val isCurrent = m.optBoolean("current")
                    val value = "$slug|$model"
                    val isChosen = chosen == value
                    val isBusy = submitting == value
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(
                                if (isChosen) MaterialTheme.colorScheme.primary.copy(alpha = 0.12f)
                                else Color.Transparent
                            )
                            .clickable(enabled = chosen == null && submitting == null) {
                                onTap(value, model)
                            }
                            .padding(horizontal = 6.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        if (isBusy) {
                            CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                        } else {
                            Text(
                                if (isChosen || isCurrent) "●" else "○",
                                style = MaterialTheme.typography.labelSmall,
                                color = if (isChosen || isCurrent) MaterialTheme.colorScheme.primary
                                else MaterialTheme.colorScheme.outline,
                            )
                        }
                        Spacer(Modifier.width(Ux.spaceXs))
                        Text(
                            model,
                            style = MaterialTheme.typography.bodySmall.copy(
                                fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace,
                            ),
                            color = if (isChosen || isCurrent) MaterialTheme.colorScheme.primary
                            else MaterialTheme.colorScheme.onSurface,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        if (isCurrent) {
                            Spacer(Modifier.width(6.dp))
                            Text(
                                stringResource(R.string.card_model_current_tag),
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                }
            }
        }
        if (total > 0) {
            Spacer(Modifier.height(6.dp))
            Text(
                stringResource(R.string.card_model_total, total),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
    resultText?.let {
        Spacer(Modifier.height(6.dp))
        Text(it, style = MaterialTheme.typography.labelSmall)
    }
}

// ------------------------------------------------------------------ slash confirm

@Composable
private fun SlashConfirmBody(
    msg: Message,
    meta: JSONObject?,
    chosen: String?,
    submitting: String?,
    resultText: String?,
    onTap: (String, String) -> Unit,
) {
    Text(
        meta?.optString("title")?.ifBlank { stringResource(R.string.card_confirm_title) }
            ?: stringResource(R.string.card_confirm_title),
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary,
    )
    Spacer(Modifier.height(Ux.space2xs))
    val body = if (msg.text.isNotBlank()) msg.text else meta?.optString("text").orEmpty()
    if (body.isNotBlank()) {
        Text(body, style = MaterialTheme.typography.bodySmall)
        Spacer(Modifier.height(Ux.spaceXs))
    }
    if (chosen == null) {
        CardButtons(
            items = optionsOf(meta),
            chosen = chosen,
            submitting = submitting,
            onTap = onTap,
        )
    } else {
        ChosenLine(chosen, meta)
    }
    resultText?.let {
        Spacer(Modifier.height(6.dp))
        Text(it, style = MaterialTheme.typography.labelSmall)
    }
}

// ------------------------------------------------------------------ choice picker

@Composable
private fun ChoiceBody(
    meta: JSONObject?,
    chosen: String?,
    submitting: String?,
    resultText: String?,
    onTap: (String, String) -> Unit,
) {
    Text(
        meta?.optString("title")?.ifBlank { stringResource(R.string.card_choice_title) }
            ?: stringResource(R.string.card_choice_title),
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary,
    )
    Spacer(Modifier.height(6.dp))
    if (chosen == null) {
        CardButtons(
            items = optionsOf(meta),
            chosen = chosen,
            submitting = submitting,
            onTap = onTap,
        )
    } else {
        ChosenLine(chosen, meta)
    }
    resultText?.let {
        Spacer(Modifier.height(6.dp))
        Text(it, style = MaterialTheme.typography.labelSmall)
    }
}

private fun optionsOf(meta: JSONObject?): List<CardOption> {
    val arr = meta?.optJSONArray("options") ?: return emptyList()
    return (0 until arr.length()).mapNotNull { i ->
        val o = arr.optJSONObject(i) ?: return@mapNotNull null
        val value = o.optString("value")
        if (value.isBlank()) return@mapNotNull null
        CardOption(value, o.optString("label").ifBlank { value }, o.optString("style"))
    }
}

// ------------------------------------------------------------------ shared bits

/**
 * How many buttons fit on one row: two while every label is short, otherwise one.
 *
 * The threshold is about the *longest* label, not the average — a row breaks as soon as one option
 * needs more than about half the width, which is exactly what a Chinese label with a parenthetical
 * does at this font size.
 */
internal fun cardColumns(labels: List<String>, maxShortChars: Int = 10): Int =
    if (labels.any { it.length > maxShortChars }) 1 else 2

data class CardOption(val value: String, val label: String, val style: String = "")

/**
 * Replaces the button row after a tap: the chosen action's own label, not a raw value like
 * "q_lqai_cn|deepseek-pro". Falls back to the value when the option is no longer in meta.
 */
@Composable
private fun ChosenLine(chosen: String, meta: JSONObject?) {
    // Outcomes nobody tapped carry a synthetic value from the gateway (Hermes' approval window
    // ran out, the prompt died with the process). They have no button to borrow a label from, so
    // map them instead of printing the wire word. Read the strings outside `remember`: the
    // composable call cannot happen inside its lambda.
    val timeoutLabel = stringResource(R.string.card_outcome_timeout)
    val cancelledLabel = stringResource(R.string.card_outcome_cancelled)
    val expiredLabel = stringResource(R.string.card_outcome_expired)
    val label = remember(chosen, meta, timeoutLabel, cancelledLabel, expiredLabel) {
        when (chosen) {
            "timeout" -> timeoutLabel
            "cancelled", "canceled", "withdrawn" -> cancelledLabel
            "expired" -> expiredLabel
            else -> (optionsOf(meta) + actionItems(meta?.optJSONArray("actions")))
                .firstOrNull { it.value == chosen }?.label
                ?: chosen.replace("|", " · ")
        }
    }
    Text(
        "✓ $label",
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary,
    )
}

/**
 * Option buttons. Layout note: a Row of up to four buttons overflowed the card on a 411dp
 * screen (the last one was clipped), so they wrap into rows of two instead of being cut off.
 */
@Composable
private fun CardButtons(
    items: List<CardOption>,
    chosen: String?,
    submitting: String?,
    onTap: (String, String) -> Unit,
) {
    if (items.isEmpty()) return
    // Two buttons per row only when the labels are short. A Row measures its children in order and
    // hands each the remaining width, so with two long labels the first one takes everything and the
    // second collapses to a vertical sliver with one character per line (owner: "B 成了竖线").
    val perRow = cardColumns(items.map { it.label })
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        items.chunked(perRow).forEach { pair ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
                pair.forEach { opt ->
                    val danger = opt.style == "danger"
                    val busy = submitting == opt.value
                    Button(
                        enabled = chosen == null && submitting == null,
                        onClick = { onTap(opt.value, opt.label) },
                        colors = if (danger) ButtonDefaults.buttonColors(
                            containerColor = MaterialTheme.colorScheme.error,
                        ) else ButtonDefaults.buttonColors(),
                        contentPadding = PaddingValues(horizontal = Ux.spaceSm, vertical = Ux.space2xs),
                        // Equal shares of the row, so neither option can squeeze the other out.
                        modifier = Modifier.weight(1f),
                    ) {
                        if (busy) {
                            CircularProgressIndicator(
                                Modifier.size(14.dp), strokeWidth = 2.dp,
                                color = MaterialTheme.colorScheme.onPrimary,
                            )
                            Spacer(Modifier.size(6.dp))
                        } else if (chosen == opt.value) {
                            Text("✓ ", style = MaterialTheme.typography.labelMedium)
                        }
                        Text(
                            opt.label,
                            style = MaterialTheme.typography.labelMedium,
                            maxLines = 3,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun messageStampRow(msg: Message) {
    messageTimestamp(msg.at, stringResource(R.string.yesterday))?.let { stamp ->
        Row(Modifier.fillMaxWidth().padding(horizontal = Ux.spaceMd)) {
            Text(
                stamp,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
