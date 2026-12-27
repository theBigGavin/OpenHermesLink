package cd.hermes.hermeslink

import android.app.Notification
import android.graphics.BitmapFactory
import android.app.NotificationChannel
import android.util.Log
import android.app.NotificationManager
import android.app.PendingIntent
import org.json.JSONObject
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput

/**
 * Every notification surface the app has.
 *
 * Two channels, both local: a low-importance "connected" notification owned by
 * [ChatLinkService] (WeChat-style persistent row, so the user can see the link is alive), and a
 * high-importance "messages" channel for agent replies.
 *
 * **No third-party push, by design.** FCM would put message metadata on someone else's servers,
 * and there is no GMS-free push transport on Android — so the only honest path to "the phone
 * tells me the agent answered" is our own WebSocket held open by a foreground service. Everything
 * here is a local NotificationManager call; nothing leaves the device.
 */
object Notify {

    const val CHANNEL_CONNECTION = "connection"

    /**
     * 设置页「通知预览」用：用真实 builder 发一条样例通知。
     *
     * 存在的意义是让图标/权限问题**不用等人发消息就能自查** —— 通知长什么样、有没有图标、
     * 是不是被系统静音，都在这条里一眼看到。
     */
    fun postSample(ctx: Context) {
        ensureChannels(ctx)
        val id = NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
            .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
            .setContentTitle(ctx.getString(R.string.app_name))
            .setContentText("通知预览：如果这里没有图标，就是资源或权限的问题。")
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .build()
        NotificationManagerCompat.from(ctx).notify(9001, id)
    }

    const val CHANNEL_MESSAGES = "messages"
    const val ID_CONNECTION = 1
    private const val GROUP_MESSAGES = "hermeslink.messages"
    private const val ID_SUMMARY = 1_999

    /**
     * Inside the owner's quiet hours, message notifications stay silent.
     *
     * Approvals bypass this on purpose — see [SecureStore.quietEnabled]. A malformed window is
     * treated as "no window": a typo in Settings must never mute the phone forever.
     */
    private fun quietNow(ctx: Context, profile: String = ""): Boolean {
        val store = SecureStore(ctx)
        // Every decision leaves a line — including "the switch is off". The early `return false`
        // that used to sit above this log meant the *only* receipt was "quiet is on": with the
        // switch off, "no notification" and "the rule never ran" left an identical (empty) log, so
        // the device gate could not tell which state it was in and drove the toggle blind
        // (measured 2026-11-03: device_notification_quiet 4/6, the off direction flipped back on).
        val minute = java.util.Calendar.getInstance().let {
            it.get(java.util.Calendar.HOUR_OF_DAY) * 60 + it.get(java.util.Calendar.MINUTE)
        }
        // One ruling, computed by the pure function the JVM tests cover — this method only reads
        // the clock and the store. A malformed window is "no window": a typo in Settings must never
        // mute the phone forever.
        val decision = QuietHours.decide(store.quietEnabled, store.quietFrom, store.quietTo, minute)
        val valid = decision.valid
        val active = decision.active
        Log.i("HermesLink", "quiet window: enabled=${store.quietEnabled} valid=$valid " +
            "from=${store.quietFrom} to=${store.quietTo} now=${QuietHours.format(minute)} " +
            "active=$active profile=$profile")
        return active
    }

    /** Why a message did not become a notification. Read by the device gates, and by anyone
     *  debugging "why did my phone stay silent" — the shade alone cannot say which gate stopped it. */
    private fun logSkip(why: String, node: String, profile: String, seq: Long) {
        Log.i("HermesLink", "notify: skipped ($why) node=$node profile=$profile seq=$seq")
    }

    /**
     * One collapsing row per group, so five chats do not become five separate banners.
     *
     * It is posted with `GROUP_ALERT_CHILDREN` on the children: the summary itself never buzzes, it
     * only holds the stack together.
     */
    
/**
 * 通知右侧的产品图标。
 *
 * 不能直接 BitmapFactory.decodeResource(R.mipmap.ic_launcher)：API 26+ 上它解析到的是
 * **自适应图标 XML**（mipmap-anydpi-v26），decodeResource 对它返回 null ——
 * 结果就是"小图标有、大图标空"，看起来像通知没带 App 图标。必须先把 drawable 画到 Bitmap。
 */
private fun largeIcon(ctx: Context): android.graphics.Bitmap? {
    val d = androidx.core.content.ContextCompat.getDrawable(ctx, R.mipmap.ic_launcher) ?: return null
    val size = d.intrinsicWidth.takeIf { it > 0 } ?: 192
    val bmp = android.graphics.Bitmap.createBitmap(size, size, android.graphics.Bitmap.Config.ARGB_8888)
    val canvas = android.graphics.Canvas(bmp)
    d.setBounds(0, 0, size, size)
    d.draw(canvas)
    return bmp
}

private fun postGroupSummary(ctx: Context) {
        val n = NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
            .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
            .setContentTitle(ctx.getString(R.string.app_name))
            .setGroup(GROUP_MESSAGES)
            .setGroupSummary(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(openApp(ctx, null, null))
            .build()
        runCatching { NotificationManagerCompat.from(ctx).notify(ID_SUMMARY, n) }
    }

    // §13-③ direct reply: the RemoteInput key and the (node, profile) the ReplyReceiver must
    // route the answer to. They ride on the reply PendingIntent's extras, never on the UI.
    const val REPLY_KEY = "reply_text"
    const val EXTRA_NODE = "reply_node"
    const val EXTRA_PROFILE = "reply_profile"
    /** §13-③: an approval answered from the shade - which card, and which option. */
    const val EXTRA_SESSION_KEY = "approval_session_key"
    /** The card's own identity ((node, profile, card_id) is the key the gateway resolves by). */
    const val EXTRA_CARD_ID = "approval_card_id"
    const val EXTRA_CHOICE = "approval_choice"

    /** Ids are per chat so a second reply replaces the first instead of stacking. */
    /** Notification id per CHAT. A profile name alone collapsed two nodes' same-named chats into
     *  one row (the second replaced the first), so the node is part of the identity. */
    fun messageId(node: String, profile: String): Int =
        2_000 + ("${node}/$profile".hashCode() and 0x0FFF)

    fun ensureChannels(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CHANNEL_CONNECTION) == null) {
            nm.createNotificationChannel(
                NotificationChannel(
                    CHANNEL_CONNECTION,
                    ctx.getString(R.string.channel_connection),
                    // LOW: a permanent row must never buzz or peek.
                    NotificationManager.IMPORTANCE_LOW,
                ).apply {
                    description = ctx.getString(R.string.channel_connection_desc)
                    setShowBadge(false)
                }
            )
        }
        if (nm.getNotificationChannel(CHANNEL_MESSAGES) == null) {
            nm.createNotificationChannel(
                NotificationChannel(
                    CHANNEL_MESSAGES,
                    ctx.getString(R.string.channel_messages),
                    // HIGH: a reply from the agent is the one thing worth interrupting for.
                    NotificationManager.IMPORTANCE_HIGH,
                ).apply {
                    description = ctx.getString(R.string.channel_messages_desc)
                    enableVibration(true)
                }
            )
        }
    }

    /** The persistent "link is alive" row. [endpoint] is direct/tunnel, so the path is visible. */
    fun connection(ctx: Context, endpoint: String?, state: LinkState): Notification {
        val title = when (state) {
            LinkState.LINKED -> ctx.getString(R.string.notif_connected)
            LinkState.CONNECTING -> ctx.getString(R.string.notif_connecting)
            LinkState.OFFLINE -> ctx.getString(R.string.notif_offline)
            LinkState.UNCONFIGURED -> ctx.getString(R.string.notif_unconfigured)
        }
        val via = when {
            endpoint.isNullOrBlank() -> null
            // The App dials the direct endpoint when it answers the probe; say which one it is,
            // because "slow replies" and "tunnel" are the same fact.
            endpoint.startsWith("https://121.") || endpoint.startsWith("http://10.") ->
                ctx.getString(R.string.notif_via_direct, endpoint)
            else -> ctx.getString(R.string.notif_via_tunnel, endpoint)
        }
        return NotificationCompat.Builder(ctx, CHANNEL_CONNECTION)
            .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
            .setContentTitle(title)
            .setContentText(via ?: "")
            .setOngoing(true)
            .setSilent(true)
            .setShowWhen(false)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(openApp(ctx, null, null))
            .build()
    }

    /**
     * One arriving agent message. Suppressed when that very chat is on screen — the bubble is
     * already there, and notifying about what the user is looking at is noise.
     */
    fun message(ctx: Context, node: String, profile: String, text: String, seq: Long) {
        if (Link.appVisible) return logSkip("app-visible", node, profile, seq)
        if (Link.openProfile == profile && (Link.openNode == null || Link.openNode == node))
            return logSkip("chat-open", node, profile, seq)
        if (!areEnabled(ctx)) return logSkip("notifications-disabled", node, profile, seq)
        if (quietNow(ctx, profile)) return logSkip("quiet", node, profile, seq)
        val body = previewOf(text)
        val n = NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
            .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
            .setContentTitle(if (node.isBlank()) profile else "$node · $profile")
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setGroup(GROUP_MESSAGES)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .setContentIntent(openApp(ctx, node, profile))
            .addAction(replyAction(ctx, node, profile))
            // The PIN lock is useless if the message text sits on the lock screen. PRIVATE keeps
            // the body off it; the public version shows only which chat spoke.
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(
                NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
                    .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
                    .setContentTitle(if (node.isBlank()) profile else "$node · $profile")
                    .setContentText(ctx.getString(R.string.notif_locked_body))
                    .setAutoCancel(true)
                    .build()
            )
            .build()
        runCatching { NotificationManagerCompat.from(ctx).notify(messageId(node, profile), n) }
        postGroupSummary(ctx)
    }

    /**
     * A reconnect is not N messages: the catch-up batch becomes one "N new messages" row.
     * Without this a 50-row replay would fire 50 notifications the moment the socket comes back.
     */
    fun replaySummary(ctx: Context, node: String, profile: String, count: Int) {
        if (Link.appVisible) return logSkip("app-visible", node, profile, count.toLong())
        if (count <= 0) return
        if (Link.openProfile == profile && (Link.openNode == null || Link.openNode == node))
            return logSkip("chat-open", node, profile, count.toLong())
        if (!areEnabled(ctx)) return logSkip("notifications-disabled", node, profile, count.toLong())
        if (quietNow(ctx, profile)) return logSkip("quiet", node, profile, count.toLong())
        // The title must name the CHAT, not the profile: six nodes have a `default`, and a banner
        // that says only "default" cannot tell the owner which machine it came from — or which
        // chat a tap will open (owner, 2026-10-27).
        val label = if (node.isBlank()) profile else "$node · $profile"
        val title = ctx.resources.getQuantityString(R.plurals.notif_new_messages, count, count, label)
        val n = NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
            .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
            .setContentTitle(title)
            .setContentText(ctx.getString(R.string.notif_tap_to_open))
            .setGroup(GROUP_MESSAGES)
            .setOnlyAlertOnce(true)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setContentIntent(openApp(ctx, node, profile))
            .addAction(replyAction(ctx, node, profile))
            .build()
        runCatching { NotificationManagerCompat.from(ctx).notify(messageId(node, profile), n) }
    }

    /** Opening a chat clears its row (the unread cursor is the App's business, not ours). */
    fun clear(ctx: Context, node: String, profile: String) {
        runCatching { NotificationManagerCompat.from(ctx).cancel(messageId(node, profile)) }
    }

    fun clearConnection(ctx: Context) {
        runCatching { NotificationManagerCompat.from(ctx).cancel(ID_CONNECTION) }
    }

    /** Android 13+ needs runtime consent; before that, the channel switch is the only gate. */
    fun areEnabled(ctx: Context): Boolean =
        NotificationManagerCompat.from(ctx).areNotificationsEnabled()

    /**
     * N10: the chats-list hint is dismissible (the state itself never hides — it lives on in
     * Settings). A dismissal survives process death, so a user who said 「暂不」 is not re-nagged
     * on every cold start.
     */
    fun hintDismissed(ctx: Context): Boolean =
        ctx.getSharedPreferences(HINT_PREFS, Context.MODE_PRIVATE)
            .getBoolean(KEY_HINT_DISMISSED, false)

    fun dismissHint(ctx: Context) {
        ctx.getSharedPreferences(HINT_PREFS, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_HINT_DISMISSED, true).apply()
    }

    /**
     * The system permission dialog is shown once, ever. A denial becomes the N10 state (the
     * chats-list hint), not a dialog on every cold start — re-prompting is the system refusing
     * to take the no for an answer.
     */
    fun wasAsked(ctx: Context): Boolean =
        ctx.getSharedPreferences(HINT_PREFS, Context.MODE_PRIVATE)
            .getBoolean(KEY_ASKED, false)

    fun markAsked(ctx: Context) {
        ctx.getSharedPreferences(HINT_PREFS, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_ASKED, true).apply()
    }

    /**
     * Once notifications are ON there is nothing left to nag about: forget the one-shot flags so a
     * later opt-out is a fresh decision (banner shows again, and at most one re-prompt). The flags
     * were otherwise only resettable on a debuggable build (`run-as`), so on a release install a
     * state left behind by an earlier denial could never be re-observed — the device gate that
     * drives revoke/grant hit exactly that (issue #647).
     */
    fun resetHints(ctx: Context) {
        if (!wasAsked(ctx) && !hintDismissed(ctx)) return
        ctx.getSharedPreferences(HINT_PREFS, Context.MODE_PRIVATE)
            .edit().remove(KEY_ASKED).remove(KEY_HINT_DISMISSED).apply()
    }

    private const val HINT_PREFS = "hermeslink_hints"
    private const val KEY_HINT_DISMISSED = "notif_hint_dismissed"
    private const val KEY_ASKED = "notif_asked"

    /**
     * Notification body: markdown flattened, whitespace collapsed, one line, bounded. One shared
     * flattener ([markdownPreview]) so the notification, the chat-list row and the quote header can
     * never disagree about what a message says.
     */
    fun previewOf(text: String, limit: Int = 120): String = markdownPreview(text, limit)

    /**
     * The shade-reply action (§13-③). RemoteInput needs a MUTABLE PendingIntent on 12+ (the
     * system fills in the result clip); before that mutability was the default. The (node,
     * profile) ride as extras so the receiver never has to guess which chat to answer.
     */
    private fun replyAction(ctx: Context, node: String, profile: String): NotificationCompat.Action {
        val intent = Intent(ctx, ReplyReceiver::class.java).apply {
            putExtra(EXTRA_NODE, node)
            putExtra(EXTRA_PROFILE, profile)
        }
        var flags = PendingIntent.FLAG_UPDATE_CURRENT
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) flags = flags or PendingIntent.FLAG_MUTABLE
        return NotificationCompat.Action.Builder(
            android.R.drawable.stat_notify_chat,
            ctx.getString(R.string.notif_reply_action),
            PendingIntent.getBroadcast(ctx, messageId(node, profile), intent, flags),
        )
            .addRemoteInput(
                RemoteInput.Builder(REPLY_KEY)
                    .setLabel(ctx.getString(R.string.notif_reply_hint, profile))
                    .build(),
            )
            .setAllowGeneratedReplies(false) // voice assistants would type into the agent's chat unattended
            .build()
    }

    private fun openApp(ctx: Context, node: String?, profile: String?): PendingIntent {
        val intent = Intent(ctx, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            if (profile != null) {
                putExtra(MainActivity.EXTRA_OPEN_PROFILE, profile)
                putExtra(MainActivity.EXTRA_OPEN_NODE, node ?: "")
            }
        }
        return PendingIntent.getActivity(
            ctx,
            // Keyed by the PAIR: with FLAG_UPDATE_CURRENT a bare-profile request code let a
            // notification from node A overwrite node B's extras, so tapping one chat opened the
            // other (both publish `default`).
            messageId(node ?: "", profile ?: ""),
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    /**
     * An approval card. Only a read-only command gets the in-shade button: the gateway classified it
     * (`meta.readonly`), and the option used is the least privileged one offered - a mis-tap must not
     * turn into a permanent allow.
     */
    fun approval(ctx: Context, node: String, profile: String, text: String, meta: JSONObject) {
        // 一条日志说清"这张卡为什么有/没有按钮"：关掉通知、App 在前台、卡片只读、没有可选动作，
        // 四种原因从外面（dumpsys / 门禁）看都是"没有 Approve once"，但修法完全不同。
        // 2026-11-02 门禁 `device_approval_shade` 红成 actions=0 时，就是靠这一行定位的。
        val readonlyForLog = meta.optBoolean("readonly", false)
        val choiceForLog = lowestPrivilegeChoice(meta)
        Log.i(
            "HermesLink",
            "notif approval: node=$node profile=$profile appVisible=${Link.appVisible} " +
                "open=${Link.openProfile}/$profile enabled=${areEnabled(ctx)} " +
                "readonly=$readonlyForLog session=${meta.optString("session_key").isNotBlank()} " +
                "card=${meta.optString("card_id").ifBlank { "-" }} " +
                "choice=${choiceForLog?.first ?: "-"} actions=${meta.optJSONArray("actions")?.length() ?: -1}",
        )
        if (Link.appVisible) return
        if (Link.openProfile == profile && (Link.openNode == null || Link.openNode == node)) return
        if (!areEnabled(ctx)) return
        val command = meta.optString("command").ifBlank { text }
        val readonly = meta.optBoolean("readonly", false)
        val sessionKey = meta.optString("session_key")
        // The shade button resolves the card by its identity, not by the session key: two live
        // approvals of one chat may run at the same time, and answering "the session" picks one
        // of them at random (#116).
        val cardId = meta.optString("card_id")
        val allowChoice = lowestPrivilegeChoice(meta)
        val builder = NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
            .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
            .setContentTitle(if (node.isBlank()) profile else "$node · $profile")
            .setContentText(command)
            .setStyle(NotificationCompat.BigTextStyle().bigText(command))
            .setGroup(GROUP_MESSAGES)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(
                NotificationCompat.Builder(ctx, CHANNEL_MESSAGES)
                    .setSmallIcon(R.drawable.ic_stat_hermeslink)
            .setLargeIcon(largeIcon(ctx))
                    .setContentTitle(if (node.isBlank()) profile else "$node · $profile")
                    .setContentText(ctx.getString(R.string.notif_locked_body))
                    .setAutoCancel(true)
                    .build()
            )
            .setContentIntent(openApp(ctx, node, profile))
        if (readonly && (sessionKey.isNotBlank() || cardId.isNotBlank()) && allowChoice != null) {
            builder.addAction(
                NotificationCompat.Action.Builder(
                    android.R.drawable.checkbox_on_background,
                    ctx.getString(R.string.notif_approve_once),
                    approveIntent(ctx, sessionKey, cardId, allowChoice.first, node, profile),
                ).build()
            )
        }
        runCatching {
            NotificationManagerCompat.from(ctx).notify(messageId(node, profile), builder.build())
        }
    }

    /**
     * The safest option the card offers: "once" rather than "always", and never a deny/block entry.
     * Returns null when nothing suitable exists, in which case no button is shown at all.
     */
    internal fun lowestPrivilegeChoice(meta: JSONObject): Pair<String, String>? {
        val actions = meta.optJSONArray("actions") ?: return null
        var fallback: Pair<String, String>? = null
        for (i in 0 until actions.length()) {
            val a = actions.optJSONObject(i) ?: continue
            val choice = a.optString("choice")
            val label = a.optString("label")
            val style = a.optString("style").lowercase()
            if (choice.isBlank()) continue
            if (style.contains("danger") || style.contains("deny") || style.contains("destructive")) continue
            val text = (label + " " + choice).lowercase()
            if (text.contains("once") || text.contains("一次")) return choice to label
            if (fallback == null) fallback = choice to label
        }
        return fallback
    }

    private fun approveIntent(
        ctx: Context, sessionKey: String, cardId: String, choice: String, node: String, profile: String,
    ): PendingIntent {
        val intent = Intent(ctx, ApproveReceiver::class.java).apply {
            putExtra(EXTRA_SESSION_KEY, sessionKey)
            putExtra(EXTRA_CARD_ID, cardId)
            putExtra(EXTRA_CHOICE, choice)
            putExtra(EXTRA_PROFILE, profile)
            // Without the node, ApproveReceiver cleared a DIFFERENT notification id than the one
            // posted for this (node, profile) — the approval row then stayed up after a tap.
            putExtra(EXTRA_NODE, node)
        }
        return PendingIntent.getBroadcast(
            ctx, ((if (cardId.isNotBlank()) cardId else sessionKey) + choice).hashCode(), intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }
}
