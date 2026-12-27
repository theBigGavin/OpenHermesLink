package cd.hermes.hermeslink

import android.util.Log
import cd.hermes.hermeslink.data.HermesDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/*
 * 发件箱（撤销窗口 / 重试）与草稿、附件暂存、分享这一块从 Link.kt 搬出来
 * （文件体量棘轮：Link.kt 只许变小，见 tools/check_file_sizes.py）。
 *
 * 只是逻辑搬走：`outbox` / `appContext` 这些私有状态仍留在 Link.kt（特性锚点在那边），
 * 这里经既有 internal 访问器 `outboxOrNull()` / `appCtxOrNull()` 拿到同一份实例，
 * 行为与搬走前逐字一致，调用点（`Link.withdrawMessage(...)` 等）写法不变。
 */

private const val TAG = "HermesLink"

/** Share exactly the messages the user ticked; returns the public URL. */
suspend fun Link.shareSelected(node: String, profile: String, seqs: List<Long>): Result<String> =
    withContext(Dispatchers.IO) {
        val client = api
        if (client == null) {
            Result.failure<String>(GatewayException("link not configured"))
        } else if (seqs.isEmpty()) {
            Result.failure<String>(IllegalStateException("nothing selected"))
        } else {
            try {
                Result.success(client.createShareSelected(node, profile, seqs.sorted()))
            } catch (e: Exception) {
                Result.failure<String>(e)
            }
        }
    }

/** Share the last [count] messages of a chat; returns the public URL. */
suspend fun Link.shareRecent(node: String, profile: String, count: Int = 20): Result<String> =
    withContext(Dispatchers.IO) {
        val client = api
        if (client == null) {
            Result.failure<String>(GatewayException("link not configured"))
        } else {
            try {
                val list = messagesFor(node, profile)
                val to = list.maxOfOrNull { it.seq }
                if (to == null) {
                    Result.failure<String>(IllegalStateException("no messages to share"))
                } else {
                    val from = list.minOf { it.seq }.coerceAtLeast(to - count)
                    Result.success(client.createShare(node, profile, from, to))
                }
            } catch (e: Exception) {
                Result.failure<String>(e)
            }
        }
    }

/**
 * Stage picked media for the composer: copy into the cache and hash it, so the content URI's
 * read permission expiring (process death, reboot) cannot strand a pending message, and the
 * hash is ready for the 秒传 check at dispatch time. Runs off the main thread.
 */
suspend fun Link.stageAttachments(
    uris: List<android.net.Uri>,
): List<cd.hermes.hermeslink.data.StagedAttachment> = withContext(Dispatchers.IO) {
    val ctx = appCtxOrNull() ?: return@withContext emptyList()
    val dir = java.io.File(ctx.cacheDir, "staged").apply { mkdirs() }
    uris.mapNotNull { uri ->
        runCatching {
            val resolver = ctx.contentResolver
            val mime = resolver.getType(uri) ?: "application/octet-stream"
            val name = runCatching {
                resolver.query(uri, null, null, null, null)?.use { c ->
                    val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (c.moveToFirst() && i >= 0) c.getString(i) else null
                }
            }.getOrNull() ?: "attachment"
            // Stream to the cache while hashing (report P1-2): reading the whole file into
            // memory meant a 50MB log cost two large buffers (staging + upload) and could OOM
            // on a phone. DigestInputStream keeps it to one 64KB chunk.
            val md = java.security.MessageDigest.getInstance("SHA-256")
            val tmp = java.io.File(dir, "stage-${System.nanoTime()}")
            val bytes = resolver.openInputStream(uri)?.use { input ->
                java.security.DigestInputStream(input, md).use { digesting ->
                    tmp.outputStream().use { out -> digesting.copyTo(out, 64 * 1024) }
                }
                tmp.length()
            } ?: run {
                tmp.delete()
                throw GatewayException("cannot read the picked file")
            }
            val sha = md.digest().joinToString("") { "%02x".format(it) }
            val file = java.io.File(dir, "${sha.take(16)}-${System.nanoTime()}")
            if (!tmp.renameTo(file)) {
                tmp.copyTo(file, overwrite = true)
                tmp.delete()
            }
            cd.hermes.hermeslink.data.StagedAttachment(
                path = file.absolutePath, sha256 = sha, name = name,
                bytes = bytes, mime = mime,
            )
        }.onFailure { Log.w(TAG, "stage failed for $uri: ${it.message}") }.getOrNull()
    }
}

/** Delete staged cache files the user discarded from the composer. */
fun Link.discardStaged(items: List<cd.hermes.hermeslink.data.StagedAttachment>) {
    items.forEach { it.path?.let { p -> runCatching { java.io.File(p).delete() } } }
}

/** Withdraw a message still in its 60s window. No-op if it has already been sent. */
/** Withdraw inside the window. Returns the row (text + staged attachments) so the caller can
 *  put it in the composer and offer an undo; null once the message has been dispatched. */
suspend fun Link.withdrawMessage(clientMsgId: String): cd.hermes.hermeslink.data.OutboxEntity? =
    outboxOrNull()?.withdraw(clientMsgId)

/** Snackbar "撤销" — the withdrew row goes back into the window, files untouched. */
suspend fun Link.undoWithdraw(clientMsgId: String): Boolean =
    outboxOrNull()?.undoWithdraw(clientMsgId) ?: false

/** Undo window over: the message never existed. Drops the row and its staged files. */
suspend fun Link.discardWithdrawn(clientMsgId: String) {
    outboxOrNull()?.discardWithdrawn(clientMsgId)
}

/** Edit a message still in its 60s window; the window itself is NOT extended. */
suspend fun Link.editMessage(clientMsgId: String, newText: String): Boolean =
    outboxOrNull()?.editLocal(clientMsgId, newText) ?: false

/** Send immediately (skip the grace), or retry a previously-failed row. */
suspend fun Link.fireNow(clientMsgId: String): Boolean =
    outboxOrNull()?.fireNow(clientMsgId) ?: false

/** Live view of pending + in-flight rows for one profile. UI uses this for the local bubble list. */
fun Link.observeOutbox(node: String, profile: String) = outboxOrNull()?.observe(node, profile)

/** Persist a draft per chat profile, staged attachments included. */
suspend fun Link.setDraft(
    node: String,
    profile: String,
    text: String,
    attachments: List<cd.hermes.hermeslink.data.StagedAttachment> = emptyList(),
) {
    val ctx = appCtxOrNull() ?: return
    val db = HermesDatabase.get(ctx)
    if (text.isEmpty() && attachments.isEmpty()) db.draftDao().clear(node, profile) else db.draftDao().upsert(
        cd.hermes.hermeslink.data.DraftEntity(
            profile = profile,
            node = node,
            text = text,
            attachmentsJson = if (attachments.isEmpty()) null
                else cd.hermes.hermeslink.data.OutboxManager.encodeAttachments(attachments),
            updatedAtMs = System.currentTimeMillis(),
        )
    )
}

fun Link.saveDraftAsync(
    node: String,
    profile: String,
    text: String,
    attachments: List<cd.hermes.hermeslink.data.StagedAttachment> = emptyList(),
) {
    scope.launch { runCatching { setDraft(node, profile, text, attachments) } }
}

suspend fun Link.getDraft(node: String, profile: String): cd.hermes.hermeslink.data.DraftEntity? {
    val ctx = appCtxOrNull() ?: return null
    val db = HermesDatabase.get(ctx)
    return db.draftDao().observe(node, profile).firstOrNull()
}
