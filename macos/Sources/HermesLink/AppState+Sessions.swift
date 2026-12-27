import Foundation
import SwiftUI

/// 会话的打开 / 历史装载 / 追赶（从 `AppState.swift` 拆出，W-301）。
///
/// 与 Android 侧 `LinkHistory.kt` 同一职责：把「打开会话 / 翻更早 / 补齐差量」这条链路聚在一处。
/// 这些方法只依赖 `AppState` 的 internal 成员（contacts / threads / api / selected / scheduleSave…），
/// 拆到这里让主类回到体量棘轮上限内。
extension AppState {
    /// 用服务端最新一页合并本地缓存：并集按 seq 去重，旧的更早消息保留。
    private func refreshThread(_ c: Contact) async {
        guard let api else { return }
        guard let page = try? await api.messages(node: c.node, profile: c.profile, limit: 200) else { return }
        // 对账成功（哪怕是空会话）就是一次"成功读数"：HUD/快照的年龄以它为准。
        lastReadAtMs = ProfileSnapshot.currentMs()
        guard !page.isEmpty else { return }
        let before = threads[c.id] ?? []
        let mergedRows = MsgThreads.merge(local: before, page: page)
        guard mergedRows != before else { return }
        threads[c.id] = mergedRows
        scheduleSave()
        Log.write("thread refreshed: \(c.id) \(before.count) → \(mergedRows.count) 条")
    }

    /// 按 "node/profile" 打开会话（通知点按用）。
    func openByKey(_ key: String) async {
        guard !key.isEmpty, let c = contacts.first(where: { $0.id == key }) else { return }
        await open(c)
    }

    // MARK: - 会话当前模型（issue #21 / M-423）

    /// 问节点这个会话当前用什么模型（`runtime.get` → `op=runtime`）。
    ///
    /// fire-and-forget：答案异步以 `runtime` 帧回来，落进 `runtimeModels`。链路没上线时传输口
    /// 是 no-op，但台账仍记一笔（"进入会话时确实发起了请求"）；开着的会话会在订阅变化 / 上线时
    /// 重问，所以丢一次没关系（与 Android `Link.kt:1123-1136` 同语义）。
    func requestRuntime(node: String, profile: String) {
        guard let json = RuntimeGet.json(node: node, profile: profile) else { return }
        noteRuntimePull(RuntimeFrame.key(node: node, profile: profile))
        Log.info("runtime", "get node=\(node) profile=\(profile)")
        frameTransport?.sendRuntimeGet(json)
    }

    /// 当前选中的会话重问一次 runtime（链路上线 / 订阅集合变化时调，让徽标自愈）。
    func repullRuntimeForSelected() {
        guard let c = selectedContact else { return }
        requestRuntime(node: c.node, profile: c.profile)
    }

    /// 往上翻一页（更早的历史）。返回是否还有更多。
    @discardableResult
    func loadOlder() async -> Bool {
        guard let api, let c = selectedContact,
              let rows = threads[c.id], let oldest = rows.map(\.seq).min(), oldest > 0 else { return false }
        let size = 200
        guard let page = try? await api.messages(node: c.node, profile: c.profile,
                                                 limit: size, before: oldest), !page.isEmpty else { return false }
        // 一页 200 条不要一条一条 append：每次 append 都排序 + 触发一次状态变更，
        // 200 次重绘叠在 700 行的列表上，就是 2026-10-30 那次转圈的另一半原因。
        appendBatch(c.id, page)
        Log.write("older page: \(c.id) \(page.count) 条，最早 \(page.first?.seq ?? 0)")
        return page.count == size
    }

    func open(_ contact: Contact) async {
        selected = contact.id
        lastSelected = contact.id
        tab = .chats
        // 进入会话就问节点"这个会话当前用什么模型"（issue #21）：答案异步回来更新徽标。
        // 放在**网络之前**——不依赖任何 REST 往返，冷启动也能立刻发起。
        requestRuntime(node: contact.node, profile: contact.profile)
        // 打开会话**不 await 网络**：本地有的先渲染（本地库每会话最多 400 条），
        // 对账一律在后台 —— 从 L1 上屏到 L2 回来之间，用户已经能读、能滚、能打字。
        // 旧实现在没有缓存时 await 一次 REST，慢链路下就是"点开会话先白等"。
        if threads[contact.id] == nil { threads[contact.id] = [] }
        let openedAt = Date()
        let cachedRows = threads[contact.id]?.count ?? 0
        let api = self.api
        Task {
            await refreshThread(contact)
            let rows = threads[contact.id]?.count ?? 0
            // 首屏读数（与 Android chatLoad 同字段）：有本地缓存则首帧就是它（≈0ms），
            // 没有则量到对账返回第一帧。上报走后台队列，绝不阻塞这条渲染路径。
            let firstPaintMs = cachedRows > 0 ? 0 : Int64(Date().timeIntervalSince(openedAt) * 1000)
            DiagnosticsReporter.shared.chatLoad(api: api, node: contact.node, profile: contact.profile,
                                                appVersion: Updater.currentVersion,
                                                appBuild: Updater.currentBuild,
                                                firstPaintMs: firstPaintMs, rows: max(rows, cachedRows),
                                                cachedRows: cachedRows)
        }
        Log.write("open \(contact.id) rows=\(threads[contact.id]?.count ?? 0)")
        Log.write(diagnostics())
        if let last = threads[contact.id]?.last(where: { !$0.isMine }) {
            noteRead(contact.id, last.seq)
            await reportRead(node: contact.node, profile: contact.profile, seq: last.seq)
            if let idx = contacts.firstIndex(where: { $0.id == contact.id }) {
                contacts[idx].readSeq = last.seq
            }
        }
    }

    func reloadSelected() async {
        guard let c = selectedContact, let api else { return }
        if let rows = try? await api.messages(node: c.node, profile: c.profile) {
            threads[c.id] = Msg.ordered(rows)
        }
    }

    /// 前向补齐：只补"本地最新之后的"。
    ///
    /// 曾经按 seq 连续性找"洞"并逐洞回拉 —— 那是错的：`messages.seq` 是**全局**序列，
    /// 同一会话的 seq 本来就不连续（中间那些号属于别的会话）。结果是每 30 秒追一批
    /// 根本不属于该会话的号，服务端当然返回空。已删除那套逻辑。
    func fillGaps() async {
        guard let api else { return }
        for c in contacts {
            let have = threads[c.id]?.map(\.seq).max() ?? 0
            guard have > 0, c.lastSeq > have else { continue }
            if let rows = try? await api.messages(node: c.node, profile: c.profile, sinceSeq: have, limit: 200) {
                for m in rows { append(c.id, m) }
                if !rows.isEmpty {
                    Log.write("catch-up: \(c.id) \(have)…\(rows.last?.seq ?? have) (\(rows.count) 条)")
                }
            }
        }
    }
}
