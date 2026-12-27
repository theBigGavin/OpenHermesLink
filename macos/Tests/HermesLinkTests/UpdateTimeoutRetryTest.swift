import XCTest
@testable import HermesLink

/// M-380 的第二半：4s 超时紧于公网路径。m1 实测一次 app-version 往返 5.41s，
/// 更新路径的请求超时**必须**明确大于这个实测值，否则正常往返会被判成失败。
/// 同时钉住「检查失败后重试的是检查本身」——释放这一条不许退化成对着不存在的 release 下载。
@MainActor
final class UpdateTimeoutRetryTest: XCTestCase {

    func testTransferTimeoutCoversPublicPath() {
        XCTAssertGreaterThan(Updater.transferTimeout, 5.41,
                             "更新路径超时必须容得下 m1 实测的公网往返（5.41s）")
    }

    func testRetryAfterCheckFailureRerunsCheck() async {
        let u = Updater()
        // 127.0.0.1:1 无人监听：连接被拒、快且确定。
        u.bind(GatewayAPI(base: "http://127.0.0.1:1", deviceId: "d", secret: "s", timeout: 2))
        await u.check()
        XCTAssertEqual(u.phase, .failed)
        await u.retry()
        XCTAssertEqual(u.phase, .failed, "重试仍失败时保持 .failed，不能悄悄翻成 idle/已是最新")
        XCTAssertNotNil(u.lastError)
    }
}
