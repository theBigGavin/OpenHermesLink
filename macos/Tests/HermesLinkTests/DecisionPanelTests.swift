import XCTest
@testable import HermesLink

/// 决策面板（M-2）判据：列表解析（已决/未决）、请求体的身份键字段、二次确认不变量。
/// 全部离线：喂网关形状的 `[String: Any]`，断言与 Android 同一批字段。
final class DecisionPanelTests: XCTestCase {

    private func payload() -> [String: Any] {
        ["decisions": [
            ["id": "D-1", "title": "要不要部署", "status": "pending", "recommendation": "先灰度",
             "created_at": "1970-01-01T00:10:00Z", "options": ["批准", "拒绝"],
             "session_id": "main", "message_seq": 42],
            ["id": "D-2", "title": "改配置", "status": "decided", "decided_option": "拒绝",
             "created_at": "1970-01-01T00:00:00Z", "options": [["label": "允许"]],
             "session_id": "default", "message_seq": 7],
            ["id": "D-3", "title": "看日志", "status": "deferred", "recommendation": "",
             "created_at": "1970-01-01T00:00:00Z", "message_seq": NSNull()],
        ]]
    }

    // ① 列表解析：未决 / 已决 / 延期三种状态与同源字段
    func testParseListPendingDecidedDeferred() {
        let now = Date(timeIntervalSince1970: 2_000)
        let items = DecisionPanelParser.list(from: payload(), now: now)
        XCTAssertEqual(items.map(\.id), ["D-1", "D-2", "D-3"])
        XCTAssertEqual(items.map(\.status), ["pending", "decided", "deferred"])
        XCTAssertEqual(items[0].title, "要不要部署")
        XCTAssertEqual(items[0].recommendation, "先灰度")
        XCTAssertEqual(items[0].options, ["批准", "拒绝"])       // 字符串数组
        XCTAssertEqual(items[0].sessionId, "main")
        XCTAssertEqual(items[0].messageSeq, 42)
        XCTAssertEqual(items[1].decidedOption, "拒绝")
        XCTAssertEqual(items[1].options, ["允许"])               // {label: …} 数组
        XCTAssertEqual(items[2].recommendation, nil)             // 空串 → nil，不编造
        XCTAssertEqual(items[2].messageSeq, nil)

        // waitingMs 由 created_at 对本机时钟算出（向下取整），界面不解析时间戳。
        XCTAssertEqual(formatWaiting(waitingMs: items[0].waitingMs), "已等 23m")
        XCTAssertEqual(formatWaiting(waitingMs: items[1].waitingMs), "已等 33m")
        XCTAssertEqual(formatWaiting(waitingMs: -5), "刚刚")
    }

    func testParseEmptyStaysZero() {
        let items = DecisionPanelParser.list(from: [:])
        XCTAssertTrue(items.isEmpty)
        let one = DecisionPanelParser.item(from: ["id": "D-9"])
        XCTAssertEqual(one.status, "")
        XCTAssertEqual(one.waitingMs, 0)
        XCTAssertTrue(one.options.isEmpty)
    }

    func testActionLabelAndLoadError() {
        XCTAssertEqual(decisionActionLabel(status: "pending", option: nil), "待决策")
        XCTAssertEqual(decisionActionLabel(status: "decided", option: "批准"), "已决策：批准")
        XCTAssertEqual(decisionActionLabel(status: "deferred", option: nil), "已延期")
        XCTAssertEqual(decisionActionLabel(status: "new_state", option: nil), "new_state")
        XCTAssertEqual(decisionLoadErrorText(statusCode: 404), "这个服务端还没有决策接口（版本旧）")
        XCTAssertEqual(decisionLoadErrorText(statusCode: 0), "读取失败，点这里重试")
    }

    // ② 请求体的身份键字段：卡片带 (node, profile, card_id)，决策带 id（进路径）
    func testCardIdentityRequestBodies() {
        let id = CardIdentity(node: "node-1", profile: "default", cardId: "c-9")
        let approval = id.approvalBody(sessionKey: "sk-9", choice: "once")
        XCTAssertEqual(approval["node"] as? String, "node-1")
        XCTAssertEqual(approval["profile"] as? String, "default")
        XCTAssertEqual(approval["card_id"] as? String, "c-9")
        XCTAssertEqual(approval["session_key"] as? String, "sk-9")
        XCTAssertEqual(approval["choice"] as? String, "once")

        let card = id.interactiveBody(value: "q|m")
        XCTAssertEqual(card["node"] as? String, "node-1")
        XCTAssertEqual(card["profile"] as? String, "default")
        XCTAssertEqual(card["card_id"] as? String, "c-9")
        XCTAssertEqual(card["value"] as? String, "q|m")
    }

    func testDecisionRequestIdentityAndBodies() {
        XCTAssertEqual(DecisionRequest.decidePath(id: "D-7"), "/api/v1/decisions/D-7/decide")
        XCTAssertEqual(DecisionRequest.deferPath(id: "D-7"), "/api/v1/decisions/D-7/defer")
        let decide = DecisionRequest.decideBody(option: "批准", note: "ok")
        XCTAssertEqual(decide["option"] as? String, "批准")
        XCTAssertEqual(decide["note"] as? String, "ok")
        XCTAssertEqual(decide.count, 2)
        XCTAssertTrue(DecisionRequest.deferBody(until: nil).isEmpty)
        XCTAssertTrue(DecisionRequest.deferBody(until: "").isEmpty)
        XCTAssertEqual(DecisionRequest.deferBody(until: "2026-01-01")["until"] as? String, "2026-01-01")
    }

    // ③ 二次确认不变量：未确认不发请求
    func testDecisionGateDoesNotPerformBeforeConfirm() {
        var gate = DecisionActionGate()
        var serviced: [DecisionAction] = []
        let action = DecisionAction.decide(id: "D-1", option: "批准", note: "")
        gate.request(action)
        XCTAssertEqual(gate.pending, action)
        XCTAssertTrue(gate.performed.isEmpty)
        XCTAssertTrue(serviced.isEmpty, "第一次点击只挂起，不能发请求")
        // 调用点的写法：只有 confirm() 返回非 nil 才发请求。
        if let confirmed = gate.confirm() { serviced.append(confirmed) }
        XCTAssertEqual(serviced, [action])
        XCTAssertEqual(gate.performed, [action])
        XCTAssertNil(gate.pending)
        if let confirmed = gate.confirm() { serviced.append(confirmed) }
        XCTAssertEqual(serviced.count, 1, "没有待确认项，不能再发请求")
    }

    func testDecisionGateCancelThenConfirmDoesNothing() {
        var gate = DecisionActionGate()
        var serviced: [DecisionAction] = []
        gate.request(.deferDecision(id: "D-2"))
        gate.cancel()
        if let confirmed = gate.confirm() { serviced.append(confirmed) }
        XCTAssertTrue(serviced.isEmpty)
        XCTAssertTrue(gate.performed.isEmpty)
    }

    // MARK: - M-385 把手「待决策气泡」：数字 = 待决条数（服务端 pending + 本地待决卡），0 隐藏

    private func pendingItem(_ id: String) -> DecisionItem {
        DecisionItem(id: id, title: "t", status: "pending", recommendation: nil,
                     waitingMs: 0, decidedOption: nil, options: [], sessionId: nil, messageSeq: nil)
    }

    private func decidedItem(_ id: String) -> DecisionItem {
        DecisionItem(id: id, title: "t", status: "decided", recommendation: nil,
                     waitingMs: 0, decidedOption: "批准", options: [], sessionId: nil, messageSeq: nil)
    }

    private func cardMsg(seq: Int64, kind: String, meta: [String: Any], resolved: String? = nil) -> Msg {
        let json = try! String(data: JSONSerialization.data(withJSONObject: meta), encoding: .utf8)!
        return Msg(seq: seq, msgId: "m-\(seq)", direction: "node", text: "", kind: kind,
                   at: nil, node: "n", profile: "default", mediaUrl: nil, replyTo: nil,
                   attachments: [], resolvedChoice: resolved, deleted: false, metaJson: json)
    }

    // ① 气泡文字：0 条隐藏，1 条显示 "1"
    func testBadgeTextHidesZeroShowsOne() {
        XCTAssertNil(DecisionPanelMerge.badgeText(0), "0 条不显示气泡（不显示 \"0\"）")
        XCTAssertEqual(DecisionPanelMerge.badgeText(1), "1")
        XCTAssertEqual(DecisionPanelMerge.badgeText(7), "7")
        XCTAssertEqual(DecisionPanelMerge.badgeText(100), "99+")
    }

    // ② 1 条待决 → 数字 "1"
    func testBadgeOnePendingShowsOne() {
        let count = DecisionPanelMerge.pendingCount(decisions: [pendingItem("D-1")],
                                                    cards: [], profile: "default")
        XCTAssertEqual(count, 1)
        XCTAssertEqual(DecisionPanelMerge.badgeText(count), "1")
    }

    // ③ 数字 == 「待决」列表行数；本地待决卡算进去，别的 profile 不算
    func testBadgeCountEqualsWaitingRows() {
        let decisions = [pendingItem("D-1"), decidedItem("D-2"), pendingItem("D-3")]
        let cards = [
            PendingCard(seq: 9, profile: "default", kind: "approval", title: "跑命令", labels: ["once"]),
            PendingCard(seq: 10, profile: "other", kind: "card", title: "别的会话", labels: []),
        ]
        let count = DecisionPanelMerge.pendingCount(decisions: decisions, cards: cards, profile: "default")
        let rows = DecisionPanelMerge.visible(decisions: decisions, cards: cards,
                                              profile: "default", filter: .waiting)
        XCTAssertEqual(count, rows.count, "气泡数字必须等于「待决」列表行数（同一处）")
        XCTAssertEqual(count, 3, "2 条服务端待决 + 1 条本地待决卡（别的 profile 的不算）")
        XCTAssertEqual(rows.map(\.id), ["D-1", "D-3", "card-9"], "本地卡补一行在服务端行之后")
    }

    // ④ 反向：数字随输入变化，不是常数（改成常数就会在这里红）
    func testBadgeCountIsNotConstant() {
        let one = DecisionPanelMerge.pendingCount(decisions: [pendingItem("D-1")], cards: [], profile: "p")
        let two = DecisionPanelMerge.pendingCount(decisions: [pendingItem("D-1"), pendingItem("D-2")],
                                                  cards: [], profile: "p")
        XCTAssertNotEqual(one, two, "数字必须随刷新变化；常数 = 回归")
        XCTAssertEqual(one, 1)
        XCTAssertEqual(two, 2)
    }

    // ⑤ 本地卡取数：只留未答的审批/选择卡（答过的、普通消息不算）
    func testPendingCardsOnlyUnresolvedCards() {
        let rows = [
            cardMsg(seq: 1, kind: "approval", meta: ["title": "部署", "options": [["label": "批准"]]]),
            cardMsg(seq: 2, kind: "card", meta: ["title": "选择"], resolved: "once"),
            cardMsg(seq: 3, kind: "card", meta: ["resolved_choice": "left"]),
            Msg(seq: 4, msgId: "m-4", direction: "node", text: "hi", kind: "message",
                at: nil, node: "n", profile: "default", mediaUrl: nil, replyTo: nil,
                attachments: [], resolvedChoice: nil, deleted: false, metaJson: nil),
        ]
        let cards = PendingCard.from(rows)
        XCTAssertEqual(cards.count, 1, "只有未答的审批/选择卡算待决")
        XCTAssertEqual(cards[0].seq, 1)
        XCTAssertEqual(cards[0].kind, "approval")
        XCTAssertEqual(cards[0].title, "部署")
        XCTAssertEqual(cards[0].labels, ["批准"])
        XCTAssertEqual(cards[0].profile, "default")
    }

    // ⑥ 卡行在面板里不给 决策/延期（与 Android decisionRowTakesAction 同口径）
    func testCardRowsTakeNoPanelAction() {
        var card = pendingItem("card-9")
        card.cardKind = "approval"
        XCTAssertFalse(decisionRowTakesAction(card), "卡在自己的聊天里回答，面板不给决策/延期")
        XCTAssertEqual(decisionRowLabel(card), "待审批")
        XCTAssertTrue(decisionRowTakesAction(pendingItem("D-1")))
        XCTAssertEqual(decisionRowLabel(decidedItem("D-2")), "已决策：批准")
    }
}
