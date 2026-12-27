package cd.hermes.hermeslink

/**
 * The decisions side panel's geometry, kept out of the composable so it can be pinned by a unit
 * test — "88% on a phone, 320dp on a pad" is a product rule, not something to eyeball on a device.
 */
const val DECISION_PANEL_PAD_MIN_DP = 600
const val DECISION_PANEL_PAD_WIDTH_DP = 320
const val DECISION_PANEL_PHONE_FRACTION = 0.88f

/** Visible/touch height of the edge handle; the gesture band is centred on it. */
const val DECISION_HANDLE_HEIGHT_DP = 96

/**
 * Vertical extent of the right-edge gesture band, in dp. The system only honours an exclusion
 * rectangle up to 200dp tall (`setSystemGestureExclusionRects`: "the system will put a limit of
 * 200dp on the vertical extent of the exclusions it takes into account"), so this is a hard
 * ceiling, not a taste value: an all-height rect is silently clamped and excludes nothing.
 */
const val DECISION_GESTURE_BAND_HEIGHT_DP = 200

/**
 * Width (dp) the decisions panel occupies.
 *
 * - collapsed → 0 (the panel is not on screen)
 * - pad/desktop (≥600dp) → a fixed 320dp column; the chat gives up the width, both are on screen
 * - phone → 88% of the screen, leaving a 12% strip of scrim to tap away
 */
fun decisionPanelWidthDp(screenWidthDp: Int, isExpanded: Boolean): Int {
    if (!isExpanded) return 0
    if (screenWidthDp >= DECISION_PANEL_PAD_MIN_DP) return DECISION_PANEL_PAD_WIDTH_DP
    return (screenWidthDp * DECISION_PANEL_PHONE_FRACTION).toInt()
}

/**
 * The chat column the pad must keep once the panel docks beside it (A-385).
 *
 * Below this the panel covers the chat instead (the phone form): a 700dp window leaves ~300dp of
 * pane, and taking a 320dp column out of that squeezed the chat to 0dp (the panel composed but was
 * never drawn).
 */
const val DECISION_PANEL_DOCK_MIN_CHAT_DP = 360

/**
 * Whether the pane is wide enough for the panel to DOCK as a third column instead of covering the
 * chat (A-385). The pad design is "list + chat + panel side by side"; covering is the fallback for
 * panes too narrow to hold all three (the 700dp case). The threshold is the fixed panel width plus
 * the minimum chat column, so docking never squeezes the chat below [DECISION_PANEL_DOCK_MIN_CHAT_DP].
 */
fun decisionPanelDocks(paneWidthDp: Int): Boolean =
    paneWidthDp >= DECISION_PANEL_PAD_WIDTH_DP + DECISION_PANEL_DOCK_MIN_CHAT_DP

/**
 * Whether the panel should be OPEN (docked as the third column) the moment the chat is entered
 * (A-419).
 *
 * Before this, the panel started closed on every form factor, so a pad that could show all three
 * columns still opened two — the owner read 0.7.97 as "Pad 三栏结构没做". The pad default is now
 * docked whenever a column can fit beside the chat ([decisionPanelDocks]) AND the window is a pad
 * ([DECISION_PANEL_PAD_MIN_DP]); a phone, or a pane too narrow to keep the chat's minimum column,
 * still starts collapsed and keeps the edge handle as the visible cover-form entry.
 *
 * [userCollapsed] wins over the default: once the user folds the panel in this conversation it stays
 * folded on re-entry (persisted per conversation by `DecisionPanelPrefs`).
 */
fun decisionPanelStartsDocked(
    paneWidthDp: Int,
    screenWidthDp: Int,
    userCollapsed: Boolean,
): Boolean = screenWidthDp >= DECISION_PANEL_PAD_MIN_DP &&
    decisionPanelDocks(paneWidthDp) &&
    !userCollapsed

/**
 * How long a decision has been waiting, as the one compact label the list row shows.
 *
 * Rounds down: "已等 6h" must not claim 7h at 6h01. A missing/unparseable timestamp reads as 0,
 * which the row renders as "刚刚" rather than a bogus duration.
 */
fun formatWaiting(waitingMs: Long): String {
    val minutes = (waitingMs.coerceAtLeast(0L)) / 60_000L
    return when {
        minutes < 1 -> "刚刚"
        minutes < 60 -> "已等 ${minutes}m"
        minutes < 60 * 24 -> "已等 ${minutes / 60}h"
        else -> "已等 ${minutes / (60 * 24)}d"
    }
}
