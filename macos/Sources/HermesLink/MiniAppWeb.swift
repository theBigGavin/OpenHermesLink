import Foundation
import SwiftUI
import WebKit

/// 加载失败的**分类**（M-428）：页面空白时用户要能自诊 —— 至少知道是「证书不被信任」
/// 还是「超时 / 找不到主机 / 服务器报错」，而不是一句系统文案。
///
/// 纯值类型、**不依赖 WebKit**：分类函数喂 `NSError` 即可，单测能直接在 JVM/mac 上跑。
enum MiniAppLoadErrorKind: String, Equatable, Sendable {
    /// TLS 挑战被拒：客户端 pin 不认这张叶子（M-428 的根因 —— 隧道域名证书不在 pin 集合里）。
    case certificate
    case timeout
    case dns
    case http
    case offline
    case other

    /// 界面短标签。
    var label: String {
        switch self {
        case .certificate: return L10n.t("证书不被信任")
        case .timeout: return L10n.t("连接超时")
        case .dns: return L10n.t("找不到主机")
        case .http: return L10n.t("服务器返回错误")
        case .offline: return L10n.t("网络不可达")
        case .other: return L10n.t("加载失败")
        }
    }

    /// 从 `NSURLError` 分类（纯函数，单测直接喂 NSError）。
    static func classify(_ error: NSError) -> MiniAppLoadErrorKind {
        guard error.domain == NSURLErrorDomain else { return .other }
        switch error.code {
        case NSURLErrorServerCertificateUntrusted,
             NSURLErrorServerCertificateHasBadDate,
             NSURLErrorServerCertificateHasUnknownRoot,
             NSURLErrorServerCertificateNotYetValid,
             NSURLErrorClientCertificateRejected,
             NSURLErrorClientCertificateRequired,
             NSURLErrorSecureConnectionFailed:
            return .certificate
        case NSURLErrorTimedOut:
            return .timeout
        case NSURLErrorCannotFindHost, NSURLErrorDNSLookupFailed:
            return .dns
        case NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost,
             NSURLErrorCannotConnectToHost, NSURLErrorDataNotAllowed:
            return .offline
        default:
            return .other
        }
    }
}

/// 一次加载失败的**可见信息**（M-428）：类别 + 主机 + 地址 + 原始描述。
///
/// 过去只回传 `error.localizedDescription` —— 一句话里既没有「证书不被信任」这种类别，也没有
/// 出问题的主机/地址，排障只能靠猜。现在把四要素都带上，界面直接显示。
struct MiniAppLoadFailureInfo: Equatable, Sendable {
    let kind: MiniAppLoadErrorKind
    let host: String
    let url: String
    let detail: String
    /// HTTP 状态码（`kind == .http` 时有意义）。
    let status: Int?

    static func from(error: NSError, url: String) -> MiniAppLoadFailureInfo {
        MiniAppLoadFailureInfo(kind: .classify(error), host: host(of: url),
                               url: url, detail: error.localizedDescription, status: nil)
    }

    static func http(status: Int, url: String) -> MiniAppLoadFailureInfo {
        MiniAppLoadFailureInfo(kind: .http, host: host(of: url), url: url,
                               detail: "HTTP \(status)", status: status)
    }

    static func host(of url: String) -> String {
        let h = URLComponents(string: url)?.host ?? ""
        return h.isEmpty ? (url.isEmpty ? L10n.t("（未知地址）") : url) : h
    }

    /// 地址本身不可用（空 / 不可解析 / 非 http(s)）：不是网络错误，是**声明问题**。
    /// 归到 `.other`，主机取解析出来的部分（没有就显示原串）。
    static func unusable(address: String, detail: String) -> MiniAppLoadFailureInfo {
        MiniAppLoadFailureInfo(kind: .other, host: host(of: address),
                               url: address, detail: detail, status: nil)
    }
}

/// 一次导航的结果（宿主据此决定「加载中/成功/失败」），失败必须可见（M-428/M-431）。
/// 纯值类型，单测可回归；`MiniAppLoadState` 由它派生。
enum MiniAppLoadEvent: Equatable {
    case started
    case finished
    case failed(MiniAppLoadFailureInfo)
}

/// 宿主持有的加载状态。`.failed` 存**可读的失败信息** —— 页面空白时用户看到的是它 + 一个
/// 重试按钮，不是纯黑一片。
enum MiniAppLoadState: Equatable {
    case loading
    case loaded
    case failed(MiniAppLoadFailureInfo)

    init(_ event: MiniAppLoadEvent) {
        switch event {
        case .started: self = .loading
        case .finished: self = .loaded
        case .failed(let info): self = .failed(info)
        }
    }
}

/// 把清单里的地址解析成能交给 `WKWebView` 的 URL。
///
/// 为什么单独一条：旧写法 `if let url = URL(string: app.webViewURL)` 在解析失败时**静默跳过
/// 加载**，状态永远停在 `.loading` —— 屏幕上是空转、零提示，正是 M-428 说的「纯黑空白」的另一种
/// 形状。这里把「地址不可用」变成一次**带原因的失败**，宿主才能画「失败 + 重试」。
///
/// 纯值类型、不碰 WebKit，单测可回归（`MiniAppAddressTests`）。
enum MiniAppAddress: Equatable {
    case loadable(URL)
    case unusable(MiniAppLoadFailureInfo)

    static func resolve(_ raw: String) -> MiniAppAddress {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            return .unusable(.unusable(address: text, detail: L10n.t("小程序没有可加载的地址")))
        }
        guard let url = URL(string: text),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host, !host.isEmpty else {
            return .unusable(.unusable(address: text, detail: L10n.t("小程序地址无法解析")))
        }
        return .loadable(url)
    }
}

/// macOS 的小程序宿主：WKWebView + 与 Android 同一份 JS SDK。
///
/// 与 Android 的差别只有一个：WKWebView 没有同步 JS 桥，只能走
/// `window.webkit.messageHandlers` 异步回包。所以文档开始时注入一个同名对象
/// `HermesLinkNative.invokeAsync(id, method, argsJson)`，处理完再调
/// `hermeslink.__resolve(id, ok, payload)` —— SDK 里专门留了这条异步路径，五个端共用。
///
/// 边界与 Android 一致（docs/MINIAPP-RUNTIME.md）：只允许 `/api/` 相对路径、凭据由宿主加、
/// storage 按 slug 隔离、不允许任意导航。
struct MiniAppWeb: NSViewRepresentable {
    let app: MiniApp
    let api: GatewayAPI?
    @Binding var toast: String?

    func makeCoordinator() -> Bridge {
        // 显式标签：`onLoad` 排在最后且有默认值，尾随闭包会错绑到它（不是 onToast）。
        // `loadURL` 用于失败分类（主机/地址），provisional 失败时 webView.url 还是 nil。
        Bridge(slug: app.slug, node: app.node, api: api, loadURL: app.webViewURL,
               onToast: { text in toast = text })
    }

    func makeNSView(context: Context) -> WKWebView {
        let web = MiniAppWeb.makeWebView(bridge: context.coordinator)
        // 只走直连腿：browserURL（CF 隧道域名）的证书不在 pin 集合里，进 WebView 必被拒（M-431）。
        if let url = URL(string: app.webViewURL) {
            web.load(URLRequest(url: url))
        }
        return web
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {}

    /// App 与命令行探针共用这一个入口：探针绿了，App 里就是绿的。
    @MainActor
    static func makeWebView(bridge: Bridge) -> WKWebView {
        let config = WKWebViewConfiguration()
        let controller = WKUserContentController()
        controller.add(bridge, name: "hermeslink")
        controller.addUserScript(WKUserScript(source: glue, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        controller.addUserScript(WKUserScript(source: sdkSource, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.userContentController = controller

        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = bridge
        web.setValue(false, forKey: "drawsBackground")   // 跟随 App 主题，不要白底闪一下
        return web
    }

    /// 页面侧看到的对象：把同步 API 转成一次 postMessage。
    static let glue = """
    window.HermesLinkNative = {
      invokeAsync: function (id, method, argsJson) {
        window.webkit.messageHandlers.hermeslink.postMessage({ id: id, method: method, args: argsJson });
      }
    };
    """

    /// SDK 源码：App 里从包内读；命令行探针读仓库里的同一份文件。
    static var sdkSource: String {
        if let url = Bundle.main.url(forResource: "hermeslink", withExtension: "js"),
           let text = try? String(contentsOf: url, encoding: .utf8) {
            return text
        }
        let fallback = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("app/app/src/main/assets/miniapp/hermeslink.js")
        return (try? String(contentsOf: fallback, encoding: .utf8)) ?? "/* sdk missing */"
    }

    final class Bridge: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        private let slug: String
        private let node: String
        private let api: GatewayAPI?
        /// 本次加载的地址：失败分类要带上主机/地址，而 provisional 失败时 `webView.url` 还是 nil。
        private let loadURL: String
        private let onToast: (String) -> Void
        /// 导航结果回报（宿主据此显示失败 + 重试）。默认 nil = 不关心（探针/单测）。
        private let onLoad: (@MainActor @Sendable (MiniAppLoadEvent) -> Void)?

        init(slug: String, node: String, api: GatewayAPI?, loadURL: String = "",
             onToast: @escaping (String) -> Void = { _ in },
             onLoad: (@MainActor @Sendable (MiniAppLoadEvent) -> Void)? = nil) {
            self.slug = slug
            self.node = node
            self.api = api
            self.loadURL = loadURL
            self.onToast = onToast
            self.onLoad = onLoad
        }

        /// TLS 挑战：网关链路的叶子走 `CertPin`，**直连那条 WS 的中继叶子**走本次分配登记的
        /// 指纹（`VncDirectRoute.acceptedPins()`）。缺了后一条，直连即使被路由选中，WKWebView
        /// 也会在 TLS 阶段拒掉，页面只能退回网关 —— mac 上「直连腿从未被采用」（37/37 direct=false）
        /// 的直接原因。Android 侧由 `MiniApps.MiniAppPins` 做同一件事。
        func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                     completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
                  let trust = challenge.protectionSpace.serverTrust else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            let leaf = VncDirectRoute.leafPin(trust) ?? ""
            if CertPin.matches(trust) || VncDirectRoute.trustsWebViewLeaf(leaf) {
                completionHandler(.useCredential, URLCredential(trust: trust))
                return
            }
            completionHandler(.performDefaultHandling, nil)
        }

        // MARK: 导航结果（失败必须可见，M-428/M-431）

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            emit(.started)
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            emit(.finished)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            emit(.failed(failure(error, webView)))
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                     withError error: Error) {
            // TLS 挑战被拒（pin 不认这张叶子）走的正是这条路 —— 页面因此纯黑一片，
            // 过去没有任何提示。现在把**分类 + 主机 + 地址**交回宿主显示（M-428）。
            emit(.failed(failure(error, webView)))
        }

        /// 非 2xx（含 4xx/5xx）也要可见：WKWebView 对 HTTP 错误不调 didFail*，会当成功渲染出
        /// 服务器的错误页或空白 —— 正是「纯黑、零提示」的另一种来源。主文档响应非 2xx 即拒。
        func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                     decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            if navigationResponse.isForMainFrame,
               let http = navigationResponse.response as? HTTPURLResponse, http.statusCode >= 400 {
                let url = navigationResponse.response.url?.absoluteString ?? effectiveURL(webView)
                emit(.failed(.http(status: http.statusCode, url: url)))
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.allow)
        }

        /// 把一次底层错误分类成可见信息（主机取自本次加载的地址）。
        private func failure(_ error: Error, _ webView: WKWebView) -> MiniAppLoadFailureInfo {
            MiniAppLoadFailureInfo.from(error: error as NSError, url: effectiveURL(webView))
        }

        /// 失败地址：优先清单里本次要加载的 `loadURL`（provisional 失败时 `webView.url` 仍是 nil）。
        private func effectiveURL(_ webView: WKWebView) -> String {
            if !loadURL.isEmpty { return loadURL }
            return webView.url?.absoluteString ?? ""
        }

        /// WebKit 的导航回调固定投递在主线程；把纯值 `MiniAppLoadEvent` 派回主 actor 再回调，
        /// 与 `MiniAppUiBridge.Handler` 同一口径（不靠逃逸检查开关压并发错误）。
        private func emit(_ event: MiniAppLoadEvent) {
            guard let onLoad else { return }
            MainActor.assumeIsolated { onLoad(event) }
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any],
                  let id = body["id"] as? String,
                  let method = body["method"] as? String,
                  let web = message.webView else { return }
            let args = (body["args"] as? String) ?? "[]"
            Task { @MainActor in
                let (ok, payload) = await handle(method: method, args: args)
                let js = "window.hermeslink && window.hermeslink.__resolve(\(jsonQuote(id)), \(ok ? "true" : "false"), \(jsonQuote(payload)))"
                web.evaluateJavaScript(js, completionHandler: nil)
            }
        }

        /// internal 以便单测：桥的语义（路径白名单、storage 隔离、context 字段）应当可回归。
        func handle(method: String, args: String) async -> (Bool, String) {
            let list = (try? JSONSerialization.jsonObject(with: Data(args.utf8)) as? [Any]) ?? []
            switch method {
            case "context":
                let dark = NSApp?.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                let ctx: [String: Any] = [
                    "slug": slug,
                    "node": node,
                    "profile": "default",
                    "theme": dark ? "dark" : "light",
                    "locale": Locale.current.identifier,
                    "appVersion": Updater.currentVersion,
                    "build": Updater.currentBuild,
                ]
                return (true, json(ctx))
            case "request":
                guard let dict = list.first as? [String: Any],
                      let path = dict["path"] as? String else { return (false, err("bad request")) }
                guard path.hasPrefix("/api/") else { return (false, err("path must start with /api/")) }
                guard let api else { return (false, err("link not configured")) }
                let httpMethod = (dict["method"] as? String ?? "GET").uppercased()
                do {
                    let (code, text) = try await api.bridgeRequest(path: path, method: httpMethod,
                                                                   body: dict["body"] as? String)
                    return (true, json(["status": code, "body": text]))
                } catch {
                    return (false, err(error.localizedDescription))
                }
            case "storageGet":
                return (true, json(["value": UserDefaults.standard.string(forKey: defaultsKey(list.first as? String ?? "")) ?? ""]))
            case "storageSet":
                let key = list.first as? String ?? ""
                let value = list.count > 1 ? (list[1] as? String ?? "") : ""
                guard value.utf8.count <= 65536 else { return (false, err("value exceeds 64KB")) }
                UserDefaults.standard.set(value, forKey: defaultsKey(key))
                return (true, json(["ok": true]))
            case "storageRemove":
                UserDefaults.standard.removeObject(forKey: defaultsKey(list.first as? String ?? ""))
                return (true, json(["ok": true]))
            case "toast":
                onToast(list.first as? String ?? "")
                return (true, json(["ok": true]))
            case "log":
                Log.write("miniapp.\(slug): " + String((list.first as? String ?? "").prefix(300)))
                return (true, json(["ok": true]))
            case "ui":
                // 全屏：mac 上就是窗口全屏（和浏览器的 Fullscreen API 同一件事，但不需要用户手势）。
                // 方向在 mac 上没有意义，明确回 unsupported，页面据此不再等。
                let dict = list.first as? [String: Any] ?? [:]
                if let fs = dict["fullscreen"] as? Bool,
                   let win = NSApp?.keyWindow ?? NSApp?.mainWindow {
                    let isFull = win.styleMask.contains(.fullScreen)
                    if isFull != fs { win.toggleFullScreen(nil) }
                }
                return (true, json(["ok": true, "orientation": "unsupported"]))
            case "close":
                return (true, json(["ok": true]))
            default:
                return (false, err("unknown method: \(method)"))
            }
        }

        private func defaultsKey(_ key: String) -> String { "miniapp.\(slug).\(key)" }

        private func json(_ object: Any) -> String {
            guard let data = try? JSONSerialization.data(withJSONObject: object),
                  let text = String(data: data, encoding: .utf8) else { return "{}" }
            return text
        }

        private func err(_ message: String) -> String { json(["error": message]) }

        private func jsonQuote(_ s: String) -> String {
            let data = try? JSONSerialization.data(withJSONObject: [s])
            let arr = data.flatMap { String(data: $0, encoding: .utf8) } ?? "[\"\"]"
            return String(arr.dropFirst().dropLast())
        }
    }
}

/// 小程序加载失败的可见面（M-428/M-431 同口径）：给出「失败 + 自诊 + 重试」，绝不静默空白。
///
/// 两条入口（`MiniAppWeb` 单视图、`MiniAppSessionHost` 浮窗/整页宿主）复用同一份视图。
/// 文案含**失败类别 + 主机 + 具体地址 + 原始描述**（排障要能定位到哪台主机、哪条地址、哪种失败）；
/// `isDirectLeg == false` 时再补一句可操作提示：清单给的是隧道地址，客户端 pin 不认它 ——
/// 这不是网络抖动，重试也救不了，应当让节点换直连腿（`*.d.example.com`）。
struct MiniAppLoadFailure: View {
    let info: MiniAppLoadFailureInfo
    let isDirectLeg: Bool
    let onRetry: () -> Void
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        VStack {
            EmptyState(
                title: L10n.t("小程序加载失败"),
                reason: reason,
                actionTitle: L10n.t("重试"),
                action: onRetry)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Ux.surface(scheme))
    }

    /// 可自诊的文案（M-428）：类别 + 主机 + 地址 + 原始描述（+ 非直连腿的可操作提示）。
    /// 纯字符串拼接，单测直接断言四要素都在。
    var reason: String {
        var lines = ["\(info.kind.label)：\(info.host)"]
        lines.append(L10n.t("地址") + "：" + info.url)
        if !info.detail.isEmpty { lines.append(info.detail) }
        if !isDirectLeg {
            lines.append(L10n.t("该地址不是客户端 pin 认得的直连腿；需要节点提供直连地址（*.d.example.com）。"))
        }
        return lines.joined(separator: "\n")
    }
}
