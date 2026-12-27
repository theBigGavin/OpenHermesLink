import XCTest
@testable import HermesLink

/// 智能交接的客户端镜像：帧 → 横幅。
///
/// 断言的是**行为**（哪一步出现哪个按钮），不是具体文案：文案随系统语言变（L10n），
/// 而按钮可见性是产品规则 —— 2026-10-27/28 owner 报的两个现象（点完立刻变「其他端处理」、
/// 完成后「交接进行中」不消失）都是这条规则错了。
final class HandoffTests: XCTestCase {
    private let key = "node-3/default"

    private func frame(_ op: String, _ extra: [String: Any] = [:]) -> [String: Any] {
        var f: [String: Any] = ["op": op, "node": "node-3", "profile": "default"]
        for (k, v) in extra { f[k] = v }
        return f
    }

    func testAlertShowsPendingWithStartOnly() throws {
        var m = HandoffMirror()
        XCTAssertTrue(m.apply(frame: frame("handoff.alert")))
        XCTAssertEqual(m.state(key), "pending")
        let b = try XCTUnwrap(m.banner(key))
        XCTAssertTrue(b.canStart)
        XCTAssertFalse(b.canTakeover)
        XCTAssertTrue(b.canDismiss)
        XCTAssertNotNil(b.detail, "提示态要说明交接做什么")
    }

    /// 认领 → 网关四个 step。点完立刻变成「其他端处理」是这里必须拦住的回归。
    func testClaimThenGatewayProgress() throws {
        var m = HandoffMirror()
        m.apply(frame: frame("handoff.alert"))
        m.claim(key)
        XCTAssertEqual(m.step(key), .writing)
        // 网关把 handoff.running 也广播给本机：不能把本地步骤冲掉。
        m.apply(frame: frame("handoff.running"))
        XCTAssertEqual(m.step(key), .writing, "广播 running 不能覆盖本机已认领的步骤")

        m.apply(frame: frame("handoff.progress", ["step": "stopping"]))
        XCTAssertEqual(m.step(key), .writing)
        m.apply(frame: frame("handoff.progress", ["step": "rotating"]))
        XCTAssertEqual(m.step(key), .rotating)
        XCTAssertFalse(try XCTUnwrap(m.banner(key)).canStart, "进行中不能再给「立即交接」")
        m.apply(frame: frame("handoff.progress", ["step": "resuming"]))
        XCTAssertEqual(m.step(key), .resuming)

        m.apply(frame: frame("handoff.progress", ["step": "done", "note": "交接完成"]))
        XCTAssertNil(m.step(key), "完成后不能留着 step（否则「交接进行中」不消失）")
        XCTAssertEqual(m.state(key), "resolved")
        let done = try XCTUnwrap(m.banner(key))
        XCTAssertFalse(done.canStart)
        XCTAssertTrue(done.canDismiss)
    }

    func testRemoteRunningOffersTakeoverNotStart() throws {
        var m = HandoffMirror()
        m.apply(frame: frame("handoff.running"))
        let b = try XCTUnwrap(m.banner(key))
        XCTAssertFalse(b.canStart)
        XCTAssertTrue(b.canTakeover)
        XCTAssertFalse(b.canDismiss, "别的设备在跑时，本机不能替它结束")
        XCTAssertNil(b.detail)
    }

    func testClaimLostFallsBackToRemoteRunning() throws {
        var m = HandoffMirror()
        m.claim(key)
        m.claimLost(key)
        XCTAssertNil(m.step(key))
        XCTAssertTrue(try XCTUnwrap(m.banner(key)).canTakeover)
    }

    func testResolvedClearsEverything() {
        var m = HandoffMirror()
        m.claim(key)
        m.apply(frame: frame("handoff.resolved"))
        XCTAssertNil(m.banner(key), "结束（完成或忽略）后横幅必须消失")
        XCTAssertNil(m.step(key))
    }

    func testDismissClearsBannerLocally() {
        var m = HandoffMirror()
        m.apply(frame: frame("handoff.alert"))
        m.dismiss(key)
        XCTAssertNil(m.banner(key))
    }

    /// 租约过期：服务端把死了的认领读成 pending；已 resolve 的行必须把本机残留的步骤清掉。
    func testContactsAreAuthoritative() {
        var m = HandoffMirror()
        m.claim(key)
        m.applyContacts([(key, "resolved")])
        XCTAssertNil(m.banner(key))
        m.applyContacts([(key, "pending")])
        XCTAssertEqual(m.state(key), "pending")
        m.applyContacts([(key, nil)])
        XCTAssertNil(m.banner(key))
    }

    /// 仓库里的同一批 fixture 字节，喂给 Swift 侧的镜像（三端共用的契约样本）。
    func testFixtureFramesReplay() throws {
        let dir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("protocol/fixtures")
        var m = HandoffMirror()
        for name in ["handoff.alert", "handoff.running", "handoff.progress", "handoff.resolved"] {
            let data = try Data(contentsOf: dir.appendingPathComponent("\(name).json"))
            let f = try XCTUnwrap(try JSONSerialization.jsonObject(with: data) as? [String: Any])
            m.apply(frame: f)
        }
        let k = HandoffMirror.key("m1", "owner")
        XCTAssertEqual(m.state(k), "resolved", "fixture 序列的最后一条是 resolved")
        XCTAssertNil(m.banner(k))
    }
}
