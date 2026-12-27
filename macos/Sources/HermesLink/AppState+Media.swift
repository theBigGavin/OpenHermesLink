import Foundation
import AppKit

/// 媒体与附件：后台下载（进度 / 失败原因 / 断点续传）、文本附件预览、交给系统默认应用。
///
/// 搬家说明（N-3c）：这几块原来散在 684 行的 AppState.swift 里；整块搬到平级分片，
/// 让主文件回到体量棘轮基线以内。成员签名与行为一字未改。
extension AppState {
    /// 文本附件预览：取字节、判断是不是文本。二进制返回 `binary`，界面据此让用户改用其它应用。
    struct LoadedText {
        let text: String?
        let binary: Bool
        let truncated: Bool
    }

    func textAttachment(_ a: Attachment) async -> Result<LoadedText, TextLoadFailure> {
        guard let api, let data = await api.mediaBytes(mediaId: a.mediaId) else { return .failure(.unavailable) }
        let (text, truncated) = decodeText(data)
        return .success(LoadedText(text: text, binary: text == nil, truncated: truncated))
    }

    /// 交给系统默认应用：先落到缓存目录（带真实文件名），再把本地路径交出去。
    /// 直接开签名 URL 不行 —— 没有扩展名、签名 24 小时过期，系统不知道拿什么打开。
    ///
    /// M-457：走后台台账 `attachmentFile`（进度 / 失败 / 断点续传 / 跨视图存活），不再用
    /// `URLSession.shared.data` 一次性整取 —— 后者既没有进度、又不是"离开视图仍在飞"。
    func openExternally(_ a: Attachment) {
        Task {
            guard let url = await attachmentFile(a) else {
                banner = "附件下载失败"
                return
            }
            NSWorkspace.shared.open(url)
            Log.write("attachment opened externally: \(a.name)")
        }
    }

    // MARK: - 文件附件（M-457 进度可见 + 后台继续）

    /// 该附件落盘的目标路径（缓存目录 + 真实文件名/扩展名）。同名不同附件按 mediaId 前缀区分。
    func attachmentDestination(_ a: Attachment) -> URL {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("hermeslink-attachments", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let safe = a.name.replacingOccurrences(of: "/", with: "_")
        let file = safe.isEmpty ? a.mediaId : "\(a.mediaId)-\(safe)"
        return dir.appendingPathComponent(file)
    }

    /// 文件附件的字节（#373 进度 / #374 后台）：缓存优先 → 合并到在飞任务 → 新建后台任务；
    /// 断点续传（半截 `.part` 留着，重试带 `Range`）。与 `imageBytes` 同款，只是落盘而非进内存。
    func attachmentFile(_ a: Attachment) async -> URL? {
        guard let api else { return nil }
        let dest = attachmentDestination(a)
        if FileManager.default.fileExists(atPath: dest.path) { return dest }
        return await downloads.loadFile(a.mediaId) { [api] id, onProgress in
            let part = dest.appendingPathExtension("part")
            let existing = MediaTransfer.partialSize(part)
            _ = try await api.mediaDownload(mediaId: id, to: part, resumeFrom: existing, onProgress: onProgress)
            if FileManager.default.fileExists(atPath: dest.path) {
                try? FileManager.default.removeItem(at: dest)
            }
            do {
                try FileManager.default.moveItem(at: part, to: dest)
            } catch {
                try FileManager.default.copyItem(at: part, to: dest)
                try? FileManager.default.removeItem(at: part)
            }
            return dest
        }
    }

    /// 某个文件附件当前的后台下载态（进度 / 失败原因）；气泡据此画进度与重试。nil = 没下过。
    func attachmentJob(_ a: Attachment) -> MediaDownload? { downloads.job(a.mediaId) }

    // MARK: - 附件字节（#369 缓存优先 / #373 进度·失败·续传 / #374 后台）

    /// 图片字节：缓存优先（命中连网关都不碰）→ 后台台账（与视图生命周期解耦，滚动/切会话不打断）
    /// → **断点续传**下载（半截文件留着，重试带 `Range` 接着下）。
    ///
    /// 这就是 `MediaThumbnail` / `LargeImageView` / profile 详情页大图共用的唯一入口。
    func imageBytes(_ mediaId: String) async -> Data? {
        // 一律归一成裸 id（M-422）：调用点手上的可能是 `/m/<id>?exp=…&sig=…` 完整 URL；
        // 裸 id 才能过网关的 media_id 校验，又让缓存/台账按内容寻址的 id 稳定命中（与 Android 同规）。
        let id = GatewayAPI.bareMediaId(mediaId)
        guard let api, !id.isEmpty else { return nil }
        return await downloads.load(id) { [api] id, onProgress in
            let part = MediaTransfer.partURL(id)
            let existing = MediaTransfer.partialSize(part)
            // 半截文件在盘上就带 Range 续传；服务端回 200（不认 Range）会由下载器截断重来。
            _ = try await api.mediaDownload(mediaId: id, to: part, resumeFrom: existing, onProgress: onProgress)
            let data = (try? Data(contentsOf: part)) ?? Data()
            try? FileManager.default.removeItem(at: part)
            guard !data.isEmpty else { throw GatewayError(status: 0, body: "媒体读回失败") }
            return data
        }
    }

    /// 某个 mediaId 当前的后台下载态（进度 / 失败原因）；界面据此画进度条与重试。nil = 没下过。
    /// 键与 `imageBytes` 同源：都走 `bareMediaId`，否则界面查不到刚建的那份台账（M-422）。
    func mediaJob(_ mediaId: String) -> MediaDownload? { downloads.job(GatewayAPI.bareMediaId(mediaId)) }
}
