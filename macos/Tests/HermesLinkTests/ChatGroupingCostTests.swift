import Foundation
import XCTest
@testable import HermesLink

/// 分组/日期分隔的**成本**测试。
///
/// 为什么要有这条：2026-10-30 09:06 macOS 端整个 App 转圈无响应，hang 报告里主线程 14 个样本
/// 全部落在 `ChatGrouping.stamps → MessageRow.sameDay → MessageRow.date →
/// NSISO8601DateFormatter.__allocating_init → udat_open → icu::DateFormat::create`。
/// 根因是「每行每次重绘新建一个 ISO8601DateFormatter」。功能测试全绿，只有成本才会暴露它。
///
/// 5,000 行这个量级是真实的：node-1/default 已经 700 行，翻页到顶能到几千。
final class ChatGroupingCostTests: XCTestCase {

    private func makeRows(_ count: Int, withFractionalSeconds: Bool) -> [Msg] {
        (0..<count).map { i in
            let ts = withFractionalSeconds
                ? String(format: "2026-10-%02dT%02d:%02d:00.%06d+00:00", (i / 1440) % 28 + 1, (i / 60) % 24, i % 60, i)
                : String(format: "2026-10-%02dT%02d:%02d:00+00:00", (i / 1440) % 28 + 1, (i / 60) % 24, i % 60)
            return Msg(seq: Int64(i + 1), msgId: "m-\(i)", direction: i % 2 == 0 ? "node" : "app",
                       text: "第 \(i) 条", kind: "message", at: ts, node: "m1", profile: "default")
        }
    }

    func testStampsAndDayBreaksAreCheapOnLongThreads() {
        for fractional in [true, false] {
            let rows = makeRows(5_000, withFractionalSeconds: fractional)
            let start = Date()
            let stamps = ChatGrouping.stamps(for: rows)
            let breaks = ChatGrouping.dayBreaks(for: rows)
            let elapsed = Date().timeIntervalSince(start)
            XCTAssertEqual(stamps.count, rows.count)
            XCTAssertEqual(breaks.count, rows.count)
            // 修复前这里是分钟级（每行一次 ICU 初始化）；现在应当是几十毫秒。
            // 阈值放宽到 1s，只为抓「又有人在热路径里分配格式化器」这类回归。
            XCTAssertLessThan(elapsed, 1.0, "5,000 行的分组/日分隔耗时 \(Int(elapsed * 1000))ms，热路径里又分配了什么？")
        }
    }

    func testWireDateParsesBothShapes() {
        XCTAssertNotNil(WireDate.parse("2026-10-30T09:03:00+00:00"))
        XCTAssertNotNil(WireDate.parse("2026-10-30T09:03:00.123456+00:00"))
        XCTAssertNil(WireDate.parse(""))
        XCTAssertNil(WireDate.parse(nil))
    }
}
