import Foundation
import SwiftUI
import AppKit

/// 发送链路：附件上传 → 本地乐观行 → 出站帧 → 回执/重试/撤回/编辑 → 卡片回答。
///
/// 从 `AppState.swift` 搬出来（HO-8 结构拆分，只搬不改）：这一块占原文件三分之一，
/// 而它和"收帧/合并"是两个方向的数据流，混在一个文件里改一处要读十个上下文。
extension AppState {
    // MARK: - 发送

    /// 选文件 → 上传（走可续传会话）→ 挂到下一条消息上。
    /// 上传先行：发送只带 media_id，重试时不会重复上传。
    func attach() async {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        guard panel.runModal() == .OK else { return }
        for url in panel.urls {
            await uploadAttachment(url: url, name: url.lastPathComponent,
                                   mime: mimeType(for: url) ?? "application/octet-stream")
        }
    }

    /// 上传一个附件（可续传）。失败时把附件留在 `failedUploads` 里等重试 —— 不再像旧实现那样
    /// 只弹一句 banner 就把它丢掉（M-776：owner 报"附件上传一阵就没了"，附件从会话里消失）。
    func uploadAttachment(url: URL, name: String, mime: String) async {
        guard let api else { return }
        uploading = true
        defer { uploading = false }
        do {
            let sha = try GatewayAPI.fileSHA256Hex(url)
            let id = try await api.uploadResumable(fileURL: url, filename: name, mimeType: mime, sha256: sha)
            pending.append(Attachment(mediaId: id, name: name))
            failedUploads.removeAll { $0.url == url }
        } catch {
            // 旧网关没有可续传会话端点（404）：退回一次性整包上传，别让附件彻底发不出去。
            if let gw = error as? GatewayError, gw.status == 404,
               let data = try? Data(contentsOf: url),
               let id = try? await api.upload(data: data, filename: name, mimeType: mime) {
                pending.append(Attachment(mediaId: id, name: name))
                failedUploads.removeAll { $0.url == url }
                return
            }
            if !failedUploads.contains(where: { $0.url == url }) {
                failedUploads.append(FailedUpload(url: url, name: name, mime: mime))
            }
            // 中途失败必须有原因（与 Android 同表）：记名字/mime/字节数 + 归一后的错误，正文不进日志。
            let bytes = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.size] as? Int ?? -1
            Log.error("upload", "attachment upload failed name=\(name) mime=\(mime) bytes=\(bytes) reason=\(error.localizedDescription)")
            banner = "上传中断（\(name)）已保留，可重试（从断点续传）"
        }
    }

    /// 重试所有中断的附件上传：从网关已收的断点续，不是从头重传。
    func retryUploads() async {
        for item in failedUploads {
            await uploadAttachment(url: item.url, name: item.name, mime: item.mime)
        }
    }

    private func mimeType(for url: URL) -> String? {
        let ext = url.pathExtension.lowercased()
        switch ext {
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "gif": return "image/gif"
        case "pdf": return "application/pdf"
        case "md", "txt": return "text/plain"
        case "json": return "application/json"
        case "zip": return "application/zip"
        case "mp4": return "video/mp4"
        case "mov": return "video/quicktime"
        default: return nil
        }
    }

    /// 找到某条消息引用的原消息（找不到返回 nil，UI 显示占位而不是把它藏掉）。
    ///
    /// 走**每会话一份的 `msgId` 索引**，不再每次全表扫一遍：`ChatList` 会对渲染窗口里每一行
    /// 调一次这里，`rows.first {}`（O(n)）逐行乘起来就是 O(n²)（`--perf` 的「引用查找」量到的
    /// 就是它）。索引在 `threads` 任意一次写入后整体失效（见 `AppState.threads` 的 didSet），
    /// 因此不会读到被编辑/删除前的旧值。
    func quote(for msg: Msg) -> Msg? {
        guard let id = msg.replyTo, !id.isEmpty else { return nil }
        let key = msg.node.isEmpty ? msg.profile : "\(msg.node)/\(msg.profile)"
        return replyIndex(for: key)[id]
    }

    /// 懒建并缓存某会话的 `msgId → Msg` 索引；缓存失效由 `threads` 的 didSet 负责。
    private func replyIndex(for key: String) -> [String: Msg] {
        if let hit = replyIndexCache[key] { return hit }
        let built = ChatListModel.replyIndex(threads[key] ?? [])
        replyIndexCache[key] = built
        return built
    }

    /// 粘贴板里的图片 → 上传 → 挂到下一条消息。
    ///
    /// macOS 上截图后 Cmd+V 是最自然的一步；只支持"选择文件"等于强迫用户先存盘。
    func pasteImage() async {
        let pb = NSPasteboard.general
        // 先找文件/位图；文本粘贴交给 TextEditor 自己处理，这里只在有图时介入。
        // 有文件 URL 就直接上传它（可续传按块读盘）；只有位图时先落一个临时文件，走同一条路。
        var sourceURL: URL?
        var name = "截图-\(Int(Date().timeIntervalSince1970)).png"
        if let urls = pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
           let url = urls.first, ["png", "jpg", "jpeg", "gif", "heic"].contains(url.pathExtension.lowercased()) {
            sourceURL = url
            name = url.lastPathComponent
        } else if let img = NSImage(pasteboard: pb), let tiff = img.tiffRepresentation,
                  let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) {
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent(name)
            try? png.write(to: tmp)
            sourceURL = tmp
        }
        guard let url = sourceURL else { return }
        await uploadAttachment(url: url, name: name, mime: mimeType(for: url) ?? "image/png")
    }

    // 存储属性留在 `AppState` 类体（Swift 的 extension 不能新增存储属性）：
    // `withdrawable` / `sendTasks` 见 AppState.swift 的「发送」段。

    /// 宽限秒数：0 = 立即发送。Android 的默认值是 10 秒，这里保持一致。
    var graceSeconds: Int { prefs.sendGraceSeconds }
    func setGraceSeconds(_ seconds: Int) {
        prefs.sendGraceSeconds = seconds
        ConversationPrefsStore.save(prefs); prefs = prefs
    }

    func send() async {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let attachments = pending
        // 引用目标要在清空之前取走：清空后本地那条乐观行和 POST 都得用它。
        let replyTo = replyingTo
        guard !text.isEmpty || !attachments.isEmpty, let contact = selectedContact,
              api != nil, creds != nil else { return }
        clearDraft()
        pending = []
        replyingTo = nil
        await enqueue(text: text, attachments: attachments, replyTo: replyTo, to: contact)
    }

    /// 发送核心：本地乐观行 + 宽限窗 + 出站帧。
    ///
    /// 输入框与「通知里直接回」共用这一条路径（Android 的 ReplyReceiver 也是这样接
    /// `Link.send` → outbox）：否则通知回的那一句会绕过乐观行、撤回窗与失败回滚，
    /// 长按撤回也撤不掉 —— 看起来像"通知发的消息不归这个 App 管"。
    @discardableResult
    func enqueue(text: String, attachments: [Attachment], replyTo: Msg?, to contact: Contact) async -> Bool {
        guard api != nil, creds != nil else { return false }
        let msgId = UUID().uuidString
        let local = Msg(seq: -Int64(Date().timeIntervalSince1970), msgId: msgId, direction: "app",
                        text: text, kind: "message", at: ISO8601DateFormatter().string(from: Date()),
                        node: contact.node, profile: contact.profile, mediaUrl: nil,
                        replyTo: replyTo?.msgId, attachments: attachments, resolvedChoice: nil)
        append(contact.id, local)

        let job = SendJob(msgId: msgId, contact: contact, text: text, attachments: attachments,
                          replyTo: replyTo)
        outbox.enqueue(OutboxItem(id: msgId, node: contact.node, profile: contact.profile,
                                  text: text, attachments: attachments, replyTo: replyTo))
        if graceSeconds > 0 {
            // 宽限：先挂在窗口里，时间到了才真的发出去。撤回就是取消这个任务、删掉本地行，
            // 消息从没离开过这台机器（Android 的 LOCAL_WITHDRAWN 就是这个意思，不需要服务端接口）。
            withdrawable.insert(msgId)
            withdrawDeadline[msgId] = Date().addingTimeInterval(Double(max(1, graceSeconds)))
            sendTasks[msgId] = Task { [weak self] in
                try? await Task.sleep(nanoseconds: UInt64(max(1, self?.graceSeconds ?? 10)) * 1_000_000_000)
                if Task.isCancelled { return }
                await self?.deliver(job)
            }
        } else {
            await deliver(job)
        }
        return true
    }

    struct SendJob {
        let msgId: String
        let contact: Contact
        let text: String
        let attachments: [Attachment]
        let replyTo: Msg?
    }

    /// 撤回：只在还没发出去时有意义。消息回到输入框（连同附件），可以改完再发。
    func withdraw(_ msg: Msg) {
        guard withdrawable.contains(msg.msgId) else { return }
        outbox.remove(msg.msgId)
        sendTasks[msg.msgId]?.cancel()
        sendTasks[msg.msgId] = nil
        withdrawable.remove(msg.msgId)
        withdrawDeadline[msg.msgId] = nil
        let key = msg.node.isEmpty ? msg.profile : "\(msg.node)/\(msg.profile)"
        threads[key]?.removeAll { $0.msgId == msg.msgId }
        // 撤回的内容要回到**这条消息自己的窗**；用户可能已经切走（#364）。
        // 只在那个窗的输入框空着时放回，别盖掉用户已经打了一半的字。
        let existing = key == selected ? draft : (drafts[key] ?? "")
        if existing.isEmpty { restoreDraft(msg.text, to: key) }
        if pending.isEmpty { pending = msg.attachments }
        scheduleSave()
        banner = "已撤回，内容回到输入框（消息没有发出）"
    }

    /// 跳过宽限，立刻发送。
    func fireNow(_ msg: Msg) {
        guard let task = sendTasks[msg.msgId] else { return }
        task.cancel()
        sendTasks[msg.msgId] = nil
        withdrawable.remove(msg.msgId)
        withdrawDeadline[msg.msgId] = nil
        let key = msg.node.isEmpty ? msg.profile : "\(msg.node)/\(msg.profile)"
        guard let contact = contacts.first(where: { $0.id == key }) else { return }
        let job = SendJob(msgId: msg.msgId, contact: contact, text: msg.text,
                          attachments: msg.attachments, replyTo: nil)
        Task { await deliver(job) }
    }

    /// 真正 POST。成功用服务端 seq 就地替换本地行；失败回滚并把内容放回输入框。
    private func deliver(_ job: SendJob) async {
        guard let api, let creds else { return }
        let contact = job.contact
        withdrawable.remove(job.msgId)
        sendTasks[job.msgId] = nil
        withdrawDeadline[job.msgId] = nil
        outbox.markSending(job.msgId)
        do {
            let seq = try await api.send(node: contact.node, profile: contact.profile, text: job.text,
                                         clientId: creds.clientId, attachments: job.attachments,
                                         msgId: job.msgId, replyTo: job.replyTo?.msgId)
            // 必须**按当前值就地改**，不能"先取快照、await 之后再整块写回"：
            // 网络等待期间到达的推送会被那个旧快照覆盖掉（实测丢过一条 seq 28915）。
            if var rows = threads[contact.id],
               let i = rows.firstIndex(where: { $0.msgId == job.msgId }) {
                rows[i] = Msg(seq: seq, msgId: job.msgId, direction: "app", text: job.text, kind: "message",
                              at: rows[i].at, node: contact.node, profile: contact.profile,
                              mediaUrl: nil, replyTo: job.replyTo?.msgId,
                              attachments: job.attachments, resolvedChoice: nil)
                threads[contact.id] = Msg.ordered(rows)
                scheduleSave()
            } else {
                // 失败后重试时本地乐观行已经被回滚了，成功回执要从头补一行；
                // append 按 seq 去重，实时帧先到也不会出现两条。
                append(contact.id, Msg(
                    seq: seq, msgId: job.msgId, direction: "app", text: job.text,
                    kind: "message", at: Date().ISO8601Format(),
                    node: contact.node, profile: contact.profile,
                    mediaUrl: nil, replyTo: job.replyTo?.msgId,
                    attachments: job.attachments, resolvedChoice: nil,
                    atDate: Date()))
            }
            outbox.remove(job.msgId)
            if failedSend?.text == job.text { failedSend = nil }
        } catch {
            outbox.markFailed(job.msgId, error: error.localizedDescription)
            banner = "发送失败：\(error.localizedDescription)"
            threads[contact.id]?.removeAll { $0.msgId == job.msgId }
            // 放回**发送那个窗**，不是当前窗：往返期间用户可能已经切走（#364）。
            restoreDraft(job.text, to: contact.id)
            pending = job.attachments
            failedSend = (job.text, job.attachments, job.replyTo, contact.id)
        }
    }

    /// 设置 → 发送队列：单条重试。失败项和还在宽限窗里的项都能「立即发出」。
    ///
    /// 宽限窗里的项要先取消原来的计时任务，否则它会在这个重试成功之后再把同一条发一遍
    /// （网关按 msg_id 幂等，但附件会重复上传）。
    func retryOutboxItem(_ id: String) async {
        guard let item = outbox.item(id),
              item.state == .failed || item.state == .queued else { return }
        if item.state == .queued {
            sendTasks[id]?.cancel()
            sendTasks[id] = nil
            withdrawable.remove(id)
            withdrawDeadline[id] = nil
        }
        let key = "\(item.node)/\(item.profile)"
        guard let contact = contacts.first(where: { $0.id == key }) else {
            outbox.markFailed(id, error: "会话已不在列表")
            return
        }
        outbox.markSending(id)
        let job = SendJob(msgId: item.id, contact: contact, text: item.text,
                          attachments: item.attachments, replyTo: item.replyTo)
        await deliver(job)
    }

    /// 设置 → 发送队列：单条丢弃。只允许还在排队或失败的项 —— 发送中的请求无法撤回。
    func discardOutboxItem(_ id: String) {
        guard let item = outbox.item(id),
              OutboxTransition.discard(item.state) != nil else { return }
        if item.state == .queued {
            sendTasks[id]?.cancel()
            sendTasks[id] = nil
            withdrawable.remove(id)
            withdrawDeadline[id] = nil
            let key = "\(item.node)/\(item.profile)"
            threads[key]?.removeAll { $0.msgId == id }
            scheduleSave()
        }
        outbox.remove(id)
        if failedSend?.text == item.text { failedSend = nil }
    }

    /// 设置 → 发送队列：一次重试所有失败项。
    func retryAllOutbox() async {
        for item in outbox.items where item.state == .failed {
            await retryOutboxItem(item.id)
        }
    }

    /// 提交一张卡片的选择。成功返回 nil，失败返回网关的错误文案。
    ///
    /// 两条端点按 `kind` 分（与 Android `Link.resolveChoice` 完全同一条分支）：
    ///   * `kind == "approval"` → `POST /api/v1/approval`
    ///   * 其余交互卡（模型/选择/斜杠确认）→ `POST /api/v1/card`
    /// 两者的请求体都带身份三元组 `(node, profile, card_id)`（见 `CardIdentity`），审批卡另带
    /// `session_key`（同一行的老式别名，旧卡兜底）。以前这里一律发 `/api/v1/card
    /// {session_key, choice}` —— 那个端点的入参是 `card_id/value`，于是**每一张审批卡的点击
    /// 都得到 400**（"card_id and value required"），界面上表现为"点了没反应 / 提交失败"。
    /// `409 already resolved` 表示别的设备先答了，调用方按"已处理"显示，不当成错误。
    func resolveCard(_ msg: Msg, value: String) async -> String? {
        guard let api else { return "未连接" }
        let cardId = (msg.meta?["card_id"] as? String) ?? ""
        let identity = CardIdentity(node: msg.node, profile: msg.profile, cardId: cardId)
        if msg.kind == "approval" {
            let key = sessionKey(of: msg)
            guard !cardId.isEmpty || !key.isEmpty else { return "卡片缺少身份（card_id / session_key）" }
            if let err = await api.resolveApproval(identity: identity, sessionKey: key, choice: value) { return err }
            stampResolved(msg, value)
            return nil
        }
        guard !cardId.isEmpty else { return "这张卡片没有 id" }
        if let err = await api.resolveCard(identity: identity, value: value) { return err }
        stampResolved(msg, value)
        return nil
    }

    /// 本地立刻标上选择：等广播回来会慢半拍，卡片看起来像没反应。
    /// （按钮消失的判据是 `resolvedChoice`/`meta.resolved_*`，不写这一步就还显示在等。）
    private func stampResolved(_ msg: Msg, _ value: String) {
        let key = msg.node.isEmpty ? msg.profile : "\(msg.node)/\(msg.profile)"
        guard var rows = threads[key],
              let i = rows.firstIndex(where: { $0.msgId == msg.msgId }) else { return }
        rows[i].resolvedChoice = value
        threads[key] = rows
        scheduleSave()
    }

    /// 通知里点「批准一次 / 拒绝」的落地。与卡片按钮同一条端点，只是身份来自 userInfo
    /// （`meta.session_key` 在投递通知时就带上了，Android 是挂在 PendingIntent 的 extras 上）。
    func resolveApproval(sessionKey: String, choice: String, key: String) async -> Bool {
        guard let api else { return false }
        // 通知里只带了 session_key；从会话 key 拆出 node/profile，再从本机卡片行补出 card_id，
        // 拼成身份三元组（找不到 card_id 时留空，退回 session_key —— 与 Android 同一兜底）。
        let parts = key.split(separator: "/", maxSplits: 1).map(String.init)
        let row = threads[key]?.last { self.sessionKey(of: $0) == sessionKey }
        let identity = CardIdentity(node: row?.node ?? parts.first ?? "",
                                    profile: row?.profile ?? (parts.count > 1 ? parts[1] : ""),
                                    cardId: (row?.meta?["card_id"] as? String) ?? "")
        if let err = await api.resolveApproval(identity: identity, sessionKey: sessionKey, choice: choice) {
            Log.write("notify approval refused key=\(key) session=\(sessionKey) err=\(err)")
            return false
        }
        if var rows = threads[key], let i = rows.lastIndex(where: { self.sessionKey(of: $0) == sessionKey }) {
            rows[i].resolvedChoice = choice
            threads[key] = rows
            scheduleSave()
        }
        Log.write("notify approval ok key=\(key) session=\(sessionKey) choice=\(choice)")
        return true
    }

    /// 转发：原文 + 一行来源标记，作为新消息发到另一个会话。
    ///
    /// 与 Android 的 `forwardedText` 同一条规则：**原文一字不改**，前面只加一行「转发自 …」，
    /// 让人知道这不是对方写的；原文为空时只发标记（空消息网关会丢）。
    func forward(_ msg: Msg, to target: Contact) async {
        guard let api, let creds else { return }
        let from = msg.node.isEmpty ? msg.profile : "\(msg.node)/\(msg.profile)"
        let body = msg.text.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = body.isEmpty ? "转发自 \(from)" : "转发自 \(from)\n\(body)"
        let msgId = UUID().uuidString
        let local = Msg(seq: -Int64(Date().timeIntervalSince1970), msgId: msgId, direction: "app",
                        text: text, kind: "message", at: ISO8601DateFormatter().string(from: Date()),
                        node: target.node, profile: target.profile, mediaUrl: nil,
                        replyTo: nil, attachments: msg.attachments, resolvedChoice: nil)
        append(target.id, local)
        do {
            let seq = try await api.send(node: target.node, profile: target.profile, text: text,
                                         clientId: creds.clientId, attachments: msg.attachments,
                                         msgId: msgId, replyTo: nil)
            if var rows = threads[target.id], let i = rows.firstIndex(where: { $0.msgId == msgId }) {
                rows[i].seq = seq
                threads[target.id] = Msg.ordered(rows)
                scheduleSave()
            }
            banner = "已转发到 \(target.node) · \(target.profile)"
        } catch {
            threads[target.id]?.removeAll { $0.msgId == msgId }
            banner = "转发失败：\(error.localizedDescription)"
        }
    }

    /// 删除自己的一条消息（软删除）。网关保留正文，客户端渲染成「已删除」占位。
    func delete(_ msg: Msg) async {
        guard msg.isMine, !msg.msgId.isEmpty, let api else { return }
        let key = msg.node.isEmpty ? msg.profile : "\(msg.node)/\(msg.profile)"
        guard await api.deleteMessage(node: msg.node, profile: msg.profile, msgId: msg.msgId) else {
            banner = "删除失败：这条不是你的消息，或已经被删除"
            return
        }
        if var rows = threads[key], let i = rows.firstIndex(where: { $0.msgId == msg.msgId }) {
            rows[i].deleted = true
            rows[i].text = ""
            threads[key] = rows
            scheduleSave()
        }
    }

    /// 重发上一次失败的消息：把内容放回输入区再发一次，失败会再次回到这里。
    func retryFailed() async {
        guard let f = failedSend else { return }
        // 旧失败项从发件箱里拿掉：send() 会以新的 msgId 重新入队，留着会出现两行同样的消息。
        for item in outbox.items where item.state == .failed && item.text == f.text {
            outbox.remove(item.id)
        }
        failedSend = nil
        // 失败那条属于哪个窗，就切回哪个窗再走普通发送路径：send() 用 selectedContact，
        // 不切的话重发会落到当前窗的会话、内容也会粘在当前窗（#364）。
        if selected != f.key, contacts.contains(where: { $0.id == f.key }) { selected = f.key }
        restoreDraft(f.text, to: f.key)
        pending = f.attachments
        replyingTo = f.replyTo
        // 会话已经不在列表里（被移除/换靶）：内容已放回它自己的窗，别发给错误的会话。
        guard selected == f.key, selectedContact != nil else { return }
        await send()
    }

    /// 当前 UI 状态快照。气泡"拉取/显示不正常"这类问题，先要能回答：
    /// 选中了哪个会话、内存里几条、最新 seq、草稿是否残留、可见窗口从哪开始。
    func diagnostics() -> String {
        var lines: [String] = []
        lines.append("version=\(Updater.currentVersion) build=\(Updater.currentBuild)")
        lines.append("endpoint=\(activeBase) status=\(status.rawValue) pins=\(creds?.allPins.count ?? 0)")
        lines.append("contacts=\(contacts.count) convs=\(threads.count) cursor=\(cursor)")
        if let c = selectedContact {
            let rows = threads[c.id] ?? []
            let seqs = rows.map(\.seq)
            lines.append("selected=\(c.id) rows=\(rows.count) seq=\(seqs.min() ?? 0)…\(seqs.max() ?? 0) lastSeq=\(c.lastSeq) readSeq=\(c.readSeq)")
            lines.append("draft=\(streamDraft[c.id]?.count ?? 0) chars replying=\(replyingTo != nil) pending=\(pending.count) failed=\(failedSend != nil) outbox=\(outbox.items.filter { $0.state.isPending }.count)")
            lines.append("tail5=" + rows.suffix(5).map { "\($0.seq):\($0.direction)" }.joined(separator: " "))
        } else {
            lines.append("selected=nil")
        }
        for (k, rows) in threads.sorted(by: { $0.key < $1.key }) {
            lines.append("  \(k) rows=\(rows.count) max=\(rows.map(\.seq).max() ?? 0)")
        }
        return lines.joined(separator: "\n")
    }

    /// 调试 HUD 的 raw 快照（纯函数 `DebugHud.snapshot` 的取值壳）。
    /// 只有 HUD 开着时才会被调用；快照年龄按需读一次小文件。
    func debugHudText(nowMs: Int64 = ProfileSnapshot.currentMs()) -> String {
        let c = selectedContact
        let key = c?.id
        let (renderTotal, renderUnchanged) = RenderProbe.totals()
        let snapshotLabel = c.flatMap { ProfileSnapshot.load(node: $0.node, profile: $0.profile) }
            .map { ProfileSnapshot.ageLabel(savedAtMs: $0.savedAtMs, nowMs: nowMs) } ?? ""
        let input = DebugHudInput(
            appVersion: Updater.currentVersion, appBuild: Updater.currentBuild,
            endpoint: activeBase, linkStatus: status.rawValue,
            node: c?.node ?? "", profile: c?.profile ?? "",
            rows: key.flatMap { threads[$0]?.count } ?? 0,
            unread: Int(c?.unread ?? 0),
            queue: outbox.items.filter {
                $0.state.isPending && (c == nil || ($0.node == c!.node && $0.profile == c!.profile))
            }.count,
            lastSeq: key.flatMap { threads[$0]?.map(\.seq).max() },
            lastReadAtMs: lastReadAtMs,
            renderTotal: renderTotal, renderUnchanged: renderUnchanged,
            snapshotLabel: snapshotLabel)
        return DebugHud.snapshot(input, nowMs: nowMs)
    }

    /// 把日志上传到网关（与 Android 的"发送日志"同一目的：让维护者拿到现场）。
    func uploadLog() async -> String? {
        guard let api else { return nil }
        uploadBusy = true
        defer { uploadBusy = false }
        let data = Log.raw()
        guard !data.isEmpty else { return nil }
        do {
            let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-")
            let id = try await api.upload(data: data, filename: "hermeslink-mac-\(stamp).log", mimeType: "text/plain")
            Log.write("log uploaded: \(id)")
            return await api.mediaURL(mediaId: id)
        } catch {
            banner = "日志上传失败：\(error.localizedDescription)"
            return nil
        }
    }

    func stopTurn() async {
        guard let c = selectedContact, let api else { return }
        await api.stopTurn(node: c.node, profile: c.profile)
    }

    func answerCard(_ msg: Msg, choice: String) async {
        guard let api else { return }
        let key = sessionKey(of: msg)
        let cardId = (msg.meta?["card_id"] as? String) ?? ""
        guard !key.isEmpty || !cardId.isEmpty else { return }
        let identity = CardIdentity(node: msg.node, profile: msg.profile, cardId: cardId)
        _ = await api.resolveApproval(identity: identity, sessionKey: key, choice: choice)
    }

}

// MARK: - 通知动作的落地
//
// 判定与分派在 `NotificationActions.swift`（纯函数 + 假实现可断言）；这里只把三件事接到
// **现成的**发送/审批路径上，不新增协议、不新增端点。
extension AppState: NotificationActing {
    func notificationOpen(_ target: ChatTarget) async {
        await openByKey(target.key)
    }

    func notificationReply(_ target: ChatTarget, text: String) async -> Bool {
        guard let contact = contacts.first(where: { $0.id == target.key }) else {
            // 会话不在列表里（还没拉到联系人）：保留通知，用户进 App 再看 —— 静默丢弃是最坏结果。
            Log.write("notify reply dropped: 未知会话 \(target.key)")
            return false
        }
        return await enqueue(text: text, attachments: [], replyTo: nil, to: contact)
    }

    func notificationResolve(_ target: ChatTarget, sessionKey: String, choice: String) async -> Bool {
        await resolveApproval(sessionKey: sessionKey, choice: choice, key: target.key)
    }
}

// MARK: - 中断的附件上传
//
// 一次中断的附件上传：保留本地文件 URL + 名字，等链路恢复后从网关断点续（M-776）。
// 旧实现失败只弹一句 banner、附件直接从 `pending` 里消失 —— 用户看到的就是"上传一阵就没了"。
struct FailedUpload: Identifiable, Equatable {
    var id: String { url.absoluteString }
    let url: URL
    let name: String
    let mime: String
}
