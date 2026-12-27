package cd.hermes.hermeslink

/*
 * #171 断线可观测面：输入全是本机已知事实（设备型号、当前端点、最后一次失败文本），取不到时用
 * 调用方给的占位串（与 [Failures] 同一做法，本文件不依赖 Android 资源）。所以「断线时三行都不为空」
 * 能在 JVM 单测里钉死。
 */

/** 当前链路走哪条路 —— 直连 / 网关 / tcp，即 #171 列出的三种。 */
internal enum class ConnectPath(val key: String) {
    DIRECT("direct"),
    GATEWAY("gateway"),
    TCP("tcp"),
}

/** 三个读数；三行都必须可读，空白不是读数。 */
internal data class ConnectDiagnostics(val device: String, val path: ConnectPath, val failure: String)

/** device 取 `Build.MODEL`（空时调用方回落 `Build.DEVICE`）；reason 取 `Link.reason`，没有就是 null。 */
internal fun connectDiagnostics(
    device: String?,
    endpoint: String?,
    direct: Boolean,
    reason: String?,
    deviceFallback: String,
    failureFallback: String,
): ConnectDiagnostics = ConnectDiagnostics(
    device = device?.trim().orEmpty().ifBlank { deviceFallback },
    path = connectPath(endpoint, direct),
    failure = reason?.trim().orEmpty().ifBlank { failureFallback },
)

/**
 * 直连探针赢了＝DIRECT；端点为空（还没拨过）按网关兜底；裸 `host:port`（无 http(s) scheme
 * 且末尾是端口号）＝TCP；带域名的一律走网关隧道。
 */
internal fun connectPath(endpoint: String?, direct: Boolean): ConnectPath {
    if (direct) return ConnectPath.DIRECT
    val ep = endpoint?.trim().orEmpty()
    if (ep.isEmpty()) return ConnectPath.GATEWAY
    if (ep.startsWith("http://") || ep.startsWith("https://")) return ConnectPath.GATEWAY
    val port = ep.substringBefore('/').substringAfterLast(':', "")
    return if (port.toIntOrNull() != null) ConnectPath.TCP else ConnectPath.GATEWAY
}
