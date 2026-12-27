import XCTest
@testable import HermesLink

/// M-380 的反向判据：更新检查失败**必须**落到 `.failed`（并带原因），
/// 不能留在 `.idle` —— 界面在 `release == nil` 时把 `.idle` 渲染成「已是最新」，
/// 于是一个根本没连上/必失败的检查看着像"查过了，没有新版本"。
///
/// 这两条都不打外网、不连真网关：一条指向本机一个没有服务在听的端口（连接被拒），
/// 一条干脆不绑定 api。
@MainActor
final class UpdateCheckFailureTest: XCTestCase {

    func testCheckAgainstDeadEndpointFailsLoudly() async {
        let u = Updater()
        let before = u.phase
        // 127.0.0.1:1 不会有服务在听：连接被拒，确定性失败且不慢。
        u.bind(GatewayAPI(base: "http://127.0.0.1:1", deviceId: "d", secret: "s", timeout: 2))
        await u.check()
        // 可复跑读数：`swift test --filter UpdateCheckFailureTest` 打印这一行。
        print("update_check_failure[dead-endpoint]: phase_before=\(before.rawValue) "
              + "phase_after=\(u.phase.rawValue) trace=\(u.phaseTrace.joined(separator: "→")) "
              + "release=\(u.release == nil ? "nil" : "set") error=\(u.lastError ?? "-")")

        XCTAssertEqual(u.phase, .failed, "检查失败必须切到 .failed，不能留在 .idle（会被显示成已是最新）")
        XCTAssertNotNil(u.lastError, "失败必须带原因（界面把它显示出来）")
        XCTAssertNil(u.release, "检查失败时没有可用清单")
    }

    func testCheckWithoutAPIFailsLoudly() async {
        let u = Updater()
        await u.check()
        print("update_check_failure[unpaired]: phase=\(u.phase.rawValue) "
              + "trace=\(u.phaseTrace.joined(separator: "→")) error=\(u.lastError ?? "-")")
        XCTAssertEqual(u.phase, .failed, "未配对/未连接也要给明确失败态，不许静默 return")
        XCTAssertNotNil(u.lastError)
        XCTAssertNil(u.release)
    }
}
