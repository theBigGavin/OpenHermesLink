package cd.hermes.hermeslink

/**
 * 设置 → 设备页的文案规则（#43）：未保存服务器时 `Link.devices()` 抛的 OkHttp 裸异常
 * （`Expected URL scheme 'http' or 'https' but no colon was found`）只进诊断日志，屏幕上永远是
 * 一句本地化的话 —— 异常是诊断文本，不是给用户看的话。
 *
 * 纯函数、不碰 Android 资源（与 [Failures]、[ConnectDiagnostics] 同一做法），所以
 * 「原始文本不进 UI」能在 JVM 单测里钉死。
 */
internal fun deviceLoadErrorCopy(
    raw: String?,
    configured: Boolean,
    loadFailed: String,
    needsServer: String,
): String = if (configured || raw.isNullOrBlank()) loadFailed else needsServer
