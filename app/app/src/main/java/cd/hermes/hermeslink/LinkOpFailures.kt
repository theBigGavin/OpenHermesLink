package cd.hermes.hermeslink

import androidx.compose.runtime.mutableStateMapOf
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 非链路失败（REST / 小程序清单等）落在**触发它的那次操作**上，不进 [Link.reason]（A-272）。
 *
 * 为什么要单开一格：`Link.reason` 是连接面的单一真源（标题胶囊 `Link.state` 的对偶），只在
 * 链路失败时写、握手成功时清。把 REST 超时之类也塞进去，就会长期挂着「胶囊绿 + 红字红」的
 * 自相矛盾画面（owner 2026-11-15）。这里按操作 key 存，由对应界面在自己的位置内联呈现，
 * 操作成功后由 [clear] 收走。
 *
 * 为什么单独一个文件：`Link.kt` 有行数棘轮（`tools/check_file_sizes.py`，只许变小），
 * 新增逻辑一律往外放，别再从 Link.kt 里长。
 */
internal object OpFailures {
    /** 操作 key → 内联失败文本。界面直接读它，别把原因引到连接横幅上。 */
    val state = mutableStateMapOf<String, String>()

    /** 记一次非链路失败：只落到 [state] 与诊断快照，不碰 `Link.reason`。 */
    suspend fun note(op: String, text: String) = withContext(Dispatchers.Main) {
        state[op] = text
        Diagnostics.note("$op.fail", text)
    }

    /** 该操作成功后清掉它的内联失败。 */
    suspend fun clear(op: String) = withContext(Dispatchers.Main) { state.remove(op) }

    /** [state] 的 key：写点与界面共用同一份常量。 */
    const val QUEUE_DISMISS = "queue.dismiss"
    const val CONTACTS_REFRESH = "contacts.refresh"
    const val CHAT_LOAD_OLDER = "chat.load_older"
    const val MINIAPPS_MANIFEST = "miniapps.manifest"
}
