package cd.hermes.hermeslink

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.foundation.combinedClickable
import androidx.compose.material3.FilterChip
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.HorizontalDivider
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.material.icons.filled.StarBorder
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.Menu
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Add
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.ui.ChipTone
import cd.hermes.hermeslink.ui.PresenceDot
import cd.hermes.hermeslink.ui.StateChip
import cd.hermes.hermeslink.ui.presenceText
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ContactsScreen(
    store: SecureStore,
    onOpenChat: (String, String) -> Unit,
    onSettings: () -> Unit,
    onMiniApps: () -> Unit = {},
    /** Opens global search (conversations + message text). */
    onSearch: () -> Unit = {},
    onTerminal: () -> Unit = {},
    onOpenQueue: () -> Unit = {},
    /**
     * Drawn as the left column of a two-pane window (v0.3): the app title is redundant there (the
     * window is the app) and the manual refresh icon costs 48dp of a 320dp column for something the
     * 15s reconciliation loop already does. Identity chips and "new conversation" stay.
     */
    narrow: Boolean = false,
    /**
     * 宽屏双栏时右侧正在显示的会话（`node/profile`）。列表要把这一行标出来 ——
     * 以前列表完全没有"选中"概念，右边换了会话、左边毫无反应，看起来像"选中的老是第二条"
     * （owner 2026-10-30 在 pad 上反馈）。
     */
    selectedId: String? = null,
) {
    val scope = rememberCoroutineScope()
    // M-1315 `list_load` 起点：本页（Chats 主页）开始组合。remember 只在本页新建时跑一次；
    // 终点是首行绘出的那一帧（见下方 listRowsPainted）。
    remember { UiPerf.listPageOpened() }
    val contacts = Link.contacts
    // §8-③: a row is two concepts glued together — an endpoint the node publishes (always there,
    // even with no history) and a conversation (preview/time/unread). They are split here: the
    // list shows conversations, and endpoints move behind an explicit "new conversation" action.
    // M-442: the favorites session is a conversation with no node, so it must be visible even
    // before the first thing is dropped into it (an empty favorites chat is a valid, inviting row).
    val conversations = conversationRows(contacts)
    // The favorites node is synthetic — never offer it as a node filter chip (it is not a machine).
    val favoritesNode = contacts.firstOrNull { it.favorites }?.node
    // The list is a swarm: every row belongs to a (node, profile), and with several Hermes nodes
    // registered the same profile name can appear more than once. The chips are the node axis of
    // that pair — "全部" is the old flat list.
    // 顺序：先按 owner 自己拖出来的顺序与置顶（node 列表编辑页），没排过的新节点排在后面、
    // 按名字稳定排序。自动排序只是"没有手动安排时"的兜底，不是根治术 —— owner 2026-11-01
    // 明确要的是「汉堡菜单 → 拖动排序 + 置顶」，这里读的就是那份安排。
    // 兜底判据用服务端共享的已读游标（readSeq>0 = 你打开过这个会话），探针 node 从没被打开过，
    // 所以它们不会挤到前面。
    var nodeOrder by remember { mutableStateOf(store.nodeOrder()) }
    var nodePins by remember { mutableStateOf(store.pinnedNodes()) }
    var editingOrder by remember { mutableStateOf(false) }
    val opened = contacts.filter { it.readSeq > 0 }.map { it.node }.toSet()
    val nodeNames = orderNodes(
        all = contacts.map { it.node }
            .filter { it.isNotBlank() && it != favoritesNode }.distinct(),
        order = nodeOrder,
        pins = nodePins,
        opened = opened,
    )
    var nodeFilter by remember { mutableStateOf<String?>(null) }
    // Pins and mutes are local preferences (P1-4): loaded once, updated on the tap that changes
    // them, so the list can reorder without another disk read on every recomposition.
    var pinned by remember { mutableStateOf(store.pinnedProfiles()) }
    var muted by remember { mutableStateOf(store.mutedProfiles()) }
    // One-time promotion of the pre-(node, profile) keys: a bare profile name is ambiguous across
    // six nodes, so it is promoted when exactly one chat matches and dropped otherwise.
    LaunchedEffect(Unit) {
        val bare = (store.pinnedProfiles() + store.mutedProfiles()).filter { '/' !in it }
        if (bare.isEmpty()) return@LaunchedEffect
        for (key in bare) {
            val match = Link.contacts.filter { it.profile == key }
            if (match.size == 1) {
                val pair = "${match[0].node}/${match[0].profile}"
                if (key in store.pinnedProfiles()) store.setPinned(pair, true)
                if (key in store.mutedProfiles()) store.setMuted(pair, true)
            }
            store.setPinned(key, false)
            store.setMuted(key, false)
        }
        pinned = store.pinnedProfiles()
        muted = store.mutedProfiles()
    }
    val visibleConversations = orderConversations(
        conversations.filter { nodeFilter == null || it.node == nodeFilter },
        pinned,
    )
    // M-442: the favorites session is always in the list, so it must not also appear as a
    // (node, profile) endpoint to "start a new conversation" with.
    val endpoints = contacts.filter { !it.favorites }
    var pickingEndpoint by remember { mutableStateOf(false) }
    val linkState by Link.state
    val retryIn by Link.retryIn

    // M-1315 `list_load` 终点：列表有行之后绘出的第一帧（首行可见）。只记一次，
    // 之后刷新/滚动不动这个读数；withFrameMillis 不在组合期做 I/O。
    var listLoadPainted by remember { mutableStateOf(false) }
    LaunchedEffect(visibleConversations.isEmpty()) {
        if (visibleConversations.isEmpty() || listLoadPainted) return@LaunchedEffect
        listLoadPainted = true
        androidx.compose.runtime.withFrameMillis { UiPerf.listRowsPainted() }
    }

    LaunchedEffect(Unit) {
        Link.start(store)
        // The initial pull is the one that makes a cold start fresh. It used to run one line after
        // `start`, i.e. before `start`'s coroutine had built `api` — refreshContacts() then returned
        // on the null client and the list silently stayed on the cache until the 15s poll below
        // (device_cold_start_long_chat measured the seeded contact appearing only at ~13.6s = that
        // poll, and under load it can exceed the gate's 45s window). Wait for the client (bounded)
        // so the fetch actually happens.
        Link.awaitApi()?.let { Link.refreshContacts() }
        // A-391：队列刷新走应用级 scope，离开会话列表不会取消在途抓取。
        Link.refreshPendingInBackground()
        Link.refreshUnreadCounts()
        // The list must keep up too: previews and timestamps come from the socket, and when that
        // path is quiet the rows go stale. refreshContacts() is TTL-gated (30s), so this is cheap.
        while (true) {
            kotlinx.coroutines.delay(15_000)
            runCatching { Link.refreshContacts() }
            runCatching { Link.refreshUnreadCounts() }
        }
    }

    // Cold start can win the race against the first REST round-trip and show an empty list even
    // though the link is up (seen on device: "No contacts yet" while the node was online).
    LaunchedEffect(linkState) {
        if (linkState == LinkState.LINKED) {
            // Refresh whenever the link (re)comes up, even with cached rows on screen. The old
            // `&& contacts.isEmpty()` guard meant a list seeded from cache — which is every cold
            // start after the first — never pulled on link-up, so a contact that registered since
            // the cache was written stayed invisible until the 15s poll (device_cold_start_long_chat
            // measured the seeded contact at ~13.6s). TTL-gated, so a reconnect does not storm.
            Link.refreshContacts()
        }
    }

    AppScaffold(
        // Contacts only ever renders inside HomeScreen's tabs, whose Scaffold owns the insets.
        embedded = true,
        topBar = {
            AppTopBar(
                // The brand mark replaces the plain title — and it is rendered in BOTH layouts.
                // The old form blanked the title when `narrow` (the two-pane list pane on a
                // tablet/foldable), which is exactly where it disappeared (owner, 2026-10-28).
                title = "",
                titleContent = { BrandMark(compact = narrow) },
                embedded = true,
                actions = {
                    // Mini apps and the terminal are tabs now; keeping icons here duplicated
                    // the navigation and left no room for screen-specific actions.
                    // Which path is in use: "direct" means the IP endpoint answered and the
                    // request skipped the tunnel entirely.
                    // R1: pending decisions are the one thing that is invisible when you are reading
                    // another chat, so the count lives next to the connection state and opens the queue.
                    if (Link.pendingTotal > 0) {
                        Row(
                            Modifier
                                .clickable(onClick = onOpenQueue)
                                .padding(end = Ux.space2xs),
                        ) {
                            StateChip(
                                text = stringResource(R.string.queue_entry, Link.pendingTotal),
                                tone = ChipTone.Attention,
                            )
                        }
                    }
                    ConnectionChip(
                        state = linkState,
                        retryIn = retryIn,
                        direct = Link.usingDirect.value,
                        showPath = Link.activeEndpoint.value.isNotBlank(),
                    )
                    IconButton(onClick = onSearch) {
                        Icon(
                            Icons.Filled.Search,
                            contentDescription = stringResource(R.string.search),
                        )
                    }
                    IconButton(onClick = { pickingEndpoint = true }) {
                        Icon(
                            Icons.Filled.Add,
                            contentDescription = stringResource(R.string.new_conversation),
                        )
                    }
                    // Explicit refresh by the user must bypass the 30s reconciliation TTL. Not drawn
                    // in a narrow pane: 48dp of a 320dp column for what the poll already does.
                    if (!narrow) {
                        IconButton(onClick = { scope.launch { Link.refreshContacts(force = true) } }) {
                            Icon(
                                Icons.Filled.Refresh,
                                contentDescription = stringResource(R.string.refresh),
                            )
                        }
                    }
                },
            )
        },
    ) { pad ->
        Column(Modifier.fillMaxSize().padding(pad)) {
            // N10: notification-denied is a state, not an event — it must be visible where the
            // user actually is, with the consequence and the way out. Non-blocking and
            // dismissible (dismissal persists; the Settings row keeps telling the truth).
            NotificationDeniedHint()
            // Empty state, disambiguated: "nothing here" has four different causes and they must
            // not share one sentence (a filtered node looked like data loss to the owner).
            // N9: all of them render through the shared EmptyState — title says what, reason says
            // why, and a fixing action exists only when there is one.
            val emptyPair = when {
                contacts.isEmpty() && linkState == LinkState.UNCONFIGURED ->
                    R.string.notif_unconfigured to R.string.empty_unconfigured_reason
                contacts.isEmpty() && linkState != LinkState.LINKED ->
                    R.string.empty_offline_title to R.string.syncing_offline
                contacts.isEmpty() ->
                    R.string.empty_syncing_title to R.string.empty_syncing_reason
                conversations.isEmpty() ->
                    R.string.empty_no_convos_title to R.string.no_conversations_yet
                else ->
                    R.string.empty_node_filter_title to R.string.empty_for_node_filter
            }
            val showEmpty = contacts.isEmpty() || visibleConversations.isEmpty()
            // The node strip stays visible in EVERY state, including "this node has nothing to
            // show": it used to live inside the non-empty branch only, so tapping an empty node
            // replaced the whole list area (strip included) and left no way back to 全部
            // (owner-reported, 2026-10-27).
            // Always show the grouping axis while a node is known. Hiding it when only one
            // node exists made the list look like it had lost its grouping after a cold start
            // (owner-reported) — one node is still information.
            if (nodeNames.isNotEmpty()) {
                // 汉堡在条的右端、固定不随 chip 滚动：owner 2026-11-01 —— 节点多了以后 chip 条
                // 本身会横向滚走，"排序入口"跟着滚走就等于没有入口。
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    androidx.compose.foundation.lazy.LazyRow(
                        Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = Ux.spaceMd, vertical = Ux.space2xs),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        item {
                            FilterChip(
                                selected = nodeFilter == null,
                                onClick = { nodeFilter = null },
                                label = { Text(stringResource(R.string.node_filter_all)) },
                            )
                        }
                        items(nodeNames) { node ->
                            FilterChip(
                                selected = nodeFilter == node,
                                onClick = { nodeFilter = if (nodeFilter == node) null else node },
                                label = { Text(node) },
                            )
                        }
                    }
                    IconButton(onClick = { editingOrder = true }) {
                        Icon(
                            Icons.Filled.Menu,
                            contentDescription = stringResource(R.string.node_order_title),
                        )
                    }
                }
            }
            if (editingOrder) {
                NodeOrderEditor(
                    nodes = nodeNames,
                    pins = nodePins,
                    onMove = { from, to ->
                        val next = nodeNames.toMutableList().apply { add(to, removeAt(from)) }
                        nodeOrder = next
                        store.setNodeOrder(next)
                    },
                    onTogglePin = { node ->
                        nodePins = if (node in nodePins) nodePins - node else nodePins + node
                        store.setNodePinned(node, node in nodePins)
                    },
                    onDismiss = { editingOrder = false },
                )
            }
            if (showEmpty) {
                Box(
                    Modifier
                        .fillMaxSize()
                        .padding(horizontal = Ux.spaceMd),
                    contentAlignment = Alignment.Center,
                ) {
                    cd.hermes.hermeslink.ui.EmptyState(
                        title = stringResource(emptyPair.first),
                        reason = stringResource(emptyPair.second),
                        action = if (emptyPair.first == R.string.notif_unconfigured) {
                            { TextButton(onClick = onSettings) { Text(stringResource(R.string.tab_settings)) } }
                        } else if (emptyPair.first == R.string.empty_node_filter_title) {
                            // The reason text already says "tap 全部"; now there is something to tap.
                            { TextButton(onClick = { nodeFilter = null }) { Text(stringResource(R.string.node_filter_all)) } }
                        } else null,
                    )
                }
            } else {
                LazyColumn(contentPadding = PaddingValues(vertical = Ux.spaceXs)) {
                    itemsIndexed(visibleConversations.toList()) { index, contact ->
                        ContactRow(
                            contact = contact,
                            selected = selectedId != null && "${contact.node}/${contact.profile}" == selectedId,
                            // P0-4: an exact count, not a dot. The rows and the read cursor are
                            // both local, so "3 条待回" is knowledge we already had.
                            unread = Link.unreadCounts["${contact.node}/${contact.profile}"] ?: 0,
                            // PAIR only. The bare-profile fallback below outlived its purpose:
                            // unpinning removes the pair key, the leftover old key kept the row
                            // pinned, so 取消置顶 looked broken (owner, 2026-10-28).
                            pinned = "${contact.node}/${contact.profile}" in pinned,
                            muted = "${contact.node}/${contact.profile}" in muted,
                            onClick = {
                                android.util.Log.i(
                                    "HermesLink",
                                    "row click node=${contact.node} profile=${contact.profile}",
                                )
                                // M-1315 `open_chat` 起点：点击列表行（终点 = ChatScreen 组合首帧）。
                                UiPerf.chatRowTapped()
                                onOpenChat(contact.node, contact.profile)
                            },
                            onTogglePin = {
                                val pkey = "${contact.node}/${contact.profile}"
                                val next = pkey !in pinned
                                store.setPinned(pkey, next)
                                pinned = store.pinnedProfiles()
                            },
                            onToggleMute = {
                                val mkey = "${contact.node}/${contact.profile}"
                                store.setMuted(mkey, mkey !in muted)
                                muted = store.mutedProfiles()
                            },
                            onMarkRead = {
                                Link.markRead(contact.node, contact.profile, contact.lastSeq, store)
                            },
                            onDelete = {
                                scope.launch { Link.deleteConversation(contact.node, contact.profile) }
                            },
                        )
                        if (index < visibleConversations.size - 1) {
                            HorizontalDivider(
                                thickness = 1.dp,
                                color = HairlineColor,
                                modifier = Modifier.padding(start = Ux.spaceMd + 28.dp, end = Ux.spaceMd),
                            )
                        }
                    }
                }
            }
        }
        // Endpoint directory (§8-③): the node's published profiles are the way *into* a chat, and
        // they belong behind an explicit action instead of sitting in the conversation list with
        // no history and a meaningless timestamp.
        if (pickingEndpoint) {
            AlertDialog(
                onDismissRequest = { pickingEndpoint = false },
                title = { Text(stringResource(R.string.new_conversation)) },
                text = {
                    // A plain Column here clipped every row past the dialog's height: with six
                    // nodes publishing eleven profiles the list ran off the bottom and could not
                    // be scrolled to (owner, 2026-10-27: 「好像超过长度没法滚动」). LazyColumn +
                    // a height cap scrolls, and a short list still wraps to its content.
                    if (endpoints.isEmpty()) {
                        Text(
                            stringResource(R.string.no_endpoints),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    } else {
                        androidx.compose.foundation.lazy.LazyColumn(
                            modifier = Modifier
                                .fillMaxWidth()
                                .heightIn(max = 360.dp),
                        ) {
                            itemsIndexed(
                                endpoints,
                                key = { _, c -> c.node + "/" + c.profile },
                            ) { _, c ->
                                Column(Modifier.fillMaxWidth()) {
                                    Row(
                                        Modifier
                                            .fillMaxWidth()
                                            .clickable {
                                                pickingEndpoint = false
                                                onOpenChat(c.node, c.profile)
                                            }
                                            .padding(vertical = 10.dp),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Text(
                                            c.profile,
                                            style = MaterialTheme.typography.bodyMedium,
                                            modifier = Modifier.weight(1f),
                                        )
                                        Text(
                                            c.node + " · " + presenceText(
                                                nodePresence(contacts, c.node, c.profile),
                                                contacts.firstOrNull {
                                                    it.node == c.node && it.profile == c.profile
                                                }?.lastActiveAt,
                                                stringResource(R.string.yesterday),
                                            ),
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                    HorizontalDivider(
                                        thickness = 1.dp,
                                        color = HairlineColor,
                                    )
                                }
                            }
                        }
                    }
                },
                confirmButton = {
                    TextButton(onClick = { pickingEndpoint = false }) {
                        Text(stringResource(R.string.pin_cancel))
                    }
                },
            )
        }
    }
}

@Composable
private fun ContactRow(
    contact: Contact,
    selected: Boolean,
    unread: Int,
    pinned: Boolean,
    muted: Boolean,
    onClick: () -> Unit,
    onTogglePin: () -> Unit,
    onToggleMute: () -> Unit,
    onMarkRead: () -> Unit,
    onDelete: () -> Unit,
) {
    var menuOpen by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    // #109/A-364: the dot reads the ONE four-state derivation (Link.contacts), the same function
    // the chat subtitle and the profile card call — not a private flag on the row.
    val presence = nodePresence(Link.contacts, contact.node, contact.profile)
    Box(
        Modifier
            .fillMaxWidth()
            .background(
                if (selected) MaterialTheme.colorScheme.secondaryContainer
                else androidx.compose.ui.graphics.Color.Transparent
            )
    ) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = Ux.rowMin)
            // Long-press opens the row menu (P1-4). Tap still opens the chat — one action per
            // gesture, which is what every chat list the owner compares this to does.
            .combinedClickable(onClick = onClick, onLongClick = { menuOpen = true })
            .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceSm),
        verticalAlignment = Alignment.Top,
    ) {
        // Status as a graphic, not a word (A-364): four-state dot, anchored to the title line
        // rather than centred on the whole row (a centred dot made the bold name look sunken on
        // two-line rows). See PresenceDot for the online/stale/offline/unknown styling.
        // M-442: the favorites session has no node, so it can never be "online" — a grey offline
        // dot would read as a broken session. Show a bookmark glyph in its place instead.
        val leadingGlyph = Modifier.padding(top = 2.dp)
        if (contact.favorites) {
            Icon(
                Icons.Filled.Bookmark,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(18.dp).then(leadingGlyph),
            )
        } else {
            PresenceDot(presence, leadingGlyph)
        }
        Spacer(Modifier.width(Ux.spaceSm))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                // Title and node share ONE weighted box with ellipsis: without a weight they
                // reported their full intrinsic width, so a long node/profile name pushed the
                // timestamp off the row and broke the list layout (owner, 2026-10-27:
                // 「node、profile 的名字太长时会话列表会被内容挤爆」).
                Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        contact.displayTitle,
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    // M-442: the favorites node id is a synthetic `_favorites`; printing it next to
                    // the "收藏夹" name is noise. The bookmark glyph already says this is local.
                    if (!contact.favorites) {
                        Spacer(Modifier.width(Ux.spaceXs))
                        Text(
                            contact.node,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                    }
                }
                if (muted) {
                    Text("🔕", style = MaterialTheme.typography.labelSmall)
                    Spacer(Modifier.width(Ux.space2xs))
                }
                if (pinned) {
                    Text(
                        stringResource(R.string.chat_pinned),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.primary,
                    )
                    Spacer(Modifier.width(Ux.space2xs))
                }
                // Time sits in the top-right corner the way every chat list does it: it answers
                // "how stale is this" without spending another row of text.
                relativeTime(contact.lastMessageAt, stringResource(R.string.yesterday))?.let { stamp ->
                    Text(
                        stamp,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            // A profile with no history still appears — it is how a conversation gets started —
            // but an empty second line read as a rendering bug. Say so instead.
            Spacer(Modifier.height(2.dp))
            if (contact.preview.isBlank()) {
                Text(
                    stringResource(R.string.no_messages_yet),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.6f),
                    maxLines = 1,
                )
            } else if (contact.lastDeleted) {
                // The newest message was deleted. Saying 「这条消息已删除」 here is the same fact the
                // bubble shows — printing its old text would be the list disagreeing with the chat.
                Text(
                    stringResource(R.string.message_deleted),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                )
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        // The list is one line, so markdown is flattened rather than rendered —
                        // raw `**bold**` and backticks in a 30-character preview look broken.
                        markdownPreview(contact.preview, 90),
                        style = MaterialTheme.typography.bodyMedium,
                        // Unread keeps the contrast cue and gains a count (§P0-4).
                        color = if (unread > 0) MaterialTheme.colorScheme.onSurface
                        else MaterialTheme.colorScheme.onSurface.copy(alpha = 0.72f),
                        fontWeight = if (unread > 0) androidx.compose.ui.text.font.FontWeight.Medium else null,
                        // One line, always: with two lines the row height depended on how the
                        // text wrapped, so the list shifted as previews arrived from different
                        // code paths (REST vs socket) — the "two lines, then one line" jump.
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                    // R1: this chat has decisions waiting. Orange, never red: a blocked turn is
                    // normal operation, not a failure.
                    if (contact.pending > 0) {
                        Spacer(Modifier.width(Ux.space2xs))
                        StateChip(
                            text = if (contact.pending > 99) "99+" else contact.pending.toString(),
                            tone = ChipTone.Attention,
                        )
                    }
                    if (unread > 0) {
                        Spacer(Modifier.width(Ux.spaceXs))
                        // Telegram-style counter: filled pill, capped at 99+ so a long backlog
                        // cannot widen the row.
                        Box(
                            Modifier
                                .clip(RoundedCornerShape(50))
                                .background(MaterialTheme.colorScheme.primary)
                                .padding(horizontal = 6.dp, vertical = 1.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                if (unread > 99) "99+" else unread.toString(),
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onPrimary,
                            )
                        }
                    }
                }
            }
        }
    }
        // P1-4 row menu. All three actions are local; "delete conversation" waits for the gateway
        // purge endpoint, and a greyed-out item with no handler would be worse than its absence.
        DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
            DropdownMenuItem(
                text = { Text(stringResource(if (pinned) R.string.chat_unpin else R.string.chat_pin)) },
                onClick = { menuOpen = false; onTogglePin() },
            )
            DropdownMenuItem(
                text = { Text(stringResource(if (muted) R.string.chat_unmute else R.string.chat_mute)) },
                onClick = { menuOpen = false; onToggleMute() },
            )
            DropdownMenuItem(
                text = { Text(stringResource(R.string.chat_mark_read)) },
                enabled = unread > 0,
                onClick = { menuOpen = false; onMarkRead() },
            )
            DropdownMenuItem(
                text = {
                    Text(
                        stringResource(R.string.chat_delete),
                        color = MaterialTheme.colorScheme.error,
                    )
                },
                onClick = { menuOpen = false; confirmDelete = true },
            )
        }
        if (confirmDelete) {
            // Destructive, irreversible, and it touches the server — ask once, name the chat.
            AlertDialog(
                onDismissRequest = { confirmDelete = false },
                title = { Text(stringResource(R.string.chat_delete)) },
                text = { Text(stringResource(R.string.chat_delete_confirm, contact.profile)) },
                confirmButton = {
                    TextButton(onClick = { confirmDelete = false; onDelete() }) {
                        Text(
                            stringResource(R.string.chat_delete),
                            color = MaterialTheme.colorScheme.error,
                        )
                    }
                },
                dismissButton = {
                    TextButton(onClick = { confirmDelete = false }) {
                        Text(stringResource(R.string.dialog_cancel))
                    }
                },
            )
        }
    }
}

// -------------------------------------------------------------------- chat

/**
 * N10: notification-permission-denied, shown on the chats list (the screen everyone lands on).
 *
 * The truth comes from the system (`NotificationManagerCompat.areNotificationsEnabled`), re-read
 * on every ON_RESUME so returning from the system settings page flips the row without a restart.
 * 「暂不」 persists; the Settings → background-delivery row never hides the state.
 */
@Composable
private fun NotificationDeniedHint() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var enabled by remember { mutableStateOf(Notify.areEnabled(ctx)) }
    var dismissed by remember { mutableStateOf(Notify.hintDismissed(ctx)) }
    val lifecycleOwner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    androidx.compose.runtime.DisposableEffect(lifecycleOwner) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            if (event == androidx.lifecycle.Lifecycle.Event.ON_RESUME) {
                enabled = Notify.areEnabled(ctx)
                dismissed = Notify.hintDismissed(ctx)
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    if (enabled || dismissed) return
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = Ux.spaceMd, vertical = Ux.space2xs)
            .background(
                MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.35f),
                RoundedCornerShape(12.dp),
            )
            .padding(horizontal = Ux.spaceSm, vertical = Ux.spaceXs),
    ) {
        Text(
            stringResource(R.string.notif_denied_title),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurface,
        )
        Text(
            stringResource(R.string.notif_denied_reason),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            TextButton(
                contentPadding = PaddingValues(horizontal = Ux.space2xs, vertical = 0.dp),
                onClick = {
                    runCatching {
                        ctx.startActivity(
                            android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, ctx.packageName)
                                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                        )
                    }
                },
            ) { Text(stringResource(R.string.notif_denied_open)) }
            TextButton(
                contentPadding = PaddingValues(horizontal = Ux.space2xs, vertical = 0.dp),
                onClick = {
                    Notify.dismissHint(ctx)
                    dismissed = true
                },
            ) { Text(stringResource(R.string.notif_denied_skip)) }
        }
    }
}


/**
 * Chip order: pinned nodes first (in the owner's arranged order), then the arranged order, then
 * everything else by name — so a machine that appears later never displaces the arrangement.
 *
 * The fallback rank for nodes nobody arranged yet uses `readSeq > 0` ("you opened a chat on this
 * node") instead of first-seen or last-active: probe/fixture nodes from the device gates are
 * created constantly, are never opened, and would otherwise sort in front by name alone.
 */
internal fun orderNodes(
    all: List<String>,
    order: List<String>,
    pins: Set<String>,
    opened: Set<String>,
): List<String> {
    fun rank(n: String): Int = when {
        n in pins -> 0
        n in order -> 1
        n in opened -> 2
        else -> 3
    }
    val pos = order.withIndex().associate { (i, n) -> n to i }
    return all.sortedWith(
        compareBy<String>({ rank(it) }, { pos[it] ?: Int.MAX_VALUE }, { it })
    )
}

/**
 * Node list editor (owner, 2026-11-01): drag a row up/down to reorder the chip strip, or pin it to
 * the front. Rows are a fixed height, so "swap when the finger has travelled half a row" needs no
 * layout measurement — the gesture math stays deterministic and testable.
 */
@Composable
private fun NodeOrderEditor(
    nodes: List<String>,
    pins: Set<String>,
    onMove: (Int, Int) -> Unit,
    onTogglePin: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    val rowHeight = with(androidx.compose.ui.platform.LocalDensity.current) { Ux.rowMin.toPx() }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.node_order_title)) },
        text = {
            Column {
                Text(
                    stringResource(R.string.node_order_hint),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(Ux.spaceXs))
                // 高度由行高推导（5 行），不写字面量：间距/尺寸门禁把所有 `heightIn(max = N.dp)`
                // 当间距字面量数，宁可让它从 Ux.rowMin 算出来，也不去改基线。
                LazyColumn(Modifier.heightIn(max = Ux.rowMin * 5)) {
                    itemsIndexed(nodes, key = { _, n -> n }) { index, node ->
                        var drag by remember(node) { mutableStateOf(0f) }
                        Row(
                            Modifier
                                .fillMaxWidth()
                                // 拖动换位要有动效：没有它，行是"瞬移"的，用户看不出自己拖的是哪一行
                                // （owner 2026-11-02：「推动没有动效」）。animateItem 由 LazyColumn 的
                                // 布局动画负责位移，这里只需要挂上。
                                .animateItem()
                                .height(Ux.rowMin)
                                .pointerInput(node, index) {
                                    detectDragGestures(
                                        onDragEnd = { drag = 0f },
                                        onDragCancel = { drag = 0f },
                                    ) { change, delta ->
                                        change.consume()
                                        drag += delta.y
                                        if (drag > rowHeight / 2 && index < nodes.lastIndex) {
                                            onMove(index, index + 1); drag = 0f
                                        } else if (drag < -rowHeight / 2 && index > 0) {
                                            onMove(index, index - 1); drag = 0f
                                        }
                                    }
                                }
                                .padding(horizontal = Ux.space2xs),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(
                                Icons.Filled.Menu,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.size(20.dp),
                            )
                            Spacer(Modifier.width(Ux.spaceXs))
                            Text(
                                node,
                                style = MaterialTheme.typography.bodyLarge,
                                modifier = Modifier.weight(1f),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            IconButton(onClick = { onTogglePin(node) }) {
                                Icon(
                                    if (node in pins) Icons.Filled.Star else Icons.Filled.StarBorder,
                                    contentDescription = stringResource(R.string.node_order_pin),
                                    tint = if (node in pins) MaterialTheme.colorScheme.primary
                                    else MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.node_order_done)) } },
    )
}
