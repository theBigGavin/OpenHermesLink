package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * Media fetching follows the path the App is on.
 *
 * The URL in the message is canonical (signed on the gateway's public origin, so a share link must
 * keep working), so the rewrite belongs at fetch time, not at storage time. The base is the endpoint
 * **in use**: the device-gate / user-typed path makes `SecureStore.server` a direct leg, and the old
 * rule (compare against `server` as if it were the public origin) then never matched the public URL.
 */
class MediaUrlTest {

    private val public = "https://gateway.example.com"
    private val direct = "https://203.0.113.10:50191"

    @Test
    fun publicUrlBecomesTheEndpointInUse() {
        assertEquals("$direct/m/abc", mediaFetchUrl("$public/m/abc", direct))
    }

    @Test
    fun queryIsPreserved() {
        assertEquals("$direct/m/abc?dl=1", mediaFetchUrl("$public/m/abc?dl=1", direct))
    }

    @Test
    fun urlAlreadyOnTheEndpointIsUntouched() {
        assertEquals("$public/m/abc", mediaFetchUrl("$public/m/abc", public))
    }

    @Test
    fun nonMediaPathsAreLeftAlone() {
        val external = "https://example.com/x.png"
        assertEquals(external, mediaFetchUrl(external, direct))
        assertEquals("$public/notmedia", mediaFetchUrl("$public/notmedia", direct))
    }

    @Test
    fun blanksAreNull() {
        assertNull(mediaFetchUrl(null, direct))
        assertNull(mediaFetchUrl("  ", direct))
    }
}

/** The fallback that keeps a picture visible when the direct listener is the broken side. */
class PublicOriginFallbackTest {

    @Test
    fun `a direct url maps back to the public origin`() {
        assertEquals(
            "https://gateway.example.com/m/abc",
            publicOriginUrl("https://203.0.113.10:50191/m/abc", "https://gateway.example.com"),
        )
    }

    @Test
    fun `an already-public url is left alone`() {
        assertNull(publicOriginUrl("https://gateway.example.com/m/abc", "https://gateway.example.com"))
    }

    @Test
    fun `junk and blanks are refused`() {
        assertNull(publicOriginUrl(null, "https://gateway.example.com"))
        assertNull(publicOriginUrl("not a url", "https://gateway.example.com"))
        assertNull(publicOriginUrl("https://x/m/1", ""))
    }
}
