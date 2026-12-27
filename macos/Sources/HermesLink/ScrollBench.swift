import AppKit
import SwiftUI

/// 滚动时效的**可复跑基准**：`--bench-scroll <node/profile> [--synthetic N]`。
///
/// 为什么要它：owner 报「拖到顶、点浮动按钮卡得飞起、一次还到不了底」，而"卡"没有读数就只能靠感觉。
/// 这里把「从底跳到顶 / 从顶跳到底」的**一帧代价**量出来（布局 + 绘制就绪的时间），
/// 优化前后用同一个命令对比。
///
/// 口径：
///   * 每轮先把内容滚到底（或顶），再设 clip 原点，然后 `layoutSubtreeIfNeeded + displayIfNeeded`，
///     这段时间就是用户点一下要等的那一帧；
///   * 每项跑 `rounds` 次，报 min / median / max —— 用中位数判优劣，极值只作参考。
///   * `--synthetic N` 用合成行（不碰真实会话），用来验证"开销是否随行数线性增长"。
@MainActor
enum ScrollBench {

    private static func syntheticRows(_ n: Int) -> [Msg] {
        let now = Date()
        return (0..<n).map { i in
            let seq = Int64(1000 + i)
            let mine = i % 3 == 0
            let text = mine
                ? "第 \(i) 条：这是一条自己发的长消息，用来压测换行与气泡宽度计算，长度大概接近一屏的一半。"
                : "第 \(i) 条：智能体回复。**加粗**、`代码`、以及一段列表：\n1. 一\n2. 二\n3. 三\n末尾还有一行。"
            return Msg(seq: seq, msgId: "synthetic-\(i)", direction: mine ? "app" : "node",
                       text: text, kind: "message",
                       at: ISO8601DateFormatter().string(from: now.addingTimeInterval(TimeInterval(i))),
                       node: "bench", profile: "default", mediaUrl: nil)
        }
    }

    private static func measure(rounds: Int, setup: (NSScrollView, NSWindow) -> Void,
                                action: (NSScrollView, NSWindow) -> Void) -> [Double] {
        var out: [Double] = []
        for _ in 0..<rounds {
            guard let sv = Self.scrollView, let win = Self.window else { return out }
            setup(sv, win)
            let t0 = CACurrentMediaTime()
            action(sv, win)
            win.contentView?.layoutSubtreeIfNeeded()
            win.displayIfNeeded()
            out.append((CACurrentMediaTime() - t0) * 1000)
        }
        return out
    }

    private static var scrollView: NSScrollView?
    private static var window: NSWindow?

    static func runAndExit(key: String, synthetic: Int, rounds: Int, windowCap: Int = 0) -> Never {
        let (_, threads, _) = ThreadCache.load()
        let allRows: [Msg]
        if synthetic > 0 {
            allRows = syntheticRows(synthetic)
        } else {
            guard let r = threads[key], !r.isEmpty else {
                Log.out("缓存里没有 \(key)（先启动一次 App 打开它）。缓存: \(threads.keys.sorted().joined(separator: ", "))")
                exit(2)
            }
            allRows = r
        }
        // 渲染窗口与 ChatView 同一实现（`ChatListModel.renderWindow`）：`--window 400` 量的是
        // 「数据 1200 行、只渲染 400 行」这一真实形态。
        let rows = ChatListModel.renderWindow(allRows, cap: windowCap)
        Log.out("rows=\(allRows.count) render_rows=\(rows.count) window=\(windowCap > 0 ? String(windowCap) : "off") key=\(synthetic > 0 ? "synthetic" : key)")

        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)

        let parts = key.split(separator: "/", maxSplits: 1).map(String.init)
        let contact = Contact(node: parts.first ?? "bench",
                              profile: parts.count > 1 ? parts[1] : "default",
                              preview: "",
                              lastSeq: rows.last?.seq ?? 0, readSeq: 0, lastMessageAt: nil,
                              nodeState: .online)
        let state = AppState()
        let prepared = ChatListModel.prepare(rows: rows, unreadFrom: 0)
        let root = ChatList(scroll: ChatScroller(), selection: ChatSelection(), contact: contact,
                            prepared: prepared)
            .environmentObject(state)

        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 800),
                           styleMask: [.titled], backing: .buffered, defer: false)
        win.contentView = NSHostingView(rootView: root)
        win.setFrameOrigin(NSPoint(x: -5000, y: -5000))   // 放到屏外：不打扰正在用电脑的人
        win.orderFrontRegardless()

        // 等视图建起来（SwiftUI 需要一个 runloop 周期才落地）
        let deadline = Date().addingTimeInterval(3)
        while Date() < deadline {
            RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.02))
            if let sv = findScrollView(win.contentView ?? NSView()), sv.documentView != nil, (sv.documentView?.frame.height ?? 0) > 100 {
                scrollView = sv; window = win; break
            }
        }
        guard let sv = scrollView else {
            Log.out("bench: 拿不到 NSScrollView（视图没建起来）")
            exit(3)
        }

        let maxY = { max(0, (sv.documentView?.frame.height ?? 0) - sv.contentView.bounds.height) }
        let toBottom = { _ = sv; sv.contentView.scroll(to: NSPoint(x: 0, y: maxY())); sv.reflectScrolledClipView(sv.contentView) }
        let toTop = { sv.contentView.scroll(to: .zero); sv.reflectScrolledClipView(sv.contentView) }

        // 预热：首次布局包含建树成本，单独报一行，不计入中位数
        let warm = measure(rounds: 1, setup: { _, _ in toTop() }, action: { _, _ in toBottom() })
        let down = measure(rounds: rounds, setup: { _, _ in toTop() }, action: { _, _ in toBottom() })
        let up = measure(rounds: rounds, setup: { _, _ in toBottom() }, action: { _, _ in toTop() })

        func line(_ name: String, _ v: [Double]) {
            guard !v.isEmpty else { Log.out("\(name)=nil"); return }
            let s = v.sorted()
            let med = s[s.count / 2]
            Log.out(String(format: "%@: n=%d min=%.1fms median=%.1fms max=%.1fms", name, v.count, s.first!, med, s.last!))
        }
        line("warmup(建树后首帧)", warm)
        line("jump_top_to_bottom", down)
        line("jump_bottom_to_top", up)
        Log.out("rows=\(rows.count) doc_height=\(Int(sv.documentView?.frame.height ?? 0)) viewport=\(Int(sv.contentView.bounds.height))")
        exit(0)
    }

    private static func findScrollView(_ root: NSView) -> NSScrollView? {
        if let sv = root as? NSScrollView { return sv }
        for sub in root.subviews {
            if let hit = findScrollView(sub) { return hit }
        }
        return nil
    }
}
