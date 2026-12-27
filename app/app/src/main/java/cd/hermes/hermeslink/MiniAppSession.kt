package cd.hermes.hermeslink

import android.content.Context
import android.view.ViewGroup
import android.webkit.WebView
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/**
 * 应用内浮窗的会话表：**每个小程序一个会话（一个 WebView + 自己的浮窗状态）**。
 *
 * 为什么 WebView 必须提到这里：VNC 会话活在那个 WebView 里。切到聊天窗口时如果 WebView
 * 被销毁（导航栈里的页面被 pop），会话就断了 —— 用户要的"浮窗后还能去聊天回消息、回来继续"
 * 全靠这些实例不被重建。所以它们不属于任何一屏，由这个单例持有，两处 UI 拿到的是同一个对象。
 *
 * 状态放全局：浮窗要压在导航之上（NavHost 之外），而切换按钮在小程序页里，中间隔着导航栈。
 *
 * 多会话（0.7.20）：[entries] 是所有活着的会话；[activeSlug] 指向"当前占屏"的那一个 ——
 * 全屏时是页面里那个，浮窗时是展开的那个窗。其余会话都收在侧边手柄列里（竖排二级列表），
 * 点其中一项把它换上来，原来展开的那个自动收回手柄。**任何时刻最多一个 entry 不是收起的**，
 * 这条不变式让"同一个 WebView 同时挂在两个容器里"不可能发生。
 */
object MiniAppSession {

    enum class Mode { Closed, Full, Float }

    /** 一个会话：小程序 + 它自己的 WebView + 它在浮窗里的位置/收起状态。 */
    class Entry internal constructor(val app: MiniApp) {
        val slug: String get() = app.slug

        /** 收起成侧边手柄（不占画面）。同一时刻最多一个 entry 为 false。 */
        var collapsed by mutableStateOf(false)

        /**
         * 页面当前是否要全屏（它通过桥请求的）。
         *
         * 记在会话上而不是页面里：缩成浮窗再还原会把 MiniAppScreen 重挂一遍，`remember` 的
         * showBar 回到 true，而页面（同一个 WebView）自己仍认为在全屏 —— 于是顶栏赖着不走，
         * 页面那个"全屏"按钮也不会再发一次（它以为已经是了）。owner 报的就是这个：
         * 浮窗还原后"一直带着标题栏"。
         */
        var fullscreen by mutableStateOf(false)

        /** 浮窗小窗的左上角（屏幕坐标，px）。-1 = 还没摆过。 */
        var floatX by mutableStateOf(-1f)
        var floatY by mutableStateOf(-1f)

        internal var web: WebView? = null
        /** [pauseView] / [resumeView] 的幂等标记，避免重复调用系统回调。 */
        internal var paused = false
        /** 已经在这个 WebView 里加载过的 URL：重新挂载容器时不能再 loadUrl，否则 VNC 会话就断了。 */
        internal var loadedUrl: String? = null
        /**
         * 桥（addJavascriptInterface）与 document-start SDK 只能装一次：
         * 装两次就是两个 `window.hermeslink` 互相覆盖。settings / WebViewClient 每次挂载都重设。
         */
        internal var bridged = false
        /** document-start 脚本是否已生效（老内核不支持时退回 onPageStarted 注入）。 */
        internal var documentStart = false

        internal fun destroy() {
            val w = web ?: return
            (w.parent as? ViewGroup)?.removeView(w)
            w.destroy()
            web = null
            loadedUrl = null
            bridged = false
            documentStart = false
        }

        /**
         * 这个会话现在不该占 CPU 时把它挂起。
         *
         * 为什么要有：收起的会话只是从视图树里 `removeView`，**WebView 本身还在跑** ——
         * JS 定时器、CSS 动画、以及远程桌面那种持续解码的 WebSocket 全都继续工作。
         * 2026-10-31 实测（owner 手机诊断 `miniapp.ssl: 360wiki` 且聊天掉帧）：浮窗收起后
         * 小程序仍在烧 CPU，聊天当然卡；进程被杀后重连、重拉历史，又变成"气泡反复刷新"。
         *
         * 用 per-view `onPause()` 而不是全局 `pauseTimers()`：后者会把所有 WebView 的定时器
         * 一起停掉（包括正在看的那个），是 Android 的进程级开关，不适合逐会话控制。
         */
        internal fun pauseView() {
            val w = web ?: return
            if (paused) return
            w.onPause()
            paused = true
            DebugLog.add("miniapp", "pause slug=$slug (collapsed/background)")
        }

        internal fun resumeView() {
            val w = web ?: return
            if (!paused) return
            w.onResume()
            paused = false
            DebugLog.add("miniapp", "resume slug=$slug (visible)")
        }
    }

    /**
     * 同时活着的会话上限。每个会话 = 一个 WebView（远程桌面那份还在跑视频解码），
     * 无限堆会直接 OOM；超过就把最早打开、且不是当前那个的会话收掉（会写诊断日志）。
     */
    const val MAX_ENTRIES = 4

    /** 所有活着的会话（在屏的、浮着的、收成手柄的），按打开顺序。 */
    val entries = mutableStateListOf<Entry>()

    /** 当前"占屏"的会话。null = 全都收在手柄里（或没有会话）。 */
    var activeSlug by mutableStateOf<String?>(null)
        private set

    var mode by mutableStateOf(Mode.Closed)
        private set

    /** 手柄列（收起会话竖排）的锚点与贴边方向；用户拖动后记住。 */
    var handleX by mutableStateOf(-1f)
    var handleY by mutableStateOf(-1f)
    var handleRight by mutableStateOf(true)

    val active: Entry? get() = find(activeSlug)

    /**
     * 让"谁在被看"决定"谁在跑"。
     *
     * 不变式是"任何时刻最多一个 entry 不是收起的"，所以活的那个就是 `!collapsed` 的那一个；
     * 全部收起（`mode == Closed`）或应用退到后台时，一个都不该跑。收起的会话保留 WebView
     * 实例（会话不能断，VNC 靠它活着），但不再吃 CPU。
     */
    /** 还活着的会话数（含收起的）。 */
    fun openCount(): Int = entries.size

    /** 真的在跑（没被挂起）的 WebView 数。收起/后台之后这里应该回到 0。 */
    fun runningCount(): Int = entries.count { !it.paused }

    fun syncWebViewRunning(background: Boolean = false) {
        val shown = if (background) null else entries.firstOrNull { !it.collapsed }
        for (e in entries) {
            if (e === shown) e.resumeView() else e.pauseView()
        }
    }

    fun find(slug: String?): Entry? =
        if (slug == null) null else entries.firstOrNull { it.slug == slug }

    /** 取（必要时创建）某个小程序的会话。 */
    fun ensure(app: MiniApp): Entry = find(app.slug) ?: Entry(app).also { entries.add(it) }

    /** 取（必要时创建）这个会话的 WebView。页面配置由调用方在首次渲染时做一次。 */
    fun view(ctx: Context, app: MiniApp): WebView {
        val entry = ensure(app)
        return entry.web ?: WebView(ctx.applicationContext).also { entry.web = it }
    }

    fun webOf(slug: String?): WebView? = find(slug)?.web

    /** 只有"这个 URL 还没加载过"时才真的 loadUrl —— 形态切换不允许重新加载。 */
    fun needsLoad(entry: Entry, url: String): Boolean = entry.loadedUrl != url
    fun markLoaded(entry: Entry, url: String) { entry.loadedUrl = url }

    /** 收起/展开时切页面的 `body.hl-float`（小窗里不该再叠一层控制条）。 */
    fun setFloatChrome(entry: Entry, floating: Boolean) {
        entry.web?.evaluateJavascript(
            "document.body.classList.toggle('hl-float', $floating)", null,
        )
    }

    /**
     * 登记"页面现在显示的是谁"。全屏页由导航路由承载，不走 [open]，
     * 所以会话必须靠这个入口知道要显示哪个 app —— 少了它，[shrinkToFloat] 会因为
     * 没有活动会话而直接不生效（表现就是"点了浮窗，页面直接没了"）。
     */
    fun enter(target: MiniApp): Boolean {
        // 到上限就不登记：偷偷销毁一个旧会话等于替用户丢掉他正开着的东西（0.7.20 之前是这么做的）。
        // 返回 false，调用方提示"先关掉一个"并把页面退回去。
        if (find(target.slug) == null && entries.size >= MAX_ENTRIES) {
            Diagnostics.note("miniapp.cap", "${target.slug}: 已有 $MAX_ENTRIES 个会话，未登记")
            return false
        }
        val entry = ensure(target)
        // 不变式：任何时刻最多一个 entry 未收起，其余都在手柄列里。
        // 少了这一句，"打开第二个小程序"会瞬间出现两个未收起（渲染靠 activeSlug 侥幸没炸，
        // 但手柄列 = entries - active 的规则就和 collapsed 打架了）。
        entries.forEach { it.collapsed = it.slug != entry.slug }
        activeSlug = entry.slug
        // 页面已经在屏上：小窗那套"藏控制条"必须撤掉，否则全屏也看不到页面的控制条。
        setFloatChrome(entry, false)
        // 页面已经在屏幕上 = 形态就是全屏。这里必须无条件写 Full：
        // 否则"浮窗还在、又进了页面"会让同一个 WebView 同时挂在两个容器里。
        mode = Mode.Full
        return true
    }

    /**
     * 收到手柄里：只留一个展开的浮窗，其余收起。
     * 老版本这里是 `mode = Float`，多会话下必须同时把别的 expanded 收回去。
     */
    fun shrinkToFloat(slug: String? = activeSlug) {
        val entry = find(slug) ?: return
        entries.forEach { it.collapsed = it.slug != entry.slug }
        activeSlug = entry.slug
        mode = Mode.Float
    }

    /** 展开的那个窗收成手柄：手柄列接管，没有展开的窗。 */
    fun collapse(slug: String? = activeSlug) {
        val entry = find(slug) ?: return
        entry.collapsed = true
        if (activeSlug == entry.slug) activeSlug = null
        mode = Mode.Float
    }

    /** 点手柄列里的某一项：它变成展开的浮窗，原来展开的那个自动收回手柄。 */
    fun activate(slug: String) {
        val entry = find(slug) ?: return
        entries.forEach { it.collapsed = it.slug != entry.slug }
        activeSlug = entry.slug
        mode = Mode.Float
    }

    fun expandToFull(slug: String? = activeSlug) {
        val entry = find(slug) ?: return
        entry.collapsed = false
        activeSlug = entry.slug
        mode = Mode.Full
    }

    /** 关掉一个会话（默认是活动那个）。其它会话不受影响。 */
    fun close(slug: String? = activeSlug) {
        val entry = find(slug) ?: return
        entry.destroy()
        entries.remove(entry)
        if (activeSlug == entry.slug) activeSlug = null
        mode = when {
            entries.isEmpty() -> Mode.Closed
            // 还有会话在浮着：回到"只剩手柄"的形态，用户点哪个都能继续。
            else -> Mode.Float
        }
    }

    /** 全部关掉：登出、节点切换这类"会话全废"的场景用。 */
    fun closeAll() {
        entries.toList().forEach { close(it.slug) }
        activeSlug = null
        mode = Mode.Closed
        handleX = -1f
        handleY = -1f
    }
}

