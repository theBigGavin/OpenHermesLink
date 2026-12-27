package cd.hermes.hermeslink

import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.style.TextOverflow
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.ScaffoldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.role
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.core.graphics.drawable.toBitmap
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.res.stringResource

/**
 * The app's single top-bar/scaffold implementation.
 *
 * This used to be copy-pasted into every screen, each with its own inset handling — which is how
 * the settings tab ended up with a doubled status-bar inset while the other tabs looked fine
 * (only its Scaffold was zeroed, its TopAppBar was not). Insets are now decided in one place:
 *
 * * [embedded] = the screen lives inside [HomeScreen]'s tabs, whose Scaffold already consumed the
 *   status-bar inset, so this one must not add it again;
 * * [embedded] = false for full-screen destinations pushed above the tabs (chat, mini app,
 *   first-run settings) — there this scaffold owns the insets.
 */
@Composable
fun AppScaffold(
    embedded: Boolean,
    topBar: @Composable () -> Unit = {},
    bottomBar: @Composable () -> Unit = {},
    /**
     * Transient feedback (undo after a withdraw, send errors). Reference messengers never keep a
     * banner on screen after the next successful action; a snackbar is the shape they use.
     */
    snackbarHost: @Composable () -> Unit = {},
    content: @Composable (androidx.compose.foundation.layout.PaddingValues) -> Unit,
) {
    val overlaps = statusBarOverlapsWindow()
    Scaffold(
        topBar = topBar,
        bottomBar = bottomBar,
        snackbarHost = snackbarHost,
        // IME is included explicitly. Material's ScaffoldDefaults only covers the system bars, and
        // because the window is edge-to-edge it no longer resizes for the keyboard — without this
        // the chat input row ended up entirely behind the keyboard.
        // The TOP inset is owned by the bar (AppTopBar), never by this Scaffold: with both
        // padding, the bar sat a status-bar height too far down in split screen (owner's phone:
        // barTop=126 and pad=126 in a window whose top is 0 → the title landed at 252).
        contentWindowInsets = when {
            embedded -> WindowInsets.ime
            overlaps -> WindowInsets.systemBars
                .only(WindowInsetsSides.Horizontal + WindowInsetsSides.Bottom)
                .union(WindowInsets.ime)
            // Bottom split pane: the ROM still reports a status-bar inset although the window
            // starts below the whole top pane — keeping it floats the bar a status bar's worth
            // down and leaves a blank band (owner report 2026-10-23, both split orientations).
            else -> WindowInsets.systemBars
                .only(WindowInsetsSides.Horizontal + WindowInsetsSides.Bottom)
                .union(WindowInsets.ime)
        },
        content = content,
    )
}

/**
 * Top bar matching [AppScaffold]: same inset rule, optional back arrow, arbitrary actions.
 *
 * 56dp rather than Material's 64dp. With the status bar on top of it, 64dp read as a lot of
 * chrome before any content on a tall phone; 56dp is the pre-M3 Android height and still leaves
 * room for a 48dp touch target.
 */
@Composable
fun AppTopBar(
    title: String,
    embedded: Boolean,
    /**
     * Second line under the title — the IM convention for transient conversation state
     * ("正在输入"), where Telegram, WhatsApp and Messages all put it. Never a message bubble:
     * typing is not part of the conversation's content.
     */
    subtitle: String? = null,
    onBack: (() -> Unit)? = null,
    /**
     * Replaces the plain title Text with an arbitrary block — used by the chat list for the
     * brand mark (icon over a small wordmark). Kept as a slot rather than a boolean so the bar
     * stays a layout primitive: the screen owns what its title looks like.
     */
    titleContent: (@Composable () -> Unit)? = null,
    /**
     * Makes the title block tappable. The chat's title is the way into the profile page (the
     * convention every messenger uses), so the slot is on the bar rather than a button of its own.
     */
    onTitleClick: (() -> Unit)? = null,
    actions: @Composable RowScope.() -> Unit = {},
) {
    // The status-bar inset is applied geometrically against the bar's OWN screen position — not
    // the window's. In split screen this ROM leaves the window at y=0 with an honest
    // statusTop=126, yet the Scaffold had already put the bar at y=126: padding by the inset
    // again produced the duplicated blank band (measured barTop=126 → content at 252).
    val rootTop = rememberWindowTopPx()
    var barLocalY by remember { mutableIntStateOf(-1) }
    val density = LocalDensity.current
    val rawTopPx = TopAppBarDefaults.windowInsets.getTop(density)
    val barScreenY = if (rootTop.intValue < 0 || barLocalY < 0) -1 else rootTop.intValue + barLocalY
    // A window that does not sit under the status bar owes it nothing (bottom split pane).
    // Sole owner of the top inset (see AppScaffold): the raw status-bar height when this window
    // really sits under it, zero otherwise (bottom split pane, or a pane below the status bar).
    val topPadPx = if (statusBarOverlapsWindow()) rawTopPx else 0
    // Diagnosis for the owner's phone (which no emulator reproduces): the dump carries
    // rootY / bar screen y / raw inset / what was applied.
    val insetSig = remember { arrayOf("") }
    val sig = "w=${rootTop.intValue} bar=$barScreenY raw=$rawTopPx pad=$topPadPx"
    SideEffect {
        WindowProbe.rememberTopBar(rootTop.intValue, barScreenY, rawTopPx, topPadPx)
        if (insetSig[0] != sig) {
            insetSig[0] = sig
            DebugLog.add("insets", sig)
            // Also on logcat: an emulator run can read this without sending a diagnostics
            // message into the owner's real chat.
            android.util.Log.i("HL-insets", sig + " " + WindowProbe.quick())
        }
    }
    Surface(
        color = MaterialTheme.colorScheme.surface,
        modifier = Modifier
            .trackWindowTop(rootTop)
            .onGloballyPositioned { coords ->
                val y = coords.positionInRoot().y.toInt()
                if (barLocalY != y) barLocalY = y
            },
    ) {
        Column {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .then(
                        if (embedded) {
                            Modifier
                        } else {
                            // Horizontal cutout insets still come from the system; only the
                            // top is geometric.
                            Modifier
                                .windowInsetsPadding(
                                    TopAppBarDefaults.windowInsets.only(WindowInsetsSides.Horizontal)
                                )
                                .padding(top = with(density) { topPadPx.toDp() })
                        }
                    )
                    .height(AppTopBarHeight)
                    .padding(horizontal = Ux.space2xs),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (onBack != null) {
                    IconButton(onClick = onBack) {
                        Icon(
                            Icons.Filled.ArrowBack,
                            contentDescription = stringResource(R.string.back),
                            tint = MaterialTheme.colorScheme.onSurface,
                        )
                    }
                }
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .padding(start = if (onBack == null) Ux.spaceSm else Ux.space2xs)
                        .then(
                            if (onTitleClick != null) {
                                Modifier
                                    .clickable(onClick = onTitleClick)
                                    .semantics { role = androidx.compose.ui.semantics.Role.Button }
                            } else {
                                Modifier
                            }
                        ),
                ) {
                    if (titleContent != null) {
                        titleContent()
                    } else {
                        Text(
                            text = title,
                            style = MaterialTheme.typography.titleLarge,
                            color = MaterialTheme.colorScheme.onSurface,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    if (!subtitle.isNullOrBlank()) {
                        Text(
                            text = subtitle,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                actions()
            }
            HorizontalDivider(color = HairlineColor, thickness = 1.dp)
        }
    }
}

/** Compact bar height; one constant so the screens that pad for it cannot disagree. */
val AppTopBarHeight = 56.dp

/**
 * The status-bar inset to pad for, but only the part that actually overlaps this window (px).
 *
 * Some ROMs lay a split-screen pane out *below* the status bar while WindowInsets still
 * reports the full status-bar height — padding by the raw inset then draws a duplicated blank
 * band above the top bar (owner report 2026-10-23, both split orientations; the status bar
 * icons were not even inside the app's window in the report screenshots). AOSP split puts the
 * pane at y=0 so the inset is honest there — which is why the emulator cannot reproduce it.
 * The fix is geometric: overlap = statusBarTop − windowTopOnScreen, clamped at 0.
 *
 * The window position is read after every layout pass (the caller attaches
 * [trackWindowTop] to a root node). Entering/leaving split recreates the activity (no
 * configChanges in the manifest), and divider drags never move the pane's top edge, so a
 * layout-triggered read is always fresh enough. Until the first layout reports back (-1),
 * the raw inset is used — correct for the fullscreen first frame.
 */
/** Holds the window's on-screen y; -1 until the first layout pass reports it. */
@Composable
fun rememberWindowTopPx(): androidx.compose.runtime.MutableIntState =
    remember { mutableIntStateOf(-1) }

/** Attach to any root-level node: keeps [windowTop] equal to the window's y on the display. */
@Composable
fun Modifier.trackWindowTop(windowTop: androidx.compose.runtime.MutableIntState): Modifier {
    val view = LocalView.current
    return this.then(
        Modifier.onGloballyPositioned {
            val loc = IntArray(2)
            view.getLocationOnScreen(loc)
            if (windowTop.intValue != loc[1]) windowTop.intValue = loc[1]
        }
    )
}

/**
 * Whether the app must leave room for the status bar above its own top bar.
 *
 * Fullscreen: yes — the window is edge-to-edge, the status bar is transparent and the app draws
 * its background under it, so the bar has to start below the icons.
 *
 * Multi-window: no. In a split pane the system draws its own opaque strip (status bar or the
 * drag handle) across the top of the window and still reports `statusBars.top` for it, so padding
 * by that value leaves the title a whole strip too low. Measured on the owner's phone with an
 * amber test bar: the amber covered the strip-height gap above the title, and the strip itself
 * (0..126, dark, with the handle dots) belongs to the system, not to us.
 */
@Composable
fun statusBarOverlapsWindow(): Boolean {
    val activity = androidx.compose.ui.platform.LocalContext.current as? android.app.Activity
        ?: return true
    return !runCatching { activity.isInMultiWindowMode }.getOrDefault(false)
}

/**
 * Status-bar padding for a bar whose own screen position is already known.
 *
 * Anchored on where the bar *is on the screen*, not on where the window is: in split screen the
 * owner's ROM leaves the window at y=0 and reports statusTop=126 (honest), but the Scaffold had
 * already placed the top bar at y=126 inside it — padding by the inset again drew a duplicated
 * blank band (measured: `barTop=126`, content landing at 252). The overlap is
 * `statusBarBottom − barTopOnScreen`, clamped at 0, and it is correct for every combination:
 * a bar at 0 (fullscreen, AOSP split) gets the full inset; a bar already below the status bar
 * (any ROM, any window offset) gets none.
 */
fun statusBarOverlapTopPx(rawInsetTopPx: Int, barTopOnScreenPx: Int): Int =
    if (barTopOnScreenPx < 0) rawInsetTopPx else (rawInsetTopPx - barTopOnScreenPx).coerceAtLeast(0)

/**
 * The chat list's brand mark: the launcher icon over a small wordmark.
 *
 * A single flat "HermesLink" string was the title before this; the owner asked for the icon to
 * lead and the name to sit under it as a caption. The adaptive launcher icon is rendered through
 * the platform drawable (not painterResource) because an <adaptive-icon> XML is not a painter
 * resource — it resolves per launcher on API 26+.
 *
 * [compact] is the two-pane list pane (~320dp): the same mark, one step smaller, because that
 * pane also carries the connection chip and the pending badge on the same row.
 */
@Composable
fun BrandMark(compact: Boolean = false) {
    val ctx = LocalContext.current
    val px = with(LocalDensity.current) { 96.dp.roundToPx() }
    val icon = remember(ctx) {
        runCatching {
            ContextCompat.getDrawable(ctx, R.mipmap.ic_launcher)
                ?.toBitmap(px, px)
                ?.asImageBitmap()
        }.getOrNull()
    }
    val iconSize = if (compact) 24.dp else 28.dp
    // Centred as a lockup: the wordmark is wider than the icon, and left-aligning both left the
    // icon hanging off the text's left edge (owner, 2026-10-28: "这俩是不是应该水平居中").
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        if (icon != null) {
            Image(
                bitmap = icon,
                contentDescription = stringResource(R.string.app_name),
                modifier = Modifier
                    .size(iconSize)
                    .clip(RoundedCornerShape(if (compact) 6.dp else 7.dp)),
            )
        }
        androidx.compose.foundation.layout.Spacer(Modifier.height(Ux.space2xs))
        Text(
            text = stringResource(R.string.app_name),
            style = MaterialTheme.typography.labelSmall,
            fontSize = if (compact) 10.sp else 11.sp,
            lineHeight = if (compact) 12.sp else 13.sp,
            letterSpacing = 0.5.sp,
            fontWeight = androidx.compose.ui.text.font.FontWeight.Medium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
        )
    }
}
