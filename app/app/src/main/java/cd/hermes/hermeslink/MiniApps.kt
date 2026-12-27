package cd.hermes.hermeslink

import android.annotation.SuppressLint
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.OpenInBrowser
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView

/**
 * Mini apps (PLAN.md: `*.example.com`, loaded in an in-app WebView, no address bar, node
 * self-registers). The inventory comes from the gateway's `manifest` table, which each node
 * publishes itself — the app never guesses URLs.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MiniAppsScreen(
    onOpen: (MiniApp) -> Unit,
    onBack: () -> Unit,
    /** Inside the home tabs the tab bar owns navigation, so no back arrow is drawn. */
    embedded: Boolean = false,
) {
    val ctx = LocalContext.current
    val layout = remember { MiniAppLayout.of(ctx) }
    val manifest = Link.miniApps

    // 布局是本地状态：顺序、隐藏、自己加的条目。改完必须立刻重组，不能等下一次网络刷新。
    var revision by remember { mutableIntStateOf(0) }
    var editMode by remember { mutableStateOf(false) }
    // 远程桌面入口：固定前两格，不属于网关清单（它需要按设备签的短票，见下）。
    // 两台机器各一格：m1 走 IPv6 直连或网关，m4 没有公网 IPv6，只能走 tailnet 上那条 ssh 转发。
    val scope = rememberCoroutineScope()
    val vncEntry = remember {
        MiniApp(slug = VNC_SLUG, title = "远程桌面 · m1", url = "vnc://ticket",
                node = "", icon = VNC_ICON, runtime = "web", publicUrl = "")
    }
    val vncM4Entry = remember {
        MiniApp(slug = VNC_M4_SLUG, title = "远程桌面 · m4", url = "vnc://ticket?target=m4",
                node = "", icon = VNC_ICON, runtime = "web", publicUrl = "")
    }
    var showAdd by remember { mutableStateOf(false) }
    // 后台会话面板：这里能看到"现在到底开着几个小程序"，并逐个关掉。
    var showSessions by remember { mutableStateOf(false) }
    var confirmCloseAll by remember { mutableStateOf(false) }
    // 编辑中的那一格（null = 不在编辑某个具体条目）。
    var editing by remember { mutableStateOf<MiniApp?>(null) }
    // 图标候选：选完之后等对话框确认才落盘，避免"点了取消却已经改了图标"。
    var pendingIcon by remember { mutableStateOf<String?>(null) }
    val iconPicker = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.GetContent(),
    ) { uri ->
        if (uri != null) {
            pendingIcon = runCatching { copyIconIntoApp(ctx, uri) }.getOrElse {
                Diagnostics.note("miniapp.icon", "copy failed: ${it.message}")
                null
            }
        }
    }

    LaunchedEffect(Unit) { Link.refreshMiniApps() }

    val merged = remember(manifest.toList(), revision) { layout.merge(manifest.toList()) }
    // 小程序只有一种运行时（WebView + hermeslink.js）。以前这里按 runtime 分成"网页/原生"两栏，
    // 原生那栏只有 Lynx 一个应用，却要在四个端各带一个引擎 —— 已经整个移除。
    val shown = merged

    val dialogApp = editing ?: if (showAdd) MiniApp(slug = "", title = "", url = "") else null
    if (dialogApp != null) {
        MiniAppDialog(
            app = dialogApp,
            isNew = editing == null,
            pendingIcon = pendingIcon,
            onPickIcon = { iconPicker.launch("image/*") },
            // 空串 = 明确"清除"，与 null（没动过）区分开
            onClearIcon = { pendingIcon = "" },
            onDismiss = { editing = null; showAdd = false; pendingIcon = null },
            onConfirm = { title, url ->
                if (editing == null) {
                    val created = layout.addCustom(title, url)
                    pendingIcon?.let { layout.setOverride(layout.keyOf(created), icon = it) }
                } else {
                    val key = layout.keyOf(editing!!)
                    layout.setOverride(key, title = title.ifBlank { null }, icon = pendingIcon)
                }
                editing = null; showAdd = false; pendingIcon = null
                revision++
            },
        )
    }

    if (showSessions) {
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { showSessions = false; confirmCloseAll = false },
            title = { Text("已打开的小程序") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    MiniAppSession.entries.forEach { entry ->
                        Row(
                            Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                entry.app.title,
                                modifier = Modifier.weight(1f),
                                maxLines = 1,
                                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                            )
                            TextButton(onClick = { MiniAppSession.close(entry.slug) }) { Text("关闭") }
                        }
                    }
                }
            },
            confirmButton = {
                // 全部关闭是批量销毁：要点两次（第一次只改按钮文案），不放在第一击就生效的位置。
                TextButton(onClick = {
                    if (confirmCloseAll) {
                        MiniAppSession.closeAll()
                        showSessions = false
                        confirmCloseAll = false
                    } else {
                        confirmCloseAll = true
                    }
                }) { Text(if (confirmCloseAll) "再点一次：全部关闭" else "全部关闭") }
            },
            dismissButton = {
                TextButton(onClick = { showSessions = false; confirmCloseAll = false }) { Text("完成") }
            },
        )
    }

    AppScaffold(
        embedded = embedded,
        topBar = {
            AppTopBar(
                title = stringResource(R.string.miniapps),
                embedded = embedded,
                onBack = if (embedded) null else onBack,
                actions = {
                    // 开了几个会话要能看见、能管：没有这个入口，收起来的会话就只剩屏幕上那排胶囊。
                    if (MiniAppSession.entries.isNotEmpty()) {
                        TextButton(onClick = { showSessions = true; confirmCloseAll = false }) {
                            Text("已开 ${MiniAppSession.entries.size}")
                        }
                    }
                    TextButton(onClick = { editMode = !editMode }) {
                        Text(if (editMode) stringResource(R.string.done) else stringResource(R.string.edit))
                    }
                },
            )
        },
    ) { pad ->
        Column(Modifier.fillMaxSize().padding(pad)) {
            // （上一版把网格写进了这个 if 里 —— 有清单时整页空白。）
            // 远程桌面是固定第一格：清单为空时只在上面加一行说明，网格本身永远渲染。
            if (shown.isEmpty()) {
                Text(
                    text = stringResource(R.string.miniapps_empty),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = Ux.spaceMd, vertical = Ux.spaceXl),
                )
            }
            // 清单拉取失败内联在小程序页这次刷新上，不进连接面的 reason（A-272）。
            OpFailures.state[OpFailures.MINIAPPS_MANIFEST]?.let { raw ->
                Text(
                    Failures.text(androidx.compose.ui.platform.LocalContext.current, raw)
                        ?: stringResource(R.string.err_generic),
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(horizontal = Ux.spaceMd),
                )
            }

                // Launcher layout with iOS-style management: long-press enters edit mode (wiggle +
                // delete badges), drag reorders, and the add tile appends a local entry.
                MiniAppGrid(
                    apps = listOf(vncEntry, vncM4Entry) + shown,
                    editMode = editMode,
                    onEdit = { app -> pendingIcon = app.icon.takeIf { it.startsWith("file:") }; editing = app },
                    onOpen = { app ->
                        // 远程桌面不是清单里的静态小程序：它要按设备签的短票。点开时现换，
                        // 换到就把票当 URL 交给同一个 WebView 宿主；换不到把原因说出来。
                        if (app.slug == VNC_SLUG || app.slug == VNC_M4_SLUG) {
                            // 两台机器同一条代码路径，只有 target 不同：m4 的直连候选永远为空
                            // （它没有公网 IPv6，网关也不会为它下发 direct），所以下面那段
                            // 择路对它是空操作，不需要分叉。
                            val target = if (app.slug == VNC_M4_SLUG) "m4" else "m1"
                            scope.launch {
                                val alloc = Link.vncAllocation(target)
                                // 本机有没有公网 IPv6 先算出来：没有就根本没有直连这条腿，
                                // 别再去探一个注定失败的地址（每次白等 2.5s），也把事实交给页面显示。
                                val net = probeDeviceNet()
                                Diagnostics.note(
                                    "net.device",
                                    "v6=${net.v6 ?: "-"} v4=${net.v4 ?: "-"} seen=${net.v6Seen.size}",
                                )
                                val direct = alloc?.let { a ->
                                    VncDirectRoute.remember(a)
                                    if (net.hasGlobalV6) VncDirectRoute.pick(a) else null
                                }
                                val url = when {
                                    alloc == null -> ""
                                    direct != null -> alloc.url + "&direct=" +
                                        java.net.URLEncoder.encode(direct.ws, "UTF-8")
                                    else -> alloc.url
                                }
                                Diagnostics.note(
                                    "vnc.link",
                                    if (direct != null) "direct ${direct.device} age=${direct.ageS}s"
                                    else "gateway",
                                )
                                if (url.isNotBlank()) {
                                    val resolved = app.copy(
                                        url = url +
                                            "&dev6=" + java.net.URLEncoder.encode(net.v6 ?: "", "UTF-8") +
                                            "&dev4=" + java.net.URLEncoder.encode(net.v4 ?: "", "UTF-8"),
                                    )
                                    // 按自己那一格的 slug 存：两张卡共用一个 key 的话，
                                    // 打开 m4 会把 m1 的页面顶掉（下次点 m1 拿到 m4 的票）。
                                    EphemeralMiniApps.map[app.slug] = resolved
                                    onOpen(resolved)
                                } else {
                                    android.widget.Toast.makeText(ctx, "远程桌面不可用（未拿到网关分配，详见诊断 vnc.alloc）",
                                        android.widget.Toast.LENGTH_LONG).show()
                                }
                            }
                        } else {
                            onOpen(app)
                        }
                    },
                    onToggleEdit = { editMode = true },
                    onDelete = { app ->
                        layout.hide(layout.keyOf(app))
                        revision++
                    },
                    onReorder = { from, to ->
                        layout.reorder(shown, layout.keyOf(from), layout.keyOf(to))
                        revision++
                    },
                    onAdd = { showAdd = true },
                    hiddenCount = layout.hidden().size,
                    onRestore = { layout.restoreHidden(); revision++ },
                )
        }
    }
}

/** 添加一个本地条目：名称 + 地址。顺序排在最后，不动用户已经排好的桌面。 */
@Composable
private fun MiniAppDialog(
    app: MiniApp,
    isNew: Boolean,
    pendingIcon: String?,
    onPickIcon: () -> Unit,
    onClearIcon: () -> Unit,
    onDismiss: () -> Unit,
    onConfirm: (title: String, url: String) -> Unit,
) {
    var title by remember(app.slug, isNew) { mutableStateOf(app.title) }
    var url by remember(app.slug, isNew) { mutableStateOf(if (isNew) "" else app.url) }
    val ctx = LocalContext.current
    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Text(if (isNew) stringResource(R.string.miniapps_add_title) else stringResource(R.string.miniapps_edit_title))
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Ux.spaceSm)) {
                // 图标：新增与编辑共用同一处；预览就是最终会存下来的那张。
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Ux.spaceMd)) {
                    // 预览必须走和小程序格子**同一个**渲染器：早先这里自己写了一份，
                    // 内置 assets 图标在预览里就是空白。
                    MiniAppIcon(if (pendingIcon != null) app.copy(icon = pendingIcon) else app)
                    TextButton(onClick = onPickIcon) { Text(stringResource(R.string.miniapps_icon_pick)) }
                    if (pendingIcon != null) {
                        TextButton(onClick = onClearIcon) { Text(stringResource(R.string.miniapps_icon_clear)) }
                    }
                }
                OutlinedTextField(
                    value = title,
                    onValueChange = { title = it },
                    label = { Text(stringResource(R.string.miniapps_add_name)) },
                    singleLine = true,
                )
                if (isNew) {
                    OutlinedTextField(
                        value = url,
                        onValueChange = { url = it },
                        label = { Text(stringResource(R.string.miniapps_add_url)) },
                        singleLine = true,
                    )
                } else {
                    Text(
                        text = if (app.slug == VNC_SLUG) "m1 · 远程桌面" else app.url,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        },
        confirmButton = {
            TextButton(
                enabled = if (isNew) url.isNotBlank() else true,
                onClick = { onConfirm(title, url) },
            ) {
                Text(stringResource(if (isNew) R.string.miniapps_add_confirm else R.string.miniapps_save))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

/**
 * 把用户选中的图片复制进应用私有目录，返回 `file:<绝对路径>`。
 *
 * 为什么不存 content:// URI：相册给的临时授权会过期，重启后图标就变成空白 ——
 * 复制一份小的自己的文件，是唯一稳的做法。
 */
private fun copyIconIntoApp(ctx: android.content.Context, uri: android.net.Uri): String? {
    val dir = java.io.File(ctx.filesDir, "miniapp-icons").apply { mkdirs() }
    val dst = java.io.File(dir, "icon-" + System.currentTimeMillis() + ".png")
    val input = ctx.contentResolver.openInputStream(uri) ?: return null
    input.use { src -> dst.outputStream().use { out -> src.copyTo(out) } }
    return "file:" + dst.absolutePath
}

/**
 * Full-screen WebView with a toolbar that collapses on scroll (no address bar).
 *
 * Two states the first version did not have (v0.4 UI-07): a page that fails to load showed a blank
 * white screen forever with a spinner over it — indistinguishable from a slow load and offering no
 * way out; and the toolbar's back arrow left the app even when the page had its own history, which
 * is the opposite of what a back button means inside a web view.
 */
@OptIn(ExperimentalMaterial3Api::class)
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun MiniAppScreen(app: MiniApp, onBack: () -> Unit) {
    // 全屏状态住在**会话**上，不用这一屏的 remember。
    //
    // 为什么：JS 桥每个 WebView 只装一次（`entry.bridged`），它捕获的 `onUi` 闭包属于
    // **第一次挂载**的那次组合。缩浮窗再展开会把这一屏重新组合，`remember` 出来的 state
    // 是全新对象，而页面里的「全屏 / 取消全屏」还写在那份旧对象上 —— 于是 owner 看到的是
    // "点全屏没反应"、"取消全屏标题栏不回来"。会话里的 `fullscreen` 是同一个对象，谁写都算。
    val sessionEntry = remember(app.slug) {
        MiniAppSession.enter(app)
        MiniAppSession.find(app.slug)
    }
    // 读的是 Entry 上的 `by mutableStateOf` 属性：在组合里读即订阅，会话一变这一屏就重组。
    val fullscreenNow = sessionEntry?.fullscreen ?: false
    val showBar = !fullscreenNow
    // 已经有缓存页面的会话重新挂载时不能先挂个转圈等 onPageFinished —— 那次加载不会再来，
    // 转圈会一直盖在已经渲染好的页面上。
    var loading by remember(app.slug) {
        mutableStateOf(MiniAppSession.find(app.slug)?.loadedUrl != app.url)
    }
    var failed by remember { mutableStateOf<String?>(null) }
    var attempts by remember { mutableIntStateOf(0) }
    var webView by remember { mutableStateOf<WebView?>(null) }
    // 全屏 / 横屏由页面通过桥请求：顶栏收起，方向交给 Activity；离开这个页面时复原，
    // 否则用户回到聊天列表还横着（那是小程序留下的状态，不该外溢）。
    val uiCtx = LocalContext.current
    val activity = remember(uiCtx) { uiCtx.findActivity() }
    // 浮窗：PiP 里只留画面（顶栏在角落里纯属浪费像素），回到全屏再出现。
    val inPip by Pip.active
    // 进入页面就登记会话：浮窗要显示的就是这一个 app（它在导航路由里，不在会话里）。
    androidx.compose.runtime.LaunchedEffect(app.slug) {
        // 会话满了就不登记（不偷偷丢掉别的会话）：说清楚原因，把页面退回去。
        if (!MiniAppSession.enter(app)) {
            android.widget.Toast.makeText(
                uiCtx,
                "最多同时打开 ${MiniAppSession.MAX_ENTRIES} 个小程序，先关掉一个再开",
                android.widget.Toast.LENGTH_LONG,
            ).show()
            onBack()
        }
    }
    // 页面是真的离开了（返回键 / 回首页），而不是缩成浮窗走的 —— 那就把这个会话收掉。
    // 不收的话它会变成手柄列表里的"幽灵会话"：看不见，却在下次开浮窗时冒出来，
    // 点开是一张只剩旧会话的页面。分辨依据是形态：缩浮窗时 mode 已经是 Float 了。
    androidx.compose.runtime.DisposableEffect(app.slug) {
        onDispose {
            if (MiniAppSession.mode == MiniAppSession.Mode.Full &&
                MiniAppSession.activeSlug == app.slug
            ) {
                MiniAppSession.close(app.slug)
            }
        }
    }
    fun onUiRequest(fullscreen: Boolean?, orientation: String?) {
        if (fullscreen != null) {
            // 只写会话：这一屏（以及浮窗还原后的那一屏）都从会话状态派生，
            // 桥即使拿着上一次挂载的闭包，写进去的也是同一个对象。
            MiniAppSession.find(app.slug)?.fullscreen = fullscreen
        }
        orientation?.let { o ->
            activity?.requestedOrientation = when (o) {
                "landscape" -> android.content.pm.ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
                "portrait" -> android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
                else -> android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
            }
        }
    }
    androidx.compose.runtime.DisposableEffect(Unit) {
        onDispose {
            activity?.window?.let { window ->
                androidx.core.view.WindowCompat.getInsetsController(window, window.decorView)
                    .show(androidx.core.view.WindowInsetsCompat.Type.systemBars())
            }
            activity?.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
    }
    // 系统栏跟着会话的全屏状态走，两个方向都管：进全屏收起来，退出全屏放回来。
    // 只写"收起"那一半的话，取消全屏后状态栏不回来，页面自己的控制条就被状态栏压住
    // （owner 2026-11-02 报的第 ② 条）。浮窗还原重挂这一屏时同样走这里。
    androidx.compose.runtime.LaunchedEffect(app.slug, fullscreenNow) {
        val window = activity?.window ?: return@LaunchedEffect
        val controller = androidx.core.view.WindowCompat.getInsetsController(window, window.decorView)
        if (fullscreenNow) {
            controller.systemBarsBehavior =
                androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            controller.hide(androidx.core.view.WindowInsetsCompat.Type.systemBars())
        } else {
            controller.show(androidx.core.view.WindowInsetsCompat.Type.systemBars())
        }
    }
    val failedLabel = stringResource(R.string.miniapp_failed)
    val retryLabel = stringResource(R.string.miniapp_retry)
    val context = LocalContext.current

    // A back press inside the mini app walks its own history first; only then does it leave.
    BackHandler(enabled = webView?.canGoBack() == true) { webView?.goBack() }

    AppScaffold(
        // Pushed above the tabs: this scaffold owns the insets.
        embedded = false,
        topBar = {
            if (showBar && !inPip) {
                AppTopBar(
                    title = app.title,
                    embedded = false,
                    onBack = {
                        val wv = webView
                        if (wv != null && wv.canGoBack()) wv.goBack() else onBack()
                    },
                    actions = {
                        // 浮窗：远程桌面这类要保持会话的页面，缩成 PiP 后可以去聊天里回消息，
                        // 会话不断（同一 Activity，只换窗口尺寸）。
                        // 应用内浮窗：把会话缩到角落、退回聊天，App 仍在前台（不是系统画中画）。
                        TextButton(onClick = {
                            MiniAppSession.enter(app)
                            MiniAppSession.shrinkToFloat()
                            onBack()
                        }) { Text("浮窗") }
                        // 有些页面在 WebView 里就是不听话（老内核、想用浏览器扩展、要下载文件）。
                        // 给它一个出口，比让用户长按选中链接再猜要直接。
                        IconButton(onClick = {
                            // 不用 webView.url：那是 App 的直连地址（自签证书、带 :50191），
                            // 浏览器打开只会得到证书警告。统一走原域名。
                            val target = app.browserUrl
                            runCatching {
                                context.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(target)))
                            }.onFailure { Diagnostics.note("miniapp.browser", it.message.orEmpty()) }
                        }) {
                            Icon(
                                Icons.Filled.OpenInBrowser,
                                contentDescription = stringResource(R.string.miniapps_open_in_browser),
                            )
                        }
                    },
                )
            }
        },
    ) { pad ->
        Box(Modifier.fillMaxSize().padding(pad)) {
            if (failed == null) androidx.compose.runtime.key(attempts) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { ctx ->
                    // WebView 由会话持有（一个会话一个实例）：切到浮窗时它只是换容器，不能被重建 ——
                    // 重建就等于 VNC 会话重来一次（还要重输密码）。
                    // 必须先摘掉旧父容器：浮窗那一层可能还挂着同一个实例，
                    // 直接 addView 会抛 "already has a parent" 把 App 崩掉（0.7.16 实测）。
                    val entry = MiniAppSession.ensure(app)
                    val web = MiniAppSession.view(ctx, app)
                    (web.parent as? android.view.ViewGroup)?.removeView(web)
                    web.settings.javaScriptEnabled = true
                    web.settings.domStorageEnabled = true
                    web.settings.loadWithOverviewMode = true
                    web.settings.useWideViewPort = true
                    // No third-party cookies, no file access: this is a viewer.
                    web.settings.allowFileAccess = false
                    web.settings.allowContentAccess = false
                    // 小程序 Bridge：页面只看到 window.hermeslink，能力由宿主代理。
                    // 桥和 document-start SDK 只装一次（每次挂载都装 = 两份 hermeslink 互相覆盖）；
                    // WebViewClient 每次挂载都重建，让它指向当前这一次组合的 loading / failed 状态。
                    if (!entry.bridged) {
                        web.addJavascriptInterface(
                            HLBridge(
                                ctx, app.slug, app.node, onClose = onBack,
                                onUi = { fullscreen, orientation -> onUiRequest(fullscreen, orientation) },
                                onFloat = {
                                    // 页面（全屏抽屉）来的请求：先把 app 登记到会话，再缩成浮窗。
                                    MiniAppSession.enter(app)
                                    MiniAppSession.shrinkToFloat()
                                    onBack()
                                },
                                web = web,
                            ),
                            "HermesLinkNative",
                        )
                        // SDK 必须在页面自己的脚本之前执行。onPageStarted 里 evaluateJavascript 会被
                        // 随后提交的新文档冲掉（实测页面里 window.hermeslink 是 undefined），
                        // 所以走 document-start 脚本；老内核不支持时再退回 onPageStarted。
                        val sdk = injectedSource(ctx, app)
                        if (sdk.isNotEmpty() && WebViewFeatureShim.supportsDocumentStart()) {
                            androidx.webkit.WebViewCompat.addDocumentStartJavaScript(web, sdk, setOf("*"))
                            entry.documentStart = true
                        }
                        entry.bridged = true
                    }
                    web.webViewClient = object : WebViewClient() {
                        override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                            super.onPageStarted(view, url, favicon)
                            if (!entry.documentStart) {
                                val sdk = injectedSource(ctx, app)
                                if (sdk.isNotEmpty()) view?.evaluateJavascript(sdk, null)
                            }
                        }

                        override fun onPageFinished(view: WebView?, url: String?) {
                            loading = false
                        }

                        override fun onReceivedSslError(
                            view: WebView?,
                            handler: android.webkit.SslErrorHandler?,
                            error: android.net.http.SslError?,
                        ) {
                            // 小应用走的是直连域名空间（*.d.example.com），证书是自签通配符：
                            // 浏览器不认，但 App 只认这一张 —— 指纹对上才放行，等同于 pin。
                            if (MiniAppPins.matches(error?.certificate, directPinOf(context))) {
                                Diagnostics.note("miniapp.ssl", "pinned cert accepted: ${error?.url}")
                                handler?.proceed()
                            } else {
                                Diagnostics.note("miniapp.ssl", "refused: ${error?.url}")
                                handler?.cancel()
                                loading = false
                                failed = "证书指纹不匹配，已拒绝加载"
                            }
                        }

                        override fun onReceivedError(
                            view: WebView?,
                            request: android.webkit.WebResourceRequest?,
                            error: android.webkit.WebResourceError?,
                        ) {
                            // Only the main document counts: a missing favicon must not replace
                            // a page that rendered fine.
                            if (request?.isForMainFrame != true) return
                            loading = false
                            view?.stopLoading()
                            failed = error?.description?.toString().orEmpty()
                            Diagnostics.note("miniapp.error", "${app.slug}: $failed")
                        }

                        override fun onReceivedHttpError(
                            view: WebView?,
                            request: android.webkit.WebResourceRequest?,
                            errorResponse: android.webkit.WebResourceResponse?,
                        ) {
                            // 远程桌面（A-381）：短票 5 分钟有效，过期后网关对 /vnc/ 返 401/403。
                            // 以前这类页面只显示一片空白（HTTP 错误不触发 onReceivedError），用户
                            // 分不清"登录过期"还是"网络坏了"。这里把登录过期说成人话。
                            if (request?.isForMainFrame != true) return
                            val code = errorResponse?.statusCode ?: return
                            if (app.slug != VNC_SLUG && app.slug != VNC_M4_SLUG) return
                            if (code != 401 && code != 403) return
                            loading = false
                            view?.stopLoading()
                            failed = vncDisconnectCopy(VncDisconnectReason.AUTH_EXPIRED)
                            Diagnostics.note("miniapp.auth", "${app.slug}: http $code → login expired")
                        }

                        override fun shouldOverrideUrlLoading(
                            view: WebView?,
                            request: android.webkit.WebResourceRequest?,
                        ): Boolean {
                            val target = request?.url ?: return false
                            // Same family stays in the viewer; anything else is somebody
                            // else's page and belongs in the browser, not behind a toolbar
                            // with no address bar.
                            val host = target.host.orEmpty()
                            if (host.endsWith("example.com") || host == app.url.hostOrEmpty()) {
                                return false
                            }
                            runCatching {
                                context.startActivity(
                                    android.content.Intent(android.content.Intent.ACTION_VIEW, target)
                                )
                            }
                            return true
                        }
                    }
                    webView = web
                    if (MiniAppSession.needsLoad(entry, app.url)) {
                        web.loadUrl(app.url)
                        MiniAppSession.markLoaded(entry, app.url)
                    }
                    web
                },
                // 不销毁：实例归 MiniAppSession，浮窗/全屏切换靠它保命（销毁由 close() 负责）。
                onRelease = { },
            )
            }
            if (loading && failed == null) {
                androidx.compose.material3.CircularProgressIndicator(
                    Modifier.align(Alignment.Center)
                )
            }
            if (failed != null) {
                Column(
                    modifier = Modifier.fillMaxSize().padding(Ux.spaceLg),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(
                        text = failedLabel,
                        style = MaterialTheme.typography.bodyLarge,
                        textAlign = TextAlign.Center,
                    )
                    if (failed!!.isNotBlank()) {
                        Text(
                            text = failed!!,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.padding(top = Ux.spaceXs),
                        )
                    }
                    Button(
                        onClick = {
                            failed = null
                            loading = true
                            attempts++
                            // 重试必须真的重新加载：之前这里只重挂容器，页面根本没再去取。
                            MiniAppSession.find(app.slug)?.let { entry ->
                                entry.web?.loadUrl(app.url)
                                MiniAppSession.markLoaded(entry, app.url)
                            }
                        },
                        modifier = Modifier.padding(top = Ux.spaceMd),
                    ) { Text(retryLabel) }
                }
            }
        }
    }
}

private fun String.hostOrEmpty(): String = runCatching { android.net.Uri.parse(this).host.orEmpty() }.getOrDefault("")

/**
 * App 正在用的直连 pin（OkHttp 用的同一个值）：网关换了证书，`refreshEndpoints` 会更新它，
 * WebView 这边跟着同一个来源走，不另存一份。
 */
private fun directPinOf(ctx: android.content.Context): String {
    val stored = try {
        SecureStore(ctx).directPin
    } catch (e: Exception) {
        // 读不出来就说出来：静默回落到默认 pin 会让"证书为什么对不上"变成一个猜谜。
        Diagnostics.note("miniapp.pin", "secure store read failed: ${e.message}")
        ""
    }
    return stored.ifBlank { PinnedTls.DEFAULT_PIN }
}

/**
 * One launcher tile: icon, name, host, publishing node.
 *
 * The icon is whatever the node published (`raw.icon`: a URL or a glyph). Nothing here invents a
 * favicon request per tile — a page that is not the app's own domain may not serve one, and a row
 * of broken images is worse than a row of letter tiles.
 */
@Composable
private fun MiniAppTile(app: MiniApp, onClick: () -> Unit) {
    val host = remember(app.url) {
        runCatching { android.net.Uri.parse(app.url).host.orEmpty() }.getOrDefault("")
    }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(androidx.compose.foundation.shape.RoundedCornerShape(14.dp))
            .clickable(onClick = onClick)
            .padding(vertical = Ux.space2xs),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        MiniAppIcon(app)
        Text(
            text = app.title,
            style = MaterialTheme.typography.titleSmall,
            maxLines = 1,
            overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = Ux.spaceXs),
        )
        Text(
            // 远程桌面的 URL 是占位（vnc://ticket），host 拆出来是 "ticket" —— 那对用户没有意义。
            text = miniAppSubtitle(app),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
            textAlign = TextAlign.Center,
        )
        if (app.node.isNotBlank()) {
            Text(
                text = app.node,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
                maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                textAlign = TextAlign.Center,
            )
        }
    }
}

/** Icon URL → picture; glyph → glyph; otherwise a letter tile with a stable colour per slug. */
@Composable
internal fun MiniAppIcon(app: MiniApp) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val size = 56.dp
    val shape = androidx.compose.foundation.shape.RoundedCornerShape(16.dp)
    val icon = app.icon.trim()
    when {
        // 打包内置的图标直接从 assets 解码：Coil 的 file:///android_asset 在这套依赖里不生效
        // （实测两版都空白），BitmapFactory 不会有映射问题。
        icon == VNC_ICON -> {
            val bmp = remember {
                runCatching {
                    ctx.assets.open("miniapp/icons/vnc.png").use { android.graphics.BitmapFactory.decodeStream(it) }
                }.getOrNull()
            }
            if (bmp != null) {
                androidx.compose.foundation.Image(
                    bitmap = bmp.asImageBitmap(),
                    contentDescription = app.title,
                    contentScale = androidx.compose.ui.layout.ContentScale.Crop,
                    modifier = Modifier.size(size).clip(shape),
                )
            }
        }
        icon.startsWith("http") || icon.startsWith("file:") -> coil.compose.AsyncImage(
            model = icon,
            contentDescription = app.title,
            contentScale = androidx.compose.ui.layout.ContentScale.Crop,
            modifier = Modifier.size(size).clip(shape),
        )
        icon.isNotEmpty() -> Box(
            modifier = Modifier.size(size).clip(shape)
                .background(MaterialTheme.colorScheme.surfaceVariant),
            contentAlignment = Alignment.Center,
        ) { Text(icon, style = MaterialTheme.typography.headlineSmall) }
        else -> {
            // Deterministic colour: the same app keeps the same tile across restarts and devices.
            val palette = listOf(
                0xFF4C6FFF, 0xFF12A594, 0xFFE5484D, 0xFF9A5CD0, 0xFFD6A01A, 0xFF2E9E5B,
            )
            val colour = palette[Math.floorMod(app.slug.hashCode(), palette.size)]
            Box(
                modifier = Modifier.size(size).clip(shape)
                    .background(Color(colour)),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = app.title.take(1).uppercase(),
                    style = MaterialTheme.typography.headlineSmall,
                    color = Color.White,
                )
            }
        }
    }
}

/**
 * 小应用直连域名的证书指纹（SHA-256 of the DER leaf）。
 *
 * 只有这一张证书被接受：WebView 的 SslError 回调里比对，对不上就拒绝。浏览器那边走的是
 * Cloudflare 的公信证书，和这里没有任何关系。
 */
object MiniAppPins {
    /** 小程序命名空间（*.d.example.com）那张自签叶子。 */
    private const val WILDCARD_PIN = "50685lbXz7frApvfaiDf7XVwezeXSC5Qb6mSy504D2o="

    /**
     * 接受"小程序命名空间那张"**和** App 当前正在用的直连 pin。
     *
     * 为什么不能只钉死一张：小程序页面并不总在 *.d.example.com 上 —— 远程桌面的短票地址是网关
     * 按**客户端的 origin** 签的（`/api/v1/vnc/url`），App 走直连时 origin 就是直连端点，那条链路
     * 上的叶子是 `CN=hermeslink-gw`，和小程序命名空间完全是两张证书。
     *
     * 只钉一张的后果是实测出来的：点开远程桌面后网关 access log 里一条 `/vnc/` 都没有 —— TLS 在
     * 发出 HTTP 之前就被 WebView 拒了，用户看到"证书指纹不匹配，已拒绝加载"。
     * 直连 pin 与 OkHttp 用同一个来源（`SecureStore.directPin`，网关轮换时会更新），不另立一套。
     */
    internal fun accepts(fingerprint: String, gatewayPin: String = ""): Boolean =
        fingerprint == WILDCARD_PIN ||
            (gatewayPin.isNotBlank() && fingerprint == gatewayPin.trim()) ||
            // 远程桌面直连入口那张叶子：指纹由网关在 /api/v1/vnc/url 里下发，
            // 受信来源，和"连上了谁就信谁"是两回事。
            fingerprint in VncDirectRoute.acceptedPins()

    fun matches(cert: android.net.http.SslCertificate?, gatewayPin: String = ""): Boolean {
        if (cert == null) return false
        // Not runCatching().getOrNull(): a failure here means the platform refused to hand back
        // the DER bytes, and a silent false would look like "wrong pin" instead.
        val state = try {
            android.net.http.SslCertificate.saveState(cert)
        } catch (e: Exception) {
            Diagnostics.note("miniapp.ssl", "saveState failed: ${e.message}")
            null
        } ?: return false
        val der = state.getByteArray("x509-certificate") ?: return false
        val digest = java.security.MessageDigest.getInstance("SHA-256").digest(der)
        val encoded = android.util.Base64.encodeToString(digest, android.util.Base64.NO_WRAP)
        return accepts(encoded, gatewayPin)
    }
}

/** 远程桌面（VNC）在小应用列表里的固定 slug —— 不是网关清单条目，见 MiniAppsScreen。 */
internal const val VNC_SLUG = "vnc"

/**
 * 第二台机器（m4）的固定 slug。
 *
 * 为什么要独立一格而不是在详情页里切换：两台机器的可达性完全不同（m1 有 IPv6 直连这条路，
 * m4 只能走 VPS 上那条 tailnet ssh 转发），放进同一页会让"这条路通不通"变成一个隐式状态。
 */
private const val VNC_M4_SLUG = "vnc-m4"

/**
 * 小应用格子下面那行小字：**唯一一份实现**。
 *
 * 曾经有两份（`MiniApps.kt` 的详情页与 `MiniAppGrid.kt` 的网格），改一份另一份照旧 ——
 * 远程桌面那两格的副标题在两处各写一遍时，网格里仍然印着 `vnc://ticket` 的 host（"ticket"），
 * 而详情页显示的是"m1 · 远程桌面"。两份渲染就是两个真相。
 */
@Composable
internal fun miniAppSubtitle(app: MiniApp): String = when (app.slug) {
    VNC_SLUG -> "m1 · 远程桌面"
    VNC_M4_SLUG -> "m4 · 远程桌面"
    else -> runCatching { android.net.Uri.parse(app.url).host.orEmpty() }
        .getOrDefault("").ifBlank { app.url }
}

/** 远程桌面的图标随包里带（不依赖网络，也不占用网关一条静态路由）。 */
private const val VNC_ICON = "file:///android_asset/miniapp/icons/vnc.png"

/**
 * document-start 注入的脚本：小程序 SDK，外加**远程桌面那两格**的断开归因钩子。
 *
 * 为什么把钩子拼进同一段：钩子要在页面自己的脚本之前装好（否则 WebSocket 已经建了），
 * 而 SDK 已经占了 document-start 这一跳；拼在一起就只注入一次、也复用了老内核的
 * `onPageStarted` 回落。钩子必须在 SDK **之后**执行（它要用 `window.hermeslink`），所以拼在尾部。
 */
private fun injectedSource(ctx: android.content.Context, app: MiniApp): String {
    val sdk = HLBridge.sdkSource(ctx)
    if (app.slug != VNC_SLUG && app.slug != VNC_M4_SLUG) return sdk
    return sdk + "\n" + VNC_DISCONNECT_INJECTION
}

/** 从 Compose 的 Context 找到宿主 Activity（全屏/方向只能由它落地）。 */
private fun android.content.Context.findActivity(): android.app.Activity? {
    var c: android.content.Context? = this
    while (c is android.content.ContextWrapper) {
        if (c is android.app.Activity) return c
        c = c.baseContext
    }
    return null
}
