package cd.hermes.hermeslink

/**
 * 小程序 SDK 注入位置的判据。
 *
 * `DOCUMENT_START_SCRIPT` 在 AndroidX WebKit 1.6 起可用，依赖系统 WebView 的版本；老设备上没有，
 * 只能退回 `onPageStarted` 注入（会有"被新文档冲掉"的概率，但总比什么都不注入好）。
 */
object WebViewFeatureShim {
    fun supportsDocumentStart(): Boolean = runCatching {
        androidx.webkit.WebViewFeature.isFeatureSupported(
            androidx.webkit.WebViewFeature.DOCUMENT_START_SCRIPT,
        )
    }.getOrDefault(false)
}
