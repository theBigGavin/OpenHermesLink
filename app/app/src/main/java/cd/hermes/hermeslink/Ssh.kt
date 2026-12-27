package cd.hermes.hermeslink

import net.schmizz.sshj.transport.verification.PromiscuousVerifier
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.withContext
import net.schmizz.sshj.SSHClient
import net.schmizz.sshj.connection.channel.direct.Session
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.Socket
import java.net.SocketAddress

/**
 * One multiplexed raw TCP pipe carried by the App's single WebSocket.
 *
 * PLAN.md says App↔gateway is one WebSocket, so an SSH session does not open a second one. That
 * is not just tidiness: measured on device, a second concurrent WebSocket through the tunnel
 * regularly failed to complete its upgrade while the first stayed healthy — the "relay did not
 * open within 20000ms" failures stopped once the relay moved onto the socket that was already up.
 *
 * [Link] feeds bytes in via [push] and sends them out through the callback it was given.
 */
class MuxRelay(
    val id: Int,
    private val send: (String) -> Boolean,
) {

    private val inbound = Channel<ByteArray>(Channel.UNLIMITED)
    private var current: ByteArray = ByteArray(0)
    private var pos = 0

    @Volatile
    private var closed = false

    fun push(bytes: ByteArray) {
        android.util.Log.d("HermesLink", "relay↓ #$id ${bytes.size}B")
        if (!closed) inbound.trySend(bytes)
    }

    fun markClosed() {
        closed = true
        inbound.close()
    }

    fun sendBytes(bytes: ByteArray) {
        android.util.Log.d("HermesLink", "relay↑ #$id ${bytes.size}B")
        if (closed) throw java.io.IOException("relay pipe is closed")
        val payload = android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP)
        if (!send("{\"op\":\"relay.data\",\"id\":$id,\"data\":\"$payload\"}")) {
            throw java.io.IOException("app socket is not connected")
        }
    }

    fun shutdown() {
        if (closed) return
        markClosed()
        send("{\"op\":\"relay.close\",\"id\":$id}")
    }

    /** Blocking byte read; `-1` on EOF. */
    fun read(b: ByteArray, off: Int, len: Int): Int {
        if (len == 0) return 0
        while (pos >= current.size) {
            val chunk = try {
                kotlinx.coroutines.runBlocking { inbound.receive() }
            } catch (e: Exception) {
                return -1
            }
            if (chunk.isEmpty()) return -1
            current = chunk
            pos = 0
        }
        val take = minOf(len, current.size - pos)
        System.arraycopy(current, pos, b, off, take)
        pos += take
        return take
    }
}

/** A `java.net.Socket` whose bytes ride the App's WebSocket through [MuxRelay]. */
class RelaySocket(private val relay: MuxRelay) : Socket() {

    private val input = object : InputStream() {
        override fun read(): Int {
            val one = ByteArray(1)
            return if (relay.read(one, 0, 1) == -1) -1 else one[0].toInt() and 0xFF
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int = relay.read(b, off, len)
    }

    private val output = object : OutputStream() {
        override fun write(b: Int) = write(byteArrayOf(b.toByte()), 0, 1)

        override fun write(b: ByteArray, off: Int, len: Int) =
            relay.sendBytes(b.copyOfRange(off, off + len))

        override fun flush() {}
    }

    override fun getInputStream(): InputStream = input
    override fun getOutputStream(): OutputStream = output
    override fun close() = relay.shutdown()
    override fun isConnected(): Boolean = true
    override fun shutdownInput() {}
    override fun shutdownOutput() {}
    override fun setTcpNoDelay(on: Boolean) {}
    override fun setSoTimeout(timeout: Int) {}
    override fun getLocalAddress(): InetAddress = InetAddress.getLoopbackAddress()
    override fun getInetAddress(): InetAddress = InetAddress.getLoopbackAddress()
    override fun getPort(): Int = 22
    override fun connect(endpoint: SocketAddress?, timeout: Int) {}
}

/** Always hands out the same, already-wired socket — [Link] opens the pipe. */
class SingleSocketFactory(private val socket: Socket) : javax.net.SocketFactory() {
    override fun createSocket(): Socket = socket
    override fun createSocket(host: String?, port: Int): Socket = socket
    override fun createSocket(host: String?, port: Int, localHost: InetAddress?, localPort: Int): Socket = socket
    override fun createSocket(host: InetAddress?, port: Int): Socket = socket
    override fun createSocket(
        address: InetAddress?, port: Int,
        localAddress: InetAddress?, localPort: Int,
    ): Socket = socket
}

private var jceReady = false

/**
 * sshj's algorithms must come from a provider this runtime actually has.
 *
 * Android's platform provider is called "BC" but is stripped: no X25519, no plain SHA-256 lookup
 * through sshj, no EdDSA. Bundle BouncyCastle cannot be renamed (the provider class is final), so
 * the JCA default providers (Conscrypt/AndroidOpenSSL) are used and curve25519 is dropped from the
 * offered key exchange.
 */
fun prepareJce() {
    if (jceReady) return
    synchronized(SshTerminal::class.java) {
        if (jceReady) return
        net.schmizz.sshj.common.SecurityUtils.setSecurityProvider(null)
        net.schmizz.sshj.common.SecurityUtils.setRegisterBouncyCastle(false)
        jceReady = true
    }
}

/**
 * Decode an OpenSSH-format private key (`ssh-keygen` output) into a JCA [java.security.KeyPair].
 *
 * sshj's own `OpenSSHKeyFile` hands the blob to bcpkix's PEMParser, which answers
 * "unrecognised object: OPENSSH PRIVATE KEY" on this runtime, so the openssh-key-v1 blob is parsed
 * with BouncyCastle's lightweight API instead.
 *
 * RSA works; ed25519 is rejected with an explicit message because Android has no JCA EdDSA.
 */
fun parseOpenSshPrivateKey(pem: String): java.security.KeyPair {
    val body = pem.lineSequence().filterNot { it.contains("-----") }.joinToString("").trim()
    if (body.isEmpty()) throw IllegalArgumentException("empty private key")
    val blob = android.util.Base64.decode(body, android.util.Base64.NO_WRAP)
    val parameter = org.bouncycastle.crypto.util.OpenSSHPrivateKeyUtil.parsePrivateKeyBlob(blob)
    return when (parameter) {
        is org.bouncycastle.crypto.params.RSAPrivateCrtKeyParameters -> {
            // Android's RSA provider refuses to sign with a plain (n, d) key
            // ("RSA routines:OPENSSL_internal:VALUE_MISSING"); it needs the full CRT form. BC
            // keeps dP/dQ/qInv private, but its PKCS#1 encoding exposes all of them.
            val pkcs1 = org.bouncycastle.asn1.pkcs.RSAPrivateKey.getInstance(
                org.bouncycastle.crypto.util.PrivateKeyInfoFactory
                    .createPrivateKeyInfo(parameter)
                    .parsePrivateKey()
            )
            val spec = java.security.spec.RSAPrivateCrtKeySpec(
                pkcs1.modulus, pkcs1.publicExponent, pkcs1.privateExponent,
                pkcs1.prime1, pkcs1.prime2, pkcs1.exponent1, pkcs1.exponent2, pkcs1.coefficient,
            )
            val pubSpec = java.security.spec.RSAPublicKeySpec(pkcs1.modulus, pkcs1.publicExponent)
            val factory = java.security.KeyFactory.getInstance("RSA")
            java.security.KeyPair(factory.generatePublic(pubSpec), factory.generatePrivate(spec))
        }

        is org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters -> throw IllegalArgumentException(
            "ed25519 keys are not supported on this device (no JCA EdDSA support); " +
                "use an RSA key (ssh-keygen -t rsa)"
        )

        else -> throw IllegalArgumentException(
            "unsupported key type: ${parameter.javaClass.simpleName}; use an RSA key"
        )
    }
}

/**
 * One SSH shell over the multiplexed relay. The private key lives in [SecureStore] (Android
 * Keystore backed) and is never transmitted — only the encrypted SSH session crosses the link.
 */
class SshTerminal(private val store: SecureStore) {

    private var ssh: SSHClient? = null
    private var session: Session? = null
    private var shell: Session.Shell? = null
    private var relay: MuxRelay? = null

    /**
     * Every byte we send to the remote goes through here, on one dedicated thread.
     *
     * sshj writes straight to the socket, and Android forbids socket writes on the main thread:
     * the keystroke callback runs on the UI thread, so the first write threw
     * NetworkOnMainThreadException. Worse, it threw *inside* the transport's encoder, leaving the
     * shared buffer with a negative position — every later write then died with
     * `ArrayIndexOutOfBoundsException: length=256; index=-5` and the session stayed alive but
     * deaf for the rest of its life (measured: a real key press produced no echo at all).
     *
     * A single ordered queue also matches SSH semantics: resize and keystrokes must reach the
     * server in the order the user made them.
     */
    private val ioQueue = java.util.concurrent.LinkedBlockingQueue<() -> Unit>()
    private val ioThread = Thread({
        while (true) {
            val task = try {
                ioQueue.take()
            } catch (_: InterruptedException) {
                return@Thread
            }
            try {
                task()
            } catch (e: Exception) {
                android.util.Log.w("HermesLink", "ssh io failed", e)
            }
        }
    }, "hermeslink-ssh-io").apply { isDaemon = true; start() }

    /**
     * @param onOutput raw bytes from the shell, handed straight to the VT emulator (termlib) —
     *   the app no longer parses terminal output itself.
     */
    suspend fun connect(
        target: String,
        user: String,
        plainPrompt: Boolean = false,
        columns: Int = 200,
        rows: Int = 50,
        /** See [SshHost.viaGateway]: false dials the host directly from this device. */
        viaGateway: Boolean = true,
        onOutput: (ByteArray) -> Unit,
    ): Unit = withContext(Dispatchers.IO) {
        val pem = store.sshPrivateKey
        if (pem.isBlank()) throw IllegalStateException("no SSH private key stored")

        val pipe = if (viaGateway) {
            Link.openRelay(target) ?: throw IllegalStateException(
                "app link is not connected — reconnect first"
            )
        } else null
        relay = pipe

        prepareJce()
        // Curve25519 is filtered out: sshj advertises it, but this runtime has no X25519 and the
        // handshake dies with "no such algorithm: X25519 for provider BC".
        val config = net.schmizz.sshj.DefaultConfig()
        config.keyExchangeFactories = config.keyExchangeFactories.filterNot {
            it.name.contains("curve25519", ignoreCase = true) ||
                it.javaClass.simpleName.contains("Curve25519", ignoreCase = true)
        }
        val client = SSHClient(config)
        // sshj does the cryptography; the gateway only relays bytes. Host keys are accepted on
        // first contact — a pinning UI does not exist yet, and saying otherwise would be false.
        client.addHostKeyVerifier(PromiscuousVerifier())
        if (pipe != null) client.setSocketFactory(SingleSocketFactory(RelaySocket(pipe)))
        client.setConnectTimeout(90_000)
        // sshj aborts slower operations with "Timeout expired: 30000 MILLISECONDS" and reports it
        // as "Exhausted available authentication methods" — misleading: nothing failed, it was
        // still in flight.
        client.setTimeout(120)
        // setTimeout() only sets SO_TIMEOUT on the socket, and this socket has no real timer.
        // The values that actually abort sshj's own promises (transport init, auth) live on the
        // Transport: 30s there is what produced "Timeout expired: 30000 MILLISECONDS".
        (client.transport as? net.schmizz.sshj.transport.TransportImpl)?.setTimeoutMs(120_000)
        val (host, portText) = target.split(":").let { it[0] to (it.getOrNull(1) ?: "22") }
        client.connect(host, portText.toInt())

        val keyPair = parseOpenSshPrivateKey(pem)
        android.util.Log.i(
            "HermesLink",
            "ssh key parsed: ${keyPair.private.algorithm} ${keyPair.private.encoded?.size ?: 0} bytes"
        )
        try {
            client.authPublickey(user, client.loadKeys(keyPair))
        } catch (e: Exception) {
            android.util.Log.e("HermesLink", "ssh auth failed", e)
            throw e
        }

        val sess = client.startSession()
        sess.allocatePTY("xterm", columns, rows, 0, 0, emptyMap())
        val sh = sess.startShell()
        ssh = client
        session = sess
        shell = sh

        if (plainPrompt) {
            // Fancy prompts (p10k/agnoster) draw Nerd Font icons this view has no glyphs for and
            // repaint the line on every keystroke. zsh reads PROMPT/PS1, bash reads PS1.
            // Clearing the hook arrays is the part that actually works: p10k repaints its
            // prompt from precmd, so setting PROMPT alone was silently overridden (measured —
            // the icons came straight back). With the hooks gone the prompt stays plain text.
            send(
                "export TERM=xterm; " +
                    "PS1='\\u@\\h:\\w\\$ '; PROMPT='%n@%m:%~%# '; RPROMPT=''; " +
                    "precmd_functions=(); preexec_functions=(); chpwd_functions=(); " +
                    "unset PROMPT_COMMAND; clear\n"
            )
        }

        kotlin.concurrent.thread(isDaemon = true) {
            val buf = ByteArray(8192)
            try {
                while (true) {
                    val n = sh.inputStream.read(buf)
                    if (n <= 0) break
                    // Straight into the VT emulator; the app no longer parses terminal output.
                    onOutput(buf.copyOf(n))
                }
            } catch (_: Exception) {
            }
        }
    }

    fun send(text: String) = sendBytes(text.toByteArray())

    /** Raw keystrokes from the terminal widget. Never blocks the caller (usually the UI thread). */
    fun sendBytes(bytes: ByteArray) {
        if (shell == null) return
        val copy = bytes.copyOf()
        ioQueue.offer {
            val out = shell?.outputStream ?: return@offer
            out.write(copy)
            out.flush()
        }
    }

    /** Keep the remote PTY the same size as the visible terminal. Also network I/O, also queued. */
    fun resize(columns: Int, rows: Int, widthPixels: Int, heightPixels: Int) {
        if (shell == null) return
        ioQueue.offer {
            shell?.changeWindowDimensions(columns, rows, widthPixels, heightPixels)
        }
    }

    fun disconnect() {
        try {
            shell?.close()
            session?.close()
            ssh?.disconnect()
        } catch (_: Exception) {
        }
        relay?.shutdown()
        shell = null
        session = null
        ssh = null
        relay = null
    }
}
