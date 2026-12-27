import XCTest
@testable import HermesLink

/// `AppBuild.current(bundle:)` 的三种取值：能解析 / 缺失 / 非数字。
/// 对应 "#54 Mac 客户端 app_build 恒为 1"：build 号必须来自 `CFBundleVersion`，取不到回落 0。
final class AppBuildTest: XCTestCase {

    func testParsesNumericBuild() {
        XCTAssertEqual(AppBuild.current(bundle: TestBundle(info: ["CFBundleVersion": "403"])), 403)
    }

    func testMissingFallsBackToZero() {
        XCTAssertEqual(AppBuild.current(bundle: TestBundle(info: [:])), 0)
    }

    func testNonNumericFallsBackToZero() {
        XCTAssertEqual(AppBuild.current(bundle: TestBundle(info: ["CFBundleVersion": "dev-build"])), 0)
    }
}

/// 注入固定 `infoDictionary` 的假 bundle，让取值函数可测（`Bundle.main` 无法在单测里替换）。
private final class TestBundle: Bundle {
    private let info: [String: Any]

    init(info: [String: Any]) {
        self.info = info
        super.init()
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override var infoDictionary: [String: Any]? { info }
}
