package cd.hermes.hermeslink.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.NodePresence
import cd.hermes.hermeslink.R
import cd.hermes.hermeslink.contentColumnDp
import cd.hermes.hermeslink.presenceDot
import cd.hermes.hermeslink.presenceShowsLastActive
import cd.hermes.hermeslink.relativeTime

/**
 * The three primitives v0.2 is built from (spec §2.1 / §2.4 / §2.6).
 *
 * Additive on purpose: nothing calls them yet, so landing them cannot change a single pixel of the current
 * screens. R1's queue page and R6's IA are written against these, and the existing screens migrate onto
 * them afterwards - that order means the new surfaces never grow their own one-off styling.
 */

/** The five states the product actually distinguishes. Colour separation is a spec rule, not taste. */
enum class ChipTone { Neutral, Primary, Attention, Danger, Live }

/**
 * Background + foreground for a chip tone. Pure so the mapping is testable without Compose:
 * `attention` is orange (blocked is normal operation), `danger` is reserved for failure.
 */
internal fun chipColors(tone: ChipTone, dark: Boolean): Pair<Long, Long> = when (tone) {
    ChipTone.Neutral -> if (dark) Tokens.SURFACE_RAISED_DARK to Tokens.ON_SURFACE_VARIANT_DARK
    else Tokens.SURFACE_RAISED_LIGHT to Tokens.ON_SURFACE_VARIANT_LIGHT
    ChipTone.Primary -> if (dark) Tokens.PRIMARY_CONTAINER_DARK to Tokens.ON_PRIMARY_DARK
    else Tokens.PRIMARY_CONTAINER_LIGHT to Tokens.ON_PRIMARY_LIGHT
    ChipTone.Attention -> if (dark) Tokens.ATTENTION_DARK to Tokens.ON_PRIMARY_DARK
    else Tokens.ATTENTION_LIGHT to Tokens.ON_PRIMARY_LIGHT
    ChipTone.Danger -> if (dark) Tokens.DANGER_DARK to Tokens.ON_PRIMARY_DARK
    else Tokens.DANGER_LIGHT to Tokens.ON_PRIMARY_LIGHT
    ChipTone.Live -> if (dark) Tokens.LIVE_DARK to Tokens.ON_PRIMARY_DARK
    else Tokens.LIVE_LIGHT to Tokens.ON_PRIMARY_LIGHT
}

/**
 * Where a bubble sits and how it is filled, decided once instead of per screen.
 */
/**
 * Bubble fills. `mine` is the brand container; `agent` used to be `surface-container`, which on a
 * white pane is a 1.06:1 difference — the owner's words were "你的气泡没颜色" and he was right:
 * a bubble that cannot be told from the background is a wall of text, not a conversation.
 *
 * The agent fill is now `outline-variant` (#DDE3DB / #2E332E): an existing token, no new colour,
 * and it reads as a soft grey-green bubble on both themes.
 */
internal fun bubbleSurface(fromMe: Boolean, dark: Boolean): Pair<Long, Boolean> = when {
    fromMe -> (if (dark) Tokens.PRIMARY_CONTAINER_DARK else Tokens.PRIMARY_CONTAINER_LIGHT) to true
    else -> (if (dark) Tokens.OUTLINE_VARIANT_DARK else Tokens.OUTLINE_VARIANT_LIGHT) to false
}

/**
 * The bubble width rule, single-sourced: 82% of the column the chat is drawn in, minus the 24dp the
 * timeline already spends on gutters. Both the confirmed bubble and the pending one used to carry
 * their own copy of `screenWidthDp * 0.82f - 24.dp`; a third copy would have been the point where the
 * two drift.
 *
 * The input is the CONTENT COLUMN, not the screen (v0.3): in a two-pane layout the chat owns one pane,
 * and on a 1200dp tablet a screen-relative cap made every bubble a 950dp-wide band.
 *
 * The cap is applied as `widthIn(max = ...)` rather than `fillMaxWidth(0.82f)` on purpose: a Row
 * with one weighted child hands it the whole slot, so a fraction fill made every short message sit
 * in a wide empty box (owner: "图片气泡超窄" was the same class of measurement error, inverted).
 */
internal const val BUBBLE_WIDTH_FRACTION = 0.82f
internal const val BUBBLE_GUTTER_DP = 24

/** Pure so the rule is testable without Compose: [ComponentsTest] pins the numbers. */
internal fun bubbleMaxWidthDp(columnWidthDp: Int): Float =
    columnWidthDp * BUBBLE_WIDTH_FRACTION - BUBBLE_GUTTER_DP

@Composable
fun bubbleMaxWidth(): Dp = bubbleMaxWidthDp(contentColumnDp()).dp

/**
 * The chat's inner padding: 12dp on all four sides, measured on the shipped bubbles.
 *
 * Kept as a named value instead of switching the chat to [Ux]'s 12/8 split: R4 is a pure move
 * (zero pixel change), and tightening the vertical padding is a visual decision that needs its own
 * A/B, not a side effect of a refactor.
 */
val BubbleChatPadding = PaddingValues(Ux.spaceSm)

/**
 * One message bubble: alignment, width cap, radius, fill, padding and the slots the chat needs.
 *
 * Presentational only — it owns the container and nothing else. Everything the chat screen used to
 * decide inline (and every new surface would have copied) lives here now.
 *
 * Slot order matches the shipped row so the migration is behaviour-neutral:
 *  - [startSlot] / [endSlot]: the select checkbox, which Telegram draws on the side opposite the bubble;
 *  - [footer]: the clock stamp, right-aligned under the content. Pass `null` when there is nothing to
 *    draw — an empty footer still costs its top gap;
 *  - [bubbleModifier] carries the debug size tag and the long-press gesture, [contentModifier] the
 *    intrinsic-vs-full width choice (a picture has no intrinsic size, so media rows fill).
 *
 * A long-press `DropdownMenu` belongs at the END of [content]: a menu created outside the bubble's own
 * layout anchors to the screen root and opens in the top-left corner.
 */
@Composable
fun AppBubble(
    fromMe: Boolean,
    dark: Boolean = MaterialTheme.colorScheme.background.luminanceIsDark(),
    modifier: Modifier = Modifier,
    bubbleModifier: Modifier = Modifier,
    contentModifier: Modifier = Modifier,
    maxWidth: Dp = bubbleMaxWidth(),
    /** Explicit fill for the states the tokens do not model (pending, own-but-unacked). */
    fill: Color? = null,
    /** Selected-for-action: the component tints its own token fill instead of the caller
     *  painting primary over white (which is how agent bubbles ended up looking colourless). */
    selected: Boolean = false,
    contentPadding: PaddingValues = PaddingValues(horizontal = Ux.spaceSm, vertical = Ux.spaceXs),
    startSlot: (@Composable () -> Unit)? = null,
    endSlot: (@Composable () -> Unit)? = null,
    footer: (@Composable () -> Unit)? = null,
    /**
     * A full-width row above the bubble, for things that belong to the message but are not part of
     * it — v0.4 UI-1.1 renders the chat's day divider ("昨天" / "星期三 · 10月26日") here. Putting it
     * inside the bubble would paint it on the bubble's fill; putting it in the LazyColumn would mean a
     * second item type and key churn on every re-grouping.
     */
    headerAbove: (@Composable () -> Unit)? = null,
    content: @Composable () -> Unit,
) {
    val (tokenFill, _) = bubbleSurface(fromMe, dark)
    val baseFill = fill ?: Color(tokenFill)
    Column(modifier.fillMaxWidth()) {
    headerAbove?.let {
        Box(Modifier.fillMaxWidth().padding(bottom = Ux.spaceXs), contentAlignment = Alignment.Center) { it() }
    }
    Row(
        Modifier.fillMaxWidth(),
        horizontalArrangement = if (fromMe) Arrangement.End else Arrangement.Start,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        startSlot?.invoke()
        Box(
            bubbleModifier
                .widthIn(max = maxWidth)
                .clip(Ux.radiusCard)
                // Two stacked backgrounds: the token fill, then the selection wash on top of it.
                // Painting the wash over the pane instead is what made a selected agent bubble
                // lose its own colour (measured: #DCE4DB bubble → #E8EFE5 wash over white).
                .background(baseFill)
                .then(
                    if (selected) Modifier.background(MaterialTheme.colorScheme.primary.copy(alpha = 0.28f))
                    else Modifier
                )
                .padding(contentPadding),
        ) {
            Column(contentModifier) {
                content()
                footer?.let {
                    Box(Modifier.padding(top = Ux.space2xs).align(Alignment.End)) { it() }
                }
            }
        }
        endSlot?.invoke()
    }
    }
}

/**
 * A state pill: "⏳ 3 项待决", "online", "生成中".
 *
 * `contentDescription` is part of the API because every device gate reads the accessible tree, not pixels.
 */
@Composable
fun StateChip(
    text: String,
    tone: ChipTone = ChipTone.Neutral,
    dark: Boolean = MaterialTheme.colorScheme.background.luminanceIsDark(),
    modifier: Modifier = Modifier,
) {
    val (bg, fg) = chipColors(tone, dark)
    Row(
        modifier
            .background(Color(bg), RoundedCornerShape(percent = 50))
            .padding(horizontal = Ux.spaceXs, vertical = Ux.space2xs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = text,
            style = Ux.label,
            color = Color(fg),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/**
 * The empty state: what is missing, why, and the one action that fixes it (spec §2.6 / N9).
 *
 * `reason` is separate from `title` on purpose: "no chats yet" and "the gateway is unreachable" must not
 * read the same, and a screen that cannot say which one it is has not finished loading.
 */
@Composable
fun EmptyState(
    title: String,
    reason: String,
    modifier: Modifier = Modifier,
    action: (@Composable () -> Unit)? = null,
) {
    Column(
        modifier
            .fillMaxWidth()
            .padding(Ux.spaceLg),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(Ux.spaceXs),
    ) {
        Text(
            title,
            style = Ux.title,
            color = MaterialTheme.colorScheme.onSurface,
            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
        )
        Text(
            reason,
            style = Ux.bodySm,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
        )
        action?.invoke()
    }
}

/**
 * A-364 — 四态状态灯。实心/空心与彩/灰由纯函数 [presenceDot] 决定（单测钉住）；这里只落像素。
 *
 *  * online：实心彩点
 *  * stale：空心描边彩点（有环无芯）
 *  * offline：实心灰点
 *  * unknown：空心灰点（「还没有数据」，**不等于离线**）
 *
 * 外圈那层 18% primary 是给实心点留的可读底衬；空心态改由 1.5dp 描边表达，不画底衬。
 */
@Composable
internal fun PresenceDot(
    presence: NodePresence,
    modifier: Modifier = Modifier,
) {
    val dot = presenceDot(presence)
    val color = if (dot.colored) MaterialTheme.colorScheme.primary
    else MaterialTheme.colorScheme.onSurface.copy(alpha = 0.22f)
    Box(
        modifier
            .size(16.dp)
            .clip(RoundedCornerShape(50))
            .background(if (dot.filled) color.copy(alpha = 0.18f) else Color.Transparent),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier
                .size(8.dp)
                .clip(RoundedCornerShape(50))
                .then(
                    if (dot.filled) Modifier.background(color)
                    else Modifier.border(1.5.dp, color, RoundedCornerShape(50))
                )
        )
    }
}

/**
 * A-364 — 状态文案：在线「在线」/ 未知「未知」；stale/offline 带最后活跃
 * 「链路失联（最后活跃 3 分钟前）」「离线（最后活跃 2 小时前）」。`last_active_at` 缺失就只显示
 * 状态，不编时间（[presenceShowsLastActive] + [relativeTime] 都为空时回落纯状态词）。
 */
@Composable
internal fun presenceText(presence: NodePresence, lastActiveAt: String?, yesterday: String): String {
    val base = stringResource(
        when (presence) {
            NodePresence.ONLINE -> R.string.node_online
            NodePresence.STALE -> R.string.node_stale
            NodePresence.OFFLINE -> R.string.node_offline
            NodePresence.UNKNOWN -> R.string.node_unknown
        }
    )
    if (!presenceShowsLastActive(presence)) return base
    val lastActive = relativeTime(lastActiveAt, yesterday) ?: return base
    return stringResource(R.string.presence_last_active, base, lastActive)
}

/** M3 does not expose "is this theme dark"; the background luminance answers it without a second source. */
private fun Color.luminanceIsDark(): Boolean =
    (0.299 * red + 0.587 * green + 0.114 * blue) < 0.5
