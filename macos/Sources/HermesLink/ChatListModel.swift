import Foundation
import CoreGraphics

/// 一行**已准备好渲染**的消息：视图层不再做任何"这一行要不要时间戳/要不要插日期分隔"的判断。
///
/// 为什么需要它：原来 `ChatList` 用 `ForEach(Array(rows.enumerated()), id:)` —— 每次 body
/// 都要重新分配 n 个元组，并逐行去查 `stamps[idx]` / `dayBreaks[idx]` / 未读起点。
/// 实测代价随**总行数**增长（400 行 70ms、1200 行 162ms 才跳一屏），而 LazyVStack 本来
/// 只需要处理可见行。预计算之后，每帧的工作量与可见行数成正比。
struct ChatListRow: Identifiable {
    let msg: Msg
    /// 组末才显示时间戳（换说话人 / 跨天 / 最后一条）。
    let showsStamp: Bool
    /// 非 nil 时在这一行**之前**插一条日期分隔（值就是分隔标签）。
    let dayLabel: String?
    /// 这一行是不是未读块的第一行（画"未读消息"分隔）。
    let startsUnread: Bool

    var id: String { msg.id }
}

enum ChatListModel {
    /// 渲染窗口：只把最近 `cap` 行交给列表（`cap <= 0` 表示不设上界）。
    ///
    /// 为什么要它：跳一屏的开销随**总行数**增长（400 行 109ms / 1200 行 162ms），
    /// 因为 LazyVStack 跨行跳转要把沿途每行的估算高度换成真实高度。窗口有界 → 最坏开销有界。
    ///
    /// `including` 是"必须落在窗口里的一行 seq"（打开会话的位置锚点）：锚点比窗口更早时把窗口放到它那一行，
    /// 否则 `ChatScroll` 会认为锚点早于已加载窗口，去补页再回到底部——位置记忆就白做了。
    ///
    /// 唯一实现：`ChatView` 与 `--bench-scroll` 都走这里，免得基准量的是另一套语义。
    static func renderWindow(_ rows: [Msg], cap: Int, including seq: Int64 = 0) -> [Msg] {
        guard cap > 0, rows.count > cap else { return rows }
        var need = cap
        if seq > 0, let idx = rows.lastIndex(where: { $0.seq <= seq }) {
            need = max(need, rows.count - idx)     // seq 是全局全序：`<= seq` 命中锚点本身或它之后最近的一行
        }
        guard rows.count > need else { return rows }
        return Array(rows.suffix(need))
    }

    /// `msgId → Msg` 索引：把回复引用的查找从「每行一次全表扫描」降为 O(1)。
    ///
    /// 为什么需要它：`ChatList` 对渲染窗口里的**每一行**都查一次它引用的原消息
    /// （`AppState.quote(for:)` → `rows.first { $0.msgId == id }`）。400 行的窗口就是平方级的
    /// 字符串比较，而这一段在每次 body 求值（贴底状态翻转、切会话、进出多选）都会重来一遍
    /// ——`--perf` 的「引用查找」量到的就是它。一次建表把这一段变成线性。
    ///
    /// 空 `msgId`（网关自动生成的行可能没有）不建索引：它们不可被引用。
    static func replyIndex(_ rows: [Msg]) -> [String: Msg] {
        var index: [String: Msg] = [:]
        index.reserveCapacity(rows.count)
        for r in rows where !r.msgId.isEmpty {
            index[r.msgId] = r
        }
        return index
    }

    /// 逆序模型的渲染顺序：**最新在最前**（视觉底部 = index 0 = 最新一条）。
    ///
    /// 与 Android 的 `timeline.asReversed()` + `LazyColumn(reverseLayout = true)` 同一个形状。
    /// `prepare` 仍按时间正序算（组末时间戳/日期分隔的语义不跟着反），这里只翻顺序。
    static func visualOrder(_ rows: [ChatListRow]) -> [ChatListRow] {
        Array(rows.reversed())
    }

    static func visualRows(_ rows: [Msg]) -> [Msg] {
        Array(rows.reversed())
    }

    /// 反序模型下「贴底」是内容偏移 0（不是「滚到文档最大偏移」）。
    static func isAtTail(contentOffset: CGFloat, tolerance: CGFloat = 8) -> Bool {
        contentOffset <= tolerance
    }

    /// 视觉顶边对应的内容坐标。行的 frame 用同一个内容坐标空间。
    static func contentTopY(contentOffset: CGFloat, viewportHeight: CGFloat) -> CGFloat {
        contentOffset + viewportHeight
    }

    /// 覆盖内容坐标 `y` 的那一行；`y` 落在行间距时取它上方最近的一行。
    ///
    /// 这是位置记忆的「屏顶行」判据：纯滚动不产生每帧锚点，保存时用实时 clip 几何查一次表。
    static func rowID(atContentY y: CGFloat, frames: [String: CGRect]) -> String? {
        if let hit = frames.first(where: { $0.value.minY <= y && y < $0.value.maxY })?.key {
            return hit
        }
        // 行间距 / 边界：取第一条 maxY >= y 的行（视觉上压在屏顶的那条）。
        if let above = frames.filter({ $0.value.maxY >= y })
            .min(by: { $0.value.maxY < $1.value.maxY }) {
            return above.key
        }
        return frames.max(by: { $0.value.maxY < $1.value.maxY })?.key
    }

    /// 把一行的视觉上边缘（反序内容坐标里的 `maxY`）放到视口顶边，需要的内容偏移。
    static func restoreOffset(rowMaxY: CGFloat, viewportHeight: CGFloat) -> CGFloat {
        max(0, rowMaxY - viewportHeight)
    }

    /// 把一行放到视口中间所需的内容偏移（搜索跳转用）。`.center` 锚点本身在翻转前后同义，
    /// 这里再用行 frame 精确落一次，避免 LazyVStack 的估算高度把命中行落在屏幕外。
    static func centerOffset(rowMidY: CGFloat, viewportHeight: CGFloat) -> CGFloat {
        max(0, rowMidY - viewportHeight / 2)
    }

    /// 视觉底部增长（新消息/流式草稿）后，保持锚点行视觉位置不变所需的内容偏移。
    ///
    /// `offsetFromTop = 屏顶内容坐标 - rowMaxY`：屏顶那一行通常 ≤ 0（它的一部分在视口上方）。
    /// 这个函数只做一次校正，不是跟随循环；贴底时根本不会调用。
    static func preservedOffset(rowMaxY: CGFloat, offsetFromTop: CGFloat, viewportHeight: CGFloat) -> CGFloat {
        max(0, rowMaxY + offsetFromTop - viewportHeight)
    }

    /// 纯函数：行集合 + 未读起点 → 渲染行。
    static func prepare(rows: [Msg], unreadFrom: Int64) -> [ChatListRow] {
        let stamps = ChatGrouping.stamps(for: rows)
        let breaks = ChatGrouping.dayBreaks(for: rows)
        var out: [ChatListRow] = []
        out.reserveCapacity(rows.count)
        for (idx, m) in rows.enumerated() {
            let isBreak = breaks.indices.contains(idx) && breaks[idx]
            let startsUnread = unreadFrom > 0 && m.seq >= unreadFrom
                && (idx == 0 || rows[idx - 1].seq < unreadFrom)
            out.append(ChatListRow(
                msg: m,
                showsStamp: stamps.indices.contains(idx) ? stamps[idx] : true,
                dayLabel: isBreak ? DayLabel.text(m.at) : nil,
                startsUnread: startsUnread))
        }
        return out
    }
}
