import SwiftUI
import WebKit

/// 整页形态的宿主：`mode == .full` 时盖满内容区。
///
/// 与浮窗（`MiniAppFloat`）共用同一份会话表、同一个 `activeKey` 和同一个 `WKWebView` 实例 ——
/// 形态切换（整页 ↔ 浮窗 ↔ 小球）只换容器、不重建页面（远程桌面那种长连接会话靠这条不断）。
/// 顶栏：标题 = 小程序名，动作 = 收起为浮窗 / 关闭。页面通过桥请求全屏时顶栏收起、内容铺满。
///
/// 拆出这个文件的原因：`MiniAppFloat.swift` 已经是"模型 + 宿主 + 浮窗"三块，再塞整页容器
/// 会让单文件继续膨胀；整页与浮窗是两套排版，分开后各自可读，也便于 `--miniapp-sessions-probe`
/// 对着同一份 `renderPlan()` 取读数。
struct MiniAppFullPage: View {
    @ObservedObject var host: MiniAppSessionHost
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let plan = host.model.renderPlan()
        if plan.page, let session = host.model.active {
            VStack(spacing: 0) {
                if plan.bar { bar(session) }
                page(session)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Ux.surface(scheme))
        }
    }

    /// 顶栏：标题 + 收起为浮窗 / 关闭。页面请求全屏（`plan.bar == false`）时整条不画。
    private func bar(_ session: MiniAppSessionModel.Session) -> some View {
        HStack(spacing: Ux.spaceXs) {
            Text(session.title)
                .font(.system(size: Ux.titleSp, weight: .semibold))
                .lineLimit(1)
            Spacer()
            Button { host.shrinkToFloat(session.key) } label: {
                Image(systemName: "chevron.down")
            }
            .buttonStyle(.plain)
            .help("收起为浮窗")
            Button { host.close(session.key) } label: {
                Image(systemName: "xmark")
            }
            .buttonStyle(.plain)
            .help("关闭")
        }
        .padding(.horizontal, Ux.spaceSm)
        .padding(.vertical, Ux.spaceXs)
        .background(Ux.surfaceContainer(scheme))
        .overlay(alignment: .bottom) {
            Rectangle().fill(Ux.outlineVariant(scheme)).frame(height: Ux.hairline)
        }
    }

    /// 内容：这个会话自己的 `WKWebView`（同一实例，切形态不重建）。
    private func page(_ session: MiniAppSessionModel.Session) -> some View {
        Group {
            if let web = host.webView(for: session.key) {
                MiniAppWebHost(web: web)
                    .overlay { failureOverlay(session) }
            } else {
                Ux.surface(scheme)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    /// 加载失败盖在整页上的可见面（与浮窗同一份 `MiniAppLoadFailure`，M-428/M-431 同口径）。
    @ViewBuilder
    private func failureOverlay(_ session: MiniAppSessionModel.Session) -> some View {
        if case .failed(let info) = host.loadState(for: session.key) {
            MiniAppLoadFailure(info: info,
                               isDirectLeg: host.app(for: session.key)?.isDirectLeg ?? true) {
                host.reload(session.key)
            }
        }
    }
}

/// 把页面 `window.hermeslink.ui({ fullscreen })` 请求接到**会话状态**上。
///
/// 为什么单独一条：`MiniAppWeb.Bridge` 在租约边界外，它的 `ui` 处理不改；但全屏状态必须落在
/// 会话上（缩浮窗再还原会把整页容器重挂一遍，写进视图本地 `@State` 会被旧闭包写丢，页面又
/// 不会重发——owner 报的"浮窗还原后一直带着顶栏"就是这个）。做法是在 document-start 再注入
/// 一小段脚本，只在 `method == "ui"` 时旁路一条消息给这里的 handler：原桥照常收到并回包，
/// 我们额外记一份会话状态。
enum MiniAppUiBridge {
    static let handlerName = "hermeslinkui"

    /// document-start 脚本：包住 `HermesLinkNative.invokeAsync`，`ui` 请求旁路到 `handlerName`。
    /// 不 `return` 提前退出——原调用照发，桥的 `ui` / 回包语义不变。
    static let script = #"""
    (function () {
      var native = window.HermesLinkNative;
      if (!native || typeof native.invokeAsync !== "function") { return; }
      var original = native.invokeAsync;
      native.invokeAsync = function (id, method, argsJson) {
        if (method === "ui") {
          try {
            var args = JSON.parse(argsJson || "[]");
            var opts = (args && args.length) ? (args[0] || {}) : {};
            window.webkit.messageHandlers.hermeslinkui.postMessage({ fullscreen: !!opts.fullscreen });
          } catch (e) {}
        }
        return original.apply(this, arguments);
      };
    })();
    """#

    /// 挂到已建好的 `WKWebView` 上。handler 由 `WKUserContentController` 持有，随 webview 释放。
    ///
    /// Swift 6 隔离：回调闭包必须是 `@MainActor @Sendable` —— 它由宿主在主 actor 上创建、却存进
    /// 非隔离的 `WKScriptMessageHandler` 实例，普通闭包会被判成 `sending` 跨域（诊断
    /// `#RegionIsolation::SendingRisksDataRace`）。这里不靠任何逃逸检查的开关压错误，
    /// 而是把闭包声明成可安全跨域的 `@Sendable`，并在 `Handler` 里把值派回主 actor 再调用。
    @discardableResult
    static func attach(to web: WKWebView,
                       onFullscreen: @escaping @MainActor @Sendable (Bool) -> Void) -> WKScriptMessageHandler {
        let handler = Handler(onFullscreen: onFullscreen)
        let controller = web.configuration.userContentController
        controller.add(handler, name: handlerName)
        controller.addUserScript(WKUserScript(source: script,
                                              injectionTime: .atDocumentStart,
                                              forMainFrameOnly: true))
        return handler
    }

    private final class Handler: NSObject, WKScriptMessageHandler {
        private let onFullscreen: @MainActor @Sendable (Bool) -> Void

        init(onFullscreen: @escaping @MainActor @Sendable (Bool) -> Void) {
            self.onFullscreen = onFullscreen
        }

        func userContentController(_ controller: WKUserContentController,
                                   didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any],
                  let fullscreen = body["fullscreen"] as? Bool else { return }
            // WKScriptMessageHandler 的这条回调固定投递在主线程；把 `Bool`（Sendable）派回主 actor 再调用，
            // 不改 `ui` 的时序语义（仍在本次回调内同步落状态）。
            MainActor.assumeIsolated {
                onFullscreen(fullscreen)
            }
        }
    }
}
