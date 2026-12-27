import XCTest
@testable import HermesLink

/// M-382 状态灯四态 + 最后活跃（macOS）。契约来源 `/api/v1/contacts`（与 Android G-363 / A-364 同一份）。
///
/// 唯一验收口径里的**反向**在这条：删掉 `node_state` 字段（模拟网关未上线该字段）必须走
/// `unknown` 分支 —— 即使旧 `online` 布尔为 true 也不许冒充在线。全部离线，纯函数断言。
final class ContactStateTests: XCTestCase {
    /// 固定"现在"，让相对时间断言与运行时刻无关。
    private let now = Date(timeIntervalSince1970: 1_763_640_000)

    private func iso(_ offset: TimeInterval) -> String {
        ISO8601DateFormatter().string(from: now.addingTimeInterval(offset))
    }

    private func row(_ state: String?, lastActive: String? = nil, online: Bool? = nil) -> [String: Any] {
        var r: [String: Any] = ["node_id": "m1", "profile": "default"]
        if let state { r["node_state"] = state }
        if let lastActive { r["last_active_at"] = lastActive }
        if let online { r["online"] = online }
        return r
    }

    // ① 四态取数：网关三种取值透传，缺失/空/未知取值降级 unknown。
    func testNodeStateMapping() {
        XCTAssertEqual(NodeState(gateway: "online"), .online)
        XCTAssertEqual(NodeState(gateway: "stale"), .stale)
        XCTAssertEqual(NodeState(gateway: "offline"), .offline)
        XCTAssertEqual(NodeState(gateway: "unknown"), .unknown)
        XCTAssertEqual(NodeState(gateway: nil), .unknown)
        XCTAssertEqual(NodeState(gateway: ""), .unknown)
        XCTAssertEqual(NodeState(gateway: "ONLINE"), .unknown)   // 只认契约里的精确小写取值
    }

    // ② 一行 → Contact：node_state / last_active_at 逐项落对。
    func testParseRowCarriesFourStates() {
        XCTAssertEqual(ContactsParser.contact(from: row("online", lastActive: iso(-30)))?.nodeState, .online)
        let stale = ContactsParser.contact(from: row("stale", lastActive: iso(-180)))
        XCTAssertEqual(stale?.nodeState, .stale)
        XCTAssertEqual(stale?.lastActiveAt, iso(-180))
        XCTAssertEqual(ContactsParser.contact(from: row("offline"))?.nodeState, .offline)
        XCTAssertEqual(ContactsParser.contact(from: row("online"))?.online, true)
        XCTAssertEqual(ContactsParser.contact(from: row("stale"))?.online, false)
    }

    // ③ 反向（验收口径要求）：删掉 node_state 字段 → 必须 unknown，即使旧 online=true。
    func testMissingNodeStateIsUnknownNotOnline() {
        let c = ContactsParser.contact(from: row(nil, online: true))
        XCTAssertEqual(c?.nodeState, .unknown)
        XCTAssertEqual(c?.online, false)                          // 不拿旧布尔冒充在线
        XCTAssertEqual(ContactStatus.label(.unknown, lastActiveAt: nil), "未知")
    }

    // profile 为空的行整条丢弃（与旧实现一致，不解析成半张卡）。
    func testRowWithoutProfileDropped() {
        XCTAssertNil(ContactsParser.contact(from: ["node_id": "m1"]))
    }

    // ④ chip 文案带最后活跃；结构：`状态（最后活跃 N 分钟/小时前）`。
    func testChipLabelWithLastActive() {
        XCTAssertEqual(ContactStatus.label(.online, lastActiveAt: iso(-30), now: now), "在线")
        XCTAssertEqual(ContactStatus.label(.unknown, lastActiveAt: nil, now: now), "未知")
        XCTAssertEqual(ContactStatus.label(.stale, lastActiveAt: iso(-180), now: now),
                       "链路失联（最后活跃 3 分钟前）")
        XCTAssertEqual(ContactStatus.label(.offline, lastActiveAt: iso(-7200), now: now),
                       "离线（最后活跃 2 小时前）")
    }

    // ⑤ last_active_at 缺失 / 空 / 坏格式 → 只显示状态，不编时间。
    func testChipLabelWithoutOrBadLastActive() {
        XCTAssertEqual(ContactStatus.label(.stale, lastActiveAt: nil, now: now), "链路失联")
        XCTAssertEqual(ContactStatus.label(.offline, lastActiveAt: "", now: now), "离线")
        XCTAssertEqual(ContactStatus.label(.offline, lastActiveAt: "not-a-date", now: now), "离线")
    }

    // ⑥ 相对年龄分档：<60s 刚刚；<60min 分钟；≥60min 小时。
    func testRelativeAgeBuckets() {
        XCTAssertEqual(ContactStatus.relativeAge(iso(-30), now: now), "刚刚")
        XCTAssertEqual(ContactStatus.relativeAge(iso(-60), now: now), "1 分钟前")
        XCTAssertEqual(ContactStatus.relativeAge(iso(-3599), now: now), "59 分钟前")
        XCTAssertEqual(ContactStatus.relativeAge(iso(-3600), now: now), "1 小时前")
        XCTAssertNil(ContactStatus.relativeAge(nil, now: now))
    }

    // ⑦ 圆点样式四态：实心/空心 + 彩/灰（在线=实心彩；stale=空心彩；离线=实心灰；未知=空心灰）。
    func testDotStyleFourStates() {
        let online = ContactDotStyle(.online)
        XCTAssertTrue(online.halo); XCTAssertTrue(online.solid); XCTAssertTrue(online.accent)
        let stale = ContactDotStyle(.stale)
        XCTAssertTrue(stale.halo); XCTAssertFalse(stale.solid); XCTAssertTrue(stale.accent)
        let offline = ContactDotStyle(.offline)
        XCTAssertFalse(offline.halo); XCTAssertTrue(offline.solid); XCTAssertFalse(offline.accent)
        let unknown = ContactDotStyle(.unknown)
        XCTAssertFalse(unknown.halo); XCTAssertFalse(unknown.solid); XCTAssertFalse(unknown.accent)
    }

    // ⑧ chip 语义色：stale 用 attention（链路在但心跳停），未知/离线 neutral。
    func testToneFourStates() {
        XCTAssertEqual(ContactStatus.tone(.online), .live)
        XCTAssertEqual(ContactStatus.tone(.stale), .attention)
        XCTAssertEqual(ContactStatus.tone(.offline), .neutral)
        XCTAssertEqual(ContactStatus.tone(.unknown), .neutral)
    }
}
