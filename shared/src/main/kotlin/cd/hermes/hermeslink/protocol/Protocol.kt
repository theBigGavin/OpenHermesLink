package cd.hermes.hermeslink.protocol

/**
 * 由 `protocol/protocol.json` 生成，**不要手改**。
 * 改契约：编辑 protocol/protocol.json → `python3 tools/gen_protocol.py` → 三端一起变。
 *
 * 为什么 Kotlin 侧用 `Map<String, Any?>` 而不是某个 JSON 库：`shared/` 这个模块刻意不依赖
 * Android / org.json（它要能在 JVM 客户端里编译），所以生成的解析只吃 Map，由宿主自己把
 * JSON 解成 Map。
 */
object Proto {
    const val VERSION = 1

    // ---- 线上 op 常量（拼错就是"某个端收不到"） -------------------------------------
    const val OP_HELLO = "hello"
    const val OP_HELLO_APP = "hello.app"
    const val OP_HELLO_ACK = "hello.ack"
    const val OP_SUBSCRIBE = "subscribe"
    const val OP_DELIVER = "deliver"
    const val OP_MESSAGE = "message"
    const val OP_ACK = "ack"
    const val OP_READ = "read"
    const val OP_RECEIPT = "receipt"
    const val OP_TYPING = "typing"
    const val OP_PULL = "pull"
    const val OP_REPLAY = "replay"
    const val OP_MESSAGE_DELETED = "message.deleted"
    const val OP_ERROR = "error"
    const val OP_PING = "ping"
    const val OP_PONG = "pong"
    const val OP_AUTH_CHALLENGE = "auth.challenge"
    const val OP_AUTH = "auth"
    const val OP_AUTH_OK = "auth.ok"
    const val OP_DEVICE_REVOKED = "device.revoked"
    const val OP_APPROVAL = "approval"
    const val OP_APPROVAL_RESOLVE = "approval.resolve"
    const val OP_APPROVAL_RESOLVED = "approval.resolved"
    const val OP_CARD = "card"
    const val OP_CARD_RESOLVE = "card.resolve"
    const val OP_CARD_RESOLVED = "card.resolved"
    const val OP_AUDIT = "audit"
    const val OP_CARD_CHOICE = "card.choice"
    const val OP_CONVERSATION_DELETED = "conversation.deleted"
    const val OP_HANDOFF_ALERT = "handoff.alert"
    const val OP_HANDOFF_CONFIG = "handoff.config"
    const val OP_HANDOFF_PROGRESS = "handoff.progress"
    const val OP_HANDOFF_RESOLVED = "handoff.resolved"
    const val OP_HANDOFF_RUNNING = "handoff.running"
    const val OP_MANIFEST = "manifest"
    const val OP_MANIFEST_REMOVE = "manifest.remove"
    const val OP_MANIFEST_UPSERT = "manifest.upsert"
    const val OP_MODELS = "models"
    const val OP_PRESENCE = "presence"
    const val OP_RELAY_CLOSED = "relay.closed"
    const val OP_RELAY_DATA = "relay.data"
    const val OP_RELAY_ERROR = "relay.error"
    const val OP_SERVER_RESTARTING = "server.restarting"
    const val OP_STOP = "stop"
    const val OP_STOP_ACK = "stop.ack"
    const val OP_STREAM = "stream"

    internal fun str(v: Any?): String? = when (v) {
        null -> null
        is String -> v.takeIf { it.isNotEmpty() && it != "null" }
        else -> v.toString().takeIf { it.isNotEmpty() && it != "null" }
    }

    /**
     * 必填字符串：**只把缺失/字面量 "null" 当缺**，空串是合法值。
     *
     * 上面的 [str] 把 "" 归一成 null（那是给可选字段的显示语义用的）。必填字段沿用它就会把
     * 合法数据判成缺字段：纯媒体消息的 `text` 就是 ""（网关 `str(frame.get("text") or "")`），
     * 于是每一帧这样的消息都抛 `missing text`，客户端整条掉进逐键回退 —— 2026-11-03 设备上实测
     * 9 条告警、`parseMessage: 行不符合契约`，而字段其实齐全。Python 侧 `_req()` 从来只判缺席，
     * Swift 侧 Codable 也不折叠空串，只有这里不一致。
     */
    internal fun reqStr(v: Any?): String? = when (v) {
        null -> null
        is String -> v.takeIf { it != "null" }
        else -> v.toString().takeIf { it != "null" }
    }

    internal fun long(v: Any?): Long? = when (v) {
        is Int -> v.toLong()
        is Long -> v
        is Double -> v.toLong()
        is String -> v.toLongOrNull()
        else -> null
    }

    internal fun int(v: Any?): Int? = long(v)?.toInt()

    internal fun bool(v: Any?): Boolean? = when (v) {
        is Boolean -> v
        is String -> when (v.lowercase()) { "true" -> true; "false" -> false; else -> null }
        is Int -> v != 0
        else -> null
    }

    internal fun list(v: Any?): List<Any?> = v as? List<Any?> ?: emptyList()

    internal fun obj(v: Any?): Map<String, Any?>? = when (v) {
        is Map<*, *> -> v.entries.associate { it.key.toString() to it.value }
        else -> null
    }


    // ---- 契约类型（嵌套在 Proto 内，避免与客户端已有类型撞名） --------------------


    data class Attachment(
        val media_id: String,
        val uri: String?,
        val sha256: String?,
        val name: String?,
        val mime: String?,
        val size: Long?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "media_id" to media_id,
            "uri" to uri,
            "sha256" to sha256,
            "name" to name,
            "mime" to mime,
            "size" to size,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Attachment = Attachment(
                media_id = Proto.reqStr(m["media_id"]) ?: error("missing media_id"),
                uri = Proto.str(m["uri"]),
                sha256 = Proto.str(m["sha256"]),
                name = Proto.str(m["name"]),
                mime = Proto.str(m["mime"]),
                size = Proto.long(m["size"])
            )
        }
    }

    data class Message(
        val seq: Long,
        val msg_id: String?,
        val node: String,
        val profile: String?,
        val direction: String,
        val text: String,
        val at: String,
        val kind: String?,
        val media_id: String?,
        val media_url: String?,
        val reply_to: String?,
        val deleted: Boolean?,
        val attachments: List<Attachment>,
        val meta: Any??,
        val delivered_at: String?,
        val agent_read_at: String?,
        val client_at: Long?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "seq" to seq,
            "msg_id" to msg_id,
            "node" to node,
            "profile" to profile,
            "direction" to direction,
            "text" to text,
            "at" to at,
            "kind" to kind,
            "media_id" to media_id,
            "media_url" to media_url,
            "reply_to" to reply_to,
            "deleted" to deleted,
            "attachments" to attachments.map { it.toWire() },
            "meta" to meta,
            "delivered_at" to delivered_at,
            "agent_read_at" to agent_read_at,
            "client_at" to client_at,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Message = Message(
                seq = Proto.long(m["seq"]) ?: error("missing seq"),
                msg_id = Proto.str(m["msg_id"]),
                node = Proto.reqStr(m["node"]) ?: error("missing node"),
                profile = Proto.str(m["profile"]),
                direction = Proto.reqStr(m["direction"]) ?: error("missing direction"),
                text = Proto.reqStr(m["text"]) ?: error("missing text"),
                at = Proto.reqStr(m["at"]) ?: error("missing at"),
                kind = Proto.str(m["kind"]),
                media_id = Proto.str(m["media_id"]),
                media_url = Proto.str(m["media_url"]),
                reply_to = Proto.str(m["reply_to"]),
                deleted = Proto.bool(m["deleted"]),
                attachments = Proto.list(m["attachments"]).mapNotNull { Attachment.parse(Proto.obj(it) ?: emptyMap()) },
                meta = m["meta"],
                delivered_at = Proto.str(m["delivered_at"]),
                agent_read_at = Proto.str(m["agent_read_at"]),
                client_at = Proto.long(m["client_at"])
            )
        }
    }

    data class Target(
        val profile: String?,
        val node: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "profile" to profile,
            "node" to node,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Target = Target(
                profile = Proto.str(m["profile"]),
                node = Proto.str(m["node"])
            )
        }
    }

    data class DeltaPatch(
        val base_version_code: Int,
        val base_sha256: String,
        val url: String,
        val sha256: String,
        val bytes: Long
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "base_version_code" to base_version_code,
            "base_sha256" to base_sha256,
            "url" to url,
            "sha256" to sha256,
            "bytes" to bytes,
        )

        companion object {
            fun parse(m: Map<String, Any?>): DeltaPatch = DeltaPatch(
                base_version_code = Proto.int(m["base_version_code"]) ?: error("missing base_version_code"),
                base_sha256 = Proto.reqStr(m["base_sha256"]) ?: error("missing base_sha256"),
                url = Proto.reqStr(m["url"]) ?: error("missing url"),
                sha256 = Proto.reqStr(m["sha256"]) ?: error("missing sha256"),
                bytes = Proto.long(m["bytes"]) ?: error("missing bytes")
            )
        }
    }

    data class Release(
        val version_name: String,
        val version_code: Int,
        val build: Int?,
        val url: String,
        val url_public: String?,
        val sha256: String?,
        val size: Long?,
        val bytes: Long?,
        val notes: String?,
        val published_at: String?,
        val patch: DeltaPatch?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "version_name" to version_name,
            "version_code" to version_code,
            "build" to build,
            "url" to url,
            "url_public" to url_public,
            "sha256" to sha256,
            "size" to size,
            "bytes" to bytes,
            "notes" to notes,
            "published_at" to published_at,
            "patch" to patch?.toWire(),
        )

        companion object {
            fun parse(m: Map<String, Any?>): Release = Release(
                version_name = Proto.reqStr(m["version_name"]) ?: error("missing version_name"),
                version_code = Proto.int(m["version_code"]) ?: error("missing version_code"),
                build = Proto.int(m["build"]),
                url = Proto.reqStr(m["url"]) ?: error("missing url"),
                url_public = Proto.str(m["url_public"]),
                sha256 = Proto.str(m["sha256"]),
                size = Proto.long(m["size"]),
                bytes = Proto.long(m["bytes"]),
                notes = Proto.str(m["notes"]),
                published_at = Proto.str(m["published_at"]),
                patch = Proto.obj(m["patch"])?.let { DeltaPatch.parse(it) }
            )
        }
    }

    data class ProfileSubscription(
        val node: String,
        val profile: String
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "node" to node,
            "profile" to profile,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ProfileSubscription = ProfileSubscription(
                node = Proto.reqStr(m["node"]) ?: error("missing node"),
                profile = Proto.reqStr(m["profile"]) ?: error("missing profile")
            )
        }
    }

    /** 帧 `hello` */
    data class Hello(
        val op: String,
        val instance: String?,
        val agent_version: String?,
        val protocol: Int?,
        val node: String,
        val profiles: List<String>,
        val since_seq: Long,
        val cron: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "instance" to instance,
            "agent_version" to agent_version,
            "protocol" to protocol,
            "node" to node,
            "profiles" to profiles,
            "since_seq" to since_seq,
            "cron" to cron,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Hello = Hello(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                instance = Proto.str(m["instance"]),
                agent_version = Proto.str(m["agent_version"]),
                protocol = Proto.int(m["protocol"]),
                node = Proto.reqStr(m["node"]) ?: error("missing node"),
                profiles = Proto.list(m["profiles"]).mapNotNull { Proto.str(it) },
                since_seq = Proto.long(m["since_seq"]) ?: error("missing since_seq"),
                cron = Proto.bool(m["cron"])
            )
        }
    }

    /** 帧 `hello.app` */
    data class HelloApp(
        val op: String,
        val client_id: String?,
        val app_version: String?,
        val app_build: Int?,
        val platform: String?,
        val model: String?,
        val device_name: String?,
        val os_version: String?,
        val profiles: List<ProfileSubscription>,
        val since_seq: Long
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "client_id" to client_id,
            "app_version" to app_version,
            "app_build" to app_build,
            "platform" to platform,
            "model" to model,
            "device_name" to device_name,
            "os_version" to os_version,
            "profiles" to profiles.map { it.toWire() },
            "since_seq" to since_seq,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HelloApp = HelloApp(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                client_id = Proto.str(m["client_id"]),
                app_version = Proto.str(m["app_version"]),
                app_build = Proto.int(m["app_build"]),
                platform = Proto.str(m["platform"]),
                model = Proto.str(m["model"]),
                device_name = Proto.str(m["device_name"]),
                os_version = Proto.str(m["os_version"]),
                profiles = Proto.list(m["profiles"]).mapNotNull { ProfileSubscription.parse(Proto.obj(it) ?: emptyMap()) },
                since_seq = Proto.long(m["since_seq"]) ?: error("missing since_seq")
            )
        }
    }

    /** 帧 `hello.ack` */
    data class HelloAck(
        val op: String,
        val cursor: Long,
        val profile: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "cursor" to cursor,
            "profile" to profile,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HelloAck = HelloAck(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                cursor = Proto.long(m["cursor"]) ?: error("missing cursor"),
                profile = Proto.str(m["profile"])
            )
        }
    }

    /** 帧 `subscribe` */
    data class Subscribe(
        val op: String,
        val profiles: List<ProfileSubscription>
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profiles" to profiles.map { it.toWire() },
        )

        companion object {
            fun parse(m: Map<String, Any?>): Subscribe = Subscribe(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profiles = Proto.list(m["profiles"]).mapNotNull { ProfileSubscription.parse(Proto.obj(it) ?: emptyMap()) }
            )
        }
    }

    /** 帧 `deliver` */
    data class Deliver(
        val op: String,
        val seq: Long?,
        val msg_id: String?,
        val from: String?,
        val from_name: String?,
        val target: Target?,
        val text: String?,
        val media: String?,
        val attachments: List<Attachment>?,
        val kind: String?,
        val meta: Any??,
        val at: String?,
        val key: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "seq" to seq,
            "msg_id" to msg_id,
            "from" to from,
            "from_name" to from_name,
            "target" to target?.toWire(),
            "text" to text,
            "media" to media,
            "attachments" to attachments?.map { it.toWire() },
            "kind" to kind,
            "meta" to meta,
            "at" to at,
            "key" to key,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Deliver = Deliver(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                seq = Proto.long(m["seq"]),
                msg_id = Proto.str(m["msg_id"]),
                from = Proto.str(m["from"]),
                from_name = Proto.str(m["from_name"]),
                target = Proto.obj(m["target"])?.let { Target.parse(it) },
                text = Proto.str(m["text"]),
                media = Proto.str(m["media"]),
                attachments = if (m["attachments"] == null) null else Proto.list(m["attachments"]).mapNotNull { Attachment.parse(Proto.obj(it) ?: emptyMap()) },
                kind = Proto.str(m["kind"]),
                meta = m["meta"],
                at = Proto.str(m["at"]),
                key = Proto.str(m["key"])
            )
        }
    }

    /** 帧 `message` */
    data class MessageFrame(
        val op: String,
        val profile: String,
        val seq: Long,
        val direction: String,
        val text: String,
        val kind: String?,
        val msg_id: String?,
        val node: String?,
        val meta: Any??,
        val at: String,
        val delivered_at: String?,
        val agent_read_at: String?,
        val client_at: Long?,
        val reply_to: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profile" to profile,
            "seq" to seq,
            "direction" to direction,
            "text" to text,
            "kind" to kind,
            "msg_id" to msg_id,
            "node" to node,
            "meta" to meta,
            "at" to at,
            "delivered_at" to delivered_at,
            "agent_read_at" to agent_read_at,
            "client_at" to client_at,
            "reply_to" to reply_to,
        )

        companion object {
            fun parse(m: Map<String, Any?>): MessageFrame = MessageFrame(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profile = Proto.reqStr(m["profile"]) ?: error("missing profile"),
                seq = Proto.long(m["seq"]) ?: error("missing seq"),
                direction = Proto.reqStr(m["direction"]) ?: error("missing direction"),
                text = Proto.reqStr(m["text"]) ?: error("missing text"),
                kind = Proto.str(m["kind"]),
                msg_id = Proto.str(m["msg_id"]),
                node = Proto.str(m["node"]),
                meta = m["meta"],
                at = Proto.reqStr(m["at"]) ?: error("missing at"),
                delivered_at = Proto.str(m["delivered_at"]),
                agent_read_at = Proto.str(m["agent_read_at"]),
                client_at = Proto.long(m["client_at"]),
                reply_to = Proto.str(m["reply_to"])
            )
        }
    }

    /** 帧 `ack` */
    data class Ack(
        val op: String,
        val key: String,
        val seq: Long
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "seq" to seq,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Ack = Ack(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                seq = Proto.long(m["seq"]) ?: error("missing seq")
            )
        }
    }

    /** 帧 `read` */
    data class Read(
        val op: String,
        val key: String,
        val node: String?,
        val seq: Long
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "node" to node,
            "seq" to seq,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Read = Read(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                node = Proto.str(m["node"]),
                seq = Proto.long(m["seq"]) ?: error("missing seq")
            )
        }
    }

    /** 帧 `receipt` */
    data class Receipt(
        val op: String,
        val key: String,
        val seq: Long,
        val state: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "seq" to seq,
            "state" to state,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Receipt = Receipt(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                seq = Proto.long(m["seq"]) ?: error("missing seq"),
                state = Proto.str(m["state"])
            )
        }
    }

    /** 帧 `typing` */
    data class Typing(
        val op: String,
        val key: String,
        val on: Boolean
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "on" to on,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Typing = Typing(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                on = Proto.bool(m["on"]) ?: error("missing on")
            )
        }
    }

    /** 帧 `pull` */
    data class Pull(
        val op: String,
        val key: String?,
        val before: Long?,
        val limit: Int?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "before" to before,
            "limit" to limit,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Pull = Pull(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.str(m["key"]),
                before = Proto.long(m["before"]),
                limit = Proto.int(m["limit"])
            )
        }
    }

    /** 帧 `replay` */
    data class Replay(
        val op: String,
        val key: String,
        val messages: List<Message>,
        val more: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "messages" to messages.map { it.toWire() },
            "more" to more,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Replay = Replay(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                messages = Proto.list(m["messages"]).mapNotNull { Message.parse(Proto.obj(it) ?: emptyMap()) },
                more = Proto.bool(m["more"])
            )
        }
    }

    /** 帧 `message.deleted` */
    data class MessageDeleted(
        val op: String,
        val key: String,
        val seq: Long,
        val msg_id: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "key" to key,
            "seq" to seq,
            "msg_id" to msg_id,
        )

        companion object {
            fun parse(m: Map<String, Any?>): MessageDeleted = MessageDeleted(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                seq = Proto.long(m["seq"]) ?: error("missing seq"),
                msg_id = Proto.str(m["msg_id"])
            )
        }
    }

    /** 帧 `error` */
    data class ErrorFrame(
        val op: String,
        val code: String?,
        val message: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "code" to code,
            "message" to message,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ErrorFrame = ErrorFrame(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                code = Proto.str(m["code"]),
                message = Proto.str(m["message"])
            )
        }
    }

    /** 帧 `ping` */
    data class Ping(
        val op: String,
        val node: String?,
        val since_seq: Long?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "since_seq" to since_seq,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Ping = Ping(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                since_seq = Proto.long(m["since_seq"])
            )
        }
    }

    /** 帧 `pong` */
    data class Pong(
        val op: String
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Pong = Pong(
                op = Proto.reqStr(m["op"]) ?: error("missing op")
            )
        }
    }

    /** 帧 `auth.challenge` */
    data class AuthChallenge(
        val op: String,
        val nonce: String?,
        val ts: Long?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "nonce" to nonce,
            "ts" to ts,
        )

        companion object {
            fun parse(m: Map<String, Any?>): AuthChallenge = AuthChallenge(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                nonce = Proto.str(m["nonce"]),
                ts = Proto.long(m["ts"])
            )
        }
    }

    /** 帧 `auth` */
    data class Auth(
        val op: String,
        val nonce: String,
        val ts: Long,
        val mac: String
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "nonce" to nonce,
            "ts" to ts,
            "mac" to mac,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Auth = Auth(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                nonce = Proto.reqStr(m["nonce"]) ?: error("missing nonce"),
                ts = Proto.long(m["ts"]) ?: error("missing ts"),
                mac = Proto.reqStr(m["mac"]) ?: error("missing mac")
            )
        }
    }

    /** 帧 `auth.ok` */
    data class AuthOk(
        val op: String,
        val device_id: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "device_id" to device_id,
        )

        companion object {
            fun parse(m: Map<String, Any?>): AuthOk = AuthOk(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                device_id = Proto.str(m["device_id"])
            )
        }
    }

    /** 帧 `device.revoked` */
    data class DeviceRevoked(
        val op: String,
        val device_id: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "device_id" to device_id,
        )

        companion object {
            fun parse(m: Map<String, Any?>): DeviceRevoked = DeviceRevoked(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                device_id = Proto.str(m["device_id"])
            )
        }
    }

    /** 帧 `approval` */
    data class Approval(
        val op: String,
        val profile: String,
        val seq: Long,
        val direction: String,
        val text: String?,
        val kind: String?,
        val meta: Any??,
        val node: String?,
        val at: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profile" to profile,
            "seq" to seq,
            "direction" to direction,
            "text" to text,
            "kind" to kind,
            "meta" to meta,
            "node" to node,
            "at" to at,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Approval = Approval(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profile = Proto.reqStr(m["profile"]) ?: error("missing profile"),
                seq = Proto.long(m["seq"]) ?: error("missing seq"),
                direction = Proto.reqStr(m["direction"]) ?: error("missing direction"),
                text = Proto.str(m["text"]),
                kind = Proto.str(m["kind"]),
                meta = m["meta"],
                node = Proto.str(m["node"]),
                at = Proto.str(m["at"])
            )
        }
    }

    /** 帧 `approval.resolve` */
    data class ApprovalResolve(
        val op: String,
        val session_key: String,
        val card_id: String?,
        val choice: String
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "session_key" to session_key,
            "card_id" to card_id,
            "choice" to choice,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ApprovalResolve = ApprovalResolve(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                session_key = Proto.reqStr(m["session_key"]) ?: error("missing session_key"),
                card_id = Proto.str(m["card_id"]),
                choice = Proto.reqStr(m["choice"]) ?: error("missing choice")
            )
        }
    }

    /** 帧 `approval.resolved` */
    data class ApprovalResolved(
        val op: String,
        val seq: Long?,
        val session_key: String?,
        val card_id: String?,
        val node: String?,
        val profile: String?,
        val choice: String?,
        val resolved: Int?,
        val result_text: String?,
        val state: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "seq" to seq,
            "session_key" to session_key,
            "card_id" to card_id,
            "node" to node,
            "profile" to profile,
            "choice" to choice,
            "resolved" to resolved,
            "result_text" to result_text,
            "state" to state,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ApprovalResolved = ApprovalResolved(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                seq = Proto.long(m["seq"]),
                session_key = Proto.str(m["session_key"]),
                card_id = Proto.str(m["card_id"]),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"]),
                choice = Proto.str(m["choice"]),
                resolved = Proto.int(m["resolved"]),
                result_text = Proto.str(m["result_text"]),
                state = Proto.str(m["state"])
            )
        }
    }

    /** 帧 `card` */
    data class Card(
        val op: String,
        val profile: String,
        val seq: Long,
        val direction: String,
        val text: String?,
        val kind: String?,
        val meta: Any??,
        val node: String?,
        val at: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profile" to profile,
            "seq" to seq,
            "direction" to direction,
            "text" to text,
            "kind" to kind,
            "meta" to meta,
            "node" to node,
            "at" to at,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Card = Card(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profile = Proto.reqStr(m["profile"]) ?: error("missing profile"),
                seq = Proto.long(m["seq"]) ?: error("missing seq"),
                direction = Proto.reqStr(m["direction"]) ?: error("missing direction"),
                text = Proto.str(m["text"]),
                kind = Proto.str(m["kind"]),
                meta = m["meta"],
                node = Proto.str(m["node"]),
                at = Proto.str(m["at"])
            )
        }
    }

    /** 帧 `card.resolve` */
    data class CardResolve(
        val op: String,
        val card_id: String,
        val value: Any??
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "card_id" to card_id,
            "value" to value,
        )

        companion object {
            fun parse(m: Map<String, Any?>): CardResolve = CardResolve(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                card_id = Proto.reqStr(m["card_id"]) ?: error("missing card_id"),
                value = m["value"]
            )
        }
    }

    /** 帧 `card.resolved` */
    data class CardResolved(
        val op: String,
        val card_id: String,
        val value: Any??,
        val seq: Long?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "card_id" to card_id,
            "value" to value,
            "seq" to seq,
        )

        companion object {
            fun parse(m: Map<String, Any?>): CardResolved = CardResolved(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                card_id = Proto.reqStr(m["card_id"]) ?: error("missing card_id"),
                value = m["value"],
                seq = Proto.long(m["seq"])
            )
        }
    }

    /** 帧 `audit` */
    data class Audit(
        val op: String,
        val seq: Long?,
        val node: String?,
        val profile: String?,
        val tool_name: String?,
        val status: String?,
        val result_summary: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "seq" to seq,
            "node" to node,
            "profile" to profile,
            "tool_name" to tool_name,
            "status" to status,
            "result_summary" to result_summary,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Audit = Audit(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                seq = Proto.long(m["seq"]),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"]),
                tool_name = Proto.str(m["tool_name"]),
                status = Proto.str(m["status"]),
                result_summary = Proto.str(m["result_summary"])
            )
        }
    }

    /** 帧 `card.choice` */
    data class CardChoice(
        val op: String,
        val label: String?,
        val value: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "label" to label,
            "value" to value,
        )

        companion object {
            fun parse(m: Map<String, Any?>): CardChoice = CardChoice(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                label = Proto.str(m["label"]),
                value = Proto.str(m["value"])
            )
        }
    }

    /** 帧 `conversation.deleted` */
    data class ConversationDeleted(
        val op: String,
        val node: String?,
        val profile: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "profile" to profile,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ConversationDeleted = ConversationDeleted(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"])
            )
        }
    }

    /** 帧 `handoff.alert` */
    data class HandoffAlert(
        val op: String,
        val profile: String?,
        val models: Any??
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profile" to profile,
            "models" to models,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HandoffAlert = HandoffAlert(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profile = Proto.str(m["profile"]),
                models = m["models"]
            )
        }
    }

    /** 帧 `handoff.config` */
    data class HandoffConfig(
        val op: String,
        val enabled: Boolean?,
        val models: Any??
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "enabled" to enabled,
            "models" to models,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HandoffConfig = HandoffConfig(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                enabled = Proto.bool(m["enabled"]),
                models = m["models"]
            )
        }
    }

    /** 帧 `handoff.progress` */
    data class HandoffProgress(
        val op: String,
        val node: String?,
        val profile: String?,
        val step: String?,
        val note: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "profile" to profile,
            "step" to step,
            "note" to note,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HandoffProgress = HandoffProgress(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"]),
                step = Proto.str(m["step"]),
                note = Proto.str(m["note"])
            )
        }
    }

    /** 帧 `handoff.resolved` */
    data class HandoffResolved(
        val op: String,
        val node: String?,
        val profile: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "profile" to profile,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HandoffResolved = HandoffResolved(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"])
            )
        }
    }

    /** 帧 `handoff.running` */
    data class HandoffRunning(
        val op: String,
        val node: String?,
        val profile: String?,
        val started: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "profile" to profile,
            "started" to started,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HandoffRunning = HandoffRunning(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"]),
                started = Proto.bool(m["started"])
            )
        }
    }

    /** 帧 `manifest` */
    data class Manifest(
        val op: String,
        val node: String?,
        val apps: Any??
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "apps" to apps,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Manifest = Manifest(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                apps = m["apps"]
            )
        }
    }

    /** 帧 `manifest.remove` */
    data class ManifestRemove(
        val op: String,
        val node: String?,
        val slug: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "slug" to slug,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ManifestRemove = ManifestRemove(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                slug = Proto.str(m["slug"])
            )
        }
    }

    /** 帧 `manifest.upsert` */
    data class ManifestUpsert(
        val op: String,
        val node: String?,
        val apps: Any??
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "apps" to apps,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ManifestUpsert = ManifestUpsert(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                apps = m["apps"]
            )
        }
    }

    /** 帧 `models` */
    data class Models(
        val op: String,
        val node: String?,
        val providers: Any??,
        val typing: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "providers" to providers,
            "typing" to typing,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Models = Models(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                providers = m["providers"],
                typing = Proto.bool(m["typing"])
            )
        }
    }

    /** 帧 `presence` */
    data class Presence(
        val op: String,
        val node: String?,
        val online: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "node" to node,
            "online" to online,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Presence = Presence(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                node = Proto.str(m["node"]),
                online = Proto.bool(m["online"])
            )
        }
    }

    /** 帧 `relay.closed` */
    data class RelayClosed(
        val op: String,
        val id: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "id" to id,
        )

        companion object {
            fun parse(m: Map<String, Any?>): RelayClosed = RelayClosed(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                id = Proto.str(m["id"])
            )
        }
    }

    /** 帧 `relay.data` */
    data class RelayData(
        val op: String,
        val id: String?,
        val data: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "id" to id,
            "data" to data,
        )

        companion object {
            fun parse(m: Map<String, Any?>): RelayData = RelayData(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                id = Proto.str(m["id"]),
                data = Proto.str(m["data"])
            )
        }
    }

    /** 帧 `relay.error` */
    data class RelayError(
        val op: String,
        val id: String?,
        val error: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "id" to id,
            "error" to error,
        )

        companion object {
            fun parse(m: Map<String, Any?>): RelayError = RelayError(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                id = Proto.str(m["id"]),
                error = Proto.str(m["error"])
            )
        }
    }

    /** 帧 `server.restarting` */
    data class ServerRestarting(
        val op: String,
        val at: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "at" to at,
        )

        companion object {
            fun parse(m: Map<String, Any?>): ServerRestarting = ServerRestarting(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                at = Proto.str(m["at"])
            )
        }
    }

    /** 帧 `stop` */
    data class Stop(
        val op: String,
        val profile: String?,
        val target: Any??,
        val ok: Boolean?,
        val error: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profile" to profile,
            "target" to target,
            "ok" to ok,
            "error" to error,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Stop = Stop(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profile = Proto.str(m["profile"]),
                target = m["target"],
                ok = Proto.bool(m["ok"]),
                error = Proto.str(m["error"])
            )
        }
    }

    /** 帧 `stop.ack` */
    data class StopAck(
        val op: String,
        val profile: String?,
        val target: Any??,
        val stopped: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "profile" to profile,
            "target" to target,
            "stopped" to stopped,
        )

        companion object {
            fun parse(m: Map<String, Any?>): StopAck = StopAck(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                profile = Proto.str(m["profile"]),
                target = m["target"],
                stopped = Proto.bool(m["stopped"])
            )
        }
    }

    /** 帧 `stream` */
    data class Stream(
        val op: String,
        val seq: Long?,
        val node: String?,
        val profile: String?,
        val text: String,
        val kind: String?,
        val direction: String?,
        val final: Boolean?,
        val reply_to: String?,
        val msg_id: String?,
        val audit: Any??
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "op" to op,
            "seq" to seq,
            "node" to node,
            "profile" to profile,
            "text" to text,
            "kind" to kind,
            "direction" to direction,
            "final" to final,
            "reply_to" to reply_to,
            "msg_id" to msg_id,
            "audit" to audit,
        )

        companion object {
            fun parse(m: Map<String, Any?>): Stream = Stream(
                op = Proto.reqStr(m["op"]) ?: error("missing op"),
                seq = Proto.long(m["seq"]),
                node = Proto.str(m["node"]),
                profile = Proto.str(m["profile"]),
                text = Proto.reqStr(m["text"]) ?: error("missing text"),
                kind = Proto.str(m["kind"]),
                direction = Proto.str(m["direction"]),
                final = Proto.bool(m["final"]),
                reply_to = Proto.str(m["reply_to"]),
                msg_id = Proto.str(m["msg_id"]),
                audit = m["audit"]
            )
        }
    }

    /** HTTP `GET /api/v1/app-version` */
    data class HttpAppVersion(
        val platform: String?,
        val version_name: String,
        val version_code: Int,
        val build: Int?,
        val url: String,
        val url_public: String?,
        val sha256: String?,
        val size: Long?,
        val bytes: Long?,
        val notes: String?,
        val published_at: String?,
        val patch: DeltaPatch?,
        val debug: Release?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "platform" to platform,
            "version_name" to version_name,
            "version_code" to version_code,
            "build" to build,
            "url" to url,
            "url_public" to url_public,
            "sha256" to sha256,
            "size" to size,
            "bytes" to bytes,
            "notes" to notes,
            "published_at" to published_at,
            "patch" to patch?.toWire(),
            "debug" to debug?.toWire(),
        )

        companion object {
            fun parse(m: Map<String, Any?>): HttpAppVersion = HttpAppVersion(
                platform = Proto.str(m["platform"]),
                version_name = Proto.reqStr(m["version_name"]) ?: error("missing version_name"),
                version_code = Proto.int(m["version_code"]) ?: error("missing version_code"),
                build = Proto.int(m["build"]),
                url = Proto.reqStr(m["url"]) ?: error("missing url"),
                url_public = Proto.str(m["url_public"]),
                sha256 = Proto.str(m["sha256"]),
                size = Proto.long(m["size"]),
                bytes = Proto.long(m["bytes"]),
                notes = Proto.str(m["notes"]),
                published_at = Proto.str(m["published_at"]),
                patch = Proto.obj(m["patch"])?.let { DeltaPatch.parse(it) },
                debug = Proto.obj(m["debug"])?.let { Release.parse(it) }
            )
        }
    }

    /** HTTP `GET /api/v1/endpoints` */
    data class HttpEndpoints(
        val endpoints: List<String>,
        val cert_pin: String?,
        val cert_pins: List<String>?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "endpoints" to endpoints,
            "cert_pin" to cert_pin,
            "cert_pins" to cert_pins,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HttpEndpoints = HttpEndpoints(
                endpoints = Proto.list(m["endpoints"]).mapNotNull { Proto.str(it) },
                cert_pin = Proto.str(m["cert_pin"]),
                cert_pins = if (m["cert_pins"] == null) null else Proto.list(m["cert_pins"]).mapNotNull { Proto.str(it) }
            )
        }
    }

    /** HTTP `POST /api/v1/send` */
    data class HttpSend(
        val key: String,
        val text: String,
        val client_msg_id: String?,
        val reply_to: String?,
        val attachments: List<Attachment>?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "key" to key,
            "text" to text,
            "client_msg_id" to client_msg_id,
            "reply_to" to reply_to,
            "attachments" to attachments?.map { it.toWire() },
        )

        companion object {
            fun parse(m: Map<String, Any?>): HttpSend = HttpSend(
                key = Proto.reqStr(m["key"]) ?: error("missing key"),
                text = Proto.reqStr(m["text"]) ?: error("missing text"),
                client_msg_id = Proto.str(m["client_msg_id"]),
                reply_to = Proto.str(m["reply_to"]),
                attachments = if (m["attachments"] == null) null else Proto.list(m["attachments"]).mapNotNull { Attachment.parse(Proto.obj(it) ?: emptyMap()) }
            )
        }
    }

    /** HTTP `GET /api/v1/messages` */
    data class HttpMessagesPage(
        val messages: List<Message>,
        val more: Boolean?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "messages" to messages.map { it.toWire() },
            "more" to more,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HttpMessagesPage = HttpMessagesPage(
                messages = Proto.list(m["messages"]).mapNotNull { Message.parse(Proto.obj(it) ?: emptyMap()) },
                more = Proto.bool(m["more"])
            )
        }
    }

    /** HTTP `POST /api/v1/pairing/redeem` */
    data class HttpPairingRedeem(
        val code: String,
        val device_name: String?,
        val platform: String?,
        val model: String?
    ) {
        fun toWire(): Map<String, Any?> = mapOf(
            "code" to code,
            "device_name" to device_name,
            "platform" to platform,
            "model" to model,
        )

        companion object {
            fun parse(m: Map<String, Any?>): HttpPairingRedeem = HttpPairingRedeem(
                code = Proto.reqStr(m["code"]) ?: error("missing code"),
                device_name = Proto.str(m["device_name"]),
                platform = Proto.str(m["platform"]),
                model = Proto.str(m["model"])
            )
        }
    }

}
