import XCTest
@testable import HermesLink
/// 离线快照（M-3）：存取往返（含字段缺省）、字段集合固定、年龄标签。全部离线（写临时目录）。
final class ProfileSnapshotTests: XCTestCase {
    private func sample() -> SessionDetailData {
        SessionDetailData(
            node: "node-1", profile: "default", online: true, lastSeen: "2026-11-13T09:00:00.123456+00:00",
            lastSeq: 120, readSeq: 110, handoffState: "pending",
            providers: [ModelProvider(slug: "cloudai", label: "CloudAI", models: ["smart-auto", "fast"]),
                        ModelProvider(slug: "local", label: "", models: ["deepseek-flash"])],
            modelFetchedAt: 1_794_513_797,
            versions: ComponentVersions(hermes: "0.22.0", plugin: "0.7.0+abc12345", pluginExpected: "0.7.0+abc12345"),
            attachmentCounts: ["image": 85, "video": 0, "document": 59, "archive": 2])
    }
    private func tempDir() -> URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("hl-snap-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }
    // ① 存取往返：页面字段逐项回来（含 savedAtMs）
    func testSaveLoadRoundTrip() {
        let dir = tempDir(); defer { try? FileManager.default.removeItem(at: dir) }
        XCTAssertTrue(ProfileSnapshot.save(sample(), dir: dir, savedAtMs: 1_700_000_000_000))
        guard let loaded = ProfileSnapshot.load(node: "node-1", profile: "default", dir: dir)
        else { return XCTFail("快照没读回来") }
        XCTAssertEqual(loaded.savedAtMs, 1_700_000_000_000)
        let d = loaded.detail
        XCTAssertEqual([d.node, d.profile], ["node-1", "default"]); XCTAssertTrue(d.online)
        XCTAssertEqual(d.lastSeen, "2026-11-13T09:00:00.123456+00:00")
        XCTAssertEqual([d.lastSeq, d.readSeq, d.modelFetchedAt ?? 0], [120, 110, 1_794_513_797])
        XCTAssertEqual([d.count("image"), d.count("video"), d.count("document"), d.count("archive")], [85, 0, 59, 2])
        XCTAssertEqual(d.versions.hermes, "0.22.0")
        XCTAssertEqual(d.providers.map(\.display), ["CloudAI", "local"])
        XCTAssertEqual(d.providers[0].models, ["smart-auto", "fast"])
    }
    // ③ 字段集合固定：写入的键就是 Android 那一套
    func testPayloadKeysAreFixed() {
        let obj = ProfileSnapshot.payload(sample(), savedAtMs: 42)
        XCTAssertEqual(Set(obj.keys), ["node", "profile", "online", "last_seen", "last_seq", "read_seq",
                                       "model_fetched_at", "providers", "attachments", "ver_hermes",
                                       "ver_plugin", "ver_plugin_expected", "saved_at_ms"])
        XCTAssertEqual(Set(((obj["attachments"] as? [String: Any]) ?? [:]).keys),
                       ["image", "video", "document", "archive"])
    }
    // ② 字段缺省：只有 node/profile 的旧快照按缺省处理，不解析成半张空卡
    func testMissingFieldsDefaultNotNil() {
        guard let (d, savedAt) = ProfileSnapshot.detail(from: ["node": "n", "profile": "p"], node: "n", profile: "p")
        else { return XCTFail("缺字段不应让整卡读不出") }
        XCTAssertEqual(savedAt, 0)
        XCTAssertFalse(d.online); XCTAssertNil(d.lastSeen); XCTAssertNil(d.modelFetchedAt)
        XCTAssertEqual([d.lastSeq, d.readSeq], [0, 0]); XCTAssertTrue(d.providers.isEmpty)
        XCTAssertEqual(d.attachmentTotal, 0)
    }
    func testAgeLabelAndMissingFile() {
        let now: Int64 = 1_700_000_000_000
        XCTAssertEqual(ProfileSnapshot.ageLabel(savedAtMs: now - 5_000, nowMs: now), "快照 · 刚刚")
        XCTAssertEqual(ProfileSnapshot.ageLabel(savedAtMs: now - 3 * 60_000, nowMs: now), "快照 · 3 分钟前")
        XCTAssertEqual(ProfileSnapshot.ageLabel(savedAtMs: now - 3 * 3_600_000, nowMs: now), "快照 · 3 小时前")
        XCTAssertNil(ProfileSnapshot.load(node: "nope", profile: "none", dir: tempDir()))
    }
}
