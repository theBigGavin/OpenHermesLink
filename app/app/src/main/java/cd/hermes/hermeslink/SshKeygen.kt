package cd.hermes.hermeslink

import java.security.KeyPairGenerator
import java.security.interfaces.RSAPrivateCrtKey
import java.security.interfaces.RSAPublicKey
import org.bouncycastle.crypto.params.RSAPrivateCrtKeyParameters
import org.bouncycastle.crypto.util.OpenSSHPrivateKeyUtil
import org.bouncycastle.crypto.util.OpenSSHPublicKeyUtil

/**
 * On-device key generation.
 *
 * The terminal used to demand that a private key be pasted from somewhere else, which quietly
 * assumed the user already had one on the phone (they do not — a phone is not where ssh-keygen
 * lives). This mints a pair on the device and hands back the **public** half in `authorized_keys`
 * form, so the only thing that ever has to move between devices is the line you are supposed to
 * publish.
 *
 * RSA only: the parser in [parseOpenSshPrivateKey] rejects ed25519 with an explicit message because
 * Android has no JCA EdDSA, and generating a key the app cannot then use would be a trap.
 *
 * Unencrypted OpenSSH format (`ciphername=none`) — the same shape `ssh-keygen -N ""` writes. The
 * private key is stored in the Keystore-backed SecureStore; a second passphrase would sit in the
 * same place as the file it protects.
 */
object SshKeygen {

    data class Generated(val privatePem: String, val publicLine: String)

    fun generate(bits: Int = 3072): Generated {
        val generator = KeyPairGenerator.getInstance("RSA")
        generator.initialize(bits)
        val pair = generator.generateKeyPair()
        val priv = pair.private as RSAPrivateCrtKey
        val pub = pair.public as RSAPublicKey

        val params = RSAPrivateCrtKeyParameters(
            priv.modulus, priv.publicExponent, priv.privateExponent,
            priv.primeP, priv.primeQ, priv.primeExponentP, priv.primeExponentQ, priv.crtCoefficient,
        )
        val blob = OpenSSHPrivateKeyUtil.encodePrivateKey(params)
        val privatePem = buildString {
            append("-----BEGIN OPENSSH PRIVATE KEY-----\n")
            append(android.util.Base64.encodeToString(blob, android.util.Base64.NO_WRAP).chunked(70).joinToString("\n"))
            append("\n-----END OPENSSH PRIVATE KEY-----\n")
        }

        val publicBlob = OpenSSHPublicKeyUtil.encodePublicKey(
            org.bouncycastle.crypto.params.RSAKeyParameters(false, pub.modulus, pub.publicExponent)
        )
        val publicLine = "ssh-rsa " +
            android.util.Base64.encodeToString(publicBlob, android.util.Base64.NO_WRAP) +
            " hermeslink@android"

        return Generated(privatePem, publicLine)
    }

    /** Short fingerprint for the UI: SHA-256 of the blob, the way ssh-keygen shows it. */
    fun fingerprint(publicLine: String): String {
        val blob = runCatching {
            android.util.Base64.decode(publicLine.split(" ").getOrElse(1) { "" }, android.util.Base64.NO_WRAP)
        }.getOrNull() ?: return ""
        val digest = java.security.MessageDigest.getInstance("SHA-256").digest(blob)
        return "SHA256:" + android.util.Base64.encodeToString(digest, android.util.Base64.NO_WRAP)
            .trimEnd('=')
    }

    /** True when the text looks like a private key we can actually parse. */
    fun looksUsable(pem: String): Boolean = runCatching {
        parseOpenSshPrivateKey(pem)
        true
    }.getOrDefault(false)
}
