import Foundation

/// 会话行集合的**纯函数**：合并、去重、批插入。
///
/// 为什么从 `AppState` 里搬出来：这几条规则是整个客户端最容易出微妙的规则
/// （乐观行、服务端回显、节点重发、`seq` 与 `msgId` 的先后），却和 UI 状态、
/// 网络、缓存混在同一个 1294 行的类里，改一处要读十个上下文。
/// 现在它们是纯函数，能直接单测；`AppState` 只负责"取数据 → 调这里 → 落状态"。
enum MsgThreads {

    /// 同一份 msgId 的"基号"：网关撞 id 时会加 `:nxx` 后缀。
    static func baseMsgId(_ id: String) -> String {
        id.split(separator: ":n").first.map(String.init) ?? id
    }

    /// 同一 base + 同方向 + 同文本 + 同媒体 = 同一句话的重复下发（节点重连重发会撞成两行）。
    ///
    /// 文本不是唯一判据：两张无文字图片是两条消息，所以媒体签名也进 key
    /// （与 Android `Timeline.dedupeRedelivered` 同口径）。
    static func sameDuplicate(_ a: Msg, _ b: Msg) -> Bool {
        guard !a.msgId.isEmpty, !b.msgId.isEmpty, a.text == b.text, a.direction == b.direction else {
            return false
        }
        return baseMsgId(a.msgId) == baseMsgId(b.msgId) && mediaSignature(a) == mediaSignature(b)
    }

    /// 媒体指纹：老字段 `mediaUrl` + 附件 mediaId 序列。
    static func mediaSignature(_ m: Msg) -> String {
        (m.mediaUrl ?? "") + "\u{1}" + m.attachments.map(\.mediaId).joined(separator: ",")
    }

    /// 折叠重复行：按 `Msg.ordered` 的顺序保留第一条。
    static func deduped(_ rows: [Msg]) -> [Msg] {
        var seen = Set<String>()
        var out: [Msg] = []
        for row in Msg.ordered(rows) {
            guard !row.msgId.isEmpty else { out.append(row); continue }
            let key = baseMsgId(row.msgId) + "\u{1}" + row.direction + "\u{1}" + row.text
                + "\u{1}" + mediaSignature(row)
            if seen.insert(key).inserted { out.append(row) }
        }
        return out
    }

    /// 把服务端一页合并进本地缓存。
    ///
    /// 规则（与 Android `SnapshotStateList` 的语义一致：身份稳定、只增不重排）：
    /// * 服务端行优先（同一个 msgId 用服务端的 seq/状态）；
    /// * 本地还没回执的乐观行（`seq <= 0`）保留 —— 丢掉会让刚发出的消息先消失、回执回来再出现；
    /// * 只有**上一轮进程**遗留、超过 10 分钟仍无回执的乐观行才丢弃；
    /// * 服务端回显带同一个 msgId 时，按 msgId 挤掉本地那条乐观行（否则一句两句）。
    static func merge(local: [Msg], page: [Msg], now: Date = Date()) -> [Msg] {
        var byId: [String: Msg] = [:]
        var order: [String] = []
        let cutoff = now.addingTimeInterval(-600)
        let iso = ISO8601DateFormatter()
        let isoFrac = ISO8601DateFormatter()
        isoFrac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]

        for m in local {
            if m.seq <= 0, let raw = m.at, let at = iso.date(from: raw) ?? isoFrac.date(from: raw), at < cutoff {
                continue
            }
            byId[m.id] = m
            order.append(m.id)
        }
        let echoedIds = Set(page.map(\.msgId).filter { !$0.isEmpty })
        for m in page {
            if byId[m.id] == nil { order.append(m.id) }
            byId[m.id] = m
        }
        order.removeAll { id in
            guard let row = byId[id] else { return false }
            return row.seq <= 0 && echoedIds.contains(row.msgId)
        }
        return deduped(order.compactMap { byId[$0] })
    }

    /// 批量插入（按 seq 去重后整体排序）。一页 200 条必须一次插入：
    /// 逐条 append 每次都要排序 + 触发一次状态变更，700 行的列表上就是卡顿。
    static func appending(_ existing: [Msg], _ incoming: [Msg]) -> (rows: [Msg], added: Int) {
        guard !incoming.isEmpty else { return (existing, 0) }
        let seen = Set(existing.map(\.seq))
        var rows = existing
        var added = 0
        for msg in incoming where !seen.contains(msg.seq) {
            rows.append(msg)
            added += 1
        }
        guard added > 0 else { return (existing, 0) }
        return (Msg.ordered(rows), added)
    }
}
