import Foundation
import CryptoKit

/// REST 客户端。与 Android/旧桌面端使用完全相同的端点与载荷形状。
///
/// 鉴权：`Authorization: Bearer <device_id>.<secret>`（网关按 id 查行、比对 secret）。
final class GatewayAPI: @unchecked Sendable {
    private let base: String
    private let deviceId: String
    private let secret: String
    private let session: URLSession

    init(base: String, deviceId: String, secret: String, timeout: TimeInterval = 30) {
        self.base = base.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        self.deviceId = deviceId
        self.secret = secret
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = timeout
        config.waitsForConnectivity = false
        self.session = URLSession(configuration: config, delegate: PinnedSessionDelegate(), delegateQueue: nil)
    }

    /// 配对不需要已有凭据。
    init(base: String, timeout: TimeInterval = 30) {
        self.base = base.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        self.deviceId = ""
        self.secret = ""
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = timeout
        self.session = URLSession(configuration: config, delegate: PinnedSessionDelegate(), delegateQueue: nil)
    }

    // MARK: - 底层

    /// 小程序 Bridge 的入口：返回 (HTTP 状态码, 正文)。与 Android 的 `rawRequest` 同一语义 ——
    /// 页面只给相对 `/api/` 路径，base 与凭据都在这一侧补。
    func bridgeRequest(path: String, method: String, body: String?) async throws -> (Int, String) {
        guard path.hasPrefix("/api/") else { throw GatewayError(status: 0, body: "path must start with /api/") }
        guard let url = URL(string: base + path) else { throw GatewayError(status: 0, body: "bad url \(path)") }
        var req = URLRequest(url: url)
        req.httpMethod = method
        if !deviceId.isEmpty {
            req.setValue("Bearer \(deviceId).\(secret)", forHTTPHeaderField: "Authorization")
        }
        if let body, method != "GET" {
            req.httpBody = Data(body.utf8)
            req.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
        }
        let (data, resp) = try await session.data(for: req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        return (code, String(data: data, encoding: .utf8) ?? "")
    }

    func request(_ path: String, method: String = "GET", body: [String: Any]? = nil, auth: Bool = true) async throws -> [String: Any] {
        let t0 = Date()
        Log.traceEnter("GatewayAPI.request", ["method": method, "path": path])
        defer {
            Log.traceExit("GatewayAPI.request", ["method": method, "path": path],
                          ms: Int(Date().timeIntervalSince(t0) * 1000))
        }
        guard let url = URL(string: base + path) else { throw GatewayError(status: 0, body: "bad url \(path)") }
        var req = URLRequest(url: url)
        req.httpMethod = method
        if auth && !deviceId.isEmpty {
            req.setValue("Bearer \(deviceId).\(secret)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            let payload = try JSONSerialization.data(withJSONObject: body)
            req.httpBody = payload
            // 拼装结果（判据 ②）：发往网关的请求体**最终形态**（已序列化），先掩码 secrets/token、
            // 再超长截断；只落本机环形缓冲，不上传。不记中间碎片 —— 这里就是出网线的那个字节串。
            Log.traceAssembled("\(method) \(path)", String(data: payload, encoding: .utf8) ?? "")
        }
        let (data, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse else { throw GatewayError(status: 0, body: "no response") }
        let text = String(data: data, encoding: .utf8) ?? ""
        guard (200..<300).contains(http.statusCode) else {
            throw GatewayError(status: http.statusCode, body: text)
        }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

    // MARK: - 端点

    func healthz() async throws -> Bool {
        let o = try await request("/healthz", auth: false)
        return (o["ok"] as? Bool) ?? false
    }

    func redeemPairingCode(_ code: String, deviceName: String) async throws -> Credentials {
        let o = try await request(
            "/api/v1/pairing/redeem",
            method: "POST",
            body: ["code": code.trimmingCharacters(in: .whitespaces).uppercased(),
                   "device_name": deviceName, "platform": "macos"],
            auth: false)
        let id = (o["device_id"] as? String) ?? ""
        let sec = (o["device_secret"] as? String) ?? ""
        guard !id.isEmpty, !sec.isEmpty else {
            // 老网关只回 server：那样会退回共享 token，"每台设备可单独吊销"就没了。
            throw GatewayError(status: 200, body: "gateway did not issue a device credential")
        }
        return Credentials(
            server: (o["server"] as? String) ?? base,
            deviceId: id,
            secret: sec,
            clientId: CredentialsStore.newClientID(),
            deviceName: (o["device_name"] as? String) ?? deviceName,
            direct: (o["direct"] as? [String]) ?? [],
            certPin: (o["cert_pin"] as? String) ?? "")
    }

    func contacts() async throws -> [Contact] {
        let o = try await request("/api/v1/contacts")
        let rows = (o["contacts"] as? [[String: Any]]) ?? []
        return rows.compactMap { ContactsParser.contact(from: $0) }
    }

    // MARK: - 会话详情（聚合端点，唯一实现见 gw/tests/chat_detail_test.py）

    /// 一个会话的身份 / 在线 / 模型目录 / 附件四桶计数。未知 (node, profile) 返回 nil（404），
    /// 与 Android `chatDetail` 同一语义：页面要能区分"没有这个会话"与"没网"。
    func chatDetail(node: String, profile: String) async throws -> SessionDetailData? {
        do {
            let o = try await request("/api/v1/chats/\(esc(node))/\(esc(profile))")
            return SessionDetailParser.detail(from: o)
        } catch let e as GatewayError where e.status == 404 {
            return nil
        }
    }

    /// 会话附件的一页（桶判据在网关，客户端只按 `bucket` 取值并翻 `cursor`）。
    func chatAttachments(node: String, profile: String, bucket: String,
                         cursor: String? = nil, limit: Int = 60) async throws -> AttachmentPage {
        var path = "/api/v1/chats/\(esc(node))/\(esc(profile))/attachments"
            + "?bucket=\(esc(bucket))&limit=\(limit)"
        if let cursor, !cursor.isEmpty { path += "&cursor=\(esc(cursor))" }
        return SessionDetailParser.attachmentPage(from: try await request(path))
    }

    // MARK: - 远程桌面（VNC）

    /// 换一张 5 分钟有效的票（`/vnc/?t=…&exp=…`）。
    ///
    /// 为什么不把长期 key 写进客户端：门票由网关按设备身份签发，过期即废；页面拿它换 cookie
    /// 供 noVNC 的几十个 ES 模块与 WebSocket 使用。链路是 客户端 WebView → 网关 /vnc/ →
    /// websockify → SSH 转发 → m1:5900（m1 不开任何入站端口）。
    func vncURL() async throws -> String {
        let data = try await request("/api/v1/vnc/url")
        guard let url = data["url"] as? String, !url.isEmpty else {
            throw NSError(domain: "HermesLink", code: 0,
                          userInfo: [NSLocalizedDescriptionKey: "vnc url missing"])
        }
        return url
    }

    /// 一次分配：网关链路 + 直连候选 `direct[]`（`ws`/`health`/`pin`）。
    /// 与 Android `GatewayApi.vncAllocation` 同一端点、同一形状；**只解析不选** ——
    /// 地址会随手机重新拨号变化，选哪条必须实测（见 `VncDirectRoute.pick`）。
    func vncAllocation() async throws -> VncAllocation {
        VncDirectRoute.parse(try await request("/api/v1/vnc/url"))
    }

    // MARK: - 智能交接（设置与认领都归网关，多设备共享同一份）

    /// 开关 + 按节点模型。与 Android 的 `handoffConfig()` 同一个端点、同一个形状。
    func handoffConfig() async throws -> (enabled: Bool, models: [String: String]) {
        let o = try await request("/api/v1/handoff-config")
        var models: [String: String] = [:]
        if let m = o["models"] as? [String: Any] {
            for (node, raw) in m {
                let model = (raw as? String) ?? ""
                if !node.isEmpty, !model.isEmpty { models[node] = model }
            }
        }
        return ((o["enabled"] as? Bool) ?? false, models)
    }

    func setHandoffConfig(enabled: Bool, models: [String: String]) async throws {
        _ = try await request("/api/v1/handoff-config", method: "POST",
                              body: ["enabled": enabled, "models": models])
    }

    /// 认领一次交接。**只有服务端 CAS 的赢家拿到 true** —— 输了说明别的设备正在跑，
    /// 本机不能也发一遍 `/new`（那就是两次交接、两次上下文丢失）。
    func startHandoff(node: String, profile: String) async throws -> Bool {
        var body: [String: Any] = ["profile": profile]
        if !node.isEmpty { body["node"] = node }
        let o = try await request("/api/v1/handoff/start", method: "POST", body: body)
        return (o["started"] as? Bool) ?? false
    }

    /// 结束（完成或忽略）一次交接，让每台设备的横幅都消失。
    func resolveHandoff(node: String, profile: String) async throws {
        var body: [String: Any] = ["profile": profile]
        if !node.isEmpty { body["node"] = node }
        _ = try await request("/api/v1/handoff/resolve", method: "POST", body: body)
    }

    /// 节点上报的模型清单，供「按节点选模型」。节点还没报过就返回空 —— 界面退化成手填。
    func models(node: String) async throws -> [(label: String, models: [String])] {
        let o = try await request("/api/v1/models?node=" + esc(node))
        let rows = (o["providers"] as? [[String: Any]]) ?? []
        return rows.compactMap { row in
            let label = ((row["label"] as? String).flatMap { $0.isEmpty ? nil : $0 })
                ?? (row["slug"] as? String) ?? ""
            let list = ((row["models"] as? [Any]) ?? []).compactMap { $0 as? String }.filter { !$0.isEmpty }
            return list.isEmpty ? nil : (label, list)
        }
    }

    /// `before` 非 0 时取"更早的一页"（网关的 before_seq 模式），用于往上翻历史。
    /// 把任意 JSON 值转成字符串，供 Msg.metaJson 保存（nil / 空对象 → nil）。
    static func jsonString(_ value: Any?) -> String? {
        guard let value, JSONSerialization.isValidJSONObject(value),
              let d = try? JSONSerialization.data(withJSONObject: value),
              let s = String(data: d, encoding: .utf8), s != "{}", s != "null" else { return nil }
        return s
    }

    func messages(node: String, profile: String, sinceSeq: Int64 = 0, limit: Int = 200,
                  before: Int64? = nil) async throws -> [Msg] {
        var q = "?node=\(esc(node))&profile=\(esc(profile))&since_seq=\(sinceSeq)&limit=\(limit)"
        if let before, before > 0 { q += "&before_seq=\(before)" }
        let o = try await request("/api/v1/messages" + q)
        let rows = (o["messages"] as? [[String: Any]]) ?? []
        return rows.map { r in
            Msg(seq: Int64((r["seq"] as? NSNumber)?.int64Value ?? 0),
                msgId: (r["msg_id"] as? String) ?? "",
                direction: (r["direction"] as? String) ?? "",
                text: (r["text"] as? String) ?? "",
                kind: (r["kind"] as? String) ?? "message",
                at: r["at"] as? String,
                node: (r["node"] as? String) ?? node,
                profile: profile,
                mediaUrl: r["media"] as? String,
                replyTo: (r["reply_to"] as? String).flatMap { $0.isEmpty ? nil : $0 },
                attachments: Self.parseAttachments(r["attachments"]),
                resolvedChoice: nil,
                metaJson: Self.jsonString(r["meta"]))
        }
    }

    /// 上传一个文件，返回 media_id。
    ///
    /// 网关吃的是**原始 body**（不是 multipart）：Content-Type / X-Filename / X-SHA256 三个头，
    /// 哈希既是完整性校验也是去重键。这也是 Android 端的做法，不在客户端另造一套。
    func upload(data: Data, filename: String, mimeType: String) async throws -> String {
        guard let url = URL(string: base + "/api/v1/media") else { throw GatewayError(status: 0, body: "bad url") }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("Bearer \(deviceId).\(secret)", forHTTPHeaderField: "Authorization")
        req.setValue(mimeType, forHTTPHeaderField: "Content-Type")
        req.setValue(filename, forHTTPHeaderField: "X-Filename")
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        req.setValue(digest, forHTTPHeaderField: "X-SHA256")
        req.httpBody = data
        let (respData, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse else { throw GatewayError(status: 0, body: "no response") }
        let text = String(data: respData, encoding: .utf8) ?? ""
        guard (200..<300).contains(http.statusCode) else { throw GatewayError(status: http.statusCode, body: text) }
        let obj = (try? JSONSerialization.jsonObject(with: respData)) as? [String: Any] ?? [:]
        guard let id = obj["media_id"] as? String, !id.isEmpty else {
            throw GatewayError(status: http.statusCode, body: "no media_id in response")
        }
        return id
    }

    /// 可续传上传：begin → 逐块 PUT（带 X-Offset）→ 落库，返回 media_id。
    ///
    /// 与一次性 `upload(data:)` 的区别（M-776）：链路在传输窗口里被切断时，网关把已收字节留在
    /// 会话里；这里**重新 begin 拿回同一个 upload_id 与断点偏移**，只补剩下的字节，附件不会像旧
    /// 实现那样"上传一阵就没了"。字节从磁盘按块读，不把整个文件读进内存。
    func uploadResumable(fileURL: URL, filename: String, mimeType: String, sha256: String,
                         maxAttempts: Int = 6) async throws -> String {
        let attrs = try? FileManager.default.attributesOfItem(atPath: fileURL.path)
        let total = (attrs?[.size] as? NSNumber)?.intValue ?? 0
        guard total > 0 else { throw GatewayError(status: 0, body: "附件为空") }
        var lastError: Error = GatewayError(status: 0, body: "上传失败")
        for _ in 0..<max(1, maxAttempts) {
            do {
                let begun = try await mediaSessionBegin(sha256: sha256, total: total,
                                                        name: filename, mimeType: mimeType)
                if let id = MediaUpload.completedMediaId(from: begun) { return id }
                let uploadId = (begun["upload_id"] as? String) ?? ""
                guard !uploadId.isEmpty else { throw GatewayError(status: 0, body: "网关未返回 upload_id") }
                var offset = MediaUpload.resumeOffset(from: begun)
                let handle = try FileHandle(forReadingFrom: fileURL)
                defer { try? handle.close() }
                var sent = 0
                while true {
                    sent += 1
                    if sent > total / MediaUpload.chunkBytes + 64 { break }
                    // 服务端已收齐、只差落库（offset == total）时，发一个 0 字节收尾块触发
                    // finalize —— 与 Android `MediaResume.uploadLoop`、网关 R4 同口径；否则
                    // 已收齐的会话永远落不了库，附件还是"没了"。
                    let finalize = offset >= total
                    let want = finalize ? 0 : MediaUpload.chunkLength(total: total, from: offset)
                    try handle.seek(toOffset: UInt64(offset))
                    let chunk = want > 0 ? (try handle.read(upToCount: want) ?? Data()) : Data()
                    if !finalize && chunk.isEmpty { break }
                    let resp = try await mediaSessionAppend(uploadId: uploadId, offset: offset,
                                                            body: chunk, mimeType: mimeType)
                    if let id = MediaUpload.completedMediaId(from: resp) { return id }
                    if finalize { break }
                    // 以服务端回的偏移为准：它可能比本地发送量更靠前（被切断的那块只到一半）。
                    let next = MediaUpload.resumeOffset(from: resp)
                    offset = next > offset ? next : offset + chunk.count
                }
                let done = try await mediaSessionStatus(uploadId: uploadId)
                if let id = MediaUpload.completedMediaId(from: done) { return id }
                throw GatewayError(status: 0, body: "上传已发送完但网关未回 media_id")
            } catch {
                // 链被切断/被顶替：断点留在网关，下一轮 begin 复用同一会话，只补剩下的字节。
                // 每一轮都记原因（与 Android 上传中途失败同表）；重试耗尽后由调用方再报一行 error。
                Log.warn("upload", "resumable attempt failed sha=\(sha256.prefix(8))… total=\(total) reason=\(error.localizedDescription)")
                lastError = error
            }
        }
        throw lastError
    }

    /// 计算文件的 sha256（流式，不把整文件读进内存）。begin 的幂等键就是它。
    static func fileSHA256Hex(_ url: URL) throws -> String {
        var hasher = SHA256()
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        while true {
            let block = try handle.read(upToCount: 1 << 20) ?? Data()
            if block.isEmpty { break }
            hasher.update(data: block)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// `POST /api/v1/media/session`：开（或复用）一个可续传会话，回 `upload_id`/`offset`/`total`。
    private func mediaSessionBegin(sha256: String, total: Int, name: String,
                                   mimeType: String) async throws -> [String: Any] {
        try await request("/api/v1/media/session", method: "POST",
                          body: ["sha256": sha256, "total": total, "name": name, "content_type": mimeType])
    }

    /// `GET /api/v1/media/session/{id}`：这个会话传到哪了（断点续传前先问）。
    private func mediaSessionStatus(uploadId: String) async throws -> [String: Any] {
        try await request("/api/v1/media/session/\(uploadId)")
    }

    /// `PUT /api/v1/media/session/{id}`：送一块，`X-Offset` 是本块在文件里的起点。
    private func mediaSessionAppend(uploadId: String, offset: Int, body: Data,
                                    mimeType: String) async throws -> [String: Any] {
        guard let url = URL(string: base + "/api/v1/media/session/\(uploadId)") else {
            throw GatewayError(status: 0, body: "bad url")
        }
        var req = URLRequest(url: url)
        req.httpMethod = "PUT"
        req.setValue("Bearer \(deviceId).\(secret)", forHTTPHeaderField: "Authorization")
        req.setValue(mimeType, forHTTPHeaderField: "Content-Type")
        req.setValue(String(offset), forHTTPHeaderField: "X-Offset")
        req.httpBody = body
        let (data, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse else { throw GatewayError(status: 0, body: "no response") }
        let text = String(data: data, encoding: .utf8) ?? ""
        guard (200..<300).contains(http.statusCode) else {
            throw GatewayError(status: http.statusCode, body: text)
        }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

    @discardableResult
    func send(node: String, profile: String, text: String, clientId: String,
              attachments: [Attachment] = [], msgId: String = UUID().uuidString,
              replyTo: String? = nil) async throws -> Int64 {
        let t0 = Date()
        Log.traceEnter("GatewayAPI.send", ["node": node, "profile": profile,
                                           "textChars": "\(text.count)",
                                           "attachments": "\(attachments.count)",
                                           "replyTo": replyTo ?? "-"])
        defer {
            Log.traceExit("GatewayAPI.send", ["node": node, "profile": profile,
                                              "textChars": "\(text.count)",
                                              "attachments": "\(attachments.count)"],
                          ms: Int(Date().timeIntervalSince(t0) * 1000))
        }
        var body: [String: Any] = [
            "node": node, "profile": profile, "text": text,
            "msg_id": msgId, "client_id": clientId,
            "client_at": Int(Date().timeIntervalSince1970 * 1000),
        ]
        if let replyTo, !replyTo.isEmpty { body["reply_to"] = replyTo }
        if !attachments.isEmpty {
            // 网关上限 9 个；超了会被 413 拒掉，这里先截断并保持顺序。
            body["attachments"] = attachments.prefix(9).map { ["media_id": $0.mediaId] }
        }
        let o = try await request("/api/v1/send", method: "POST", body: body)
        return Int64((o["seq"] as? NSNumber)?.int64Value ?? 0)
    }

    func stopTurn(node: String, profile: String) async {
        _ = try? await request("/api/v1/stop", method: "POST", body: ["node": node, "profile": profile])
    }

    /// 必须带 node：同一个 profile 名在五台节点上都叫 default，网关按 (node, profile) 存
    /// 已读位；不带 node 时它只能猜，猜错就永远清不掉那一条的角标（实测 m1/syslog 卡在 163）。
    func reportRead(node: String, profile: String, seq: Int64) async {
        do {
            _ = try await request("/api/v1/read", method: "POST",
                                  body: ["node": node, "profile": profile, "seq": seq])
        } catch {
            // 静默失败等于"已读永远不同步，而且日志里一个字都没有"（实测网关回了 205 次 409）。
            Log.write("read report failed: node=\(node) profile=\(profile) seq=\(seq) — \(error.localizedDescription)")
        }
    }

    /// 软删除自己的一条消息（网关保留正文与附件，只打 `meta.deleted`）。幂等：重复删除返回同一 seq。
    func deleteMessage(node: String, profile: String, msgId: String) async -> Bool {
        let o = try? await request("/api/v1/messages/delete", method: "POST",
                                   body: ["node": node, "profile": profile, "msg_id": msgId])
        return (o?["ok"] as? Bool) ?? false
    }

    /// 交互卡的选择（`/api/v1/card`）。请求体带身份三元组 `(node, profile, card_id)` + `value`，
    /// 与 Android 同口径（网关只读 `card_id/value`，多带的身份字段让两端落到同一张卡）。
    func resolveCard(identity: CardIdentity, value: String) async -> String? {
        await resolveError(path: "/api/v1/card", body: identity.interactiveBody(value: value))
    }

    /// 审批卡的选择（`/api/v1/approval`）。网关按 `card_id` 定位卡片行（即 `(node, profile, card_id)`），
    /// `session_key` 是同一行的老式别名（旧卡无 id 时兜底）；请求体同时带两者 + choice。
    /// 网关只接受 once/session/always/deny；`already resolved` 交给调用方判"已处理"。
    func resolveApproval(identity: CardIdentity, sessionKey: String, choice: String) async -> String? {
        await resolveError(path: "/api/v1/approval",
                           body: identity.approvalBody(sessionKey: sessionKey, choice: choice))
    }

    // MARK: - 决策（与 Android `GatewayApi.decisions/decideDecision/deferDecision` 同一端点）

    /// 决策列表：`status` 为服务端筛选（nil = 全部）。载荷形状 `{"decisions":[…]}`。
    func decisions(profile: String, status: String?) async throws -> [DecisionItem] {
        var path = "/api/v1/decisions?profile=" + esc(profile)
        if let status, !status.isEmpty { path += "&status=" + esc(status) }
        return DecisionPanelParser.list(from: try await request(path))
    }

    /// 记录一条决策的选择；返回服务端更新后的行（写入成功后调用方就地折叠）。
    func decideDecision(id: String, option: String, note: String) async throws -> DecisionItem? {
        let o = try await request(DecisionRequest.decidePath(id: esc(id)), method: "POST",
                                  body: DecisionRequest.decideBody(option: option, note: note))
        guard let d = o["decision"] as? [String: Any] else { return nil }
        return DecisionPanelParser.item(from: d)
    }

    /// 顺延一条决策；`until` 为空时保持服务端已有的到期时间。
    func deferDecision(id: String, until: String? = nil) async throws -> DecisionItem? {
        let o = try await request(DecisionRequest.deferPath(id: esc(id)), method: "POST",
                                  body: DecisionRequest.deferBody(until: until))
        guard let d = o["decision"] as? [String: Any] else { return nil }
        return DecisionPanelParser.item(from: d)
    }

    /// 造一条决策（探针用；id 由服务端分配）。
    func createDecision(profile: String, title: String, options: [String]) async throws -> DecisionItem? {
        let o = try await request("/api/v1/decisions", method: "POST",
                                  body: ["profile": profile, "title": title, "options": options])
        guard let d = o["decision"] as? [String: Any] else { return nil }
        return DecisionPanelParser.item(from: d)
    }

    /// 两个 resolve 端点共用：把网关 body 里的 `error` 文案提出来。
    /// 直接抛 `error.localizedDescription` 只会得到 "GatewayError error 0"，读不出原因。
    private func resolveError(path: String, body: [String: Any]) async -> String? {
        do {
            _ = try await request(path, method: "POST", body: body)
            return nil
        } catch let e as GatewayError {
            if let d = e.body.data(using: .utf8),
               let o = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any],
               let msg = o["error"] as? String, !msg.isEmpty {
                return msg
            }
            return e.body.isEmpty ? "HTTP \(e.status)" : e.body
        } catch {
            return error.localizedDescription
        }
    }

    func devices() async throws -> (count: Int, rows: [DeviceRow]) {
        let o = try await request("/api/v1/devices")
        let rows = ((o["devices"] as? [[String: Any]]) ?? []).compactMap { d -> DeviceRow? in
            let id = (d["device_id"] as? String) ?? ""
            guard !id.isEmpty else { return nil }
            return DeviceRow(
                deviceId: id,
                kind: (d["kind"] as? String) ?? "",
                name: (d["device_name"] as? String) ?? "",
                platform: (d["platform"] as? String) ?? "",
                osVersion: (d["os_version"] as? String) ?? "",
                model: (d["model"] as? String) ?? "",
                appVersion: (d["app_version"] as? String) ?? "",
                lastSeen: d["last_seen"] as? String,
                current: (d["current"] as? Bool) ?? false,
                revocable: (d["revocable"] as? Bool) ?? false,
                revoked: (d["revoked"] as? Bool) ?? false)
        }
        // 网关给的键是 `count`；以前读 `connected`，所以标题上的台数永远走兜底值。
        let count = (o["count"] as? NSNumber)?.intValue ?? rows.filter { !$0.revoked }.count
        return (count, rows)
    }

    func revokeDevice(_ id: String) async {
        _ = try? await request("/api/v1/devices/revoke", method: "POST", body: ["device_id": id])
    }

    func miniApps() async throws -> [MiniApp] {
        let o = try await request("/api/v1/manifest")
        let rows = (o["apps"] as? [[String: Any]]) ?? []
        return rows.compactMap { a in
            let slug = (a["slug"] as? String) ?? ""
            guard !slug.isEmpty else { return nil }
            let raw = (a["raw"] as? [String: Any]) ?? [:]
            let runtime = (raw["runtime"] as? String) ?? "web"
            let url = (a["url"] as? String) ?? ""
            // 没有地址的条目不是网页小程序（旧的 Lynx 条目就是这样，引擎已移除）。
            if url.isEmpty { return nil }
            return MiniApp(
                slug: slug,
                title: (a["title"] as? String) ?? slug,
                url: url,
                node: (a["node_id"] as? String) ?? "",
                icon: (raw["icon"] as? String) ?? "",
                runtime: runtime,
                publicUrl: (raw["public_url"] as? String) ?? "")
        }
    }

    static func parseAttachments(_ raw: Any?) -> [Attachment] {
        guard let rows = raw as? [[String: Any]] else { return [] }
        return rows.compactMap { r in
            // 优先 `media_id`；老构建只存了 `uri`（`/m/<id>?exp=…&sig=…`）时从 URL 末段解析出裸 id。
            // 两个字段都通过 `bareMediaId` 归一，保证进 `Attachment.mediaId` 的永远是裸 id（M-422）。
            let rawId = (r["media_id"] as? String) ?? ""
            let id = rawId.isEmpty ? bareMediaId((r["uri"] as? String) ?? "") : bareMediaId(rawId)
            guard !id.isEmpty else { return nil }
            let name = (r["filename"] as? String) ?? (r["name"] as? String) ?? String(id.prefix(8))
            return Attachment(mediaId: id, name: name)
        }
    }

    /// 网关当前对外公布的端点与证书指纹。
    ///
    /// 必须定期拉：指纹只在"证书换了"时才变，而客户端手里的那份是**配对时**的快照。
    /// 实测过一次：网关下发的指纹指向另一张证书（cert.pem vs nginx 实际服务的 d-wild.pem），
    /// 客户端钉指纹必然失败，症状是"直连报证书无效"而隧道一切正常。
    func endpoints() async throws -> (direct: [String], certPins: [String]) {
        let o = try await request("/api/v1/endpoints?platform=macos")
        let direct = (o["direct"] as? [String]) ?? []
        // 新版网关给数组；旧版只有单值，退回单元素。
        var pins = (o["cert_pins"] as? [String]) ?? []
        if pins.isEmpty, let single = o["cert_pin"] as? String, !single.isEmpty { pins = [single] }
        return (direct, pins)
    }

    /// 取任意 https 资源（更新包、媒体），走**同一个 pinned session**。
    ///
    /// 不能图省事用 URLSession.shared：更新包故意放在直连端点上，那张证书是自签的，
    /// 系统信任链不认 —— 用 shared 会直接报 "certificate for this server is invalid"。
    func download(_ urlString: String) async throws -> Data {
        guard let url = URL(string: urlString) else {
            throw GatewayError(status: 0, body: "bad url")
        }
        let data: Data
        let resp: URLResponse
        do {
            (data, resp) = try await session.data(from: url)
        } catch {
            let ns = error as NSError
            // 记下底层错误：URLSession 只会说 "A TLS error caused the secure connection to fail"，
            // 具体是握手失败还是别的，必须看 domain/code/underlying。
            Log.write("download failed url=\(url.host ?? "?") path=\(url.path) "
                      + "domain=\(ns.domain) code=\(ns.code) underlying=\(String(describing: ns.userInfo[NSUnderlyingErrorKey]))")
            throw error
        }
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            throw GatewayError(status: status, body: "下载失败（\(data.count) B）")
        }
        return data
    }


    /// 下载到文件，带进度。
    ///
    /// 不用 `session.bytes(from:)` 逐字节写盘：AsyncBytes 是逐字节 await 的，3.8MB 的包会在
    /// 60s 超时前跑不完（实测 m1 上两次都 "The request timed out"）。走 URLSession 的下载任务，
    /// 由系统写临时文件，只把进度回调出来。
    func downloadFile(_ urlString: String, to dest: URL,
                      onProgress: @escaping @Sendable (Int64, Int64) -> Void) async throws {
        guard let url = URL(string: urlString) else { throw GatewayError(status: 0, body: "bad url") }
        let delegate = ProgressDownloader(dest: dest, onProgress: onProgress)
        let dlSession = URLSession(configuration: session.configuration, delegate: delegate, delegateQueue: nil)
        defer { dlSession.finishTasksAndInvalidate() }
        try await delegate.run(url: url, session: dlSession)
    }

    /// 下载附件字节到 `dest`，边下边报进度；`resumeFrom` > 0 时带 `Range` 续传（#373）。
    ///
    /// 与 `downloadFile` 的区别：附件在细链路上常半途而废（实测 528 KB / 1.8 MB 后静默），
    /// 所以要能把已收到的字节留下来、下次带着 `Range` 接着下 —— 下载任务做不到（它只吐临时文件）。
    /// HTTP 非 2xx 抛 `GatewayError(status:)`，由 `DownloadFailure.classify` 归因（界面据此显示原因）。
    func mediaDownload(mediaId: String, to dest: URL, resumeFrom: Int,
                       onProgress: @escaping @Sendable (Int64, Int64) -> Void) async throws -> (bytes: Int, resumed: Bool) {
        guard let signed = await mediaURL(mediaId: mediaId), let url = URL(string: signed) else {
            throw GatewayError(status: 0, body: "拿不到附件地址")
        }
        let delegate = MediaFileDownloader(dest: dest, resumeFrom: resumeFrom, onProgress: onProgress)
        let dlSession = URLSession(configuration: session.configuration, delegate: delegate, delegateQueue: nil)
        defer { dlSession.finishTasksAndInvalidate() }
        return try await delegate.run(url: url, session: dlSession)
    }

    /// 从入参里取**裸 media_id**：入参可能是裸 id，也可能是 `/m/<id>`、完整签名 URL
    /// （`https://host/m/<id>?exp=…&sig=…`）或带查询串的 id。
    ///
    /// 网关 `/api/v1/media/url` 只认裸 id —— 把整条 URL 传过去会得到 400 `bad media_id`
    /// （M-422 实测：30 分钟内 433 次全 400，裸 id 同刻 200）。规格与 Android 同规：
    /// 取末尾一段、去掉查询串（`?`）与片段（`#`）。纯函数，单测直接打。
    static func bareMediaId(_ raw: String) -> String {
        var tail = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !tail.isEmpty else { return "" }
        if let r = tail.range(of: "/m/", options: .backwards) {
            tail = String(tail[r.upperBound...])
        } else if let slash = tail.lastIndex(of: "/") {
            tail = String(tail[tail.index(after: slash)...])
        }
        // 媒体 id 不含 `/`：`/m/` 之后到下一个 `/` 为止。
        if let slash = tail.firstIndex(of: "/") { tail = String(tail[..<slash]) }
        // 去掉查询串（`?`）与片段（`#`）。
        if let cut = tail.firstIndex(where: { $0 == "?" || $0 == "#" }) {
            tail = String(tail[..<cut])
        }
        return tail.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// `/api/v1/media/url` 的请求路径。纯函数：单测据此断言发给网关的 `media_id` 是裸 id
    /// （不含 `://`、不含 `/`、不带查询串）。入参是 URL 时才解析、绝不原样透传。
    static func mediaURLPath(mediaId: String) -> String? {
        let id = bareMediaId(mediaId)
        guard !id.isEmpty,
              let encoded = id.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) else { return nil }
        return "/api/v1/media/url?media_id=\(encoded)"
    }

    /// 签名后的媒体直链（24 小时有效）。图片用它加载：带签名的 URL 不需要额外鉴权头，
    /// AsyncImage 这种只管 URL 的组件也能直接用。
    ///
    /// 入参先经 `mediaURLPath` 归一成裸 id（M-422）——这是所有需要 media_id 的调用共用的唯一出口。
    func mediaURL(mediaId: String) async -> String? {
        guard let path = Self.mediaURLPath(mediaId: mediaId) else { return nil }
        let o = try? await request(path)
        let url = (o?["url"] as? String) ?? ""
        return url.isEmpty ? nil : url
    }

    /// 附件的原始字节（走签名直链、同一套 pin）。给 App 内文本预览用：最多取 `maxBytes`，
    /// 一个 50MB 的日志不该把整份读进内存。
    func mediaBytes(mediaId: String, maxBytes: Int = 2_000_000) async -> Data? {
        guard let signed = await mediaURL(mediaId: mediaId), let url = URL(string: signed) else { return nil }
        guard let (data, resp) = try? await session.data(from: url),
              (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return data.count > maxBytes ? data.prefix(maxBytes) : data
    }

    /// 跨会话正文搜索（网关要求至少 2 个字符）。
    func search(query: String, limit: Int = 50) async throws -> [SearchHit] {
        let q = query.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
        let o = try await request("/api/v1/messages/search?q=\(q)&limit=\(limit)")
        let rows = (o["results"] as? [[String: Any]]) ?? []
        return rows.map { r in
            SearchHit(node: (r["node"] as? String) ?? "",
                      profile: (r["profile"] as? String) ?? "",
                      seq: Int64((r["seq"] as? NSNumber)?.int64Value ?? 0),
                      direction: (r["direction"] as? String) ?? "",
                      text: (r["text"] as? String) ?? "",
                      at: r["at"] as? String)
        }
    }

    private func esc(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? s
    }
}

/// 下载任务 + 进度。URLSession 的回调是 ObjC 风格，这里包成 async/await。
///
/// `didFinishDownloadingTo` 里必须当场把文件搬走 —— 那个临时文件在回调返回后就被系统删掉。
private final class ProgressDownloader: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    private let dest: URL
    private let onProgress: @Sendable (Int64, Int64) -> Void
    private var continuation: CheckedContinuation<Void, Error>?
    private let lock = NSLock()

    init(dest: URL, onProgress: @escaping @Sendable (Int64, Int64) -> Void) {
        self.dest = dest
        self.onProgress = onProgress
    }

    func run(url: URL, session: URLSession) async throws {
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            lock.lock(); continuation = c; lock.unlock()
            let task = session.downloadTask(with: url)
            task.resume()
        }
    }

    private func finish(_ result: Result<Void, Error>) {
        lock.lock()
        let c = continuation
        continuation = nil
        lock.unlock()
        switch result {
        case .success: c?.resume()
        case .failure(let e): c?.resume(throwing: e)
        }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didWriteData bytesWritten: Int64, totalBytesWritten: Int64,
                    totalBytesExpectedToWrite: Int64) {
        onProgress(totalBytesWritten, totalBytesExpectedToWrite)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didFinishDownloadingTo location: URL) {
        do {
            if let http = downloadTask.response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                finish(.failure(GatewayError(status: http.statusCode, body: "下载失败（HTTP \(http.statusCode)）")))
                return
            }
            try? FileManager.default.removeItem(at: dest)
            try FileManager.default.moveItem(at: location, to: dest)
        } catch {
            finish(.failure(error))
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let error { finish(.failure(error)) }
        else { finish(.success(())) }
    }
}
