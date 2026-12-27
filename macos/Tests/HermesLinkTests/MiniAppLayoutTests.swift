import XCTest
@testable import HermesLink

final class MiniAppLayoutTests: XCTestCase {

    private func app(_ slug: String, node: String = "n1", title: String? = nil) -> MiniApp {
        MiniApp(slug: slug, title: title ?? slug, url: "https://\(slug).example.com",
                node: node, icon: "", runtime: "web", publicUrl: "")
    }

    private func tempFile() -> URL {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        addTeardownBlock {
            try? FileManager.default.removeItem(at: dir)
        }
        return dir.appendingPathComponent("miniapp-layout.json")
    }

    func testDefaultLayoutFollowsManifestOrderAndHasNoHiddenEntries() {
        let layout = MiniAppLayout()
        let manifest = [app("b"), app("a"), app("c")]

        XCTAssertTrue(layout.hidden.isEmpty)
        XCTAssertEqual(layout.merge(manifest: manifest).map(\.slug), ["b", "a", "c"])
    }

    func testReorderChangesVisibleOrderAndPersists() {
        let store = MiniAppLayoutStore(file: tempFile())
        var layout = MiniAppLayout()
        let manifest = [app("a"), app("b"), app("c")]

        layout.reorder(visible: manifest, fromKey: "n1/a", toKey: "n1/c")
        store.save(layout, account: "n1/default")

        let loaded = store.load(account: "n1/default")
        XCTAssertEqual(layout.order, ["n1/b", "n1/c", "n1/a"])
        XCTAssertEqual(loaded.merge(manifest: manifest).map(\.slug), ["b", "c", "a"])
    }

    func testHideMovesEntryToHiddenAndRemovesItFromVisibleList() {
        var layout = MiniAppLayout()
        let manifest = [app("a"), app("b"), app("c")]

        layout.setOrder(["n1/a", "n1/b", "n1/c"])
        layout.hide(key: "n1/b")

        XCTAssertTrue(layout.hidden.contains("n1/b"))
        XCTAssertEqual(layout.merge(manifest: manifest).map(\.slug), ["a", "c"])
        XCTAssertEqual(layout.hiddenApps(manifest: manifest).map(\.slug), ["b"])
    }

    func testRestoreReturnsToOriginalIndexWhenItIsStillFree() {
        var layout = MiniAppLayout()
        let manifest = [app("a"), app("b"), app("c")]

        layout.setOrder(["n1/a", "n1/b", "n1/c"])
        layout.hide(key: "n1/b")

        XCTAssertEqual(layout.restore(key: "n1/b"), .original(index: 1))
        XCTAssertFalse(layout.hidden.contains("n1/b"))
        XCTAssertEqual(layout.merge(manifest: manifest).map(\.slug), ["a", "b", "c"])
    }

    func testRestoreAppendsWhenOriginalIndexWasTakenByReorder() {
        var layout = MiniAppLayout()
        let manifest = [app("a"), app("b"), app("c")]

        layout.setOrder(["n1/a", "n1/b", "n1/c"])
        layout.hide(key: "n1/b")
        layout.reorder(visible: [app("a"), app("c")], fromKey: "n1/a", toKey: "n1/c")

        XCTAssertEqual(layout.restore(key: "n1/b"), .appended(index: 2))
        XCTAssertEqual(layout.order, ["n1/c", "n1/a", "n1/b"])
        XCTAssertEqual(layout.merge(manifest: manifest).map(\.slug), ["c", "a", "b"])
    }

    func testRestoreAppendsWhenRecordedIndexExceedsCurrentOrder() {
        var layout = MiniAppLayout()
        let manifest = [app("a"), app("b"), app("c")]

        layout.setOrder(["n1/a", "n1/b", "n1/c"])
        layout.hide(key: "n1/c")
        layout.setOrder(["n1/a"])

        XCTAssertEqual(layout.restore(key: "n1/c"), .appended(index: 1))
        XCTAssertEqual(layout.order, ["n1/a", "n1/c"])
        XCTAssertEqual(layout.merge(manifest: manifest).map(\.slug), ["a", "c", "b"])
    }

    func testLayoutJSONRoundTrip() throws {
        var layout = MiniAppLayout()
        layout.setOrder(["n1/a", "n1/b"])
        layout.hide(key: "n1/b")
        _ = layout.addCustom(title: "Local", url: "example.com")

        let data = try JSONEncoder().encode(layout)
        let decoded = try JSONDecoder().decode(MiniAppLayout.self, from: data)

        XCTAssertEqual(decoded, layout)
        XCTAssertEqual(decoded.order, layout.order)
        XCTAssertEqual(decoded.hidden, layout.hidden)
        XCTAssertEqual(decoded.custom, layout.custom)
    }

    func testDifferentNodeAndProfileLayoutsAreIndependent() {
        let store = MiniAppLayoutStore(file: tempFile())

        var first = MiniAppLayout()
        first.setOrder(["nodeA/a", "nodeA/b"])
        first.hide(key: "nodeA/b")
        store.save(first, account: "nodeA/default")

        var second = MiniAppLayout()
        second.setOrder(["nodeB/a"])
        store.save(second, account: "nodeB/other")

        let reloadedFirst = store.load(account: "nodeA/default")
        let reloadedSecond = store.load(account: "nodeB/other")

        XCTAssertEqual(reloadedFirst.order, ["nodeA/a", "nodeA/b"])
        XCTAssertEqual(reloadedFirst.hidden, Set(["nodeA/b"]))
        XCTAssertEqual(reloadedSecond.order, ["nodeB/a"])
        XCTAssertTrue(reloadedSecond.hidden.isEmpty)
        XCTAssertNotEqual(reloadedFirst, reloadedSecond)
    }
}
