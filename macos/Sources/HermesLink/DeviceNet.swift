import Foundation
import Darwin

/// 本机网络的**事实**：有没有公网 IPv6、走哪个地址。与 Android `DeviceNet.kt` 同语义。
///
/// 远程桌面直连那条腿要的是**本机自己的**公网 IPv6（手机走蜂窝时才有；Wi-Fi 常常只发 IPv4）。
/// 不满足时页面只能退回网关，体验明显更差，而用户只看得到「今天特别卡」。所以在打开页面之前
/// 先把事实算出来，随 URL（`dev6`/`dev4`）交给页面。**只读本机网卡，不请求任何外部服务**
/// —— 查「我的 IP」这类服务等于把网络信息交给第三方，与本项目自托管的底线冲突。
struct DeviceNet: Equatable, Sendable {
    /// 公网可路由的 IPv6（2000::/3）；没有就是 nil。
    let v6: String?
    /// 看到的全部 IPv6（含链路本地/ULA），用来解释「为什么不算数」。
    let v6Seen: [String]
    /// 一个 IPv4 地址（仅用于展示）。
    let v4: String?

    var hasGlobalV6: Bool { v6 != nil }

    static let empty = DeviceNet(v6: nil, v6Seen: [], v4: nil)
}

/// 2000::/3 = 全球单播。ULA(fc00::/7)、链路本地(fe80::/10)、回环都不算。
func isGlobalV6(_ addr: String) -> Bool {
    let first = addr.prefix { $0 != ":" }            // 第一个 16 位组
    guard let hextet = Int(first, radix: 16) else { return false }
    return (0x2000...0x3fff).contains(hextet)
}

/// 从一组 IPv6 里挑第一个全球单播；返回值**去掉 zone id**（`%en0`）—— 它是接口作用域标记，
/// 不是地址的一部分，带进 URL 或页面提示里没有意义。
func pickGlobalV6(_ addresses: [String]) -> String? {
    addresses.map { String($0.prefix { $0 != "%" }) }.first { isGlobalV6($0) }
}

/// 枚举本机网卡（`getifaddrs`，只读）。跳过回环与未启用的接口；链路本地/ULA 由 `isGlobalV6`
/// 排除（不按接口名硬编码，否则换一台机器就漏判）。
func probeDeviceNet() -> DeviceNet {
    var v6s: [String] = []
    var v4: String?
    var ifap: UnsafeMutablePointer<ifaddrs>?
    guard getifaddrs(&ifap) == 0, let head = ifap else { return .empty }
    defer { freeifaddrs(ifap) }
    var cur: UnsafeMutablePointer<ifaddrs>? = head
    while let ifa = cur {
        defer { cur = ifa.pointee.ifa_next }
        guard let sa = ifa.pointee.ifa_addr else { continue }
        let flags = Int32(ifa.pointee.ifa_flags)
        if flags & IFF_LOOPBACK != 0 || flags & IFF_UP == 0 { continue }
        let family = Int32(sa.pointee.sa_family)
        if family != AF_INET6 && family != AF_INET { continue }
        var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
        let len = socklen_t(sa.pointee.sa_len)
        guard getnameinfo(sa, len, &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0 else { continue }
        let addr = String(cString: host)
        if family == AF_INET6 {
            v6s.append(String(addr.prefix { $0 != "%" }))
        } else if v4 == nil {
            v4 = addr
        }
    }
    var seen: [String] = []
    for a in v6s where !seen.contains(a) { seen.append(a) }
    return DeviceNet(v6: pickGlobalV6(v6s), v6Seen: seen, v4: v4)
}
