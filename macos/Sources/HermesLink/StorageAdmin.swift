import Foundation

/// 可清理的缓存桶。按文件类型分，而不是按目录：同一批附件可能散在下载目录、
/// 临时目录和日志目录里，用户关心的是「图片占了多少」，不是「哪个目录占了多少」。
enum StorageBucket: String, CaseIterable, Identifiable, Sendable {
    case images
    case videos
    case documents
    case archives
    case other

    var id: String { rawValue }

    /// 与 Android 存储页同一句话；新增的桶在 `i18n/glossary.tsv` 里登记。
    var title: String {
        switch self {
        case .images: return "图片缓存"
        case .videos: return "视频"
        case .documents: return "文档"
        case .archives: return "压缩包"
        case .other: return "其他小文件"
        }
    }

    var extensions: Set<String> {
        switch self {
        case .images:
            return ["png", "jpg", "jpeg", "gif", "webp", "heic", "tiff", "bmp"]
        case .videos:
            return ["mp4", "mov", "m4v", "avi", "mkv", "webm"]
        case .documents:
            return ["pdf", "txt", "md", "json", "csv", "log", "doc", "docx", "xls", "xlsx", "ppt", "pptx"]
        case .archives:
            return ["zip", "rar", "7z", "gz", "tar", "tgz", "bz2", "xz", "dmg"]
        case .other:
            return []
        }
    }
}

/// 扫描到的单个文件。`modified` 是「保留最新 N」的唯一排序依据。
struct StorageFile: Equatable, Sendable {
    let url: URL
    let bytes: Int64
    let modified: Date
    let bucket: StorageBucket
}

/// 一个桶的读数：字节数 + 文件数。
struct StorageBucketStat: Identifiable, Equatable, Sendable {
    let bucket: StorageBucket
    let bytes: Int64
    let files: Int

    var id: StorageBucket { bucket }
}

/// 一次扫描的完整读数。`files` 留着给清理/保留最新用，页面只显示 `rows`。
struct StorageReport: Equatable, Sendable {
    let rows: [StorageBucketStat]
    let files: [StorageFile]

    var totalBytes: Int64 { rows.reduce(0) { $0 + $1.bytes } }
    var totalFiles: Int { rows.reduce(0) { $0 + $1.files } }
}

/// 存储统计与清理。纯文件系统操作，方便用临时目录做回归。
enum StorageAdmin {
    /// App 自己的可清理目录：升级包、日志/性能报告、外部打开的附件副本。
    /// 聊天数据库不在其中 —— 清理永远不能碰会话。
    static var defaultRoots: [URL] {
        let temp = FileManager.default.temporaryDirectory
            .appendingPathComponent("hermeslink-attachments", isDirectory: true)
        return [Updater.cacheDir, Log.directory, temp]
    }

    static func bucket(for url: URL) -> StorageBucket {
        let ext = url.pathExtension.lowercased()
        for bucket in StorageBucket.allCases where bucket != .other {
            if bucket.extensions.contains(ext) { return bucket }
        }
        return .other
    }

    /// 统计给定目录树。桶的顺序固定（图片/视频/文档/压缩包/其他），页面不会每次换顺序。
    static func scan(roots: [URL]) -> StorageReport {
        let files = enumerate(roots)
        var bytes: [StorageBucket: Int64] = [:]
        var counts: [StorageBucket: Int] = [:]
        for file in files {
            bytes[file.bucket, default: 0] += file.bytes
            counts[file.bucket, default: 0] += 1
        }
        let rows = StorageBucket.allCases.map { bucket in
            StorageBucketStat(bucket: bucket,
                              bytes: bytes[bucket] ?? 0,
                              files: counts[bucket] ?? 0)
        }
        return StorageReport(rows: rows, files: files)
    }

    static func scan() -> StorageReport { scan(roots: defaultRoots) }

    /// 清空一个桶，返回真正释放的字节数（删不掉的文件不算）。
    static func clear(bucket: StorageBucket, roots: [URL]) -> Int64 {
        var freed: Int64 = 0
        for file in enumerate(roots) where file.bucket == bucket {
            if (try? FileManager.default.removeItem(at: file.url)) != nil {
                freed += file.bytes
            }
        }
        return freed
    }

    /// 只保留最新 `keepingNewest` 个文件，其余按修改时间从旧到新删除。
    /// 返回 (删除数, 释放字节数)。最新 N 个一个都不动，即使它们最占地方。
    static func prune(roots: [URL], keepingNewest: Int) -> (removed: Int, freed: Int64) {
        let keep = max(0, keepingNewest)
        let ordered = enumerate(roots).sorted { a, b in
            if a.modified == b.modified { return a.url.path > b.url.path }
            return a.modified > b.modified
        }
        var removed = 0
        var freed: Int64 = 0
        for file in ordered.dropFirst(keep) {
            if (try? FileManager.default.removeItem(at: file.url)) != nil {
                removed += 1
                freed += file.bytes
            }
        }
        return (removed, freed)
    }

    /// 与 Android `humanBytes` 同一套单位与小数位。
    static func humanBytes(_ bytes: Int64) -> String {
        if bytes < 1024 { return "\(bytes) B" }
        if bytes < 1024 * 1024 { return String(format: "%.0f KB", Double(bytes) / 1024.0) }
        if bytes < 1024 * 1024 * 1024 {
            return String(format: "%.1f MB", Double(bytes) / (1024.0 * 1024.0))
        }
        return String(format: "%.2f GB", Double(bytes) / (1024.0 * 1024.0 * 1024.0))
    }

    private static func enumerate(_ roots: [URL]) -> [StorageFile] {
        let fm = FileManager.default
        let keys: [URLResourceKey] = [.isRegularFileKey, .fileSizeKey, .contentModificationDateKey]
        let keySet = Set(keys)
        var seenRoots = Set<String>()
        var out: [StorageFile] = []
        for root in roots {
            let path = root.standardizedFileURL.path
            guard seenRoots.insert(path).inserted else { continue }
            guard let enumerator = fm.enumerator(at: root,
                                                 includingPropertiesForKeys: keys,
                                                 options: [.skipsHiddenFiles]) else { continue }
            for case let url as URL in enumerator {
                guard let values = try? url.resourceValues(forKeys: keySet),
                      values.isRegularFile == true else { continue }
                out.append(StorageFile(url: url,
                                       bytes: Int64(values.fileSize ?? 0),
                                       modified: values.contentModificationDate ?? .distantPast,
                                       bucket: bucket(for: url)))
            }
        }
        return out
    }
}
