package cd.hermes.hermeslink

/**
 * The one place a chat-list preview is built.
 *
 * It exists because the preview used to be produced in three different ways: the gateway's SQL took
 * `left(text, 120)` with its newlines intact, the socket path took `text.take(120)` the same way,
 * and the send path did `replace('\n', ' ')`. The same message therefore showed up as two lines or
 * one line depending on which code path had written it last — a contact row visibly re-flowing for
 * no reason the user could see.
 *
 * Collapsing every whitespace run (newlines, tabs, ideographic spaces) to a single space makes the
 * preview a pure function of the message text: the row's height no longer depends on how the data
 * arrived, and a multi-line agent answer cannot blow up the list.
 */
fun previewOf(text: String?, limit: Int = 120): String {
    if (text.isNullOrEmpty()) return ""
    val collapsed = StringBuilder(text.length)
    var lastWasSpace = false
    for (ch in text) {
        // isWhitespace covers '\n', '\r', '\t' and U+3000 (the ideographic space CJK agents emit).
        if (ch.isWhitespace()) {
            if (!lastWasSpace && collapsed.isNotEmpty()) collapsed.append(' ')
            lastWasSpace = true
        } else {
            collapsed.append(ch)
            lastWasSpace = false
        }
    }
    return collapsed.toString().trim().take(limit)
}

/**
 * The chat-list preview for a message that may carry attachments but no text.
 *
 * A pure-attachment message has an empty `text`, so [previewOf] alone returned "" and the list
 * fell back to its empty state (`ContactsScreen`: 「还没有消息 / No messages yet」) for a chat that
 * HAD received the file. The owner read exactly that as "手册还没发给我" (2026-11-28) while the
 * manual sat in the chat, delivered (`messages.delivered_at` set, `text` length 0). The bubble and
 * the notification already handled the empty-text-with-attachment shape (`MessageBubble`'s
 * `mediaOnly`; `Notify.message`'s `notify_photo` / `notify_file`); the list was the one place that
 * did not, so an incoming file stayed invisible until the chat was opened — and the same shape
 * affects every pure-attachment push.
 *
 * [photoLabel] / [fileLabel] come from the caller so the list and the notification banner read the
 * same words (they are the very strings `Notify` uses). A non-image attachment also names the file:
 * "[File] handbook-v2.md" tells the reader what arrived; a bare marker does not.
 */
fun previewOfMessage(
    text: String?,
    attachments: List<AttachmentRef>,
    media: String?,
    photoLabel: String,
    fileLabel: String,
): String {
    val body = previewOf(text)
    if (body.isNotBlank()) return body
    if (attachments.isNotEmpty()) {
        if (attachments.any { isImageAttachment(it) }) return photoLabel
        val named = attachments.firstOrNull { !it.name.isNullOrBlank() }?.name
        return if (named != null) "$fileLabel $named" else fileLabel
    }
    // Legacy protocol-v1 shape: the bare `media` URL is always a picture (drawnAttachments' rule).
    return if (!media.isNullOrBlank()) photoLabel else ""
}
