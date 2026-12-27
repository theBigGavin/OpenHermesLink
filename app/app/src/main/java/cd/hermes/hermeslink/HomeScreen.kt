package cd.hermes.hermeslink

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Apps
import androidx.compose.material.icons.filled.Chat
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.material.icons.filled.Task
import androidx.compose.material.icons.filled.MoreHoriz
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.ListItem
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.key
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.Dp
import androidx.core.view.ViewCompat
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import cd.hermes.hermeslink.ui.Ux

/**
 * The app's home: four tabs, one job each.
 *
 * Before this, everything hung off a single contact list with two icon buttons in the top bar
 * (mini apps, terminal) — the entries were hidden in a place nobody looks, and the top bar had no
 * room left for the actions that belong to the current screen.
 *
 * Chats is the home tab because that is what the app is for; mini apps, the SSH terminal and
 * settings are peers, not decorations on the chat list. Opening a chat, a mini app, or a
 * full-screen terminal pushes a destination above the tabs, so the back gesture always returns
 * to the tab that launched it.
 */
enum class HomeTab { CHATS, TERMINAL, APPS, SETTINGS }

/**
 * 横屏刘海压到屏幕底边时，rail 最下面那颗要额外让开的高度。
 *
 * 系统给的 displayCutout inset 在 ROTATION_90 上只报 START（本机实测 cutoutL=136px，
 * 底边那段缺失），所以不能靠 `safeDrawing.bottom` —— 它只有 66px 的导航条，齿轮仍会压在
 * 左下角的刘海口上。这里直接读 boundingRects：只取**贴住窗口底边**的那个矩形，返回它的高度；
 * 刘海不压底（竖屏）就是 0。数值来自当场几何，不写死像素。
 */
@Composable
private fun railCornerClearance(): Dp {
    val view = LocalView.current
    val density = LocalDensity.current
    val px = runCatching {
        val h = view.height
        ViewCompat.getRootWindowInsets(view)?.displayCutout?.boundingRects
            ?.filter { it.bottom >= h - 1 }
            ?.maxOfOrNull { it.height() } ?: 0
    }.getOrDefault(0)
    return with(density) { px.toDp() }
}

@Composable
fun HomeScreen(
    store: SecureStore,
    pinEnabled: Boolean,
    onChangePin: () -> Unit,
    onDisablePin: () -> Unit,
    onOpenChat: (String, String) -> Unit,
    onOpenMiniApp: (MiniApp) -> Unit,
    onConfigured: () -> Unit,
    /** Settings is a route now (R6), not a tab. */
    onSettings: () -> Unit = {},
    onSearch: () -> Unit = {},
    /** 会话详情页：两栏布局里点聊天标题栏也要能进去。 */
    onOpenProfile: (String, String) -> Unit = { _, _ -> },
) {
    var tab by rememberSaveable { mutableStateOf(HomeTab.CHATS.name) }
    val current = runCatching { HomeTab.valueOf(tab) }.getOrDefault(HomeTab.CHATS)
    // v0.3 §3: one breakpoint decision, taken here for the whole tab host. Medium/expanded draw the
    // chat list as a fixed column next to the chat instead of as a pushed route.
    val plan = layoutFor(LocalConfiguration.current.screenWidthDp)
    // The chat shown in the right-hand pane. Nothing is selected on a fresh wide window: opening a
    // random conversation would be a claim about what the user wants to read.
    var paneNode by rememberSaveable { mutableStateOf("") }
    var paneProfile by rememberSaveable { mutableStateOf("") }
    // Let the delivery step show the queue without leaving Chats (a tap on a row bounces back).
    var showQueue by remember { mutableStateOf(false) }
    val select: (HomeTab) -> Unit = { tab = it.name }
    // Back inside a tab goes to Chats, not out of the app. Before Settings became a tab this
    // never mattered (leaving it popped a route); as a tab, the system Back exited HermesLink from
    // a screen the user had just opened with a tap (measured by device_settings_ime).
    androidx.activity.compose.BackHandler(
        enabled = showQueue || current != HomeTab.CHATS || (plan.twoPane && paneProfile.isNotBlank()),
    ) {
        // In a pane, Back means "close the chat I am reading", the same gesture a phone uses to
        // leave a chat — not "throw me out of the tab I am already in".
        if (showQueue) showQueue = false
        else if (plan.twoPane && paneProfile.isNotBlank()) paneProfile = ""
        else select(HomeTab.CHATS)
    }

    // While the keyboard is up the tab bar is unreachable — it sits behind the IME (measured
    // 0.1.106: bar occupies y 2127..2337, IME top edge is 1517) — yet leaving it in the layout
    // still costs its height twice: this Scaffold reserves it in `pad`, and the embedded screen's
    // own Scaffold reserves WindowInsets.ime, which already covers that strip. The settings
    // column therefore stopped 273px (210 bar + 63 gesture bar) above the keyboard, and the gap
    // showed as a blank band of app background. Dropping the bar while the IME is up makes the
    // inset count exactly once and reclaims the strip.
    val imeVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0

    // Same geometric rule as AppTopBar: the status-bar inset is applied against where this
    // Scaffold's content actually starts on the screen, so a split-screen pane that already
    // sits below the status bar does not get a second blank band (owner report 2026-10-23).
    val windowTop = rememberWindowTopPx()
    val density = LocalDensity.current
    // statusBars, not safeDrawing: this ROM reports a display cutout of its own on top of the
    // status bar (statusTop=126 AND cutoutTop=126, measured on the owner's phone), so safeDrawing
    // is 252 — a whole extra status bar of blank above the top bar. The bar must sit below the
    // status bar, and the cutout is already inside it.
    val rawTopPx = WindowInsets.statusBars.getTop(density)
    val topInsetPx = if (statusBarOverlapsWindow()) rawTopPx else 0

    // 宽屏（平板/折叠屏展开）导航在**左边**：底部条是手机姿态的约定，
    // 在 600dp 以上会与"列表在左、内容在右"的两栏布局打架（主菜单跑到屏幕底部中间）。
    //
    // 横屏手机也用 rail（owner, 2026-11-02 二次判定：851×393dp 上底部条吃掉 80dp 高度，
    // 可操作面积打了折；导航该占"多出来的那一维"——横屏多的是宽度，所以导航走左边）。
    // 上一版按高度砍掉 rail 是为了躲"左侧一条空白"，那条空白的真因不是 rail 本身，而是
    // 整列内容被刘海内缩了 49dp（实测 cutout 只剩左下角 Rect(0,944-136,1080)，纵向中段本是空的）。
    // 现在 rail 的**内容**不做水平内缩（图标在自己 80dp 里居中），只用纵向底边让开那个角。
    val useRail = plan.twoPane
    Scaffold(
        modifier = Modifier.trackWindowTop(windowTop),
        // The tab screens below draw their own top bar; if both this Scaffold and theirs apply
        // the status-bar inset, the top bar ends up with a status bar's worth of empty space
        // above the title. Insets are consumed exactly once: here for top/horizontal, and by
        // NavigationBar for the bottom.
        contentWindowInsets = (
            // Horizontal insets are consumed differently depending on the navigation shape
            // (owner, 2026-11-02, OnePlus 8T landscape: a pure-black band on the left AND a second
            // blank inside the rail). The rail is a SURFACE, not content: padding it as content
            // leaves the cutout band painted by the window (black) while the rail's own icons get
            // inset a second time. So the START side belongs to the rail (it paints edge to edge
            // and lets its content sit centred), and only the END side is left to this Scaffold.
            if (useRail) WindowInsets.safeDrawing.only(WindowInsetsSides.End)
            else WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal)
            ).union(WindowInsets(top = topInsetPx)),
        bottomBar = {
            // Unreachable behind the IME, and its height is already inside WindowInsets.ime —
            // see the note on `imeVisible` above.
            if (!imeVisible && !useRail) {
                NavigationBar {
                    NavigationBarItem(
                        selected = current == HomeTab.CHATS,
                        onClick = { select(HomeTab.CHATS) },
                        // Total unread across chats (P0-4). The launcher icon badge follows from the
                        // per-chat notifications the foreground service posts; this one is in-app.
                        icon = {
                            if (Link.unreadTotal > 0) {
                                BadgedBox(badge = {
                                    Badge {
                                        Text(
                                            if (Link.unreadTotal > 99) "99+"
                                            else Link.unreadTotal.toString()
                                        )
                                    }
                                }) { Icon(Icons.Filled.Chat, contentDescription = null) }
                            } else {
                                Icon(Icons.Filled.Chat, contentDescription = null)
                            }
                        },
                        label = { Text(stringResource(R.string.tab_chats)) },
                    )
                    // No Decisions tab (owner, 2026-10-25): it cost a slot in the daily nav for a
                    // queue that is only interesting when it is non-empty, and the header chip in
                    // Chats already shows the count and opens it. Three tabs, one entry point.
                    NavigationBarItem(
                        selected = current == HomeTab.TERMINAL,
                        onClick = { select(HomeTab.TERMINAL) },
                        icon = { Icon(Icons.Filled.Terminal, contentDescription = null) },
                        label = { Text(stringResource(R.string.tab_terminal)) },
                    )
                    // Four tabs, no "More" drawer (owner, 2026-10-25): More existed only to hold
                    // minis + settings, so every entry cost an extra tap and a screen that had no
                    // content of its own. Four is still inside the five-slot budget he called fine.
                    NavigationBarItem(
                        selected = current == HomeTab.APPS,
                        onClick = { select(HomeTab.APPS) },
                        icon = { Icon(Icons.Filled.Apps, contentDescription = null) },
                        label = { Text(stringResource(R.string.tab_miniapps)) },
                    )
                    NavigationBarItem(
                        selected = current == HomeTab.SETTINGS,
                        onClick = { select(HomeTab.SETTINGS) },
                        icon = { Icon(Icons.Filled.Settings, contentDescription = null) },
                        label = { Text(stringResource(R.string.tab_settings)) },
                    )
                }
            }
        },
    ) { pad ->
        Row(Modifier.padding(pad).fillMaxSize()) {
        if (useRail) {
            NavigationRail(
                containerColor = MaterialTheme.colorScheme.surfaceContainer,
                // 背景画到屏幕边缘，内容**不做水平内缩**：横屏手机的刘海只是左下角一个小口
                // （Rect(0,944-136,1080)），整列内缩 49dp 就变成 owner 看到的那条"左侧空白"。
                // 让开的方式改成纵向：只有底边真的被占（nav bar 或角落刘海）时才把内容垫上去，
                // 底部那颗 Settings 因此不会压在刘海口里 —— 顶部三颗的位置一点不动。
                windowInsets = WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom),
            ) {
                Spacer(Modifier.height(Ux.spaceXs))
                NavRailItem(HomeTab.CHATS, current, Link.unreadTotal) { select(HomeTab.CHATS) }
                NavRailItem(HomeTab.TERMINAL, current, 0) { select(HomeTab.TERMINAL) }
                NavRailItem(HomeTab.APPS, current, 0) { select(HomeTab.APPS) }
                Spacer(Modifier.weight(1f))
                NavRailItem(HomeTab.SETTINGS, current, 0) { select(HomeTab.SETTINGS) }
                Spacer(Modifier.height(Ux.spaceXs))
                // 左下角刘海压底时把整列再抬一段（见 railCornerClearance）；竖屏这里是 0。
                Spacer(Modifier.height(railCornerClearance()))
            }
            VerticalDivider(color = HairlineColor)
        }
        Box(Modifier.weight(1f).fillMaxHeight()) {
            when {
                current == HomeTab.CHATS && showQueue -> PendingQueueScreen(
                    onBack = { showQueue = false },
                    // (node, profile) — the order every other caller uses. Swapped here, the row
                    // navigated to chat/<profile>/<node> and opened nothing (owner: "点击待决列表项
                    // 跳转有问题"). The queue used to be its own tab, so this path was only reached
                    // from the header chip and nobody exercised it.
                    onOpenChat = { node, profile ->
                        showQueue = false
                        onOpenChat(node, profile)
                    },
                )
                current == HomeTab.APPS -> MiniAppsScreen(
                    onOpen = onOpenMiniApp,
                    onBack = { select(HomeTab.CHATS) },
                    embedded = true,
                )
                current == HomeTab.SETTINGS -> SettingsScreen(
                    store = store,
                    onDone = { select(HomeTab.CHATS) },
                    embedded = true,
                    pinEnabled = pinEnabled,
                    onChangePin = onChangePin,
                    onDisablePin = onDisablePin,
                )
                current == HomeTab.TERMINAL -> TerminalScreen(
                    store = store,
                    embedded = true,
                    onBack = { select(HomeTab.CHATS) },
                )
                // Two panes only for the chats tab, and only above 600dp. Stated explicitly:
                // relying on "everything else was matched above" is how a wide window silently
                // loses the terminal or the settings page.
                current == HomeTab.CHATS && plan.twoPane -> Row(Modifier.fillMaxSize()) {
                    Box(Modifier.width(plan.listWidthDp.dp).fillMaxHeight()) {
                        ContactsScreen(
                            store = store,
                            // Tapping a row swaps the right pane; the list stays where it is, which
                            // is the whole point of a two-pane layout.
                            onOpenChat = { node, profile ->
                                paneNode = node
                                paneProfile = profile
                            },
                            onSettings = onSettings,
                            onSearch = onSearch,
                            // The header chip is the queue's only entry point now.
                            onOpenQueue = { showQueue = true },
                            narrow = true,
                            // 双栏时把右侧正在显示的会话交给列表高亮，两边状态一致。
                            selectedId = if (paneProfile.isBlank()) null else "$paneNode/$paneProfile",
                        )
                    }
                    // Hairline, not a shadow: M3's divider already is one dp of the hairline token, and
                    // a hand-written thickness here is what `token_hygiene_test` exists to stop.
                    VerticalDivider(color = HairlineColor)
                    Box(Modifier.weight(1f).fillMaxHeight()) {
                        if (paneProfile.isBlank()) {
                            cd.hermes.hermeslink.ui.EmptyState(
                                title = stringResource(R.string.adaptive_pick_title),
                                reason = stringResource(R.string.adaptive_pick_reason),
                                modifier = Modifier.align(Alignment.Center),
                            )
                        } else {
                            ChatPane(
                                node = paneNode,
                                profile = paneProfile,
                                store = store,
                                onOpenProfile = onOpenProfile,
                            )
                        }
                    }
                }
                else -> ContactsScreen(
                    store = store,
                    onOpenChat = onOpenChat,
                    onSettings = onSettings,
                    onSearch = onSearch,
                    // The header chip is the queue's only entry point now.
                    onOpenQueue = { showQueue = true },
                )
                }
            }
        }
        }   // Row（Rail + 内容）
    }



/**
 * One chat inside the right-hand pane of a two-pane window (v0.3 §3).
 *
 * Two jobs beyond calling [ChatScreen]:
 *  * `key(node, profile)` — the draft, the selection mode and the scroll position belong to ONE
 *    conversation. Without the key, switching chats in the pane would carry the previous chat's
 *    half-typed draft into the next one (a pushed route gets this for free by being recreated).
 *  * [LocalContentWidthDp] — the pane's own width. Every reading measure (bubble cap, approval card
 *    cap) derives from it, so the fractions scale with the pane instead of the screen. There is no
 *    content cap: the chat fills the whole right-hand column (owner, 2026-11-06).
 */
@Composable
private fun ChatPane(
    node: String,
    profile: String,
    store: SecureStore,
    onOpenProfile: (String, String) -> Unit,
) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val column = maxWidth.value.toInt()
        Box(Modifier.fillMaxSize().debugSize("内容列")) {
            CompositionLocalProvider(LocalContentWidthDp provides column) {
                key(node, profile) {
                    ChatScreen(
                        node = node,
                        profile = profile,
                        store = store,
                        onBack = {},
                        embedded = true,
                        onOpenProfile = { onOpenProfile(node, profile) },
                    )
                }
            }
        }
    }
}

/** 左侧导航栏的一项。宽度足够时用它替代底部 NavigationBarItem。 */
@Composable
private fun NavRailItem(
    tab: HomeTab,
    current: HomeTab,
    badge: Int,
    onClick: () -> Unit,
) {
    val icon = when (tab) {
        HomeTab.CHATS -> Icons.Filled.Chat
        HomeTab.TERMINAL -> Icons.Filled.Terminal
        HomeTab.APPS -> Icons.Filled.Apps
        HomeTab.SETTINGS -> Icons.Filled.Settings
    }
    val label = when (tab) {
        HomeTab.CHATS -> stringResource(R.string.tab_chats)
        HomeTab.TERMINAL -> stringResource(R.string.tab_terminal)
        HomeTab.APPS -> stringResource(R.string.tab_miniapps)
        HomeTab.SETTINGS -> stringResource(R.string.tab_settings)
    }
    NavigationRailItem(
        selected = current == tab,
        onClick = onClick,
        icon = {
            if (badge > 0) {
                BadgedBox(badge = { Badge { Text(if (badge > 99) "99+" else badge.toString()) } }) {
                    Icon(icon, contentDescription = null)
                }
            } else {
                Icon(icon, contentDescription = null)
            }
        },
        label = { Text(label, style = MaterialTheme.typography.labelSmall) },
        alwaysShowLabel = true,
    )
}
