package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The signature travels; the origin does not.
 *
 * Regression: `freshMediaUrl` returned the gateway's signed URL verbatim, whose origin is the
 * public tunnel. The update download therefore abandoned the direct endpoint and died on a path the
 * tunnel does not serve.
 */
class MediaGrantTest {

    @Test
    fun keeps_the_direct_origin_and_takes_the_new_query() {
        val raw = "https://203.0.113.10:50191/m/abc?exp=1&sig=old"
        val signed = "https://gateway.example.com/m/abc?exp=2&sig=new"
        assertEquals("https://203.0.113.10:50191/m/abc?exp=2&sig=new", applyMediaGrant(raw, signed))
    }

    @Test
    fun adds_the_query_when_the_caller_had_none() {
        val raw = "https://203.0.113.10:50191/m/abc"
        val signed = "https://gateway.example.com/m/abc?exp=2&sig=new"
        assertEquals("https://203.0.113.10:50191/m/abc?exp=2&sig=new", applyMediaGrant(raw, signed))
    }

    @Test
    fun leaves_the_url_alone_when_the_grant_has_no_query() {
        val raw = "https://203.0.113.10:50191/m/abc?exp=1&sig=old"
        assertEquals(raw, applyMediaGrant(raw, "https://gateway.example.com/m/abc"))
    }

    @Test
    fun reuses_a_fresh_grant_already_on_the_url() {
        val raw = "https://staging.example.com:50191/m/abc?exp=2000000000&sig=abc"
        assertEquals(true, reusableMediaGrant(raw, nowEpochS = 1_000))
    }

    @Test
    fun does_not_reuse_an_expired_or_unsigned_url() {
        assertEquals(false, reusableMediaGrant("https://x/m/abc?exp=10&sig=abc", nowEpochS = 1_000))
        assertEquals(false, reusableMediaGrant("https://x/m/abc?exp=2000000000", nowEpochS = 1_000))
    }
}
