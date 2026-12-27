import XCTest
@testable import HermesLink

/// L1（本地库）必须能独立撑起首屏：断网打开已读过的会话也要有内容。
///
/// 这条测试替代"手工拔网线"：把 HistoryStore 指到临时库，persist 一批消息，
/// 然后只调 loadAll（**不碰任何 API**）—— 它必须把同样的消息交回来。
final class HistoryStoreTest: XCTestCase {

    private var path: String!
    private var store: MessageStore!

    override func setUpWithError() throws {
        path = NSTemporaryDirectory() + "hist-\(UUID().uuidString).sqlite"
        store = try MessageStore(path: path)
        // 关掉一次性迁移：空库第一次 loadAll 会把真实的 threads.json 导进来
        // （这就是上一版用例读到 26 行真实消息的原因）。迁移本身另有覆盖，不在这里考。
        try store.setKV("migrated", 1)
    }

    override func tearDownWithError() throws {
        store = nil
        try? FileManager.default.removeItem(atPath: path)
    }

    private func msg(_ seq: Int64, _ text: String) -> Msg {
        Msg(seq: seq, msgId: "id-\(seq)", direction: seq % 2 == 0 ? "app" : "node",
            text: text, kind: "message", at: "2026-10-31T10:00:0\(seq % 10)+00:00",
            node: "m1", profile: "default", mediaUrl: nil, replyTo: nil,
            attachments: [], resolvedChoice: nil, deleted: false, metaJson: nil,
            atDate: Date(timeIntervalSince1970: 1_790_000_000 + Double(seq)))
    }

    func testPersistThenLoadAllWithoutNetwork() throws {
        let rows = [msg(1, "一"), msg(2, "二"), msg(3, "三")]
        HistoryStore.persist(cursor: 3, threads: ["m1/default": rows], reads: ["m1/default": 2], store: store)

        // 只读本地，不构造任何 API —— 这就是"断网打开"的等价条件。
        let (cursor, threads, reads) = HistoryStore.loadAll(store: store)
        XCTAssertEqual(cursor, 3)
        let loaded = try XCTUnwrap(threads["m1/default"])
        XCTAssertEqual(loaded.map(\.seq), [1, 2, 3])
        XCTAssertEqual(loaded.map(\.text), ["一", "二", "三"])
        XCTAssertEqual(loaded.first?.atDate, rows.first?.atDate)   // 日期不丢，分组才对
        XCTAssertEqual(reads["m1/default"], 2)
    }

    func testUpsertOverwritesMutableFieldsOnReload() throws {
        HistoryStore.persist(cursor: 1, threads: ["m1/default": [msg(1, "原文")]], reads: [:], store: store)

        var edited = msg(1, "改过")
        edited.deleted = true
        HistoryStore.persist(cursor: 1, threads: ["m1/default": [edited]], reads: [:], store: store)

        let (_, threads, _) = HistoryStore.loadAll(store: store)
        let loaded = try XCTUnwrap(threads["m1/default"])
        XCTAssertEqual(loaded.count, 1)            // 同一 seq 不新增行
        XCTAssertEqual(loaded.first?.text, "改过")
        XCTAssertEqual(loaded.first?.deleted, true)
    }

    func testTrimKeepsPageSizedHistory() throws {
        let many = (1...50).map { msg(Int64($0), "m\($0)") }
        HistoryStore.persist(cursor: 50, threads: ["m1/default": many], reads: [:], store: store)
        HistoryStore.persist(cursor: 50, threads: ["m1/default": many], reads: [:], store: store)
        let (_, threads, _) = HistoryStore.loadAll(store: store)
        XCTAssertEqual(threads["m1/default"]?.count, 50)
        XCTAssertEqual(threads["m1/default"]?.last?.seq, 50)
    }
}
