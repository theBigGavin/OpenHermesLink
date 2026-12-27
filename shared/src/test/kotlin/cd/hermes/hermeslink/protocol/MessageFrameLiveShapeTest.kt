package cd.hermes.hermeslink.protocol

import kotlin.test.Test
import kotlin.test.assertNotNull
import kotlin.test.fail

/**
 * 实时帧的形状在设备上实测过（logcat `parseMessage: 行不符合契约 … keys=[…]`）：
 * `op, profile, seq, direction, text, kind, msg_id, reply_to, media, attachments, node, at`。
 *
 * 这一段用**设备实际收到的键集**跑契约解析，而不是只有 fixtures 里那份最小形状 ——
 * 2026-11-03 的契约漂移正是"fixtures 全绿、线上每一帧都回退逐键读取"，
 * 门禁必须能红在那条路上。
 */
class MessageFrameLiveShapeTest {

    private fun liveFrame(): Map<String, Any?> = mapOf(
        "op" to "message",
        "profile" to "default",
        "seq" to 30376,
        "direction" to "node",
        "text" to "在",
        "kind" to "message",
        "msg_id" to "n-abc123def456",
        "reply_to" to "",
        "media" to "",
        "attachments" to emptyList<Any?>(),
        "node" to "node-1",
        // gateway: datetime.now(timezone.utc).isoformat() —— 带微秒与 +00:00 偏移
        "at" to "2026-11-03T01:15:44.158123+00:00",
    )

    @Test
    fun `live frame parses through the contract type`() {
        val m = liveFrame()
        val frame = try {
            Proto.MessageFrame.parse(m)
        } catch (e: Exception) {
            fail("MessageFrame.parse 在设备实测的键集上失败: ${e::class.simpleName}: ${e.message}")
        }
        assertNotNull(frame.at)
    }

    @Test
    fun `media-only frame with empty text`() {
        val m = liveFrame() + ("text" to "") + ("media" to "m-abc")
        val frame = try {
            Proto.MessageFrame.parse(m)
        } catch (e: Exception) {
            fail("空文本(纯媒体)帧解析失败: ${e::class.simpleName}: ${e.message}")
        }
        assertNotNull(frame.text)
    }

    @Test
    fun `replay row parses through the contract type`() {
        val m = liveFrame() - "op"
        try {
            Proto.Message.parse(m)
        } catch (e: Exception) {
            fail("Message.parse 在回放行形状上失败: ${e::class.simpleName}: ${e.message}")
        }
    }
}
