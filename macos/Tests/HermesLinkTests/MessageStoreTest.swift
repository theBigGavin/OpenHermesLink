import XCTest
@testable import HermesLink

/// 存储层的契约测试：这些行为是两端共用的（见 docs/HISTORY-STORE.md），
/// 改 upsert / 分页 / 裁剪的语义时必须先让这里红。
final class MessageStoreTest: XCTestCase {

    private var path: String!
    private var store: MessageStore!

    override func setUpWithError() throws {
        path = NSTemporaryDirectory() + "msgs-\(UUID().uuidString).sqlite"
        store = try MessageStore(path: path)
    }

    override func tearDownWithError() throws {
        store = nil
        try? FileManager.default.removeItem(atPath: path)
    }

    private func row(_ seq: Int64, text: String = "m", delivered: Int64? = nil) -> MessageStore.Row {
        var r = MessageStore.Row()
        r.node = "m1"; r.profile = "default"; r.seq = seq
        r.direction = seq % 2 == 0 ? "app" : "node"
        r.text = text; r.kind = "message"; r.createdAtMs = seq * 1000
        r.deliveredAt = delivered
        return r
    }

    func testUpsertIsIdempotentAndUpdatesMutableColumns() throws {
        try store.upsert([row(1), row(2), row(3)])
        XCTAssertEqual(try store.count(node: "m1", profile: "default"), 3)

        // 同 seq 再来一次（回执变化），行数不变、字段更新 —— 这是"对账可以随便重放"的前提。
        try store.upsert([row(3, text: "m3-edit", delivered: 999)])
        XCTAssertEqual(try store.count(node: "m1", profile: "default"), 3)
        let page = try store.page(node: "m1", profile: "default")
        XCTAssertEqual(page.last?.text, "m3-edit")
        XCTAssertEqual(page.last?.deliveredAt, 999)
    }

    func testPageReturnsAscendingAndHonoursBefore() throws {
        try store.upsert((1...10).map { row(Int64($0)) })
        let newest = try store.page(node: "m1", profile: "default", limit: 4)
        XCTAssertEqual(newest.map(\.seq), [7, 8, 9, 10])
        let older = try store.page(node: "m1", profile: "default", before: 7, limit: 4)
        XCTAssertEqual(older.map(\.seq), [3, 4, 5, 6])
    }

    func testTrimKeepsTheNewestRows() throws {
        try store.upsert((1...10).map { row(Int64($0)) })
        try store.trim(node: "m1", profile: "default", keep: 4)
        let left = try store.page(node: "m1", profile: "default", limit: 100)
        XCTAssertEqual(left.map(\.seq), [7, 8, 9, 10])
    }

    func testKVSurvivesReopen() throws {
        try store.setKV("cursor", 4242)
        store = nil
        let again = try MessageStore(path: path)
        XCTAssertEqual(try again.kv("cursor"), 4242)
        store = again
    }
}
