package cd.hermes.hermeslink

import android.content.Context
import android.util.Base64
import java.security.SecureRandom
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec

/**
 * Optional PIN lock over the app (PLAN.md: token in the Keystore **+ optional PIN**).
 *
 * The PIN is never stored. What is stored is a PBKDF2-HMAC-SHA256 hash with a per-install
 * random salt — a 4-6 digit PIN has a tiny keyspace, so the iteration count is what makes a
 * stolen hash expensive to invert, and the salt stops precomputation.
 *
 * This is a UI gate, not a second credential: the app token itself stays in the Keystore and
 * the PIN adds nothing to the wire protocol.
 */
object Pin {

    private const val ITERATIONS = 120_000
    private const val KEY_BITS = 256
    private const val SALT_BYTES = 16

    fun hash(pin: String, saltB64: String? = null): Pair<String, String> {
        val salt = if (saltB64 != null) {
            Base64.decode(saltB64, Base64.NO_WRAP)
        } else {
            ByteArray(SALT_BYTES).also { SecureRandom().nextBytes(it) }
        }
        val spec = PBEKeySpec(pin.toCharArray(), salt, ITERATIONS, KEY_BITS)
        val derived = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
            .generateSecret(spec).encoded
        spec.clearPassword()
        return Base64.encodeToString(derived, Base64.NO_WRAP) to
            Base64.encodeToString(salt, Base64.NO_WRAP)
    }

    fun verify(pin: String, hashB64: String, saltB64: String): Boolean {
        val (candidate, _) = hash(pin, saltB64)
        // constant-time-ish compare; the values are short so a plain compare is acceptable
        return candidate == hashB64
    }
}

/** SecureStore extensions for the PIN gate. */
class PinStore(private val store: SecureStore, context: Context) {

    private val prefs = context.getSharedPreferences("hermeslink_pin", Context.MODE_PRIVATE)

    val isEnabled: Boolean
        get() = prefs.contains(KEY_HASH) && prefs.contains(KEY_SALT)

    var failures: Int
        get() = prefs.getInt(KEY_FAILURES, 0)
        set(value) = prefs.edit().putInt(KEY_FAILURES, value).apply()

    /** Epoch millis before which unlock attempts are refused (after too many failures). */
    var lockedUntil: Long
        get() = prefs.getLong(KEY_LOCKED_UNTIL, 0L)
        set(value) = prefs.edit().putLong(KEY_LOCKED_UNTIL, value).apply()

    /**
     * Digits in the stored PIN, so the lock screen can submit by itself the moment the last digit
     * is typed. Only the LENGTH is kept — the PIN itself is never stored, only its hash.
     */
    val pinLength: Int?
        get() = prefs.getInt(KEY_LENGTH, 0).takeIf { it > 0 }

    fun setPin(pin: String) {
        val (hash, salt) = Pin.hash(pin)
        prefs.edit()
            .putString(KEY_HASH, hash)
            .putString(KEY_SALT, salt)
            .putInt(KEY_LENGTH, pin.length)
            .putInt(KEY_FAILURES, 0)
            .putLong(KEY_LOCKED_UNTIL, 0L)
            .apply()
    }

    fun clearPin() {
        prefs.edit().clear().apply()
    }

    fun check(pin: String): Result<Unit> {
        val hash = prefs.getString(KEY_HASH, null)
        val salt = prefs.getString(KEY_SALT, null)
        if (hash == null || salt == null) return Result.success(Unit) // no PIN configured
        val now = System.currentTimeMillis()
        if (now < lockedUntil) {
            val seconds = ((lockedUntil - now) / 1000).toInt() + 1
            return Result.failure(IllegalStateException("locked:$seconds"))
        }
        return if (Pin.verify(pin, hash, salt)) {
            failures = 0
            lockedUntil = 0
            Result.success(Unit)
        } else {
            failures += 1
            if (failures >= MAX_FAILURES) {
                lockedUntil = now + COOLDOWN_MS
                failures = 0
            }
            Result.failure(IllegalArgumentException("wrong pin (${MAX_FAILURES - failures} left)"))
        }
    }

    private companion object {
        const val KEY_HASH = "pin_hash"
        const val KEY_SALT = "pin_salt"
        const val KEY_FAILURES = "pin_failures"
        const val KEY_LOCKED_UNTIL = "pin_locked_until"
        const val KEY_LENGTH = "pin_length"
        const val MAX_FAILURES = 5
        const val COOLDOWN_MS = 30_000L
    }
}
