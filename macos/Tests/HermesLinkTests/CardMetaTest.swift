import XCTest
@testable import HermesLink

/// 卡片 meta 的解析规则（与 Android `ApprovalCards.kt` 的读法一致）：
/// subkind 决定渲染哪一宫；actions 里的 choice/label 才是按钮；没有 actions 时退回四个标准选项。
final class CardMetaTest: XCTestCase {

    private func msg(_ meta: [String: Any], kind: String = "card") -> Msg {
        let json = try! String(data: JSONSerialization.data(withJSONObject: meta), encoding: .utf8)!
        return Msg(seq: 1, msgId: "m", direction: "node", text: "t", kind: kind,
                   at: ISO8601DateFormatter().string(from: Date()),
                   node: "n", profile: "p", mediaUrl: nil, metaJson: json)
    }

    func testMetaRoundTrips() {
        let m = msg(["subkind": "model", "payload": ["current_model": "x"]])
        XCTAssertEqual(m.meta?["subkind"] as? String, "model")
    }

    func testEmptyMetaIsNil() {
        XCTAssertNil(GatewayAPI.jsonString(nil))
        XCTAssertNil(GatewayAPI.jsonString([String: Any]()))
    }

    func testApprovalWithoutSubkindIsExec() {
        let m = msg(["command": "ls"], kind: "approval")
        XCTAssertEqual(m.kind, "approval")
        XCTAssertNil(m.meta?["subkind"])
    }
}
