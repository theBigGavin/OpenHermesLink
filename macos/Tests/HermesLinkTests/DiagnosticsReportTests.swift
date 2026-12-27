import XCTest
@testable import HermesLink
/// 结构化诊断上报（M-3）：请求体字段与 kind 与 Android 逐字对齐。离线只断言组装结果。
final class DiagnosticsReportTests: XCTestCase {
    func testChatLoadBodyFieldsAndKind() {
        let body = DiagnosticsReport.chatLoadBody(
            node: "node-1", profile: "default", appVersion: "0.7.26", appBuild: 329,
            firstPaintMs: 12, rows: 200, cachedRows: 180, renderTotal: 210, renderUnchanged: 0)
        XCTAssertEqual(Set(body.keys), ["kind", "node", "profile", "app_version", "app_build", "payload"])
        XCTAssertEqual(body["kind"] as? String, "chat.load")
        XCTAssertEqual(DiagnosticsReport.kindChatLoad, "chat.load")
        XCTAssertEqual([body["node"] as? String, body["profile"] as? String], ["node-1", "default"])
        XCTAssertEqual(body["app_version"] as? String, "0.7.26")
        XCTAssertEqual(body["app_build"] as? Int, 329)
        guard let p = body["payload"] as? [String: Any] else { return XCTFail("no payload") }
        XCTAssertEqual(Set(p.keys), ["firstPaintMs", "rows", "cachedRows", "renderTotal", "renderUnchanged"])
        XCTAssertEqual(p["firstPaintMs"] as? Int64, 12)
        XCTAssertEqual([p["rows"] as? Int, p["cachedRows"] as? Int], [200, 180])
    }
    func testRenderAnomalyBodyFieldsAndKind() {
        let body = DiagnosticsReport.renderAnomalyBody(
            node: "n", profile: "p", appVersion: "0.7.26", appBuild: 329,
            reason: "chat.load", renderTotal: 410, renderUnchanged: 5)
        XCTAssertEqual(body["kind"] as? String, "render.anomaly")
        XCTAssertEqual(DiagnosticsReport.kindRenderAnomaly, "render.anomaly")
        guard let p = body["payload"] as? [String: Any] else { return XCTFail("no payload") }
        XCTAssertEqual(Set(p.keys), ["reason", "renderTotal", "renderUnchanged"])
        XCTAssertEqual(p["reason"] as? String, "chat.load")
        XCTAssertEqual([p["renderTotal"] as? Int, p["renderUnchanged"] as? Int], [410, 5])
    }
    /// 与 Android 同一判据：无变化重排或整表多排一遍即异常；行数 0 时下界按 1 算。
    func testAnomalyJudgement() {
        XCTAssertFalse(DiagnosticsReport.isAnomaly(rows: 200, renderTotal: 210, renderUnchanged: 0))
        XCTAssertTrue(DiagnosticsReport.isAnomaly(rows: 200, renderTotal: 210, renderUnchanged: 1))
        XCTAssertTrue(DiagnosticsReport.isAnomaly(rows: 200, renderTotal: 500, renderUnchanged: 0))
        XCTAssertFalse(DiagnosticsReport.isAnomaly(rows: 0, renderTotal: 2, renderUnchanged: 0))
    }
    /// 渲染计数：同批行再计一次 → 无变化量为行数（与 Android BubbleRenderProbe 同义）。
    func testRenderProbeCounts() {
        RenderProbe.reset()
        let rows = (0..<3).map { i in
            Msg(seq: Int64(i), msgId: "m\(i)", direction: "node", text: "t", kind: "message",
                at: nil, node: "n", profile: "p", mediaUrl: nil, replyTo: nil, resolvedChoice: nil)
        }
        RenderProbe.record(rows: rows); RenderProbe.record(rows: rows)
        XCTAssertEqual(RenderProbe.totals().total, 6)
        XCTAssertEqual(RenderProbe.totals().unchanged, 3)
        RenderProbe.reset()
    }
}
