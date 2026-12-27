import XCTest
@testable import HermesLink

/// 浏览器地址推导：直连域名带自签证书和 :50191，浏览器打开只会得到证书警告。
/// 规则和 Android 端保持一致（那里有 MiniAppBrowserUrlTest）。
final class ModelsTest: XCTestCase {
    func testDirectHostMapsBackToPublicDomain() {
        let app = MiniApp(slug: "ss", title: "股票", url: "https://ss.d.example.com:50191/",
                          node: "node-1", icon: "", runtime: "web", publicUrl: "")
        XCTAssertEqual(app.browserURL, "https://ss.example.com/")
    }

    func testPublicUrlWins() {
        let app = MiniApp(slug: "x", title: "x", url: "https://internal:8080/",
                          node: "m1", icon: "", runtime: "web", publicUrl: "https://x.example.com")
        XCTAssertEqual(app.browserURL, "https://x.example.com")
    }

    func testPlainUrlUnchanged() {
        let app = MiniApp(slug: "l", title: "l", url: "https://example.com", node: "",
                          icon: "", runtime: "web", publicUrl: "")
        XCTAssertEqual(app.browserURL, "https://example.com")
    }

    /// M-431：内嵌 WebView 只走直连腿（`url`），绝不等于给系统浏览器用的 `browserURL`。
    /// 隧道域名（CF）的证书不在客户端 pin 集合里，进 WebView 必被 TLS 挑战拒掉 → 静默空白。
    func testWebViewURLUsesDirectLegNotTunnelDomain() {
        let app = MiniApp(slug: "ss", title: "股票", url: "https://ss.d.example.com:50191/",
                          node: "node-1", icon: "", runtime: "web", publicUrl: "")
        XCTAssertEqual(app.webViewURL, "https://ss.d.example.com:50191/")
        XCTAssertEqual(app.browserURL, "https://ss.example.com/")
        XCTAssertNotEqual(app.webViewURL, app.browserURL, "WebView 地址与浏览器地址必须分开")
        XCTAssertTrue(app.isDirectLeg)
    }

    /// `publicUrl`（隧道域名）只影响 `browserURL`；WebView 仍读清单给的 `url`（直连腿）。
    func testWebViewURLIgnoresPublicUrlOverride() {
        let app = MiniApp(slug: "x", title: "x", url: "https://internal:8080/",
                          node: "m1", icon: "", runtime: "web", publicUrl: "https://x.example.com")
        XCTAssertEqual(app.webViewURL, "https://internal:8080/")
        XCTAssertEqual(app.browserURL, "https://x.example.com")
        XCTAssertFalse(app.isDirectLeg, "隧道/内网地址不是直连腿")
    }
}
