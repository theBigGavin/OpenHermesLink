import AppKit
import WebKit

/// 小程序宿主的命令行探针：离屏跑一遍 `/miniapp/selftest`，把三块结果打到 stdout。
///
/// 为什么需要它：这台 m1 没有屏幕录制权限，UI 里的验证只能靠肉眼；而"Bridge 通不通"是一句话
/// 就能判的事，应该有一个可复跑的读数。探针用的**就是** App 内的宿主代码
/// （`MiniAppWeb.makeWebView`），所以它绿了，App 里就是绿的。
enum MiniAppProbe {
    /// 在**已启动的 App** 里跑（GUI 会话，WebKit 才真正加载）：
    /// `open -a /Applications/HermesLink.app --args --miniapp-probe-file /tmp/mp.json --miniapp-probe-url <url>`
    /// 结果写文件后退出 App —— 这样能拿到 Mac 端的端到端证据，而不依赖屏幕录制权限。
    @MainActor
    static func runInApp(outputPath: String, urlString: String) {
        guard let url = URL(string: urlString) else {
            try? "bad url".write(toFile: outputPath, atomically: true, encoding: .utf8)
            NSApp.terminate(nil)
            return
        }
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 900),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.title = "miniapp probe"
        let api = CredentialsStore.load().map {
            GatewayAPI(base: $0.server, deviceId: $0.deviceId, secret: $0.secret)
        }
        let bridge = MiniAppWeb.Bridge(slug: "selftest", node: "node-1", api: api,
                                       loadURL: urlString)
        let web = MiniAppWeb.makeWebView(bridge: bridge)
        window.contentView = web
        window.makeKeyAndOrderFront(nil)
        web.load(URLRequest(url: url))

        DispatchQueue.main.asyncAfter(deadline: .now() + 12) {
            let js = """
            (function(){
              var out = { hasBridge: !!window.hermeslink };
              ['ctx','req','sto'].forEach(function(id){
                var el = document.getElementById(id);
                var pre = el && el.querySelector('pre');
                out[id] = pre ? (pre.className + ': ' + pre.textContent) : 'missing';
              });
              return JSON.stringify(out);
            })()
            """
            web.evaluateJavaScript(js) { value, error in
                let text = (value as? String) ?? "eval error: \(error?.localizedDescription ?? "?")"
                try? text.write(toFile: outputPath, atomically: true, encoding: .utf8)
                NSApp.terminate(nil)
            }
        }
    }

    @MainActor
    static func run(urlString: String, seconds: Double = 8) -> Int32 {
        guard let url = URL(string: urlString) else {
            Log.out("miniapp-probe: bad url")
            return 2
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)

        // 命令行里没有 AppState（SwiftUI 场景没建），直接用本机凭据构造客户端：
        // 与 App 内同一份 credentials.json、同一套指纹。
        let api: GatewayAPI? = CredentialsStore.load().map {
            GatewayAPI(base: $0.server, deviceId: $0.deviceId, secret: $0.secret)
        }
        if api == nil { Log.out("miniapp-probe: 没有凭据（先配对）") }

        // WKWebView 需要一个窗口才会正常调度脚本；用离屏窗口，不抢前台。
        // 窗口必须真的在屏幕上（可以有很小的尺寸）：WKWebView 在不可见窗口里不会真正布局，
        // 页面脚本也就不会执行（实测 hasBridge=false、三块内容 missing）。
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 900),
                              styleMask: [.borderless], backing: .buffered, defer: false)
        window.alphaValue = 0.01
        window.level = .init(rawValue: -1)
        let bridge = MiniAppWeb.Bridge(slug: "selftest", node: "node-1", api: api,
                                       loadURL: urlString)
        let web = MiniAppWeb.makeWebView(bridge: bridge)
        let spy = NavSpy(loadURL: urlString)
        web.navigationDelegate = spy
        window.contentView = web
        window.orderFrontRegardless()
        let nav = web.load(URLRequest(url: url))
        if nav == nil { Log.out("miniapp-probe: load() 返回 nil（请求被拒）") }

        // 等页面真正 load 完（document.readyState == complete），而不是固定 sleep：
        // 隧道偶尔要十几秒，固定等待会让探针在"还没开始跑"的时候就判定失败。
        let deadline = Date().addingTimeInterval(max(seconds, 20))
        var ready = false
        while Date() < deadline && !ready {
            RunLoop.main.run(until: Date().addingTimeInterval(0.2))
            var state: String?
            var flag = false
            web.evaluateJavaScript("document.readyState") { value, _ in
                state = value as? String
                flag = true
            }
            let spin = Date().addingTimeInterval(1.0)
            while !flag && Date() < spin { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
            ready = (state == "complete")
        }
        if !ready { Log.out("miniapp-probe: 页面未加载完成（readyState 未到 complete）") }

        let js = """
        (function(){
          var out = { hasBridge: !!window.hermeslink };
          ['ctx','req','sto'].forEach(function(id){
            var el = document.getElementById(id);
            var pre = el && el.querySelector('pre');
            out[id] = pre ? (pre.className + ': ' + pre.textContent) : 'missing';
          });
          return JSON.stringify(out);
        })()
        """
        var result: String?
        var done = false
        web.evaluateJavaScript(js) { value, error in
            result = (value as? String) ?? "eval error: \(error?.localizedDescription ?? "?")"
            done = true
        }
        let spin = Date().addingTimeInterval(5)
        while !done && Date() < spin {
            RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        }

        // 诊断：页面到底停在哪个 URL、有没有 DOM。加载失败与"脚本没执行"要分得开。
        var diag = ""
        var got = false
        web.evaluateJavaScript("location.href + ' | title=' + document.title + ' | bodyLen=' + (document.body ? document.body.innerText.length : -1)") { v, _ in
            diag = v as? String ?? "?"
            got = true
        }
        let wait = Date().addingTimeInterval(3)
        while !got && Date() < wait { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
        Log.out("diag: \(diag)")
        if let err = spy.lastError { Log.out("nav error: \(err)") }
        // 失败时打印**分类后的可见信息**（M-428）：与宿主浮层同一份 `MiniAppLoadFailureInfo`，
        // 判据据此断言「失败是证书/超时/DNS/HTTP 的哪一类，主机与地址是什么」。
        if let f = spy.failure {
            Log.out("nav failure: kind=\(f.kind.rawValue) host=\(f.host) url=\(f.url) detail=\(f.detail)")
        }

        Log.out("miniapp-probe \(urlString)")
        Log.out(result ?? "no result")

        let text = result ?? ""
        let green = text.contains("\"hasBridge\":true")
            && text.contains("ok: {\"slug\"")
            && text.contains("ok: HTTP 200")
            && !text.contains("bad:")
        return green ? 0 : 1
    }
}

/// 记录导航失败原因：about:blank 这类"什么都没加载"必须能和"加载了但脚本没跑"区分开。
/// 失败同时分类（`failure`），供探针打印自诊读数。
private final class NavSpy: NSObject, WKNavigationDelegate {
    var lastError: String?
    var failure: MiniAppLoadFailureInfo?
    private let loadURL: String

    init(loadURL: String = "") { self.loadURL = loadURL }

    private func effectiveURL(_ webView: WKWebView) -> String {
        !loadURL.isEmpty ? loadURL : (webView.url?.absoluteString ?? "")
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        lastError = error.localizedDescription
        failure = MiniAppLoadFailureInfo.from(error: error as NSError, url: effectiveURL(webView))
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        lastError = error.localizedDescription
        failure = MiniAppLoadFailureInfo.from(error: error as NSError, url: effectiveURL(webView))
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if navigationResponse.isForMainFrame,
           let http = navigationResponse.response as? HTTPURLResponse, http.statusCode >= 400 {
            let url = navigationResponse.response.url?.absoluteString ?? effectiveURL(webView)
            failure = .http(status: http.statusCode, url: url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}
