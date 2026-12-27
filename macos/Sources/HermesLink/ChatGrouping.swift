import Foundation

/// 气泡分组：一条消息是不是「这一组的最后一条」。
///
/// 移植自 Android 的 `ui/ChatGrouping.kt`（纯函数，Android 侧有 9 个单测锁着）。规则两条：
///  1. 方向变了（我说 → 你说）就换组；
///  2. 跨天了就换组；
///  3. 最后一条天然是组末。
///
/// 为什么组内不重复画时间：五个连续气泡每条都带 `HH:mm` 时，时间戳的密度盖过了正文，
/// 反而看不出「这几条是同一时刻连着说的」。Telegram / 微信 都只在一组末尾给时间，
/// 这是 Android 侧 v0.4 拍板的口径，Mac 端照做，不各自发明。
enum ChatGrouping {

    /// 已经是 Date 的比较：走 `atDate`，没解析过的才回退到字符串解析（解析器是静态的，
    /// 不再每行 new 一个 —— 见 Models.swift 里 `atDate` 的注释）。
    private static func sameDay(_ a: Msg, _ b: Msg) -> Bool {
        guard let da = a.atDate ?? MessageRow.date(a.at),
              let db = b.atDate ?? MessageRow.date(b.at) else {
            // 没有时间就别断言"跨天"：以前这里回退成字符串比较，nil 与有值相邻必然不等，
            // 于是每行都被当成新的一天 —— 界面上就是一长串"今天"和空白的日期胶囊。
            return true
        }
        return Calendar.current.isDate(da, inSameDayAs: db)
    }

    /// 与 `rows` 等长：true 表示这一行前面要插日期分隔（首行或跨天）。
    /// 与 `stamps` 一样是纯函数、每帧都会算，所以只做 O(n) 且不分配。
    static func dayBreaks(for rows: [Msg]) -> [Bool] {
        rows.indices.map { i in
            guard i > 0 else {
                // 首行只有在时间可解析时才画分隔；否则会渲染成一个空胶囊（label 为空串）。
                return MessageRow.date(rows[i].at) != nil || rows[i].atDate != nil
            }
            return !sameDay(rows[i - 1], rows[i])
        }
    }

    /// 与 `rows` 等长：true 表示这一条要显示时间戳（组末），false 表示是组内消息。
    static func stamps(for rows: [Msg]) -> [Bool] {
        rows.indices.map { i in
            let row = rows[i]
            guard i + 1 < rows.count else { return true }          // 最后一条
            let next = rows[i + 1]
            if next.isMine != row.isMine { return true }           // 换说话人
            return !sameDay(row, next)                             // 跨天
        }
    }
}
