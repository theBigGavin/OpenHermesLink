package cd.hermes.hermeslink

import java.net.Inet4Address
import java.net.Inet6Address
import java.net.NetworkInterface

/**
 * 本机网络的**事实**：有没有公网 IPv6、走哪个地址。
 *
 * 为什么需要：远程桌面直连那条腿要的是本机自己的 IPv6（手机走蜂窝时才有；Wi-Fi 热点
 * 常常只发 IPv4）。不满足时页面只能退回网关链路，体验会明显变差 —— 但用户看不到原因，
 * 只会觉得"今天特别卡"。所以打开页面之前先把事实算出来，随 URL 传进去，页面上直说。
 *
 * 只读本机网卡，不请求任何外部服务：查"我的 IP"这类服务等于把网络信息交给第三方，
 * 与本项目自托管的底线冲突。
 */
data class DeviceNet(
    /** 公网可路由的 IPv6（2000::/3），没有就是 null。 */
    val v6: String?,
    /** 网卡上的 IPv6 全貌，含链路本地/ULA —— 用来解释"为什么不算数"。 */
    val v6Seen: List<String>,
    /** 一个 IPv4 地址（仅用于展示）。 */
    val v4: String?,
) {
    val hasGlobalV6: Boolean get() = v6 != null
}

/** 2000::/3 = 全球单播。ULA(fc00::/7)、链路本地(fe80::/10)、回环都不算。 */
internal fun isGlobalV6(addr: String): Boolean {
    val first = addr.substringBefore(':')            // 第一个 16 位组
    val hextet = first.toIntOrNull(16) ?: return false
    return hextet in 0x2000..0x3fff
}

/**
 * 从一组 IPv6 地址里挑出第一个全球单播地址；挑不出返回 null。
 *
 * 返回值**去掉 zone id**（`%en0`/`%rmnet1`）：它是接口作用域标记，不是地址的一部分，
 * 带进 URL 或页面提示里没有意义（单测抓到过：判据已经 strip、返回值却还带着）。
 */
internal fun pickGlobalV6(addresses: List<String>): String? =
    addresses.map { it.substringBefore('%') }.firstOrNull { isGlobalV6(it) }

/**
 * 枚举本机网卡。排除：
 * - 回环与 IPv6 链路本地/ULA（`isGlobalV6` 只认 2000::/3）；
 * - Tailscale 那类隧道，名字里带 tun/utun，它们给的是 ULA，不可能是直连入口。
 */
fun probeDeviceNet(): DeviceNet {
    val v6s = ArrayList<String>()
    var v4: String? = null
    try {
        for (nif in NetworkInterface.getNetworkInterfaces()) {
            if (!nif.isUp || nif.isLoopback) continue
            for (addr in nif.inetAddresses) {
                val host = addr.hostAddress ?: continue
                when {
                    addr is Inet6Address -> v6s.add(host.substringBefore('%'))
                    addr is Inet4Address && v4 == null && !addr.isLoopbackAddress -> v4 = host
                }
            }
        }
    } catch (e: Exception) {
        Diagnostics.note("net.probe_failed", e.message ?: e::class.java.simpleName)
    }
    return DeviceNet(v6 = pickGlobalV6(v6s), v6Seen = v6s.distinct(), v4 = v4)
}
