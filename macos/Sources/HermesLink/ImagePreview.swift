import Foundation
import CoreGraphics

/// 图片预览翻页（#367）：同一条消息里 `isImage` 的附件按原顺序成串，两端不循环（越界 = nil）。
enum PreviewPaging {
    static func imageIndices(in attachments: [Attachment]) -> [Int] {
        attachments.enumerated().compactMap { $0.element.isImage ? $0.offset : nil }
    }

    static func step(from index: Int, by delta: Int, count: Int) -> Int? {
        guard count > 0, delta != 0 else { return nil }
        let next = index + delta
        return (next >= 0 && next < count) ? next : nil
    }
}

/// 查看器的左右滑动手势（A-383）：横向位移过阈值才算一次翻页。
///
/// 为什么单独立出来：`LargeImageView` 的拖动既是"平移看全貌"又是"左右翻页"，
/// 判据必须能在没有屏幕/手势的情况下落成读数 —— 方向、阈值、越界都在这里定死。
/// 「左滑」（横向位移向左，translation.width < 0）→ 下一张，与 iOS 相册同一方向。
enum PreviewSwipe {
    /// 触发翻页的最小横向位移（pt）。太小会把"按住轻微抖动"也当成翻页。
    static let threshold: CGFloat = 40

    /// 一次滑动的位移 → 步进（+1 下一张 / -1 上一张 / nil 不动）。纵向为主的手势不算翻页。
    static func step(translation: CGSize, threshold: CGFloat = PreviewSwipe.threshold) -> Int? {
        guard abs(translation.width) >= threshold else { return nil }
        guard abs(translation.width) > abs(translation.height) else { return nil }
        return translation.width < 0 ? 1 : -1
    }
}

/// 会话级图片序列（A-383 入口 1）：把**整段会话**里每条消息的图片按时间顺序摊平。
///
/// 旧行为只把"同一条消息里的多张图"成串，一条消息一张图时点开就滑不动。
/// 这里按消息 seq 升序、消息内附件顺序摊平，点哪张就从哪张开始。
enum SessionImagePager {
    /// 会话里所有图片附件，按时间顺序（用 `Msg.ordered` 的同一口径，负 seq 的乐观行排最后）。
    static func images(in rows: [Msg]) -> [Attachment] {
        Msg.ordered(rows).flatMap { $0.attachments.filter { $0.isImage } }
    }

    /// 被点开的那张在整段会话图片里的位置：返回 (可切换的图片表, 起始下标)。
    /// 找不到（附件已被替换等）时退回 0，至少能看到那一张。
    static func list(in rows: [Msg], tapped: Attachment) -> (items: [Attachment], start: Int) {
        let items = images(in: rows)
        let start = items.firstIndex { $0.mediaId == tapped.mediaId } ?? 0
        return (items, start)
    }
}

/// 详情页附件桶的图片序列（A-383 入口 2）：当前桶是图片时，网格里的每一项都是可切换的图片。
///
/// 旧实现按**每项自己的** `bucket` 字段过滤；网关旧响应不带这个字段时整表被滤空，
/// 查看器退回"只有被点的那一张" —— 滑不动。这里改用**当前选中的桶**判定，与网格同源。
enum DetailImagePager {
    static func list(bucket: String, items: [AttachmentItem]) -> [Attachment] {
        guard bucket == "image" else { return [] }
        // 用裸 media_id（`AttachmentItem.mediaId`），不是完整 `uri`：大图字节同样走
        // `state.imageBytes` → `/api/v1/media/url`，传 URL 会 400（M-422）。
        return items.map { Attachment(mediaId: $0.mediaId, name: $0.name) }
    }

    static func start(_ list: [Attachment], tappedId: String) -> Int {
        list.firstIndex { $0.mediaId == tappedId } ?? 0
    }
}

/// 预览缩放/平移几何（#368）：可拖范围 = 内容比视口大出的一半，四边都到得了、拖不出界。
enum PreviewPannable {
    static func contentSize(image: CGSize, viewport: CGSize, scale: CGFloat) -> CGSize {
        guard image.width > 0, image.height > 0, viewport.width > 0, viewport.height > 0 else { return .zero }
        let fit = min(viewport.width / image.width, viewport.height / image.height)
        return CGSize(width: image.width * fit * scale, height: image.height * fit * scale)
    }

    static func maxOffset(image: CGSize, viewport: CGSize, scale: CGFloat) -> CGSize {
        let c = contentSize(image: image, viewport: viewport, scale: scale)
        return CGSize(width: max(0, (c.width - viewport.width) / 2),
                      height: max(0, (c.height - viewport.height) / 2))
    }

    static func clamp(_ offset: CGSize, image: CGSize, viewport: CGSize, scale: CGFloat) -> CGSize {
        let m = maxOffset(image: image, viewport: viewport, scale: scale)
        return CGSize(width: min(max(offset.width, -m.width), m.width),
                      height: min(max(offset.height, -m.height), m.height))
    }

    /// 把一次拖动位移**叠加**到当前偏移上，再夹到边界（M-443）。
    ///
    /// `delta` 是本次事件的增量（`DragGesture.translation` 与上一帧之差），**不是**从拖动起点的累计量。
    /// 修前直接 `offset = clamp(translation)`（只夹不叠加）：松手后再拖会弹回中心，且一次拖动最多
    /// 只能移动一屏 —— 高倍放大时四边拖不到（owner 2026-11-25 真机报「MAC 端没有改」，正是这一层）。
    /// 叠加口径与 Android `ImageZoomMath.zoomBounds` + `offsetX += pan.x` 同规（与 A-386 对齐）。
    static func panned(current: CGSize, delta: CGSize, image: CGSize, viewport: CGSize, scale: CGFloat) -> CGSize {
        clamp(CGSize(width: current.width + delta.width, height: current.height + delta.height),
              image: image, viewport: viewport, scale: scale)
    }

    /// 一次捏合的缩放：手势开始时的缩放 × 本次累计放大倍数，再夹到 `[1, maxZoom]`（M-443）。
    ///
    /// `MagnificationGesture` 的 value 相对**本次手势起点**（起点=1）；直接 `scale = value` 会在
    /// 松开后再次捏合时从 1 重来（缩放弹回 1x），于是放大后很难稳定停在放大态去拖动。
    static func zoomed(from base: CGFloat, magnification: CGFloat, maxZoom: CGFloat = 8) -> CGFloat {
        min(max(base * magnification, 1), maxZoom)
    }

    /// 内容坐标系里当前可见的那块矩形；offset = ±maxOffset 时对边贴住内容边界（四边可达判据）。
    static func visibleRect(offset: CGSize, content: CGSize, viewport: CGSize) -> CGRect {
        let ox = (viewport.width - content.width) / 2 + offset.width
        let oy = (viewport.height - content.height) / 2 + offset.height
        let x0 = max(0, -ox), y0 = max(0, -oy)
        let x1 = min(content.width, viewport.width - ox), y1 = min(content.height, viewport.height - oy)
        return CGRect(x: x0, y: y0, width: max(0, x1 - x0), height: max(0, y1 - y0))
    }
}
