import XCTest
@testable import HermesLink

/// 回复引用查找（#83 / M-4）的**行为 + 成本**门禁。
///
/// 为什么要有它：`ChatList` 对渲染窗口里的**每一行**都要查一次它引用的原消息
/// （`AppState.quote(for:)`）。修复前那是 `rows.first { $0.msgId == id }`（`AppState+Send.swift:53`）
/// —— 每行一次全表扫描，400 行的窗口一次 body 求值就是平方级的字符串比较；而 body 在贴底状态
/// 翻转 / 切会话 / 进出多选时都会重来一遍（`--perf` 的「引用查找」一段量到的就是它）。
///
/// 这条测试量的是**公共入口** `AppState.quote(for:)` 本身，不是某个内部函数：先红时它跑的正是
/// 那次逐行 `rows.first {}`，必然超阈值。
@MainActor
final class ReplyIndexCostTests: XCTestCase {

    /// 构造 n 行，每行都引用**最后一行**。老实现每查一行都要扫到最后才命中，逐行加起来就是
    /// 实打实的 n²。msgId 带长公共前缀，让一次字符串比较真的读很多字节
    /// （短 id 会在第一个字节就被否掉，量不出平方级）。
    private func rows(_ n: Int) -> [Msg] {
        let prefix = String(repeating: "a", count: 300)
        let msgs = (0..<n).map { i in
            Msg(seq: Int64(i + 1), msgId: "\(prefix)-\(i)", direction: "node",
                text: "第 \(i) 条", kind: "message", at: nil,
                node: "m1", profile: "default", mediaUrl: nil)
        }
        let lastId = msgs[n - 1].msgId
        return msgs.map { m in
            var r = m
            r.replyTo = lastId
            return r
        }
    }

    func testQuoteResolvesForEveryRow() {
        let state = AppState()
        let n = 200
        state.threads["m1/default"] = rows(n)
        let thread = state.threads["m1/default"]!
        let pointer = thread[n - 1].msgId
        for m in thread {
            XCTAssertEqual(state.quote(for: m)?.msgId, pointer, "每一行都应解析到它引用的那条")
        }
    }

    func testQuoteReturnsNilForMissingAndEmptyTargets() {
        let state = AppState()
        var missing = Msg(seq: 1, msgId: "a", direction: "node", text: "x", kind: "message",
                          at: nil, node: "m1", profile: "default", mediaUrl: nil)
        missing.replyTo = "does-not-exist"
        var empty = missing
        empty.replyTo = ""
        state.threads["m1/default"] = [missing, empty]
        XCTAssertNil(state.quote(for: missing), "引用目标不在会话里 → 占位，不是随便返回一条")
        XCTAssertNil(state.quote(for: empty), "空引用不当成命中")
    }

    /// 索引必须随 `threads` 的每次写入失效：把被引用的那条删掉后，不能再解析到它。
    func testQuoteIndexInvalidatedWhenThreadChanges() {
        let state = AppState()
        state.threads["m1/default"] = rows(50)
        let thread = state.threads["m1/default"]!
        XCTAssertNotNil(state.quote(for: thread[0]), "改之前先确认能命中")
        state.threads["m1/default"] = Array(thread.dropLast())   // 被引用的那条没了
        XCTAssertNil(state.quote(for: thread[0]), "索引没随 threads 失效 → 读到了已删除的旧值")
    }

    func testQuoteLookupIsLinearNotQuadratic() {
        let state = AppState()
        let n = 15_000
        state.threads["m1/default"] = rows(n)
        let thread = state.threads["m1/default"]!
        let start = Date()
        var hits = 0
        for m in thread where state.quote(for: m) != nil { hits += 1 }
        let elapsed = Date().timeIntervalSince(start)
        XCTAssertEqual(hits, n)
        // 老实现（每行 `rows.first {}` 扫到末尾）在 m1 上是秒级；索引是毫秒级。
        // 阈值放到 1s，只抓「又退化成逐行全表扫描」这类回归。
        XCTAssertLessThan(elapsed, 1.0,
                          "\(n) 行的引用查找耗时 \(Int(elapsed * 1000))ms，又变成 O(n²) 了？")
    }
}
