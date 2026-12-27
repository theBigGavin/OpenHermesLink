import XCTest
@testable import HermesLink

/// M-428：小程序加载失败必须可见且**可自诊** —— 分类（证书/超时/DNS/HTTP/网络）+ 主机 + 地址 +
/// 原始描述，外加「非直连腿」时的可操作提示。修前只回传 `error.localizedDescription`
/// （一句话里既没有类别也没有主机/地址，用户看到纯黑 + 一句系统文案）。
final class MiniAppLoadFailureTests: XCTestCase {

    private func urlError(_ code: Int) -> NSError {
        NSError(domain: NSURLErrorDomain, code: code, userInfo: [NSLocalizedDescriptionKey: "boom"])
    }

    // MARK: 分类

    func testClassifiesTLSChallengeRejectionAsCertificate() {
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorServerCertificateUntrusted)), .certificate)
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorSecureConnectionFailed)), .certificate)
    }

    func testClassifiesTimeoutDNSAndNetwork() {
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorTimedOut)), .timeout)
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorCannotFindHost)), .dns)
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorDNSLookupFailed)), .dns)
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorNotConnectedToInternet)), .offline)
        XCTAssertEqual(MiniAppLoadErrorKind.classify(urlError(NSURLErrorCannotConnectToHost)), .offline)
    }

    func testUnknownDomainIsOther() {
        XCTAssertEqual(MiniAppLoadErrorKind.classify(NSError(domain: "com.example", code: 1)), .other)
    }

    // MARK: 信息四要素

    func testFailureFromErrorCarriesKindHostURLDetail() {
        let info = MiniAppLoadFailureInfo.from(
            error: urlError(NSURLErrorServerCertificateUntrusted),
            url: "https://gw.d.example.com:50191/miniapp/nodestatus/")
        XCTAssertEqual(info.kind, .certificate)
        XCTAssertEqual(info.host, "gw.d.example.com")
        XCTAssertEqual(info.url, "https://gw.d.example.com:50191/miniapp/nodestatus/")
        XCTAssertFalse(info.detail.isEmpty, "detail 要保留原始描述")
        XCTAssertNil(info.status)
    }

    func testHTTPFailureCarriesStatus() {
        let info = MiniAppLoadFailureInfo.http(status: 404, url: "https://ss.d.example.com:50191/")
        XCTAssertEqual(info.kind, .http)
        XCTAssertEqual(info.status, 404)
        XCTAssertEqual(info.host, "ss.d.example.com")
        XCTAssertTrue(info.detail.contains("404"))
    }

    // MARK: 可见文案（类别 + 主机 + 地址 + 描述 + 可操作提示）

    // `MiniAppLoadFailure` 是 SwiftUI View（全局 actor 隔离），构造它 + 读 `reason` 要走主 actor。
    @MainActor
    func testFailureSurfaceShowsCategoryHostAddressAndRetry() {
        let info = MiniAppLoadFailureInfo.from(
            error: urlError(NSURLErrorServerCertificateUntrusted),
            url: "https://gateway.example.com/miniapp/nodestatus/")
        var retried = false
        let view = MiniAppLoadFailure(info: info, isDirectLeg: false, onRetry: { retried = true })
        let text = view.reason

        XCTAssertTrue(text.contains(info.kind.label), "要显示失败类别：\(text)")
        XCTAssertTrue(text.contains("gateway.example.com"), "要显示主机：\(text)")
        XCTAssertTrue(text.contains(info.url), "要显示完整地址便于排障：\(text)")
        XCTAssertTrue(text.contains(info.detail), "要带原始描述：\(text)")
        XCTAssertTrue(text.contains("*.d.example.com"), "非直连腿要给可操作提示：\(text)")
        view.onRetry()
        XCTAssertTrue(retried, "必须提供重试入口")
    }

    @MainActor
    func testDirectLegFailureHasNoTunnelHint() {
        let info = MiniAppLoadFailureInfo(kind: .timeout, host: "ss.d.example.com",
                                          url: "https://ss.d.example.com:50191/", detail: "timed out",
                                          status: nil)
        let view = MiniAppLoadFailure(info: info, isDirectLeg: true, onRetry: {})
        XCTAssertFalse(view.reason.contains("*.d.example.com"),
                       "直连腿的失败是网络问题，不该提示换地址：\(view.reason)")
    }
}
