import Foundation

/// 输入条**粘贴策略**（M-1108）：一次粘贴要「按上限截断 + 切成有界分块」。
///
/// 为什么要有它：纯文本粘贴以前直接交给 `NSTextView`（`super.paste`），**没有上限、没有分块** ——
/// 反复粘贴大段文本时草稿无界增长，而 AppKit 每次内容变化都要对**整段**文本重排/量高（`didChangeText`
/// → `scrollRangeToVisible(末尾)` 强制排到文档尾、`sizeThatFits` 再量整段），成本随长度**超线性**上涨
/// （m1 实测：连粘 6×64KB 总 15.1s，且逐次变慢；2MB 级直接卡成分钟）。网关对单条消息正文本来就有硬
/// 上限（`MAX_TEXT_LEN = 65536`，超过回 413，见 `gw/hermeslink_gateway/app.py:226`）—— 客户端再长也发不
/// 出去，却把界面拖死。
///
/// 规则（纯函数，单测可直接锁，不依赖视图层级）：
///   * `maxCharacters` = 65536，与网关 `MAX_TEXT_LEN` **同值**：粘贴后草稿字符数不得超过它。
///   * 先按「剩余额度」截断粘贴串，再切成 ≤ `maxChunk` 的分块（分块让落进文本系统的每次改动有界）。
///   * 返回被丢弃的字符数，调用方据此提示用户（**不静默丢**）。
enum ComposerPaste {
    /// 草稿字符上限：与网关 `MAX_TEXT_LEN`（`gw/hermeslink_gateway/app.py:226`）同值 —— 客户端收下
    /// 网关必然 413 的长文没有意义，只会把界面拖死。
    static let maxCharacters = 65536

    /// 单次插入的分块大小（字符）。一次大粘贴拆成若干小改动，批在同一编辑事务里。
    static let maxChunk = 4096

    /// 一次粘贴的计划：分成哪些块、丢了多少、插完后的草稿长度。
    struct Plan: Equatable {
        var chunks: [String]
        /// 因超过 `maxCharacters` 被丢弃的字符数（0 = 没截断）。
        var dropped: Int
        /// 插入完成后的草稿字符数。
        var finalLength: Int
        var truncated: Bool { dropped > 0 }
    }

    /// 给定「当前文本 + 选区 + 粘贴串」，返回插入分块与丢弃数。
    ///
    /// 选区口径与 `ComposerInput.apply` 一致：`location == NSNotFound` 或越界收敛到文本末尾，
    /// 长度不足则缩短（文本被外部改短后旧选区可能比新文本长）。
    static func plan(_ pasted: String, into current: String, selection: NSRange) -> Plan {
        let ns = current as NSString
        let length = ns.length
        let location = (selection.location == NSNotFound || selection.location > length)
            ? length : max(0, selection.location)
        let selectionLength = min(max(0, selection.length), length - location)
        let replacedChars = ns.substring(with: NSRange(location: location, length: selectionLength)).count

        // 保留的部分（选区之外）已经占了多少字符；剩下的才是这次粘贴能用的额度。
        let kept = current.count - replacedChars
        let budget = max(0, maxCharacters - kept)
        let allowed = String(pasted.prefix(budget))
        let dropped = pasted.count - allowed.count

        var chunks: [String] = []
        var idx = allowed.startIndex
        while idx < allowed.endIndex {
            let end = allowed.index(idx, offsetBy: maxChunk, limitedBy: allowed.endIndex) ?? allowed.endIndex
            chunks.append(String(allowed[idx..<end]))
            idx = end
        }
        return Plan(chunks: chunks, dropped: dropped, finalLength: kept + allowed.count)
    }
}
