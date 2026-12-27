import XCTest
import CoreGraphics
@testable import HermesLink

// #367/#368 的纯逻辑 + #369 缓存命中不打网关。先红：引用修前不存在的类型 → 编译即红。
final class ImageMediaCacheTests: XCTestCase {
    private func att(_ n: String) -> Attachment { Attachment(mediaId: n, name: n) }
    private final class Box: @unchecked Sendable { var hits = 0; var now = Date(timeIntervalSince1970: 0) }
    private func root() -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("hl-media-\(UUID().uuidString)", isDirectory: true)
    }
    /// 图片按消息顺序成串、跳过非图片；下一张/上一张取到正确下标、两端不循环。
    func testPagingKeepsOrderAndClampsAtEnds() {
        let list = [att("a.png"), att("b.txt"), att("c.jpg"), att("d.pdf"), att("e.webp")]
        XCTAssertEqual(PreviewPaging.imageIndices(in: list), [0, 2, 4])
        XCTAssertEqual(PreviewPaging.step(from: 0, by: 1, count: 3), 1)
        XCTAssertEqual(PreviewPaging.step(from: 1, by: 1, count: 3), 2)
        XCTAssertNil(PreviewPaging.step(from: 2, by: 1, count: 3), "最后一张没有下一张")
        XCTAssertEqual(PreviewPaging.step(from: 2, by: -1, count: 3), 1)
        XCTAssertNil(PreviewPaging.step(from: 0, by: -1, count: 3), "第一张没有上一张")
    }
    /// 可拖范围覆盖整图：拖到两个极端时可见矩形各贴住内容的两条对边。
    func testPanReachesFourEdges() {
        let image = CGSize(width: 1000, height: 500), viewport = CGSize(width: 400, height: 300)
        let content = PreviewPannable.contentSize(image: image, viewport: viewport, scale: 2)
        let m = PreviewPannable.maxOffset(image: image, viewport: viewport, scale: 2)
        XCTAssertEqual(content, CGSize(width: 800, height: 400))
        XCTAssertEqual(m, CGSize(width: 200, height: 50))
        let tl = PreviewPannable.visibleRect(offset: m, content: content, viewport: viewport)
        XCTAssertEqual(tl.minX, 0, "能拖到左边"); XCTAssertEqual(tl.minY, 0, "能拖到上边")
        let far = CGSize(width: -m.width, height: -m.height)
        let br = PreviewPannable.visibleRect(offset: far, content: content, viewport: viewport)
        XCTAssertEqual(br.maxX, content.width, "能拖到右边"); XCTAssertEqual(br.maxY, content.height, "能拖到下边")
    }
    /// M-443：连续拖动必须**累加**才能到四边。修前 `offset = clamp(translation)`（只夹不叠加）时，
    /// 一次拖动最多移动一屏、松手再拖还会弹回中心 → 深放大时四边拖不到（owner 真机报「MAC 端没有改」）。
    /// 这里模拟"每帧最多移动一屏"的连续拖动（`panned` 在修前不存在 → 本用例编译即红）。
    func testRepeatedDragsAccumulateToReachFourEdges() {
        let image = CGSize(width: 2000, height: 3000), viewport = CGSize(width: 400, height: 300)
        let scale: CGFloat = 8
        let m = PreviewPannable.maxOffset(image: image, viewport: viewport, scale: scale)
        let content = PreviewPannable.contentSize(image: image, viewport: viewport, scale: scale)
        XCTAssertGreaterThan(m.width, viewport.width, "用例前提：横向需超过一屏的拖动（否则测不出累加）")
        XCTAssertGreaterThan(m.height, viewport.height, "用例前提：纵向需超过一屏的拖动")

        // 每帧位移 ≤ 一屏；累加后必须贴住右/下边（offset = -maxOffset）。
        var off = CGSize.zero
        let step = CGSize(width: -viewport.width, height: -viewport.height)
        for _ in 0..<20 {
            off = PreviewPannable.panned(current: off, delta: step, image: image, viewport: viewport, scale: scale)
        }
        XCTAssertEqual(off.width, -m.width, "连续向左拖应累计到右边")
        XCTAssertEqual(off.height, -m.height, "连续向上拖应累计到下边")

        // 反向连续拖必须能回到左/上边（offset = +maxOffset）。
        let back = CGSize(width: viewport.width, height: viewport.height)
        for _ in 0..<40 {
            off = PreviewPannable.panned(current: off, delta: back, image: image, viewport: viewport, scale: scale)
        }
        XCTAssertEqual(off.width, m.width, "反向连续拖应累计到左边")
        XCTAssertEqual(off.height, m.height, "反向连续拖应累计到上边")

        // 四边可达：极值偏移下可见矩形贴住内容的对应边。
        let tl = PreviewPannable.visibleRect(offset: m, content: content, viewport: viewport)
        XCTAssertEqual(tl.minX, 0, "能到左边"); XCTAssertEqual(tl.minY, 0, "能到上边")
        let br = PreviewPannable.visibleRect(offset: CGSize(width: -m.width, height: -m.height),
                                             content: content, viewport: viewport)
        XCTAssertEqual(br.maxX, content.width, "能到右边"); XCTAssertEqual(br.maxY, content.height, "能到下边")
    }
    /// M-443：捏合缩放必须**从手势起点的缩放累加**。修前 `scale = clamp(magnification)` 会在松开后
    /// 再次捏合时从 1 重来（缩放弹回 1x），放大后很难稳定停在放大态。
    func testPinchZoomAccumulatesFromGestureStart() {
        var s: CGFloat = 1
        for _ in 0..<3 { s = PreviewPannable.zoomed(from: s, magnification: 1.5) }
        XCTAssertEqual(s, 1.5 * 1.5 * 1.5, accuracy: 0.0001, "连续捏合应累加放大倍数")
        XCTAssertEqual(PreviewPannable.zoomed(from: 3, magnification: 0.1), 1, "缩不小于 1x")
        XCTAssertEqual(PreviewPannable.zoomed(from: 3, magnification: 100), 8, "封顶 8x")
    }
    /// 命中本地缓存时网关请求计数必须仍是 1（不再下载）。
    func testCacheHitDoesNotHitGateway() async {
        let box = Box()
        let cache = MediaImageCache(root: root(), limitBytes: 1_000_000, now: { box.now })
        let bytes = Data(repeating: 7, count: 128)
        _ = await cache.load("m") { box.hits += 1; return bytes }
        _ = await cache.load("m") { box.hits += 1; return bytes }
        XCTAssertEqual(box.hits, 1)
    }
    /// 超上限按最旧淘汰、总量回到上限以内（缓存不无限涨）。
    func testOverLimitEvictsOldest() {
        let box = Box()
        let cache = MediaImageCache(root: root(), limitBytes: 10, now: { box.now })
        cache.store("a", Data(repeating: 1, count: 6)); box.now.addTimeInterval(1)
        cache.store("b", Data(repeating: 2, count: 6)); box.now.addTimeInterval(1)
        cache.store("c", Data(repeating: 3, count: 6))
        XCTAssertNil(cache.cached("a"), "最旧的先被淘汰")
        XCTAssertNotNil(cache.cached("c"), "最新的保留")
        XCTAssertLessThanOrEqual(cache.cachedBytes(), 10, "缓存总量必须回到上限以内")
    }
}
