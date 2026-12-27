import XCTest
@testable import HermesLink

/// M-431：进入**内嵌 WebView**的地址必须是直连腿（host 以 `.d.example.com` 结尾），
/// 不许是 `browserURL`（那是换回 CF 域名、给系统浏览器用的）。
///
/// 为什么单测能抓住：两个宿主入口都读 `MiniApp.webViewURL` 这一处；只要它跟着 `browserURL`
/// 走，这条断言就红 —— 修前正是如此（打到 CF 域名 → 客户端 pin 不认 → 静默空白）。
final class MiniAppWebURLTests: XCTestCase {

    func testEmbeddedWebViewURLIsTheDirectLegNotTheBrowserDomain() {
        let app = MiniApp(slug: "devbox", title: "devbox 状态台",
                          url: "https://devbox.d.example.com:50191/",
                          node: "devbox", icon: "", runtime: "web",
                          publicUrl: "https://devbox.example.com/")

        XCTAssertEqual(app.webViewURL, app.url, "内嵌 WebView 一律走直连腿（app.url）")
        XCTAssertNotEqual(app.webViewURL, app.browserURL, "不许把给浏览器用的 CF 域名塞进 WebView")

        let host = URLComponents(string: app.webViewURL)?.host ?? ""
        XCTAssertTrue(host.hasSuffix(".d.example.com"),
                      "凡进入内嵌 WebView 的地址，host 必须以 .d.example.com 结尾，实得「\(host)」")
    }

    /// 没有 publicUrl 时 `browserURL` 会把 `.d.` 换成 CF 域名；WebView 仍必须留在直连腿。
    func testEmbeddedWebViewURLKeepsDirectHostEvenWhenBrowserURLRewritesIt() {
        let app = MiniApp(slug: "node-3", title: "node-3 状态台",
                          url: "https://node-3.d.example.com:50191",
                          node: "node-3", icon: "", runtime: "web", publicUrl: "")
        XCTAssertEqual(app.browserURL, "https://node-3.example.com/")
        let host = URLComponents(string: app.webViewURL)?.host ?? ""
        XCTAssertEqual(host, "node-3.d.example.com")
    }

    /// 清单只给了浏览器域名（`url` 空、`public_url` 有值）时，WebView 地址**不许**回退到它 ——
    /// 隧道域名进了 WebView 就是 M-431 的静默空白。空地址交给 `MiniAppAddress` 转成可见失败。
    func testEmbeddedWebViewURLNeverFallsBackToBrowserDomain() {
        let app = MiniApp(slug: "x", title: "x", url: "", node: "m1",
                          icon: "", runtime: "web", publicUrl: "https://x.example.com")
        XCTAssertEqual(app.webViewURL, "", "内嵌 WebView 不回退到 browserURL（CF 隧道域名）")
        XCTAssertNotEqual(app.webViewURL, app.browserURL)
        XCTAssertFalse(app.isDirectLeg, "空地址不是直连腿，交由 MiniAppAddress 判为可见失败")
    }
}
