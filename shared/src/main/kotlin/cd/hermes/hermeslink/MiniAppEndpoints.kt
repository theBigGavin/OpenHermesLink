package cd.hermes.hermeslink

/**
 * 小应用地址的**跨端口径**（M-428）：客户端只 pin 直连腿（`*.d.example.com` 那张自签叶子），
 * 隧道域名（`<x>.example.com`，Cloudflare 证书）进内嵌 WebView 必被 TLS 挑战拒掉 → 页面静默空白。
 *
 * 为什么放在 shared：manifest 里的小应用 `url` 是**声明**（node 侧发布），消费方是两端客户端。
 * 声明一旦用了隧道域名，本机节点重连后会把隧道地址写回库里（实测：`nodestatus` / `stockscan`
 * 就是 `https://gateway.example.com/miniapp/...` / `https://ss.example.com`，见 M-428）。
 * 「声明必须用直连腿」这条规则两端必须同一份，所以在 shared 定义唯一真源；mac 端的
 * `MiniApp.isDirectLeg` 与 `macos/tools/gate.sh` 的 G11 卡它一致，Android 端同样可引用。
 *
 * 纯逻辑、无 Android / JSON 依赖，可在 JVM 单测里直接跑。
 */
object MiniAppEndpoints {
    /** 直连腿（App 按指纹放行的那张证书所在域名空间）的后缀。改这里 = 改两端信任范围，必须同口径。 */
    const val DIRECT_SUFFIX = ".d.example.com"

    /** 公开隧道域名空间的后缀（证书由公信 CA 签发，不在客户端 pin 集合里）。 */
    const val TUNNEL_SUFFIX = ".example.com"

    /** 客户端 WebView 只加载直连腿；隧道域名不是。 */
    fun isDirectLeg(url: String): Boolean {
        val host = hostOf(url) ?: return false
        return host.endsWith(DIRECT_SUFFIX)
    }

    /**
     * 声明校验：node 侧发布小程序清单时，`url` 必须落在直连腿上。
     * 合规返回 null；否则返回一句**可操作**的问题（给节点作者看，含该改成的直连地址）。
     */
    fun declarationProblem(url: String): String? {
        if (isDirectLeg(url)) return null
        val host = hostOf(url)
            ?: return "小应用 url 无法解析：$url（声明必须用直连腿 $DIRECT_SUFFIX）"
        if (host.endsWith(TUNNEL_SUFFIX)) {
            val name = host.removeSuffix(TUNNEL_SUFFIX)
            return "小应用地址是隧道域名 $host（证书不在客户端 pin 集合里，WebView 必被拒）；" +
                "请改成直连腿，如 https://$name$DIRECT_SUFFIX:50191/"
        }
        return "小应用地址 $host 不是客户端 pin 认得的直连腿（$DIRECT_SUFFIX）；请提供直连地址"
    }

    /** URL 的 host（无则 null）。用 `URI` 解析，带端口/路径都稳。 */
    fun hostOf(url: String): String? =
        runCatching { java.net.URI(url.trim()).host }
            .getOrNull()
            ?.takeIf { it.isNotBlank() }
}
