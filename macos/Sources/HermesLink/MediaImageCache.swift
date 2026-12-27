import Foundation
/// 图片预览的本地缓存（#369）：命中直接返回、未命中才 fetch 并落盘；默认 64 MB 上限，超了按磁盘
/// 修改时间最旧优先淘汰。修前 `LargeImageView` 用 `AsyncImage` 直吃签名 URL，点开一次下载一次。
final class MediaImageCache: @unchecked Sendable {
    static let defaultLimitBytes = 64 * 1024 * 1024
    private let root: URL
    private let limitBytes: Int
    private let now: @Sendable () -> Date
    private let lock = NSLock()
    init(root: URL? = nil, limitBytes: Int = MediaImageCache.defaultLimitBytes,
         now: @escaping @Sendable () -> Date = { Date() }) {
        self.root = root ?? MediaImageCache.defaultRoot()
        self.limitBytes = max(0, limitBytes)
        self.now = now
    }
    static func defaultRoot() -> URL {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return base.appendingPathComponent("hermeslink/media-preview", isDirectory: true)
    }
    /// 命中返回字节，未命中返回 nil。
    func cached(_ mediaId: String) -> Data? {
        guard !mediaId.isEmpty else { return nil }
        lock.lock(); defer { lock.unlock() }
        guard let data = try? Data(contentsOf: fileURL(mediaId)), !data.isEmpty else { return nil }
        return data
    }
    /// 写入缓存并执行淘汰。
    func store(_ mediaId: String, _ data: Data) {
        guard !mediaId.isEmpty, !data.isEmpty else { return }
        lock.lock(); defer { lock.unlock() }
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let url = fileURL(mediaId)
        guard (try? data.write(to: url, options: .atomic)) != nil else { return }
        // 用注入时钟盖时间戳：淘汰顺序才可判定（真机上就是写入时刻）。
        try? FileManager.default.setAttributes([.modificationDate: now()], ofItemAtPath: url.path)
        var files = filesLocked()
        var total = files.reduce(0) { $0 + $1.size }
        guard total > limitBytes else { return }
        files.sort { $0.date < $1.date }
        for f in files where total > limitBytes {
            try? FileManager.default.removeItem(at: f.url)
            total -= f.size
        }
    }
    /// 缓存优先：命中直接返回（**不调用 fetch**），未命中才 fetch 并落盘。
    func load(_ mediaId: String, fetch: @Sendable () async -> Data?) async -> Data? {
        if let hit = cached(mediaId) { return hit }
        guard let fresh = await fetch() else { return nil }
        store(mediaId, fresh)
        return fresh
    }
    /// 当前占用字节数（上限/淘汰的读数）。
    func cachedBytes() -> Int {
        lock.lock(); defer { lock.unlock() }
        return filesLocked().reduce(0) { $0 + $1.size }
    }
    private struct FileInfo { let url: URL; let size: Int; let date: Date }
    private func filesLocked() -> [FileInfo] {
        let keys: [URLResourceKey] = [.fileSizeKey, .contentModificationDateKey]
        let urls = (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: keys)) ?? []
        return urls.map { u in
            let v = try? u.resourceValues(forKeys: Set(keys))
            return FileInfo(url: u, size: v?.fileSize ?? 0, date: v?.contentModificationDate ?? .distantPast)
        }
    }
    private func fileURL(_ mediaId: String) -> URL {
        root.appendingPathComponent(MediaImageCache.fileName(mediaId))
    }
    /// mediaId → 稳定文件名（FNV-1a 64 位十六进制，跨重启一致、不落签名原串）。
    static func fileName(_ mediaId: String) -> String {
        var hash: UInt64 = 0xcbf29ce484222325
        for byte in mediaId.utf8 { hash = (hash ^ UInt64(byte)) &* 0x100000001b3 }
        return String(hash, radix: 16)
    }
}
