package cd.hermes.hermeslink

import cd.hermes.hermeslink.data.StagedAttachment
import kotlinx.coroutines.launch

/*
 * A-391 —— 发送/上传与三处 fetch 的**应用级作用域**入口，从 Link.kt 搬出来（体量棘轮：Link.kt 只许变小）。
 *
 * 设计口径（owner 2026-11-24）：队列、在途传输、后台对账都属于**应用**，不属于某一张页面。
 * 页面生命周期不得取消在途传输；取消只能等价于「未完成、可恢复」，绝不等价于「重新开始」。
 *
 * outbox worker 本来就在 [Link.scope] 上跑；[outboxSend] 只是把 `initOutbox` 的 sendFn 主体
 * 原样搬出来（调用点的行为不变），顺手让 Link.kt 不再继续涨。
 *
 * 三处 fetch（会话历史 / 决策 / 待决队列）此前挂在组合 scope 上，用户一离开页面请求就被取消，
 * 诊断里落成 `rememberCoroutineScope left the composition`。现在统一从应用级 scope 发起；
 * 各自的重试/可见错误仍由原有 UI 兜底。
 */

/**
 * The outbox's `sendFn`. Resolve staged attachments into server media_ids (秒传 check, then the
 * resumable upload), then POST the message and build the server-shape attachment list the cache
 * and bubble render.
 *
 * Moved verbatim out of `initOutbox` — this body always ran on the outbox worker's application
 * scope, so moving it changes no behaviour; it only stops Link.kt from growing.
 */
internal suspend fun Link.outboxSend(
    node: String,
    profile: String,
    text: String,
    msgId: String,
    media: String?,
    attachments: List<StagedAttachment>,
    replyTo: String?,
    clientAt: Long,
): Triple<Long, Boolean, List<AttachmentRef>> {
    val api = apiOrThrow()
    // Resolve staged files into server media_ids: hash-first (秒传), upload on miss. Nothing here
    // ran before the undo window ended, so a withdrawn picture never touches the server at all.
    val ids = attachments.map { att ->
        att.mediaId ?: run {
            val existing = att.sha256.takeIf { it.isNotBlank() }
                ?.let { runCatching { api.checkMedia(it) }.getOrNull() }
            existing ?: run {
                // A staged file can legitimately vanish (withdrawn, cache evicted). That is NOT
                // transient: retrying would fail identically forever and bury the real error in
                // the log. 410 marks it terminal, so the row lands in FAILED and the user sees
                // "tap to retry" once.
                val path = att.path
                    ?: throw GatewayException("staged attachment is gone (withdrawn)", 410)
                val file = java.io.File(path)
                if (!file.isFile) throw GatewayException("staged file missing: $path", 410)
                // Streamed from disk; chunked + resumable on a bad link (A-377) so a large
                // attachment finishes without re-sending bytes.
                api.uploadMediaResumable(file, att.mime, att.sha256, att.name)
            }
        }
    }
    val (seq, delivered) = api.send(
        node, profile, text, msgId = msgId, media = media, attachmentIds = ids,
        // §P1-3: the reply anchor has to reach the gateway, or the bubble shows no quote header.
        replyTo = replyTo,
        clientId = appCtxOrNull()?.let { secureStore(it).clientId } ?: "",
        // Tap time in the *server's* clock, so it compares directly with the agent's reply stamps.
        clientAt = clientAt + serverTimeOffsetMs,
    )
    // The server-shape attachment list the cache and bubble render, so a just-sent picture shows
    // without a history re-sync. The URI is rewritten to the direct origin by Link.mediaUrl at
    // render time, so the base here only has to name the right media path.
    val base = activeEndpoint.value.ifBlank { server }.trimEnd('/')
    val refs = attachments.zip(ids).map { (att, mid) ->
        AttachmentRef(
            uri = "$base/m/$mid",
            sha256 = att.sha256,
            name = att.name,
            mime = att.mime,
            size = att.bytes,
        )
    }
    return Triple(seq, delivered, refs)
}

/** 会话历史对账走应用级 scope：离开会话不得取消在途抓取（A-391）。 */
fun Link.seedHistoryInBackground(node: String, profile: String) {
    scope.launch {
        // `api` is built asynchronously in Link.start, so a chat opened by deep link on a cold
        // start composes before the client exists. seedHistory() then returned on `api ?: return`
        // and this — the only history fetch a freshly opened chat makes — was dropped, leaving the
        // first page to arrive whenever something else happened to trigger a pull (the gate's
        // first-paint seededAtMs spiked to 13557ms against a 2500ms budget). Wait for the client
        // (bounded) so the fetch lands instead of being lost to the start race.
        if (awaitApi() == null) return@launch
        runCatching { seedHistory(node, profile) }
    }
}

/** 待决队列刷新走应用级 scope：页面离开不得取消在途抓取（A-391）。 */
fun Link.refreshPendingInBackground() {
    scope.launch { runCatching { refreshPending() } }
}

/**
 * Fold the decision an agent message just announced into the panel's shared list (G-367 client
 * side / #363).
 *
 * The gateway files a `decisions` row the moment it ingests a card or a prose ask ("要不要/你定")
 * and carries the row on the message's broadcast `meta["decision"]` (`app.py: _decision_event`) —
 * the protocol's open extension point. The app used to read decisions only over REST, so the
 * panel and the handle badge refreshed only on a chat re-entry or a panel-open; a decision filed
 * while the chat (or the open panel) was on screen therefore never rendered ("决策面板一条决策都
 * 没出现过"). The announced row has the same shape `GET /api/v1/decisions` returns, so one parser
 * ([GatewayApi.parseDecision]) serves both transports.
 */
internal suspend fun Link.foldAnnouncedDecision(profile: String, meta: org.json.JSONObject?) {
    val event = meta?.optJSONObject("decision") ?: return
    if (profile.isBlank()) return
    val item = (api ?: return).parseDecision(event, System.currentTimeMillis())
    onMain { serverDecisions[profile] = upsertDecision(serverDecisions[profile].orEmpty(), item) }
}
