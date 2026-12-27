import XCTest
@testable import HermesLink

/// M-422 判据：发给 `/api/v1/media/url` 的 `media_id` 必须是**裸 id**，不许把完整 URL
/// （`…/m/<id>?exp=…&sig=…`）原样透传；且缩略图请求失败时 UI 有可见错误态、不是无限转圈。
///
/// 全部离线（纯函数），能在 Linux/CI 上跑：断言口径是"路径里的 media_id 值不含 `://`、
/// 不含 `/`、不带查询串"。把归一改回去（原样用 URL）这两条会变红。
///
/// `@MainActor`：`MediaThumbnail.phase` 在 SwiftUI `View` 上（与 `MediaDownloadTests` 同款口径），
/// Swift 6 语言模式下非主 actor 上下文引用它会被判隔离错误。
@MainActor
final class MediaIdTests: XCTestCase {
    private let bare = "e2_qw4p28Ah8RqKWlLf96NNX"
    private let signedURL = "https://gateway.example.com/m/e2_qw4p28Ah8RqKWlLf96NNX?exp=1794513797&sig=abc123"

    /// `media_id` 值是路径里 `media_id=` 之后的那段（测试里没有别的查询参数）。
    private func mediaIdParam(_ path: String) -> String? {
        guard let r = path.range(of: "media_id=") else { return nil }
        return String(path[r.upperBound...])
    }

    // ① 完整签名 URL → 裸 id
    func testBareMediaIdFromSignedURL() {
        XCTAssertEqual(GatewayAPI.bareMediaId(signedURL), bare)
    }

    // ② `/m/<id>`、裸 id 带查询串/片段都归一
    func testBareMediaIdHandlesPathsAndQueries() {
        XCTAssertEqual(GatewayAPI.bareMediaId("/m/\(bare)"), bare)
        XCTAssertEqual(GatewayAPI.bareMediaId("\(bare)?exp=1&sig=x"), bare)
        XCTAssertEqual(GatewayAPI.bareMediaId("\(bare)#frag"), bare)
        XCTAssertEqual(GatewayAPI.bareMediaId(bare), bare)
        XCTAssertEqual(GatewayAPI.bareMediaId("  \(bare)  "), bare)
        XCTAssertEqual(GatewayAPI.bareMediaId(""), "")
    }

    // ③ 发给网关的路径里，media_id 参数是裸 id（不含 ://、不含 /、不带查询串）
    func testMediaURLPathCarriesBareId() {
        guard let path = GatewayAPI.mediaURLPath(mediaId: signedURL),
              let id = mediaIdParam(path) else { return XCTFail("没有 media_id 参数") }
        XCTAssertEqual(id, bare)
        XCTAssertFalse(id.contains("://"), "media_id 里不许有协议分隔")
        XCTAssertFalse(id.contains("/"), "media_id 里不许有斜杠")
        XCTAssertFalse(id.contains("?"), "media_id 不许带查询串")
        XCTAssertFalse(id.contains("&"), "media_id 不许带签名参数")
    }

    func testMediaURLPathEmptyIsNil() {
        XCTAssertNil(GatewayAPI.mediaURLPath(mediaId: ""))
        XCTAssertNil(GatewayAPI.mediaURLPath(mediaId: "   "))
    }

    // ④ 老构建只存了 uri（无 media_id）时，附件仍能解析出裸 id
    func testParseAttachmentsFallsBackToUri() {
        let rows: [[String: Any]] = [
            ["uri": signedURL, "name": "photo.png"],
            ["media_id": bare, "uri": signedURL, "name": "a.png"],
        ]
        let list = GatewayAPI.parseAttachments(rows)
        XCTAssertEqual(list.count, 2)
        XCTAssertEqual(list[0].mediaId, bare)
        XCTAssertEqual(list[1].mediaId, bare)
    }

    // ⑤ 会话详情附件页：uri 是完整 URL，mediaId 必须是裸 id
    func testAttachmentItemMediaIdFromUri() {
        let item = AttachmentItem(seq: 42, index: 0, at: nil, name: "p.png", mime: "image/png",
                                  size: 1, sha256: "aa", uri: signedURL, bucket: "image")
        XCTAssertEqual(item.mediaId, bare)
        XCTAssertFalse(item.mediaId.contains("://"))
        XCTAssertFalse(item.mediaId.contains("/"))
    }

    // ⑥ 失败可见：台账里是失败态时，缩略图显示错误态而不是转圈；成功/无图各自的态也对
    func testThumbnailFailureShowsErrorState() {
        let failed = MediaDownload(phase: .failed(.http(400)))
        XCTAssertEqual(MediaThumbnail.phase(hasImage: false, decodeFailed: false, job: failed),
                       .failed("服务器返回 HTTP 400"))
        XCTAssertEqual(MediaThumbnail.phase(hasImage: false, decodeFailed: true, job: nil),
                       .failed(L10n.t("图片解码失败")))
        XCTAssertEqual(MediaThumbnail.phase(hasImage: false, decodeFailed: false, job: nil), .loading)
        XCTAssertEqual(MediaThumbnail.phase(hasImage: true, decodeFailed: false, job: failed), .loaded)
    }
}
