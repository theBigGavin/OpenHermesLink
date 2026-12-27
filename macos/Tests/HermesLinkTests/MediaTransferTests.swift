import XCTest
@testable import HermesLink

// M-375 #373 断点续传：Range 头 / 续传偏移 / 半截文件口径（纯逻辑，先红：修前没有 `MediaTransfer`）。
final class MediaTransferTests: XCTestCase {
    /// 没有已下字节就不发 Range（整取）；有就发 `bytes=N-`。
    func testRangeHeaderOnlyWhenPartial() {
        XCTAssertNil(MediaTransfer.rangeHeader(existingBytes: 0), "没有半截文件时整取")
        XCTAssertEqual(MediaTransfer.rangeHeader(existingBytes: 512), "bytes=512-")
        XCTAssertEqual(MediaTransfer.rangeHeader(existingBytes: 1), "bytes=1-")
    }

    /// 服务端回 206 才续传；回 200（忽略 Range）必须从 0 重来，不能把两段接在一起。
    func testResumeOffsetHonoursServerStatus() {
        XCTAssertEqual(MediaTransfer.resumeOffset(existingBytes: 512, status: 206), 512)
        XCTAssertEqual(MediaTransfer.resumeOffset(existingBytes: 512, status: 200), 0, "200 = 服务端没认 Range，从头下")
        XCTAssertEqual(MediaTransfer.resumeOffset(existingBytes: 0, status: 206), 0)
    }

    /// 同一个 mediaId 的半截文件位置稳定（跨重试/重启一致），不同 id 不撞。
    func testPartURLIsStableAndDistinct() {
        let a = MediaTransfer.partURL("media-aaa")
        XCTAssertEqual(a.lastPathComponent, MediaTransfer.partURL("media-aaa").lastPathComponent)
        XCTAssertTrue(a.lastPathComponent.hasSuffix(".part"))
        XCTAssertNotEqual(a.lastPathComponent, MediaTransfer.partURL("media-bbb").lastPathComponent)
    }

    /// 半截文件字节数：没有文件 = 0；写了多少读多少（续传偏移的真源）。
    func testPartialSizeReadsDisk() throws {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("hl-part-\(UUID().uuidString).part")
        XCTAssertEqual(MediaTransfer.partialSize(url), 0, "文件不存在按 0")
        try Data(repeating: 1, count: 1307).write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        XCTAssertEqual(MediaTransfer.partialSize(url), 1307)
    }
}
