package cd.hermes.hermeslink

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/*
 * API 入口与升级包下载这一块从 Link.kt 搬出来（体量棘轮：Link.kt 只许变小）。
 *
 * 这些函数都只借用现成的 `api`、应用上下文与指纹选择：`apiOrThrow` / `awaitApi` 是
 * 各处取客户端的公共入口，`clientForShade` / `downloadUpdate` 自己按直连与否选指纹。
 * 没有自己的状态，搬走后调用点不变（`Link.apiOrThrow()` 等）。
 */

fun Link.apiOrThrow(): GatewayApi = api ?: throw GatewayException("link not configured")

/**
 * 等 [api] 就绪再返回。
 *
 * `MainActivity.onCreate` 里那次"启动就把升级包下好"的预检查跑在 UI 之外，而 `api` 是在
 * [start] 里才建出来的 —— 冷启动时它必然还没好，于是每次冷启都会记一条
 * `update.check_failed: link not configured`（诊断里看起来像真故障，实际只是时序）。
 * 返回 null 只代表"这段时间内没有连上"，调用方静默跳过即可；真正的连接故障由 [start] 自己的状态报。
 */
suspend fun Link.awaitApi(timeoutMs: Long = 8_000): GatewayApi? {
    val deadline = System.currentTimeMillis() + timeoutMs
    while (System.currentTimeMillis() < deadline) {
        api?.let { return it }
        kotlinx.coroutines.delay(100)
    }
    return api
}

/** 小程序 Bridge 的唯一出口：见 GatewayApi.rawRequest。 */
fun Link.bridgeRequest(path: String, method: String, body: String?): Pair<Int, String> =
    apiOrThrow().rawRequest(path, method, body)

/**
 * A client for a notification receiver (shade approval), built the same way as the live link
 * but with DEVICE credentials.
 *
 * The shade used to build `GatewayApi(server, store.token)` — the shared app token. That token
 * is accepted by the gateway as a legacy identity and legacy identities cannot be revoked, so
 * "remove this device" left the removed phone able to approve the agent's pending commands
 * from its notification tray. Device credentials are revocable, which is the whole point.
 */
fun Link.clientForShade(): GatewayApi {
    val ctx = appCtxOrNull() ?: throw GatewayException("app context missing")
    val store = SecureStore(ctx)
    val direct = store.directServer.trim().removeSuffix("/")
    val pins = if (direct.isNotBlank() && store.server.trimEnd('/') == direct) directPinsOr(store) else emptyList()
    return GatewayApi(store.server, store.authToken, pins = pins)
}

suspend fun Link.nodes(): List<GatewayApi.NodeInfo> = apiOrThrow().nodes()

suspend fun Link.relayTargets(): List<String> = apiOrThrow().relayTargets()

/**
 * Download an update APK with the app's own pinned TLS client and return the file.
 *
 * Why not hand the URL to the browser: the direct endpoint is self-signed, so the browser
 * shows an interstitial the user must click through on every release, and some browsers
 * throttle it. The app already pins that certificate for its API calls, so pulling the APK
 * over the same client is both faster and prompt-free — the system installer still asks for
 * its one-time "install unknown apps" grant, which is the correct place for that decision.
 */
/** Message search, off the main thread; returns hits newest-first. */
suspend fun Link.searchMessages(query: String): List<SearchHit> = kotlinx.coroutines.withContext(
    kotlinx.coroutines.Dispatchers.IO
) {
    val ctx = appCtxOrNull() ?: return@withContext emptyList()
    val store = SecureStore(ctx)
    val direct = store.directServer.trim().removeSuffix("/")
    val pins = if (direct.isNotBlank() && store.server.trimEnd('/') == direct) directPinsOr(store) else emptyList()
    GatewayApi(store.server, store.authToken, pins = pins).searchMessages(query)
}

suspend fun Link.downloadUpdate(
    url: String,
    dest: java.io.File? = null,
    onProgress: (Long, Long) -> Unit = { _, _ -> },
): java.io.File = withContext(Dispatchers.IO) {
    val startedAt = System.currentTimeMillis()
    Diagnostics.note("update.download", "start ${url.take(60)}")
    val ctx = appCtxOrNull() ?: throw GatewayException("app context missing")
    val store = secureStore(ctx)
    // Compare host:port, not the raw string: the stored address may or may not carry a
    // scheme ("203.0.113.10:50191" vs "https://203.0.113.10:50191") and both must pin the
    // self-signed direct certificate. Pinning the tunnel host to the gateway's pin would
    // break every download through Cloudflare, so the match has to be exact.
    val directHostPort = store.directServer.trim()
        .removePrefix("https://").removePrefix("http://")
        .substringBefore('/')
    val urlHostPort = android.net.Uri.parse(url).let { "${it.host}:${it.port}" }
    val pins = when {
        directHostPort.isNotBlank() && urlHostPort == directHostPort -> directPinsOr(store)
        // 直连地址还没配置、但下载链接指向一个裸 IP 端点：那台服务器总是同一张自签证书，
        // 用内置的默认指纹即可。原来这里给空指纹，握手直接失败，而且因为死在 TLS 层，
        // 服务器日志里一个字都没有 —— 表现就是"点下载，失败"，无从查起。
        urlHostPort.firstOrNull()?.let { it.isDigit() || it == '[' } == true -> directPinsOr(store)
        else -> emptyList()
    }
    val client = PinnedTls.client(
        okhttp3.OkHttpClient.Builder()
            .connectTimeout(30, java.util.concurrent.TimeUnit.SECONDS)
            .readTimeout(120, java.util.concurrent.TimeUnit.SECONDS)
            .writeTimeout(120, java.util.concurrent.TimeUnit.SECONDS)
            .build(),
        pins,
    )
    // 目标文件可由调用方指定（升级中心要按 versionCode 命名、要能复用已下好的包）；
    // 不指定时保持旧行为，落在 cacheDir 里。
    val dir = (dest?.parentFile ?: java.io.File(ctx.cacheDir, "updates")).apply { mkdirs() }
    val target = dest ?: java.io.File(dir, "hermeslink-update-${System.currentTimeMillis()}.apk")
    // Sign before the first byte: the URL may come from a manifest cached hours ago, and a
    // 403-then-retry is a wasted round-trip on every update check (measured in the gateway log).
    var currentUrl = freshMediaUrl(url, force = true)
    var call = client.newCall(okhttp3.Request.Builder().url(currentUrl).build())
    var resp = call.execute()
    if (resp.code == 403) {
        resp.close()
        currentUrl = freshMediaUrl(url, force = true)
        call = client.newCall(okhttp3.Request.Builder().url(currentUrl).build())
        resp = call.execute()
    }
    resp.use { resp ->
        if (!resp.isSuccessful) throw GatewayException("download HTTP ${resp.code}")
        val total = resp.body?.contentLength() ?: -1L
        val body = resp.body ?: throw GatewayException("empty download body")
        body.byteStream().use { input ->
            target.outputStream().use { out ->
                val buf = ByteArray(64 * 1024)
                var done = 0L
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n)
                    done += n
                    onProgress(done, total)
                }
            }
        }
    }
    Diagnostics.note(
        "update.download",
        "ok ${target.length() / 1024} KB in ${(System.currentTimeMillis() - startedAt) / 1000.0}s",
    )
    target
}
