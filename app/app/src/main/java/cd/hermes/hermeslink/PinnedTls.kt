package cd.hermes.hermeslink

import okhttp3.OkHttpClient
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.SSLEngine
import javax.net.ssl.SSLContext
import javax.net.ssl.X509ExtendedTrustManager
import javax.net.ssl.X509TrustManager
import java.net.Socket

/**
 * Trust the direct gateway's self-signed certificate by its fingerprint.
 *
 * The direct listener carries the app token, so it must be TLS; but it is self-signed, and no CA
 * will vouch for `203.0.113.10`. Pinning the leaf certificate is what makes that safe:
 *
 * * the trust manager accepts a certificate **only** if its SHA-256 matches the pin, so a
 *   different certificate (including a real CA-issued one an attacker could obtain) is rejected;
 * * hostname verification still runs afterwards against the certificate's SANs, and the
 *   certificate only carries this gateway's addresses;
 * * a pin rotation is a settings change, not an app update — the value is stored, with the
 *   gateway's current fingerprint as the default.
 *
 * CertificatePinner alone would not be enough here: it checks *after* the platform trust manager
 * has already rejected a self-signed chain.
 */
object PinnedTls {

    /** SHA-256 of the leaf certificate, base64 — the same string `openssl ... | openssl base64` prints. */
    const val DEFAULT_PIN = "o1K47ShacMsKnoH04MuhDXzsh/lX4awYdpHP1jo44+Y="

    fun fingerprint(cert: X509Certificate): String =
        java.util.Base64.getEncoder().encodeToString(
            MessageDigest.getInstance("SHA-256").digest(cert.encoded)
        )

    class PinOnlyTrustManager(private val pins: Set<String>) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            throw CertificateException("client certificates are not used")
        }

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            val leaf = chain?.firstOrNull()
                ?: throw CertificateException("empty certificate chain")
            val actual = fingerprint(leaf)
            if (pins.none { it == actual }) {
                throw CertificateException(
                    "gateway certificate is not pinned (got sha256/$actual)"
                )
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    /**
     * A client that trusts exactly the pinned certificates. An empty [pins] returns a normal
     * client (used for the tunnel, which has a real certificate); a leaf is accepted when its
     * fingerprint matches ANY pin — the gateway broadcasts a set (`cert_pins`) because the direct
     * entry may serve either the self-signed leaf or the CA-issued one while certificates rotate.
     */
    fun client(base: OkHttpClient, pins: Collection<String>): OkHttpClient {
        val set = pins.map { it.trim() }.filter { it.isNotBlank() }.toSet()
        if (set.isEmpty()) return base
        val tm = PinOnlyTrustManager(set)
        val ctx = SSLContext.getInstance("TLS")
        ctx.init(null, arrayOf<X509TrustManager>(tm), java.security.SecureRandom())
        return base.newBuilder()
            .sslSocketFactory(ctx.socketFactory, tm)
            .build()
    }

    /**
     * Single-pin form of [client]. The string may carry several fingerprints separated by `,` or
     * newlines (base64 pins contain neither), so callers outside the pins-list refactor (the
     * socket, which takes one String) can still pass the full broadcast set.
     */
    fun client(base: OkHttpClient, pin: String): OkHttpClient =
        client(base, pin.split(',', '\n').map { it.trim() })

    /**
     * Trust the platform CAs **and** exactly the pinned certificates.
     *
     * Needed by anything that may reach either origin with one client: the tunnel (a real
     * Cloudflare certificate) and the direct listener (self-signed, pinned). A pin *only* client
     * cannot fetch from the tunnel and a plain client cannot fetch from the direct listener, which
     * is exactly the pair of failures media loading produced on the device (2026-10-22).
     *
     * Hostname verification stays on (the builder does not disable it), so the pinned certificate
     * is still only accepted for the addresses listed in its SANs.
     */
    fun compositeClient(base: OkHttpClient, pin: String): OkHttpClient =
        compositeClient(base, pin.split(',', '\n').map { it.trim() })

    fun compositeClient(base: OkHttpClient, pins: Collection<String>): OkHttpClient {
        val set = pins.map { it.trim() }.filter { it.isNotBlank() }.toSet()
        if (set.isEmpty()) return base
        val platform = platformTrustManager()
        // X509ExtendedTrustManager, not X509TrustManager: on Android 7+ a plain trust manager that
        // does not implement the hostname-aware overload is rejected outright with
        // "Domain specific configurations require that hostname aware checkServerTrusted(...) is
        // used" — which is exactly what killed every image load (measured via Coil's logger).
        val tm = object : X509ExtendedTrustManager() {
            private fun accept(chain: Array<out X509Certificate>?): Boolean {
                val leaf = chain?.firstOrNull() ?: return false
                return set.contains(fingerprint(leaf))
            }

            override fun checkServerTrusted(
                chain: Array<out X509Certificate>?, authType: String?, engine: SSLEngine?,
            ) {
                if (accept(chain)) return
                (platform as? X509ExtendedTrustManager)
                    ?.checkServerTrusted(chain, authType, engine)
                    ?: platform.checkServerTrusted(chain, authType)
            }

            override fun checkServerTrusted(
                chain: Array<out X509Certificate>?, authType: String?, socket: Socket?,
            ) {
                if (accept(chain)) return
                (platform as? X509ExtendedTrustManager)
                    ?.checkServerTrusted(chain, authType, socket)
                    ?: platform.checkServerTrusted(chain, authType)
            }

            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                if (accept(chain)) return
                platform.checkServerTrusted(chain, authType)
            }

            override fun checkClientTrusted(
                chain: Array<out X509Certificate>?, authType: String?, engine: SSLEngine?,
            ) = platform.checkClientTrusted(chain, authType)

            override fun checkClientTrusted(
                chain: Array<out X509Certificate>?, authType: String?, socket: Socket?,
            ) = platform.checkClientTrusted(chain, authType)

            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
                platform.checkClientTrusted(chain, authType)

            override fun getAcceptedIssuers(): Array<X509Certificate> = platform.acceptedIssuers
        }
        val ctx = SSLContext.getInstance("TLS")
        ctx.init(null, arrayOf<X509TrustManager>(tm), java.security.SecureRandom())
        return base.newBuilder()
            .sslSocketFactory(ctx.socketFactory, tm)
            .build()
    }

    /** The device's own trust store as an X509TrustManager (what OkHttp uses by default). */
    private fun platformTrustManager(): X509TrustManager {
        val factory = javax.net.ssl.TrustManagerFactory.getInstance(
            javax.net.ssl.TrustManagerFactory.getDefaultAlgorithm()
        )
        factory.init(null as java.security.KeyStore?)
        return factory.trustManagers.filterIsInstance<X509TrustManager>().first()
    }
}
