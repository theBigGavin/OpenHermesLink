package cd.hermes.hermeslink

import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap

/**
 * 客户端自采事件的自动上报（owner, 2026-11-02：「聊天窗口重新加载应该有事件吧？能不能自动上报」）。
 *
 * 为什么要有：进入会话时整表多排一遍、白闪一下这类问题，**服务端一行痕迹都没有**——以前只能靠
 * owner 截图 + 手点「发送诊断」。客户端本来就量了（`BubbleRenderProbe`、冷启动 trace），把数字
 * 直接发上去，问题就变成读数，而不是描述。
 *
 * 三条纪律：
 * 1. **绝不阻塞、绝不影响使用**：所有失败吞掉只记 DebugLog；上报是旁观者。
 * 2. **一个会话一个进程内只算一次**（服务端另有 10 分钟去重与每日额度）：重进会话不该刷屏。
 * 3. **只报数字**：不带上消息文本、不带凭据、不带截图——采集的是几何与耗时。
 */
object DiagnosticsReport {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** 本进程内已经量过的 (node, profile)：省流量，服务端仍有自己的去重。 */
    private val reported = ConcurrentHashMap.newKeySet<String>()

    private const val KIND_CHAT_LOAD = "chat.load"
    private const val KIND_RENDER_ANOMALY = "render.anomaly"

    /**
     * 一次会话加载的成绩单。
     *
     * @param firstPaintMs 从进入会话到列表首次画出内容的毫秒数
     * @param rows 首次画出内容时列表里的行数
     * @param cachedRows 首帧时已经在本地缓存里的行数（0 = 这次是纯网络等待）
     */
    fun chatLoad(node: String, profile: String, firstPaintMs: Long, rows: Int, cachedRows: Int) {
        val key = "$node|$profile"
        if (!reported.add(key)) return
        Log.d(TAG, "queued $key paint=${firstPaintMs}ms rows=$rows cached=$cachedRows")
        // 进会话后 2 秒再取重组计数：首帧那一刻计数还没跑完，早了会永远读到 0。
        scope.launch {
            kotlinx.coroutines.delay(2_000)
            val (total, unchanged) = BubbleRenderProbe.totals()
            val payload = JSONObject()
                .put("firstPaintMs", firstPaintMs)
                .put("rows", rows)
                .put("cachedRows", cachedRows)
                .put("renderTotal", total)
                .put("renderUnchanged", unchanged)
            // 一次上报，两件事分开判：加载慢（firstPaintMs）与整表多排一遍（unchanged > 0）
            // 是两个不同的缺陷，混在一个 kind 里以后就没法按类型聚合。
            send(node, profile, KIND_CHAT_LOAD, payload)
            val anomaly = unchanged > 0 || total > rows.coerceAtLeast(1) * 2
            if (anomaly) {
                send(node, profile, KIND_RENDER_ANOMALY, JSONObject()
                    .put("rows", rows).put("renderTotal", total).put("renderUnchanged", unchanged))
            }
            Log.i(TAG, "report $node/$profile paint=${firstPaintMs}ms rows=$rows render=$total/${unchanged}u" +
                if (anomaly) " (anomaly)" else "")
        }
    }

    /** 单独报一次渲染异常（例如流式回答把整表重排）。 */
    fun renderAnomaly(node: String, profile: String, reason: String) {
        val (total, unchanged) = BubbleRenderProbe.totals()
        send(node, profile, KIND_RENDER_ANOMALY, JSONObject().put("reason", reason)
            .put("renderTotal", total).put("renderUnchanged", unchanged))
    }

    private fun send(node: String, profile: String, kind: String, payload: JSONObject) {
        scope.launch {
            runCatching {
                val body = JSONObject()
                    .put("kind", kind)
                    .put("node", node)
                    .put("profile", profile)
                    .put("app_version", BuildConfig.VERSION_NAME)
                    .put("app_build", BuildConfig.VERSION_CODE)
                    .put("payload", payload)
                Link.apiOrThrow().reportDiagnostics(body)
            }.onFailure {
                // 上报失败不是用户的问题：不弹提示、不改 UI，只留在调试日志里。
                DebugLog.add("report", "$kind failed: ${it.message}")
            }
        }
    }

    private const val TAG = "HermesLink"
}
