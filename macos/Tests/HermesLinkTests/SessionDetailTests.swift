import XCTest
@testable import HermesLink

/// 会话详情页（M-1）判据：四桶/计数解析、分页不重复且页数==计数、动作二次确认不变量。
/// 全部离线：喂网关形状的 `[String: Any]`，断言与 Android 同口径的同一批字段。
final class SessionDetailTests: XCTestCase {
    private let counts = ["image": 77, "video": 0, "document": 24, "archive": 0]

    private var payload: [String: Any] {
        ["node": "node-1", "profile": "default", "online": true,
         "last_seen": "2026-11-13T09:00:00.123456+00:00", "last_seq": 120, "read_seq": 110,
         "handoff_state": "pending",
         "model": ["providers": [["slug": "cloudai", "label": "CloudAI", "models": ["smart-auto", "fast"]],
                                 ["slug": "local", "label": "", "models": ["deepseek-flash"]]],
                   "fetched_at": 1_794_513_797],
         "versions": ["hermes": "0.22.0", "plugin": "0.7.0+abc12345", "plugin_expected": "0.7.0+abc12345"],
         "counts": ["attachments": counts]]
    }

    // ① 解析四桶与计数（身份 / 状态字段同口径）
    func testParseBucketsAndCounts() {
        let d = SessionDetailParser.detail(from: payload)
        XCTAssertEqual(d.node, "node-1")
        XCTAssertEqual(d.profile, "default")
        XCTAssertTrue(d.online)
        XCTAssertEqual(d.lastSeen, "2026-11-13T09:00:00.123456+00:00")
        XCTAssertEqual(d.lastSeq, 120)
        XCTAssertEqual(d.readSeq, 110)
        XCTAssertEqual(d.handoffState, "pending")
        XCTAssertEqual(SessionDetailParser.buckets, ["image", "video", "document", "archive"])
        XCTAssertEqual([d.count("image"), d.count("video"), d.count("document"), d.count("archive")],
                       [77, 0, 24, 0])
        XCTAssertEqual(d.attachmentTotal, 101)
        XCTAssertEqual(d.providers.count, 2)
        XCTAssertEqual(d.providers[0].models, ["smart-auto", "fast"])
        XCTAssertEqual(d.providers[0].display, "CloudAI")
        XCTAssertEqual(d.providers[1].display, "local")   // 缺 label → 展示 slug
        XCTAssertEqual(d.modelFetchedAt, 1_794_513_797)
        XCTAssertEqual(d.versions.hermes, "0.22.0")
        XCTAssertFalse(d.versions.pluginBehind)
    }

    /// 缺字段不编造数字：未知 (node, profile) 由 chatDetail 映成 nil，解析层保持零值。
    func testParseEmptyStaysZero() {
        let d = SessionDetailParser.detail(from: ["node": "n", "profile": "p"])
        XCTAssertEqual(d.attachmentTotal, 0)
        XCTAssertEqual(d.providers.count, 0)
        XCTAssertNil(d.modelFetchedAt)
        XCTAssertNil(d.lastSeen)
    }

    func testParseAttachmentPage() {
        let page = SessionDetailParser.attachmentPage(from: [
            "next": "42:1",
            "items": [["seq": 42, "index": 0, "name": "photo.JPG", "mime": "image/jpeg",
                       "size": 2048, "sha256": "aa", "uri": "media-1", "bucket": "image"],
                      ["seq": 41, "index": 1, "name": "", "bucket": "image"]]])
        XCTAssertEqual(page.items.count, 2)
        XCTAssertEqual(page.items[0].id, "42:0")
        XCTAssertEqual(page.items[0].size, 2048)
        XCTAssertEqual(page.items[1].index, 1)
        XCTAssertEqual(page.next, "42:1")
    }

    // ② 分页不重复且页数 == 计数
    private func makeItems(_ n: Int) -> [AttachmentItem] {
        (0..<n).map { AttachmentItem(seq: Int64($0), index: 0, at: nil, name: "f\($0).png",
                                     mime: "", size: nil, sha256: "", uri: "m\($0)", bucket: "image") }
    }
    private func pages(_ all: [AttachmentItem], size: Int) -> [AttachmentPage] {
        var out: [AttachmentPage] = []; var i = 0
        while i < all.count {
            let end = min(i + size, all.count); let slice = Array(all[i..<end]); i = end
            out.append(AttachmentPage(items: slice, next: i < all.count ? "\(i):0" : nil))
        }
        return out.isEmpty ? [AttachmentPage(items: [], next: nil)] : out
    }

    func testPaginationItemsMatchCountAndNoDuplicates() {
        for bucket in SessionDetailParser.buckets {
            let all = makeItems(counts[bucket] ?? 0)
            let pages = pages(all, size: 5)
            var pager = AttachmentPager()
            for p in pages { pager.append(p) }
            XCTAssertEqual(pager.itemCount, all.count, "\(bucket) 页总数应等于计数")
            XCTAssertEqual(pager.itemCount, Set(pager.items.map(\.id)).count, "\(bucket) 不应重复")
            XCTAssertEqual(pager.pages, pages.count)
            XCTAssertTrue(pager.isComplete, "\(bucket) 翻完应到底")
        }
    }

    /// 页边界重叠（一条消息多附件 / 边界重复给）：按 (seq,index) 去重，不漏不重。
    func testPaginationDedupesAcrossBoundary() {
        let all = makeItems(5)
        var pager = AttachmentPager()
        pager.append(AttachmentPage(items: [all[0], all[1]], next: "1:1"))
        pager.append(AttachmentPage(items: [all[1], all[2]], next: "2:1"))
        pager.append(AttachmentPage(items: [all[3], all[4]], next: nil))
        XCTAssertEqual(pager.itemCount, 5)
        XCTAssertEqual(Set(pager.items.map(\.id)).count, 5)
        XCTAssertTrue(pager.isComplete)
    }

    // ③ 动作二次确认：未确认不发请求
    func testActionGateDoesNotPerformBeforeConfirm() {
        var gate = SessionActionGate()
        var serviced: [SessionActionKind] = []
        gate.request(.handoff)
        XCTAssertEqual(gate.pending, .handoff)
        XCTAssertTrue(gate.performed.isEmpty)
        XCTAssertTrue(serviced.isEmpty, "第一次点击只挂起，不能发请求")
        // 调用点的写法：只有 confirm() 返回非 nil 才发请求。
        if let kind = gate.confirm() { serviced.append(kind) }
        XCTAssertEqual(serviced, [.handoff])
        XCTAssertEqual(gate.performed, [.handoff])
        XCTAssertNil(gate.pending)
        // 再确认一次：没有待确认项，不能再发请求。
        if let kind = gate.confirm() { serviced.append(kind) }
        XCTAssertEqual(serviced, [.handoff])
    }

    func testActionGateCancelThenConfirmDoesNothing() {
        var gate = SessionActionGate()
        var serviced: [SessionActionKind] = []
        gate.request(.switchModel(model: "smart-auto", provider: "cloudai"))
        gate.cancel()
        if let kind = gate.confirm() { serviced.append(kind) }
        XCTAssertTrue(serviced.isEmpty)
        XCTAssertTrue(gate.performed.isEmpty)
    }

    func testModelSwitchCommandAndReportedAge() {
        XCTAssertEqual(SessionDetailFormat.modelSwitchCommand(model: "smart-auto", provider: "cloudai"),
                       "/model smart-auto --provider cloudai")
        XCTAssertEqual(SessionDetailFormat.modelSwitchCommand(model: "smart-auto", provider: ""),
                       "/model smart-auto")
        let now = Date(timeIntervalSince1970: 1_794_513_797)
        XCTAssertEqual(SessionDetailFormat.reportedAge(seconds: nil, now: now), L10n.t("从未上报"))
        XCTAssertEqual(SessionDetailFormat.reportedAge(seconds: 1_794_513_797, now: now), L10n.t("刚刚上报"))
        XCTAssertEqual(SessionDetailFormat.reportedAge(seconds: 1_794_513_797 - 17 * 60, now: now),
                       String(format: L10n.t("最后上报 %d 分钟前"), 17))
        XCTAssertEqual(SessionDetailFormat.reportedAge(seconds: 1_794_513_797 - 3 * 3600, now: now),
                       String(format: L10n.t("最后上报 %d 小时前"), 3))
    }

    /// 当前模型只认节点给的 `/model` 卡片，取最近一张；没有卡片就是未知。
    func testCurrentModelFromLatestCard() {
        let card = Msg(seq: 1, msgId: "c1", direction: "node", text: "", kind: "card", at: nil,
                       node: "n", profile: "p", mediaUrl: nil, replyTo: nil, resolvedChoice: nil,
                       metaJson: "{\"payload\":{\"current_model\":\"smart-auto\",\"current_provider\":\"cloudai\"}}")
        let plain = Msg(seq: 2, msgId: "m2", direction: "node", text: "hi", kind: "message", at: nil,
                        node: "n", profile: "p", mediaUrl: nil, replyTo: nil, resolvedChoice: nil)
        let cur = SessionDetailFormat.currentModel(rows: [card, plain])
        XCTAssertEqual(cur?.model, "smart-auto")
        XCTAssertEqual(cur?.provider, "cloudai")
        XCTAssertNil(SessionDetailFormat.currentModel(rows: [plain]))
    }
}
