package cd.hermes.hermeslink

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.RemoteInput
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * Direct reply from the notification shade (§13-③).
 *
 * Half of Telegram's replies happen in the shade, not in the app; before this the only way to
 * answer was to open the chat. The reply travels the **existing outbox path** ([Link.send] →
 * `queueLocal`), so every sending semantic is identical to typing in the composer: idempotent
 * client_msg_id, offline queueing, and the 10 s withdraw window — a shade reply can still be
 * long-pressed and withdrawn in the chat, exactly like an in-app one.
 *
 * The receiver may be the first code to run in a cold process (the shade can wake us), so it
 * initialises the outbox and the link the same idempotent way [ChatLinkService] does before
 * sending. On failure the notification is deliberately left in place — the user can still open
 * the chat and answer there; a silent drop would be the worse outcome.
 */
class ReplyReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val pending = goAsync()
        val text = RemoteInput.getResultsFromIntent(intent)
            ?.getCharSequence(Notify.REPLY_KEY)?.toString()?.trim()
        val profile = intent.getStringExtra(Notify.EXTRA_PROFILE)
        val node = intent.getStringExtra(Notify.EXTRA_NODE).orEmpty()
        val app = context.applicationContext
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                if (!text.isNullOrEmpty() && !profile.isNullOrEmpty()) {
                    Link.initOutbox(app)
                    val store = SecureStore(app)
                    if (store.isConfigured) Link.start(store)
                    Link.send(node, profile, text)
                    // The answer is on its way — the row it answers has served its purpose.
                    Notify.clear(app, node, profile)
                }
            } catch (t: Throwable) {
                Log.w("HermesLink/Reply", "notification reply failed; keeping the notification", t)
            } finally {
                pending.finish()
            }
        }
    }
}
