package cd.hermes.hermeslink

import android.app.Activity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

/**
 * Geometry of the window the UI is currently drawn in — captured live when a diagnostics dump is
 * taken, not from memory of a composition.
 *
 * Why this exists: a split-screen report on one OEM ROM showed a duplicated blank band above the
 * top bar, and no emulator can reproduce it (AOSP reports honest insets there). The numbers that
 * decide it are: where the window actually starts on the display, what the system reports as the
 * status-bar and cutout insets, and where the top bar ended up as a result. Guessing between
 * "ROM misreports the inset" and "the app pads twice" from a screenshot is a round trip per
 * guess; these five numbers settle it in one dump.
 */
object WindowProbe {

    @Volatile private var ref: java.lang.ref.WeakReference<Activity>? = null

    /** Values the top bar used on its last layout pass (px). */
    @Volatile var windowTopPx: Int = -1
    @Volatile var rawInsetTopPx: Int = -1
    @Volatile var padTopPx: Int = -1
    @Volatile var barTopPx: Int = -1

    fun attach(activity: Activity) {
        ref = java.lang.ref.WeakReference(activity)
    }

    fun detach() {
        ref = null
    }

    fun rememberTopBar(rootTop: Int, barScreenY: Int, rawTop: Int, pad: Int) {
        windowTopPx = rootTop
        barTopPx = barScreenY
        rawInsetTopPx = rawTop
        padTopPx = pad
    }

    fun report(): String = runCatching { reportOrThrow() }
        .getOrElse { "window=(probe failed: ${it.javaClass.simpleName}) bar=(n/a)" }

    /**
     * The same window facts in one line for logcat: an emulator run can then be compared with
     * the owner's phone without sending a diagnostics message into the real chat.
     */
    fun quick(): String = runCatching {
        val a = ref?.get() ?: return@runCatching "quick=(no activity)"
        val loc = IntArray(2)
        a.window.decorView.getLocationOnScreen(loc)
        val visible = android.graphics.Rect()
        a.window.decorView.getWindowVisibleDisplayFrame(visible)
        val b = a.windowManager.currentWindowMetrics.bounds
        "decorY=${loc[1]} visTop=${visible.top} bounds=[${b.left},${b.top}][${b.right},${b.bottom}] " +
            "multi=${a.isInMultiWindowMode}"
    }.getOrElse { "quick=(failed: ${it.javaClass.simpleName})" }

    private fun reportOrThrow(): String {
        val activity = ref?.get() ?: return "window=(no activity) bar=(no activity)"
        val bounds = runCatching { activity.windowManager.currentWindowMetrics.bounds }.getOrNull()
        val decorLoc = IntArray(2)
        runCatching { activity.window.decorView.getLocationOnScreen(decorLoc) }
        val visibleFrame = android.graphics.Rect()
        runCatching { activity.window.decorView.getWindowVisibleDisplayFrame(visibleFrame) }
        val insets = runCatching {
            ViewCompat.getRootWindowInsets(activity.window.decorView)
        }.getOrNull()
        val statusTop = insets?.getInsets(WindowInsetsCompat.Type.statusBars())?.top ?: -1
        val statusVisible = insets?.isVisible(WindowInsetsCompat.Type.statusBars()) ?: false
        val tappableTop = insets?.getInsets(WindowInsetsCompat.Type.tappableElement())?.top ?: -1
        val cutoutTop = insets?.getInsets(WindowInsetsCompat.Type.displayCutout())?.top ?: -1
        // LEFT/RIGHT matter as much as TOP on a rotated phone: the owner's OnePlus 8T shows a
        // full-height black band on the left in landscape, and "which side is the cutout on, and
        // how wide" is the first number needed to tell a cutout inset from a letterboxed window.
        val cut = insets?.getInsets(WindowInsetsCompat.Type.displayCutout())
        val cutL = cut?.left ?: -1
        val cutR = cut?.right ?: -1
        val sysL = insets?.getInsets(WindowInsetsCompat.Type.systemBars())?.left ?: -1
        val sysR = insets?.getInsets(WindowInsetsCompat.Type.systemBars())?.right ?: -1
        val navBottom = insets?.getInsets(WindowInsetsCompat.Type.navigationBars())?.bottom ?: -1
        val density = activity.resources.displayMetrics.density
        val inMulti = runCatching { activity.isInMultiWindowMode }.getOrDefault(false)
        val b = bounds?.let { "[${it.left},${it.top}][${it.right},${it.bottom}]" } ?: "?"
        // decorY / visTop are the other two ways Android can describe "where does my window start":
        // on a bottom split pane one of the three is usually honest even when another is not.
        return "window=$b decorY=${decorLoc[1]} visTop=${visibleFrame.top} multiWindow=$inMulti " +
            "density=$density statusTop=$statusTop statusVisible=$statusVisible " +
            "tappableTop=$tappableTop cutoutTop=$cutoutTop cutoutL=$cutL cutoutR=$cutR " +
            "sysL=$sysL sysR=$sysR navBottom=$navBottom " +
            "bar: rootY=$windowTopPx barTop=$barTopPx raw=$rawInsetTopPx pad=$padTopPx"
    }
}
