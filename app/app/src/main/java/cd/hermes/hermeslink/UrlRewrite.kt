package cd.hermes.hermeslink

/**
 * Point a media URL at the direct endpoint, keeping EVERYTHING that makes it valid.
 *
 * The first version rebuilt the URL from `direct + path` and silently dropped the query string.
 * That was harmless while `/m/<id>` was a bare capability URL; once links became signed, the same
 * rewrite produced an unsigned URL, the gateway answered 403, and the update bubble said "下载失败"
 * with nothing on the app side (measured 2026-10-28 — the third bug of this family).
 *
 * Deliberately string surgery, not `android.net.Uri`: this runs in JVM unit tests, where the
 * framework stub throws, and a rewrite that cannot be tested is how the query got dropped twice.
 * Only `/m/` paths are rewritten; anything else belongs to whoever wrote it.
 */
internal fun preferDirectUrl(url: String, direct: String): String {
    val trimmed = direct.trim().removeSuffix("/")
    if (trimmed.isEmpty()) return url
    val base = if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) trimmed
               else "https://$trimmed"

    val afterScheme = url.substringAfter("://", missingDelimiterValue = url)
    val slash = afterScheme.indexOf('/')
    if (slash < 0) return url
    val pathAndQuery = afterScheme.substring(slash)
    if (!pathAndQuery.substringBefore('?').startsWith("/m/")) return url
    return base + pathAndQuery
}
