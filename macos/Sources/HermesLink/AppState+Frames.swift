import Foundation
import SwiftUI
import AppKit

/// 帧入口与每种 op 的状态迁移。
///
/// 搬家说明（HO-8）：`handle` 原来藏在 1294 行的类尾，和它要改的状态隔着一整屏；
/// 现在帧是独立文件，加一种 op 只动这里。
extension AppState {
    // MARK: - 帧

    func handle(_ f: [String: Any]) {
        let op = (f["op"] as? String) ?? ""
        let profile = (f["profile"] as? String) ?? ""
        let node = (f["node"] as? String) ?? ""
        // 每一帧都记一行：出问题时第一个要回答的就是"帧到底有没有到"。
        // 只记 op/会话/seq，正文不进日志。
        if op != "typing" {
            Log.info("frame", "op=\(op) key=\(node)/\(profile) seq=\(f["seq"].map { "\($0)" } ?? "-") dir=\(f["direction"] as? String ?? "-")")
        }
        // 会话键在 12 个分支里重复过一遍；这里只算一次。
        let key = node.isEmpty ? profile : "\(node)/\(profile)"
        switch op {
        case "message", "approval", "card": onMessage(f, key: key, node: node, profile: profile)
        case "stream":            onStream(f, key: key)
        case "read":              onRead(f, key: key)
        case "receipt":           onReceipt(f, key: key)
        case "message.deleted":   onMessageDeleted(f, key: key)
        case "typing":            onTyping(f, key: key)
        case "runtime":           onRuntime(f)
        case "handoff.alert", "handoff.running", "handoff.progress", "handoff.resolved":
            onHandoff(f, op: op, node: node, profile: profile)
        case "handoff.config":    onHandoffConfig(f)
        case "approval.resolved": onApprovalResolved(f, key: key)
        case "replay":            onReplay(f, key: key, node: node, profile: profile)
        case "manifest":          Task { await refreshMiniApps() }
        case "presence":          Task { await refreshContacts() }
        case "server.restarting": onServerRestarting(f)
        default: break
        }
    }

    // MARK: 帧 → 状态（每种 op 一个小函数：原来 110 行一个 switch，改一处要读整块）

    private func onMessage(_ f: [String: Any], key: String, node: String, profile: String) {
        guard !profile.isEmpty else { return }
        // 关键路径只有 append：帧到就入库，不等任何别的事。
        // 实测过帧到了却 54 秒才入库（主线程被通知/上报/排序占住），那段时间游标已经推过去，
        // 漏掉的帧就再也不会被 replay 带回来了。
        let msg = msgOf(f, profile: profile, node: node)
        append(key, msg)
        streamDraft[key] = nil
        enqueueSideEffects(key: key, node: node, profile: profile, msg: msg)
    }

    private func onStream(_ f: [String: Any], key: String) {
        guard !key.isEmpty, !key.hasSuffix("/") else { return }
        let text = (f["text"] as? String) ?? ""
        let final = (f["final"] as? Bool) ?? false
        streamDraft[key] = (final || text.isEmpty) ? nil : text
    }

    /// 任何一台设备上报已读，网关都会广播；本地角标必须立刻跟着清。
    private func onRead(_ f: [String: Any], key: String) {
        let seq = Int64((f["seq"] as? NSNumber)?.int64Value ?? 0)
        guard seq > 0, let idx = contacts.firstIndex(where: { $0.id == key }),
              seq > contacts[idx].readSeq else { return }
        contacts[idx].readSeq = min(seq, contacts[idx].lastSeq)
        updateDockBadge()
    }

    /// 送达回执：只影响"我发的消息"的勾标，不落库。
    private func onReceipt(_ f: [String: Any], key: String) {
        let seq = Int64((f["seq"] as? NSNumber)?.int64Value ?? 0)
        guard seq > 0 else { return }
        delivered[key] = max(delivered[key] ?? 0, seq)
    }

    /// 删除有两种下发的语义：`msgId` 标记软删除（渲染占位）、`seq` 命中则整行移除。
    private func onMessageDeleted(_ f: [String: Any], key: String) {
        let mid = (f["msg_id"] as? String) ?? ""
        let seq = Int64((f["seq"] as? NSNumber)?.int64Value ?? 0)
        if !mid.isEmpty, var rows = threads[key],
           let i = rows.firstIndex(where: { $0.msgId == mid }) {
            rows[i].deleted = true
            rows[i].text = ""
            threads[key] = rows
            scheduleSave()
        }
        let before = threads[key]?.count ?? 0
        threads[key]?.removeAll { ($0.seq == seq && seq > 0) || (!mid.isEmpty && $0.msgId == mid) }
        if let n = threads[key]?.count, n != before {
            scheduleSave()
            Log.write("message deleted: \(key) seq=\(seq) 剩 \(n) 条")
        }
    }

    private func onTyping(_ f: [String: Any], key: String) {
        guard !key.isEmpty else { return }
        typing[key] = (f["active"] as? Bool) ?? true
    }

    /// 节点上报某会话当前用什么模型（`op=runtime`，issue #21 / M-423）。
    ///
    /// 不是消息：无 seq、不落库 —— 与 `typing` 同类的每会话提示，键是 (node, profile)。
    /// 缺任一字段（node/profile/model）就是一条无效回答，**不写**状态：宁可显示「未知」，
    /// 也不许把不完整的帧当成当前模型（更不许拿节点配置的默认模型顶替）。
    private func onRuntime(_ f: [String: Any]) {
        guard let parsed = RuntimeFrame.parse(f) else {
            Log.info("runtime", "frame insufficient node=\(f["node"] as? String ?? "-") "
                + "profile=\(f["profile"] as? String ?? "-") model=\(f["model"] as? String ?? "-")")
            return
        }
        runtimeModels[parsed.key] = parsed.model
        // 可读读数：徽标显示不对时，"帧到底到没到"要一条日志能回答（不是靠猜）。
        Log.info("runtime", "key=\(parsed.key) model=\(parsed.model.model) "
            + "provider=\(parsed.model.provider)")
    }

    /// 交接状态是会话级的；镜像规则在 Handoff.swift（与 Android 一致）。
    private func onHandoff(_ f: [String: Any], op: String, node: String, profile: String) {
        guard handoff.apply(frame: f) else { return }
        let k = "\(node)/\(profile)"
        Log.info("handoff", "\(op) key=\(k) state=\(handoff.state(k) ?? "-") step=\(handoff.step(k)?.rawValue ?? "-")")
    }

    /// 任一设备改了开关/模型，网关广播：不做这一步就会「在手机上开了、Mac 上还是关的」。
    private func onHandoffConfig(_ f: [String: Any]) {
        handoffEnabled = (f["enabled"] as? Bool) ?? handoffEnabled
        if let m = f["models"] as? [String: Any] {
            handoffModels = m.compactMapValues { ($0 as? String).flatMap { $0.isEmpty ? nil : $0 } }
        }
        Log.info("handoff", "config enabled=\(handoffEnabled) nodes=\(handoffModels.count)")
    }

    private func onApprovalResolved(_ f: [String: Any], key: String) {
        let seq = Int64((f["seq"] as? NSNumber)?.int64Value ?? 0)
        guard var rows = threads[key], let i = rows.firstIndex(where: { $0.seq == seq }) else { return }
        rows[i].resolvedChoice = (f["choice"] as? String) ?? ""
        threads[key] = rows
    }

    /// 重连后网关补发的历史帧。**不要**因为"这个会话还没被打开过"就丢掉整批：
    /// 那等于缓存永远是空的，每次启动都得等网络（隧道上取一次历史实测 13 秒）。
    private func onReplay(_ f: [String: Any], key: String, node: String, profile: String) {
        let rows = (f["messages"] as? [[String: Any]]) ?? []
        Log.write("replay key=\(key) rows=\(rows.count)")
        guard !profile.isEmpty, !rows.isEmpty else { return }
        for r in rows { append(key, msgOf(r, profile: profile, node: node)) }
    }

    private func onServerRestarting(_ f: [String: Any]) {
        banner = "网关正在重启，稍后会自动重连。"
        Log.write("server.restarting: \(f["reason"] as? String ?? "")")
    }

    /// 帧 → 附件列表。attachments 为空时退回单条 `media`（老节点只发这个）。
    private static func attachmentsOf(_ f: [String: Any]) -> [Attachment] {
        var list = GatewayAPI.parseAttachments(f["attachments"])
        if list.isEmpty, let media = f["media"] as? String, !media.isEmpty {
            // `/m/<media_id>?exp=…&sig=…` → media_id（裸 id；统一走 bareMediaId，M-422）
            let id = GatewayAPI.bareMediaId(media)
            if !id.isEmpty {
                let isImage = media.lowercased().contains(".png") || media.lowercased().contains(".jpg")
                list = [Attachment(mediaId: id, name: isImage ? "image" : "附件")]
            }
        }
        return list
    }

    private func msgOf(_ f: [String: Any], profile: String, node: String) -> Msg {
        // 帧 → 契约类型 → 领域模型。逐键读取的老路径留作兜底：网关万一发出契约外的形状，
        // 消息也不能整条丢（这是聊天主路径，丢一条就是"消息不全"）。解码失败时记一行日志，
        // 这样"契约外的形状"会变成可观测事实，而不是静默行为差异。
        if let w = try? WireJSON.decode(Proto.MessageFrame.self, from: f) {
            return Msg(seq: w.seq,
                       msgId: w.msg_id ?? "",
                       direction: w.direction,
                       text: w.text,
                       kind: w.kind ?? "message",
                       at: w.at,
                       node: node.isEmpty ? (w.node ?? "") : node,
                       profile: profile.isEmpty ? w.profile : profile,
                       mediaUrl: (f["media"] as? String),
                       replyTo: (w.reply_to?.isEmpty == false) ? w.reply_to : nil,
                       attachments: Self.attachmentsOf(f),
                       resolvedChoice: nil,
                       metaJson: GatewayAPI.jsonString(f["meta"]),
                       atDate: WireDate.parse(w.at))
        }
        Log.write("msgOf: 帧不符合契约，回退逐键读取 op=\(f["op"] as? String ?? "-")")
        return Msg(seq: Int64((f["seq"] as? NSNumber)?.int64Value ?? 0),
            msgId: (f["msg_id"] as? String) ?? "",
            direction: (f["direction"] as? String) ?? "",
            text: (f["text"] as? String) ?? "",
            kind: (f["kind"] as? String) ?? "message",
            at: (f["at"] as? String) ?? (f["created_at"] as? String),
            node: node,
            profile: profile,
            mediaUrl: f["media"] as? String,
            replyTo: (f["reply_to"] as? String).flatMap { $0.isEmpty ? nil : $0 },
            // 以前这里从来不解析附件：于是"只有文字、图片没有"——帧里的 attachments
            // 被整个忽略了。单条 media（旧字段）也在这里折成附件，界面上只有一条渲染路径。
            attachments: Self.attachmentsOf(f),
            resolvedChoice: nil,
            metaJson: GatewayAPI.jsonString(f["meta"]))
    }

    /// 同一条"东西"两次入库的判据：base msg_id 相同 + 文本相同 + 方向相同。
    ///
    /// 网关对撞车的 node 消息会加 `:nxx` 后缀（redirect 通知复用被打断那条的 id 时就要这样），
    /// 而节点重连重发同一条时也会出现"同 base、同文本、不同 seq"的第二行。后者在库里就是
    /// 两条一样的气泡；Android 那边一直没看到，mac 这边看得到。显示层按这个判据折叠，
    /// 两端看到的东西才一致（源头已在插件/网关堵住，这条是给历史数据兜底）。
    func append(_ key: String, _ msg: Msg) {
        var rows = threads[key] ?? []
        // 去重只按 seq：seq 是全局唯一号，天然可靠。
        //
        // 原来先按 msgId 去重，结果网关把**同一条 agent 消息的多次下发**都带着同一个
        // msgId（实测 a7330adc-1bb… 连着四条），后到的全被判成重复丢掉 ——
        // 表现就是"消息不全"。msgId 只在没有 seq（本地乐观行）时才用。
        if msg.seq > 0 {
            if rows.contains(where: { $0.seq == msg.seq }) {
                Log.write("append SKIP dup seq key=\(key) seq=\(msg.seq)")
                return
            }
        } else if !msg.msgId.isEmpty, rows.contains(where: { $0.msgId == msg.msgId }) {
            return
        }
        // 本地乐观行被服务端回显取代：同一 msgId 的那条还是 seq <= 0 的占位，就用回显替换它。
        // 之前只按 "local-" 前缀找，而乐观行的 msgId 是客户端生成的 UUID，永远匹配不上 ——
        // 于是会看到同一句话先以时钟气泡出现、再以正式气泡出现两次。
        if msg.seq > 0, let i = rows.firstIndex(where: { $0.seq <= 0 && !$0.msgId.isEmpty && $0.msgId == msg.msgId }) {
            rows[i] = msg
        } else {
            rows.append(msg)
        }
        threads[key] = Msg.ordered(rows)
        // 诊断：只记"存进去了"，不记正文。
        Log.write("append key=\(key) seq=\(msg.seq) dir=\(msg.direction) rows=\(threads[key]?.count ?? 0)")
        scheduleSave()
    }

    /// 批量并入：去重（按 seq）、合并、**只排一次序、只通知一次**。
    /// 单条 append 仍然给实时帧用（它本来就一条）。
    func appendBatch(_ key: String, _ incoming: [Msg]) {
        let (rows, added) = MsgThreads.appending(threads[key] ?? [], incoming)
        guard added > 0 else {
            Log.write("appendBatch SKIP all dup key=\(key) n=\(incoming.count)")
            return
        }
        threads[key] = rows
        Log.write("appendBatch key=\(key) +\(added)/\(incoming.count) rows=\(rows.count)")
        scheduleSave()
    }

    func sessionKey(of msg: Msg) -> String {
        // 权威来源是 `meta.session_key`（网关 approval/card 两个分支都写它）；文本里那份
        // 只是兜底：老节点把 key 拼进了描述。以前只读文本 → 真实审批卡一律取不到 key，
        // 界面上报"卡片缺少 session_key"，通知里的批准也同样落不到端点。
        if let key = msg.meta?["session_key"] as? String, !key.isEmpty { return key }
        if let range = msg.text.range(of: "session_key\":\"") {
            let rest = msg.text[range.upperBound...]
            if let end = rest.firstIndex(of: "\"") { return String(rest[..<end]) }
        }
        return ""
    }
}
