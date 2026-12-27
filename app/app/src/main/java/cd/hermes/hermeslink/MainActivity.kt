package cd.hermes.hermeslink

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatDelegate
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.height
import androidx.compose.ui.Alignment
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.ui.unit.IntOffset
import kotlin.math.roundToInt
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.statusBars
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.core.os.LocaleListCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import cd.hermes.hermeslink.ui.Ux
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController

/** Re-lock after the app has been in the background this long (a PIN that only guards a cold
 *  start is not much of a lock — the app is usually resumed, not restarted). */
private const val RELOCK_AFTER_MS = 60_000L

/** Gate-only language override: the extra a device gate passes to force the UI into a known
 *  language so its English text assertions stop colliding with a Chinese device (and vice versa).
 *  Applied by [applyGateLocale]; it never touches the user's own language preference. */
internal const val GATE_LOCALE_EXTRA = "hl_locale"

/**
 * Pure resolution of the gate locale extra: the language tag to hand to
 * `LocaleListCompat.forLanguageTags`, or null when the extra is absent/blank and the app should
 * keep its own language.
 *
 * Deliberately free of Android framework types so the mapping is unit-testable on the JVM without
 * Robolectric — `forLanguageTags` itself is an Android-only call that stays in [applyGateLocale].
 */
internal fun gateLocaleTag(extra: String?): String? =
    extra?.trim()?.takeIf { it.isNotBlank() }

class MainActivity : AppCompatActivity() {

    /** A notification tap asks for one chat; the request survives until the UI can take it. */
    private val openChat = mutableStateOf<Pair<String, String>?>(null)

    override fun onResume() {
        super.onResume()
        // The notification suppressor asks this to decide whether a message needs to interrupt at
        // all: while the App is visible the list updates live (see Link.appVisible).
        Link.appVisible = true
    }

    override fun onPause() {
        Link.appVisible = false
        super.onPause()
    }

    /**
     * 画中画（"浮窗"）：远程桌面缩到角落继续跑，用户可以去聊天里回消息。
     *
     * 为什么用系统 PiP 而不是自己在 App 内画一个悬浮层：小程序页属于导航栈，切到聊天就会销毁它，
     * WebView 跟着没了、VNC 会话必断；PiP 是同一个 Activity 换个窗口尺寸，会话不动，
     * 而且能浮在任何应用之上。代价是 PiP 里只能看画面、不能拖动面板。
     */
    override fun onPictureInPictureModeChanged(
        isInPictureInPictureMode: Boolean,
        newConfig: android.content.res.Configuration,
    ) {
        super.onPictureInPictureModeChanged(isInPictureInPictureMode, newConfig)
        Pip.active.value = isInPictureInPictureMode
    }

    /** 进 PiP：比例按远程桌面常见宽度给 16:9，画面由 WebView 自适应。 */
    fun enterPip() {
        if (android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.O) return
        val params = android.app.PictureInPictureParams.Builder()
            .setAspectRatio(android.util.Rational(16, 9))
            .build()
        runCatching { enterPictureInPictureMode(params) }
            .onFailure { Diagnostics.note("pip.enter_failed", it.message ?: it::class.java.simpleName) }
    }

    /**
     * 只对**未配对**的安装生效的 intent 配对（见 onCreate 调用点）。
     *
     * 守卫是「没有设备凭据」：一旦这台机器配过对，这个入口就永远不再起作用，所以它不能被用来
     * 劫持一台正在使用的客户端。配对码仍由网关签发、10 分钟、一次性，走的是与设置页相同的
     * `Link.pairWithCode`。
     */
    private fun provisionFromIntent(intent: android.content.Intent?, store: SecureStore) {
        val code = intent?.getStringExtra("hl_pair")?.trim()?.uppercase().orEmpty()
        val server = intent?.getStringExtra("hl_server")?.trim().orEmpty()
        if (code.length != 6 || server.isBlank()) return
        // 允许两种情况：还没配对，或者**要改指到另一个网关**（server 不同）。
        // 只为「已配对且指向同一个网关」时拒绝 —— 那才是劫持在用的客户端。
        // 实测 2026-11-04：`pm clear` 之后系统备份会把旧的 device 凭据恢复回来，
        // 于是「未配对」守卫永远不成立，ZTE 一直拿着已撤销的生产凭据打 401。
        // `--ez hl_force true` 显式越过守卫：投放脚本对一个「已指向同一网关、但凭据已失效」
        // 的安装做重配时用它（实测 2026-11-04：ZTE 的 device 凭据被系统备份恢复回来，
        // 守卫判定"已配对同网关"直接跳过，gateway 侧连 redeem 都没收到）。
        val force = intent?.getBooleanExtra("hl_force", false) == true
        val sameGateway = store.server.trimEnd('/') == server.trimEnd('/')
        if (!force && sameGateway && (store.deviceId.isNotBlank() || store.deviceSecret.isNotBlank())) {
            Diagnostics.note("provision.ignored", "already paired to this gateway")
            return
        }
        lifecycleScope.launch {
            Link.pairWithCode(server, code).fold(
                onSuccess = { paired ->
                    // 用 intent 里给的地址，不依赖 redeem 响应回显的 server：回显为空时
                    // store.server 会被写成空串，随后 Link 退回缓存的旧端点（实测 2026-11-04：
                    // redeem 200、staging 却始终没有 app hello）。回显**非空**也不行——它会
                    // 把投放特意给的直连腿换成慢/证书不受 pin 的隧道（见 serverAfterPairing）。
                    store.server = serverAfterPairing(server, paired.server)
                    if (paired.token.isNotBlank()) store.token = paired.token
                    if (paired.deviceId.isNotBlank() && paired.deviceSecret.isNotBlank()) {
                        store.deviceId = paired.deviceId
                        store.deviceSecret = paired.deviceSecret
                    } else {
                        store.clearDevice()
                    }
                    // 旧的直连端点必须一起清掉：换网关之后它仍会被端点策略优先选中，
                    // 于是新配的凭据拿去打旧网关、一直是 401（实测 2026-11-04：redeem 200
                    // 之后 App 仍在 dial https://203.0.113.10:50191）。
                    store.directServer = ""
                    store.directServers = emptyList()
                    // lastEndpoint 是冷启动时**直接拨号**的地址（不等探测），换网关后它仍指着旧网关，
                    // 于是新凭据一直在打老地方。清空它，下一次启动才会重新探测/走 server。
                    store.lastEndpoint = ""
                    Diagnostics.note("provision.paired", paired.server)
                    Link.connectAfterPairing(store)
                },
                onFailure = { e ->
                    Diagnostics.note("provision.failed", e.message ?: e::class.java.simpleName)
                },
            )
        }
    }

    /**
     * Apply a gate-only language override (`am start … --es hl_locale en`). Returns true when the
     * activity was recreated and the caller should stop its own setup; the recreated instance runs
     * without the extra (it is consumed here), so this cannot loop on the recreate.
     */
    private fun applyGateLocale(intent: Intent?): Boolean {
        val tag = gateLocaleTag(intent?.getStringExtra(GATE_LOCALE_EXTRA)) ?: return false
        // One-shot: consume the extra so the recreate does not re-apply it.
        intent?.removeExtra(GATE_LOCALE_EXTRA)
        // Idempotent: already in the target locale → nothing to do (also the loop guard).
        val current = AppCompatDelegate.getApplicationLocales().toLanguageTags()
        if (current.equals(tag, ignoreCase = true)) return false
        AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(tag))
        recreate()
        return true
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (applyGateLocale(intent)) return
        // 自检钩子：`adb shell am start -n cd.hermes.hermeslink/.MainActivity -e notify_sample 1`
        // 发一条样例通知，用来在不打扰任何真实会话的前提下检查图标/权限。
        if (intent?.getStringExtra("notify_sample") != null) {
            Notify.postSample(this)
        }
        // Window geometry for the diagnostics dump (see WindowProbe).
        WindowProbe.attach(this)
        // Edge-to-edge so the system bars take the app's own colours instead of a black strip
        // above a light screen. Scaffold consumes the insets per screen.
        enableEdgeToEdge()
        val store = SecureStore(applicationContext)
        // 历史安装包只留最新一个：files/updates 不属于 cache 也不在可清桶里，
        // 不清就会一直堆（owner 手机上实测 256.9 MB）。
        kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
            runCatching { AppUpdate.pruneOld(applicationContext) }
                .onFailure { Diagnostics.note("update.prune", it.message ?: "prune failed") }
        }
        // 启动时就把升级包在后台下好：等用户点「安装」时 22MB 已经躺在本地了。
        // 跑在 AppUpdate 自己的 scope 上，所以进设置页、退出去、切 tab 都不影响它。
        kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
            // 冷启动时 `api` 还没建好（它在 Link.start 里），直接 apiOrThrow() 会稳定记一条
            // `update.check_failed: link not configured` —— 那是时序不是故障，先等它就绪。
            // 等不到（未配对 / 连不上）就安静跳过：连接本身的问题由 Link 自己的状态报。
            val client = Link.awaitApi() ?: return@launch
            // 失败要留痕：静默的 getOrNull() 会让"为什么没预下载"无从查起（审计 S3 也会红）。
            val v = runCatching { client.latestAppVersion() }
                .onFailure { Diagnostics.note("update.check_failed", it.message ?: it::class.java.simpleName) }
                .getOrNull() ?: return@launch
            if (v.versionCode > BuildConfig.VERSION_CODE) {
                AppUpdate.ensure(applicationContext, v, preferDirectUrl(v.url, store.directServer))
            }
        }
        // DEBUG ONLY: seed the gateway config from Intent extras so an emulator run (or CI)
        // does not have to fight on-screen keyboard injection, which drops characters on long
        // tokens. Release builds ignore these extras entirely.
        if (BuildConfig.DEBUG) {
            intent?.getStringExtra("hl_server")?.takeIf { it.isNotBlank() }?.let { store.server = it }
            intent?.getStringExtra("hl_token")?.takeIf { it.isNotBlank() }?.let { store.token = it }
            // The socket authenticates with the device id + secret pair (the shared token is being
            // retired), so a seeded emulator needs these two, not just `hl_token`. Without them it
            // sends a combined credential on /app and the gateway answers 401 (measured 2026-10-28).
            intent?.getStringExtra("hl_device_id")?.takeIf { it.isNotBlank() }?.let { store.deviceId = it }
            intent?.getStringExtra("hl_device_secret")?.takeIf { it.isNotBlank() }?.let { store.deviceSecret = it }
            intent?.getStringExtra("hl_direct")?.let { store.directServer = it }
            // Extras also seed the SSH screen so a freshly flashed device can be driven from
            // adb (documented in README as a debug path, not a supported install method).
            intent?.getStringExtra("hl_ssh_key")?.takeIf { it.isNotBlank() }?.let { store.sshPrivateKey = it }
            // Base64 form exists because a PEM has newlines and adb extras do not survive them.
            intent?.getStringExtra("hl_ssh_key_b64")?.takeIf { it.isNotBlank() }?.let {
                runCatching {
                    store.sshPrivateKey = String(
                        android.util.Base64.decode(it, android.util.Base64.DEFAULT)
                    )
                }
            }
            intent?.getStringExtra("hl_ssh_user")?.takeIf { it.isNotBlank() }?.let { store.sshUser = it }
            intent?.getStringExtra("hl_ssh_target")?.takeIf { it.isNotBlank() }?.let { store.sshTarget = it }
        }
        // 静音时段门禁钩子：门禁只需一条 intent 就能把开关和窗口摆到位，不必再用 UI 导航
        // （每轮 2–3 分钟、页面重排就点偏）或改设备时钟。必须在 ChatLinkService.start 之前：
        // 服务一起来就会收消息并判静音，之后再写就晚了一条。
        applyQuietGateHook(intent, store)
        // 无人值守投放：`--es hl_server <url> --es hl_pair <6 位码>` 一条 intent 完成配对。
        // 只在**尚未配对**的安装上生效：已配对的机器直接忽略，本机任何应用都无法把一台在用的手机
        // 指到别的网关；配对码本身也只能由目标网关签发、10 分钟、一次性。
        // 为什么值得开这个口子：真机上配对要点「外部来源 → 允许安装」和「配对」两处按钮，
        // UI 自动化每轮 2–3 分钟且会因页面重排点偏（实测 2026-11-04 五轮未成功），
        // 而投放/CI 需要的是一条可复跑的确定性命令。
        provisionFromIntent(intent, store)
        AppearanceState.load(applicationContext)
        // Initialise the Room-backed outbox once for the whole process. The composer polls
        // HermesDatabase from here onward, and the OutboxManager watcher is already ticking
        // before any chat screen asks for it. Off the main thread — Room's cold open is
        // ~50ms and we do not want that on the launch path.
        lifecycleScope.launch { Link.initOutbox(applicationContext) }
        // P0-1: adopt the Link singleton from a foreground service so the socket (and with it
        // the ability to notify) survives the Activity being backgrounded or destroyed. The
        // service never opens a second socket — see ChatLinkService.
        Notify.ensureChannels(applicationContext)
        if (store.isConfigured) ChatLinkService.start(this)
        requestNotificationsOnce()
        handleOpenIntent(intent)
        setContent {
            val dark = AppearanceState.resolveDark(androidx.compose.foundation.isSystemInDarkTheme())
            // Edge-to-edge was called before the theme was known, so the bar icon contrast is
            // re-applied whenever the resolved mode changes (forcing Light on a dark phone
            // otherwise leaves white icons on a white bar).
            LaunchedEffect(dark) {
                enableEdgeToEdge(
                    statusBarStyle = if (dark) {
                        androidx.activity.SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
                    } else {
                        androidx.activity.SystemBarStyle.light(
                            android.graphics.Color.TRANSPARENT,
                            android.graphics.Color.TRANSPARENT,
                        )
                    },
                    navigationBarStyle = if (dark) {
                        androidx.activity.SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
                    } else {
                        androidx.activity.SystemBarStyle.light(
                            android.graphics.Color.TRANSPARENT,
                            android.graphics.Color.TRANSPARENT,
                        )
                    },
                )
            }
            HermesLinkTheme(
                mode = AppearanceState.mode,
                accent = AppearanceState.accent,
                dynamicColor = AppearanceState.dynamicColor,
            ) {
                Surface(color = MaterialTheme.colorScheme.background) {
                    androidx.compose.foundation.layout.Box(
                        Modifier.fillMaxSize().debugTapProbe(),
                    ) {
                        HermesLinkRoot(store, openChat)
                        // Debug builds only: the composable returns immediately when
                        // BuildConfig.UI_DEBUG is false, which it always is in a release.
                        if (BuildConfig.UI_DEBUG) {
                            // No pointerInput on this overlay: a full-size node that observes the
                            // pointer path sits ON TOP of the content and swallowed every touch —
                            // the whole UI went dead apart from this chip (owner report on 0.1.148).
                            // The tap probe lives on the root Box instead, in the FINAL pass.
                            androidx.compose.foundation.layout.Box(
                                Modifier.fillMaxSize(),
                                contentAlignment = androidx.compose.ui.Alignment.BottomStart,
                            ) { DebugHud() }
                        }
                    }
                }
            }
        }
    }

    /**
     * 静音时段门禁的旁路写入口：`am start … --ez hl_quiet_on true --es hl_quiet_from 22:00
     * --es hl_quiet_to 07:00`，直接把 [SecureStore] 的静音时段摆到位。
     *
     * 为什么需要它：`device_notification_quiet` 原来在设备上靠 UI 导航把开关摆对、还改设备时钟，
     * 每轮慢且不稳；判定已经拆成 `QuietHours.decide` 的 JVM 单测，设备侧只该剩下"设状态"。
     *
     * 开口很窄：只有 DEBUG 包，或本进程私有目录下存在 `files/gate_hook`（由投放/测试脚本预置，
     * 别的应用写不进来）时才生效。release 包没有这个文件时，这三个 extra 一律忽略——否则本机
     * 任何应用都能静音通知。必须在 `ChatLinkService.start` 之前调用。
     */
    private fun applyQuietGateHook(intent: Intent?, store: SecureStore) {
        if (intent == null) return
        val hasOn = intent.hasExtra("hl_quiet_on")
        val from = intent.getStringExtra("hl_quiet_from")
        val to = intent.getStringExtra("hl_quiet_to")
        // 三个 extra 都没有就别碰磁盘：普通冷启动不该为门禁付一次 file exists()。
        if (!hasOn && from == null && to == null) return
        val allowed = BuildConfig.DEBUG ||
            java.io.File(applicationContext.filesDir, "gate_hook").exists()
        if (!allowed) return
        if (hasOn) store.quietEnabled = intent.getBooleanExtra("hl_quiet_on", false)
        from?.let { store.quietFrom = it }
        to?.let { store.quietTo = it }
        android.util.Log.i(
            "HermesLink",
            "gate hook: quiet enabled=${store.quietEnabled} from=${store.quietFrom} to=${store.quietTo}",
        )
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        // 已在前台时 `am start … --es hl_pair` 只走这里，onCreate 不会重跑 ——
        // 投放脚本因此必须把这条路径也接上（实测 2026-11-04：前台状态下配对指令被静默忽略）。
        // hl_locale 同理：两条门禁命令背靠背跑时，第二条常常落在前台活动上，走 onNewIntent。
        if (applyGateLocale(intent)) return
        provisionFromIntent(intent, SecureStore(applicationContext))
        // The app was already running: the tap must still land in the right chat.
        handleOpenIntent(intent)
    }

    override fun onDestroy() {
        WindowProbe.detach()
        super.onDestroy()
    }

    private fun handleOpenIntent(intent: Intent?) {
        val profile = intent?.getStringExtra(EXTRA_OPEN_PROFILE)?.takeIf { it.isNotBlank() } ?: return
        openChat.value = intent.getStringExtra(EXTRA_OPEN_NODE).orEmpty() to profile
        intent.removeExtra(EXTRA_OPEN_PROFILE)
    }

    /**
     * Android 13+ gates notifications behind a runtime permission. Asked once, ever: declining
     * is a legitimate choice — afterwards the N10 hint on the chats list carries the state (and
     * the way back into system settings), instead of a dialog on every cold start.
     */
    private fun requestNotificationsOnce() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val granted = checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
        if (granted) {
            // Notifications are on: clear the one-shot flags so a later revocation is a fresh
            // decision (banner + at most one re-prompt), instead of a state that can never be
            // re-observed on a release install (no run-as). See Notify.resetHints.
            Notify.resetHints(this)
            return
        }
        if (!Notify.wasAsked(this)) {
            Notify.markAsked(this)
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIFICATIONS)
        }
    }

    companion object {
        const val EXTRA_OPEN_PROFILE = "hl_open_profile"
        const val EXTRA_OPEN_NODE = "hl_open_node"
        private const val REQ_NOTIFICATIONS = 1001
    }
}

@Composable
private fun HermesLinkRoot(store: SecureStore, openChat: androidx.compose.runtime.MutableState<Pair<String, String>?>) {
    val context = androidx.compose.ui.platform.LocalContext.current
    val pinStore = remember { PinStore(store, context.applicationContext) }
    var unlocked by remember { mutableStateOf(!pinStore.isEnabled) }
    var settingPin by remember { mutableStateOf(false) }

    // Lock on cold start (handled above) and when returning after a while in the background.
    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        var leftAt = 0L
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_STOP -> {
                    leftAt = System.currentTimeMillis()
                    // 退到后台：所有小程序 WebView 一起挂起。它们在浮窗/收起状态下从不被销毁
                    // （会话要活），所以不显式暂停就会在后台继续跑 JS 与远程桌面的解码。
                    MiniAppSession.syncWebViewRunning(background = true)
                }
                Lifecycle.Event.ON_START -> {
                    if (pinStore.isEnabled && leftAt != 0L &&
                        System.currentTimeMillis() - leftAt > RELOCK_AFTER_MS
                    ) {
                        unlocked = false
                    }
                    leftAt = 0L
                    MiniAppSession.syncWebViewRunning()
                }
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    // 谁在被看，谁才该跑：收起 / 展开 / 切会话 / 退后台都会改变这个键，这里统一同步一次。
    // 散在七个入口里各插一行既容易漏，也不好评审（今天我先那样试过，插错了位置）。
    LaunchedEffect(Unit) {
        snapshotFlow {
            Triple(
                MiniAppSession.mode,
                MiniAppSession.activeSlug,
                MiniAppSession.entries.map { it.slug to it.collapsed },
            )
        }.collect { MiniAppSession.syncWebViewRunning() }
    }

    when {
        settingPin -> SetPinScreen(
            onCancel = { settingPin = false },
            onDone = { pin ->
                pinStore.setPin(pin)
                settingPin = false
                unlocked = true
            },
        )
        !unlocked -> LockScreen(
            title = androidx.compose.ui.res.stringResource(R.string.pin_locked_title),
            // Auto-unlock on the last digit: the stored length is metadata, the PIN itself is
            // only ever a hash (PinStore).
            expectedLength = pinStore.pinLength,
            onSubmit = { pin ->
                pinStore.check(pin).onSuccess { unlocked = true }
            },
        )
        else -> HermesLinkNav(
            store = store,
            pinEnabled = pinStore.isEnabled,
            onPinChanged = { enabled -> if (enabled) settingPin = true else unlocked = true },
            openChat = openChat,
        )
    }
}

@Composable
private fun HermesLinkNav(
    store: SecureStore,
    pinEnabled: Boolean,
    onPinChanged: (Boolean) -> Unit,
    openChat: androidx.compose.runtime.MutableState<Pair<String, String>?> = remember { mutableStateOf(null) },
) {
    val nav = rememberNavController()
    val start = if (store.isConfigured) "home" else "settings"
    // A notification tap lands here. Consumed once, and only after the PIN gate has let the nav
    // compose, so opening from a locked device still asks for the PIN first.
    androidx.compose.runtime.LaunchedEffect(openChat.value) {
        val target = openChat.value ?: return@LaunchedEffect
        openChat.value = null
        val (node, profile) = target
        val resolvedNode = node.ifBlank {
            Link.contacts.firstOrNull { it.profile == profile }?.node.orEmpty()
        }
        nav.navigate("chat/$resolvedNode/$profile")
    }

    Box(Modifier.fillMaxSize()) {
    NavHost(navController = nav, startDestination = start) {
        // Settings is both a tab and the first-run screen (unconfigured = no gateway URL yet).
        composable("settings") {
            SettingsScreen(
                store = store,
                onDone = {
                    if (nav.previousBackStackEntry == null) {
                        nav.navigate("home") { popUpTo("settings") { inclusive = true } }
                    } else {
                        nav.popBackStack()
                    }
                },
                pinEnabled = pinEnabled,
                onChangePin = { onPinChanged(true) },
                onDisablePin = { onPinChanged(false) },
            )
        }
        composable("home") {
            val homeCtx = LocalContext.current
            HomeScreen(
                store = store,
                pinEnabled = pinEnabled,
                onChangePin = { onPinChanged(true) },
                onDisablePin = { onPinChanged(false) },
                onOpenChat = { node, profile -> nav.navigate("chat/$node/$profile") },
                onOpenMiniApp = { app ->
                    // 同步登记：浮层可见性看"当前路由"，但会话必须在这一刻就切过去，
                    // 否则新页面首帧还会看到上一个会话的浮窗（用户实测："先闪出远程桌面再跳过去"）。
                    if (MiniAppSession.enter(app)) {
                        nav.navigate("miniapp/${app.slug}")
                    } else {
                        android.widget.Toast.makeText(
                            homeCtx,
                            "最多同时打开 ${MiniAppSession.MAX_ENTRIES} 个小程序，先关掉一个再开",
                            android.widget.Toast.LENGTH_LONG,
                        ).show()
                    }
                },
                onConfigured = {},
                // R6: settings left the tab bar; More pushes this route.
                onSettings = { nav.navigate("settings") },
                onSearch = { nav.navigate("search") },
                onOpenProfile = { node, profile -> nav.navigate("profile/$node/$profile") },
            )
        }
        composable("search") {
            SearchScreen(
                onBack = { nav.popBackStack() },
                onOpen = { node, profile, seq ->
                    // seq -1 means "a conversation match": open normally.
                    nav.navigate("chat/$node/$profile" + if (seq > 0) "?seq=$seq" else "")
                },
            )
        }
        composable("miniapp/{slug}") { backStackEntry ->
            val slug = backStackEntry.arguments?.getString("slug").orEmpty()
            // 三个来源，顺序不能反：
            //   1. 网关清单 + 本地新增（`merge` 同时把用户改过的名字/图标盖上去）；
            //   2. 一次性条目（远程桌面的 URL 是短票，不可能是清单条目）。
            // 早先只查清单，于是"自己加的小程序"点开是白屏、返回还把 App 退掉了 ——
            // 因为 slug 找不到就 popBackStack，而本地条目根本不在清单里。
            val layout = MiniAppLayout.of(LocalContext.current)
            val app = layout.merge(Link.miniApps).firstOrNull { it.slug == slug }
                ?: EphemeralMiniApps.map[slug]
            if (app == null) {
                // 组合期不能改导航栈：直接 pop 会把当前目的地连根拔掉，屏幕全白、按返回
                // 直接退出 App（本地条目就是这样被当成"不存在"的）。挪到效果里再退。
                LaunchedEffect(slug) { nav.popBackStack() }
            } else {
                MiniAppScreen(app = app, onBack = { nav.popBackStack() })
            }
        }
        composable(
            "chat/{node}/{profile}?seq={seq}",
            arguments = listOf(
                androidx.navigation.navArgument("seq") {
                    type = androidx.navigation.NavType.LongType
                    defaultValue = -1L
                },
            ),
        ) { backStackEntry ->
            val node = backStackEntry.arguments?.getString("node").orEmpty()
            val profile = backStackEntry.arguments?.getString("profile").orEmpty()
            val jumpToSeq = backStackEntry.arguments?.getLong("seq") ?: -1L
            // State comes from the single WebSocket (Link); the screen needs no API object.
            ChatScreen(
                node = node,
                profile = profile,
                store = store,
                onBack = { nav.popBackStack() },
                jumpToSeq = jumpToSeq,
                onOpenProfile = { nav.navigate("profile/$node/$profile") },
            )
        }
        // 会话详情页：自己的路由。通知与错误横幅要能深链进来，所以不是一个弹层。
        composable("profile/{node}/{profile}") { backStackEntry ->
            val node = backStackEntry.arguments?.getString("node").orEmpty()
            val profile = backStackEntry.arguments?.getString("profile").orEmpty()
            ProfileScreen(node = node, profile = profile, onBack = { nav.popBackStack() })
        }
    }

        // 应用内浮窗层：压在整个导航之上，聊天页照常在它下面 —— App 仍在前台，
        // 这正是系统画中画做不到的部分（PiP 浮在别的应用上，本 App 一点就回全屏）。
        //
        // 多会话（0.7.20）：最多一个展开的窗（active 且未收起），其余会话竖排成一列手柄
        // —— 那就是"二级列表"。点某个手柄把它换上来，原来展开的那个自动收回手柄。
        // 浮层可见性看**当前路由**，不看 mode：mode 由页面里的效果异步改，晚一帧就会在新页面
        // 首帧画出上一个会话的窗（用户实测："先闪出远程桌面窗口，再跳到新应用"）。
        // 路由是小程序页 → 浮层不画；只有回到聊天/列表这些界面，浮窗才浮出来。
        val routeEntry by nav.currentBackStackEntryAsState()
        val onMiniAppPage = routeEntry?.destination?.route?.startsWith("miniapp/") == true
        val sessionEntries = MiniAppSession.entries.toList()
        if (!onMiniAppPage &&
            MiniAppSession.mode == MiniAppSession.Mode.Float &&
            sessionEntries.isNotEmpty()
        ) {
            // 长按手柄 = 关掉该会话：销毁类动作一律二次确认，且不放在高频点击位上
            // （胶囊的短按是"换上来"，长按才是关）。
            var confirmClose by remember { mutableStateOf<String?>(null) }
            BoxWithConstraints(Modifier.fillMaxSize()) {
                val density = androidx.compose.ui.platform.LocalDensity.current
                // 状态栏 inset 必须在组合期读（`WindowInsets.statusBars` 是 @Composable getter），
                // 放到 LaunchedEffect 里会编译不过。
                val statusTop = WindowInsets.statusBars.getTop(density)
                val topGuard = statusTop + with(density) { 8.dp.toPx() }
                val expanded = MiniAppSession.active?.takeUnless { it.collapsed }
                val handles = sessionEntries.filter { it.slug != expanded?.slug }

                val winW = 260.dp
                val winH = 180.dp
                val wPx = with(density) { winW.toPx() }
                val hPx = with(density) { winH.toPx() }
                val maxX = (constraints.maxWidth - wPx).coerceAtLeast(0f)
                // 浮窗层盖在整个导航之上，所以下面的标签栏（Material3 NavigationBar = 80dp）
                // 不占约束：不留出来，收起的多个手柄会压在标签栏上（实测第一版就压在 Settings 上）。
                val bottomGuard = with(density) { 80.dp.toPx() } +
                    WindowInsets.navigationBars.getBottom(density)
                val maxY = (constraints.maxHeight - hPx - bottomGuard).coerceAtLeast(topGuard)

                // 收起态 = 一只小球（PET_SIZE）+ 角标数字；点开扇形展开子球（每个子球一个会话）。
                val petPx = with(density) { PET_SIZE.toPx() }
                val orbPx = with(density) { ORB_SIZE.toPx() }
                val fanRadius = with(density) { PET_FAN_RADIUS.toPx() }
                // 只剩一个球，所以"列高"就是球高；位置钳制仍沿用 handleX/handleY 这两个记忆值。
                val columnH = petPx
                val handleGap = with(density) { 8.dp.toPx() }
                // 留一点边距：圆球贴死屏幕边会被看成"被裁掉一半"（实测截图就是这样）。
                val edgePad = with(density) { Ux.spaceXs.toPx() }
                val maxHandleX = (constraints.maxWidth - petPx - edgePad).coerceAtLeast(0f)
                val maxHandleY = (constraints.maxHeight - columnH - bottomGuard)
                    .coerceAtLeast(topGuard)

                // 位置约束要跟着窗口走：折叠屏展开、旋转、分屏都会改变约束，
                // 只在拖拽时钳制会让球飘到屏幕中间（用户实测过）。
                LaunchedEffect(expanded?.slug, maxX, maxY, topGuard) {
                    val e = expanded ?: return@LaunchedEffect
                    if (e.floatX < 0f) e.floatX = maxX - with(density) { 12.dp.toPx() }
                    if (e.floatY < 0f) e.floatY = maxY
                    e.floatX = e.floatX.coerceIn(0f, maxX)
                    // 上沿让开系统状态栏：顶到 0 时标题栏会被状态栏压住，看不清也点不到。
                    e.floatY = e.floatY.coerceIn(topGuard, maxY)
                }
                // 球必须让开正在展开的那个窗：两者都贴同一边时会盖住窗的标题栏
                // （点"关闭"其实点到球，实测过）。放到窗的另一侧，没有空间就贴顶。
                LaunchedEffect(expanded?.slug, handles.size) {
                    val e = expanded ?: return@LaunchedEffect
                    if (handles.isEmpty()) return@LaunchedEffect
                    // 还没摆过时按"贴右"的默认值判断，否则会误判成贴左。
                    val onRight = if (MiniAppSession.handleX < 0f) {
                        MiniAppSession.handleRight
                    } else {
                        MiniAppSession.handleX > maxX / 2f
                    }
                    val sameEdge = onRight == (e.floatX > maxX / 2f)
                    val overlaps = e.floatY < MiniAppSession.handleY + columnH &&
                        e.floatY + hPx > MiniAppSession.handleY
                    if (sameEdge && overlaps) {
                        val below = e.floatY + hPx + handleGap
                        MiniAppSession.handleY = if (below <= maxHandleY) {
                            below
                        } else {
                            (e.floatY - handleGap - columnH).coerceAtLeast(topGuard)
                        }
                    }
                }
                LaunchedEffect(handles.map { it.slug }, maxHandleX, maxHandleY, topGuard) {
                    if (handles.isEmpty()) return@LaunchedEffect
                    // 收起态必须贴边：它长期挂着，飘在中间就是挡操作。
                    if (MiniAppSession.handleX < 0f) {
                        MiniAppSession.handleX = if (MiniAppSession.handleRight) maxHandleX else 0f
                    }
                    if (MiniAppSession.handleY < 0f) {
                        MiniAppSession.handleY = topGuard + with(density) { 72.dp.toPx() }
                    }
                    MiniAppSession.handleX = MiniAppSession.handleX.coerceIn(edgePad, maxHandleX)
                    MiniAppSession.handleY = MiniAppSession.handleY.coerceIn(topGuard, maxHandleY)
                }

                // 正在展开的那个会话：一个 260×180 的小窗。
                expanded?.let { e ->
                    Box(
                        Modifier
                            .offset {
                                IntOffset(
                                    e.floatX.roundToInt().coerceIn(0, maxX.roundToInt()),
                                    e.floatY.roundToInt().coerceIn(0, maxY.roundToInt()),
                                )
                            }
                            .width(winW).height(winH)
                    ) {
                        MiniAppFloat(
                            entry = e,
                            onRestore = {
                                // 回全屏前把页面状态复位，否则下次进浮窗时页面还带着隐藏类。
                                MiniAppSession.setFloatChrome(e, false)
                                MiniAppSession.expandToFull(e.slug)
                                nav.navigate("miniapp/${e.slug}")
                            },
                            onClose = { MiniAppSession.close(e.slug) },
                            onCollapse = {
                                // 收起后就地变成小球：贴在窗原来那一侧、同一个高度，
                                // 用户在原地就能再点回来，不用满屏找。
                                MiniAppSession.handleRight = e.floatX > maxX / 2f
                                MiniAppSession.handleX = if (MiniAppSession.handleRight) maxHandleX else 0f
                                MiniAppSession.handleY = e.floatY.coerceIn(topGuard, maxHandleY)
                                MiniAppSession.collapse(e.slug)
                            },
                            onDrag = { dx, dy ->
                                e.floatX = (e.floatX + dx).coerceIn(0f, maxX)
                                e.floatY = (e.floatY + dy).coerceIn(topGuard, maxY)
                            },
                        )
                    }
                }

                if (handles.isNotEmpty()) {
                    var fanOpen by remember { mutableStateOf(false) }
                    var petSessions by remember { mutableStateOf(false) }
                    val fan by animateFloatAsState(
                        targetValue = if (fanOpen) 1f else 0f,
                        animationSpec = spring(
                            dampingRatio = Spring.DampingRatioMediumBouncy,
                            stiffness = Spring.StiffnessMediumLow,
                        ),
                        label = "pet-fan",
                    )

                    val petCx = MiniAppSession.handleX + petPx / 2f
                    val petCy = MiniAppSession.handleY + petPx / 2f
                    // 球贴哪边，扇就往屏幕里侧开 —— 否则子球会被屏幕边裁掉。
                    val inward = if (petCx > constraints.maxWidth / 2f) 180f else 0f
                    // 两个会话时张角收窄：固定 96° 会让两颗子球离得很远、读不出"一组"。
                    val spread = minOf(PET_FAN_SPREAD_DEG, 44f * (handles.size - 1).toFloat())
                    val angles = fanAngles(handles.size, inward, spread)

                    if (fanOpen) {
                        // 点空白收扇：整屏透明层，压在小球与子球下面。
                        Box(
                            Modifier
                                .fillMaxSize()
                                .pointerInput(Unit) { detectTapGestures { fanOpen = false } },
                        )
                    }

                    Box(
                        Modifier
                            .offset {
                                IntOffset(
                                    MiniAppSession.handleX.roundToInt()
                                        .coerceIn(0, maxHandleX.roundToInt()),
                                    MiniAppSession.handleY.roundToInt()
                                        .coerceIn(0, maxHandleY.roundToInt()),
                                )
                            }
                            .size(PET_SIZE),
                    ) {
                        MiniAppPet(
                            count = handles.size,
                            // 扇子开着的时候，眼睛看向子球那一侧。
                            look = if (fanOpen) (if (inward == 180f) -1f else 1f) else 0f,
                            onTap = {
                                // 只有一个会话就直接打开：让用户多点一次没有意义。
                                if (handles.size == 1) {
                                    MiniAppSession.activate(handles[0].slug)
                                } else {
                                    fanOpen = !fanOpen
                                }
                            },
                            onLongPress = { fanOpen = false; petSessions = true },
                            onDrag = { dx, dy ->
                                fanOpen = false
                                MiniAppSession.handleX =
                                    (MiniAppSession.handleX + dx).coerceIn(edgePad, maxHandleX)
                                MiniAppSession.handleY =
                                    (MiniAppSession.handleY + dy).coerceIn(topGuard, maxHandleY)
                            },
                            onSnap = {
                                // 松手吸附：球最终只停左边或右边，不会卡在屏幕中间挡操作。
                                MiniAppSession.handleRight =
                                    MiniAppSession.handleX < maxHandleX / 2f
                                MiniAppSession.handleX =
                                    if (MiniAppSession.handleRight) maxHandleX else edgePad
                            },
                        )
                    }

                    if (fanOpen || fan > 0.01f) {
                        handles.forEachIndexed { i, e ->
                            val off = fanOffset(angles[i], fanRadius * fan)
                            val cx = (petCx + off.x - orbPx / 2f)
                                .coerceIn(0f, constraints.maxWidth - orbPx)
                            val cy = (petCy + off.y - orbPx / 2f)
                                .coerceIn(topGuard, constraints.maxHeight - orbPx)
                            Box(
                                Modifier
                                    .offset { IntOffset(cx.roundToInt(), cy.roundToInt()) }
                                    .size(ORB_SIZE),
                            ) {
                                MiniAppPetOrb(
                                    app = e.app,
                                    index = i,
                                    visible = fanOpen,
                                    onClick = {
                                        fanOpen = false
                                        MiniAppSession.activate(e.slug)
                                    },
                                    onLongClick = {
                                        fanOpen = false
                                        confirmClose = e.slug
                                    },
                                )
                            }
                        }
                    }

                    if (petSessions) {
                        // 长按球 = 所有收起会话的清单：这里能逐个关掉，不用回列表页找。
                        androidx.compose.material3.AlertDialog(
                            onDismissRequest = { petSessions = false },
                            title = { androidx.compose.material3.Text("收起的浮窗") },
                            text = {
                                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    handles.forEach { e ->
                                        Row(
                                            Modifier.fillMaxWidth(),
                                            verticalAlignment = Alignment.CenterVertically,
                                        ) {
                                            androidx.compose.material3.Text(
                                                e.app.title,
                                                modifier = Modifier.weight(1f),
                                                maxLines = 1,
                                            )
                                            androidx.compose.material3.TextButton(onClick = {
                                                petSessions = false
                                                confirmClose = e.slug
                                            }) { androidx.compose.material3.Text("关闭") }
                                        }
                                    }
                                }
                            },
                            confirmButton = {
                                androidx.compose.material3.TextButton(onClick = { petSessions = false }) {
                                    androidx.compose.material3.Text("完成")
                                }
                            },
                        )
                    }
                }
            }
            confirmClose?.let { slug ->
                val victim = MiniAppSession.find(slug)
                if (victim != null) {
                    androidx.compose.material3.AlertDialog(
                        onDismissRequest = { confirmClose = null },
                        title = { androidx.compose.material3.Text("关掉这个会话？") },
                        text = {
                            androidx.compose.material3.Text(
                                "${victim.app.title}：页面状态会丢，下次打开要重新加载。",
                            )
                        },
                        confirmButton = {
                            androidx.compose.material3.TextButton(onClick = {
                                MiniAppSession.close(victim.slug)
                                confirmClose = null
                            }) { androidx.compose.material3.Text("关掉") }
                        },
                        dismissButton = {
                            androidx.compose.material3.TextButton(onClick = { confirmClose = null }) {
                                androidx.compose.material3.Text("取消")
                            }
                        },
                    )
                }
            }
        }
    }
}
