package cd.hermes.hermeslink

import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/**
 * The Compose-bound half of the adaptive rule.
 *
 * The rule itself — `layoutFor(widthDp)` returning compact/medium/expanded and the list column — now
 * lives in `shared/Layout.kt`, because the Mac needs the same numbers: it used to hard-code "two
 * columns, list 300dp" and squeezed itself when the window was dragged narrow. What stays here is
 * only what needs a composition: the local that tells a pane how wide it is, and the approval-card
 * width derived from it.
 *
 * Before this split, the only width-aware code was the bubble cap, which took `screenWidthDp`
 * directly — on a 900dp tablet that made bubbles 714dp wide (a line of text across the whole screen)
 * because nothing knew the chat was one pane of two.
 */

/** Approval cards are slightly wider than bubbles (0.86 vs 0.82) — they hold buttons. */
internal const val APPROVAL_WIDTH_FRACTION = 0.86f

/**
 * Width of the column the chat is drawn in, in dp — the input to every reading-measure decision
 * (bubble cap, approval card cap). `null` means "not inside a pane": the screen is the column, which
 * is exactly the compact behaviour, so full-screen [ChatScreen] routes need no change.
 */
val LocalContentWidthDp = staticCompositionLocalOf<Int?> { null }

/** The column width the current composable is drawn in. */
@Composable
fun contentColumnDp(): Int =
    LocalContentWidthDp.current ?: LocalConfiguration.current.screenWidthDp

/** Width cap for an approval card: 86% of the column, not of the screen. */
@Composable
fun approvalMaxWidth(): Dp = (contentColumnDp() * APPROVAL_WIDTH_FRACTION).dp
