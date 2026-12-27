package cd.hermes.hermeslink

/**
 * The URL to actually fetch a picture from.
 *
 * Every media URL the gateway hands out is signed on its **public** origin, because a share link
 * must stay public. But the fetch should go to the endpoint this App is dialling right now — that
 * is not always `SecureStore.server`, the configured base the old rule compared against. When the
 * configured base *is* a direct leg (the device-gate `--es hl_server`投放入口 and a user-typed
 * address both do this), the public-origin URL has no configured twin, so the picture was pulled
 * through the Cloudflare tunnel anyway (measured 2026-11-26 on devbox: 0.9–38 s per 240×240 PNG;
 * gates that tap a picture by its accessible label never saw the node appear inside their window).
 *
 * Rewrite only the gateway media shelf (`/m/<id>`); anything else (a blob:, a third-party image)
 * is left alone. The endpoint is the one in use, so an App on the tunnel keeps fetching from the
 * tunnel and an App on the direct leg fetches from the direct leg — same path, same query.
 */
internal fun mediaFetchUrl(raw: String?, endpoint: String): String? {
    val url = raw?.takeIf { it.isNotBlank() } ?: return null
    if (endpoint.isBlank()) return url
    val target = runCatching { java.net.URI(url) }.getOrNull() ?: return url
    if (!target.rawPath.orEmpty().startsWith("/m/")) return url
    val base = runCatching { java.net.URI(endpoint) }.getOrNull() ?: return url
    if (target.host == null || base.host == null) return url
    if (target.rawAuthority == base.rawAuthority) return url
    val query = target.rawQuery?.let { "?$it" } ?: ""
    return endpoint.trimEnd('/') + target.rawPath + query
}

/**
 * The public-origin URL for a request that was rewritten to the direct origin, or null when the URL
 * is already public (or foreign).
 *
 * Used by the media client's fallback interceptor: when a fetch from the direct listener fails, the
 * identical path on the public origin is the next best try — the bytes are the same and the link was
 * public to begin with. Pure, so the mapping is unit-tested without a device.
 */
internal fun publicOriginUrl(raw: String?, publicBase: String): String? {
    if (raw.isNullOrBlank() || publicBase.isBlank()) return null
    val target = runCatching { java.net.URI(raw) }.getOrNull() ?: return null
    val base = runCatching { java.net.URI(publicBase) }.getOrNull() ?: return null
    if (target.host == null || base.host == null) return null
    if (target.host == base.host) return null  // already public
    val query = target.rawQuery?.let { "?$it" } ?: ""
    return publicBase.trimEnd('/') + target.rawPath + query
}
