package cd.hermes.hermeslink.protocol

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * 用 `protocol/fixtures/` 下的每个 json 文件验证 Kotlin 侧解析器：读 → 解析 → 写回，必须与 fixture 逐字段相同。
 *
 * 为什么值得单独写这个测试：macOS 端出过的 bug（`hello` 里 `\#(sinceSeq)` 插值失效、
 * `optString` 把 null 变成字符串 "null"、时间戳两种形状）全都是"解析器对契约的理解和别人不一样"。
 * Python 侧在 `tools/check_protocol_parity.py` 里跑同一批 fixture，Swift 侧在
 * `ProtocolFixtureTests.swift` 里跑，三份实现对齐到同一组字节 —— 这才是"跨端一致"的实证。
 */
class ProtocolFixtureTest {

    /** 从模块目录往上找仓库根（Gradle 的 user.dir 是 `shared/`）。 */
    private val fixtures: File = generateSequence(File(System.getProperty("user.dir") ?: ".")) { it.parentFile }
        .map { File(it, "protocol/fixtures") }
        .firstOrNull { it.isDirectory }
        ?: error("找不到 protocol/fixtures：测试必须在仓库内运行")

    private fun toMap(obj: JSONObject): Map<String, Any?> = obj.keys().asSequence().associateWith { key ->
        when (val v = obj.get(key)) {
            is JSONObject -> toMap(v)
            is JSONArray -> (0 until v.length()).map { i -> when (val e = v.get(i)) {
                is JSONObject -> toMap(e)
                JSONObject.NULL -> null
                else -> e
            } }
            JSONObject.NULL -> null
            else -> v
        }
    }

    /** 与 Python 门禁同一套归一：去掉 null、键排序，这样"写回多了个 null 字段"也会被抓到。 */
    private fun normalize(value: Any?): Any? = when (value) {
        is Map<*, *> -> value.entries
            .filter { it.value != null }
            .associate { it.key.toString() to normalize(it.value) }
            .toSortedMap()
        is List<*> -> value.map { normalize(it) }
        // 数字统一成 Long：JSON 里的 `7` 在 Kotlin 侧可能是 Int 也可能是 Long（seq 是 Long），
        // 直接比较会被判成"往返不一致"，而它们表示同一个值。
        is Number -> value.toLong()
        else -> value
    }

    private fun roundTrip(name: String, body: Map<String, Any?>): Map<String, Any?> = when (name) {
        "ack" -> Proto.Ack.parse(body).toWire()
        "approval" -> Proto.Approval.parse(body).toWire()
        "approval.resolve" -> Proto.ApprovalResolve.parse(body).toWire()
        "approval.resolved" -> Proto.ApprovalResolved.parse(body).toWire()
        "audit" -> Proto.Audit.parse(body).toWire()
        "auth" -> Proto.Auth.parse(body).toWire()
        "auth.challenge" -> Proto.AuthChallenge.parse(body).toWire()
        "auth.ok" -> Proto.AuthOk.parse(body).toWire()
        "card" -> Proto.Card.parse(body).toWire()
        "card.choice" -> Proto.CardChoice.parse(body).toWire()
        "card.resolve" -> Proto.CardResolve.parse(body).toWire()
        "card.resolved" -> Proto.CardResolved.parse(body).toWire()
        "conversation.deleted" -> Proto.ConversationDeleted.parse(body).toWire()
        "deliver" -> Proto.Deliver.parse(body).toWire()
        "device.revoked" -> Proto.DeviceRevoked.parse(body).toWire()
        "error" -> Proto.ErrorFrame.parse(body).toWire()
        "handoff.alert" -> Proto.HandoffAlert.parse(body).toWire()
        "handoff.config" -> Proto.HandoffConfig.parse(body).toWire()
        "handoff.progress" -> Proto.HandoffProgress.parse(body).toWire()
        "handoff.resolved" -> Proto.HandoffResolved.parse(body).toWire()
        "handoff.running" -> Proto.HandoffRunning.parse(body).toWire()
        "hello" -> Proto.Hello.parse(body).toWire()
        "hello.ack" -> Proto.HelloAck.parse(body).toWire()
        "hello.app" -> Proto.HelloApp.parse(body).toWire()
        "manifest" -> Proto.Manifest.parse(body).toWire()
        "manifest.remove" -> Proto.ManifestRemove.parse(body).toWire()
        "manifest.upsert" -> Proto.ManifestUpsert.parse(body).toWire()
        "message" -> Proto.MessageFrame.parse(body).toWire()
        "message.deleted" -> Proto.MessageDeleted.parse(body).toWire()
        "models" -> Proto.Models.parse(body).toWire()
        "ping" -> Proto.Ping.parse(body).toWire()
        "pong" -> Proto.Pong.parse(body).toWire()
        "presence" -> Proto.Presence.parse(body).toWire()
        "pull" -> Proto.Pull.parse(body).toWire()
        "read" -> Proto.Read.parse(body).toWire()
        "receipt" -> Proto.Receipt.parse(body).toWire()
        "relay.closed" -> Proto.RelayClosed.parse(body).toWire()
        "relay.data" -> Proto.RelayData.parse(body).toWire()
        "relay.error" -> Proto.RelayError.parse(body).toWire()
        "replay" -> Proto.Replay.parse(body).toWire()
        "server.restarting" -> Proto.ServerRestarting.parse(body).toWire()
        "stop" -> Proto.Stop.parse(body).toWire()
        "stop.ack" -> Proto.StopAck.parse(body).toWire()
        "stream" -> Proto.Stream.parse(body).toWire()
        "subscribe" -> Proto.Subscribe.parse(body).toWire()
        "typing" -> Proto.Typing.parse(body).toWire()
        "app_version" -> Proto.HttpAppVersion.parse(body).toWire()
        "endpoints" -> Proto.HttpEndpoints.parse(body).toWire()
        "messages_page" -> Proto.HttpMessagesPage.parse(body).toWire()
        "pairing_redeem" -> Proto.HttpPairingRedeem.parse(body).toWire()
        "send" -> Proto.HttpSend.parse(body).toWire()
        "app_version_macos" -> Proto.HttpAppVersion.parse(body).toWire()
        else -> error("fixture $name 没有对应的 Kotlin 类型：先在 ProtocolFixtureTest 里登记")
    }

    @Test
    fun everyFixtureRoundTrips() {
        val files = fixtures.listFiles { f -> f.extension == "json" }?.sortedBy { it.name } ?: emptyList()
        assertTrue(files.size >= 10, "fixture 太少（${files.size}），契约没被覆盖")
        val failures = mutableListOf<String>()
        for (file in files) {
            val name = file.nameWithoutExtension
            val original = normalize(toMap(JSONObject(file.readText())))
            val back = try {
                normalize(roundTrip(name, toMap(JSONObject(file.readText()))))
            } catch (e: Exception) {
                failures += "$name: 解析抛异常 ${e::class.simpleName}: ${e.message}"
                continue
            }
            if (original != back) failures += "$name: 往返不一致"
        }
        assertTrue(failures.isEmpty(), "协议 fixture 往返失败：\n" + failures.joinToString("\n"))
        println("Kotlin 侧 ${files.size} 个 fixture 往返一致")
    }

    @Test
    fun missingRequiredFieldIsRejected() {
        // 必填字段缺失必须炸，不能悄悄变成空串 —— "某个端显示空白"往往就是这么来的。
        val bad = mapOf("op" to "deliver", "key" to "k")
        val threw = runCatching { Proto.Message.parse(bad) }.isFailure
        assertTrue(threw, "Message.parse 接受了缺字段的输入")
    }
}
