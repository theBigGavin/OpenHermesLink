package cd.hermes.hermeslink.data

import cd.hermes.hermeslink.AttachmentRef
import cd.hermes.hermeslink.GatewayApi
import cd.hermes.hermeslink.Message
import cd.hermes.hermeslink.Wire
import org.json.JSONArray
import org.json.JSONObject

/**
 * Conversion between the wire model ([Message]) and the Room cache row ([MessageEntity]).
 *
 * The cache exists so opening a chat does not depend on the network: `seedHistory()` paints
 * from Room first and only then asks the gateway for what is newer. That is why the two
 * payloads that used to live only in the frame's JSON — ordered `attachments` and the approval
 * `meta` — are columns here. Without them a picture message re-opened offline showed the text
 * and no image, and an approval card lost its buttons on restart.
 */
object MessageMapper {

    /**
     * `messages.attachments` as the app stores it. Same shape the gateway emits, so
     * [GatewayApi.parseAttachments] reads both sides with one parser.
     */
    fun encodeAttachments(list: List<AttachmentRef>): String? {
        if (list.isEmpty()) return null
        val arr = JSONArray()
        list.forEach {
            // Every field the gateway sends has to survive the cache: writing only uri+sha256
            // meant a cold start handed the bubble an attachment with no name and no mime, so a
            // PDF showed the media id as its filename and could not be classified (found on the
            // emulator: the downloaded file was named `xEmXqm5…` instead of `acceptance.pdf`).
            arr.put(
                JSONObject().put("uri", it.uri).put("sha256", it.sha256).put("name", it.name)
                    .put("mime", it.mime).put("size", it.size)
            )
        }
        return arr.toString()
    }

    fun decodeAttachments(json: String?): List<AttachmentRef> = GatewayApi.parseAttachments(json)

    fun toEntity(message: Message): MessageEntity = MessageEntity(
        // seq is a gateway-wide sequence, so an empty node is still a unique key; the real
        // value comes from the frame's `node` / the REST row's `node_id`.
        node = message.node.orEmpty(),
        profile = message.profile.orEmpty(),
        seq = message.seq,
        direction = message.direction,
        text = message.text,
        replyTo = message.replyTo,
        kind = message.kind,
        mediaUrl = message.media,
        createdAtMs = message.createdAtMs ?: 0L,
        attachmentsJson = encodeAttachments(message.attachments),
        metaJson = message.meta?.toString(),
        clientAtMs = message.clientAtMs,
        msgId = message.msgId,
        deliveredAt = message.deliveredAt,
        agentReadAt = message.agentReadAt,
    )

    fun toMessage(entity: MessageEntity): Message = Message(
        seq = entity.seq,
        msgId = entity.msgId,
        direction = entity.direction,
        text = entity.text,
        replyTo = entity.replyTo,
        kind = entity.kind,
        // The wire paths normalise media with Wire.nullable: `optString` turns a JSON null into the
        // string "null" (not blank), which MessageBubble's `media?.let` then treats as "has an
        // image" and draws a black tile that opens the viewer on tap. The cache boundary must apply
        // the same rule, or a cold start differs from a live frame.
        media = Wire.nullable(entity.mediaUrl),
        node = entity.node.ifBlank { null },
        profile = entity.profile,
        attachments = decodeAttachments(entity.attachmentsJson),
        deliveredAt = entity.deliveredAt,
        agentReadAt = entity.agentReadAt,
        meta = entity.metaJson?.let { runCatching { JSONObject(it) }.getOrNull() },
        createdAtMs = entity.createdAtMs.takeIf { it > 0 },
        clientAtMs = entity.clientAtMs,
        // Room has no `at` column, and the bubble's clock line is rendered from it: rows restored
        // from the cache showed no timestamp at all (owner-reported). Derive it back from the epoch
        // column so cached and live bubbles look identical.
        at = entity.createdAtMs.takeIf { it > 0 }
            ?.let { java.time.Instant.ofEpochMilli(it).toString() },
    )
}
