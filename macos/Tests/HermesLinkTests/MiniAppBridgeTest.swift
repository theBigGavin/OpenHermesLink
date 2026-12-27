import XCTest
@testable import HermesLink

/// 小程序 Bridge 的语义测试（macOS 宿主侧）。
///
/// 端到端（页面里 window.hermeslink 是否可用）在 Android 上已经验证过；这里锁的是宿主侧的判据：
/// 路径白名单、storage 按 slug 隔离、context 字段齐全。这三条一旦松动，小程序就能变成一条
/// 绕过凭据边界的通道。
final class MiniAppBridgeTest: XCTestCase {

    private func bridge(slug: String = "t") -> MiniAppWeb.Bridge {
        MiniAppWeb.Bridge(slug: slug, node: "node-1", api: nil)
    }

    func testContextCarriesNodeAndSlug() async {
        let (ok, payload) = await bridge().handle(method: "context", args: "[]")
        XCTAssertTrue(ok)
        XCTAssertTrue(payload.contains("\"slug\":\"t\""))
        XCTAssertTrue(payload.contains("\"node\":\"node-1\""))
        XCTAssertTrue(payload.contains("\"appVersion\""))
    }

    func testRejectsPathsOutsideApi() async {
        for bad in ["/admin", "https://example.com/api/v1/x", "api/v1/x"] {
            let args = "[{\"path\":\"\(bad)\",\"method\":\"GET\"}]"
            let (ok, payload) = await bridge().handle(method: "request", args: args)
            XCTAssertFalse(ok, "必须拒绝 \(bad)")
            XCTAssertTrue(payload.contains("error"))
        }
    }

    func testStorageIsScopedPerSlugAndRoundTrips() async {
        let a = bridge(slug: "alpha")
        let b = bridge(slug: "beta")
        _ = await a.handle(method: "storageSet", args: "[\"k\",\"va\"]")
        let (_, gotA) = await a.handle(method: "storageGet", args: "[\"k\"]")
        let (_, gotB) = await b.handle(method: "storageGet", args: "[\"k\"]")
        XCTAssertTrue(gotA.contains("\"value\":\"va\""))
        XCTAssertTrue(gotB.contains("\"value\":\"\""), "另一个小程序不能看到这个键")
        _ = await a.handle(method: "storageRemove", args: "[\"k\"]")
        let (_, after) = await a.handle(method: "storageGet", args: "[\"k\"]")
        XCTAssertTrue(after.contains("\"value\":\"\""))
    }

    func testOversizeValueRejected() async {
        let big = String(repeating: "x", count: 70000)
        let (ok, payload) = await bridge().handle(method: "storageSet", args: "[\"k\",\"\(big)\"]")
        XCTAssertFalse(ok)
        XCTAssertTrue(payload.contains("64KB"))
    }

    func testUnknownMethodIsAnError() async {
        let (ok, payload) = await bridge().handle(method: "shell", args: "[]")
        XCTAssertFalse(ok)
        XCTAssertTrue(payload.contains("unknown method"))
    }
}
