import XCTest
@testable import HermesLink

/// M-442 收藏夹会话·两端 UI（macOS 侧纯逻辑）。口径与网关侧 M-441 一致：
/// 收藏夹是一个真的 `(node, profile)` 行，但 node 是合成的，永远不是一台机器。
/// 这一层断言三件事：解析出 `favorites`/`title`、列表恒可见且恒最前、显示名用 owner 标题。
final class FavoritesSessionTests: XCTestCase {

    private func row(_ extra: [String: Any]) -> [String: Any] {
        var r: [String: Any] = ["node_id": "n", "profile": "default"]
        r.merge(extra) { _, new in new }
        return r
    }

    private func contact(_ profile: String, node: String = "n", lastSeq: Int64 = 1,
                         favorites: Bool = false, title: String? = nil) -> Contact {
        Contact(node: node, profile: profile, preview: "", lastSeq: lastSeq, readSeq: 0,
                title: title, favorites: favorites)
    }

    // ① 解析：网关的 `favorites` 与 `title` 逐项落到 Contact（普通行恒 false / nil）。
    func testParserReadsFavoritesAndTitle() {
        let fav = ContactsParser.contact(from: row([
            "node_id": "_favorites", "profile": "favorites",
            "title": "收藏夹", "favorites": true, "last_seq": 0,
        ]))
        XCTAssertEqual(fav?.favorites, true)
        XCTAssertEqual(fav?.title, "收藏夹")
        XCTAssertEqual(fav?.displayTitle, "收藏夹")

        let plain = ContactsParser.contact(from: row([:]))
        XCTAssertEqual(plain?.favorites, false)
        XCTAssertNil(plain?.title)
        XCTAssertEqual(plain?.displayTitle, "n · default")
    }

    // ② 排序：收藏夹恒最前，凌驾于用户置顶之上，且不写 pin。
    func testFavoritesSortsAboveUserPins() {
        let a = contact("a"); let b = contact("b")
        let fav = contact("favorites", node: "_favorites", lastSeq: 0, favorites: true, title: "收藏夹")
        let ordered = ConversationOrder.arrange([a, b, fav], pinned: [a.id])
        XCTAssertEqual(ordered.map(\.profile), ["favorites", "a", "b"])
    }

    // 没有收藏夹时，旧排序语义逐字不变（回归）。
    func testWithoutFavoritesOrderingUnchanged() {
        let a = contact("a"); let b = contact("b")
        XCTAssertEqual(ConversationOrder.arrange([a, b], pinned: []).map(\.profile), ["a", "b"])
    }

    // ③ 空收藏夹（无历史）也是合法行：`lastSeq == 0` 不该把它从列表逻辑里抹掉。
    func testEmptyFavoritesIsStillAValidRow() {
        let fav = contact("favorites", node: "_favorites", lastSeq: 0, favorites: true, title: "收藏夹")
        XCTAssertEqual(fav.unread, 0)
        XCTAssertEqual(fav.displayTitle, "收藏夹")
    }
}
