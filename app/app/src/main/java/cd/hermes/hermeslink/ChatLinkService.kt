package cd.hermes.hermeslink

import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationManagerCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.collect

/**
 * Keeps the single WebSocket alive while the app is in the background.
 *
 * **It does not own a socket of its own.** [Link] is a process-wide singleton and this service
 * only adopts it: the Activity and the service both call `Link.start`, which is idempotent on
 * (server, token). That is invariant 1 — two concurrent `/app` sockets from one device failed
 * their upgrade through the tunnel, measured — and it is why the notification pipeline is a
 * foreground service rather than a second connection.
 *
 * Why a foreground service at all: Android kills background sockets under Doze, and there is no
 * GMS-free push transport (FCM would put message metadata on a third party's servers, which the
 * owner ruled out). A foreground service plus our own socket is the only self-hosted way for the
 * phone to learn that the agent answered (report P0-1).
 */
class ChatLinkService : Service() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onCreate() {
        super.onCreate()
        // A foreground service that throws in onCreate takes the whole process down with it, and on
        // a cold boot EncryptedSharedPreferences can fail before the keystore is ready. The service
        // is an optimisation (background delivery), never a precondition for chatting — a failure
        // here must not brick the app.
        val ready = runCatching {
            Notify.ensureChannels(this)
            val store = SecureStore(applicationContext)
            // First thing after super.onCreate(): a foreground service that has not posted its
            // notification within ~5s is killed by the platform.
            startForeground(
                Notify.ID_CONNECTION,
                Notify.connection(this, Link.activeEndpoint.value, Link.state.value),
            )
            serviceScope.launch {
                runCatching {
                    Link.initOutbox(applicationContext)
                    if (store.isConfigured) Link.start(store)
                    // 仪表盘采样跟着前台服务的寿命走：App 退到后台也还能每 15 分钟落一个桶
                    // （否则"白天用、晚上看曲线"会得到一条只在打开 App 时才有点的假曲线）。
                    launch { Metrics.sampleLoop(applicationContext) }
                }
            }
            // Keep the persistent row honest — "connected · direct" flips to "tunnel" when the
            // probe falls back, and to "connecting" while the backoff ladder climbs.
            serviceScope.launch {
                var last: Pair<LinkState, String>? = null
                while (true) {
                    val snapshot = Link.state.value to Link.activeEndpoint.value
                    if (snapshot != last) {
                        last = snapshot
                        runCatching {
                            NotificationManagerCompat.from(this@ChatLinkService).notify(
                                Notify.ID_CONNECTION,
                                Notify.connection(this@ChatLinkService, snapshot.second, snapshot.first),
                            )
                        }
                    }
                    kotlinx.coroutines.delay(1_000)
                }
            }
            true
        }.getOrDefault(false)
        if (!ready) {
            android.util.Log.w("HermesLink/Service", "foreground service could not start; app keeps working in the foreground")
            stopSelf()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        serviceScope.cancel()
        super.onDestroy()
    }

    companion object {
        /**
         * Idempotent: starting an already-running foreground service only delivers another
         * onStartCommand, it does not create a second instance.
         */
        fun start(ctx: Context) {
            val intent = Intent(ctx, ChatLinkService::class.java)
            runCatching {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    ctx.startForegroundService(intent)
                } else {
                    ctx.startService(intent)
                }
            }
        }
    }
}
