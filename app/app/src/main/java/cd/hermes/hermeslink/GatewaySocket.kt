package cd.hermes.hermeslink

import kotlinx.coroutines.channels.Channel
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit

/**
 * The App's single WebSocket to the gateway (PLAN.md: one link, every contact multiplexed).
 *
 * OkHttp is used for the socket too, so there is exactly one HTTP stack in the app. Frames
 * arrive on OkHttp's reader thread and are handed to a Channel; the reconnect loop lives in
 * [Link], which owns the backoff and the state.
 */
class GatewaySocket(
    server: String,
    private val token: String,
    /** Certificate pin for the self-signed direct listener; empty for the tunnel. */
    pin: String = "",
    /**
     * v0.3 §1 device identity. When both are set the socket authenticates as *this device*:
     * the id goes in the header (a lookup key), the secret never leaves the process — it is used
     * to answer the gateway's `auth.challenge` with HMAC(secret, nonce|ts).
     */
    private val deviceId: String = "",
    private val deviceSecret: String = "",
) {

    private val url: String = buildString {
        val base = server.trim().trimEnd('/')
        append(
            when {
                base.startsWith("https://") -> "wss://" + base.removePrefix("https://")
                base.startsWith("http://") -> "ws://" + base.removePrefix("http://")
                else -> "wss://$base"
            }
        )
        append("/app")
    }

    // No client pings: measured through Cloudflare, pongs are unreliable and OkHttp kills a
    // healthy socket on a late pong. The gateway's heartbeat=30s keeps the read timer fed, so a
    // dead link is still detected within the read timeout. See Http.kt for the IPv4-first DNS.
    private val client = PinnedTls.client(Http.webSocket(readTimeoutSeconds = 60), pin)

    /**
     * Frame stream. **It is closed on close/failure** — that is what ends the read loop and
     * lets [Link] back off and redial. A socket that dies without closing this channel leaves
     * the loop waiting forever and the UI stuck on "connecting" (measured on device).
     */
    val inbound = Channel<String>(Channel.UNLIMITED)
    val closed = Channel<String>(Channel.CONFLATED)

    private var socket: WebSocket? = null
    var lastReason: String? = null
        private set

    /** True until the device proof has been accepted. Legacy (shared-token) links start authed. */
    private val authRequired = deviceId.isNotBlank() && deviceSecret.isNotBlank()
    @Volatile private var authed = !authRequired
    /**
     * Frames written before the handshake finished. The caller's `hello` goes out immediately on
     * open; holding it here (instead of asking Link to wait) keeps the reconnect loop unchanged
     * and means nothing is ever sent twice.
     */
    private val pending = ArrayDeque<String>()

    private fun flushPending(ws: WebSocket) {
        synchronized(pending) {
            while (pending.isNotEmpty()) ws.send(pending.removeFirst())
        }
    }

    private fun hmacHex(secret: String, message: String): String {
        val mac = javax.crypto.Mac.getInstance("HmacSHA256")
        mac.init(javax.crypto.spec.SecretKeySpec(secret.toByteArray(Charsets.UTF_8), "HmacSHA256"))
        return mac.doFinal(message.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }

    /** Record why we gave up on this socket (used by the handshake watchdog). */
    fun noteReason(reason: String) {
        if (lastReason == null) lastReason = reason
    }

    fun connect() {
        val request = Request.Builder()
            .url(url)
            .header("Authorization", "Bearer ${if (authRequired) deviceId else token}")
            .build()
        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                HlLog.i("socket", "open -> ${request.url}")
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (!authed) {
                    val frame = runCatching { org.json.JSONObject(text) }.getOrNull()
                    when (frame?.optString("op")) {
                        "auth.challenge" -> {
                            val nonce = frame.optString("nonce")
                            val ts = frame.optLong("ts", 0L)
                            webSocket.send(
                                org.json.JSONObject().put("op", "auth").put("nonce", nonce)
                                    .put("ts", ts).put("mac", hmacHex(deviceSecret, "$nonce|$ts")).toString()
                            )
                        }
                        "auth.ok" -> {
                            authed = true
                            HlLog.i("socket", "device authenticated: $deviceId")
                            flushPending(webSocket)
                        }
                        // Nothing else means anything before the proof lands. Dropping it is
                        // correct: the gateway drops the same frames on its side.
                        else -> HlLog.d("socket", "pre-auth frame ignored: ${text.take(60)}")
                    }
                    return
                }
                inbound.trySend(text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                lastReason = "closed $code ${reason.ifBlank { "" }}".trim()
                HlLog.i("socket", lastReason!!)
                closed.trySend(lastReason!!)
                inbound.close()
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                val http = response?.code?.let { " (HTTP $it)" } ?: ""
                lastReason = "${t::class.java.simpleName}: ${t.message}$http"
                HlLog.w("socket", "failed: $lastReason")
                closed.trySend(lastReason!!)
                inbound.close()
            }
        })
    }

    fun send(text: String): Boolean {
        val t0 = System.nanoTime()
        val traceParams = mapOf("chars" to text.length, "authed" to authed)
        HlLog.traceEnter("GatewaySocket.send", traceParams)
        try {
            // ② 拼装结果：出站 WS 帧的**最终形态**（auth 帧里的 HMAC mac 会被掩码）。
            HlLog.traceAssembled("ws send", text)
            val ws = socket ?: run {
                HlLog.w("socket", "send dropped: no socket (${text.length}B)")
                return false
            }
            if (!authed) {
                synchronized(pending) { pending.addLast(text) }
                HlLog.d("socket", "send queued pre-auth (${text.length}B)")
                return true
            }
            return ws.send(text).also { if (!it) HlLog.w("socket", "send rejected by socket (${text.length}B)") }
        } finally {
            HlLog.traceExit("GatewaySocket.send", traceParams, ms = (System.nanoTime() - t0) / 1_000_000)
        }
    }

    fun close() {
        socket?.close(1000, "bye")
        socket = null
        inbound.close()
        client.dispatcher.executorService.shutdown()
    }
}
