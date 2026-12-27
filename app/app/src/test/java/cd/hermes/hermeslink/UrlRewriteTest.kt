package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Rewriting a media URL must not strip its signature.
 *
 * Regression: `preferDirect` rebuilt the URL from scheme+path, dropping `?exp=&sig=`. Signed links
 * made that fatal — the gateway answered 403 and the update bubble said "下载失败".
 */
class UrlRewriteTest {

    private val direct = "https://203.0.113.10:50191"

    @Test
    fun keeps_the_signature_when_rewriting_a_media_url() {
        val url = "https://gateway.example.com/m/abc123?exp=1793282620&sig=e924eb3d"
        assertEquals("$direct/m/abc123?exp=1793282620&sig=e924eb3d", preferDirectUrl(url, direct))
    }

    @Test
    fun works_without_a_query() {
        assertEquals("$direct/m/abc123", preferDirectUrl("https://gateway.example.com/m/abc123", direct))
    }

    @Test
    fun leaves_other_paths_alone() {
        val url = "https://gateway.example.com/status/?k=1"
        assertEquals(url, preferDirectUrl(url, direct))
    }

    @Test
    fun adds_a_scheme_when_the_setting_has_none() {
        val url = "https://gateway.example.com/m/abc?exp=1&sig=2"
        assertEquals("https://host:50191/m/abc?exp=1&sig=2", preferDirectUrl(url, "host:50191"))
    }

    @Test
    fun keeps_the_url_when_no_direct_endpoint_is_configured() {
        val url = "https://gateway.example.com/m/abc?exp=1&sig=2"
        assertEquals(url, preferDirectUrl(url, ""))
    }
}
