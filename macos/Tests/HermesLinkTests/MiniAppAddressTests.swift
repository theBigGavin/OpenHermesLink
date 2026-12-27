import XCTest
@testable import HermesLink

/// M-428：地址不可用时**不许**静默跳过加载（状态永远停在 `.loading` = 空转、零提示，正是
/// 「纯黑空白」的另一种形状），必须变成一次**带原因的失败**，宿主才能画「失败 + 重试」。
final class MiniAppAddressTests: XCTestCase {

    func testResolvesHTTPSDirectLeg() {
        guard case .loadable(let url) = MiniAppAddress.resolve("https://node-3.d.example.com:50191/") else {
            return XCTFail("直连腿必须可加载")
        }
        XCTAssertEqual(url.host, "node-3.d.example.com")
    }

    func testEmptyAddressIsAVisibleUnusableNotASilentSkip() {
        guard case .unusable(let info) = MiniAppAddress.resolve("   ") else {
            return XCTFail("空地址必须是可见失败，不能被静默跳过")
        }
        XCTAssertFalse(info.detail.isEmpty, "失败必须带可读原因")
        XCTAssertEqual(info.kind, .other, "地址不可用是声明问题，不是网络抖动")
    }

    func testMalformedAddressIsUnusable() {
        if case .loadable = MiniAppAddress.resolve("not a url") {
            XCTFail("不可解析的地址不许当成可加载")
        }
    }

    func testNonHTTPSchemeIsUnusable() {
        if case .loadable = MiniAppAddress.resolve("file:///tmp/x.html") {
            XCTFail("只允许 http(s)：file:// 不是能进 WebView 的小程序地址")
        }
    }
}
