import XCTest
import Foundation
@testable import HermesLink

// M-375：#373 进度/失败原因 + #374 后台下载（跨视图存活、去重）+ #369 缓存命中不打网关。
//
// 先红：修前根本没有 `MediaDownloadCenter`/`DownloadProgress`/`DownloadFailure` 这些类型，
// 本文件引用它们 → 编译即红；且修前缩略图/大图用 `AsyncImage` 直吃签名直链，没有可观测的网关计数、
// 也没有"离开再回来仍在飞"的台账，下面这些断言无一条成立。
//
// `@MainActor`：`MediaDownloadCenter` 是 `@MainActor` 类，Swift 6 语言模式下非主 actor 上下文
// 里 `MediaDownloadCenter(cache:)` 是编译错误（与 `ComposerDraftTests` 用 `AppState()` 同款）。

/// 网关请求计数（transport 在 `@Sendable` 闭包里调，用锁）。
///
/// 放在**文件作用域**而不是测试类里：`@MainActor` 类的**嵌套类型**是否继承主 actor 隔离，
/// Swift 6 各版本口径不一致；一旦继承，下面 transport 闭包（`@Sendable`、nonisolated）里的
/// `counter.bump()` / `await gate.wait()` 就会变成"非隔离上下文同步调主 actor 方法"的编译错误。
/// 放文件作用域即明确 nonisolated，和嵌套语义无关（`private` 顶层 = 文件级，不与其他测试文件撞名）。
private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    func bump() { lock.lock(); n += 1; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return n }
}

/// 闸门：把 transport 卡在"下载中"，直到测试放行 —— 模拟"视图离开时下载还在跑"。
private final class Gate: @unchecked Sendable {
    private let lock = NSLock()
    private var cont: CheckedContinuation<Void, Never>?
    private var opened = false
    func wait() async {
        await withCheckedContinuation { c in
            lock.lock()
            if opened { lock.unlock(); c.resume(); return }
            cont = c; lock.unlock()
        }
    }
    func open() {
        lock.lock(); opened = true; let c = cont; cont = nil; lock.unlock()
        c?.resume()
    }
}

@MainActor
final class MediaDownloadTests: XCTestCase {
    private func cache() -> MediaImageCache {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("hl-dl-\(UUID().uuidString)", isDirectory: true)
        return MediaImageCache(root: root, limitBytes: 1_000_000)
    }

    /// 有界等待：让出执行权直到 `cond` 为真（或超时），避免测试挂死。
    private func waitUntil(_ cond: () -> Bool) async {
        var spins = 0
        while !cond(), spins < 200_000 {
            await Task.yield()
            spins += 1
        }
        XCTAssertTrue(cond(), "等待超时：transport 始终没被进入")
    }

    /// #373：进度 = 已下/总量；剩余时间由时钟线性外推。
    func testProgressFractionAndRemaining() {
        let t0 = Date(timeIntervalSince1970: 1_000)
        let p = DownloadProgress(received: 250, total: 1_000, startedAt: t0,
                                 updatedAt: t0.addingTimeInterval(5))
        XCTAssertEqual(p.fraction, 0.25)
        XCTAssertEqual(p.remainingSeconds, 15, "已下 250B/5s，剩 750B → 还要 15s")
        XCTAssertNil(DownloadProgress(received: 5, total: nil, startedAt: t0, updatedAt: t0).fraction,
                     "总量未知 → 不给比例")
        XCTAssertEqual(DownloadProgress(received: 2_000, total: 1_000, startedAt: t0,
                                        updatedAt: t0.addingTimeInterval(1)).fraction, 1,
                       "超量也不越界（钳到 1）")
    }

    /// #373：失败原因归类（HTTP 码 / 超时 / 离线 / 取消 / 磁盘）。
    func testFailureReasonClassification() {
        XCTAssertNil(DownloadFailure.classify(status: 200), "2xx 不是失败")
        XCTAssertEqual(DownloadFailure.classify(status: 404), .http(404))
        XCTAssertEqual(DownloadFailure.classify(GatewayError(status: 403, body: "")), .http(403))
        XCTAssertEqual(DownloadFailure.classify(URLError(.timedOut)), .timeout)
        XCTAssertEqual(DownloadFailure.classify(URLError(.notConnectedToInternet)), .offline)
        XCTAssertEqual(DownloadFailure.classify(CancellationError()), .cancelled)
        XCTAssertFalse(DownloadFailure.cancelled.isRetryable, "取消是用户意图，不自动重试")
        XCTAssertEqual(DownloadFailure.http(500).reason, "服务器返回 HTTP 500")
    }

    /// #369：命中缓存不打网关 —— 网关请求计数保持 1。
    func testCacheHitDoesNotHitGateway() async {
        let center = MediaDownloadCenter(cache: cache())
        let counter = Counter()
        let bytes = Data(repeating: 7, count: 128)
        let transport: MediaDownloadCenter.Transport = { _, _ in
            counter.bump()
            return bytes
        }
        _ = await center.load("m", transport: transport)
        _ = await center.load("m", transport: transport)
        XCTAssertEqual(counter.value, 1, "第二次命中的是本地缓存，不该再打网关")
        let fetches = center.fetchCount
        XCTAssertEqual(fetches, 1, "台账的网关计数口径一致")
    }

    /// #374：同一 mediaId 并发只打一次网关（合并到同一份任务）。
    func testConcurrentLoadsDeduplicate() async {
        let center = MediaDownloadCenter(cache: cache())
        let counter = Counter()
        let gate = Gate()
        let bytes = Data(repeating: 3, count: 64)
        let transport: MediaDownloadCenter.Transport = { _, _ in
            counter.bump()
            await gate.wait()
            return bytes
        }
        async let a = center.load("m", transport: transport)
        async let b = center.load("m", transport: transport)
        await waitUntil { counter.value >= 1 }
        gate.open()
        let (ra, rb) = await (a, b)
        XCTAssertEqual(ra, bytes)
        XCTAssertEqual(rb, bytes)
        XCTAssertEqual(counter.value, 1, "并发合并到同一份下载")
    }

    /// #374：视图离开（取消等待）不打断后台下载；重进拿到的还是同一份，网关只被打了 1 次。
    func testDownloadSurvivesCallerCancel() async {
        let center = MediaDownloadCenter(cache: cache())
        let counter = Counter()
        let gate = Gate()
        let bytes = Data(repeating: 9, count: 32)
        let transport: MediaDownloadCenter.Transport = { _, _ in
            counter.bump()
            await gate.wait()
            return bytes
        }
        let leave = Task { await center.load("m", transport: transport) }
        await waitUntil { counter.value >= 1 }        // 已进到下载
        leave.cancel()                                 // 视图离开
        async let reint = center.load("m", transport: transport)   // 重进
        gate.open()
        let again = await reint
        XCTAssertEqual(again, bytes, "重进拿到仍在飞的那一份下载")
        _ = await leave.value
        XCTAssertEqual(counter.value, 1, "离开不打断、不重复下载")
    }

    /// M-457：文件附件走同一份台账 —— 进度来自传输层真实字节、离开（取消等待）不打断、
    /// 完成拿到本地 URL；重进合并到同一份，网关只被打了 1 次。
    func testFileDownloadProgressAndSurvival() async {
        let center = MediaDownloadCenter(cache: cache())
        let counter = Counter()
        let gate = Gate()
        let dest = FileManager.default.temporaryDirectory
            .appendingPathComponent("hl-file-\(UUID().uuidString).bin")
        let transport: MediaDownloadCenter.FileTransport = { _, onProgress in
            counter.bump()
            onProgress(50, 100)
            await gate.wait()
            onProgress(100, 100)
            try Data(repeating: 1, count: 100).write(to: dest)
            return dest
        }
        let leave = Task { await center.loadFile("f", transport: transport) }
        await waitUntil { center.job("f")?.progress?.received == 50 }
        XCTAssertEqual(center.job("f")?.progress?.fraction, 0.5, "进度 = 真实 received/total，不是无限转圈")
        leave.cancel()                                  // 视图离开
        async let reint = center.loadFile("f", transport: transport)   // 重进
        gate.open()
        let url = await reint
        XCTAssertEqual(url, dest, "重进拿到仍在飞的那一份，落盘到带名字的本地路径")
        _ = await leave.value
        XCTAssertEqual(counter.value, 1, "离开不打断、不重复下载")
        try? FileManager.default.removeItem(at: dest)
    }
}
