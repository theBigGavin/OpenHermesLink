package cd.hermes.hermeslink

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

/**
 * 远程桌面的**直连择优**：网关下发的 IPv6 入口，客户端实测后才用。
 *
 * 为什么必须实测：条目只代表"节点 5 分钟前报过这个地址"。手机重新拨号会换前缀，
 * 中继的允许列表也会跟着变 —— 那时 TCP 能连上但会被立刻断开（中继先接受再按源前缀拒绝），
 * 只判"有没有条目"就会把一个必然失败的地址交给 WebView，用户看到的是卡住再掉线。
 * 所以用**同一条 TCP/TLS 路径**发一个真请求（HTTPS GET 页面根，200 才算通），
 * 并且证书指纹必须与网关下发的一致（对端是 IP 字面地址，主机名校验没有意义）。
 */
internal object VncDirectRoute {

    /**
     * 网关本次分配里出现过的指纹。WebView 的 SslError 回调只认 `MiniAppPins` 里的集合，
     * 直连的 WS 用的是同一张叶子 —— 不把指纹登记进去，画面那条流会在 TLS 阶段被拒。
     * 只登记**网关响应里**带过来的指纹：这是受信来源，不是"连上了谁就信谁"。
     */
    private val accepted = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()

    fun acceptedPins(): Set<String> = accepted

    fun remember(allocation: VncAllocation) {
        allocation.direct.forEach { d ->
            d.pin.takeIf { it.isNotBlank() }?.let {
                accepted.add(it)
                Diagnostics.note("vnc.route.pin", "${d.device} $it")
            }
        }
    }

    /** 依次实测每条入口，返回第一条真正连得上的；都不通返回 null（调用方走网关链路）。 */
    suspend fun pick(allocation: VncAllocation): VncDirect? = withContext(Dispatchers.IO) {
        allocation.direct.firstOrNull { entry ->
            val ok = runCatching { probe(entry) }.getOrDefault(false)
            Diagnostics.note(
                "vnc.route",
                "${entry.device} ${entry.health} → ${if (ok) "通" else "不通"}",
            )
            ok
        }
    }

    private fun probe(entry: VncDirect): Boolean {
        val tm = PinTrustManager(entry.pin)
        val ctx = SSLContext.getInstance("TLS")
        ctx.init(null, arrayOf<X509TrustManager>(tm), SecureRandom())
        val client = OkHttpClient.Builder()
            .sslSocketFactory(ctx.socketFactory, tm)
            // 地址是 IP 字面量，证书 CN 是网关名：主机名校验在这里只会必然失败，
            // 真正的凭据是上面那张指纹（和 App 其它直连链路同一条规矩）。
            .hostnameVerifier { _, _ -> true }
            .connectTimeout(1200, TimeUnit.MILLISECONDS)
            .readTimeout(1500, TimeUnit.MILLISECONDS)
            .callTimeout(2500, TimeUnit.MILLISECONDS)
            .build()
        val request = Request.Builder().url(entry.health).get().build()
        return client.newCall(request).execute().use { it.isSuccessful }
    }

    /** 只接受一张指认过的叶子：sha256(DER) 的 base64 必须与网关下发的一致。 */
    private class PinTrustManager(private val pin: String) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
            throw CertificateException("client certificates are not accepted")

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            val leaf = chain?.firstOrNull() ?: throw CertificateException("no peer certificate")
            val digest = MessageDigest.getInstance("SHA-256").digest(leaf.encoded)
            val encoded = android.util.Base64.encodeToString(digest, android.util.Base64.NO_WRAP)
            if (pin.isBlank() || encoded != pin.trim()) {
                throw CertificateException("certificate pin mismatch: $encoded")
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }
}
