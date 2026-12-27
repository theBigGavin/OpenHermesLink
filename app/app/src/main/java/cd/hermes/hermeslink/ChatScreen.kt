package cd.hermes.hermeslink

import android.graphics.Rect
import android.os.Build
import android.view.View
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.AttachFile
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.withFrameNanos
import kotlin.math.abs
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.changedToUpIgnoreConsumed
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.layout.positionInWindow
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.data.OutboxState
import cd.hermes.hermeslink.ui.AppBubble
import cd.hermes.hermeslink.ui.MenuPoint
import cd.hermes.hermeslink.ui.clampMenuTopLeft
import cd.hermes.hermeslink.ui.menuOffsetPx
import cd.hermes.hermeslink.ui.ChatGrouping
import cd.hermes.hermeslink.ui.ChatRowDecoration
import cd.hermes.hermeslink.ui.ChatRowInput
import cd.hermes.hermeslink.ui.ReceiptState
import cd.hermes.hermeslink.ui.Receipts
import cd.hermes.hermeslink.ui.BubbleChatPadding
import cd.hermes.hermeslink.ui.OutboxBubble
import cd.hermes.hermeslink.ui.QuoteHeader
import cd.hermes.hermeslink.ui.presenceText
import androidx.compose.runtime.collectAsState
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.launch

/**
 * How long a cold chat may show a placeholder instead of painting the local bubble alone.
 *
 * Long enough for the first history page on a normal link (~390 ms measured), short enough that a
 * broken link still shows the composer and the queue rather than a spinner forever.
 */
private const val COLD_START_MAX_MS = 600L

/** 到达判定要记住多少行身份：只需覆盖本地行→确认行交接的几帧。 */
private const val MAX_SEEN_ARRIVAL_ROWS = 512

/**
 * 常驻状态浮层的固定高度（#108）。浮层本身与消息列表的顶部内边距共用这一个值，
 * 不允许两处各写一份。
 */
internal val ChatStatusBarHeight = Ux.spaceXl

/** Width of the right-edge band that pulls the decisions panel out. */
private const val RIGHT_EDGE_PULL_BAND_DP = 24

/**
 * Pull the decisions panel out by dragging left from the right edge of the chat.
 *
 * Two things must both be true, and each was a real failure before this existed:
 *  * only a mostly-horizontal drag that starts inside the ~24dp band is intercepted; a vertical
 *    scroll (the timeline) is left alone, so the gesture cannot steal the list;
 *  * the band is registered with [android.view.View.setSystemGestureExclusionRects]. On Android
 *    10+ the system back gesture owns the right edge and would consume the swipe before Compose
 *    saw it — "划不出来" was the OS, not the detector.
 *
 * The exclusion is only as tall as [DECISION_GESTURE_BAND_HEIGHT_DP] (200dp), centred on the
 * handle. That is a platform limit, not a choice: the system ignores the part of an exclusion
 * rectangle taller than 200dp, so the old full-height rect excluded nothing and a right-edge swipe
 * was treated as system back. Swipes outside that vertical band remain system back — by design.
 *
 * The exclusion is placed on the host `View` (in view coordinates) and cleared on dispose, so a
 * list/settings page never keeps the right edge excluded.
 */
private fun View.excludeRightEdgeForBackGesture(rects: List<Rect>) {
    // setSystemGestureExclusionRects is API 29+; below Q the call throws NoSuchMethodError.
    // Pre-Q has no system back gesture, so the right edge is ours anyway.
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        systemGestureExclusionRects = rects
    }
}

@Composable
private fun Modifier.rightEdgePullToOpen(enabled: Boolean, onOpen: () -> Unit): Modifier {
    val view = LocalView.current
    val density = LocalDensity.current
    val bandPx = with(density) { RIGHT_EDGE_PULL_BAND_DP.dp.toPx() }
    val bandHeightPx = with(density) { DECISION_GESTURE_BAND_HEIGHT_DP.dp.toPx() }
    DisposableEffect(view, bandPx, bandHeightPx, enabled) {
        val apply = {
            val w = view.width
            val h = view.height
            if (enabled && w > 0 && h > 0) {
                val left = (w - bandPx).toInt().coerceAtLeast(0)
                val bandH = bandHeightPx.toInt().coerceAtMost(h)
                val top = (h - bandH) / 2
                view.excludeRightEdgeForBackGesture(listOf(Rect(left, top, w, top + bandH)))
            } else {
                view.excludeRightEdgeForBackGesture(emptyList())
            }
        }
        apply()
        view.post { apply() }
        onDispose { view.excludeRightEdgeForBackGesture(emptyList()) }
    }
    return Modifier.pointerInput(enabled, bandPx, bandHeightPx) {
        if (!enabled) return@pointerInput
        val slop = viewConfiguration.touchSlop
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = false)
            if (down.position.x < size.width - bandPx) return@awaitEachGesture
            // Same vertical band as the exclusion rect: a drag outside it belongs to the system
            // back gesture and must not be stolen here.
            val bandTop = (size.height - bandHeightPx) / 2f
            if (down.position.y < bandTop || down.position.y > bandTop + bandHeightPx) {
                return@awaitEachGesture
            }
            var dx = 0f
            var dy = 0f
            while (true) {
                val event = awaitPointerEvent()
                val change = event.changes.firstOrNull { it.id == down.id } ?: break
                if (change.changedToUpIgnoreConsumed()) break
                dx += change.positionChange().x
                dy += change.positionChange().y
                if (abs(dx) > slop && abs(dx) > abs(dy)) {
                    if (dx < 0f) {
                        change.consume()
                        onOpen()
                    }
                    break
                }
                // Vertical dominates: this is the timeline's scroll, not our gesture.
                if (abs(dy) > slop && abs(dy) > abs(dx)) break
            }
        }
    }
}


@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(
    node: String,
    profile: String,
    store: SecureStore,
    onBack: () -> Unit,
    /**
     * Open the chat with this message in view (a search hit), instead of at the newest message.
     * Negative means "normal open".
     */
    jumpToSeq: Long = -1L,
    /**
     * Drawn inside [HomeScreen]'s two-pane window (v0.3) instead of as a pushed route: the outer
     * Scaffold already owns the insets, and there is no back arrow because the list is still on
     * screen next to the chat.
     */
    embedded: Boolean = false,
    /**
     * The way into the profile page. Chat apps open the contact/session details from the title, so
     * the bar's title block is the entry; null in contexts that cannot navigate (two-pane host
     * passes its own).
     */
    onOpenProfile: (() -> Unit)? = null,
) {
    // messagesFor() touches Compose state, so it must be resolved on the main thread and
    // re-resolved when the chat changes.
    var messages by remember {
        mutableStateOf<androidx.compose.runtime.snapshots.SnapshotStateList<Message>>(
            androidx.compose.runtime.mutableStateListOf()
        )
    }
    // Telegram-style selection: long-press a message, then tick any others, then share exactly the
    // ticked set. Sharing used to always mean "the last 20 messages" with no say in it.
    var selectingMessages by remember { mutableStateOf(false) }
    // 重组计数按会话归零：上一条会话的数字会冒充这一条（诊断面板踩过一次"幽灵行"）。
    androidx.compose.runtime.LaunchedEffect(node, profile) { BubbleRenderProbe.reset() }
    // Diagnostic for "why did my tap land on another message": the count of rows currently drawn.
    // Kept cheap and only used to keep selection stable, not shown in the UI.
    val selectedSeqs = remember { androidx.compose.runtime.mutableStateListOf<Long>() }
    // The draft is the ONE value this screen mutates on every keystroke (M-1190). It is kept as a
    // plain MutableState object and read **only** inside the composer composable (`ComposerField`)
    // and the derived send-enabled flag — NOT in the ChatScreen body. Reading it here would make
    // every key invalidate the whole ChatScreen restart scope, re-running the O(history)
    // visibleMessages/shownOutbox/buildTimeline pipeline on a long, attachment-heavy chat. See
    // `ComposerField` and `sendEnabled` below.
    val draftState = remember { mutableStateOf("") }
    // Staged (not yet sent) attachments — the composer's holding area. Nothing here has been
    // uploaded: upload happens at dispatch, so discarding or withdrawing costs zero bytes.
    val staged = remember { androidx.compose.runtime.mutableStateListOf<cd.hermes.hermeslink.data.StagedAttachment>() }
    var error by remember { mutableStateOf<String?>(null) }
    // P1-6: the chat's own link state, so a dead link never looks like a silent agent.
    val linkState by Link.state
    val haptics = androidx.compose.ui.platform.LocalHapticFeedback.current
    // NOT remembered: contacts can land after the chat opens (cold start raced the sync —
    // measured by device_handoff_stop_first), and a latched-empty node makes every
    // node-scoped action in this screen silently dead (立即交接 returned without a request).
    // ONLY when the caller did not say which node. This used to be unconditional, which silently
    // shadowed the `node` parameter: opening chat/m4/default loaded "the first contact with this
    // profile" — i.e. whichever node was most recently active — so every row opened the same chat
    // (owner, 2026-10-27). With (node, profile) as the chat identity the parameter wins.
    val node = node.ifBlank {
        Link.contacts.firstOrNull { it.profile == profile }?.node.orEmpty()
    }
    // M-442: the favorites session is a local, node-less chat. Its (node, profile) still flows
    // through every normal path (send/history/attachments), but the header must not say
    // "favorites · _favorites" nor claim a node presence it can never have.
    val chatContact = Link.contacts.firstOrNull { it.node == node && it.profile == profile }
    // A-502: 收藏夹身份不能只等 `Link.contacts`（异步 REST）—— 冷启动深链进收藏夹时界面先渲染，
    // 约 1.5s 内会被当普通会话画上模型浮层 + 合成 node id。`Link.isFavoritesSession` 读网关声明的
    // 存档坐标（同步），补上这个空窗；联系人到达后 `chatContact.favorites` 自然接管。
    val favorites = chatContact?.favorites == true || Link.isFavoritesSession(node, profile)
    // 收藏夹标题**只取「声明标题」**（网关 manifest 存档 `favorites.title`，再兜底联系人自己的
    // `title`），**绝不回落 `displayTitle`**：它的兜底是「node · profile」，而冷启动时联系人先来自
    // 本地缓存（`seedContactsFromCache` 构造的 Contact 不带 title）→ 会把合成 node id `_favorites`
    // 画进标题栏。A-502 的剩余格（2026-12-03 sweep nightly-20261203-094354 实测 7/8 FAIL：
    // `the header does not print the synthetic node id — _favorites · favorites`）即此。
    val favoritesTitle = Link.favoritesTitleOrBlank(node, profile)
        .ifBlank { chatContact?.title.orEmpty() }
        .ifBlank { profile }
    // issue #21: ask the node what model this chat uses once the link is up. Re-asks on re-link,
    // on chat change, and whenever the socket's subscription set changes — the first ask can be
    // dropped by the gateway's (node, profile) fan-out before this chat is subscribed (A-285),
    // so the re-pull on `subscriptionRevision` is what makes the badge self-heal.
    // A-502: the favorites session has no node and never touches an LLM, so it must not even ask
    // for a runtime (there is no model to report — the overlay is hidden below).
    androidx.compose.runtime.LaunchedEffect(linkState, node, profile, Link.subscriptionRevision.value, favorites) {
        if (linkState == LinkState.LINKED && !favorites) Link.requestRuntime(node, profile)
    }
    var shareUrl by remember { mutableStateOf<String?>(null) }
    // The message being replied to (§P1-3). reply_to has been in the protocol from the start —
    // the gateway even anchors agent replies with it — but there was no way to set it.
    var replyTarget by remember { mutableStateOf<Message?>(null) }
    // §13-① B: a message waiting for a destination. Null when the sheet is closed.
    var forwarding by remember { mutableStateOf<Message?>(null) }
    // Full-screen image viewer state: (images in staged order, start index) — report P1-1.
    var viewer by remember { mutableStateOf<Pair<List<String>, Int>?>(null) }
    val snackbar = remember { SnackbarHostState() }
    // 一次只显示一条 tip：后来的替换前一条，不排队叠加（owner 2026-11-09）。Material 的
    // SnackbarHostState 默认是队列语义，所以在每次展示前先 dismiss 当前那条。
    suspend fun showTip(
        message: String,
        actionLabel: String? = null,
        duration: SnackbarDuration = SnackbarDuration.Short,
    ): SnackbarResult {
        snackbar.currentSnackbarData?.dismiss()
        return snackbar.showSnackbar(message = message, actionLabel = actionLabel, duration = duration)
    }
    // P1-5: an error is transient. The old banner stayed on screen until the screen was left, so
    // "send failed" was still red after the next message went through. One snackbar, then gone.
    LaunchedEffect(error) {
        val text = error ?: return@LaunchedEffect
        showTip(text)
        error = null
    }
    // 状态浮层的实测高度：列表的顶部留白与所有 tip 的锚点都以它为准，不用字体推算。
    var overlayHeightPx by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val focusManager = androidx.compose.ui.platform.LocalFocusManager.current
    // Backward backfill. A cold start renders the newest page, so the top of a long chat is
    // reached one page at a time; `hasOlder` flips false the first time a page comes back short.
    var hasOlder by remember(node, profile) { mutableStateOf(true) }
    var loadingOlder by remember(node, profile) { mutableStateOf(false) }

    // Delivered is about what this device HAS: every message up to the newest one loaded.
    // Read is about what the user has SEEN, and that is the next effect's business (v0.4 UI-1.4) —
    // marking everything read on entry is what made a long chat's unread count collapse instantly.
    LaunchedEffect(messages.size, messages.lastOrNull()?.seq) {
        val newest = messages.lastOrNull()?.seq ?: return@LaunchedEffect
        Link.markDelivered(profile, messages.lastOrNull()?.node, newest)
    }


    // 会话在屏幕上就订阅它自己那一对：联系人 15 秒才刷一次，深链/通知直接进来的新节点会话
    // 在那之前是不订阅的，live 帧一条都收不到（见 Link.ensureSubscribed 的注释）。
    LaunchedEffect(node, profile) {
        runCatching { Link.ensureSubscribed(node, profile) }
    }

    // Safety net: while a chat is open, pull anything newer than what we hold every 15s. The
    // socket normally delivers it first; this only matters when the socket is up but silent.
    LaunchedEffect(node, profile) {
        while (true) {
            kotlinx.coroutines.delay(10_000)
            // 只在 socket 真的安静下来时才补：正常情况下帧比这里快，每 10 秒多一条
            // /api/v1/messages（实测网关日志里每 10 秒一条、一直不停）纯属噪音。
            // catchUp 只在 socket 真的安静下来时才跑；refreshContacts 保留（它自己 30 秒 TTL
            // 一次便宜调用，是交接横幅唯一的定期对账）。
            if (Link.socketSilentForMs() >= 30_000) runCatching { Link.catchUp(node, profile) }
            // Same tick, TTL-gated (30s) to one cheap REST call: the handoff banner follows the
            // SERVER's handoff_state, and this is the only periodic reconciliation that reaches an
            // OPEN chat. The contacts screen's 15s poll never runs while you are reading messages
            // — which is exactly where a banner that missed its terminal broadcast lived on screen
            // until the app was killed (owner, 2026-10-28).
            runCatching { Link.refreshContacts() }
        }
    }
    // Diagnostic (cheap, always on): which chat this screen was actually opened for. The owner hit
    // "every row opens the same chat" and the header alone could not tell node-from-profile.
    androidx.compose.runtime.LaunchedEffect(node, profile) {
        android.util.Log.i("HermesLink", "chat open node=$node profile=$profile")
    }
    // Set true once seedHistory has returned and all merges are in — the signal that fires the
    // one initial jump. A Boolean signal, not a key on `newestSeq`, because newestSeq wobbles
    // (0 → stale mid-load → newest) and each wobble used to re-arm the jump early. Declared up
    // here because the chat-open LaunchedEffect below assigns it.
    var initialJump by remember(node, profile) { mutableStateOf(false) }
    // One REST read fills a chat opened after the fact; everything new arrives over the socket.
    LaunchedEffect(profile) {
        // Drop the stale in-memory list and DB cache FIRST, before anything binds the list to the
        // UI. The old order — assign `messages = messagesFor(profile)`, then seedHistory(forceFresh)
        // — handed the composer the OLD 200-row list, it recomposed and fired the initial jump to
        // the stale tail, and only THEN did forceFresh clear it. Clearing first makes the freshly
        // retrieved list empty, so the jump has nothing to target until the newest page lands.
        // 只在**这个会话还没有内存数据**时清 outbox：原来连 Room 消息缓存一起清，而冷启动
        // 恰恰是内存为空——把唯一能首帧上屏的缓存删掉，首屏只能等网络。门禁实测：接触阶段已
        // `cache write n=25`，开聊却记 `cached=0`，首屏 seededAtMs 一度 13557ms > 2500ms 预算。
        // 消息缓存保留，交给下面的 loadCachedHistory() 先上屏，再由 seedHistory() 对账。
        if (Link.messagesFor(node, profile).isEmpty()) {
            Link.dropSentOutbox(profile)
        }
        messages = Link.messagesFor(node, profile)
        // L1 先上屏并**立刻**允许跳转：本地有缓存时不该等网络。原来 initialJump 挂在
        // seedHistory 之后，跳转被一次 REST 往返拖住，观感是"进去空一下再猛地滚到底"。
        Link.loadCachedHistory(node, profile)
        initialJump = true
        // L2：后台对账。合并进同一个列表，不重排、不动视口 —— 用户已经看到并停在哪儿就停在哪儿。
        // A-391：对账走应用级 scope，用户离开会话不会把在途抓取取消（诊断里原为
        // `rememberCoroutineScope left the composition`）。
        Link.seedHistoryInBackground(node, profile)
        // Draft restore: text AND staged attachments — the draft layer existed but was never
        // wired to the UI, so both used to die with the screen.
        Link.getDraft(node, profile)?.let { d ->
            if (draftState.value.isBlank()) draftState.value = d.text
            if (staged.isEmpty() && !d.attachmentsJson.isNullOrBlank()) {
                staged.addAll(cd.hermes.hermeslink.data.OutboxManager.decodeAttachments(d.attachmentsJson))
            }
        }
    }
    // While this chat is on screen its notifications are redundant, and its warning row is
    // cleared on the way in. Link.openProfile is what Notify consults (report P0-1).
    // "On screen" ends at ON_STOP, not only at dispose: pressing Home keeps the composition
    // alive, and messages for the chat you actually walked away from were silently swallowed
    // (measured by device_notification: fan-out arrived, no notification posted).
    val chatLifecycleOwner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    androidx.compose.runtime.DisposableEffect(profile, chatLifecycleOwner) {
        Link.openProfile = profile
        Link.openNode = node
        Link.lastChatProfile = profile
        Link.lastChatNode = node
        Diagnostics.chatEntered(profile)
        Notify.clear(ctx, node, profile)
        DebugLog.add("chat", "enter profile=$profile")
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            when (event) {
                androidx.lifecycle.Lifecycle.Event.ON_STOP ->
                    if (Link.openProfile == profile && Link.openNode == node) Link.openProfile = null
                androidx.lifecycle.Lifecycle.Event.ON_START -> { Link.openProfile = profile; Link.openNode = node }
                else -> Unit
            }
        }
        chatLifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            chatLifecycleOwner.lifecycle.removeObserver(observer)
            DebugLog.add("chat", "leave profile=$profile")
            if (Link.openProfile == profile && Link.openNode == node) Link.openProfile = null
        }
    }
    // M-1315 `open_chat` 终点：点击列表行（ContactsScreen 的 chatRowTapped）之后，本页绘出的
    // 第一帧。node/profile 变化 = 换会话/重新进入，effect 重启、重新配一次。
    androidx.compose.runtime.LaunchedEffect(node, profile) {
        androidx.compose.runtime.withFrameMillis { UiPerf.chatFirstPainted() }
    }
    // Save the draft (text + staged) when leaving the chat; cleared entries delete the row.
    androidx.compose.runtime.DisposableEffect(profile) {
        onDispose {
            // Process-level scope on purpose: a composition scope is cancelled as the screen
            // leaves, which silently dropped the draft write (§8-① bug 6).
            Link.saveDraftAsync(node, profile, draftState.value, staged.toList())
        }
    }

    // Live outbox stream for THIS profile only. SENT rows are dropped because the chat already
    // shows their server-confirmed message. LOCAL_WITHDRAWN rows are kept on purpose: the
    // WeChat-style 「你撤回了一条消息 · 重新编辑」 placeholder has to hold the row's position so
    // the conversation does not jump when a bubble disappears (recall spec item 1).
    val outboxFlow = remember(node, profile) { Link.observeOutbox(node, profile) }
    val outboxRows by (outboxFlow?.collectAsState(initial = emptyList())
        ?: remember { mutableStateOf(emptyList()) })
    // SENT rows are deliberately NOT filtered out. They used to be dropped on the theory that
    // the gateway's own row would take over the slot — but that row only arrives after a network
    // round trip (seedHistory), so between "outbox flipped to SENT" and "history returned" the
    // bubble vanished and came back. Rendering the SENT row and letting the server row dedupe by
    // seq closes that gap, and it is also what makes "send now" safe: a message the user chose
    // to send immediately must never blink out on its way out.
    // LOCAL_WITHDRAWN is deliberately absent: a withdrawn message is one that never existed, so
    // it gets no placeholder row (report §9-1). The row survives in the outbox only as the undo
    // handle behind the snackbar, and is deleted when that snackbar goes.
    val activeOutbox = outboxRows.filter { row ->
        row.state == OutboxState.LOCAL_PENDING ||
            row.state == OutboxState.SENDING ||
            row.state == OutboxState.FAILED_RETRYABLE ||
            row.state == OutboxState.FAILED ||
            row.state == OutboxState.QUEUED_OFFLINE ||
            row.state == OutboxState.SENT
    }
    // Drives the countdown: only withdrawable bubbles show one, and none at all when the
    // feature is off in Settings (recall spec items 2-3).
    val graceSeconds by remember { mutableStateOf(Link.sendGraceSeconds) }

    // Pushed messages carry no scroll hint; without this the newest reply lands below the fold
    // and the chat looks frozen. Suppressed while selecting: an incoming message (a reply, or the
    // agent's progress updates) would jump the list under the user's finger, so the next tap lands
    // on a different row — which reads as "I cannot select more than two".
    // ---- rendered list + tail following (report P0-2) -------------------------------------
    // The LazyColumn is not `messages`: it carries an optional "load older" header, drops stream
    // rows, and appends the outbox rows. Scrolling to `messages.lastIndex` was therefore off by
    // however many of those extra rows existed and only looked right because LazyColumn clamps.
    // These three lists are the real rendered timeline, computed once and reused by the list, the
    // scroll target and the new-message counter.
    // M-1314：必须是 derivedStateOf，不能是 remember(messages)。`messages` 是 SnapshotStateList，
    // remember 的 key 比较走**内容 equals**：进入会话时本地空列表被换成 Link 的同为空的实例，
    // 空==空 ⇒ 块不重跑 ⇒ 订阅从未建在新实例上，之后 merge 往它 add 的行没有任何读者 ——
    // visibleMessages 永远停在空表，整条时间线不画（门禁现场：mergeIn in=4 而 vis 恒 0，
    // run 20261224-065343-782b）。derivedStateOf 每次求值都读**当前** messages 的内容，
    // 实例替换与内容增长都会失效重算；draft 不写 messages ⇒ M-1310 的「每键不重扫全表」不回退。
    val visibleMessages by remember { derivedStateOf { messages.filter { it.kind != "stream" } } }
    // Only an APP-direction row can supersede a local outbox row. Comparing against every msg_id
    // hid the user's own bubble whenever the agent produced a node message that reused the same
    // id — which is exactly what the "↪ Redirected current run" notice does (measured: rows 2872
    // and 2873 in the store share one msg_id, and the bubble vanished from the phone).
    // A local row may only be retired by a server copy that is actually renderable. If the server
    // copy arrives with no text (a partial row, a cache/parse miss), hiding the local row makes the
    // bubble vanish with nothing taking its place — one of the reported symptoms.
    // A local row is retired by a server copy it shares an identity with — and only when that
    // copy can actually be drawn (see visibleOutboxRows: an image-only message has blank text).
    val shownOutbox = remember(visibleMessages, activeOutbox) {
        visibleOutboxRows(
            activeOutbox = activeOutbox,
            serverAppRows = visibleMessages.filter { it.direction == "app" },
            nowMs = System.currentTimeMillis(),
        )
    }
    // M-1315 `send_to_bubble` 终点：本地 outbox 气泡绘出的那一帧（起点 = 发送按钮 onClick）。
    // bubblePending 只在真点过发送后置位，冷启动时残留的 outbox 行不会误记。
    androidx.compose.runtime.LaunchedEffect(shownOutbox) {
        if (shownOutbox.isNotEmpty()) {
            androidx.compose.runtime.withFrameMillis { UiPerf.outboxBubblePainted() }
        }
    }
    // One merged timeline: server truth + local outbox rows in tap/arrival order (§9-2).
    // The typewriter draft rides the same list (§13-④): it is a row of the chat while it is
    // live, not an overlay — that is what makes the final message replace it in place.
    // The draft is owned by the CHAT (node + profile), not by the profile name: every node has a
    // `default`, and a profile-keyed read painted one machine's stream inside another's chat.
    val liveDraft = Link.streamDrafts["$node/$profile"]?.let {
        TimelineRow.Stream(it.anchor, it.text, it.updatedAtMs, it.msgId)
    }
    // Cold start, bounded: the owner saw "先显示我最后发的气泡，然后才刷屏加载完整对话" — the local outbox
    // bubble painted alone while the first page was still in flight (measured in chat.trace: 0ms enter,
    // 55ms timeline=0, 164ms timeline=1, 389ms the page). Cached rows still paint at once; only a truly
    // empty start waits, and never longer than this.
    var coldStartSettled by remember(node, profile) { mutableStateOf(visibleMessages.isNotEmpty()) }
    // 自动上报的两个基准：进入会话的时刻，以及"进来时本地已经有几行"（0 = 这次纯等网络）。
    val enterAtMs = remember(node, profile) { android.os.SystemClock.elapsedRealtime() }
    val rowsAtEnter = remember(node, profile) { visibleMessages.size }
    androidx.compose.runtime.LaunchedEffect(node, profile, coldStartSettled) {
        if (!coldStartSettled) return@LaunchedEffect
        // 上报在后台、失败静默；一次会话只量一次（DiagnosticsReport 自己按 node/profile 去重）。
        DiagnosticsReport.chatLoad(
            node = node,
            profile = profile,
            firstPaintMs = android.os.SystemClock.elapsedRealtime() - enterAtMs,
            rows = visibleMessages.size,
            cachedRows = rowsAtEnter,
        )
    }
    LaunchedEffect(profile, visibleMessages.size) {
        if (visibleMessages.isNotEmpty()) coldStartSettled = true
    }
    LaunchedEffect(profile) {
        kotlinx.coroutines.delay(COLD_START_MAX_MS)
        coldStartSettled = true
    }
    // M-1310：draft 不进 merge 主体。streaming draft 每长一个字符，ChatScreen 就重组一次；
    // 原先每次重组都把**整段历史**重新 fill/dedupe/filter/group/sort（4 863 行的会话里每敲
    // 一个字 O(N log N) 一遍 —— owner 0.7.112 诊断：输入期 timeline=4863、bubbleRenders 78% 无变化）。
    // 主体只认 (messages, outbox, clock)；draft 只是**末尾多一行**：Stream.sortAtMs=atMs 恒为最新，
    // replyAfterParent 只移动 Confirmed —— append 与 buildTimeline(live=…) 逐行等价，不是近似。
    val timelineBase = remember(visibleMessages, activeOutbox, Link.serverTimeOffsetMs, coldStartSettled) {
        if (coldStartSettled) {
            // 传**未过滤**的 activeOutbox：buildTimeline 自己套用与 visibleOutboxRows 同一套退役
            // 规则，并在退役时把确认行的 key 认回本地行的 key（原地替换）。先过滤再传就丢了这条配对
            // 信息，确认行会以另一个 key 重新插入 —— 反序布局里新行落在视口外，回执到达后气泡"消失"（#135）。
            buildTimeline(visibleMessages, activeOutbox, Link.serverTimeOffsetMs)
        } else {
            emptyList()
        }
    }
    val timeline = if (liveDraft != null && coldStartSettled) {
        remember(timelineBase, liveDraft) { timelineBase + liveDraft }
    } else {
        timelineBase
    }
    // 最新在前：反序布局里 index 0 落在视觉底部。`asReversed()` 是视图，不复制；key 不变，
    // 就地替换（发送回执把本地行换成确认行）与动画都还成立。见 docs/CHAT-SCROLL-REFERENCES.md。
    val renderRows = remember(timeline) { timeline.asReversed() }

    // 闭包里读到的 renderRows 是**首帧**那份；跳转要落的是"数据到位之后"的序列，所以拿一份
    // 会随重组更新的引用（见下）。直接读 renderRows 会在冷启动时拿到空列表。
    val rowsNow = androidx.compose.runtime.rememberUpdatedState(renderRows)
    val messagesNow = androidx.compose.runtime.rememberUpdatedState(visibleMessages)
    // 提到搜索跳转之前：跳转效果要用它切"读历史"模式（Kotlin 局部声明必须先于使用）。
    val scroll = remember(node, profile) { ChatScrollModel() }

    // Jump to a search hit. The newest page is loaded first, so an older hit needs pages pulled in
    // until it appears; bounded on purpose (5 pages ≈ 250 rows) so a bad seq cannot spin forever.
    //
    // 先等首屏落地再动手：冷启动时 `timeline` 是空列表（`coldStartSettled` 之前），此时
    // `loadOlder` 立刻返回 0、`renderRows` 也是空的，整个跳转就成了**静默 no-op** —— owner
    // 2026-11-03 报的"点搜索结果停在会话底部"就是这条：没有报错，也没滚动。
    LaunchedEffect(jumpToSeq, node, profile) {
        if (jumpToSeq <= 0) return@LaunchedEffect
        android.util.Log.i("HermesLink", "jump: enter seq=$jumpToSeq rows=${rowsNow.value.size} msgs=${messagesNow.value.size}")
        var waited = 0
        while (rowsNow.value.isEmpty() && waited < 120) {
            kotlinx.coroutines.delay(50)
            waited++
        }
        var guard = 0
        while (guard++ < 6 && messagesNow.value.none { it.seq == jumpToSeq }) {
            // 第一枪直接取"包含命中那一页"（seq 已知，确定的一步）；之后才退回逐页往前翻。
            // 一次失败不等于"没有更早的"：网络抖动/并发下 loadOlder 返回 0，老写法直接放弃，
            // 表现是"扫描里点搜索结果停在底部"（单跑却是绿的）。
            val got = if (guard == 1) Link.loadAround(node, profile, jumpToSeq)
                      else Link.loadOlder(node, profile)
            kotlinx.coroutines.delay(if (got > 0) 120 else 300)
        }
        // 下标必须在**渲染顺序**里算：列表是反序布局（renderRows 最新在前），用 `messages` 的
        // 时间顺序下标会落到镜像位置（第 5 条命中却跳到倒数第 5 条）。
        // 进入"读历史"状态：否则加载进来的那一页刚好触发 follow 的 TAIL 分支，把用户拽回底部。
        scroll.onLoadOlder()

        // 滚动要"滚到位并确认"：命中行可能刚合进来还没被 LazyColumn 布局，`scrollToItem` 会被
        // 钳到当前可见范围内 —— 表现是"跳了，但停在中间某页"（实测：filler 15/16）。
        android.util.Log.i("HermesLink", "jump: loaded msgs=${messagesNow.value.size} rows=${rowsNow.value.size}")
        var tries = 0
        while (tries++ < 10) {
            val index = rowsNow.value.indexOfFirst {
                it is TimelineRow.Confirmed && it.msg.seq == jumpToSeq
            }
            if (index < 0) {
                kotlinx.coroutines.delay(120)
                continue
            }
            listState.scrollToItem(index)
            kotlinx.coroutines.delay(80)
            val onScreen = listState.layoutInfo.visibleItemsInfo.any { info ->
                (rowsNow.value.getOrNull(info.index) as? TimelineRow.Confirmed)?.msg?.seq == jumpToSeq
            }
            android.util.Log.i("HermesLink", "jump: try=$tries idx=$index onScreen=$onScreen total=${rowsNow.value.size}")
            if (onScreen) {
                // 别急着收工：`loadAround` 合并进来的更早那一页会重建时间线，命中行的下标随之
                // 变化（实测 25 → 30），视口停在旧下标上，屏上看到的是别的行。等它落定再核一次。
                kotlinx.coroutines.delay(350)
                val still = listState.layoutInfo.visibleItemsInfo.any { info ->
                    (rowsNow.value.getOrNull(info.index) as? TimelineRow.Confirmed)?.msg?.seq == jumpToSeq
                }
                if (still) break
            }
            kotlinx.coroutines.delay(120)
        }
    }

    // v0.4 UI-1.4: the read cursor follows the viewport. Whatever is on screen (including the tail
    // the chat opens at) is read; rows above it stay unread until they are scrolled into view.
    //
    // M-1195：**不要把 `listState.layoutInfo` / `firstVisibleItemIndex` 当 effect key 在组合期读**
    // —— 那会让整个 ChatScreen 在每帧滚动时都重组（layoutInfo 随滚动偏移每帧刷新）。改成在
    // `snapshotFlow` 里读（不进组合订阅），且只把「首项下标 / 可见数 / 末项下标」当发射值：
    // snapshotFlow 只在结果变化时发射 ⇒ 滚动是**逐项**触发，而不是逐像素触发。
    LaunchedEffect(profile) {
        snapshotFlow {
            val info = listState.layoutInfo
            Triple(
                listState.firstVisibleItemIndex,
                info.visibleItemsInfo.size,
                info.visibleItemsInfo.lastOrNull()?.index,
            )
        }.collect {
            // The LazyColumn may carry the "load older" header as item 0 (v0.4 UI-1.4 measurement:
            // without this offset every visible row was read one slot too early, which showed up as
            // "the cursor still jumped to the newest message" right after scrolling up).
            // 反序布局：消息行从 index 0 开始，「加载更早」在末尾（不占前缀）。
            val headerOffset = 0
            // 用最新的 renderRows（`rowsNow`）而不是 effect 启动时捕获的那份：本 effect 只在
            // profile 变化时重启，timeline 变化不会重启它，捕获值会变旧。
            val visibleMax = listState.layoutInfo.visibleItemsInfo.mapNotNull { info ->
                (rowsNow.value.getOrNull(info.index - headerOffset) as? TimelineRow.Confirmed)?.msg?.seq
            }.maxOrNull() ?: return@collect
            if (visibleMax > Link.readSeqOf(node, profile, store)) {
                Link.markRead(node, profile, visibleMax, store)
            }
        }
    }
    // What the chat decided to draw, and what it dropped — the difference between "the row never
    // arrived" and "the row arrived and was filtered" (owner's flashing bubble).
    // `coldStartSettled` is a key on purpose: when the gate lifts the list paints WITHOUT the message
    // counts changing, so without it the trace ends on "timeline=0" and looks like the list never drew.
    androidx.compose.runtime.LaunchedEffect(visibleMessages.size, shownOutbox.size, coldStartSettled) {
        // The last few rendered rows with their sort keys: an ordering bug and a "row was dropped"
        // bug look identical on screen, and only this distinguishes them.
        val tailDump = timeline.takeLast(5).joinToString("; ") { item ->
            when (item) {
                is TimelineRow.Confirmed ->
                    "s${item.msg.seq}/${item.msg.direction.take(1)}@${item.sortAtMs}"
                is TimelineRow.Local ->
                    "outbox/${item.row.clientMsgId.take(4)}@${item.sortAtMs}"
                is TimelineRow.Stream ->
                    "stream/${item.text.length}c@${item.sortAtMs}"
            }
        }
        DebugLog.add("tail", tailDump)
        run {
            // Collected ALWAYS (not only in a debug build): the diagnostics message embeds this, and a
            // release build that cannot describe itself is exactly the capability gap this closes.
            // The panel is global; the numbers it shows belong to whichever chat is on screen, so a
            // chat switch must drop the previous chat's measured rows (they lingered as 气泡#919x in a
            // 94xx conversation, which reads as a ghost).
            if (UiDebug.chatProfile != profile) UiDebug.nodeSizes.clear()
            UiDebug.chatNode = node
            UiDebug.chatProfile = profile
            UiDebug.chatRows = visibleMessages.size
            UiDebug.chatOutbox = shownOutbox.size
            val lastConfirmed = timeline.lastOrNull { it is TimelineRow.Confirmed } as? TimelineRow.Confirmed
            UiDebug.chatLastSeq = lastConfirmed?.msg?.seq
            UiDebug.chatLastAtMs = lastConfirmed?.msg?.sortAtMs?.takeIf { it > 0 }
            UiDebug.chatTyping = Link.isTyping(node, profile)
            UiDebug.chatTail = tailDump
            // The same rows in words: a person can check "#9451 助手 13:53 · 73 字" against the screen.
            // Scroll state: "cannot reach the bottom" is answered by numbers, not by feel.
            val info = listState.layoutInfo
            UiDebug.scrollFirst = info.visibleItemsInfo.firstOrNull()?.index
            UiDebug.scrollLast = info.visibleItemsInfo.lastOrNull()?.index
            UiDebug.scrollTotal = timeline.size
            UiDebug.scrollOffset = info.viewportStartOffset - (info.visibleItemsInfo.firstOrNull()?.offset ?: 0)
            // 离底距离与模型里那套判据同一个定义（最后一项底边 − 视口底）。
            val lastItem = info.visibleItemsInfo.lastOrNull()
            UiDebug.scrollTailDistance = when {
                lastItem == null -> -1
                lastItem.index < info.totalItemsCount - 1 -> 1_000_000
                else -> (lastItem.offset + lastItem.size - info.viewportEndOffset).coerceAtLeast(0)
            }
            // Full identity per row, including the sort key and the parent a time sort hides.
            UiDebug.rowDetails = timeline.takeLast(6).mapNotNull { row ->
                when (row) {
                    is TimelineRow.Confirmed -> {
                        val m = row.msg
                        "#${m.seq} ${m.direction} key=${m.sortAtMs} reply=${m.replyTo?.take(8) ?: "-"} kind=${m.kind}"
                    }
                    is TimelineRow.Local -> {
                        val r = row.row
                        "local ${r.clientMsgId.take(6)} key=${r.createdAtMs + Link.serverTimeOffsetMs} reply=${r.replyTo?.take(8) ?: "-"} state=${r.state}"
                    }
                    else -> null
                }
            }
            UiDebug.recentRows = timeline.takeLast(5).mapNotNull { row ->
                when (row) {
                    is TimelineRow.Confirmed -> RecentRow(
                        row.msg.seq,
                        row.msg.direction == "app",
                        row.msg.sortAtMs,
                        row.msg.text.length,
                    )
                    is TimelineRow.Local -> RecentRow(
                        row.row.sentSeq ?: 0L,
                        true,
                        row.row.createdAtMs,
                        row.row.text.length,
                    )
                    else -> null
                }
            }
        }
        val tail = timeline.lastOrNull()
        Diagnostics.rendered(visibleMessages.size, shownOutbox.size, timeline.size, (tail as? TimelineRow.Confirmed)?.msg?.seq)
        DebugLog.add(
            "render",
            "profile=$profile msgs=${visibleMessages.size} outbox=${shownOutbox.size} " +
                "timeline=${timeline.size} appRows=${visibleMessages.count { it.direction == "app" }} " +
                "lastSeq=${(tail as? TimelineRow.Confirmed)?.msg?.seq ?: (tail as? TimelineRow.Local)?.row?.sentSeq} " +
                "lastText=" + run {
                    val t = (tail as? TimelineRow.Confirmed)?.msg?.text
                        ?: (tail as? TimelineRow.Local)?.row?.text.orEmpty()
                    t.replace("\n", " ").take(20)
                } +
                // Receipt stamps of the newest confirmed row: "the tick came back as ⏱ after a
                // cold start" is answered here, not in the bubble.
                " stamps=" + run {
                    val m = (tail as? TimelineRow.Confirmed)?.msg ?: return@run "local-only"
                    "${if (m.deliveredAt != null) "D" else "-"}${if (m.agentReadAt != null) "R" else "-"}"
                },
        )
    }

    // "Scrolled away" is a user decision, not a layout accident: a programmatic scroll or an
    // arriving message must never flip it. Only an actual scroll gesture can — and the guard below
    // is what makes that true: while `animateScrollToItem` runs, isScrollInProgress is true and
    // canScrollForward is still true mid-flight, which used to re-arm the pill right after the
    // user tapped it (measured on the emulator).
    // 视口只有一个所有者（规则表：docs/CHAT-SCROLL.md）。模型吃事件、吐意图；`applyScroll`
    // 是唯一碰 `listState` 的地方。下面三项只是它的镜像，用来让 Compose 在「↓」显隐时重组。
    // 取**最大** seq，不是"最后一条"。列表顺序不保证按 seq 递增：「加载更早」会把老行追加到末尾，
    // 于是 lastOrNull() 拿到的是最旧那条 —— 点「↓」把基线设成它，计数自然清不掉（owner 2026-11-03）。
    // M-1311：绑 messages 而不是裸算。裸 `messages.maxOfOrNull` 在**组合期**每帧扫全表 ——
    // owner 0.7.112 诊断输入期 timeline=4863 每键一遍 O(N)；只有消息集合真变了才值得重算。
    // M-1314：与 visibleMessages 同一个坑 —— `remember(messages)` 的 key 是 SnapshotStateList，
    // 内容 equals 比较，实例换/内容长都不重跑块 ⇒ 订阅断在旧实例上，newestSeq 会停在进入时
    // 那份（0）。derivedStateOf 读当前实例的内容：赋值与增长都失效重算，且只在真变时算。
    val newestSeq by remember { derivedStateOf { messages.maxOfOrNull { it.seq } ?: 0L } }
    // M-1315 `chat_ready` 终点：lastSeq 追平（行稳定）——时间线已落地、本地最新确认行
    // ≥ 服务器已知该会话的最后一行（contacts.lastSeq）。起点 = chatEntered（Diagnostics.chatEntered
    // 同点喂 UiPerf）。只记首次追平；之后 agent 又回消息不动读数。
    var chatReadyRecorded by remember(node, profile) { mutableStateOf(false) }
    androidx.compose.runtime.LaunchedEffect(newestSeq, timeline.size, coldStartSettled) {
        if (chatReadyRecorded || !coldStartSettled || timeline.isEmpty()) return@LaunchedEffect
        val serverLast = Link.contacts.firstOrNull { it.node == node && it.profile == profile }
            ?.lastSeq ?: -1L
        if (serverLast >= 0 && newestSeq >= serverLast) {
            chatReadyRecorded = true
            UiPerf.chatCaughtUp()
        }
    }
    // 手指是否按在列表上（或刚松手还在惯性滑行）。拖拽窗口内一律不做自动滚动：
    // 自动动画会在拖拽期间改 offset，松手时读到的"离底距离"是动画给的，不是用户的。
    var dragging by remember(node, profile) { mutableStateOf(false) }
    var scrollMode by remember(node, profile) { mutableStateOf(ChatScrollModel.Mode.FREE) }
    var scrollSeenSeq by remember(node, profile) { mutableStateOf(newestSeq) }
    // P-2b: the message a decision row points at. Set on jump, cleared a beat later so the row only
    // flashes; the semantics tag (not the tint) is what the device gate reads.
    //
    // 5s, not 1.5s: the gate taps 看上下文 through `emu_ui.tap`, which sleeps 1.6s after the
    // gesture, then calls `uiautomator dump` (measured 2.5–2.8s on emulator-5554). The first tree
    // the gate can read is therefore ~4.1–4.4s after the tap — a 1.5s flash was gone before it
    // looked, and 4s left no margin on a slow run. Still a finite flash, not a permanent highlight;
    // the semantics tag (what the gate reads) is invisible, only the tint shows.
    var highlightSeq by remember(node, profile) { mutableStateOf(0L) }
    LaunchedEffect(highlightSeq) {
        val seq = highlightSeq
        if (seq <= 0L) return@LaunchedEffect
        delay(5000)
        if (highlightSeq == seq) highlightSeq = 0L
    }
    fun syncScroll() {
        scrollMode = scroll.mode
        scrollSeenSeq = scroll.lastSeenSeq
    }
    // 视口高度变化只喂基线、不切模式：同一 offset 被重新测量不是用户在读历史（#135）。
    LaunchedEffect(listState) {
        var lastLoggedHeight = -1
        snapshotFlow {
            listState.layoutInfo.viewportEndOffset - listState.layoutInfo.viewportStartOffset
        }
            .distinctUntilChanged()
            .collect { height ->
                if (height > 0) {
                    scroll.onViewportHeightChanged(height)
                    // M-1310：基线照喂，日志不逐帧刷。IME 弹出/收起是逐帧动画，原先每帧一条
                    // `follow viewport height=…`（owner 诊断一次输入里 1902→1605→1429→1396→1392
                    // 五条）——这条链每次 collect 都要拼字符串 + 进 ring buffer，正压在输入热路上。
                    // 64px（≈21dp）以内的连续微调合并，模式/基线语义不变。
                    if (kotlin.math.abs(height - lastLoggedHeight) >= 64) {
                        lastLoggedHeight = height
                        DebugLog.add("follow", "viewport height=$height mode=${scroll.mode}")
                    }
                }
            }
    }
    // 「↓ N」里的 N。用 derivedStateOf 而不是在组合期直接算：`messages` 每来一条都会变，
    // 直接在函数体里读它，等于**每条消息都让整个 ChatScreen 重组一次**（含输入框），
    // owner 体感就是「来消息时键盘打字变卡」。现在只有真正读这个值的那个 FAB 会重组。
    // 离底多远（像素）。只用于**按钮显隐**，状态机仍用 8px 的 tolerancePx —— 两件事分开：
    // 轻轻一滑必须仍然跟随尾部（否则又回到"滚上去又滚下来"），但按钮不该在这一下就闪出来。
    val scrolledAwayPxState = remember(node, profile) {
        derivedStateOf {
            if (listState.firstVisibleItemIndex != 0) Int.MAX_VALUE
            else listState.firstVisibleItemScrollOffset
        }
    }
    val pillMinPx = with(androidx.compose.ui.platform.LocalDensity.current) { Ux.rowCompact.toPx() }
    val newerBelowState = remember(node, profile) {
        // 只数入站消息（见 ChatScrollModel.unseenIncoming）：自己发的永远不算 —— 否则发完
        // 服务端回执那条（seq 更大）立刻把自己算成「↓ 1」。
        derivedStateOf { scroll.unseenIncoming(messages.map { it.seq to it.direction }, scrollSeenSeq) }
    }
    // `newerBelow` 的变化只跟「消息 / 已读序号」走（不是滚动像素），保留值读给 effect 与诊断用；
    // per-scroll 的 `scrolledAwayPx` 不再在 ChatScreen 作用域里读值，只在 FAB 子 composable 里读。
    val newerBelow by newerBelowState
    // 视口模型的判决输入进诊断快照：「↓ 99 而实际只有几条」这种报告，没有这三行只能靠猜
    // （2026-11-02 的那份诊断里只有 first/last/total，看不出 N 是怎么来的）。
    // 兜底：有数据就绝不能把"已读到"留在 0。前面任何一条路径被跳过（拖拽、组合重建、开关切换），
    // 这里都会把基线补到最后一条 —— 否则「↓ N」把整段历史算成未读，点多少次都清不掉。
    LaunchedEffect(newestSeq, scrollSeenSeq) {
        if (newestSeq > 0L && scroll.lastSeenSeq == 0L) {
            scroll.noteReachedTail(newestSeq)
            syncScroll()
            DebugLog.add("follow", "baseline repaired to $newestSeq")
        }
    }
    LaunchedEffect(scrollMode, scrollSeenSeq, newerBelow) {
        UiDebug.scrollMode = scroll.mode.name
        UiDebug.scrollSeenSeq = scrollSeenSeq
        UiDebug.scrollNewerBelow = newerBelow
    }

    /**
     * 执行滚动意图 —— 全文件唯一调用 `scrollToItem` / `animateScrollToItem` / `scrollBy` 的地方。
     *
     * 目标下标在**这里**从 `listState` 现取，不用组合期算好的值：组合期的 `timeline.size`
     * 可能瞬时为空或落后一帧，"最后一行"会塌成第 0 行，也就是把视口甩回顶部
     * （owner 2026-11-02 「它自己跳的」）。
     */
    suspend fun applyScroll(intent: ScrollIntent, animate: Boolean = true) {
        when (intent) {
            is ScrollIntent.None -> return
            is ScrollIntent.ByPx -> runCatching { listState.animateScrollBy(intent.px.toFloat()) }
            is ScrollIntent.ToTail -> {
                // 反序布局：index 0 就是视觉底部，回底 = 滚到 0（Google Jetchat 示例同款）。
                // 不读布局计数：空列表时滚到 0 也是安全的（它本来就是底）。
                // T-7：新插入的行（本地待发气泡 / 入站消息）布局晚一帧 —— 此刻 scrollToItem(0)
                // 拿到的 index 0 还是旧的最新一条，滚完就"停在旧最后一行"（owner 报的发送后视口
                // 不跟随）。等 LazyColumn 真的把最新一行布局出来再滚，不然贴底落在旧行上。
                // 「加载更早」是 items 之后额外的一行，也计入 totalItemsCount，别拿它当"新行已布局"。
                val headerCount = if (hasOlder && messages.isNotEmpty()) 1 else 0
                val target = renderRows.size + headerCount
                // issue #3：只等一次不够。布局慢一帧时那次等待会超时，紧接着的 scrollToItem(0)
                // 被钳到**旧**最后一行，视口就停在历史里 —— 自己刚发的那条看不见（owner 2026-11-03：
                // 种 12 条发一条，列表仍是 12 条）。落底后核对一次「真的在尾部」，不在就重试；
                // 动画只走第一次，重试直接落位，避免反复动画。核对用与拖拽判定同一把尺
                // （tailDistancePx ≤ tolerancePx），不另立标准。
                var attempt = 0
                while (attempt < 4) {
                    if (renderRows.isNotEmpty()) {
                        withTimeoutOrNull(if (attempt == 0) 600 else 250) {
                            snapshotFlow { listState.layoutInfo.totalItemsCount }
                                .first { it >= target }
                        }
                    }
                    runCatching {
                        if (animate && attempt == 0) listState.animateScrollToItem(0)
                        else listState.scrollToItem(0)
                        // 底部 12dp contentPadding（≈36px）：贴住 index 0 之后视口里仍露着它，超高气泡的
                        // "底边贴视口底"就差这一条。方向已被门禁实测证明（正序时代就是 +10000，反序是负号），
                        // 但**不能加 canScrollBackward 守卫**：动画版 scrollToItem 结束时它恒为 false，
                        // 补不上，于是流式增长那一路停在 36.67px。已经在真底时 scrollBy 会被钳住，无害。
                        listState.scrollBy(-10_000f)
                    }
                    if (listState.tailDistancePx() <= scroll.tolerancePx) break
                    attempt++
                    delay(48)
                }
            }
            is ScrollIntent.ToIndex -> {
                // renderRows is newest-first (reverseLayout puts index 0 at the visual bottom), so
                // the target is the first row whose seq is **at or below** the requested seq.
                // Scanning for `seq >= target` from index 0 matched the newest row every time and
                // made every jump land at the tail instead of at the message.
                val index = renderRows.indexOfFirst {
                    it is TimelineRow.Confirmed && it.msg.seq <= intent.seq
                }
                if (index >= 0) {
                    runCatching {
                        if (animate) listState.animateScrollToItem(index, intent.offsetPx)
                        else listState.scrollToItem(index, intent.offsetPx)
                    }
                    val onScreen = listState.layoutInfo.visibleItemsInfo.any {
                        (renderRows.getOrNull(it.index) as? TimelineRow.Confirmed)?.msg?.seq ==
                            intent.seq
                    }
                    DebugLog.add(
                        "scroll",
                        "toIndex seq=${intent.seq} idx=$index rows=${renderRows.size} onScreen=$onScreen",
                    )
                }
            }
        }
    }

    /**
     * P-2b: bring a decision's source message back into view.
     *
     * Leaving TAIL first is not cosmetic: while [ChatScrollModel.Mode.TAIL] the next frame's follow
     * effect calls [applyScroll] and drags the viewport to the bottom — the jump would look like a
     * no-op. The scroll itself goes through [applyScroll] like every other viewport move.
     */
    fun jumpToDecisionMessage(seq: Long) {
        if (seq <= 0L) return
        scroll.onLoadOlder()   // the model's public "reading history" transition → FREE
        syncScroll()
        highlightSeq = seq
        DebugLog.add("decision", "jump seq=$seq mode=${scroll.mode} rows=${renderRows.size}")
        scope.launch {
            applyScroll(ScrollIntent.ToIndex(seq, 0), animate = false)
        }
    }


    LaunchedEffect(listState) {
        // 松手那一刻判不出"滚到哪里去了"：DragInteraction.Stop 在手指离开时就发出，而惯性滑行
        // 之后才把列表带远。此时 distance 还是 0（→ 判成 TAIL），滑行结束后人已经在历史里，
        // 下一条新消息就把他拽回底部 —— owner 2026-11-03「滚上去又滚下来」的另一半。
        // 等滚动真的停下来再按位置判一次；只对 TAIL 生效，FREE 本来就不许动。
        snapshotFlow { listState.isScrollInProgress }.collect { inProgress ->
            if (inProgress || scroll.mode != ChatScrollModel.Mode.TAIL) return@collect
            delay(120)   // 给"停下之后又来了一行"留一次重新动画的机会
            if (listState.isScrollInProgress) return@collect
            val distance = listState.tailDistancePx()
            if (distance > scroll.tolerancePx) {
                // 「滚动结束」不是用户动作：本次手势没有真拖拽就不许翻 FREE（#135）。
                scroll.onScrollSettled(newestSeq, distance)
                syncScroll()
                DebugLog.add("follow", "fling end mode=${scroll.mode} distance=$distance")
            } else {
                // 真的停在底部了：把"已读到"推到最后一条，计数随之清零（noteReachedTail 之前是死代码，
                // 于是"滚到底了但 ↓ 还挂着"）。
                scroll.noteReachedTail(newestSeq)
                syncScroll()
            }
        }
    }

    LaunchedEffect(listState) {
        // "Scrolled away" must come from a real DRAG. Watching `isScrollInProgress` cannot tell the
        // user's gesture from the app's own follow-scroll: while messages stream in the app animates to
        // the tail every ~0.5s, and the old guard filtered those emissions out with a global
        // `programmaticScroll` flag. Measured on the emulator (a 40-message burst): 23 programmatic
        // scrolls in one run, **zero** user detections — so `userScrolledAway` stayed false, every
        // arriving message yanked the viewport back to the tail, and the "↓ N" pill never appeared.
        // DragInteraction is emitted only for a real gesture, never by animateScrollToItem.
        listState.interactionSource.interactions.collect { interaction ->
            when (interaction) {
                is androidx.compose.foundation.interaction.DragInteraction.Start -> {
                    // 手指按下去了：这一刻起任何自动滚动都是"抢"。流式回答每 ~0.5s 一行，新行到达
                    // 就 animateScrollToItem 的话，动画会和手指的拖拽同时改 offset，松手时读到的
                    // 位置是动画的终点（0px）→ 又判回 TAIL → 下一条再拽回底部。
                    // owner 2026-11-03 报的「滚上去又滚下来」就是这条：一次拖拽期间没有一次
                    // 判得到 FREE。拖拽期间一律不滚，松手时再按位置判。
                    dragging = true
                    scroll.onUserDragStart()
                }
                is androidx.compose.foundation.interaction.DragInteraction.Stop,
                is androidx.compose.foundation.interaction.DragInteraction.Cancel -> {
                    dragging = false
                    // "At the bottom" is a position, not a scrollability flag: canScrollForward
                    // stays true for a few pixels of content padding, so dragging to the very end
                    // still armed the ↓ button (owner, 2026-10-27). The last row being on screen
                    // is the honest test — but "on screen" by INDEX is also wrong: when the last
                    // row is taller than the viewport it is simultaneously the last row and
                    // half-hidden, so an index test says "still at the tail" while the user is
                    // parked in the middle of a long answer with no way back to the bottom
                    // (gate `device_tall_bubble`, 2026-11-02: 3/4). Test the last row's BOTTOM
                    // edge against the viewport end instead: that is true for both shapes.
                    val distance = listState.tailDistancePx()
                    val intent = scroll.onUserDragEnd(newestSeq, distance)
                    syncScroll()
                    if (UiDebug.enabled) {
                        UiDebug.scrolledAway = scroll.mode == ChatScrollModel.Mode.FREE
                    }
                    DebugLog.add(
                        "follow",
                        "drag end mode=${scroll.mode} distance=$distance " +
                            "canForward=${listState.canScrollForward}",
                    )
                    applyScroll(intent)
                }
                else -> Unit
            }
        }
    }

    // 跳到尾部不再有"算下标"这一步：目标在执行时由 `applyScroll` 从 listState 现取。这条规则
    // 曾经把 `renderedLastIndex = (timeline.size - 1).coerceAtLeast(0)` 当目标 —— 时间线瞬时为空
    // 时它就是 0，于是"滚到最后一行"变成"滚到顶部"（owner 2026-11-02 实测 164 行 → 第 10 行）。
    // Keyboard up: keep what the user was reading visible. The viewport bottom rises by the IME
    // height and covers the tail; the fix is to scroll DOWN by that same amount so the covered
    // messages slide back above the keyboard's top edge. Before: A, B, C; after the keyboard the
    // list is nudged down one IME-amount, so C (the message the user was replying to) stays visible
    // instead of hiding behind the keyboard (owner: "弹起后应看到 B、C 且 C 不被遮").
    val density = androidx.compose.ui.platform.LocalDensity.current
    // getBottom(density) is @Composable (insets are read in composition); read it here, in px.
    val imeInsetPx = WindowInsets.ime.getBottom(density).toFloat()
    val imeVisible = imeInsetPx > 0
    val latestImeInsetPx = rememberUpdatedState(imeInsetPx)
    LaunchedEffect(imeVisible) {
        if (imeVisible) {
            // M-1315 `keyboard_open` 终点：ime insets 首次 >0（键盘真的弹起了）。起点 = 输入框
            // 获得焦点（ComposerField 的 composerFocused）。effect 重启（动画结束又重进）不重记：
            // UiPerf 内起点一次性消费。
            UiPerf.keyboardOpened()
            // 两种状态下都做：用户正在读的那一行不能被键盘吞掉（规则表里这一条不分状态）。
            // M-1310：原先 key 挂着逐帧变化的 imeInsetPx —— 键盘弹出是逐帧动画，每帧一次
            // onViewportResize + 一次 applyScroll(ToTail, animate=true)，而下一帧又把上一次的
            // 动画滚动取消重来；输入期那条 `follow viewport height=…` 链每帧陪跑一遍。
            // 弹起过程交给系统锚定，等动画落定后按**最终**高度补偿一次。
            delay(240)
            val delta = latestImeInsetPx.value
            if (delta <= 0f) return@LaunchedEffect
            val intent = scroll.onViewportResize(delta.toInt())
            syncScroll()
            applyScroll(intent)
        }
    }
    // 新行 / 草稿增长：这是唯一一条"内容到达"的通道。要不要跟随由模型决定（TAIL 跟、FREE 不动），
    // 这里只报事件并把决策记进诊断日志 —— 「它自己跳的」这类报告必须能从日志里读出是谁动的。
    // `timeline.size` 也要在 key 里：首帧列表还没布局时 totalItems=0，那一次不做决定；
    // 若只按 newestSeq 触发，而 newestSeq 在加载过程中不再变化，就再也没有第二次机会
    // （于是基线停在 0，「↓ N」= 整个历史）。
    // T-7 / #135：确认回执不是新内容。行数在「本地行 → 确认行」交接里不单调（先减后增或 +1），
    // 所以按**行身份**判断；记住累计见过的行，跨帧交接也认得出是同一条消息。
    val seenArrivalRows = remember(node, profile) { ArrayList<ArrivalRow>() }
    // M-1310：内容到达与 draft 增长分成两条通道。原先一条 effect 的 key 里挂着
    // `liveDraft?.text?.length`，streaming draft 每长一个字就重启一次，而重启的头一件事是
    // `timeline.map { arrivalRow() } + HashSet` —— 把**全量**行身份重算一遍（owner 0.7.112 诊断：
    // 输入期每帧一条 `follow arrive … draft=1082 …`，会话 4 863 行时每键 O(N)）。arrival 只需要
    // 知道行集合变了没有（newestSeq / 行数）；draft 增长不改行集合，判它只要 atMs/length。
    LaunchedEffect(newestSeq, timeline.size) {
        val nextArrivalRows = timeline.map { it.arrivalRow() }
        val arrival = classifyArrival(seenArrivalRows, nextArrivalRows, newestSeq)
        val seenKeys = seenArrivalRows.mapTo(HashSet()) { it.key }
        nextArrivalRows.forEach { if (it.key !in seenKeys) seenArrivalRows.add(it) }
        while (seenArrivalRows.size > MAX_SEEN_ARRIVAL_ROWS) seenArrivalRows.removeAt(0)
        if (selectingMessages) return@LaunchedEffect
        // 手指在列表上时不做任何自动滚动：新行的"跟到底"要等松手之后再判（见 DragInteraction
        // 那一段）。否则流式回答每 0.5s 一次的动画会与拖拽抢 offset，松手时读到 0px → 判回 TAIL。
        // 拖拽期间**只跳过滚动**，不跳过模型：基线（lastSeenSeq）必须照样建立。
        // 之前这里整段 early-return，于是"手指在屏幕上滑动时来了一批消息"就把基线永久留在 0
        // （owner 2026-11-03 诊断：seenSeq=0 / newerBelow=37 / 点 ↓ 也清不掉）。
        if (liveDraft != null) return@LaunchedEffect // draft 在长：滚动与基线归下面的增长通道
        val total = listState.layoutInfo.totalItemsCount
        val intent = if (arrival == Arrival.NewContent) scroll.onRowsArrived(newestSeq, total)
        else scroll.onRowConfirmed(newestSeq)
        syncScroll()
        DebugLog.add(
            "follow",
            "arrive seq=$newestSeq draft=${liveDraft?.text?.length} total=$total " +
                "mode=${scroll.mode} decision=${scroll.lastDecision}",
        )
        if (dragging) {
            DebugLog.add("follow", "arrive seq=$newestSeq total=$total mode=${scroll.mode} no-scroll(dragging)")
            return@LaunchedEffect
        }
        applyScroll(intent, animate = true)
    }
    // draft 增长通道：每键只喂模型 + 瞬移到底，不再重算行集合。
    // 草稿增长每帧只涨几个像素：瞬移到底，不做动画。原因有两个 —— 动画期间每来一帧都会取消
    // 上一个 effect（补内边距那一步跟着被取消，实测停在 37.9px）；而逐帧动画本身也是"打字卡"。
    LaunchedEffect(liveDraft?.atMs, liveDraft?.text?.length) {
        val draft = liveDraft ?: return@LaunchedEffect
        if (selectingMessages) return@LaunchedEffect
        val total = listState.layoutInfo.totalItemsCount
        val intent = scroll.onDraftGrowth(newestSeq, total)
        syncScroll()
        DebugLog.add(
            "follow",
            "arrive seq=$newestSeq draft=${draft.text.length} total=$total " +
                "mode=${scroll.mode} decision=${scroll.lastDecision}",
        )
        if (dragging) {
            DebugLog.add("follow", "arrive seq=$newestSeq total=$total mode=${scroll.mode} no-scroll(dragging)")
            return@LaunchedEffect
        }
        applyScroll(intent, animate = false)
    }
    // First render of a chat: JUMP to the right place, never animate. Animating from the empty list
    // scrolled the whole conversation past the user's eyes on every open (owner-reported).
    // Telegram's rule is used when there is something unread: land on the first unread message.
    val initialReadSeq = remember(node, profile) { Link.readSeqOf(node, profile, store) }
    LaunchedEffect(initialJump) {
        if (!initialJump) return@LaunchedEffect
        // 从搜索结果进来时，落点由 jumpToSeq 那条 effect 决定。两个初始定位会打架，且这个
        // （"停在第一条未读"）经常后跑 —— 实测日志：jump 已经 idx=25 onScreen=true，界面最后
        // 却停在未读锚点（filler 13/14），表现为"点了搜索结果还是没跳对"。
        if (jumpToSeq > 0) return@LaunchedEffect
        val unread = if (initialReadSeq > 0L) {
            timeline.indexOfFirst {
                it is TimelineRow.Confirmed && it.msg.seq > initialReadSeq
            }
        } else {
            -1
        }
        // 锚点优先级：上次离开的位置（按 seq）> 第一条未读 > 尾部。决策交给模型，这里只翻译成 seq。
        val anchor = ScrollMemory.load(ctx, node, profile)
        val anchorSeq = anchor?.takeIf { !it.atTail }?.let { a ->
            timeline.firstOrNull { it is TimelineRow.Confirmed && it.msg.seq >= a.seq }
                ?.let { (it as TimelineRow.Confirmed).msg.seq }
        }
        val unreadSeq = if (unread >= 0) (timeline[unread] as? TimelineRow.Confirmed)?.msg?.seq else null
        val atTail = anchor?.atTail == true || (anchorSeq == null && unreadSeq == null)
        DebugLog.add(
            "jump",
            "profile=$profile atTail=$atTail anchor=${anchorSeq ?: -1} unread=${unreadSeq ?: -1} " +
                "timeline=${timeline.size} newestSeq=$newestSeq initialReadSeq=$initialReadSeq",
        )
        // 打开是一次性定位：JUMP 不用动画（从空列表动画会让整段对话从眼前滚过），
        // 落到尾部要用 Int.MAX_VALUE —— 超高气泡必须底边贴视口底（不变量 2）。
        val intent = scroll.onOpened(newestSeq, anchorSeq ?: unreadSeq, atTail)
        syncScroll()
        applyScroll(intent, animate = false)
    }

    // 打开会话的锚点补做：首屏数据到达晚于这一帧时，`applyScroll` 找不到行会静默跳过，
    // 而 `initialJump` 只触发一次 —— 行到了就再落一次（反序布局下不需要任何像素锚点，
    // 只是把下标定位重放一遍）。
    // 只补一次：`timeline.size` 会因为"加载更早"而变，不设这个开关就会把已经过期的记忆锚点
    // 重新贴一次（实测：点完加载更多被拽回 599）。
    var initialAnchorApplied by remember(node, profile) { mutableStateOf(false) }
    LaunchedEffect(initialJump, timeline.size) {
        if (!initialJump || initialAnchorApplied || timeline.isEmpty()) return@LaunchedEffect
        // 同上：这是"行晚到再落一次锚点"的补做路径，**也会**覆盖搜索结果跳转 —— 实测它正是
        // 让 jump 已经 onScreen=true 之后又被拽回未读锚点的那一个（timeline.size 在 loadAround
        // 合并后变化，于是它跑在我后面）。
        if (jumpToSeq > 0) return@LaunchedEffect
        initialAnchorApplied = true
        val anchor = ScrollMemory.load(ctx, node, profile) ?: return@LaunchedEffect
        if (anchor.atTail) return@LaunchedEffect
        val seq = renderRows.firstOrNull { it is TimelineRow.Confirmed && it.msg.seq >= anchor.seq }
            ?.let { (it as TimelineRow.Confirmed).msg.seq } ?: return@LaunchedEffect
        applyScroll(ScrollIntent.ToIndex(seq, 0), animate = false)
    }
    // 记住滚动位置：每次停下来（索引变化后 400ms）写一次。是否"在尾部"用与模型同一个定义，
    // 不用 canScrollForward —— 底部有点内边距时它恒为 true（2026-10-27 的误判就出在这里）。
    LaunchedEffect(node, profile, timeline.size) {
        snapshotFlow { listState.firstVisibleItemIndex }
            .debounce(400)
            .collect { idx ->
                val row = renderRows.getOrNull(idx)
                val seq = (row as? TimelineRow.Confirmed)?.msg?.seq ?: return@collect
                ScrollMemory.save(
                    ctx, node, profile, seq,
                    atTail = listState.tailDistancePx() <= scroll.tolerancePx,
                )
            }
    }

    // 1→2→3 dots while the agent is working, reset when it stops.
    var typingDots by remember { mutableStateOf(1) }
    val typingNow = Link.isTyping(node, profile)
    LaunchedEffect(typingNow) {
        typingDots = 1
        if (!typingNow) return@LaunchedEffect
        while (true) {
            kotlinx.coroutines.delay(380)
            typingDots = typingDots % 3 + 1
        }
    }

    AppScaffold(
        // Pushed route: this scaffold owns the insets. Two-pane pane: the tab host already did.
        embedded = embedded,
        topBar = {
            if (selectingMessages) {
                AppTopBar(
                    title = stringResource(R.string.selected_count, selectedSeqs.size),
                    embedded = false,
                    onBack = {
                        selectingMessages = false
                        selectedSeqs.clear()
                    },
                    actions = {
                        IconButton(
                            enabled = selectedSeqs.isNotEmpty(),
                            onClick = {
                                scope.launch {
                                    Link.shareSelected(node, profile, selectedSeqs.toList()).fold(
                                        onSuccess = {
                                            shareUrl = it
                                            selectingMessages = false
                                            selectedSeqs.clear()
                                        },
                                        onFailure = { e ->
                                            error = e.message ?: e::class.java.simpleName
                                        },
                                    )
                                }
                            },
                        ) {
                            Icon(
                                Icons.Filled.Share,
                                contentDescription = stringResource(R.string.share_selected),
                            )
                        }
                    },
                )
            } else {
                AppTopBar(
                    // IM convention (Telegram/WhatsApp): the status line under the name.
                    // Priority (§11.5/P1-6): connection trouble outranks "working", which outranks
                    // the node's presence — a user who cannot tell "the agent is slow" from "I am
                    // offline" reads both as a broken app.
                    // 标题栏固定「profile · node」（owner 2026-11-09）：profile 是主身份，
                    // node 用次字号保留下来做多节点辨识，不省略。用 titleContent 而不是
                    // title 字符串，是因为两段要不同字号/颜色。
                    title = if (favorites) favoritesTitle
                    else listOf(profile, node)
                        .filter { it.isNotBlank() }
                        .joinToString(" · "),
                    titleContent = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (favorites) {
                                // A bookmark glyph + the owner-facing name (e.g. 收藏夹); no node
                                // half, because `_favorites` is not a machine (M-442).
                                Icon(
                                    Icons.Filled.Bookmark,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.primary,
                                    modifier = Modifier.size(18.dp),
                                )
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    favoritesTitle,
                                    style = MaterialTheme.typography.titleMedium,
                                    color = MaterialTheme.colorScheme.onSurface,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            } else {
                            Text(
                                profile,
                                style = MaterialTheme.typography.titleMedium,
                                color = MaterialTheme.colorScheme.onSurface,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f, fill = false),
                            )
                            Text(
                                " · ",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            Text(
                                node,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            }
                        }
                    },
                    subtitle = run {
                        val connSlot = RestartNotice.slot(
                            linkState,
                            Link.restartNoticeAtMs.value,
                            System.currentTimeMillis(),
                        )
                        when {
                            // M-442: no node, so no presence to report. Say what it is instead of
                            // printing a meaningless "offline".
                            favorites ->
                                stringResource(R.string.favorites_subtitle)
                            connSlot == ConnectionSlot.RESTARTING ->
                                stringResource(R.string.chat_state_restarting)
                            connSlot == ConnectionSlot.OFFLINE ->
                                stringResource(R.string.chat_state_offline)
                            connSlot == ConnectionSlot.CONNECTING ->
                                stringResource(R.string.chat_state_connecting)
                            // Animated ellipsis: a fixed "typing" reads as a stuck state, the
                            // three dots are the convention every chat app uses for "still
                            // working" (owner, 2026-10-28).
                            Link.isTyping(node, profile) ->
                                stringResource(R.string.typing_indicator) + ".".repeat(typingDots)
                            // #124: the node is already the second half of the title row
                            // ("profile · node"); prefixing the status line with it printed the
                            // node name twice. The status line carries only the presence state.
                            // A-364: four-state text (+ last active for stale/offline), never
                            // collapsing "unknown" into "offline".
                            else -> presenceText(
                                nodePresence(Link.contacts, node, profile),
                                Link.contacts.firstOrNull {
                                    it.node == node && it.profile == profile
                                }?.lastActiveAt,
                                stringResource(R.string.yesterday),
                            )
                        }
                    },
                    embedded = embedded,
                    // A-502: the favorites session is local and never talks to an LLM, so there is
                    // no model / presence / handoff detail to show. Its title must not open the LLM
                    // profile page (the whole page is LLM chrome — A-364 presence, /model, handoff).
                    onTitleClick = if (favorites) null else onOpenProfile,
                    // In a pane the list is visible; the way out is the list, not a back arrow.
                    onBack = if (embedded) null else onBack,
                    actions = {
                        // 模型 / 停止按钮已移到消息列表顶部的状态浮层（owner 2026-11-09）：
                        // 它们是会话状态，不是标题栏动作。标题栏只留分享这一类动作。
                        IconButton(onClick = {
                            // No selection yet: default to the whole conversation window, which is
                            // what "share this chat" means when nothing is ticked.
                            scope.launch {
                                Link.shareRecent(node, profile).fold(
                                    onSuccess = { shareUrl = it },
                                    onFailure = { e -> error = e.message ?: e::class.java.simpleName },
                                )
                            }
                        }) {
                            Icon(
                                Icons.Filled.Share,
                                contentDescription = stringResource(R.string.share),
                            )
                        }
                    },
                )
            }
        },
    ) { pad ->
        val screenWidthDp = LocalConfiguration.current.screenWidthDp
        val padMode = screenWidthDp >= DECISION_PANEL_PAD_MIN_DP
        // A-385: the pad keeps THREE columns and the panel is the third one. The width that decides
        // this is the PANE the chat is drawn in (`contentColumnDp()`: the pane's own width when this
        // chat is embedded in the two-pane host, the window width otherwise) — not the screen — so a
        // wide pane docks the panel beside the chat while a narrow one still covers it.
        val paneColumnDp = contentColumnDp()
        val padDock = padMode && decisionPanelDocks(paneColumnDp)
        // A-383: EVERY image attachment in this conversation, in timeline order, so the full-screen
        // viewer can swipe across the whole run of pictures — not just the ones inside one message.
        // A message can carry several images; the run spans messages ("cross-message"). The base
        // offset map turns a tap on THIS message's Nth image into an index into the conversation
        // list, which is what the viewer pages over.
        // M-1311：两处都绑 timelineBase —— 两张表只数 Confirmed 行的附件，streaming draft（Stream
        // 行）根本不参与；绑整条 timeline 等于 draft 每长一字把整表 O(N) 重扫一遍（与 M-1310 修掉的
        // decor/quotedBy 同一类，当时漏了这两处 —— owner 0.7.112 诊断输入期每帧全表参与）。
        val conversationImages: List<String> = remember(timelineBase) {
            timelineBase.filterIsInstance<TimelineRow.Confirmed>().flatMap { row ->
                drawnAttachments(row.msg.attachments, row.msg.media)
                    .filter { isImageAttachment(it) }
                    .map { Link.mediaUrl(it.uri) ?: it.uri }
            }
        }
        val imageBaseByKey: Map<String, Int> = remember(timelineBase) {
            val bases = LinkedHashMap<String, Int>()
            var acc = 0
            timelineBase.filterIsInstance<TimelineRow.Confirmed>().forEach { row ->
                bases[row.key] = acc
                acc += drawnAttachments(row.msg.attachments, row.msg.media).count { isImageAttachment(it) }
            }
            bases
        }
        // A-419: on a pad wide enough for three columns the panel now DOCKS by default — the owner
        // read 0.7.97 as "no three-column layout" because it always started closed on every form
        // factor and the edge handle was easy to miss. The user's explicit fold is remembered per
        // conversation ([DecisionPanelPrefs]), so re-entering keeps their choice; a phone, or a pane
        // too narrow to keep the chat's minimum column, still starts collapsed with the handle as the
        // visible cover-form entry.
        var decisionsOpen by remember(node, profile) {
            mutableStateOf(
                decisionPanelStartsDocked(
                    paneWidthDp = paneColumnDp,
                    screenWidthDp = screenWidthDp,
                    userCollapsed = DecisionPanelPrefs.isCollapsed(ctx, node, profile),
                )
            )
        }
        // Only the explicit toggle is a choice worth persisting. On the cover form (phone / pane too
        // narrow to dock) the panel is a transient sheet, so the fold is not recorded there — a later
        // wide pad must still default to docked.
        val setDecisionsOpen: (Boolean) -> Unit = { open ->
            decisionsOpen = open
            if (padDock) DecisionPanelPrefs.setCollapsed(ctx, node, profile, !open)
        }
        // A-368: the handle's 待决策 bubble. The count and the panel's 待决策 list read the ONE
        // shared list ([Link.serverDecisions]) and merge it with the live card state through the same
        // rule ([pendingDecisionCount]), so they can never disagree. Refresh on the chat change and on
        // any WS event that touches the pending cards (a new approval/choice arrives over the socket);
        // the panel refreshes the same list when it opens, so its rows and the bubble stay in step.
        val pendingCount = pendingDecisionCount(
            decisions = Link.serverDecisions[profile].orEmpty(),
            cards = Link.pendingCards.value,
            profile = profile,
        )
        // The bubble must be right WITHOUT opening the panel, so the shared list is loaded here and
        // retried (bounded): on the flaky staging link a single failed fetch used to leave the
        // bubble hidden until the panel happened to be opened (A-368, measured on devbox). The card
        // half of the count needs no fetch — [Link.pendingCards] is reactive and read directly.
        LaunchedEffect(node, profile, Link.subscriptionRevision.value) {
            // A-391: the retry loop runs on the app scope so leaving the chat cannot cancel the
            // in-flight decision fetch (it used to die as `rememberCoroutineScope left the
            // composition` and the bubble stayed hidden until the panel was opened).
            Link.scope.launch {
                var tries = 0
                while (tries < 20) {
                    if (Link.state.value == LinkState.LINKED &&
                        Link.refreshDecisions(profile).isSuccess
                    ) break
                    kotlinx.coroutines.delay(1_500)
                    tries++
                }
            }
        }
        Row(Modifier.fillMaxSize().padding(pad)) {
            // A-385b: `rightEdgePullToOpen` (a @Composable modifier factory — it holds a composed
            // `pointerInput` + a gesture-exclusion `DisposableEffect`) must come BEFORE the layout
            // modifiers (`weight`/`fillMaxHeight`). When it trailed `weight(1f)`, the docked panel —
            // a sibling of this Box inside the same Row — composed in a recomposition storm but was
            // never laid out: the Row kept the chat at the full pane width and the 320dp column was
            // pushed off the right edge (measured on devbox: `list=360 chat=958 panel=0`, handle
            // `打开决策面板` vanishing while no panel node existed at all). Ordering the gesture
            // modifier first makes the weighted Box shrink for its docked sibling again.
            Box(
                Modifier
                    .rightEdgePullToOpen(enabled = !decisionsOpen) { setDecisionsOpen(true) }
                    .weight(1f)
                    .fillMaxHeight(),
            ) {
            Column(Modifier.fillMaxSize()) {
            Box(Modifier.weight(1f).fillMaxWidth()) {
            // 状态浮层 / tip 的几何只在这里算一次：浮层高度来自 ChatStatusBarHeight，tip 锚点
            // 在浮层下沿 + 8dp。单位换算走同一个 density，避免 dp/px 混用。
            val density = LocalDensity.current
            val tipGapPx = with(density) { TIP_ANCHOR_GAP_DP.dp.roundToPx() }
            // A-502: the favorites session draws no model status chrome, so the tip anchor must not
            // hang below a bar that is not there.
            val tipTopPx = (if (favorites) 0 else overlayHeightPx) + tipGapPx
            if (!coldStartSettled) {
                androidx.compose.material3.CircularProgressIndicator(
                    Modifier.align(Alignment.Center),
                    strokeWidth = 2.dp,
                )
            }
            // N9: a settled-but-empty conversation used to be a blank screen — indistinguishable
            // from "still loading". Say what empty means and what fills it.
            if (coldStartSettled && messages.isEmpty()) {
                cd.hermes.hermeslink.ui.EmptyState(
                    title = stringResource(R.string.no_messages_yet),
                    reason = stringResource(R.string.empty_chat_reason),
                    modifier = Modifier.align(Alignment.Center),
                )
            }
            // v0.4 UI-1.1/1.2: one decoration per row — the day divider to draw and whether this
            // bubble closes a run (and therefore carries the clock). Grouping is a pure function in
            // ui/ChatGrouping (unit-tested); this is the only place it is applied to the timeline.
            val dayToday = stringResource(R.string.day_today)
            val dayYesterday = stringResource(R.string.yesterday)
            // M-1310：键绑**行集合**而不是 timeline 实例。draft 每长一个字都会让 timeline 换一个新
            // 实例，原先 `remember(timeline)` 于是每键把整表分组 O(N) 重算一遍（owner 诊断里
            // bubbleRenders 78% 内容未变、输入期每帧重组，这条 map 重建就是其中一环）。
            // 分组只跟"有哪些行"走：base 行 + draft 行在/不在，就是分组的全部输入。
            val decor: DecorIndex = remember(timelineBase, liveDraft != null, dayToday, dayYesterday) {
                val decos = ChatGrouping.decorate(
                    rows = timeline.map { row ->
                        ChatRowInput(
                            atMs = row.sortAtMs,
                            direction = when (row) {
                                is TimelineRow.Confirmed -> row.msg.direction
                                is TimelineRow.Local -> "app"
                                is TimelineRow.Stream -> "node"
                            },
                        )
                    },
                    todayLabel = dayToday,
                    yesterdayLabel = dayYesterday,
                )
                timeline.mapIndexed { i, row -> row.key to decos[i] }.toMap().let { DecorIndex(it) }
            }
            // 引用（回复）关系一次算好。以前是在 item lambda 里现场扫 `visibleMessages`，等于把整个
            // 列表捕获进每一行 —— Compose 于是无法跳过任何一行：每来一条消息，屏幕上的气泡全部重画
            // （实测 0.7.26：85 s / 650 次组合、598 次内容没变，见 BubbleRenderProbe）。
            // M-1310：同理绑行集合 + draft 的 anchor（文本变不改引用，anchor 变才改），不绑 timeline 实例。
            // M-1311：锚→行的查找走**按 anchor 建的索引**。原先每行 `visibleMessages.firstOrNull {
            // rowMatchesAnchor(...) }` 扫全表：4 863 行的会话里每合并一页就重建一次这张 map，O(N²)
            // （≈2 千万次比较/页），这是 owner 0.7.112 诊断「进会话 20–47 s 才追平」与「timeline=4863
            // 参与每次 merge」在渲染侧的同一根因。索引一次 O(N)，每行查找 O(1)。
            // 索引按 [rowMatchesAnchor] 的**两个匹配条件**各登记一键（msgId 与 `seq:<n>`）：只登记
            // quoteAnchor 的单键会把「行有 msgId、而引用帧的 reply_to 用的是 seq 形式」这种组合查丢
            // —— 那正是历史上「引用原文未加载」的来路（LinkRules.quoteAnchor 的注释），不能为了建
            // 索引把它收窄。首次出现优先（putIfAbsent 按列表顺序），与 firstOrNull 一致；两种键同一行
            // 字面碰撞（msgId 恰好写作 `seq:<n>`）时两序可能岔开，msg_id 是网关生成、不会长成这种形状。
            val anchorRows: Map<String, Message> = remember(visibleMessages) {
                val byAnchor = HashMap<String, Message>(visibleMessages.size * 2)
                for (m in visibleMessages) {
                    m.msgId?.takeIf { it.isNotBlank() }?.let { byAnchor.putIfAbsent(it, m) }
                    if (m.seq > 0) byAnchor.putIfAbsent("seq:${m.seq}", m)
                }
                byAnchor
            }
            val quotedBy: QuoteIndex = remember(timelineBase, visibleMessages, liveDraft?.anchor) {
                QuoteIndex(timeline.associate { row ->
                    row.key to when (row) {
                        is TimelineRow.Stream -> row.anchor?.let { id -> anchorRows[id] }
                        is TimelineRow.Confirmed -> {
                            val m = row.msg
                            if (isStatusNotice(m.text)) null
                            else m.replyTo?.let { id -> anchorRows[id] }
                        }
                        else -> null
                    }
                })
            }
            LazyColumn(
                        // 反序布局：index 0 就是视觉底部（= 最新一条）。贴底是布局性质，不是要维护的状态；
                        // 「加载更早」变成在末尾追加，视口零位移。做法照 Google 官方 Jetchat 示例
                        // （见 docs/CHAT-SCROLL-REFERENCES.md）。
                        reverseLayout = true,
                        state = listState,
                        modifier = Modifier.fillMaxSize().debugSize("消息列表"),
                        // 顶部留出「状态浮层高度 + 8dp」：最新气泡永远从浮层下方开始，浮层
                        // 不压在消息上（owner 2026-11-09）。
                        contentPadding = PaddingValues(
                            start = Ux.spaceMd,
                            // A-502: no model status chrome on favorites — do not reserve its height,
                            // or the newest bubble starts below a blank band where the bar used to be.
                            top = if (favorites) Ux.spaceSm
                            else ChatStatusBarHeight + TIP_ANCHOR_GAP_DP.dp,
                            end = Ux.spaceMd,
                            bottom = Ux.spaceMd,
                        ),
                        verticalArrangement = Arrangement.spacedBy(Ux.spaceXs),
                    ) {
                        // ONE timeline (§9-2). A confirmed row and its local outbox row share a
                        // key (msgId), so acknowledging a message replaces the bubble in place
                        // instead of removing it from a bottom section and re-adding it at its seq
                        // position. Order is tap time for our messages, server time for the
                        // agent's — never seq, which is assigned after the undo window closes.
                        // 数据最新在前：反序布局里 index 0 落在底部，所以这里必须倒着喂。
                        items(
                            items = renderRows,
                            key = { it.key },
                        ) { item ->
                            when (item) {
                                is TimelineRow.Stream -> {
                                    // The typewriter bubble (§13-④): a node bubble over text that
                                    // is not final. No long-press actions — there is no row to
                                    // reply to or delete yet; the final message brings those.
                                    val draftMsg = Message(
                                        seq = 0,
                                        direction = "node",
                                        text = item.text,
                                        replyTo = item.anchor,
                                        kind = "stream",
                                        createdAtMs = item.atMs,
                                        profile = profile,
                                    )
                                    MessageBubble(
                                        msg = draftMsg,
                                        quoted = quotedBy[item.key],
                                        dayLabel = decor[item.key]?.dayLabel,
                                        showStamp = decor[item.key]?.showStamp ?: true,
                                    )
                                }
                                is TimelineRow.Confirmed -> {
                                    val msg = item.msg
                                    if (msg.kind == "approval" || msg.kind == "card") {
                                        // One renderer for every interactive prompt. It owns the
                                        // submit lifecycle (spinner → immediate "sent" → server
                                        // truth), which the old fire-and-forget card lacked.
                                        InteractiveCard(msg) { value -> Link.resolveChoice(msg, value) }
                                    } else {
                                        // The anchor on an agent row comes from Hermes itself
                                        // (`_reply_anchor_for_event`): "this answers that message".
                                        // It is a real reply relation, so it renders — but a runtime
                                        // notice (💾/↪/⏳) is not an answer to anything, and an
                                        // unresolvable agent anchor must stay silent instead of
                                        // shouting 「原文未加载」.
                                        // A turn is a CHAIN, not one bubble: the answer that opens
                                        // it and the final report both answer the user's message
                                        // (they get a quote header); progress ticks, redirects and
                                        // housekeeping notices do not (isStatusNotice). Deciding by
                                        // "is this an answer" rather than "is it adjacent" is what
                                        // keeps both ends of the chain and drops the middle.
                                        val quotedRow = quotedBy[item.key]
                                        MessageBubble(
                                            msg = msg,
                                            dayLabel = decor[item.key]?.dayLabel,
                                            showStamp = decor[item.key]?.showStamp ?: true,
                                            // P-2b: briefly marks the message a decision jumped
                                            // to; the semantics tag is the gate's readable hook.
                                            highlighted = msg.seq == highlightSeq,
                                                // The quoted row, resolved from what is on screen —
                                            // the frame only carries the msg_id.
                                            quoted = quotedRow,
                                            // §13-① A: when the original is outside the loaded
                                            // window, still show WHO this answers — a reply with no
                                            // header at all reads as a non-sequitur.
                                            // Only the user's own quote gets the explicit fallback: a
                                            // reply to something outside the window still needs to
                                            // say who it answers. An agent reply whose anchor cannot
                                            // be resolved just shows no header.
                                            quoteFallbackName = if (
                                                msg.direction == "app" &&
                                                msg.replyTo != null &&
                                                quotedRow == null
                                            ) {
                                                profile
                                            } else {
                                                null
                                            },
                                            onOpenImage = { _, index ->
                                                // A-383: page over the whole conversation's images, not
                                                // just this message's — the tapped image's global index
                                                // is this message's base offset plus the local index.
                                                val base = imageBaseByKey[item.key] ?: 0
                                                viewer = conversationImages to (base + index)
                                            },
                                            onReply = { replyTarget = it },
                                            onForward = { target -> forwarding = target },
                                            onDelete = { target ->
                                                scope.launch {
                                                    Link.deleteMessage(node, profile, target.msgId, target.seq)
                                                }
                                            },
                                            selectMode = selectingMessages,
                                            selected = selectedSeqs.contains(msg.seq),
                                            onToggleSelect = {
                                                if (!selectedSeqs.remove(msg.seq)) selectedSeqs.add(msg.seq)
                                            },
                                            onStartSelect = {
                                                selectingMessages = true
                                                selectedSeqs.clear()
                                                selectedSeqs.add(msg.seq)
                                            },
                                        )
                                    }
                                }
                                is TimelineRow.Local -> {
                                    val row = item.row
                                    OutboxBubble(
                                        outbox = row,
                                        // M-1311 同类：这两处原先也在 item lambda 里扫全表（每组合一条
                                        // 本地行 = 一遍 4 863 行），与 quotedBy 同一把索引。
                                        quoted = row.replyTo?.let { id -> anchorRows[id] },
                                        quoteFallbackName = if (
                                            row.replyTo != null &&
                                            anchorRows[row.replyTo] == null
                                        ) profile else null,
                                        showCountdown = graceSeconds > 0,
                                        // Withdraw = the bubble disappears, the text and its
                                        // pictures go back to the composer, and a snackbar offers
                                        // 撤销 for a few seconds. No placeholder row: nothing was
                                        // ever sent, so nothing needs a tombstone (§9-1).
                                        onWithdraw = { id ->
                                            scope.launch {
                                                val withdrawn = Link.withdrawMessage(id)
                                                if (withdrawn != null) {
                                                    // N6: withdrawal succeeded — light tick, then
                                                    // the snackbar with 撤销.
                                                    haptics.performHapticFeedback(
                                                        androidx.compose.ui.hapticfeedback.HapticFeedbackType.LongPress,
                                                    )
                                                    val kept = cd.hermes.hermeslink.data.OutboxManager
                                                        .decodeAttachments(withdrawn.attachmentsJson)
                                                    if (draftState.value.isBlank()) draftState.value = withdrawn.text
                                                    kept.forEach { att ->
                                                        if (staged.none { it.path == att.path }) staged.add(att)
                                                    }
                                                    val result = showTip(
                                                        message = ctx.getString(R.string.withdrawn_snack),
                                                        actionLabel = ctx.getString(R.string.undo_action),
                                                    )
                                                    if (result == SnackbarResult.ActionPerformed) {
                                                        Link.undoWithdraw(id)
                                                        // Take back exactly what was restored, and
                                                        // only if it has not been typed over.
                                                        if (draftState.value == withdrawn.text) draftState.value = ""
                                                        staged.removeAll { att ->
                                                            kept.any { it.path == att.path }
                                                        }
                                                    } else {
                                                        Link.discardWithdrawn(id)
                                                    }
                                                }
                                            }
                                        },
                                        onSendNow = { id ->
                                            // M-1315 `send_to_deliver` 起点：点「立即发送」/重试
                                            //（终点 = 网关推来的 deliver/receipt 帧到达）。
                                            UiPerf.sendNowTapped()
                                            Link.fireNow(id)
                                        },
                                        onRetry = { id -> Link.fireNow(id) },
                                    )
                                }
                            }
                        }
                        if (hasOlder && messages.isNotEmpty()) {
                            item(key = "load-older") {
                                Column(
                                    Modifier.fillMaxWidth(),
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                ) {
                                    TextButton(
                                        enabled = !loadingOlder,
                                        onClick = {
                                            loadingOlder = true
                                            // 用户显式走进历史：视口从这一刻归他（TAIL 会在他看旧消息时
                                            // 把他拽回底部）。模型里这条是 onLoadOlder。
                                            scroll.onLoadOlder()
                                            syncScroll()
                                            scope.launch {
                                                val n = Link.loadOlder(node, profile)
                                                // Fewer than a full page means we reached the
                                                // beginning: stop offering the button.
                                                if (n < 200) hasOlder = false
                                                loadingOlder = false
                                                // 反序布局里更早的消息追加在**末尾**（视觉顶部），已渲染
                                                // 部分的下标不变、视口零位移 —— 不需要任何锚点计算。
                                                DebugLog.add("follow", "load older n=$n (appended)")
                                            }
                                        },
                                    ) {
                                        Text(
                                            if (loadingOlder) stringResource(R.string.loading_older)
                                            else stringResource(R.string.load_older),
                                            style = MaterialTheme.typography.labelMedium,
                                        )
                                    }
                                    // 非链路失败内联在这次「翻历史」操作上，不再挂到列表头的
                                    // 连接红字（A-272）：只有 loading 的这次失败才出现在这里，
                                    // 下一次翻页成功即被 OpFailures.clear 收走。
                                    OpFailures.state[OpFailures.CHAT_LOAD_OLDER]?.let { raw ->
                                        Text(
                                            Failures.text(androidx.compose.ui.platform.LocalContext.current, raw)
                                                ?: stringResource(R.string.err_generic),
                                            color = MaterialTheme.colorScheme.error,
                                            style = MaterialTheme.typography.bodySmall,
                                        )
                                    }
                                }
                            }
                        }
                    }

                // ① 列表视口顶部的常驻状态浮层（owner 2026-11-09）：左「模型 · provider」，
                // 右「停止」只在 agent 真的在跑时出现（否则整块不占位）。它属于消息视口，
                // 不属于标题栏；高度实测后喂给 contentPadding，气泡不会钻到它下面。
                val overlayRuntime = Link.runtimeModels["$node/$profile"]
                val overlayModel = overlayRuntime?.model.orEmpty()
                val overlayProvider = overlayRuntime?.provider.orEmpty()
                val overlayWorking = Link.isTyping(node, profile)
                val bodyMedium = MaterialTheme.typography.bodyMedium
                // provider 是次信息：字号 = 主字号 × 0.8，颜色 onSurfaceVariant；
                // 模型/provider 之间用细点 + 空格，不用竖线（owner 明确要求）。
                val secondaryModelStyle = bodyMedium.copy(fontSize = bodyMedium.fontSize * 0.8f)
                // A-502: the favorites session has no node and never touches an LLM — it must not
                // wear the model status chrome. Same rule as its header (M-442): a local collection
                // is not a machine, so there is nothing to report here. Absent = takes no slot.
                if (!favorites) {
                    Surface(
                        // #126: 通栏 —— 去掉圆角与左右 margin，浮条铺满消息视口宽度。
                        shape = RectangleShape,
                        color = MaterialTheme.colorScheme.surface.copy(alpha = 0.92f),
                        modifier = Modifier
                            .align(Alignment.TopCenter)
                            .fillMaxWidth()
                            .height(ChatStatusBarHeight)
                            .onSizeChanged { overlayHeightPx = it.height },
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                // 浮层高 = 单行内容 + 上下 4dp；左右是内容留白，不再是浮条的 margin。
                                .padding(horizontal = TIP_SIDE_INSET_DP.dp, vertical = 4.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            // #126: 模型 + provider 整体放进一颗胶囊，不再散成两段裸文本。
                            Surface(
                                shape = RoundedCornerShape(percent = 50),
                                color = MaterialTheme.colorScheme.surfaceContainer,
                                modifier = Modifier.weight(1f),
                            ) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = Ux.spaceSm),
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        text = overlayModel.ifBlank {
                                            stringResource(R.string.profile_model_unknown)
                                        },
                                        style = bodyMedium,
                                        color = if (overlayModel.isBlank()) {
                                            MaterialTheme.colorScheme.onSurfaceVariant
                                        } else {
                                            MaterialTheme.colorScheme.onSurface
                                        },
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f, fill = false),
                                    )
                                    if (overlayModel.isNotBlank() && overlayProvider.isNotBlank()) {
                                        Text(
                                            text = " · ",
                                            style = secondaryModelStyle,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                        Text(
                                            text = overlayProvider,
                                            style = secondaryModelStyle,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f, fill = false),
                                        )
                                    }
                                }
                            }
                            // §15 A2: only while the agent is actually working — a stop button that is
                            // always there reads as "the agent is always busy". Absent = takes no slot.
                            if (overlayWorking) {
                                val stopLabel = stringResource(R.string.stop_turn)
                                Surface(
                                    onClick = {
                                        scope.launch {
                                            val outcome = runCatching { Link.stopTurn(node, profile) }
                                            val text = outcome.fold(
                                                onSuccess = { stopped ->
                                                    ctx.getString(
                                                        if (stopped) R.string.stop_requested
                                                        else R.string.stop_nothing_running
                                                    )
                                                },
                                                onFailure = { e ->
                                                    ctx.getString(
                                                        R.string.stop_failed,
                                                        e.message ?: e::class.java.simpleName,
                                                    )
                                                },
                                            )
                                            showTip(text)
                                        }
                                    },
                                    shape = RoundedCornerShape(16.dp),
                                    color = MaterialTheme.colorScheme.errorContainer,
                                    contentColor = MaterialTheme.colorScheme.onErrorContainer,
                                    modifier = Modifier
                                        .padding(start = Ux.spaceXs)
                                        .semantics { contentDescription = stopLabel },
                                ) {
                                    Row(
                                        modifier = Modifier.padding(horizontal = 10.dp, vertical = Ux.space2xs),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Icon(
                                            Icons.Filled.Stop,
                                            contentDescription = null,
                                            modifier = Modifier.size(14.dp),
                                        )
                                        Spacer(Modifier.width(Ux.space2xs))
                                        Text(stopLabel, style = MaterialTheme.typography.labelMedium)
                                    }
                                }
                            }
                        }
                    }
                    }

                // Handoff banner: an OVERLAY pinned to the top of the chat area, above the list —
                // never a list item (it would scroll away) and never over the composer/newest
                // bubble (owner: "banner 浮在 lazylist 上面，不是 lazyitem 的元素").
                // Keyed by the PAIR: handoff state is per (node, profile) since v0.4 crosstalk.
                val hkey = "$node/$profile"
                val hStep = Link.handoffStep[hkey]
                val hNote = Link.handoffNote[hkey]
                val hState = Link.handoffState[hkey] // pending / running / resolved / null
                val bannerVisible = hStep != null || hNote != null ||
                    hState == "pending" || hState == "running"
                // ③ 同一时刻只有一条 tip：交接横幅与 snackbar 共用一个锚点，snackbar 在显示时
                // 交接横幅让位（后出现的替换先出现的，不叠加）。
                if (bannerVisible && snackbar.currentSnackbarData == null) {
                    val remoteRunning = hStep == null && hState == "running"
                    Row(
                        Modifier
                            .align(Alignment.TopCenter)
                            // 与所有 tip 同一个锚点：状态浮层下沿 + 8dp。
                            .offset { IntOffset(0, tipTopPx) }
                            .fillMaxWidth()
                            .padding(horizontal = TIP_SIDE_INSET_DP.dp)
                            .clip(RoundedCornerShape(14.dp))
                            .background(MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.92f))
                            .padding(horizontal = Ux.spaceSm, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Text(
                                when {
                                    hStep != null -> hNote ?: stringResource(R.string.handoff_running)
                                    remoteRunning -> stringResource(R.string.handoff_remote_running)
                                    hNote != null -> hNote
                                    else -> stringResource(R.string.handoff_alert)
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onErrorContainer,
                            )
                            if (hStep == null && hNote == null && !remoteRunning) {
                                Text(
                                    stringResource(R.string.handoff_alert_detail),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onErrorContainer.copy(alpha = 0.75f),
                                )
                            }
                        }
                        // "立即交接" only while the state is pending AND this device is not running
                        // the sequence. Once claimed (running) or finished (resolved) it must not
                        // re-appear — and clicking it re-ran startHandoff() because the re-entrancy
                        // guard had already been cleared.
                        if (hStep == null && hState == "pending") {
                            TextButton(
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                                    horizontal = 4.dp, vertical = 0.dp,
                                ),
                                onClick = { scope.launch { runCatching { Link.startHandoff(node, profile) } } },
                            ) { Text(stringResource(R.string.handoff_start)) }
                        }
                        // A claim whose owner died mid-sequence leaves this device showing
                        // 「他端处理」 forever: the server treats an expired lease as claimable
                        // again, but nothing on screen let the user act on it (owner, 2026-10-28:
                        // 「一直没交接，从'正在写'变成'他端处理'」). While that other device is
                        // still inside its lease the call just returns false and the banner stays.
                        if (hStep == null && remoteRunning) {
                            TextButton(
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                                    horizontal = 4.dp, vertical = 0.dp,
                                ),
                                onClick = {
                                    scope.launch { runCatching { Link.startHandoff(node, profile) } }
                                },
                            ) { Text(stringResource(R.string.handoff_takeover)) }
                        }
                        // Dismiss clears the banner on EVERY device (server-side resolve). Hidden
                        // while another device is running it — that device owns the outcome.
                        if (hStep == null && !remoteRunning) {
                            TextButton(
                                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                                    horizontal = 4.dp, vertical = 0.dp,
                                ),
                                onClick = {
                                    Link.dismissHandoffAlert(node, profile)
                                    // Keyed by the PAIR like every other handoff map: a bare profile
                                    // removed a key that never existed, so the local note (and with
                                    // it the banner) survived the dismiss.
                                    Link.handoffNote.remove("$node/$profile")
                                },
                            ) { Text(stringResource(R.string.handoff_alert_dismiss)) }
                        }
                    }
                }

                // Telegram's "↓ N" pill. It only exists because the list stops following the tail
                // while the user reads history — without it, suppressing the auto-scroll would
                // strand them with no visible way back.
                // 有未读入站消息 → 立刻出现（数字是"还没看到的别人的消息"）；没有未读时，
                // 只有真的离开底部超过一行才画那只箭头 —— 刚离开底部一点点就弹按钮没有意义。
                // M-1195：per-scroll 的 derivedStateOf 读点收敛到这个子 composable 里 —— 只有它在
                // 滚动时重组，不再是整个 ChatScreen 每帧重组（scrolledAwayPx 读
                // firstVisibleItemScrollOffset，滚动每帧都变）。
                JumpToTailPill(
                    scrolledAwayPx = scrolledAwayPxState,
                    newerBelow = newerBelowState,
                    pillMinPx = pillMinPx,
                    visible = initialJump && scrollMode == ChatScrollModel.Mode.FREE,
                    onJump = {
                        scope.launch {
                            val jump = scroll.onJumpToTail(newestSeq, "fab")
                            syncScroll()
                            applyScroll(jump)
                        }
                    },
                )

            // ③ 所有瞬时 tip 的唯一位置：状态浮层下沿 + 8dp（owner 2026-11-09）。撤回撤销、
            // 发送失败、停止回执、转发结果都走这里；它不再是底部的 Scaffold snackbar（#70 的
            // 旧位置会压输入栏），也不压最新气泡。宽度按内容区留出左右 12dp。
            // 纯几何契约：tipTopEdgeY() in LinkRules.kt + TipPlacementTest；旧的
            // snackbarTopEdgeY()/SnackbarPlacementTest 仍是「不许压输入栏」的回归守卫。
            SnackbarHost(
                snackbar,
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .offset { IntOffset(0, tipTopPx) }
                    .fillMaxWidth()
                    .padding(horizontal = TIP_SIDE_INSET_DP.dp),
            )
            }
            viewer?.let { (urls, index) ->
                ImageViewerDialog(images = urls, startIndex = index) { viewer = null }
            }
            // 文本附件预览：气泡只写 `textPreviewRequest`，对话框由这里唯一持有 ——
            // 气泡树每帧重建，状态不能挂在里面。
            textPreviewRequest.value?.let { ref ->
                TextPreviewDialog(
                    ref = ref,
                    onDismiss = { textPreviewRequest.value = null },
                    onOpenExternal = {
                        textPreviewRequest.value = null
                        scope.launch { openExternally(ctx, ref) }
                    },
                )
            }
            // §13-① B: forwarding is "pick a conversation, send the snapshot there". The snapshot
            // is a normal message on the existing send path, so the undo window, the outbox, the
            // offline queue and 秒传 for its attachments all apply unchanged.
            forwarding?.let { source ->
                val targets = forwardTargets(Link.contacts, node, profile)
                ModalBottomSheet(onDismissRequest = { forwarding = null }) {
                    Text(
                        stringResource(R.string.forward_to_title),
                        style = MaterialTheme.typography.titleMedium,
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = Ux.spaceXs),
                    )
                    if (targets.isEmpty()) {
                        Text(
                            stringResource(R.string.forward_no_targets),
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(horizontal = 20.dp, vertical = Ux.spaceSm),
                        )
                    }
                    LazyColumn(modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp)) {
                        items(targets, key = { it.node + "/" + it.profile }) { contact ->
                            androidx.compose.material3.ListItem(
                                headlineContent = { Text(contact.profile) },
                                supportingContent = {
                                    Text(
                                        contact.node,
                                        style = MaterialTheme.typography.bodySmall,
                                    )
                                },
                                modifier = Modifier.clickable {
                                    forwarding = null
                                    scope.launch {
                                        // Attachments travel as references: the sha256 is enough
                                        // for the gateway's 秒传, so forwarding a picture costs no
                                        // upload at all.
                                        val refs = source.attachments.map { ref ->
                                            cd.hermes.hermeslink.data.StagedAttachment(
                                                path = null,
                                                sha256 = ref.sha256,
                                                name = ref.name ?: "file",
                                                bytes = ref.size ?: 0L,
                                                mime = ref.mime ?: "application/octet-stream",
                                            )
                                        }
                                        val outcome = runCatching {
                                            Link.send(
                                                node = contact.node,
                                                profile = contact.profile,
                                                text = forwardedText(
                                                    source.text,
                                                    profile,
                                                    ctx.getString(R.string.forwarded_from),
                                                ),
                                                media = source.media,
                                                attachments = refs,
                                            )
                                        }
                                        outcome.onSuccess {
                                            showTip(ctx.getString(R.string.forward_sent, contact.profile))
                                        }.onFailure { e ->
                                            error = e.message ?: "forward failed"
                                        }
                                    }
                                },
                            )
                        }
                    }
                    Spacer(Modifier.height(Ux.spaceMd))
                }
            }
            shareUrl?.let { url ->
                androidx.compose.material3.AlertDialog(
                    onDismissRequest = { shareUrl = null },
                    title = { Text(stringResource(R.string.share_created)) },
                    text = { Text(url, style = MaterialTheme.typography.bodySmall) },
                    confirmButton = {
                        TextButton(onClick = {
                            val clipboard = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                                    as android.content.ClipboardManager
                            clipboard.setPrimaryClip(
                                android.content.ClipData.newPlainText("HermesLink", url)
                            )
                            shareUrl = null
                        }) { Text(stringResource(R.string.copy)) }
                    },
                    dismissButton = {
                        Row {
                            // Hands the link to the system share sheet, the way Telegram's share
                            // action does — the user picks the destination app themselves.
                            TextButton(onClick = {
                                val send = android.content.Intent(
                                    android.content.Intent.ACTION_SEND
                                ).apply {
                                    type = "text/plain"
                                    putExtra(android.content.Intent.EXTRA_TEXT, url)
                                }
                                ctx.startActivity(
                                    android.content.Intent.createChooser(
                                        send,
                                        ctx.getString(R.string.share),
                                    )
                                )
                            }) { Text(stringResource(R.string.share)) }
                            TextButton(onClick = { shareUrl = null }) {
                                Text(stringResource(R.string.pin_cancel))
                            }
                        }
                    },
                )
            }
            // (handoff banner moved to the top of the chat list — see the LazyColumn's first item.)
            // Reply bar: what the next message answers, with a way out of it. It renders through
            // the SAME QuoteHeader as the bubbles — the third hand-rolled copy of this block was
            // still printing raw markdown above the input row.
            replyTarget?.let { target ->
                Row(
                    Modifier.fillMaxWidth().padding(start = Ux.spaceMd, top = Ux.space2xs, end = Ux.space2xs, bottom = Ux.space2xs),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    QuoteHeader(
                        author = stringResource(
                            R.string.replying_to,
                            if (target.direction == "app") stringResource(R.string.you)
                            else profile,
                        ),
                        text = target.text,
                        modifier = Modifier.weight(1f),
                    )
                    IconButton(onClick = { replyTarget = null }) {
                        Icon(
                            Icons.Filled.Close,
                            contentDescription = stringResource(R.string.cancel_reply),
                        )
                    }
                }
            }
            // Composer staging strip: one thumbnail per picked image, in pick order, each with
            // its own delete. Order here IS the attachment order in the message.
            if (staged.isNotEmpty()) {
                androidx.compose.foundation.lazy.LazyRow(
                    Modifier.fillMaxWidth().padding(horizontal = Ux.spaceSm, vertical = Ux.space2xs),
                    horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
                ) {
                    itemsIndexed(staged, key = { _, a -> a.sha256 + a.path }) { index, att ->
                        Box {
                            val isImage = att.mime.startsWith("image/")
                            if (isImage) {
                                coil.compose.AsyncImage(
                                    model = java.io.File(att.path ?: ""),
                                    contentDescription = att.name,
                                    modifier = Modifier
                                        .size(64.dp)
                                        .clip(RoundedCornerShape(8.dp)),
                                    contentScale = androidx.compose.ui.layout.ContentScale.Crop,
                                )
                            } else {
                                // Any file, not just pictures (report P1-2): a log/config gets a
                                // labelled tile — a broken image thumbnail would read as corrupt.
                                Column(
                                    Modifier
                                        .size(64.dp)
                                        .clip(RoundedCornerShape(8.dp))
                                        .background(MaterialTheme.colorScheme.surfaceVariant)
                                        .padding(Ux.space2xs),
                                    verticalArrangement = Arrangement.Center,
                                ) {
                                    Text(
                                        "📄",
                                        style = MaterialTheme.typography.titleMedium,
                                    )
                                    Text(
                                        att.name.take(18),
                                        style = MaterialTheme.typography.labelSmall,
                                        maxLines = 2,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                            }
                            // The delete chip: an icon with no text is invisible to uiautomator
                            // by label, so give it a description (it also reads to TalkBack).
                            Text(
                                "✕",
                                color = MaterialTheme.colorScheme.onError,
                                style = MaterialTheme.typography.labelSmall,
                                modifier = Modifier
                                    .align(Alignment.TopEnd)
                                    .clip(RoundedCornerShape(8.dp))
                                    .background(MaterialTheme.colorScheme.error)
                                    .clickable {
                                        val removed = staged.removeAt(index)
                                        Link.discardStaged(listOf(removed))
                                    }
                                    .padding(horizontal = 5.dp, vertical = 1.dp),
                            )
                        }
                    }
                }
            }
            // Derived on purpose (M-1190): this boolean changes only when the field goes
            // empty↔non-empty, so the send button does not re-subscribe the whole ChatScreen to
            // every keystroke. The draft text itself is read only inside `ComposerField`.
            val sendEnabled by remember {
                derivedStateOf { draftState.value.isNotBlank() || staged.isNotEmpty() }
            }
            Row(
                Modifier.fillMaxWidth().padding(Ux.spaceSm),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                ComposerField(draftState, profile)
                Spacer(Modifier.width(Ux.spaceXs))
                // Multi-pick into the composer staging area — picking no longer sends anything
                // on its own. The user reviews, deletes, captions, THEN sends (or withdraws).
                val picker = androidx.activity.compose.rememberLauncherForActivityResult(
                    androidx.activity.result.contract.ActivityResultContracts.PickMultipleVisualMedia(9)
                ) { uris ->
                    if (!uris.isNullOrEmpty()) {
                        scope.launch {
                            val newOnes = Link.stageAttachments(uris)
                            if (newOnes.isEmpty()) {
                                error = ctx.getString(R.string.pick_files_failed)
                            } else {
                                staged.addAll(newOnes)
                            }
                        }
                    }
                }
                // Two sources behind one paperclip (report P1-2): the album (images, up to 9) and
                // the system file picker (any type — a log or a config is the agent's bread and
                // butter). The old code only ever opened the image picker.
                val filePicker = androidx.activity.compose.rememberLauncherForActivityResult(
                    androidx.activity.result.contract.ActivityResultContracts.OpenDocument()
                ) { uri ->
                    if (uri != null) {
                        scope.launch {
                            val newOnes = Link.stageAttachments(listOf(uri))
                            if (newOnes.isEmpty()) {
                                error = ctx.getString(R.string.pick_files_failed)
                            } else {
                                staged.addAll(newOnes)
                            }
                        }
                    }
                }
                var pickingSource by remember { mutableStateOf(false) }
                IconButton(onClick = { pickingSource = true }) {
                    Icon(Icons.Filled.AttachFile, contentDescription = stringResource(R.string.attach))
                }
                if (pickingSource) {
                    AlertDialog(
                        onDismissRequest = { pickingSource = false },
                        title = { Text(stringResource(R.string.attach)) },
                        text = {
                            Column {
                                TextButton(
                                    onClick = {
                                        pickingSource = false
                                        picker.launch(
                                            androidx.activity.result.PickVisualMediaRequest(
                                                androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia.ImageOnly
                                            )
                                        )
                                    },
                                    modifier = Modifier.fillMaxWidth(),
                                ) { Text(stringResource(R.string.attach_photos)) }
                                TextButton(
                                    onClick = {
                                        pickingSource = false
                                        // Anything the system can hand over; the gateway keeps
                                        // the content type and the app renders non-images as a
                                        // labelled file tile.
                                        filePicker.launch(
                                            arrayOf(
                                                "text/plain", "text/*", "application/json",
                                                "application/pdf", "application/zip",
                                                "application/gzip", "application/x-tar",
                                                "application/octet-stream", "image/*",
                                            )
                                        )
                                    },
                                    modifier = Modifier.fillMaxWidth(),
                                ) { Text(stringResource(R.string.attach_files)) }
                            }
                        },
                        confirmButton = {
                            TextButton(onClick = { pickingSource = false }) {
                                Text(stringResource(R.string.pin_cancel))
                            }
                        },
                    )
                }
                IconButton(
                    enabled = sendEnabled,
                    onClick = {
                        val text = draftState.value.trim()
                        val atts = staged.toList()
                        if (text.isEmpty() && atts.isEmpty()) return@IconButton
                        // M-1315 `send_to_bubble` 起点：点发送（终点 = 本地气泡绘出的帧）。
                        UiPerf.sendTapped()
                        draftState.value = ""
                        staged.clear()
                        // Collapse the keyboard the moment a send lands: the chat area is the point,
                        // and a lingering IME halves it (owner: "发送完立即收起键盘").
                        focusManager.clearFocus()
                        // 发送走进程级 scope：用户点完发送马上离开会话时，组合 scope 会被取消，
                        // 消息就停在 local_pending（owner 2026-11-02 实测，日志是
                        // `dispatch-fail … rememberCoroutineScope left the composition`）。
                        val anchor = replyTarget?.let { quoteAnchor(it) }
                        replyTarget = null
                        // T-7：发送只把状态机切到 TAIL，不在这里同步滚 —— 此刻本地待发行还没进
                        // 时间线，滚到的是"旧的最新一条"（owner 2026-11-03 实测：种 12 条发一条，
                        // 列表仍是 12 条、第 13 条不可见）。本地行插入后由下面的 onRowsArrived effect
                        // 在布局完成后贴底；seq 回来（本地行 → 确认行，同 key 同位置）不再跳第二次。
                        scroll.onJumpToTail(newestSeq, "send")
                        syncScroll()
                        Link.sendInBackground(
                            node, profile, text, attachments = atts, replyTo = anchor,
                            onFailed = { msg -> error = msg },
                        )
                    },
                ) {
                    Icon(
                        Icons.AutoMirrored.Filled.Send,
                        contentDescription = stringResource(R.string.send),
                    )
                }
            }
            }
            // 收起时两种形态都画手柄 —— pad 以前只有展开的双栏、没有任何入口。
            if (!decisionsOpen) {
                DecisionHandle(
                    onToggle = { setDecisionsOpen(true) },
                    pendingCount = pendingCount,
                    modifier = Modifier.align(Alignment.CenterEnd),
                )
            } else if (!padMode) {
                    // 88% 面板 + 12% 遮罩；点遮罩收起（面板本身不改变聊天列宽）。
                    //
                    // `pointerInput` 而不是 `clickable`：Compose 1.12 的 a11y 树只保留未被
                    // 后续节点遮挡的部分（`getAllUncoveredSemanticsNodesToMap`）。全屏 clickable
                    // 会让这个遮罩成为一整个无障碍节点，把下面的聊天整棵子树减成空 —— 点「看上下文」
                    // 后即便视口真的跳到了目标行，uiautomator 也读不到它（实测：面板开着时 dump 从
                    // 61 个节点掉到 34 个，`seed N` 全部消失）。pointerInput 保留「点空白收起」，
                    // 但不注册语义节点，左侧 12% 的聊天因此仍在无障碍树里。
                    Box(
                        Modifier
                            .fillMaxSize()
                            .background(Color.Black.copy(alpha = 0.32f))
                            .pointerInput(decisionsOpen) {
                                detectTapGestures { setDecisionsOpen(false) }
                            },
                    )
                    DecisionPanel(
                        profile = profile,
                        onClose = { setDecisionsOpen(false) },
                        // Cover form: 看上下文 must fold the panel back. The panel covers 88% of the
                        // window, and Compose's a11y tree drops the chat subtree under it
                        // (`getAllUncoveredSemanticsNodesToMap`) — so a jump that leaves the panel
                        // open lands on a chat the user (and the device gate) cannot read. Closing
                        // first is what makes the jump observable.
                        onJumpToMessage = { seq -> setDecisionsOpen(false); jumpToDecisionMessage(seq) },
                        modifier = Modifier
                            .align(Alignment.CenterEnd)
                            .width(decisionPanelWidthDp(screenWidthDp, true).dp)
                            .fillMaxHeight(),
                    )
                } else if (!padDock) {
                    // Pad too narrow to hold all three columns (A-385): the panel covers the pane,
                    // keeping the chat untouched underneath and revealing it again on close. A wide
                    // pad docks the panel instead — see the sibling panel right after this Box.
                    DecisionPanel(
                        profile = profile,
                        onClose = { setDecisionsOpen(false) },
                        // Same cover-form rule as the phone branch above: the jump only means
                        // something once the chat it points at is actually on screen.
                        onJumpToMessage = { seq -> setDecisionsOpen(false); jumpToDecisionMessage(seq) },
                        modifier = Modifier.fillMaxSize(),
                    )
                }
            }
            // A-385: on a wide pad the panel is the THIRD column. Rendering it as a sibling of the
            // chat Box (inside the same Row) makes the chat give up exactly the panel's width, so
            // list + chat + panel are all on screen at once instead of the panel covering the chat.
            if (decisionsOpen && padDock) {
                androidx.compose.material3.VerticalDivider(color = HairlineColor)
                DecisionPanel(
                    profile = profile,
                    onClose = { setDecisionsOpen(false) },
                    onJumpToMessage = { seq -> jumpToDecisionMessage(seq) },
                    modifier = Modifier
                        .width(DECISION_PANEL_PAD_WIDTH_DP.dp)
                        .fillMaxHeight(),
                )
            }
        }
    }
}

/**
 * The composer text field, extracted so the draft string is read **only here** (M-1190).
 *
 * Before this, `draft` was read directly in the `ChatScreen` body (`value = draft` and
 * `enabled = draft.isNotBlank()`), so every keystroke invalidated the whole `ChatScreen` restart
 * scope. On a long, attachment-heavy chat that re-ran the `visibleMessages`/`shownOutbox`/
 * `buildTimeline` pipeline once per character (O(history) allocations per key) — the measured
 * keystroke→frame latency regression this story targets. Keeping the read inside this child means a
 * keystroke recomposes only the field (and, via the derived `sendEnabled`, at most the send button).
 */
@Composable
private fun RowScope.ComposerField(draftState: MutableState<String>, profile: String) {
    // M-1315 `input_to_box` 的两个端点：IME 把文本提交进输入框状态（onValueChange 即第一站，
    // 软键盘的物理按键时刻在 App 侧不可观测，见 UiPerf 口径注记）→ 该文本绘出的那一帧。
    // 每键一次 effect 重启 + 一次 withFrameMillis，不做 I/O（M-1310 的热路径教训）。
    androidx.compose.runtime.LaunchedEffect(draftState.value) {
        if (draftState.value.isEmpty()) return@LaunchedEffect
        androidx.compose.runtime.withFrameMillis { UiPerf.draftPainted() }
    }
    OutlinedTextField(
        value = draftState.value,
        onValueChange = {
            UiPerf.draftCommitted()
            draftState.value = it
        },
        // M-1315 `keyboard_open` 起点：点输入框 = 焦点落进 composer（终点 = ime insets >0）。
        modifier = Modifier
            .weight(1f)
            .onFocusChanged { state ->
                if (state.isFocused) UiPerf.composerFocused()
            },
        placeholder = { Text(stringResource(R.string.message_hint, profile)) },
        maxLines = 4,
    )
}

@Composable
private fun MessageBubble(
    msg: Message,
    /** The message this one answers, when it is on screen (§P1-3). */
    quoted: Message? = null,
    quoteFallbackName: String? = null,
    onReply: (Message) -> Unit = {},
    /** Soft-delete one of my own messages (§13-① C). */
    onDelete: (Message) -> Unit = {},
    /** Forward the snapshot to another conversation (§13-① B). */
    onForward: (Message) -> Unit = {},
    /** Tap an image: (all images of this message in staged order, index) — report P1-1. */
    onOpenImage: (List<String>, Int) -> Unit = { _, _ -> },
    selectMode: Boolean = false,
    selected: Boolean = false,
    onToggleSelect: () -> Unit = {},
    onStartSelect: () -> Unit = {},
    /** v0.4 UI-1.1: the chat's day divider to draw above this bubble ("昨天" / "星期三 · 10月26日"). */
    dayLabel: String? = null,
    /**
     * v0.4 UI-1.2: the clock is drawn only at the end of a run of messages from the same sender.
     * The rule lives in `ui/ChatGrouping.kt` and is unit-tested; this is just the flag.
     */
    showStamp: Boolean = true,
    /** P-2b: this is the message a decision panel just jumped to; flashes, then clears. */
    highlighted: Boolean = false,
) {
    // 读数：气泡被重复组合的次数（内容没变的那部分就是"白闪一下"）。见 BubbleRenderProbe。
    BubbleRenderProbe.tick(
        key = msg.msgId ?: if (msg.kind == "stream") "stream" else "s:${msg.seq}",
        sig = "${msg.seq}|${msg.text.length}|${msg.at}|${msg.deliveredAt != null}|${msg.agentReadAt != null}",
    )
    val fromMe = msg.direction == "app"
    val ctx = androidx.compose.ui.platform.LocalContext.current
    // Telegram-style message actions: long-press opens a menu instead of silently copying, and
    // "select text" switches the bubble into a SelectionContainer so a fragment can be copied with
    // the system handles.
    var menuOpen by remember { mutableStateOf(false) }
    var selecting by remember { mutableStateOf(false) }
    // M-439: the menu used to open at the bubble's own corner (Material3's DropdownMenu anchors to
    // its parent and had no offset), so a long-press near the top of a tall bubble put the menu far
    // below the finger. These three readings let [menuOffset] place it at the press point:
    //   * pressInWindow — where the finger went down, in window space;
    //   * bubbleInWindow — the bubble box's top-left in window space (the press is local to the box);
    //   * menuAnchor — the bounds of the layout node the DropdownMenu's popup hangs off.
    // Window space for all three, because the popup's anchor is its bounds in the window.
    var pressPoint by remember { mutableStateOf<Offset?>(null) }
    var bubbleInWindow by remember { mutableStateOf<Offset?>(null) }
    var menuAnchor by remember { mutableStateOf<androidx.compose.ui.geometry.Rect?>(null) }
    var menuSizePx by remember { mutableStateOf(androidx.compose.ui.unit.IntSize.Zero) }
    val density = LocalDensity.current
    val menuConfiguration = LocalConfiguration.current
    // The window the menu must stay inside, in px — the explicit "夹进可视区" so the offset handed to
    // the DropdownMenu is already in-bounds (Material3's provider re-clamps as a second guard).
    val menuViewport = with(density) {
        androidx.compose.ui.geometry.Size(
            menuConfiguration.screenWidthDp.dp.toPx(),
            menuConfiguration.screenHeightDp.dp.toPx(),
        )
    }
    // N6: the long-press menu is one of the three haptic spots — the tick is half of the muscle
    // memory that tells the user the press landed (no visual change until the menu animates in).
    val haptics = androidx.compose.ui.platform.LocalHapticFeedback.current
    val copyToClipboard: (String) -> Unit = { value ->
        val clipboard = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                as android.content.ClipboardManager
        clipboard.setPrimaryClip(android.content.ClipData.newPlainText("HermesLink", value))
        android.widget.Toast.makeText(
            ctx, ctx.getString(R.string.copied), android.widget.Toast.LENGTH_SHORT
        ).show()
    }
    // The container moved to ui/AppBubble (R4 step 3): the width cap, 12dp radius, fill rules and the
    // padding used to be spelled out here, and the pending bubble carried a second copy of the
    // geometry. What stays on this screen is only what this screen knows: which fill the row is in
    // (selected / mine / theirs), the gesture, and the content.
    val mediaOnly = msg.text.isBlank() &&
        (msg.attachments.isNotEmpty() || !msg.media.isNullOrBlank())
    // With a day divider above the bubble (v0.4 UI-1.1) the date under it is redundant — the divider
    // already says "昨天". So a row that carries the divider shows the clock only.
    val stamp = if (dayLabel != null) messageClock(msg.at)
    else messageTimestamp(msg.at, stringResource(R.string.yesterday))
    // Telegram marks a selectable row with a checkbox on the opposite side of the bubble, not just a
    // tint: a colour alone does not say whether a particular message is included.
    val startSlot: (@Composable () -> Unit)? = if (selectMode && !fromMe) {
        { SelectMark(selected); Spacer(Modifier.width(Ux.spaceXs)) }
    } else {
        null
    }
    val endSlot: (@Composable () -> Unit)? = if (selectMode && fromMe) {
        { Spacer(Modifier.width(Ux.spaceXs)); SelectMark(selected) }
    } else {
        null
    }
    AppBubble(
        fromMe = fromMe,
        // Whole row is the tick target while selecting: tapping the checkbox itself or the empty
        // space beside a short bubble did nothing when only the bubble was clickable, which read as
        // "this message cannot be selected".
        modifier = (if (selectMode) Modifier.clickable { onToggleSelect() } else Modifier)
            .then(
                if (highlighted) Modifier.semantics { contentDescription = "decision_target" }
                else Modifier,
            ),
        // Long-press anywhere on the bubble opens the message menu, including on our own plain-text
        // bubbles. Disabled while selecting, or the gesture would fight SelectionContainer for the
        // long-press.
        bubbleModifier = Modifier
            .debugSize("气泡#${msg.seq}")
            .onGloballyPositioned { coords ->
                // M-439: window space, so [menuOffset] is a pure difference against the popup anchor
                // (also read in window space). Guard the write: onGloballyPositioned fires on every
                // layout pass and re-writing the same Offset would restart recomposition for nothing.
                val p = coords.positionInWindow()
                if (bubbleInWindow != p) bubbleInWindow = p
            }
            .then(
                when {
                    // Selection taps are handled by the row above, so the bubble must not consume
                    // them twice.
                    selectMode -> Modifier
                    selecting -> Modifier
                    else -> Modifier
                        // M-439: record where the finger went down WITHOUT consuming the event.
                        // combinedClickable has no position, and the menu can also be opened from a
                        // long-press handled deeper in the tree (a markdown block or a link text's
                        // own detector) — this one probe on the bubble catches them all
                        // (`requireUnconsumed = false` still sees a down a child consumed).
                        .pointerInput(Unit) {
                            awaitEachGesture {
                                val down = awaitFirstDown(requireUnconsumed = false)
                                pressPoint = (bubbleInWindow ?: Offset.Zero) + down.position
                            }
                        }
                        .combinedClickable(
                            onClick = {},
                            onLongClick = {
                                haptics.performHapticFeedback(
                                    androidx.compose.ui.hapticfeedback.HapticFeedbackType.LongPress,
                                )
                                menuOpen = true
                            },
                        )
                }
            ),
        // Intrinsic width makes the bubble track its content: with plain wrapping the column took the
        // full max width available, so a one-character message still drew a wide empty box. But
        // intrinsic width is 0 for a picture (AsyncImage with fillMaxWidth reports no intrinsic size),
        // so an image-only bubble collapsed to its padding — the owner's "图片气泡超窄" (measured on
        // the phone: a 136 px strip in an 1116 px pane). Media rows therefore take the full bubble
        // width instead of an intrinsic one.
        contentModifier = (if (mediaOnly) Modifier.fillMaxWidth() else Modifier.width(IntrinsicSize.Max))
            // M-439: the DropdownMenu below is composed inside this column, so the popup's anchor is
            // this column's bounds in the window — the reference the offset is measured against.
            .onGloballyPositioned { coords ->
                val r = coords.boundsInWindow()
                if (menuAnchor != r) menuAnchor = r
            },
        // No caller-supplied colour any more: the bubble owns its fill (mine = primary-container,
        // agent = outline-variant), and `selected` only adds a wash on top. The old `else ->
        // colorScheme.surface` painted agent bubbles the same white as the pane, which the owner
        // reported as "你的气泡没颜色".
        selected = selected || highlighted,
        // The LazyColumn already pads every row 16dp (Ux.spaceMd); an extra 12dp here made the
        // bubble gutter 28dp — visibly deeper than every other screen's 16dp edge (owner: "气泡左右
        // 边距与其他页面不一致"). The container's padding is its own 12dp, no outer gutter.
        contentPadding = BubbleChatPadding,
        startSlot = startSlot,
        endSlot = endSlot,
        // Clock time inside the bubble. Without it the chat is a wall of undated text: you could not
        // tell whether an agent reply just landed or is from hours ago.
        footer = if (showStamp || fromMe) {
            {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (showStamp && stamp != null) {
                        Text(
                            stamp,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    // v0.4 UI-1.3: receipts belong to our own rows only. The glyph is the assertion
                    // surface (a11y text): ⏱ queued / ✓ delivered / ✓✓ read by the agent.
                    if (fromMe && msg.seq > 0) {
                        val receipt = Receipts.stateOf(msg.seq, msg.deliveredAt, msg.agentReadAt)
                        Text(
                            when (receipt) {
                                ReceiptState.QUEUED -> "⏱"
                                ReceiptState.DELIVERED -> "✓"
                                ReceiptState.READ -> "✓✓"
                            },
                            style = MaterialTheme.typography.labelSmall,
                            color = if (receipt == ReceiptState.READ) MaterialTheme.colorScheme.primary
                            else MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(start = Ux.space2xs),
                        )
                    }
                }
            }
        } else null,
        headerAbove = dayLabel?.let { label -> { DayDivider(label) } },
    ) {
        // Debug builds only: names the composable that drew this row plus its seq and sort key — the
        // identity a screenshot otherwise cannot carry.
        DebugRowTag("MessageBubble", msg.seq, msg.sortAtMs, msg.direction)
        // Quoted parent (§P1-3), one renderer for both cases (loaded / not loaded) and shared with
        // the pending bubble so the quote does not appear only after send.
        if (quoted != null || quoteFallbackName != null) {
            QuoteHeader(
                author = when {
                    quoted == null -> quoteFallbackName.orEmpty()
                    quoted.direction == "app" -> stringResource(R.string.you)
                    else -> msg.profile.orEmpty()
                },
                text = quoted?.text,
                accent = quoted != null,
            )
        }
        val content = @Composable {
        if (msg.deleted) {
            // §13-① C: the row stays, the content does not. The text and attachments are
            // still on the server (and in the audit trail) — this is a delete, not a
            // withdraw, so the placeholder is the honest rendering.
            Text(
                stringResource(R.string.message_deleted),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                fontStyle = androidx.compose.ui.text.font.FontStyle.Italic,
            )
        } else if (drawnAttachments(msg.attachments, msg.media).isNotEmpty()) {
            // Images and files are different things now that the gateway sends name/mime/
            // size (report §9-3): pictures stay a grid, everything else becomes a file row
            // the user can hand to another app.
            val drawn = drawnAttachments(msg.attachments, msg.media)
            val images = drawn.filter { isImageAttachment(it) }
            val files = drawn.filterNot { isImageAttachment(it) }
            // Keep the direct-path rewrite the legacy single-image branch uses: the grid
            // used to load raw `uri`, which pinned every picture to the tunnel origin.
            val urls = images.map { Link.mediaUrl(it.uri) ?: it.uri }
            if (images.size == 1) {
                // WeChat-style single-image preview: full width, aspect ratio kept up to a
                // 320dp cap, centre-cropped beyond it (tap opens the full-screen viewer).
                // The old 88dp grid crop was a distorted sliver of a tall screenshot; an
                // unbounded Fit kept the ratio but made a portrait screenshot two screens
                // tall (owner: "参考微信的效果").
                CachedPicture(
                    url = urls[0],
                    description = images[0].name,
                    modifier = Modifier
                        .debugSize("图片#${msg.seq}")
                        .fillMaxWidth()
                        .heightIn(max = 320.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .padding(bottom = if (msg.text.isBlank() && files.isEmpty()) 0.dp else Ux.spaceXs),
                    onClick = { onOpenImage(urls, 0) },
                )
            } else {
                var flat = 0
                images.chunked(3).forEach { rowItems ->
                    Row(horizontalArrangement = Arrangement.spacedBy(Ux.space2xs)) {
                        rowItems.forEach { att ->
                            val index = flat++
                            cd.hermes.hermeslink.ui.RetryableAsyncImage(
                                url = urls[index],
                                contentDescription = att.name,
                                modifier = Modifier
                                    .weight(1f)
                                    .height(88.dp)
                                    .clip(RoundedCornerShape(8.dp))
                                    .padding(bottom = Ux.space2xs),
                                contentScale = androidx.compose.ui.layout.ContentScale.Crop,
                                onClick = { onOpenImage(urls, index) },
                            )
                        }
                        repeat(3 - rowItems.size) { Spacer(Modifier.weight(1f)) }
                    }
                }
            }
            files.forEach { att -> FileAttachmentRow(att) }
            if (msg.text.isNotBlank()) Spacer(Modifier.height(Ux.space2xs))
        }
        if (!msg.deleted && msg.text.isNotBlank()) {
            val ctx = androidx.compose.ui.platform.LocalContext.current
            // Copy feedback via Toast: a snackbar would need a host and would cover the
            // input row exactly when the user is reading a long answer.
            val bodyStyle = MaterialTheme.typography.bodyMedium.copy(
                // The default font padding reserves ascent+descent for the whole font
                // rather than the glyphs actually drawn, which pushed short messages
                // visibly below the optical centre of the bubble.
                platformStyle = androidx.compose.ui.text.PlatformTextStyle(
                    includeFontPadding = false
                ),
                lineHeightStyle = androidx.compose.ui.text.style.LineHeightStyle(
                    alignment = androidx.compose.ui.text.style.LineHeightStyle.Alignment.Center,
                    trim = androidx.compose.ui.text.style.LineHeightStyle.Trim.None,
                ),
            )
            if (fromMe) {
                // Our own text renders verbatim: whatever the user typed must not be
                // reinterpreted as formatting.
                Text(msg.text, style = bodyStyle)
            } else {
                MarkdownText(
                    text = msg.text,
                    style = bodyStyle,
                    color = MaterialTheme.colorScheme.onSurface,
                    onCopy = copyToClipboard,
                    onCopyAll = { menuOpen = true },
                    // Disabled in both modes: in selection mode the bubble tap must
                    // tick the message, not copy the block that was hit.
                    interactionsEnabled = !selecting && !selectMode,
                    // M-439 ②: inline code carries no background fill in any state (see
                    // inlineAnnotatedString), so the selection highlight is visible over code
                    // spans exactly as over plain text — same口径 as macOS.
                )
            }
        }
        }
        if (selecting) {
            androidx.compose.foundation.text.selection.SelectionContainer { content() }
        } else {
            content()
        }
        // The clock stamp is the container's footer slot now (right-aligned, 4dp above).
        DropdownMenu(
            expanded = menuOpen,
            onDismissRequest = { menuOpen = false },
            // M-439: measure the menu so the offset can clamp it inside the viewport, then open at
            // the finger instead of the bubble's corner.
            modifier = Modifier.onSizeChanged { menuSizePx = it },
            offset = bubbleMenuOffset(pressPoint, menuAnchor, menuSizePx, menuViewport, density),
        ) {
            DropdownMenuItem(
                text = { Text(stringResource(R.string.reply_action)) },
                onClick = {
                    menuOpen = false
                    onReply(msg)
                },
            )
            // Forwarding needs something to forward: a deleted row has no content left,
            // and an approval card is not a message anyone can forward.
            if (!msg.deleted && msg.kind != "approval" && msg.isRenderable()) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.forward_action)) },
                    onClick = {
                        menuOpen = false
                        onForward(msg)
                    },
                )
            }
            DropdownMenuItem(
                text = { Text(stringResource(R.string.copy_text)) },
                onClick = {
                    menuOpen = false
                    copyToClipboard(msg.text)
                },
            )
            DropdownMenuItem(
                text = { Text(stringResource(R.string.select_message)) },
                onClick = {
                    menuOpen = false
                    onStartSelect()
                },
            )
            if (!fromMe) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.select_text)) },
                    onClick = {
                        menuOpen = false
                        selecting = true
                    },
                )
            }
            // Only my own rows, and only while they still show content (§13-① C).
            if (fromMe && !msg.deleted && !msg.msgId.isNullOrBlank()) {
                DropdownMenuItem(
                    text = {
                        Text(
                            stringResource(R.string.delete_message),
                            color = MaterialTheme.colorScheme.error,
                        )
                    },
                    onClick = {
                        menuOpen = false
                        onDelete(msg)
                    },
                )
            }
            if (selecting) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.selection_done)) },
                    onClick = {
                        menuOpen = false
                        selecting = false
                    },
                )
            }
        }
    }
}

/**
 * M-439: the DropdownMenu offset that puts the menu's top-left on the press point, clamped on-screen.
 *
 * Material3 positions the menu's top-left at `(anchor.left + offset.x, anchor.bottom + offset.y)`.
 * The desired top-left is the press point; [clampMenuTopLeft] pulls it back inside [viewport] (with a
 * 16dp margin), and [menuOffsetPx] converts the clamped point into the anchor-relative offset. All
 * three readings are in window px, the anchor space the popup uses. A null press or anchor (menu
 * opened before the first layout) yields [DpOffset.Zero], i.e. the old anchored position.
 */
private fun bubbleMenuOffset(
    pressInWindow: Offset?,
    anchorInWindow: androidx.compose.ui.geometry.Rect?,
    menuSize: androidx.compose.ui.unit.IntSize,
    viewport: androidx.compose.ui.geometry.Size,
    density: androidx.compose.ui.unit.Density,
): androidx.compose.ui.unit.DpOffset {
    if (pressInWindow == null || anchorInWindow == null) return androidx.compose.ui.unit.DpOffset.Zero
    return with(density) {
        val clamped = clampMenuTopLeft(
            desired = MenuPoint(pressInWindow.x, pressInWindow.y),
            menuWidth = menuSize.width.toFloat(),
            menuHeight = menuSize.height.toFloat(),
            viewportWidth = viewport.width,
            viewportHeight = viewport.height,
            margin = 16.dp.toPx(),
        )
        val delta = menuOffsetPx(clamped, MenuPoint(anchorInWindow.left, anchorInWindow.bottom))
        androidx.compose.ui.unit.DpOffset(delta.x.toDp(), delta.y.toDp())
    }
}

/**
 * "12:34" for today, "昨天" for yesterday, "10-20" beyond that. Formatted straight from the ISO
 * string the gateway sends — a date-formatting dependency would be overkill for one label.
 */
/**
 * Bubble-level timestamp: "HH:mm" today, "昨天 HH:mm" yesterday, "MM-dd HH:mm" further back.
 *
 * Deliberately a separate format from [relativeTime] (the list's "几分钟前"): inside a chat the
 * user wants the actual clock time, not a staleness estimate, because they are scrolling back
 * and reading sequence, not judging freshness.
 */
/**
 * The chat's day divider (v0.4 UI-1.1): a small centred pill, the way Telegram/微信 mark "another day".
 * Colour comes from the token layer, not a literal, so light/dark both follow the theme.
 */
@Composable
private fun DayDivider(label: String) {
    Surface(
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = Ux.radiusField,
    ) {
        Text(
            label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(horizontal = Ux.spaceSm, vertical = Ux.space2xs),
        )
    }
}

/** Clock only ("23:09") — for rows that already sit under a day divider. */
internal fun messageClock(iso: String?): String? {
    if (iso.isNullOrBlank()) return null
    return try {
        val normalized = iso.replace(" ", "T")
        val parsed = runCatching {
            java.time.OffsetDateTime.parse(normalized)
                .atZoneSameInstant(java.time.ZoneId.systemDefault())
                .toLocalDateTime()
        }.getOrElse {
            java.time.LocalDateTime.parse(normalized.substringBefore("+").substringBefore("Z"))
        }
        "%02d:%02d".format(parsed.hour, parsed.minute)
    } catch (e: Exception) {
        null
    }
}

internal fun messageTimestamp(iso: String?, yesterday: String): String? {
    if (iso.isNullOrBlank()) return null
    return try {
        val normalized = iso.replace(" ", "T")
        val parsed = runCatching {
            java.time.OffsetDateTime.parse(normalized)
                .atZoneSameInstant(java.time.ZoneId.systemDefault())
                .toLocalDateTime()
        }.getOrElse {
            java.time.LocalDateTime.parse(normalized.substringBefore("+").substringBefore("Z"))
        }
        val now = java.time.LocalDateTime.now()
        val hm = "%02d:%02d".format(parsed.hour, parsed.minute)
        when {
            parsed.toLocalDate() == now.toLocalDate() -> hm
            parsed.toLocalDate() == now.toLocalDate().minusDays(1) -> "$yesterday $hm"
            else -> "%02d-%02d %s".format(parsed.monthValue, parsed.dayOfMonth, hm)
        }
    } catch (e: Exception) {
        null
    }
}

internal fun relativeTime(iso: String?, yesterday: String): String? {
    if (iso.isNullOrBlank()) return null
    return try {
        // The gateway sends UTC with an offset ("...+00:00"). Parsing it as a bare LocalDateTime
        // showed UTC clock time in the list (01:18 for a 09:18 message), so convert to the
        // device zone explicitly.
        val normalized = iso.replace(" ", "T")
        val parsed = runCatching {
            java.time.OffsetDateTime.parse(normalized)
                .atZoneSameInstant(java.time.ZoneId.systemDefault())
                .toLocalDateTime()
        }.getOrElse {
            java.time.LocalDateTime.parse(normalized.substringBefore("+").substringBefore("Z"))
        }
        val now = java.time.LocalDateTime.now()
        when {
            parsed.toLocalDate() == now.toLocalDate() ->
                "%02d:%02d".format(parsed.hour, parsed.minute)
            parsed.toLocalDate() == now.toLocalDate().minusDays(1) -> yesterday
            else -> "%02d-%02d".format(parsed.monthValue, parsed.dayOfMonth)
        }
    } catch (e: Exception) {
        null
    }
}


/** An attachment is a picture only when it says so (mime first, URL suffix as the fallback). */
internal fun isImageAttachment(att: AttachmentRef): Boolean {
    val mime = att.mime.orEmpty()
    if (mime.startsWith("image/")) return true
    if (mime.isNotBlank()) return false
    val path = att.uri.substringBefore('?').lowercase()
    return path.endsWith(".png") || path.endsWith(".jpg") || path.endsWith(".jpeg") ||
        path.endsWith(".webp") || path.endsWith(".gif")
}

/** One non-image attachment: icon, name, size, and a tap that opens the real file. */
@Composable
private fun FileAttachmentRow(att: AttachmentRef) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var busy by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    val name = att.name ?: att.uri.substringAfterLast('/').ifBlank { "attachment" }
    val mime = att.mime ?: "application/octet-stream"

    // A-382：行一出现就把字节拉进 cacheDir/attachments（存储页"附件缓存"行量的正是它）——
    // 以前只有用户点"打开/另存为"才落盘，正常浏览收件箱从不落盘，于是存储页恒为 0。
    // M-457：同时订阅可见状态 —— 进度圈/百分比/可重试失败都来自它。下载跑在应用作用域上，
    // 离开聊天窗口（切会话/退后台）只是"不再订阅"，任务照跑，回来拿回同一份（#374）。
    // M-1195：组合期只取状态流（[AttachmentPrefetch.observe] 无副作用、不读盘、不持锁）；
    // 「起下载」这个副作用交给 LaunchedEffect，在组合之后跑 —— 滚动时行被反复重建/组合，
    // request() 放组合期会每帧抢一次全局锁、并重复请求（scroll jank 的热点）。
    val state = remember(att.uri) { AttachmentPrefetch.observe(ctx.applicationContext, att.uri) }
    LaunchedEffect(att.uri) {
        AttachmentPrefetch.prefetch(ctx.applicationContext, att.uri, name, mime, att.size ?: 0L)
    }
    val download by state.collectAsState()
    val failed = download is AttachmentStatus.Failed
    val subtitle: String = when (val d = download) {
        is AttachmentStatus.Downloading -> {
            val frac = attachmentFraction(d.received, d.total)
            if (frac != null) {
                "${(frac * 100).toInt()}% · ${formatBytes(d.received)} / ${formatBytes(d.total)}"
            } else {
                formatBytes(d.received)
            }
        }
        // M-1011（#373）：失败原因照抄分类器给的可读原因（限流/丢包/超时/离线…），拿不到才退回通用文案。
        // #1155：失败态也保留**声明尺寸** —— 四样（尺寸/原因/重试入口/重进原因）任何时候都在。
        is AttachmentStatus.Failed -> listOfNotNull(
            attachmentFailureText(d.reason, ctx.getString(R.string.file_download_failed)),
            att.size?.let { formatBytes(it) },
        ).joinToString(" · ")
        is AttachmentStatus.Ready -> listOfNotNull(att.mime, formatBytes(d.file.length())).joinToString(" · ")
        // #1155：字节还没到时**不显示任何终态样副标题**（`mime · size` 是 Ready 的样子）。副标题一旦
        // 出现，就必须是终态（尺寸/原因）—— 这才让「还没下完」和「下好了」在界面上可分辨。
        is AttachmentStatus.Pending -> ""
        else -> if (busy) {
            ctx.getString(R.string.file_opening)
        } else {
            listOfNotNull(att.mime, att.size?.let { formatBytes(it) }).joinToString(" · ")
        }
    }

    // 另存为（SAF）。为什么必须是它：附件先下到 cacheDir/attachments，那是 App 私有目录，
    // 未 root 的手机在文件管理器里根本看不到 —— 以前除图片（走 MediaStore 进相册）之外，
    // 用户拿不到任何附件。ACTION_CREATE_DOCUMENT 让用户自己选落点（下载/文档/网盘挂载），
    // API 29 以下也一样，且不需要任何存储权限。
    var pending by androidx.compose.runtime.remember {
        androidx.compose.runtime.mutableStateOf<java.io.File?>(null)
    }
    val saver = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val target: android.net.Uri? = result.data?.data
        val file = pending
        pending = null
        if (target == null || file == null) return@rememberLauncherForActivityResult
        scope.launch {
            val ok = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                runCatching {
                    ctx.contentResolver.openOutputStream(target)?.use { out ->
                        file.inputStream().use { it.copyTo(out) }
                    } ?: error("cannot open the chosen destination")
                }.isSuccess
            }
            android.widget.Toast.makeText(
                ctx,
                if (ok) ctx.getString(R.string.file_saved, name) else ctx.getString(R.string.file_save_failed),
                android.widget.Toast.LENGTH_SHORT,
            ).show()
        }
    }
    val startSave: () -> Unit = {
        if (!busy) {
            busy = true
            scope.launch {
                // 复用后台那一份（在飞就合并），不再另起一次下载；完成后缓存已命中。
                val file = AttachmentPrefetch.ensure(ctx.applicationContext, att.uri, name, mime)
                busy = false
                if (file == null) {
                    android.widget.Toast.makeText(
                        ctx, ctx.getString(R.string.file_save_failed), android.widget.Toast.LENGTH_SHORT
                    ).show()
                } else {
                    pending = file
                    val ok = runCatching {
                        saver.launch(android.content.Intent(android.content.Intent.ACTION_CREATE_DOCUMENT).apply {
                            type = mime
                            putExtra(android.content.Intent.EXTRA_TITLE, name)
                            addCategory(android.content.Intent.CATEGORY_OPENABLE)
                        })
                    }.isSuccess
                    if (!ok) {
                        pending = null
                        android.widget.Toast.makeText(
                            ctx, ctx.getString(R.string.file_save_failed), android.widget.Toast.LENGTH_SHORT
                        ).show()
                    }
                }
            }
        }
    }
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f))
            .clickable(enabled = !busy) {
                if (busy) return@clickable
                // Text files open in the in-app reader (Markdown formatted, code highlighted,
                // line numbers). Handing them to another app only works when some app claims the
                // type — on a stock phone nothing claims .md/.yaml/.kt, so the tap did nothing.
                // Everything else keeps the old path: download, then ACTION_VIEW / share sheet.
                if (textKindOf(name, mime) != null) {
                    textPreviewRequest.value = att
                    return@clickable
                }
                // 失败态：点一下先重试下载，成功后（下次点或本次等待）再交给系统打开。
                if (download is AttachmentStatus.Failed) {
                    AttachmentPrefetch.retry(ctx.applicationContext, att.uri, name, mime)
                    return@clickable
                }
                busy = true
                scope.launch {
                    val file = AttachmentPrefetch.ensure(ctx.applicationContext, att.uri, name, mime)
                    if (file == null) {
                        android.widget.Toast.makeText(
                            ctx, ctx.getString(R.string.file_download_failed), android.widget.Toast.LENGTH_SHORT
                        ).show()
                    } else {
                        openExternally(ctx, att)
                    }
                    busy = false
                }
            }
            .defaultMinSize(minHeight = 64.dp)
            .padding(horizontal = Ux.spaceSm, vertical = Ux.spaceSm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text("📄", style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.width(Ux.spaceSm))
        Column(Modifier.weight(1f)) {
            Text(
                name,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = androidx.compose.ui.text.font.FontWeight.Medium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = if (failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        // 行尾：下载中是进度圈（真实字节读数 → 百分比在旁边副标题里）；失败是可点的重试；
        // 否则是"另存为"。长按也能触发，但长按是隐藏操作 —— 一个看得见的落点，用户才知道
        // 这个附件是能拿出来的（以前除图片外都只能"打开"，打开也只是另开一个 App 看）。
        when {
            download is AttachmentStatus.Pending || download is AttachmentStatus.Downloading ->
                androidx.compose.material3.CircularProgressIndicator(
                    modifier = Modifier.size(20.dp),
                    strokeWidth = 2.dp,
                )
            failed -> Text(
                "↻",
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .clickable { AttachmentPrefetch.retry(ctx.applicationContext, att.uri, name, mime) }
                    .padding(horizontal = Ux.spaceSm, vertical = Ux.spaceXs)
                    .semantics { contentDescription = ctx.getString(R.string.file_download_failed) },
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.error,
            )
            else -> Text(
                "⤓",
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .clickable(enabled = !busy) { startSave() }
                    .padding(horizontal = Ux.spaceSm, vertical = Ux.spaceXs),
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.primary,
            )
        }
    }
}

private fun formatBytes(bytes: Long): String = when {
    bytes >= 1_048_576 -> "%.1f MB".format(bytes / 1_048_576.0)
    bytes >= 1024 -> "%.0f KB".format(bytes / 1024.0)
    else -> "$bytes B"
}

/**
 * A picture the app caches itself.
 *
 * Coil's disk cache was configured and never wrote a byte (measured: a rendered 1.8 MB picture left
 * `cache/image_cache` holding only an empty journal, and every re-open fetched it again). So the bytes
 * are fetched once into [MediaCache] and drawn from the file: a second view is a disk read, the cap is
 * ours, and Settings' "picture cache" row counts something real.
 */
@Composable
private fun CachedPicture(
    url: String,
    description: String?,
    modifier: Modifier,
    onClick: () -> Unit,
) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    // The fetch lives on an application scope, not this composition: a LazyColumn disposes rows that
    // scroll away and a cancelled coroutine leaves no trace (measured: `ensure enter`, then silence -
    // no error, no file, no cache entry, five minutes later).
    // M-1195：同上 —— 组合期只观察（不查缓存/不读盘）；查缓存 + 起下载交给 LaunchedEffect，
    // 且整段在 IO 上跑，不阻塞首帧/滚动帧。
    val state = androidx.compose.runtime.remember(url) { MediaPrefetch.observe(url) }
    androidx.compose.runtime.LaunchedEffect(url) { MediaPrefetch.prefetch(ctx.applicationContext, url) }
    val status by state.collectAsState()
    val file = (status as? MediaStatus.Ready)?.file
    val local = file
    if (local != null) {
        coil.compose.AsyncImage(
            model = local,
            contentDescription = description,
            modifier = modifier.clickable { onClick() },
            contentScale = androidx.compose.ui.layout.ContentScale.Crop,
        )
    } else {
        // 首帧即可点：占位框给一个最小高度 + 文件名 contentDescription。以前占位是一个空 Box、
        // 挂在 `heightIn(max=…)` 下，没有固有高度 → 图片到达前这条消息高度为 0、既看不见也点不到，
        // 无障碍树里根本没有它。远端靶（图经隧道取时 0.9–38s/张）上按无障碍 label 点图的门禁在
        // 窗口内看不到节点，读成「点不开」。给占位一个稳定大小，消息从第一帧起就能被读屏定位、被点。
        // A failed transfer is tappable to retry; N10: a failure also says so — an unlabelled grey
        // box read as a slow load forever.
        val failed = status is MediaStatus.Failed
        val failedLabel = androidx.compose.ui.res.stringResource(R.string.image_failed_retry)
        androidx.compose.foundation.layout.Box(
            modifier
                .heightIn(min = 160.dp)
                .clickable {
                    if (failed) MediaPrefetch.retry(ctx, url) else onClick()
                }
                .background(MaterialTheme.colorScheme.surfaceVariant)
                .then(
                    when {
                        failed -> Modifier.semantics { contentDescription = failedLabel }
                        description != null -> Modifier.semantics { contentDescription = description }
                        else -> Modifier
                    },
                ),
            contentAlignment = androidx.compose.ui.Alignment.Center,
        ) {
            if (failed) {
                androidx.compose.material3.Text(
                    failedLabel,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                )
            }
        }
    }
}

/**
 * M-1195：Telegram 的「↓ N / ↓」悬浮按钮。
 *
 * 单独成一个 composable 的唯一原因：它读 `scrolledAwayPx`（= `firstVisibleItemScrollOffset`，滚动时
 * **每帧**都变）。以前这段条件写在 ChatScreen 的 body 里，等于让整个聊天界面每滚动一帧就重组一次
 * （包含列表内容 lambda）—— 这是滚动掉帧的一类根因。现在读点收进这里，滚动只重组这只按钮。
 * `visible` 只含低频状态（initialJump / scrollMode），在父级算好传进来，不在这里读滚动偏移。
 */
@Composable
private fun androidx.compose.foundation.layout.BoxScope.JumpToTailPill(
    scrolledAwayPx: androidx.compose.runtime.State<Int>,
    newerBelow: androidx.compose.runtime.State<Int>,
    pillMinPx: Float,
    visible: Boolean,
    onJump: () -> Unit,
) {
    if (!visible) return
    val away by scrolledAwayPx
    val newer by newerBelow
    if (newer <= 0 && away < pillMinPx) return
    FloatingActionButton(
        onClick = onJump,
        modifier = Modifier.align(Alignment.BottomEnd).padding(Ux.spaceSm),
        containerColor = MaterialTheme.colorScheme.secondaryContainer,
    ) {
        if (newer > 0) {
            Text(
                stringResource(R.string.jump_new_messages, newer.coerceAtMost(99)),
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSecondaryContainer,
                modifier = Modifier.padding(horizontal = Ux.spaceXs),
            )
        } else {
            Icon(
                Icons.Filled.KeyboardArrowDown,
                contentDescription = stringResource(R.string.jump_to_newest),
                tint = MaterialTheme.colorScheme.onSecondaryContainer,
            )
        }
    }
}

/**
 * 一行在「到达判定」里的身份：key 之外把 client_msg_id / msg_id / seq 都带上，
 * 本地行与确认行 key 不同（确认行 msgId 缺失/重复时 fallback 成 `s:<seq>`）也认得出是同一条。
 */
private fun arrivalRowOf(key: String, msgId: String?, seq: Long, clientMsgId: String? = null) =
    ArrivalRow(key, buildSet {
        add("k:$key")
        msgId?.takeIf { it.isNotBlank() }?.let { add("m:$it") }
        clientMsgId?.takeIf { it.isNotBlank() }?.let { add("m:$it") }
        if (seq > 0L) add("s:$seq")
    })

private fun TimelineRow.arrivalRow(): ArrivalRow = when (this) {
    is TimelineRow.Confirmed -> arrivalRowOf(key, msg.msgId, msg.seq)
    is TimelineRow.Local -> arrivalRowOf(key, null, row.sentSeq ?: 0L, row.clientMsgId)
    is TimelineRow.Stream -> arrivalRowOf(key, msgId, 0L)
}

/**
 * 离底距离（像素）—— 「在不在尾部」的**唯一**定义，规则表见 `docs/CHAT-SCROLL.md` 不变量 6。
 *
 * 用最后一项的**底边**和视口底比，不用 `canScrollForward`：内容底部有几像素 padding 时它
 * 恒为 true，把"已经到底"读成"离开了尾部"（owner 2026-10-27）。也不用下标：单条气泡高于视口
 * 时，它同时是"最后一项"和"没看完"，下标判据会说"在尾部"（2026-11-02 的 `device_tall_bubble`）。
 */
private fun LazyListState.tailDistancePx(): Int {
    // 反序布局里 index 0 就是视觉底部，所以"离底多远"= 第 0 项被推下去多少像素。
    // 判据照 Google 官方 Jetchat 示例：`firstVisibleItemIndex == 0 && firstVisibleItemScrollOffset <= 阈值`。
    // 上一版是用最后一项的底边量（正序时代），反序下那个量恒为负 / 无意义。
    if (firstVisibleItemIndex != 0) return Int.MAX_VALUE
    return firstVisibleItemScrollOffset.coerceAtLeast(0)
}

