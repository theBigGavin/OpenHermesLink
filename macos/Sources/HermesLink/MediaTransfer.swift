import Foundation

/// 附件传输里的纯逻辑（可单测）：断点续传的 Range 头 / 续传偏移 / 半截文件位置与大小。
///
/// 断点续传（#373）：半截文件落在缓存目录，续传时带 `Range: bytes=N-`。网关用 aiohttp
/// `web.FileResponse` 提供媒体（`gw/hermeslink_gateway/app.py` `handle_media_download`），nginx
/// `proxy_buffering off` 透传 —— 服务端是否回 206 由 `MediaFileDownloader` 按实际 HTTP 码判定：
/// 回 206 就接着写，回 200（不认 Range）就截断重来，两条路都收敛到完整文件。
enum MediaTransfer {
    /// 断点续传的 Range 头：已有 N 字节（>0）才发 `bytes=N-`，否则 nil（整取）。
    static func rangeHeader(existingBytes: Int) -> String? {
        existingBytes > 0 ? "bytes=\(existingBytes)-" : nil
    }

    /// 收到响应后真实的续传偏移：206 表示服务端接受续传（从 existing 接着写），
    /// 200 表示服务端忽略了 Range（必须从 0 重来，丢掉半截文件）。
    static func resumeOffset(existingBytes: Int, status: Int) -> Int {
        status == 206 ? max(0, existingBytes) : 0
    }

    /// 断点续传的半截文件目录（App 缓存里，系统可回收）。
    static func partURL(_ mediaId: String) -> URL {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        let dir = base.appendingPathComponent("hermeslink/media-part", isDirectory: true)
        return dir.appendingPathComponent(MediaImageCache.fileName(mediaId) + ".part")
    }

    /// 半截文件已有的字节数（没有文件或读不到 = 0）。
    static func partialSize(_ url: URL) -> Int {
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              let size = attrs[.size] as? Int else { return 0 }
        return size
    }
}

/// 上传分片与续传的纯逻辑（可单测）：单块大小 / 从网关回执取断点 / 会话是否已完成。
///
/// 上传走网关的**可续传会话**（A-377 起的协议，M-776 补到 mac 端）：`POST /api/v1/media/session`
/// 先拿 `upload_id` 与已收字节 `offset`，再按 `X-Offset` 逐块 `PUT`。链路在传输窗口里被切断时，
/// 客户端**重新 begin 拿回同一个会话与断点**，只补剩下的字节 —— 不再像旧实现那样把整包丢回去重传、
/// 失败后把附件静默丢掉（owner 2026-12-02："附件上传一阵就没了"）。
enum MediaUpload {
    /// 单块大小。与网关 `resume.MAX_CHUNK_BYTES` 同量级，一块 4 MB 在细链路上够细。
    static let chunkBytes = 4 * 1024 * 1024

    /// 从 `begin` / `status` / 分片回执里取可续传的起始偏移：**服务端说多少就是多少**，
    /// 不受本地猜测影响（本地只记它已经发出去多少）。
    static func resumeOffset(from response: [String: Any]) -> Int {
        max(0, (response["offset"] as? NSNumber)?.intValue ?? 0)
    }

    /// 会话是否已经落库：完成回执里带同一个 `media_id`（末块 ACK 丢失后重发也要拿到它）。
    static func completedMediaId(from response: [String: Any]) -> String? {
        let id = (response["media_id"] as? String) ?? ""
        return id.isEmpty ? nil : id
    }

    /// 从 `start` 开始的下一块长度：末尾不足一块就只取剩下的。
    static func chunkLength(total: Int, from start: Int) -> Int {
        min(chunkBytes, max(0, total - start))
    }
}

/// 流式下载附件到文件，边下边报进度。支持断点续传：`resumeFrom` > 0 时发 `Range`，
/// 服务端回 206 就接着写、回 200 就从头重来（清掉半截文件）。
///
/// 为什么自建一个 delegate 而不是复用 `ProgressDownloader`（更新包那条）：更新包一次性落盘、
/// 无需续传；附件在细链路上常半途而废（Android 侧实测 528 KB / 1.8 MB 后静默），
/// 要能把已收到的字节留下来、下次带 `Range` 接着下 —— 下载任务做不到（它只吐自己的临时文件）。
final class MediaFileDownloader: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let dest: URL
    private let resumeFrom: Int
    private let onProgress: @Sendable (Int64, Int64) -> Void
    /// 复用既有的证书钉逻辑（`PinnedSessionDelegate` 是 final，不能继承，只能组合）。
    private let pin = PinnedSessionDelegate()
    private let lock = NSLock()
    private var continuation: CheckedContinuation<(bytes: Int, resumed: Bool), Error>?
    private var handle: FileHandle?
    private var received: Int64 = 0
    private var offset: Int64 = 0
    private var total: Int64 = 0

    init(dest: URL, resumeFrom: Int, onProgress: @escaping @Sendable (Int64, Int64) -> Void) {
        self.dest = dest
        self.resumeFrom = max(0, resumeFrom)
        self.onProgress = onProgress
    }

    func run(url: URL, session: URLSession) async throws -> (bytes: Int, resumed: Bool) {
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<(bytes: Int, resumed: Bool), Error>) in
            lock.lock(); continuation = c; lock.unlock()
            var req = URLRequest(url: url)
            if let range = MediaTransfer.rangeHeader(existingBytes: resumeFrom) {
                req.setValue(range, forHTTPHeaderField: "Range")
            }
            session.dataTask(with: req).resume()
        }
    }

    // 证书挑战：交给既有的 PinnedSessionDelegate（同一套指纹语义，不重写）。
    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        pin.urlSession(session, didReceive: challenge, completionHandler: completionHandler)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask,
                    didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard let http = response as? HTTPURLResponse else {
            finish(.failure(GatewayError(status: 0, body: "无效响应")))
            completionHandler(.cancel)
            return
        }
        guard (200..<300).contains(http.statusCode) else {
            finish(.failure(GatewayError(status: http.statusCode, body: "媒体下载失败（HTTP \(http.statusCode)）")))
            completionHandler(.cancel)
            return
        }
        let resumeAt = MediaTransfer.resumeOffset(existingBytes: resumeFrom, status: http.statusCode)
        do {
            try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            if resumeAt == 0 {
                try? FileManager.default.removeItem(at: dest)
                _ = FileManager.default.createFile(atPath: dest.path, contents: nil)
            }
            let h = try FileHandle(forWritingTo: dest)
            _ = try h.seekToEnd()
            let expected = http.expectedContentLength
            lock.lock()
            handle = h
            offset = Int64(resumeAt)
            received = 0
            total = expected > 0 ? expected + Int64(resumeAt) : 0
            lock.unlock()
        } catch {
            finish(.failure(error))
            completionHandler(.cancel)
            return
        }
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock()
        let h = handle
        lock.unlock()
        guard let h else { return }
        try? h.write(contentsOf: data)
        lock.lock()
        received += Int64(data.count)
        let done = offset + received
        let tot = total
        lock.unlock()
        onProgress(done, tot)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let h = handle
        handle = nil
        let done = offset + received
        let resumed = offset > 0
        lock.unlock()
        try? h?.close()
        if let error {
            finish(.failure(error))
        } else {
            finish(.success((bytes: Int(done), resumed: resumed)))
        }
    }

    private func finish(_ result: Result<(bytes: Int, resumed: Bool), Error>) {
        lock.lock()
        let c = continuation
        continuation = nil
        lock.unlock()
        switch result {
        case .success(let v): c?.resume(returning: v)
        case .failure(let e): c?.resume(throwing: e)
        }
    }
}
