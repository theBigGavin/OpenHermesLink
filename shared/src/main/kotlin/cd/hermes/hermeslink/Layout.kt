package cd.hermes.hermeslink

/**
 * How many panes a width gets — the one rule, shared by the phone and the Mac.
 *
 * The phone had this since the foldable work (`Adaptive.kt`); the desktop hard-coded "two columns,
 * list 300dp" and never looked at its width, so dragging a Mac window narrow squeezed 300dp of list
 * until the chat was unusable. The numbers matched by coincidence — two copies of the same list
 * rule — which is exactly the kind of duplication that looks like agreement until one side changes.
 *
 * Only the *decision* lives here. What a tier looks like (a route swap on a phone, a collapsed
 * sidebar on a Mac) stays in each client: that part is genuinely different.
 *
 * | mode     | width       | layout                                              |
 * |----------|-------------|-----------------------------------------------------|
 * | compact  | < 600dp     | one pane (phone route, narrow Mac window)           |
 * | medium   | 600–839dp   | list 320–360dp + chat                               |
 * | expanded | ≥ 840dp     | list 320–360dp + chat, chat fills the pane          |
 *
 * The chat column has no width cap: a wide window gives more room to the conversation, and the
 * bubble/approval widths are still fractions of the column (so they grow with it). The owner's rule
 * (2026-11-06) is that the chat area must not be centred into a narrower reading column.
 */
enum class LayoutMode { COMPACT, MEDIUM, EXPANDED }

/**
 * The layout a width gets. [listWidthDp] is 0 in compact (there is no second pane).
 */
data class LayoutPlan(
    val mode: LayoutMode,
    val listWidthDp: Int,
) {
    /** Two panes on screen at once — the list keeps a column instead of being a route. */
    val twoPane: Boolean get() = mode != LayoutMode.COMPACT
}

const val ADAPTIVE_MEDIUM_MIN_DP = 600
const val ADAPTIVE_EXPANDED_MIN_DP = 840
const val ADAPTIVE_LIST_MIN_DP = 320
const val ADAPTIVE_LIST_MAX_DP = 360

fun layoutFor(widthDp: Int): LayoutPlan {
    val mode = when {
        widthDp < ADAPTIVE_MEDIUM_MIN_DP -> LayoutMode.COMPACT
        widthDp < ADAPTIVE_EXPANDED_MIN_DP -> LayoutMode.MEDIUM
        else -> LayoutMode.EXPANDED
    }
    return LayoutPlan(
        mode = mode,
        listWidthDp = if (mode == LayoutMode.COMPACT) 0 else listWidthFor(widthDp),
    )
}

/**
 * The list column: 38% of the window, clamped to 320–360dp. A percentage alone would give a 456dp
 * list on a 1200dp tablet (chat squeezed for no reason); a fixed 360 alone would leave 240dp of chat
 * at exactly 600dp.
 */
fun listWidthFor(widthDp: Int): Int =
    (widthDp * 38 / 100).coerceIn(ADAPTIVE_LIST_MIN_DP, ADAPTIVE_LIST_MAX_DP)

/**
 * The chat pane's usable width: the pane itself. [plan] stays in the signature so both clients keep
 * one call shape, but there is no cap any more — a wide window is a wide conversation.
 */
@Suppress("UNUSED_PARAMETER")
fun contentWidthDp(paneWidthDp: Int, plan: LayoutPlan): Int = paneWidthDp
