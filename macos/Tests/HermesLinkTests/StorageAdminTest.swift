import XCTest
@testable import HermesLink

/// 存储统计与清理。对照 Android `StorageAdminTest.kt`：清理必须报告真实释放量，
/// 且只动目标桶；「保留最新 N」先删最旧、最新的一批一个都不碰。
///
/// 先写用例（引用当时不存在的 `StorageAdmin` → 编译失败即红），再补实现到绿。
final class StorageAdminTest: XCTestCase {
    private var root: URL!

    override func setUpWithError() throws {
        root = FileManager.default.temporaryDirectory
            .appendingPathComponent("hl-storage-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        if let root { try? FileManager.default.removeItem(at: root) }
    }

    private func write(_ name: String, bytes: Int, modified: Date? = nil) throws {
        let url = root.appendingPathComponent(name)
        try Data(repeating: 0x41, count: bytes).write(to: url)
        if let modified {
            try FileManager.default.setAttributes([.modificationDate: modified],
                                                  ofItemAtPath: url.path)
        }
    }

    private func bytes(_ bucket: StorageBucket, in report: StorageReport) -> Int64 {
        report.rows.first { $0.bucket == bucket }?.bytes ?? -1
    }

    func testScanBucketsByExtensionAndBytes() throws {
        try write("a.png", bytes: 10)
        try write("b.jpg", bytes: 20)
        try write("c.mp4", bytes: 30)
        try write("d.pdf", bytes: 40)
        try write("e.zip", bytes: 50)
        try write("f.bin", bytes: 60)

        let report = StorageAdmin.scan(roots: [root])

        XCTAssertEqual(bytes(.images, in: report), 30)     // 10 + 20
        XCTAssertEqual(bytes(.videos, in: report), 30)
        XCTAssertEqual(bytes(.documents, in: report), 40)
        XCTAssertEqual(bytes(.archives, in: report), 50)
        XCTAssertEqual(bytes(.other, in: report), 60)
        XCTAssertEqual(report.totalFiles, 6)
        XCTAssertEqual(report.totalBytes, 210)
    }

    func testClearBucketOnlyDeletesThatBucket() throws {
        try write("keep.png", bytes: 10)
        try write("drop.mp4", bytes: 20)

        let freed = StorageAdmin.clear(bucket: .videos, roots: [root])

        XCTAssertEqual(freed, 20)
        XCTAssertTrue(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("keep.png").path))
        XCTAssertFalse(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("drop.mp4").path))
        XCTAssertEqual(StorageAdmin.scan(roots: [root]).totalBytes, 10)
    }

    func testPruneDeletesOldestAndKeepsNewestN() throws {
        let now = Date()
        try write("old.png", bytes: 10, modified: now.addingTimeInterval(-300))
        try write("mid.png", bytes: 20, modified: now.addingTimeInterval(-200))
        try write("new.png", bytes: 30, modified: now.addingTimeInterval(-100))

        let result = StorageAdmin.prune(roots: [root], keepingNewest: 1)

        XCTAssertEqual(result.removed, 2)
        XCTAssertEqual(result.freed, 30)
        XCTAssertTrue(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("new.png").path))
        XCTAssertFalse(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("old.png").path))
        XCTAssertFalse(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("mid.png").path))

        let report = StorageAdmin.scan(roots: [root])
        XCTAssertEqual(report.totalFiles, 1)
        XCTAssertEqual(report.totalBytes, 30)
    }
}
