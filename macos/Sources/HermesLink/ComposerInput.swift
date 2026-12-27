import Foundation
import CoreGraphics

/// 输入条从左到右的控件：输入框 → 附件 → 发送。
///
/// 与 Android `ChatScreen.kt` 的输入条 Row 同序：`OutlinedTextField(weight = 1)` →
/// `Spacer(Ux.spaceXs)` → 附件 `IconButton` → 发送 `IconButton`。
/// 顺序不在视图里手写，而是由 `ComposerLayout.order` 驱动，单测直接断言这个数组。
enum ComposerControl: CaseIterable, Hashable {
    case field
    case attach
    case send
}

/// 输入条版式常量。界面按 `order` 摆控件，单测锁死顺序与默认高度。
enum ComposerLayout {
    /// 唯一顺序来源：输入框占剩余宽度，附件与发送固定在右侧。
    static let order: [ComposerControl] = [.field, .attach, .send]

    /// = Android Material `OutlinedTextField` 默认高度 56dp；2026-11-06 真机实测 56.1dp。
    /// 这是**默认（最小）高度**；多行会长高，但最多到 `maxLines` 行（见 `fieldHeight`）。
    static let fieldDefaultHeight: CGFloat = 56

    /// 输入框的上下内边距，与原来的 `Ux.spaceSm / 2` 一致。
    static let fieldVerticalPadding: CGFloat = Ux.spaceSm / 2

    /// 输入框最多长到几行。与 `ComposerTextView` 的高度封顶（实测正文高度超过即滚）、Android 的
    /// `OutlinedTextField(maxLines = 4)` 同一个上限 —— 各处必须同源，否则高度与内容对不上。
    static let maxLines = 4

    /// 输入框容器的 AX identifier；`tools/mac/ax-dump.swift` 按它读容器高度。
    static let fieldAccessibilityIdentifier = "composer-field"

    /// 至少默认高度；行数多了按正文行高长高，但**封顶在 `maxLines` 行**。
    ///
    /// 原来不封顶：粘进来 40 行文本时 `minHeight` 被撑到 40 行高，而 TextField 本身受
    /// `.lineLimit(1...maxLines)` 只画 4 行 —— 容器里剩一大片空白，看起来像"粘贴后界面坏了"
    /// （#365）。高度必须跟 `lineLimit` 用同一个上限。
    static func fieldHeight(lineCount: Int) -> CGFloat {
        let lines = min(maxLines, max(1, lineCount))
        return max(fieldDefaultHeight, CGFloat(lines) * Ux.bodyLine + fieldVerticalPadding * 2)
    }

    /// 4 行时的封顶高度（`fieldHeight(lineCount: maxLines)`）。
    static var maxLinesHeight: CGFloat { fieldHeight(lineCount: maxLines) }

    /// 按**实测正文高度**（含软换行，由 `NSTextView`/`NSLayoutManager` 量出）算输入框高度，
    /// 仍封顶在 `maxLines` 行。与 `fieldHeight(lineCount:)` 是同一把尺子：默认 56、封顶 4 行。
    ///
    /// 为什么要有这个重载：换掉 `TextField` 后软换行不再由 SwiftUI 自动撑高，必须自己量
    /// —— 但"默认高度 / 封顶 4 行"这两条不变式只能有一处，否则又会出现 #365 那种容器撑出空白。
    static func fieldHeight(measuredTextHeight: CGFloat) -> CGFloat {
        min(maxLinesHeight, max(fieldDefaultHeight, measuredTextHeight + fieldVerticalPadding * 2))
    }
}

/// 输入条按键的纯判定：Return/Shift/Option+Return **在光标处**换行、⌘Return 发送、普通字符插入。
///
/// 为什么抽成纯函数：`NSTextView` 的 `insertNewline` 与单测必须共用同一条规则 —— 它是
/// "回车按光标走"的唯一真源；返回的 `send` 就是"要不要触发发送"。
///
/// 2026-11-06 与 Android 对齐：Android 的 Return 是**换行**，发送靠发送按钮。
/// Mac 原先裸 Return 直接发送，误发代价高，改成 ⌘Return 才发送。
///
/// 2026-11-25（M-432）：旧实现是纯追加 —— `case .character: text + c`、`case .return: text + "\n"`，
/// 没有光标/选区输入，所以**在文本中间敲回车也追加到末尾**。现在签名必须带 `selection`，
/// 不存在"只给文本"的旧入口，从 API 上就堵死这个病。
enum ComposerKey: Equatable {
    /// 普通可打印字符：插入到光标处（替换选区），不发送。
    case character(Character)
    /// 裸 Return：在光标处插入换行，不发送（与 Android 一致）。
    case `return`
    /// Command+Return：发送，不改文本/光标。
    case commandReturn
    /// Shift+Return 或 Option+Return：与裸 Return 同义，在光标处插入一个换行，不发送。
    case newline
}

/// `updateNSView` 回灌决策的结果：`apply` = 是否用绑定文本覆盖文本视图；`selection` = 覆盖后光标。
///
/// 抽成值类型是为了让「组合输入期间不许回灌」这条规则可被单测直接锁死（M-1047），
/// 与 AppKit 真宿主解耦。
struct ComposerTextSync: Equatable {
    var apply: Bool
    var selection: NSRange
}

enum ComposerInput {
    /// 文本末尾的光标位置（UTF-16）。
    static func endSelection(in text: String) -> NSRange {
        NSRange(location: (text as NSString).length, length: 0)
    }

    /// 外部回灌 / 组合输入（IME）决策 —— `updateNSView` 判断要不要用绑定文本覆盖文本视图。
    ///
    /// M-1047：中文等**组合输入（IME）**期间，`NSTextView` 里是 marked（未上屏）文本，它是唯一
    /// 真源；此时若按「绑定文本 ≠ 视图文本」用绑定回灌，就会拆掉组合串并把光标 `setSelectedRange`
    /// 弹到末尾 —— 症状就是「组合输入后文字/光标跳到末尾」。故组合期间**绝不回灌、绝不动光标**。
    /// 其余情形保持 M-432 口径：外部改过草稿（切会话 / 发送后清空 / 失败还原）→ 回灌 + 光标到末尾；
    /// 用户正在打字（视图 == 绑定）→ 不回灌、光标保持。
    static func externalSync(view: String, binding: String,
                             hasMarkedText: Bool, currentSelection: NSRange) -> ComposerTextSync {
        // 组合输入（IME）中：marked 文本是唯一真源，绑定可能落后 → 绝不回灌、绝不动光标。
        if hasMarkedText {
            return ComposerTextSync(apply: false, selection: currentSelection)
        }
        if view != binding {
            return ComposerTextSync(apply: true, selection: endSelection(in: binding))
        }
        return ComposerTextSync(apply: false, selection: currentSelection)
    }

    /// 给定「当前文本 + 光标/选区 + 按键」，返回 `(新文本, 新光标/选区, 是否应发送)`。
    ///
    /// 光标/选区用 UTF-16 的 `NSRange` —— 与 `NSTextView.selectedRange()` 同一坐标系，
    /// 视图与单测不需要来回换算。`selection.location == NSNotFound` 或越界时收敛到文本末尾
    /// （文本被外部改短后，旧选区可能比新文本长；不能让视图崩，也不能静默跑到别处）。
    static func apply(_ key: ComposerKey, to text: String, selection: NSRange)
        -> (text: String, selection: NSRange, send: Bool) {
        let ns = text as NSString
        let length = ns.length
        let location = (selection.location == NSNotFound || selection.location > length)
            ? length : max(0, selection.location)
        let available = length - location
        let selectionLength = min(max(0, selection.length), available)
        let range = NSRange(location: location, length: selectionLength)

        switch key {
        case .commandReturn:
            // 发送本身不改文本，也不动选区（成功后由 `clearDraft` 清空）。
            return (text, selection, true)
        case .character(let c):
            let inserted = String(c) as NSString
            let new = ns.replacingCharacters(in: range, with: inserted as String)
            return (new, NSRange(location: location + inserted.length, length: 0), false)
        case .return, .newline:
            let new = ns.replacingCharacters(in: range, with: "\n")
            return (new, NSRange(location: location + 1, length: 0), false)
        }
    }
}
