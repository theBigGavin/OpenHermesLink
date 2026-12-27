package cd.hermes.hermeslink

import android.content.Context
import android.content.SharedPreferences
import android.webkit.JavascriptInterface
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 小程序 Bridge（Android 侧）。与 `assets/miniapp/hermeslink.js` 配套：
 * 页面只调 `window.hermeslink.*`，SDK 转成这里的同步方法并包成 Promise。
 *
 * 边界（见 docs/MINIAPP-RUNTIME.md）：
 *  * `request` 只允许 `/api/` 开头的相对路径，由宿主用自己的 pin 客户端请求 —— 页面既拿不到
 *    URL 也拿不到凭据，小程序因此不能变成数据外泄通道。
 *  * `storage` 按小程序 slug 前缀隔离，走宿主自己的文件，不用 `localStorage`（那是同域共享的，
 *    同一域名下的两个小程序会互相看见）。
 *  * 不做文件、shell、聊天消息。需要时另开一条带授权的通道，不在 v1。
 *
 * 线程：`@JavascriptInterface` 的方法在 WebView 的 JavaBridge 线程上跑，可以同步做 IO；
 * 所有网络调用都有超时，避免把页面卡死。
 */
class HLBridge(
    private val ctx: Context,
    private val slug: String,
    private val node: String,
    private val onClose: () -> Unit,
    /** 全屏 / 屏幕方向：由宿主决定怎么落地（Android 改 Activity，mac 忽略方向）。 */
    private val onUi: (fullscreen: Boolean?, orientation: String?) -> Unit = { _, _ -> },
    /** 应用内浮窗：全屏时顶栏是收起的，页面里的「浮窗」按钮只能靠这条路上来。 */
    private val onFloat: () -> Unit = {},
    /** 唤起软键盘要直接操作 WebView：WebView 里对 DOM 元素调 focus() 有时不触发输入法。 */
    private val web: android.webkit.WebView? = null,
) {
    /**
     * 唯一入口：`invoke("context", "[]")`。
     *
     * 不给每个能力单独开一个 @JavascriptInterface 方法：Android 的桥按「名字 + 参数个数」派发，
     * JS 传错个数就是 "Method not found"，而这种错误在页面上只表现为笼统的失败。一个入口 + 自己
     * 派发，五个端实现的是同一个形状，也让 SDK 只有一条调用路径。
     */
    @JavascriptInterface
    fun invoke(method: String, payload: String): String {
        val args = runCatching { JSONArray(payload) }.getOrElse { JSONArray() }
        return when (method) {
            "context" -> context()
            "request" -> request(args.optJSONObject(0)?.toString() ?: "{}")
            "storageGet" -> storageGet(args.optString(0))
            "storageSet" -> storageSet(args.optString(0), args.optString(1))
            // 凭据：和 storage 的区别是加密（Keystore 主密钥）且不进任何备份；页面可以主动清掉。
            "credentialGet" -> credentialGet(args.optString(0))
            "credentialSet" -> credentialSet(args.optString(0), args.optString(1))
            "credentialRemove" -> credentialRemove(args.optString(0))
            "storageRemove" -> storageRemove(args.optString(0))
            "toast" -> toast(args.optString(0))
            "log" -> log(args.optString(0))
            // A-381：远程桌面断开归因（本机网络 vs 上游）。页面把 WS 的关闭码交上来，
            // 本机网络事实由宿主读（页面里的 navigator.onLine 在 WebView 上不如系统事实可靠）。
            "vncDisconnect" -> vncDisconnect(args.optJSONObject(0) ?: JSONObject())
            "ui" -> ui(args.optJSONObject(0) ?: JSONObject())
            "close" -> close()
            else -> err("unknown method: $method")
        }
    }

    @JavascriptInterface
    fun toast(text: String): String {
        android.os.Handler(android.os.Looper.getMainLooper()).post {
            android.widget.Toast.makeText(ctx, text.take(120), android.widget.Toast.LENGTH_SHORT).show()
        }
        return JSONObject().put("ok", true).toString()
    }

    /**
     * 全屏与屏幕方向。
     *
     * 为什么要宿主做：WebView 里的 `screen.orientation.lock()` 不可用，全屏也需要 Activity
     * 配合隐藏系统栏 —— 页面自己能做的只有 CSS，撑不起"横过来看远程桌面"这件事。
     */
    private fun ui(opts: JSONObject): String {
        val fullscreen = if (opts.has("fullscreen")) opts.optBoolean("fullscreen") else null
        val orientation = opts.optString("orientation").takeIf { it.isNotBlank() }
        val keyboard = opts.optBoolean("keyboard", false)
        val toFloat = opts.optBoolean("float", false)
        android.os.Handler(android.os.Looper.getMainLooper()).post {
            onUi(fullscreen, orientation)
            if (toFloat) onFloat()
            if (keyboard) {
                val view = web ?: return@post
                view.requestFocus()
                val imm = ctx.getSystemService(android.content.Context.INPUT_METHOD_SERVICE)
                    as? android.view.inputmethod.InputMethodManager
                imm?.showSoftInput(view, android.view.inputmethod.InputMethodManager.SHOW_IMPLICIT)
            }
        }
        return JSONObject().put("ok", true).toString()
    }

    @JavascriptInterface
    fun context(): String = JSONObject().apply {
        put("slug", slug)
        put("node", node)
        put("profile", "default")
        put("theme", if (AppearanceState.mode.name == "DARK") "dark" else "light")
        put("locale", java.util.Locale.getDefault().toLanguageTag())
        put("appVersion", BuildConfig.VERSION_NAME)
        put("build", BuildConfig.VERSION_CODE)
    }.toString()

    /** 只允许 /api/ 开头的路径；其它一律拒绝并留痕。 */
    @JavascriptInterface
    fun request(json: String): String {
        val req = runCatching { JSONObject(json) }.getOrElse {
            return err("bad request json")
        }
        val path = req.optString("path")
        if (!path.startsWith("/api/")) {
            Diagnostics.note("miniapp.bridge", "$slug: refused path $path")
            return err("path must start with /api/")
        }
        val method = req.optString("method", "GET").uppercase()
        if (method !in setOf("GET", "POST", "PUT", "DELETE")) return err("method not allowed")
        val body = req.optString("body").takeIf { it.isNotEmpty() && it != "null" }
        return runCatching {
            val resp = Link.bridgeRequest(path, method, body)
            JSONObject().put("status", resp.first).put("body", resp.second).toString()
        }.getOrElse { e ->
            Diagnostics.note("miniapp.bridge", "$slug: $method $path failed: ${e.message}")
            err(e.message ?: "request failed")
        }
    }

    @JavascriptInterface
    fun storageGet(key: String): String = runCatching {
        JSONObject().put("value", store().getString(key, "")).toString()
    }.getOrElse { err("storage read failed") }

    @JavascriptInterface
    fun storageSet(key: String, value: String): String = runCatching {
        store().edit().putString(key, value).apply()
        JSONObject().put("ok", true).toString()
    }.getOrElse { err("storage write failed") }

    @JavascriptInterface
    fun storageRemove(key: String): String = runCatching {
        store().edit().remove(key).apply()
        JSONObject().put("ok", true).toString()
    }.getOrElse { err("storage remove failed") }

    @JavascriptInterface
    fun log(text: String): String {
        Diagnostics.note("miniapp.$slug", text.take(300))
        return JSONObject().put("ok", true).toString()
    }

    /**
     * 远程桌面断开归因（A-381）。页面在 RFB `disconnect` 时把 WebSocket 关闭码交上来，
     * 本机网络事实由宿主读（`ConnectivityManager`），返回 `{online, reason, text}`。
     * 页面直接显示 `text`，并把 `reason`/`online` 记进探针，便于事后自诊。
     */
    private fun vncDisconnect(opts: JSONObject): String {
        val code = if (opts.has("closeCode") && !opts.isNull("closeCode")) {
            opts.optInt("closeCode")
        } else {
            null
        }
        val httpStatus = if (opts.has("httpStatus") && !opts.isNull("httpStatus")) {
            opts.optInt("httpStatus")
        } else {
            null
        }
        val online = deviceOnline(ctx)
        val reason = vncDisconnectReason(online, code, httpStatus)
        val text = vncDisconnectCopy(reason)
        Diagnostics.note(
            "vnc.disconnect",
            "$slug online=$online code=${code ?: "-"} http=${httpStatus ?: "-"} → ${reason.name}",
        )
        return JSONObject()
            .put("online", online)
            .put("reason", reason.name)
            .put("text", text)
            .toString()
    }

    @JavascriptInterface
    fun close(): String {
        android.os.Handler(android.os.Looper.getMainLooper()).post { onClose() }
        return JSONObject().put("ok", true).toString()
    }

    /** 小程序私有 KV：文件按 slug 分，键名不跨小程序共享。 */
    private fun store() = ctx.getSharedPreferences("miniapp-$slug", Context.MODE_PRIVATE)

    /**
     * 小程序自己的密码（"记住密码"）：按 slug 隔离，Android Keystore 加密。
     *
     * 为什么必须自己有一条：App 里的小程序跑在**直连域名 + 自签证书**上
     * （`*.d.example.com:50191`，靠 pin 放行）。系统密码管理器会认得表单、把条目列出来，
     * 但只在"可信原点"上释放密码 —— 证书不可信的原点它只给看、不给填（和 Chrome 在证书
     * 错误页上禁用 autofill 是同一条策略）。所以"选中却没反应"不是配置问题，是平台策略。
     * 这条通路数据留在设备上（allowBackup=false，Keystore 加密），不经过任何第三方。
     */
    @JavascriptInterface
    fun credentialGet(key: String): String = runCatching {
        JSONObject().put("value", credentialStore().getString(key, "")).toString()
    }.getOrElse { err("credential read failed") }

    @JavascriptInterface
    fun credentialSet(key: String, value: String): String = runCatching {
        credentialStore().edit().putString(key, value).apply()
        JSONObject().put("ok", true).toString()
    }.getOrElse { err("credential write failed") }

    @JavascriptInterface
    fun credentialRemove(key: String): String = runCatching {
        credentialStore().edit().remove(key).apply()
        JSONObject().put("ok", true).toString()
    }.getOrElse { err("credential remove failed") }

    private var credentialPrefs: SharedPreferences? = null
    private fun credentialStore(): SharedPreferences = credentialPrefs ?: run {
        val masterKey = androidx.security.crypto.MasterKey.Builder(ctx)
            .setKeyScheme(androidx.security.crypto.MasterKey.KeyScheme.AES256_GCM)
            .build()
        androidx.security.crypto.EncryptedSharedPreferences.create(
            ctx,
            "miniapp-cred-$slug",
            masterKey,
            androidx.security.crypto.EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            androidx.security.crypto.EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        ).also { credentialPrefs = it }
    }

    private fun err(message: String): String = JSONObject().put("error", message).toString()

    companion object {
        /** 注入 SDK 源码用的字符串（读一次，避免每页 IO）。 */
        fun sdkSource(ctx: Context): String = runCatching {
            ctx.assets.open("miniapp/hermeslink.js").bufferedReader().use { it.readText() }
        }.getOrDefault("")
    }
}
