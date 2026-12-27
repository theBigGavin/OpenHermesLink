package cd.hermes.hermeslink

import kotlinx.coroutines.CancellationException

/*
 * 会话详情页那一半的 Link 读写，从 Link.kt 搬出来（文件体量棘轮：Link.kt 只许变小）。
 *
 * 三条都只是"复用已有机制"的薄封装：
 *  * [chatDetail] 读 `GET /api/v1/chats/{node}/{profile}`（一个聚合端点，不拼三个接口）；
 *  * [switchModel] 换模型 = 发一条普通消息 `/model <id> --provider <provider>`，走发件箱与手动输入同一条路径；
 *  * [currentModel] 当前模型只能从节点给的 `/model` 卡片里认（`payload.current_model`）。
 */

/**
 * 一个会话的唯一身份键：**(node, profile)**，两部分永远都在。
 *
 * 为什么不能只用 profile：swarm 里每个节点都发布 `default`，用裸 profile 名做键会让两个节点上
 * 同名 profile 互相覆盖/互相删除（#111 #112）。所有内存表（histories / unreadCounts / readMarks
 * / runtimeModels …）都必须用这个键，而不是 profile 单键。这个纯函数放在这里是为了可单测。
 */
internal fun chatKey(node: String, profile: String): String = node + "/" + profile

/**
 * 一个 socket 该订阅的 **(node, profile) 集合**：联系人 + **正在打开的会话**（[Link.ensureSubscribed]）。
 *
 * 为什么要合并：`contacts` 是从 `/api/v1/contacts` 派生、15 秒才刷一次；从深链/通知直接进一个
 * **不在联系人里的新节点会话**时，那一对只在 `extraPairs` 里。hello 的 `profiles` 若只看
 * `contacts`，socket 一连上就**没订阅这一对** —— 节点被问到的 `runtime` 模型、live 消息、回执
 * 会被网关按 (node, profile) 过滤掉，界面读到的仍是空/旧值（模型徽标显示 Unknown 就是这个形状）。
 *
 * 纯函数，两个调用点（hello 与后续 `subscribe`）共用，保证两者永远给出同一个集合。
 */
internal fun subscriptionPairs(
    contacts: Iterable<Pair<String, String>>,
    extras: Iterable<Pair<String, String>>,
): List<Pair<String, String>> = (contacts.toList() + extras.toList()).distinct()

/**
 * The gateway's `/app` socket rejects any client text frame larger than `MAX_TEXT_LEN` (65536,
 * `gw/hermeslink_gateway/app.py`) with a **1009 "message too big"** close. The app sends every
 * subscribed `(node, profile)` pair in one `hello`/`subscribe` frame, so a gateway with many chats
 * (measured: 1752 contacts / 840 KB in staging) overflows it — and on every reconnect it re-sends
 * the same oversized frame, so the socket can never stay up and no message is ever delivered
 * (device_client_at_order, M-812: the link loops `closed 1009` and only the first few of a burst
 * arrive). Split the pair set into frames that fit; each chunk keeps [SUBSCRIBE_FRAME_MAX_BYTES]
 * minus room for the JSON `{"op":"subscribe","profiles":[…]}` wrapper.
 *
 * `cost` is a per-pair upper bound (`+32` covers `{"node":"…","profile":"…"},`), so the real frame
 * is always a little smaller than the budget. Pure, so the split is unit-testable without a socket.
 */
internal const val SUBSCRIBE_FRAME_MAX_BYTES = 48 * 1024

internal fun chunkSubscriptions(
    pairs: List<Pair<String, String>>,
    maxBytes: Int = SUBSCRIBE_FRAME_MAX_BYTES,
): List<List<Pair<String, String>>> {
    if (pairs.isEmpty()) return emptyList()
    val chunks = ArrayList<List<Pair<String, String>>>()
    var current = ArrayList<Pair<String, String>>()
    var bytes = 0
    for (pair in pairs) {
        val cost = pair.first.length + pair.second.length + 32
        if (current.isNotEmpty() && bytes + cost > maxBytes) {
            chunks.add(current)
            current = ArrayList()
            bytes = 0
        }
        current.add(pair)
        bytes += cost
    }
    if (current.isNotEmpty()) chunks.add(current)
    return chunks
}

/** 会话详情页的聚合读数。`Result.success(null)` = 网关不认识这一对（已删除的会话）。 */
internal suspend fun Link.chatDetail(node: String, profile: String): Result<ChatDetail?> = try {
    apiOrThrow().chatDetail(node, profile)
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Result.failure(e)
}

/**
 * 换模型 = 发一条普通消息 `/model <id> --provider <provider>`。
 *
 * 不在客户端改本地配置：那只改这一台设备，另一台照旧用老模型 —— 而"当前模型"本来就是
 * 服务端会话的属性。走 [Link.send] 意味着它进发件箱、可离线排队、失败可重试。
 *
 * provider 必须一起带：同名模型（如 `deepseek-flash`）在云端和本地都有，不带 provider 时
 * 节点只按名字在当前 provider 里找，会落到错误的 provider 或直接失败。目录里个别条目
 * provider 为空（老节点没分 provider）时退回只发 `/model <id>`，并留一行 DebugLog。
 */
internal suspend fun Link.switchModel(
    node: String,
    profile: String,
    modelId: String,
    provider: String,
): Result<String> = try {
    if (provider.isBlank()) {
        DebugLog.add("model", "switch without provider node=$node profile=$profile model=$modelId")
    }
    Result.success(send(node, profile, modelSwitchCommand(modelId, provider)))
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Result.failure(e)
}

/** 换模型命令字符串。provider 为空时退回只发 `/model <id>`（顺序与节点侧一致）。 */
internal fun modelSwitchCommand(modelId: String, provider: String): String =
    if (provider.isBlank()) "/model $modelId"
    else "/model $modelId --provider $provider"

/**
 * 交接配置的身份键：**（node, profile）复合键**（#104）。
 *
 * 交接是会话级动作，同一 node 上两个 profile 可能想用不同模型；用裸 node 做键会让后写的
 * 那份覆盖先写的。写 / 读 / 删都用这一个构造点，绝不退回裸 node。
 */
internal fun handoffConfigKey(node: String, profile: String): String = node + "/" + profile

/**
 * 交接配置的值：provider 与 model 一起存（`provider|model`，#104）。只存模型名会让重名模型
 * 落到错误 provider。provider 为空（老节点没分 provider）时只存 model，读回来 provider 为空。
 */
internal fun handoffModelValue(provider: String, model: String): String =
    if (provider.isBlank()) model else "$provider|$model"

/** [handoffModelValue] 的反向解析；没有 provider 时 first 返回空串（与 [modelSwitchCommand] 对齐）。 */
internal fun parseHandoffModel(value: String): Pair<String, String> {
    val sep = value.indexOf('|')
    return if (sep < 0) "" to value else value.substring(0, sep) to value.substring(sep + 1)
}

/**
 * 交接执行时从存下来的配置值构造换模型命令，**与手动换模型共用 [modelSwitchCommand]**（#105/#87）：
 * 交接路径自己拼 `/model <id>` 会漏掉 `--provider`。
 */
internal fun handoffSwitchCommand(stored: String): String {
    val (provider, model) = parseHandoffModel(stored)
    return modelSwitchCommand(model, provider)
}

/**
 * 会话附件的一页（S3）。桶判据在网关，这里只按 `bucket` 取值并翻页 ——
 * 客户端自己再判一次类型，就会出现"计数说 77 张图、翻页只有 70 张"。
 */
internal suspend fun Link.chatAttachments(
    node: String,
    profile: String,
    bucket: String,
    cursor: String? = null,
): Result<AttachmentPage> = try {
    apiOrThrow().chatAttachments(node, profile, bucket, cursor)
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Result.failure(e)
}

/**
 * 这条会话最近一次由节点上报的当前模型（provider to model），没有就 null。
 *
 * 优先读 `op=runtime` 帧（issue #21，节点读 `sessions.model`，不重启就跟得上 `/model` 切换）；
 * 节点还没回过 runtime（例如旧版插件、或从未拉过）时退回 `/model` 卡片里核心提供的
 * `payload.current_model`。两条路都没有就说"未知"，绝不拿节点配置里的默认模型冒充会话当前
 * 模型：`/model` 只作用于当前会话，config.yaml 不会跟着变。
 */
internal suspend fun Link.currentModel(node: String, profile: String): Pair<String, String>? {
    runtimeModels["$node/$profile"]?.let {
        return it.provider to it.model
    }
    val rows = messagesFor(node, profile)
    for (i in rows.indices.reversed()) {
        val row = rows[i]
        if (row.kind != "card") continue
        val payload = row.meta?.optJSONObject("payload") ?: continue
        val model = payload.optString("current_model").ifBlank { null } ?: continue
        return payload.optString("current_provider") to model
    }
    return null
}
