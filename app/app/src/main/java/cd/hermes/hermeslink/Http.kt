package cd.hermes.hermeslink

import okhttp3.Dns
import okhttp3.OkHttpClient
import java.net.Inet4Address
import java.net.InetAddress

/**
 * Shared HTTP setup for every client in the app.
 *
 * The device has no working IPv6 route (measured: connections to Cloudflare's
 * `2606:4700:...` addresses fail with ConnectException while the IPv4 ones succeed), but
 * `gateway.example.com` publishes both. OkHttp tries the addresses in DNS order, so every request
 * could burn its connect timeout on AAAA first — that is what produced the 15-20s "relay did not
 * open" stalls and the random reconnect loops.
 *
 * Resolving to IPv4 first (falling back to the full list only when there is no A record) makes
 * connects fast and predictable.
 */
object Http {

    val ipv4First: Dns = object : Dns {
        override fun lookup(hostname: String): List<InetAddress> {
            val all = Dns.SYSTEM.lookup(hostname)
            val v4 = all.filterIsInstance<Inet4Address>()
            if (v4.isNotEmpty() && v4.size != all.size) {
                android.util.Log.d("HermesLink", "dns $hostname -> ${v4.size} IPv4 (dropped ${all.size - v4.size} IPv6)")
            }
            return if (v4.isNotEmpty()) v4 else all
        }
    }

    /** A client for long-lived WebSockets: no client pings, server heartbeat keeps it alive. */
    fun webSocket(readTimeoutSeconds: Long): OkHttpClient =
        OkHttpClient.Builder()
            .dns(ipv4First)
            .connectTimeout(15, java.util.concurrent.TimeUnit.SECONDS)
            .readTimeout(readTimeoutSeconds, java.util.concurrent.TimeUnit.SECONDS)
            .pingInterval(0, java.util.concurrent.TimeUnit.SECONDS)
            .build()

    /** A client for plain REST calls. */
    fun rest(): OkHttpClient =
        OkHttpClient.Builder()
            .dns(ipv4First)
            .connectTimeout(15, java.util.concurrent.TimeUnit.SECONDS)
            .readTimeout(30, java.util.concurrent.TimeUnit.SECONDS)
            .build()
}
