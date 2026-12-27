import XCTest
import UserNotifications
@testable import HermesLink

/// M1 门禁：通知里的三个动作（回复 / 批准 / 拒绝）注册得对，且分派到**现成的**发送与
/// resolveCard 路径。
///
/// 两条纪律：
///  1. **不发任何真实通知** —— 一个真横幅会弹在 owner 屏幕上。类别构造是纯值对象，
///     测试只读 `Notifier.categories`，绝不碰 `UNUserNotificationCenter.current()`
///     （裸进程里碰它会抛 NSInternalInconsistencyException，见 `Notifier.available`）。
///  2. 分派用假实现断言参数：`reply` 的文本必须原样进发送路径，`approve/deny` 的
///     session_key 与 choice 必须原样进 resolveCard 路径。
@MainActor
final class NotificationActionTests: XCTestCase {

    /// 只记参数的假实现（没有任何网络、没有通知中心）。
    @MainActor
    final class FakeActing: NotificationActing {
        var opened: [ChatTarget] = []
        var replied: [(target: ChatTarget, text: String)] = []
        var resolved: [(target: ChatTarget, sessionKey: String, choice: String)] = []
        var replyResult = true
        var resolveResult = true

        func notificationOpen(_ target: ChatTarget) async {
            opened.append(target)
        }

        func notificationReply(_ target: ChatTarget, text: String) async -> Bool {
            replied.append((target, text))
            return replyResult
        }

        func notificationResolve(_ target: ChatTarget, sessionKey: String, choice: String) async -> Bool {
            resolved.append((target, sessionKey, choice))
            return resolveResult
        }
    }

    private func perform(_ plan: NotificationActionPlan,
                         _ fake: FakeActing) async -> Bool {
        await NotificationActionRouter(fake).perform(plan)
    }

    // MARK: - 1. 注册：三个 action 都在，reply 是输入框

    func testRegisteredCategoriesCarryReplyApproveDeny() {
        let cats = Notifier.categories
        XCTAssertEqual(Set(cats.map(\.identifier)),
                       [NotificationActionID.categoryMessage,
                        NotificationActionID.categoryApproval,
                        NotificationActionID.categoryApprovalDeny],
                       "注册的 category 必须正好是这三类（消息 / 审批 / 只拒绝）")

        // 三类合起来正好是三个 action：回复、批准、拒绝。
        let all = cats.flatMap(\.actions)
        XCTAssertEqual(Set(all.map(\.identifier)),
                       [NotificationActionID.reply, NotificationActionID.approve, NotificationActionID.deny])
        XCTAssertEqual(all.count, 4, "只拒绝的类别复用了 deny 这个 action（reply×1 + approve×1 + deny×2）")

        // 回复必须是文本输入 action，否则横幅上只有一颗按钮、没有输入框。
        let message = cats.first { $0.identifier == NotificationActionID.categoryMessage }
        XCTAssertEqual(message?.actions.count, 1)
        XCTAssertEqual(message?.actions.first?.identifier, NotificationActionID.reply)
        XCTAssertTrue(message?.actions.first is UNTextInputNotificationAction,
                      "reply 必须是 UNTextInputNotificationAction（否则拿不到用户输入的文本）")

        let approval = cats.first { $0.identifier == NotificationActionID.categoryApproval }
        XCTAssertEqual(Set(approval?.actions.map(\.identifier) ?? []),
                       [NotificationActionID.approve, NotificationActionID.deny])

        let denyOnly = cats.first { $0.identifier == NotificationActionID.categoryApprovalDeny }
        XCTAssertEqual(denyOnly?.actions.map(\.identifier), [NotificationActionID.deny],
                       "非只读审批只给拒绝：批准的前提是服务端 meta.readonly")
    }

    /// identifier 与网关/Android 的键能对上：session_key 就是我们放进 userInfo 的那个键，
    /// 也是 `/api/v1/approval` 的入参（`gw app.py` 的 approval 分支写的 `meta.session_key`）。
    func testApprovalUserInfoCarriesSessionKeyAndChoices() {
        let target = ChatTarget(node: "m1", profile: "default")
        let meta: [String: Any] = [
            "subkind": "exec",
            "session_key": "sess-abc123",
            "readonly": true,
            "actions": [["choice": "always", "label": "总是允许"],
                        ["choice": "once", "label": "仅本次"],
                        ["choice": "deny", "label": "拒绝", "style": "danger"]],
        ]
        let info = ApprovalNotice.userInfo(target: target, meta: meta)
        XCTAssertEqual(info[NotificationUserInfoKey.chatKey] as? String, "m1/default")
        XCTAssertEqual(info[NotificationUserInfoKey.node] as? String, "m1")
        XCTAssertEqual(info[NotificationUserInfoKey.profile] as? String, "default")
        XCTAssertEqual(info[NotificationUserInfoKey.sessionKey] as? String, "sess-abc123")
        XCTAssertEqual(info[NotificationUserInfoKey.approveChoice] as? String, "once",
                       "一键批准只提交最低权限那个选项（绝不 always）")
        XCTAssertEqual(info[NotificationUserInfoKey.denyChoice] as? String, "deny")
    }

    func testApprovalCategoryFollowsServerReadonly() {
        let base: [String: Any] = ["session_key": "s1",
                                   "actions": [["choice": "once", "label": "仅本次"]]]
        var readonly = base; readonly["readonly"] = true
        XCTAssertEqual(Notifier.categoryIdentifier(for: readonly), NotificationActionID.categoryApproval)

        var notReadonly = base; notReadonly["readonly"] = false
        XCTAssertEqual(Notifier.categoryIdentifier(for: notReadonly),
                       NotificationActionID.categoryApprovalDeny,
                       "非只读命令只能拒绝 —— 边界在网关（is_read_only 默认拒绝），客户端不自己判")

        XCTAssertEqual(Notifier.categoryIdentifier(for: ["actions": [["choice": "once"]]]),
                       NotificationActionID.categoryMessage,
                       "没有 session_key 的卡片不该带审批按钮（点了也落不到端点）")

        var resolved = readonly
        resolved["resolved_choice"] = "once"
        XCTAssertEqual(Notifier.categoryIdentifier(for: resolved),
                       NotificationActionID.categoryMessage,
                       "已经答过的卡不再给按钮，否则点了必然撞 409")
    }

    // MARK: - 2. 回复：文本进现有发送路径

    func testReplyDispatchesTrimmedTextToSend() async {
        let fake = FakeActing()
        let plan = NotificationActionPlan.make(action: NotificationActionID.reply,
                                               userInfo: [NotificationUserInfoKey.chatKey: "m1/default"],
                                               replyText: "  好的，继续  ")
        let ok = await perform(plan, fake)
        XCTAssertTrue(ok)
        XCTAssertEqual(fake.replied.count, 1)
        XCTAssertEqual(fake.replied.first?.target, ChatTarget(node: "m1", profile: "default"))
        XCTAssertEqual(fake.replied.first?.text, "好的，继续")
        XCTAssertTrue(fake.resolved.isEmpty)
        XCTAssertTrue(fake.opened.isEmpty)
    }

    func testReplyWithoutTextIsIgnored() async {
        let fake = FakeActing()
        let plan = NotificationActionPlan.make(action: NotificationActionID.reply,
                                               userInfo: [NotificationUserInfoKey.chatKey: "m1/default"],
                                               replyText: "   \n ")
        let ok = await perform(plan, fake)
        XCTAssertFalse(ok, "空回复不发送、也不清通知")
        XCTAssertTrue(fake.replied.isEmpty)
    }

    func testReplyFailureKeepsNotification() async {
        let fake = FakeActing()
        fake.replyResult = false          // 未知会话 / 未连接 → AppState 返回 false
        let plan = NotificationActionPlan.make(action: NotificationActionID.reply,
                                               userInfo: [NotificationUserInfoKey.chatKey: "m1/default"],
                                               replyText: "hi")
        let ok = await perform(plan, fake)
        XCTAssertFalse(ok, "没送出去就不能把横幅收掉 —— 否则用户以为已经回了")
    }

    // MARK: - 3. 批准 / 拒绝：session_key + choice 进 resolveCard 路径

    /// 从真实的 userInfo（投递时写的那份）一路走到分派，断言的是"用户点下去实际提交了什么"。
    func testApproveDispatchesSessionKeyAndLeastPrivilegeChoice() async {
        let target = ChatTarget(node: "m4", profile: "ops")
        let meta: [String: Any] = [
            "session_key": "sess-42",
            "readonly": true,
            "actions": [["choice": "always", "label": "总是"], ["choice": "once", "label": "仅本次"]],
        ]
        let info = ApprovalNotice.userInfo(target: target, meta: meta)
        let plan = NotificationActionPlan.make(action: NotificationActionID.approve,
                                               userInfo: info, replyText: nil)
        let fake = FakeActing()
        let ok = await perform(plan, fake)
        XCTAssertTrue(ok)
        XCTAssertEqual(fake.resolved.count, 1)
        XCTAssertEqual(fake.resolved.first?.sessionKey, "sess-42")
        XCTAssertEqual(fake.resolved.first?.choice, "once")
        XCTAssertEqual(fake.resolved.first?.target, target)
        XCTAssertTrue(fake.replied.isEmpty)
    }

    func testDenyDispatchesDenyChoice() async {
        let target = ChatTarget(node: "m4", profile: "ops")
        let meta: [String: Any] = [
            "session_key": "sess-42",
            "readonly": false,
            "actions": [["choice": "deny", "label": "拒绝", "style": "danger"]],
        ]
        let info = ApprovalNotice.userInfo(target: target, meta: meta)
        let plan = NotificationActionPlan.make(action: NotificationActionID.deny,
                                               userInfo: info, replyText: nil)
        let fake = FakeActing()
        let ok = await perform(plan, fake)
        XCTAssertTrue(ok)
        XCTAssertEqual(fake.resolved.first?.sessionKey, "sess-42")
        XCTAssertEqual(fake.resolved.first?.choice, "deny")
    }

    func testApproveWithoutStoredChoiceFallsBackToOnce() async {
        // userInfo 里没有 approve_choice（老通知/手工构造）时，也只能提交 once —— 绝不 always。
        let info: [AnyHashable: Any] = [
            NotificationUserInfoKey.chatKey: "m1/default",
            NotificationUserInfoKey.sessionKey: "sess-9",
        ]
        let plan = NotificationActionPlan.make(action: NotificationActionID.approve,
                                               userInfo: info, replyText: nil)
        XCTAssertEqual(plan, .resolve(ChatTarget(node: "m1", profile: "default"),
                                      sessionKey: "sess-9", choice: "once"))
    }

    func testApproveWithoutSessionKeyIsIgnored() async {
        let fake = FakeActing()
        let plan = NotificationActionPlan.make(action: NotificationActionID.approve,
                                               userInfo: [NotificationUserInfoKey.chatKey: "m1/default"],
                                               replyText: nil)
        let ok = await perform(plan, fake)
        XCTAssertFalse(ok)
        XCTAssertTrue(fake.resolved.isEmpty)
        XCTAssertEqual(plan, .ignored("no session key"))
    }

    func testResolveFailureKeepsNotification() async {
        let fake = FakeActing()
        fake.resolveResult = false        // 网关 409 / 节点离线：横幅留着，用户能进 App 再批
        let plan = NotificationActionPlan.make(
            action: NotificationActionID.approve,
            userInfo: [NotificationUserInfoKey.chatKey: "m1/default",
                       NotificationUserInfoKey.sessionKey: "s1",
                       NotificationUserInfoKey.approveChoice: "once"],
            replyText: nil)
        let ok = await perform(plan, fake)
        XCTAssertFalse(ok)
        XCTAssertEqual(fake.resolved.count, 1, "失败也要走到端点（只是不清通知），否则原因只剩日志")
    }

    // MARK: - 4. 点横幅本体 / 划掉 / 未知 action

    func testDefaultActionOpensTheChat() async {
        let fake = FakeActing()
        let plan = NotificationActionPlan.make(action: NotificationActionPlan.systemDefault,
                                               userInfo: [NotificationUserInfoKey.chatKey: "node-3/default"],
                                               replyText: nil)
        let ok = await perform(plan, fake)
        XCTAssertTrue(ok)
        XCTAssertEqual(fake.opened, [ChatTarget(node: "node-3", profile: "default")])
        XCTAssertTrue(fake.replied.isEmpty)
    }

    func testDismissAndUnknownActionsDoNothing() async {
        let fake = FakeActing()
        let dismiss = NotificationActionPlan.make(action: NotificationActionPlan.systemDismiss,
                                                  userInfo: [NotificationUserInfoKey.chatKey: "m1/default"],
                                                  replyText: nil)
        XCTAssertEqual(dismiss, .ignored("dismissed"))
        let dismissedHandled = await perform(dismiss, fake)
        XCTAssertFalse(dismissedHandled)

        let unknown = NotificationActionPlan.make(action: "com.example.nope",
                                                  userInfo: [NotificationUserInfoKey.chatKey: "m1/default"],
                                                  replyText: nil)
        let unknownHandled = await perform(unknown, fake)
        XCTAssertFalse(unknownHandled)
        XCTAssertTrue(fake.opened.isEmpty)
        XCTAssertTrue(fake.replied.isEmpty)
        XCTAssertTrue(fake.resolved.isEmpty)
    }

    /// 没有 node/profile 字段时退回解析 "node/profile"（老通知只有 key 这个键）。
    func testTargetFallsBackToChatKey() {
        XCTAssertEqual(ChatTarget.parse(key: "m1/default"), ChatTarget(node: "m1", profile: "default"))
        XCTAssertEqual(ChatTarget.parse(key: "default"), ChatTarget(node: "", profile: "default"))
        XCTAssertNil(ChatTarget.parse(key: ""))
        XCTAssertNil(ChatTarget.parse(key: "m1/"))
        XCTAssertEqual(ChatTarget(node: "m1", profile: "default").key, "m1/default")
        XCTAssertEqual(ChatTarget(node: "", profile: "default").key, "default")
    }
}
