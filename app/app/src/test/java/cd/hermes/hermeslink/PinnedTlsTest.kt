package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.ByteArrayInputStream
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate

/**
 * The direct listener is self-signed, so the pin is the only thing standing between the app token
 * and anyone who can intercept the connection. This asserts both directions with the *actual*
 * certificate the gateway serves (gw_cert.pem, copied from ~/.hermes/hermeslink-tls/cert.pem):
 * the right fingerprint is accepted, any other fingerprint is rejected.
 */
class PinnedTlsTest {

    private fun gatewayCert(): X509Certificate {
        val pem = javaClass.classLoader!!.getResourceAsStream("gw_cert.pem")!!.readBytes()
        return CertificateFactory.getInstance("X.509")
            .generateCertificate(ByteArrayInputStream(pem)) as X509Certificate
    }

    @Test
    fun `the served certificate matches the built-in default pin`() {
        // If this fails, the gateway certificate was regenerated and PinnedTls.DEFAULT_PIN (and
        // the pin field in Settings) must be updated with the new value.
        assertEquals(PinnedTls.DEFAULT_PIN, PinnedTls.fingerprint(gatewayCert()))
    }

    @Test
    fun `the pinned certificate is accepted`() {
        val tm = PinnedTls.PinOnlyTrustManager(setOf(PinnedTls.DEFAULT_PIN))
        tm.checkServerTrusted(arrayOf(gatewayCert()), "ECDHE_ECDSA")
    }

    @Test
    fun `a different certificate is rejected`() {
        val tm = PinnedTls.PinOnlyTrustManager(setOf("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="))
        try {
            tm.checkServerTrusted(arrayOf(gatewayCert()), "ECDHE_ECDSA")
            fail("a certificate that does not match the pin must not be trusted")
        } catch (e: CertificateException) {
            assertTrue("the error should name the offending fingerprint: ${e.message}",
                e.message!!.contains("not pinned"))
        }
    }

    @Test
    fun `certificate covers every address the app may dial`() {
        val cert = gatewayCert()
        val sans = cert.subjectAlternativeNames!!.map { it[1].toString() }
        for (expected in listOf("203.0.113.10", "10.0.0.1", "127.0.0.1")) {
            assertTrue("SAN is missing $expected: $sans", expected in sans)
        }
    }
}
