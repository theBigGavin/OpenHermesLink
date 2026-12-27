package cd.hermes.hermeslink

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * The node token is the only credential this app holds. It lives in
 * EncryptedSharedPreferences, which puts the key in the Android Keystore — the value never
 * touches plain prefs and is not backed up (`allowBackup=false`).
 *
 * Optional PIN lock (PLAN.md §App 认证) is not implemented yet: it is a UI gate over this
 * store, not a different storage mechanism.
 */
class SecureStore(context: Context) {

    private val prefs: SharedPreferences = run {
        val masterKey = MasterKey.Builder(context)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        EncryptedSharedPreferences.create(
            context,
            "hermeslink_secure",
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }

    var server: String
        // No baked-in gateway (R5: 私有默认值剥离). Shipping with the owner's hostname meant a stranger's
        // install silently pointed at his server; an empty value routes a fresh install to Settings,
        // which is the first-run screen, and the address comes from the user or from a pairing code.
        get() = prefs.getString(KEY_SERVER, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SERVER, value.trim()).apply()

    /**
     * Optional direct endpoint (e.g. http://127.0.0.1:50191). Tried before [server]: the
     * Cloudflare tunnel can egress overseas and measured 3-20 s per request from a phone-side
     * host, while the direct address answers in ~20 ms.
     */
    var directServer: String
        get() = prefs.getString(KEY_DIRECT, "") ?: ""
        set(value) = prefs.edit().putString(KEY_DIRECT, value.trim()).apply()

    /**
     * Every address the **server** says it can be reached on, most preferred first.
     *
     * Separate from [directServer], which is the address a human typed: that one stays a manual
     * override (it is deliberate), and the server list is refreshed on every start behind it. Written
     * as newline-separated text rather than JSON so a half-written pref can never crash the parser.
     */
    var directServers: List<String>
        get() = (prefs.getString(KEY_DIRECT_LIST, "") ?: "")
            .split("\n").map { it.trim() }.filter { it.isNotBlank() }
        set(value) = prefs.edit()
            .putString(KEY_DIRECT_LIST, value.map { it.trim().trimEnd('/') }.filter { it.isNotBlank() }.joinToString("\n"))
            .apply()

    /**
     * Quiet hours for message notifications. Approvals are never silenced: an approval is a blocked
     * node, and muting the one message that stops all work is the wrong kind of quiet.
     */
    var quietEnabled: Boolean
        get() = prefs.getBoolean(KEY_QUIET_ON, false)
        set(value) = prefs.edit().putBoolean(KEY_QUIET_ON, value).apply()

    /** Window start as "HH:mm". Invalid text is ignored at notification time, never crashes. */
    var quietFrom: String
        get() = prefs.getString(KEY_QUIET_FROM, "22:00") ?: "22:00"
        set(value) = prefs.edit().putString(KEY_QUIET_FROM, value.trim()).apply()

    var quietTo: String
        get() = prefs.getString(KEY_QUIET_TO, "07:00") ?: "07:00"
        set(value) = prefs.edit().putString(KEY_QUIET_TO, value.trim()).apply()

    /**
     * The endpoint this install dialled last time — a *hint*, never a source of truth.
     *
     * Probing four candidates before the first dial cost 1–2 s of cold start (measured: 3519 ms
     * against a 2500 ms budget in `device_cold_start_long_chat`), and the user waits for a screen
     * that the old address would have produced instantly. So: dial the last known good address
     * immediately, re-probe in the background for the next start. Cleared whenever a dial fails.
     */
    /**
     * 网关注明的维护 agent（`/api/v1/manifest` 的 `maintenance_node`）。
     *
     * 诊断日志、运行报告这类"只该有一份"的东西发给它。以前客户端自己挑收件人，结果发进了
     * 一条不相干的聊天（2026-10-31 owner："诊断日志是乱发的"）。
     */
    var maintenanceNode: String
        get() = prefs.getString(KEY_MAINT_NODE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_MAINT_NODE, value.trim()).apply()

    /**
     * 网关注明的收藏夹会话坐标（`/api/v1/manifest` 的 `favorites`，M-441）。
     *
     * 为什么要落盘：收藏夹是一条无节点、不接 LLM 的本地会话。它的「是不是收藏夹」原本只从
     * `/api/v1/contacts` 的 `favorites` 标志得知，而那条 REST 在界面渲染**之后**才到 —— 冷启动
     * 第一帧会把它当普通会话画上模型状态浮层与合成 node id（A-502 门禁实测：深链进收藏夹后约
     * 1.5s 内屏幕是 `Unknown — send /model to see` + `favorites · _favorites`，约 3s 才纠正）。
     * 坐标来自清单（两端不硬编码保留 node id 的设计真源），存下来后冷启动第一帧即可判真伪。
     */
    var favoritesNode: String
        get() = prefs.getString(KEY_FAV_NODE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_FAV_NODE, value.trim()).apply()

    var favoritesProfile: String
        get() = prefs.getString(KEY_FAV_PROFILE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_FAV_PROFILE, value.trim()).apply()

    var favoritesTitle: String
        get() = prefs.getString(KEY_FAV_TITLE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_FAV_TITLE, value.trim()).apply()

    var lastEndpoint: String
        get() = prefs.getString(KEY_LAST_ENDPOINT, "") ?: ""
        set(value) = prefs.edit().putString(KEY_LAST_ENDPOINT, value.trim()).apply()

    /** SHA-256 (base64) of the direct listener's certificate. Rotating it is a settings change. */
    var directPin: String
        get() = prefs.getString(KEY_DIRECT_PIN, "") ?: ""
        set(value) = prefs.edit().putString(KEY_DIRECT_PIN, value.trim()).apply()

    /**
     * Every fingerprint the gateway broadcasts for direct dialling (`cert_pins`), most trusted first.
     *
     * The single [directPin] predates the array and stays readable: [EndpointPolicy.mergeStoredPins]
     * folds it into every read, so an install that only ever wrote the old key keeps trusting the
     * certificate it already trusted, and a write here mirrors the first entry back into the old key
     * so the settings row and the WebView pin-check see the rotated value too.
     */
    var directPins: List<String>
        get() = EndpointPolicy.mergeStoredPins(
            (prefs.getString(KEY_DIRECT_PINS, "") ?: "").split("\n").map { it.trim() }.filter { it.isNotBlank() },
            directPin,
        )
        set(value) {
            val clean = value.map { it.trim() }.filter { it.isNotBlank() }.distinct()
            prefs.edit()
                .putString(KEY_DIRECT_PINS, clean.joinToString("\n"))
                .putString(KEY_DIRECT_PIN, clean.firstOrNull().orEmpty())
                .apply()
        }

    var token: String
        get() = prefs.getString(KEY_TOKEN, "") ?: ""
        set(value) = prefs.edit().putString(KEY_TOKEN, value.trim()).apply()

    /**
     * v0.3 §1: this install's own device identity, issued by pairing.
     *
     * Separate from [token] on purpose. The shared token identifies "someone who paired once";
     * these identify *this phone*, so one device can be signed out without touching the others.
     * The secret stays in this Keystore-backed store and is never printed, logged or sent as a
     * header — the socket proves possession with an HMAC instead.
     */
    var deviceId: String
        get() = prefs.getString(KEY_DEVICE_ID, "") ?: ""
        set(value) = prefs.edit().putString(KEY_DEVICE_ID, value.trim()).apply()

    var deviceSecret: String
        get() = prefs.getString(KEY_DEVICE_SECRET, "") ?: ""
        set(value) = prefs.edit().putString(KEY_DEVICE_SECRET, value.trim()).apply()

    /**
     * What REST sends as `Bearer`. Device credentials when this install has them, the shared
     * token otherwise — a phone paired before v0.3 keeps working until it re-pairs.
     */
    val authToken: String
        get() = if (deviceId.isNotBlank() && deviceSecret.isNotBlank()) "$deviceId.$deviceSecret" else token

    /** Forget the device identity (the shared token stays, so the app still works as legacy). */
    fun clearDevice() {
        prefs.edit().remove(KEY_DEVICE_ID).remove(KEY_DEVICE_SECRET).apply()
    }

    /** PEM private key for SSH. Kept in the same Keystore-backed store as the app token. */
    var sshPrivateKey: String
        get() = prefs.getString(KEY_SSH_KEY, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SSH_KEY, value.trim()).apply()

    var sshUser: String
        get() = prefs.getString(KEY_SSH_USER, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SSH_USER, value.trim()).apply()

    /** Saved SSH destinations, as JSON. Empty means "nothing saved yet". */
    var sshHosts: String
        get() = prefs.getString(KEY_SSH_HOSTS, "[]").orEmpty()
        set(value) = prefs.edit().putString(KEY_SSH_HOSTS, value).apply()

    /** The public half of the key we generated, kept for the "copy" action. */
    var sshPublicKey: String
        get() = prefs.getString(KEY_SSH_PUBLIC, "").orEmpty()
        set(value) = prefs.edit().putString(KEY_SSH_PUBLIC, value).apply()

    var sshTarget: String
        get() = prefs.getString(KEY_SSH_TARGET, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SSH_TARGET, value.trim()).apply()

    /**
     * Hidden engineering mode (owner request): 7 taps on the version line reveal it. Persisted so
     * the owner does not re-tap after every update; default off so a normal install never sees the
     * debug channel.
     */
    var engMode: Boolean
        get() = prefs.getBoolean(KEY_ENG_MODE, false)
        set(value) = prefs.edit().putBoolean(KEY_ENG_MODE, value).apply()

    /** Highest seq the user has seen in a chat, so the list can show an unread badge. */
    fun readSeq(profile: String): Long = prefs.getLong("read_seq_$profile", 0L)

    fun setReadSeq(profile: String, seq: Long) {
        if (seq > readSeq(profile)) prefs.edit().putLong("read_seq_$profile", seq).apply()
    }

    /** Pinned chats, by profile (report P1-4). Pinned rows stay at the top of the list. */
    fun pinnedProfiles(): Set<String> = prefs.getStringSet(KEY_PINNED, emptySet()) ?: emptySet()

    fun setPinned(profile: String, pinned: Boolean) {
        val next = pinnedProfiles().toMutableSet()
        if (pinned) next.add(profile) else next.remove(profile)
        prefs.edit().putStringSet(KEY_PINNED, next).apply()
    }

    /** Muted chats, by profile: messages still arrive and count, they just do not ring. */
    fun mutedProfiles(): Set<String> = prefs.getStringSet(KEY_MUTED, emptySet()) ?: emptySet()

    /**
     * Node chip order, as the owner arranged it (Settings → node list editor, 2026-11-01).
     *
     * Stored as one line of `node1\nnode2\n...`: SharedPreferences' StringSet has no order, and the
     * whole point here IS the order. A node missing from this list keeps its automatic position,
     * so a new machine appears without wiping what the owner arranged.
     */
    fun nodeOrder(): List<String> =
        prefs.getString(KEY_NODE_ORDER, "").orEmpty().split('\n').filter { it.isNotBlank() }

    fun setNodeOrder(nodes: List<String>) {
        prefs.edit().putString(KEY_NODE_ORDER, nodes.joinToString("\n")).apply()
    }

    /** Nodes pinned to the front of the chip strip, independent of the drag order. */
    fun pinnedNodes(): Set<String> = prefs.getStringSet(KEY_NODE_PINNED, emptySet()) ?: emptySet()

    fun setNodePinned(node: String, pinned: Boolean) {
        val next = pinnedNodes().toMutableSet()
        if (pinned) next.add(node) else next.remove(node)
        prefs.edit().putStringSet(KEY_NODE_PINNED, next).apply()
    }

    fun setMuted(profile: String, muted: Boolean) {
        val next = mutedProfiles().toMutableSet()
        if (muted) next.add(profile) else next.remove(profile)
        prefs.edit().putStringSet(KEY_MUTED, next).apply()
    }

    /**
     * Send-throttle (the "60s undo window", recall spec item 3).
     *
     * `0` disables the window entirely — a send POSTs to the gateway immediately and the
     * bubble carries no countdown. Any positive value buffers the message for that many
     * seconds before the real POST, during which it can still be withdrawn. It is capped at
     * [MAX_SEND_GRACE_MS] because the value is user-editable and a large one silently turns
     * the chat into a draft queue.
     */
    var sendGraceSeconds: Int
        get() = prefs.getInt(KEY_SEND_GRACE, DEFAULT_SEND_GRACE_SECONDS).coerceIn(0, MAX_SEND_GRACE_SECONDS)
        set(value) = prefs.edit().putInt(KEY_SEND_GRACE, value.coerceIn(0, MAX_SEND_GRACE_SECONDS)).apply()

    /** True when the undo window is on; the UI hides the countdown row entirely when it is not. */
    val sendGraceEnabled: Boolean
        get() = sendGraceSeconds > 0

    /**
     * Stable per-install id. The gateway uses it to skip this device when echoing a message
     * back to the user's own devices — the phone that pressed send must not receive itself.
     * Generated once and persisted, so restarts keep the same identity.
     */
    val clientId: String
        get() = prefs.getString(KEY_CLIENT_ID, null) ?: java.util.UUID.randomUUID().toString().also {
            prefs.edit().putString(KEY_CLIENT_ID, it).apply()
        }

    var lastNode: String
        get() = prefs.getString(KEY_LAST_NODE, "") ?: ""
        set(value) = prefs.edit().putString(KEY_LAST_NODE, value).apply()

    val isConfigured: Boolean
        // A paired device holds device credentials; the shared app token is legacy and is being
        // retired (the gateway no longer hands it out). Requiring it here made a fresh install
        // look unconfigured the moment pairing stopped returning one.
        get() = server.isNotBlank() && authToken.isNotBlank()

    internal companion object {
        const val KEY_ENG_MODE = "eng_mode"
        const val KEY_SERVER = "server"
        const val KEY_TOKEN = "app_token"
        const val KEY_DEVICE_ID = "device_id"
        const val KEY_DEVICE_SECRET = "device_secret"
        const val KEY_DIRECT = "direct_server"
        const val KEY_DIRECT_PIN = "direct_pin"
        const val KEY_DIRECT_PINS = "direct_pins"
        const val KEY_DIRECT_LIST = "direct_list"
        const val KEY_LAST_ENDPOINT = "last_endpoint"
        const val KEY_MAINT_NODE = "maintenance_node"
        const val KEY_FAV_NODE = "favorites_node"
        const val KEY_FAV_PROFILE = "favorites_profile"
        const val KEY_FAV_TITLE = "favorites_title"
        const val KEY_QUIET_ON = "quiet_enabled"
        const val KEY_QUIET_FROM = "quiet_from"
        const val KEY_QUIET_TO = "quiet_to"
        const val KEY_LAST_NODE = "last_node"
        const val KEY_PINNED = "pinned_profiles"
        // Node chip order / pins (owner, 2026-11-01: "node 列表要能拖动排序、能置顶").
        const val KEY_NODE_ORDER = "node_order"
        const val KEY_NODE_PINNED = "node_pinned"
        const val KEY_MUTED = "muted_profiles"
        const val KEY_SSH_KEY = "ssh_private_key"
        const val KEY_SSH_USER = "ssh_user"
        const val KEY_SSH_TARGET = "ssh_target"
        const val KEY_SSH_HOSTS = "ssh_hosts"
        const val KEY_SSH_PUBLIC = "ssh_public"
        const val KEY_SEND_GRACE = "send_grace_seconds"
        const val KEY_CLIENT_ID = "client_id"

        /**
         * What the user gets without touching the setting: a ten-second undo window.
         *
         * Was 60s. The window is charged to every message as latency (report §8-① / P0-6), so
         * the default is now the Gmail undo-send window; 15-600s stays selectable.
         */
        const val DEFAULT_SEND_GRACE_SECONDS = 10

        /** 10 minutes. Past this the chat stops feeling like a chat. */
        const val MAX_SEND_GRACE_SECONDS = 600
    }
}
