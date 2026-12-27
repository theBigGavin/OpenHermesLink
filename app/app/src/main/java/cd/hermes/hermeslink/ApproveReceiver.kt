package cd.hermes.hermeslink

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * R2 §13-③：在通知栏里直接批准一条**只读**命令。
 *
 * 边界守住的方式：
 *  * 只对 `meta.readonly == true` 的卡显示这个按钮 —— 判定在网关做（`readonly_cmd.py`，默认拒绝），
 *    App 不自己判断，否则旧版本 App 就成了安全边界的持有者；
 *  * 永远用最低权限的选项（「允许一次」），绝不默认「总是允许」—— 一次误触不该变成永久放行；
 *  * 失败时通知留在原地并记日志，用户可以打开 App 再点，而不是以为已经批了。
 *
 * 冷启动：通知栏可能唤醒一个已死的进程，所以这里和 [ReplyReceiver] 一样先幂等地把 Link 弄起来。
 */
class ApproveReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val sessionKey = intent.getStringExtra(Notify.EXTRA_SESSION_KEY).orEmpty()
        val cardId = intent.getStringExtra(Notify.EXTRA_CARD_ID).orEmpty()
        val choice = intent.getStringExtra(Notify.EXTRA_CHOICE).orEmpty()
        val profile = intent.getStringExtra(Notify.EXTRA_PROFILE).orEmpty()
        val node = intent.getStringExtra(Notify.EXTRA_NODE).orEmpty()
        if ((cardId.isBlank() && sessionKey.isBlank()) || choice.isBlank()) return
        val app = context.applicationContext
        val pending = goAsync()
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                Link.initOutbox(app)
                val store = SecureStore(app)
                val result = withContext(Dispatchers.IO) {
                    // Device credentials, not the shared app token: a revoked device must lose this
                    // path too (legacy app-token identities cannot be revoked at all).
                    // The card names itself by id; the shade carries the id exactly so the gateway
                    // resolves THIS card and not a sibling of the same session (#116).
                    Link.clientForShade().resolveApproval(cardId, sessionKey, choice)
                }
                if (result.first) {
                    Diagnostics.note(
                        "approval.notification",
                        "forwarded from shade (card=${cardId.ifBlank { "-" }} choice=$choice)",
                    )
                    // The notification clears on hand-over, but the CARD in the chat does not turn
                    // resolved until the gateway confirms it — same rule as tapping in the chat.
                    Notify.clear(app, node, profile)
                } else {
                    // Leaving the notification up is the honest failure: the user can still open the
                    // chat and answer there.
                    Diagnostics.note("approval.notification", "refused: ${result.second.take(60)}")
                    Log.w("HermesLink", "shade approval refused for $sessionKey: ${result.second}")
                }
            } catch (e: Exception) {
                Diagnostics.note("approval.notification", "failed: ${e.message?.take(60)}")
                Log.w("HermesLink", "shade approval failed for $sessionKey: ${e.message}")
            } finally {
                pending.finish()
            }
        }
    }
}
