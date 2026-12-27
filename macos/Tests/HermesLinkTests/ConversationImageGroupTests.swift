import XCTest
@testable import HermesLink

/// A-383（mac 侧）：图片查看器要能在**一整组图之间**左右滑动（跨消息），
/// 两个入口（对话里的图片附件 / 详情页附件列表）同口径。
///
/// 判据是纯函数喂数据：造 3 张图的会话 + 3 项详情页附件，点开第 1 张后**左滑**
/// 必须落到第 2 张 —— 正是 owner 报的「一条消息一张图滑不动」那条。
final class ConversationImageGroupTests: XCTestCase {

    private func img(_ id: String, _ name: String) -> Attachment {
        Attachment(mediaId: id, name: name)
    }

    private func msg(_ seq: Int64, _ atts: [Attachment]) -> Msg {
        Msg(seq: seq, msgId: "m-\(seq)", direction: "node", text: "", kind: "message",
            at: nil, node: "n", profile: "p", mediaUrl: nil, replyTo: nil,
            attachments: atts, resolvedChoice: nil, deleted: false, metaJson: nil)
    }

    /// 一次「左滑」：位移向左过阈值 → 步进 +1；再走 `PreviewPaging.step`（两端不循环）。
    private func leftSwipe(from index: Int, count: Int) -> Int? {
        let delta = PreviewSwipe.step(translation: CGSize(width: -120, height: 4))
        XCTAssertEqual(delta, 1, "向左滑必须是「下一张」")
        return PreviewPaging.step(from: index, by: delta ?? 0, count: count)
    }

    // MARK: - 入口 1：对话页（整段会话的图片，跨消息）

    // ① 跨消息拼接：一条消息一张图也要能连成一整组（顺序 = 消息顺序 × 消息内顺序）。
    func testGroupSpansMessagesInOrder() {
        let rows = [
            msg(1, [img("a", "a.png")]),
            msg(2, []),
            msg(3, [img("b", "b.jpg"), img("c", "c.webp")]),
            msg(4, [img("d", "d.png")]),
        ]
        XCTAssertEqual(SessionImagePager.images(in: rows).map(\.mediaId), ["a", "b", "c", "d"])
    }

    // ② 只收图片：文档/压缩包等混在消息里不能进图组。
    func testGroupKeepsOnlyImages() {
        let rows = [msg(1, [img("a", "a.png"), img("doc", "report.pdf"), img("z", "z.zip")])]
        XCTAssertEqual(SessionImagePager.images(in: rows).map(\.mediaId), ["a"],
                       "非图片附件不能进左右切换的图组")
    }

    // ③ **判据本体**：造 3 张图的会话（每条消息一张），点开第 1 张左滑必须到第 2 张。
    func testChatTappingFirstThenSwipeLeftReachesSecond() {
        let rows = [msg(1, [img("a", "a.png")]),
                    msg(2, [img("b", "b.png")]),
                    msg(3, [img("c", "c.png")])]
        let (items, start) = SessionImagePager.list(in: rows, tapped: img("a", "a.png"))
        XCTAssertEqual(items.map(\.mediaId), ["a", "b", "c"])
        XCTAssertEqual(start, 0, "点开第 1 张应落在整组的第 0 位")
        let next = leftSwipe(from: start, count: items.count)
        XCTAssertEqual(next, 1, "左滑必须到第 2 张")
        XCTAssertEqual(items[next!].mediaId, "b", "第 2 张就是第二条消息里的图（跨消息）")
    }

    // ④ 反向（能红）：组随输入变化、不是常数；没有图片时为空。
    func testGroupIsNotConstant() {
        let one = SessionImagePager.images(in: [msg(1, [img("a", "a.png")])])
        let two = SessionImagePager.images(in: [msg(1, [img("a", "a.png")]), msg(2, [img("b", "b.png")])])
        XCTAssertNotEqual(one.count, two.count, "图组必须随会话图片数量变化；常数 = 回归")
        XCTAssertEqual(one.count, 1)
        XCTAssertEqual(two.count, 2)
        XCTAssertTrue(SessionImagePager.images(in: [msg(1, [])]).isEmpty)
    }

    // MARK: - 入口 2：详情页附件列表（图片桶）

    private func row(_ seq: Int64, _ uri: String, _ bucket: String) -> AttachmentItem {
        AttachmentItem(seq: seq, index: 0, at: nil, name: uri, mime: "image/png",
                       size: nil, sha256: "", uri: uri, bucket: bucket)
    }

    /// 详情页只按**当前选中的桶**取图：桶不是 image 时为空；是 image 时按网格顺序整表成组
    /// （模型每页只加载一个桶，所以 image 桶里的每一项本来就是图片）。
    func testDetailGroupUsesSelectedBucket() {
        let items = [row(1, "m1", "image"), row(2, "m2", "image"), row(3, "m3", "image")]
        XCTAssertEqual(DetailImagePager.list(bucket: "image", items: items).map(\.mediaId),
                       ["m1", "m2", "m3"], "图片桶按网格顺序整表成组")
        XCTAssertTrue(DetailImagePager.list(bucket: "document", items: items).isEmpty,
                      "非图片桶不进左右切换的组")
    }

    // ⑥ **判据本体**：造 3 项详情页附件，点开第 1 张左滑必须到第 2 张。
    func testDetailTappingFirstThenSwipeLeftReachesSecond() {
        let items = [row(1, "m1", "image"), row(2, "m2", "image"), row(3, "m3", "image")]
        let list = DetailImagePager.list(bucket: "image", items: items)
        XCTAssertEqual(list.map(\.mediaId), ["m1", "m2", "m3"])
        let start = DetailImagePager.start(list, tappedId: "m1")
        XCTAssertEqual(start, 0)
        let next = leftSwipe(from: start, count: list.count)
        XCTAssertEqual(next, 1, "左滑必须到第 2 张")
        XCTAssertEqual(list[next!].mediaId, "m2")
    }

    // MARK: - 手势方向 / 阈值

    func testSwipeNeedsARealHorizontalFlick() {
        XCTAssertNil(PreviewSwipe.step(translation: CGSize(width: -10, height: 0)),
                     "没到阈值的轻微抖动不算翻页")
        XCTAssertNil(PreviewSwipe.step(translation: CGSize(width: -60, height: 90)),
                     "纵向为主的手势不算翻页")
        XCTAssertEqual(PreviewSwipe.step(translation: CGSize(width: -60, height: 4)), 1, "左滑 → 下一张")
        XCTAssertEqual(PreviewSwipe.step(translation: CGSize(width: 60, height: 4)), -1, "右滑 → 上一张")
    }
}
