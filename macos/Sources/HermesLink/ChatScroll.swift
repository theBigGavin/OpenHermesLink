import AppKit
import SwiftUI

/// 聊天列表的**滚动所有者**。
///
/// 2026-11 改成**逆序模型**（M-1c-1，与 Android 的 `reverseLayout = true` 同一个形状）：
///
/// 1. 列表数据最新在前（`ChatListModel.visualOrder`），视觉上最新一条贴在底部；
/// 2. `ScrollView` 整体做一次垂直翻转，行再各自翻回来 —— 于是**内容坐标 0 就是视觉底部**。
///    贴底不再需要「算目标、滚到最大偏移、再补一脚」，它退化成 `contentOffset == 0`；
/// 3. 新消息插到内容坐标 0（视觉底部），`contentOffset` 仍是 0，不需要任何 stick 循环。
///
/// 位置记忆仍是 **`seq + atTail`**（`ScrollMemory`，与 Android 同语义）。反序模型下拿「屏顶那一行」
/// 不再用 `.scrollPosition(id:)`：每行把自己的**内容坐标 frame**报上来（这个值在纯滚动时不变），
/// 保存时用 `内容偏移 + 视口高度` 换算出屏顶位置，再查那一行。纯滚动不产生可见锚点的每帧写入。
@MainActor
final class ChatScroller: ObservableObject {
    struct Session: Equatable {
        let key: String       // contact.id = "node/profile"
        let node: String
        let profile: String
    }

    /// 用户是否贴在底部（决定要不要跟随新消息、要不要显示「回到最新」）。
    @Published private(set) var pinned = true
    /// 正在恢复历史位置：期间禁止任何跟随/追底抢方向盘。
    @Published private(set) var restoring = false

    let handle = ScrollHandle()
    /// 补历史页（锚点比已加载窗口更早时用）。由视图注入，避免这里依赖 AppState。
    var loadOlder: (() async -> Bool)?

    private(set) var session: Session?
    var rowsProvider: () -> [Msg] = { [] }

    private var restored = false
    /// 每行的内容坐标 frame（key = `Msg.id`）。由 `ChatRowFramesKey` 喂进来。
    /// 纯滚动时这些值不变 —— 这正是「不用 scrollPosition」还能精确定位屏顶行的原因。
    private var rowFrames: [String: CGRect] = [:]
    /// 最近一次滚动/布局后屏顶那一行 + 它相对屏顶的偏移（内容坐标）。
    /// 新消息在视觉底部插入时用它把同一行保持在原来的视觉位置（Android 的 key+offset 锚点）。
    private var lastTopAnchor: (rowID: String, offsetFromTop: CGFloat)?
    private var pendingAnchor: ScrollMemory.Anchor?
    /// 为锚点补页的次数上限。**必须有界**：补页会触发 rowsChanged → open()，
    /// 没有上限就是死循环（2026-10-30 实测把 400 行灌到 1204 行、主线程打满）。
    private var pagesPulled = 0
    /// 诊断读数的去抖：`gap=` 只有变化超过 4pt 才写，避免滚动时刷屏。
    /// 这是门禁（tools/mac/scroll_suite.py、scroll_roundtrip.py）读「是否贴底」的唯一通道，
    /// 重构时删掉过一次，门禁立刻变红 —— 别把它当调试噪音。
    private var lastLoggedGap: CGFloat = .infinity
    private var saveTask: Task<Void, Never>?
    private var restoreTask: Task<Void, Never>?
    private var layoutTask: Task<Void, Never>?
    private var tailRetryTask: Task<Void, Never>?

    private static let msFmt: DateFormatter = {
        let f = DateFormatter(); f.dateFormat = "HH:mm:ss.SSS"; return f
    }()
    private func ms() -> String { Self.msFmt.string(from: Date()) }
    private func gapText(_ v: CGFloat?) -> String { v.map { String(format: "%.0f", $0) } ?? "nil" }

    init() {
        handle.onBoundsChange = { [weak self] in
            self?.boundsChanged()
        }
    }

    // MARK: - 视图事件

    /// 打开会话：按 ScrollMemory 的锚点落位；没有锚点就到底。
    func open(_ s: Session, rows: [Msg], proxy: ScrollViewProxy) {
        guard !restored, !rows.isEmpty else { return }
        bind(s, rows: rows)
        guard let anchor = ScrollMemory.load(node: s.node, profile: s.profile) else {
            restored = true
            pinned = true
            scrollToTailSoon()
            return
        }

        let hit = rows.first(where: { $0.seq == anchor.seq })
        let oldest = rows.map(\.seq).min() ?? 0
        if hit == nil, !anchor.atTail, anchor.seq > 0, anchor.seq < oldest, pagesPulled < 8 {
            // 锚点在已加载窗口之外：一次只补一页；补页期间 restored 保持 false ——
            // 否则每来一页都会重新进入这个分支，变成无界循环。
            pagesPulled += 1
            pendingAnchor = anchor
            restored = false
            Log.write("scroll restore key=\(s.key) seq=\(anchor.seq) 早于已加载窗口（最早 \(oldest)）→ 补页 \(pagesPulled)/8")
            Task { @MainActor in
                let more = await (self.loadOlder?() ?? false)
                guard !Task.isCancelled else { return }
                if more {
                    self.restored = false                  // 交还给下一次 rowsChanged
                } else {
                    self.pendingAnchor = nil
                    self.restored = true
                    self.pinned = true
                    self.scrollToTailSoon()
                }
            }
            return
        }

        restored = true
        if anchor.atTail {
            pinned = true
            scrollToTailSoon()
            Log.write("scroll restore key=\(s.key) seq=\(anchor.seq) atTail=true 命中=\(hit != nil) → 到底")
            return
        }
        guard let hit else {
            // 锚点是脏数据（或被删了）：回到底部，不要卡在空白处。
            pendingAnchor = nil
            pinned = true
            scrollToTailSoon()
            Log.write("scroll restore key=\(s.key) seq=\(anchor.seq) 补页 \(pagesPulled) 次仍未命中 → 到底")
            return
        }
        restore(hit, anchor: anchor, session: s, proxy: proxy)
    }

    /// 行数变化：缓存先到、历史随后合并。反序模型下「加载更早」追加在视觉顶部（内容坐标尾部），
    /// 现有行坐标不变；只有贴底时补一次 offset=0（通常已经是 0）。
    func rowsChanged(_ s: Session, rows: [Msg], proxy: ScrollViewProxy) {
        let before = restored
        bind(s, rows: rows)
        open(s, rows: rows, proxy: proxy)
        guard before else { return }      // open() 自己会处理首次落位
        guard pinned, !restoring else { return }
        scrollToTailSoon()
    }

    /// 新消息到达：自己发的必跟；别人的只在自己贴底时跟。反序模型里「跟」就是保持 offset=0。
    func lastRowChanged(_ s: Session, rows: [Msg], proxy: ScrollViewProxy) {
        bind(s, rows: rows)
        guard let last = rows.last, restored, !restoring else { return }
        if last.isMine {
            pinned = true
            scrollToTailSoon()
            Log.write("\(ms()) jump why=send seq=\(last.seq) gapBefore=\(gapText(handle.tailOffset()))")
            return
        }
        guard pinned else {
            preserveAnchorAfterLayout(reason: "new")
            return
        }
        scrollToTailSoon()
    }

    /// 智能体开工/收工：反序模型下不需要滚动；只在贴底时确保 offset 归零。
    func runningChanged(_ s: Session, active: Bool, rows: [Msg], proxy: ScrollViewProxy) {
        _ = s; _ = active; _ = rows; _ = proxy
        guard pinned, !restoring else { return }
        scrollToTailSoon()
    }

    /// 流式草稿增长：它在视觉底部（内容坐标 0 附近）长高。
    /// 贴底时 offset=0 自然跟随；读历史时保持屏顶锚点不动。
    func draftChanged(_ s: Session, rows: [Msg]) {
        bind(s, rows: rows)
        guard restored, !restoring else { return }
        if pinned {
            scrollToTailSoon()
        } else {
            preserveAnchorAfterLayout(reason: "draft")
        }
    }

    /// 行 frame 上报（内容坐标，纯滚动时不变）。
    func noteRowFrames(_ frames: [String: CGRect]) {
        rowFrames = frames
    }

    /// 定时刷新贴底状态（流式输出期间内容在长，不能等滚动事件）。
    func updatePinned() { refreshPinned() }

    /// 视图出现时绑定会话与数据源。
    func bind(_ s: Session, rows: [Msg]) {
        if session != s {
            pagesPulled = 0
            rowFrames = [:]
            lastTopAnchor = nil
        }
        session = s
        rowsProvider = { rows }
    }

    func saveNow(_ s: Session, rows: [Msg]) {
        guard restored, !restoring else { return }
        if pinned {
            let row = rows.last
            let seq = row?.seq ?? 0
            ScrollMemory.save(node: s.node, profile: s.profile, seq: seq, atTail: true)
            Log.write("scroll save key=\(s.key) seq=\(seq) atTail=true 行=\"\(row.map { preview($0) } ?? "nil")\"")
            return
        }
        let rowID = currentTopRowID() ?? lastTopAnchor?.rowID
        let row = rowID.flatMap { id in rows.first(where: { $0.id == id }) }
        let seq = row?.seq ?? 0
        ScrollMemory.save(node: s.node, profile: s.profile, seq: seq, atTail: false)
        Log.write("scroll save key=\(s.key) seq=\(seq) atTail=false 行=\"\(row.map { preview($0) } ?? "nil")\"")
    }

    /// 「回到最新」按钮。
    func jumpToTail(_ s: Session, proxy: ScrollViewProxy) {
        _ = s; _ = proxy
        pinned = true
        scrollToTailSoon()
    }

    /// 搜索结果跳转。`.center` 锚点在翻转前后是同一个意思；先用它把目标行实现出来，
    /// 再按内容坐标 frame 精确居中（LazyVStack 的估算高度可能把命中行落在屏幕外）。
    func jump(to seq: Int64, rows: [Msg], proxy: ScrollViewProxy) {
        guard let row = rows.first(where: { $0.seq == seq }) else { return }
        pinned = false
        proxy.scrollTo(row.id, anchor: .center)
        layoutTask?.cancel()
        layoutTask = Task { @MainActor in
            for _ in 0..<6 {
                try? await Task.sleep(nanoseconds: 50_000_000)
                if Task.isCancelled { return }
                guard let frame = self.rowFrames[row.id],
                      let h = self.handle.viewportHeight() else { continue }
                self.handle.setContentOffset(
                    ChatListModel.centerOffset(rowMidY: frame.midY, viewportHeight: h))
                self.captureTopAnchor()
                self.refreshPinned()
                return
            }
        }
    }

    func cancelAll() {
        saveTask?.cancel(); restoreTask?.cancel(); layoutTask?.cancel(); tailRetryTask?.cancel()
        restoring = false
    }

    // MARK: - 内部

    private static let pinnedTolerance: CGFloat = 8

    private func boundsChanged() {
        guard restored, !restoring else { return }
        refreshPinned()
        captureTopAnchor()
        scheduleSave()
    }

    private func refreshPinned() {
        guard let gap = handle.tailOffset() else { return }
        if abs(gap - lastLoggedGap) > 4 {
            lastLoggedGap = gap
            Log.write(String(format: "gap=%.1f", gap))
        }
        let next = gap < Self.pinnedTolerance
        if next != pinned { pinned = next }
    }

    /// 贴底 = 内容偏移归零。不是「滚到文档最大偏移」。
    private func scrollToTailSoon() {
        handle.scrollToTail()
        guard handle.viewportHeight() == nil else {
            refreshPinned()
            return
        }
        // ScrollProbe 还没拿到 NSScrollView（视图刚建起来）：少量重试，不做常驻循环。
        tailRetryTask?.cancel()
        tailRetryTask = Task { @MainActor in
            for _ in 0..<10 {
                try? await Task.sleep(nanoseconds: 40_000_000)
                if Task.isCancelled { return }
                guard self.handle.viewportHeight() != nil else { continue }
                self.handle.scrollToTail()
                self.refreshPinned()
                return
            }
        }
    }

    /// 屏顶那一行的 id。内容坐标里视觉顶边 = `contentOffset + viewportHeight`。
    private func currentTopRowID() -> String? {
        guard let top = handle.contentTopY() else { return nil }
        return ChatListModel.rowID(atContentY: top, frames: rowFrames)
    }

    private func captureTopAnchor() {
        guard !pinned, let top = handle.contentTopY(),
              let id = ChatListModel.rowID(atContentY: top, frames: rowFrames),
              let frame = rowFrames[id] else {
            lastTopAnchor = nil
            return
        }
        lastTopAnchor = (id, top - frame.maxY)
    }

    /// 新内容在视觉底部（内容坐标 0）长高后，把同一行保持在原来的视觉位置。
    /// 只调整一次；这不是 stick 循环，也不会在贴底时触发。
    private func preserveAnchorAfterLayout(reason: String) {
        guard !pinned, let anchor = lastTopAnchor else { return }
        layoutTask?.cancel()
        layoutTask = Task { @MainActor in
            for _ in 0..<6 {
                try? await Task.sleep(nanoseconds: 40_000_000)
                if Task.isCancelled { return }
                guard let frame = self.rowFrames[anchor.rowID],
                      let h = self.handle.viewportHeight() else { continue }
                let offset = ChatListModel.preservedOffset(
                    rowMaxY: frame.maxY,
                    offsetFromTop: anchor.offsetFromTop,
                    viewportHeight: h)
                self.handle.setContentOffset(offset)
                self.captureTopAnchor()
                self.refreshPinned()
                Log.write("scroll anchor key=\(self.session?.key ?? "-") why=\(reason) row=\(anchor.rowID) offset=\(String(format: "%.0f", offset))")
                return
            }
        }
    }

    private func restore(_ hit: Msg, anchor: ScrollMemory.Anchor, session s: Session, proxy: ScrollViewProxy) {
        pinned = false
        restoring = true
        lastTopAnchor = nil
        Log.write("\(ms()) jump why=restore seq=\(anchor.seq) gapBefore=\(gapText(handle.tailOffset()))")
        Log.write("scroll restore key=\(s.key) seq=\(anchor.seq) atTail=false 目标=\"\(preview(hit))\"")
        // `.center` 在翻转前后含义相同；先用它把目标行实现出来（LazyVStack 才会报 frame）。
        proxy.scrollTo(hit.id, anchor: .center)
        restoreTask?.cancel()
        restoreTask = Task { @MainActor in
            var frame: CGRect?
            for attempt in 0..<8 {
                try? await Task.sleep(nanoseconds: 70_000_000)
                if Task.isCancelled { return }
                if let f = self.rowFrames[hit.id] {
                    frame = f
                    break
                }
                if attempt == 3 { proxy.scrollTo(hit.id, anchor: .center) }
            }
            guard let first = frame, let h = self.handle.viewportHeight() else {
                // 目标行始终没被实现：回到底部（不要卡在空白处），读数如实写 999。
                self.restoring = false
                self.pinned = true
                self.scrollToTailSoon()
                Log.write("scroll restore key=\(s.key) 落位=\(hit.id) 最终偏移=999.0pt 校正=0")
                return
            }
            // 行 frame 是内容坐标：视觉顶边就是行的 maxY（翻转后行的“上边”在内容坐标里更大）。
            var offset = ChatListModel.restoreOffset(rowMaxY: first.maxY, viewportHeight: h)
            self.handle.setContentOffset(offset)
            try? await Task.sleep(nanoseconds: 90_000_000)
            if Task.isCancelled { return }
            let settled = self.rowFrames[hit.id] ?? first
            let h2 = self.handle.viewportHeight() ?? h
            offset = ChatListModel.restoreOffset(rowMaxY: settled.maxY, viewportHeight: h2)
            self.handle.setContentOffset(offset)
            let top = self.handle.contentTopY() ?? (offset + h2)
            let residual = top - settled.maxY
            Log.write("scroll restore key=\(s.key) 落位=\(hit.id) 最终偏移=\(String(format: "%.1f", residual))pt 校正=1")
            self.restoring = false
            self.captureTopAnchor()
            self.refreshPinned()
        }
    }

    private func scheduleSave() {
        guard let s = session else { return }
        saveTask?.cancel()
        saveTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 400_000_000)
            guard !Task.isCancelled else { return }
            self.saveNow(s, rows: self.rowsProvider())
        }
    }

    private func preview(_ m: Msg) -> String {
        // 60 字：syslog 里每条都以「💾 Internal run log」开头，太短就没有识别度。
        String(m.text.prefix(60)).replacingOccurrences(of: "\n", with: " ")
    }
}

// MARK: - 底层构件

/// 每行上报自己的**内容坐标** frame。
///
/// 为什么不是屏顶行探针：这个值在纯滚动时不变，所以滚动一帧不会往 SwiftUI 里写状态；
/// 保存位置时用 `ScrollHandle.contentTopY()`（实时 clip 几何）去查表即可。
struct ChatRowFramesKey: PreferenceKey {
    static let defaultValue: [String: CGRect] = [:]
    static func reduce(value: inout [String: CGRect], nextValue: () -> [String: CGRect]) {
        value.merge(nextValue(), uniquingKeysWith: { $1 })
    }
}

struct RowFrameProbe: View {
    let id: String
    var body: some View {
        GeometryReader { g in
            Color.clear.preference(key: ChatRowFramesKey.self,
                                   value: [id: g.frame(in: .named("chatContent"))])
        }
    }
}

/// SwiftUI 的 ScrollView 在 macOS 上仍落在 NSScrollView 里；拿到它才能读实时几何、按点移动。
///
/// **反序模型下的坐标约定**（改之前先读）：
///   * `contentOffset` 是 clip 的原点；列表整体翻转过，所以 **0 = 视觉底部（最新消息）**；
///   * `contentTopY()` = `contentOffset + viewportHeight` = 视觉顶边对应的内容坐标；
///   * 行的 frame 用内容坐标（`chatContent`），视觉上位于屏顶的那一行覆盖 `contentTopY()`。
@MainActor
final class ScrollHandle: NSObject, ObservableObject {
    private weak var scrollView: NSScrollView?
    private weak var observedClip: NSClipView?
    var onBoundsChange: (@MainActor () -> Void)?

    func attach(_ sv: NSScrollView?) {
        if let old = observedClip {
            NotificationCenter.default.removeObserver(
                self, name: NSView.boundsDidChangeNotification, object: old)
        }
        scrollView = sv
        observedClip = nil
        guard let clip = sv?.contentView else { return }
        clip.postsBoundsChangedNotifications = true
        observedClip = clip
        NotificationCenter.default.addObserver(
            self, selector: #selector(boundsDidChange(_:)),
            name: NSView.boundsDidChangeNotification, object: clip)
    }

    @objc private func boundsDidChange(_ note: Notification) {
        // NSScrollView 的 bounds 变化由 AppKit 在主线程投递；本类和回调都在主 actor 上，
        // 直接调用即可 —— 不再把非 Sendable 的 self 送进 @Sendable 的 assumeIsolated 闭包
        //（Swift 6 报的就是这一处 sending 'self' risks causing data races）。
        onBoundsChange?()
    }

    /// 视口高度。
    func viewportHeight() -> CGFloat? {
        guard let sv = scrollView, sv.documentView != nil else { return nil }
        return sv.contentView.bounds.height
    }

    /// 实时内容偏移。反序模型下 0 = 贴底；越大越往历史里走。
    func tailOffset() -> CGFloat? {
        guard let sv = scrollView, sv.documentView != nil else { return nil }
        return sv.contentView.bounds.origin.y
    }

    /// 视觉顶边对应的内容坐标。
    func contentTopY() -> CGFloat? {
        guard let sv = scrollView, sv.documentView != nil else { return nil }
        return sv.contentView.bounds.origin.y + sv.contentView.bounds.height
    }

    /// 精确到底：反序模型里就是内容偏移 0。
    func scrollToTail() {
        setContentOffset(0)
    }

    /// 兼容旧调用名（`--bench-scroll` 之外已不用于跟随）。
    func scrollToBottom() {
        scrollToTail()
    }

    func setContentOffset(_ y: CGFloat) {
        guard let sv = scrollView, let doc = sv.documentView else { return }
        let maxY = max(0, doc.frame.height - sv.contentView.bounds.height)
        var p = sv.contentView.bounds.origin
        p.y = max(0, min(y, maxY))
        sv.contentView.scroll(to: p)
        sv.reflectScrolledClipView(sv.contentView)
    }
}

/// 把 NSScrollView 交给 `ScrollHandle` 的 0 尺寸探针。
struct ScrollProbe: NSViewRepresentable {
    let handle: ScrollHandle

    final class ProbeView: NSView {
        weak var handle: ScrollHandle?
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            handle?.attach(enclosingScrollView)
        }
    }

    func makeNSView(context: Context) -> NSView {
        let v = ProbeView()
        v.handle = handle
        return v
    }
    func updateNSView(_ nsView: NSView, context: Context) {
        (nsView as? ProbeView)?.handle = handle
    }
}
