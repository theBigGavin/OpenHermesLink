import XCTest
@testable import HermesLink

/// M-423：mac 端「当前使用的模型」链路（`runtime.get` → `op=runtime` → 徽标）的离线判据。
///
/// 三件必须能红的事（修前 macos/ 里 `runtime.get` / `op=runtime` 一条都没有 → 这些用例编译/断言即红）：
///   ① 打开会话时**确实发出** `runtime.get`（观测传输口收到的帧，不建真 socket）；
///   ② 收到 `op=runtime` 帧后，model/provider 落进**按 (node,profile) 分键**的状态，并能被 UI 解析；
///   ③ 取不到时说「未知」，**不拿**节点配置的默认模型冒充当前模型。
///
/// 判据驱动用假传输口（同 `NotificationActionTests` 的 `FakeActing` 手法），只记参数、无网络。

/// 只记收到的 `runtime.get` 帧（没有 socket、没有网关）。
final class FakeRuntimeTransport: RuntimeFrameTransport {
    private(set) var sent: [String] = []
    func sendRuntimeGet(_ json: String) { sent.append(json) }
}

@MainActor
final class RuntimeModelTests: XCTestCase {

    private func contact(_ node: String, _ profile: String) -> Contact {
        Contact(node: node, profile: profile, preview: "", lastSeq: 0, readSeq: 0, lastMessageAt: nil)
    }

    private func runtimeFrame(node: String, profile: String, model: String,
                              provider: String = "", baseUrl: String = "") -> [String: Any] {
        ["op": "runtime", "node": node, "profile": profile,
         "model": model, "provider": provider, "base_url": baseUrl]
    }

    private func cardMessage(currentModel: String, currentProvider: String) -> Msg {
        let meta: [String: Any] = ["subkind": "model",
                                   "payload": ["current_model": currentModel,
                                               "current_provider": currentProvider]]
        let json = String(data: try! JSONSerialization.data(withJSONObject: meta), encoding: .utf8)!
        return Msg(seq: 1, msgId: "card-1", direction: "node", text: "t", kind: "card",
                   at: nil, node: "m1", profile: "default", mediaUrl: nil, metaJson: json)
    }

    // MARK: - ① 请求帧形状 + 打开会话即发出

    func testRuntimeGetFrameShape() {
        let f = RuntimeGet.frame(node: "m1", profile: "default")
        XCTAssertEqual(f?["op"] as? String, "runtime.get")
        XCTAssertEqual(f?["node"] as? String, "m1")
        XCTAssertEqual(f?["profile"] as? String, "default")
        // node/profile 任一为空就不发（网关也会拒）。
        XCTAssertNil(RuntimeGet.frame(node: "", profile: "default"))
        XCTAssertNil(RuntimeGet.frame(node: "m1", profile: ""))
        XCTAssertNil(RuntimeGet.json(node: "", profile: ""))
    }

    func testOpeningSessionSendsRuntimeGet() async {
        let state = AppState()
        let transport = FakeRuntimeTransport()
        state.frameTransport = transport

        await state.open(contact("m1", "default"))

        XCTAssertEqual(transport.sent.count, 1, "打开会话必须发一次 runtime.get")
        let obj = (try? JSONSerialization.jsonObject(with: Data(transport.sent[0].utf8))) as? [String: Any]
        XCTAssertEqual(obj?["op"] as? String, "runtime.get")
        XCTAssertEqual(obj?["node"] as? String, "m1")
        XCTAssertEqual(obj?["profile"] as? String, "default")
        XCTAssertEqual(state.runtimePullLog, ["m1/default"], "台账要能读出'问过哪一个会话'")
    }

    /// 订阅集合变化 → 当前会话重问一次（Android A-285 的「开着的会话要能重问」语义）。
    func testRepullOnSubscriptionRevision() async {
        let state = AppState()
        let transport = FakeRuntimeTransport()
        state.frameTransport = transport
        // `repullRuntimeForSelected` 从联系人里解析当前会话；选中前先把它放进联系人表。
        let c = contact("m4", "ops")
        state.contacts = [c]
        await state.open(c)
        XCTAssertEqual(transport.sent.count, 1)

        // 链路把订阅集合变了（hello/subscribe 发出）→ 当前会话再问一次。
        state.repullRuntimeForSelected()
        XCTAssertEqual(transport.sent.count, 2, "开着的会话要能在订阅变化后重问")
        XCTAssertEqual(state.runtimePullLog, ["m4/ops", "m4/ops"])
    }

    // MARK: - ② op=runtime 落状态 + UI 解析

    func testRuntimeFrameUpdatesStateAndResolves() {
        let state = AppState()
        state.handle(runtimeFrame(node: "m1", profile: "default",
                                  model: "deepseek-v4.1-flash", provider: "cloudai",
                                  baseUrl: "https://api.example/v1"))

        let stored = state.runtimeModels["m1/default"]
        XCTAssertEqual(stored?.model, "deepseek-v4.1-flash")
        XCTAssertEqual(stored?.provider, "cloudai")

        let resolved = CurrentModelResolver.resolve(runtime: stored, rows: [])
        XCTAssertEqual(resolved?.model, "deepseek-v4.1-flash")
        XCTAssertEqual(resolved?.provider, "cloudai")
        XCTAssertEqual(ModelBadge.label(runtime: stored, rows: []), "deepseek-v4.1-flash · cloudai")
    }

    /// 键必须是 (node, profile)：五台节点都有 `default`，裸 profile 会让两台互相覆盖。
    func testRuntimeKeyedByNodeProfile() {
        let state = AppState()
        state.handle(runtimeFrame(node: "m1", profile: "default", model: "model-m1"))
        state.handle(runtimeFrame(node: "m4", profile: "default", model: "model-m4"))
        XCTAssertEqual(state.runtimeModels["m1/default"]?.model, "model-m1")
        XCTAssertEqual(state.runtimeModels["m4/default"]?.model, "model-m4")
    }

    /// 缺 model 的 runtime 帧是无效回答：不许写状态（否则徽标会显示空/错值）。
    func testIncompleteRuntimeFrameIgnored() {
        let state = AppState()
        state.handle(runtimeFrame(node: "m1", profile: "default", model: ""))
        XCTAssertNil(state.runtimeModels["m1/default"])
        // node/profile 也缺 → 同样不写。
        state.handle(["op": "runtime", "model": "x"])
        XCTAssertTrue(state.runtimeModels.isEmpty)
    }

    // MARK: - ③ 取不到说「未知」，不拿默认冒充

    func testUnknownWhenNoRuntimeAndNoCard() {
        let resolved = CurrentModelResolver.resolve(runtime: nil, rows: [])
        XCTAssertNil(resolved, "两个源都没有就是 nil，不许编一个默认模型")
        XCTAssertEqual(ModelBadge.label(runtime: nil, rows: []), "模型未知")
    }

    /// 冷启动 / 旧插件没有 runtime 帧时，退回 `/model` 卡片里的 current_model（唯一合法退路）。
    func testCardFallbackWhenNoRuntime() {
        let rows = [cardMessage(currentModel: "claude-sonnet-4", currentProvider: "anthropic")]
        let resolved = CurrentModelResolver.resolve(runtime: nil, rows: rows)
        XCTAssertEqual(resolved?.model, "claude-sonnet-4")
        XCTAssertEqual(resolved?.provider, "anthropic")
    }

    /// runtime 优先于卡片：卡片是生成那一刻的快照，runtime 才是会话此刻的模型。
    func testRuntimeOverridesCard() {
        let rows = [cardMessage(currentModel: "old-model", currentProvider: "old")]
        let live = RuntimeModel(model: "new-model", provider: "new", baseUrl: "")
        let resolved = CurrentModelResolver.resolve(runtime: live, rows: rows)
        XCTAssertEqual(resolved?.model, "new-model")
        XCTAssertEqual(resolved?.provider, "new")
    }
}
