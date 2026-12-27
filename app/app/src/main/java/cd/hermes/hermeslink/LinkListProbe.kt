package cd.hermes.hermeslink

/**
 * 合并进聊天列表之后的探针：这次合并在做什么，以及它是不是"整段重载"。
 *
 * owner 报的"聊着聊着开始滚屏加载气泡刷屏"，在界面上只能看到结果；而代码里有五条路径都会
 * 合并进同一个列表（live frame / replay / catch-up / tail 对账 / 缓存载入）。没有这条日志，
 * 排障只能猜是哪一条。两个可疑信号：
 *  * `added` 很大却几乎全是**旧**行（都小于合并前列表里最大的 seq）——历史又灌了一遍；
 *  * 合并前非空、合并后条目数变少——有东西被替换掉。
 */
internal fun logListMerge(
    profile: String,
    before: Int,
    after: Int,
    added: Int,
    older: Int,
    incoming: List<Message>,
) {
    val suspicious = (added > 20 && older >= added - 2) || after < before
    if (!suspicious && added == 0) return
    DebugLog.add(
        if (suspicious) "reload" else "list",
        "profile=$profile trigger=merge before=$before after=$after " +
            "added=$added older=$older in=${incoming.size} " +
            "range=${incoming.firstOrNull()?.seq ?: "-"}..${incoming.lastOrNull()?.seq ?: "-"}",
    )
}

/*
 * 为什么"只在末尾追加时不排序"：
 *
 * `SnapshotStateList.sortBy` 会把整个列表重写一遍（每个元素都算一次结构变更），LazyColumn
 * 于是整体重新布局——每来一条消息一次。m4 那种连续输出（30 秒 6 条 + stream 帧）下，观感就是
 * "气泡一直在刷"（owner 的原话："反复刷新聊天气泡在 m4·default 高频出现"）。
 * 正常时间线是单调递增的，只有补历史/重放才会插在中间，所以只在"插到末尾之前"时才重排。
 */
