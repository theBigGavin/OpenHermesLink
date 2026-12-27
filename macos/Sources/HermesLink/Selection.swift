import Foundation

/// 多选工具条"批量删除"的作用范围：只作用于**选中项里自己发的**消息。
/// 与 `ChatView.selectionBar` 删除按钮的过滤同一条规则，抽成纯函数以便单测。
enum BatchDelete {
    static func victims(rows: [Msg], selected: Set<String>) -> [Msg] {
        rows.filter { selected.contains($0.id) && $0.isMine }
    }
}
