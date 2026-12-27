import AppKit
import CryptoKit
import Foundation

/// 自更新：查网关 → 下载 dmg → 校验 sha256 → 换掉 /Applications 里的旧包 → 重启。
///
/// 为什么要换包而不是"下载完让用户自己拖"：每次改完都要手动替换，是桌面端最贵的一步。
/// 但换包必须由**别的进程**做 —— 自己正在运行的可执行文件被删改，macOS 会留下半死的
/// 进程（代码页已不在磁盘上）。所以这里落一个 shell 脚本、退出去、让它接手。
struct AppRelease {
    let version: String
    let build: Int
    let url: String
    /// 备用地址（走公网隧道、公信 CA）。直连端点用自签证书，打进 .app 之后系统可能在
    /// 握手前就拒绝（-9802 no root cert），所以必须有一条不依赖自签链的退路。
    let urlPublic: String
    let sha256: String
    let size: Int64
    let notes: String
}

enum UpdaterError: LocalizedError {
    case badManifest
    case checksumMismatch(expected: String, actual: String)
    case notWritable(String)
    case noAppInImage

    var errorDescription: String? {
        switch self {
        case .badManifest: return "更新清单格式不对"
        case .checksumMismatch(let e, let a): return "sha256 不匹配（期望 \(e.prefix(12))…，实际 \(a.prefix(12))…）"
        case .notWritable(let p): return "没有写入权限：\(p)（把 App 放到 /Applications 再试）"
        case .noAppInImage: return "dmg 里没有 .app"
        }
    }
}

@MainActor
final class Updater: ObservableObject {
    @Published private(set) var release: AppRelease?
    @Published private(set) var checking = false
    @Published private(set) var installing = false
    @Published private(set) var lastError: String?
    /// 下载进度 0…1；nil = 没在下载。设置页与其他界面都读它。
    @Published private(set) var progress: Double?
    /// 已经落盘、可直接安装的包（换包不再重新下载）。
    @Published private(set) var cachedImage: URL?

    /// 四态（HO-3）：可更新 / 下载中 / 已下载 / 失败。
    /// 为什么要有显式状态而不是让界面各自 if：Android 与 mac 的措辞与判据必须一致，
    /// 状态迁移也要能在日志里对账（`update state=`）。
    enum Phase: String {
        case idle, available, downloading, ready, failed
    }
    @Published private(set) var phase: Phase = .idle
    @Published private(set) var bytesDone: Int64 = 0
    @Published private(set) var bytesTotal: Int64 = 0
    /// 实际下载源：直连 / 隧道（owner 要看得见在走哪条路）。
    @Published private(set) var source: String?
    /// 失败重试计数（1…maxAttempts）。
    @Published private(set) var attempts = 0
    let maxAttempts = 3

    /// 更新检查 / 下载专用请求超时。**不要**复用通用 `GatewayAPI` 的超时（默认 30s）——
    /// 聊天/联系人那些请求要"快失败、快重试"，而更新路径的原则是"宁可多等，也别把网络抖动
    /// 报成失败"。依据（M-380，2026-11-20 在 m1 实测）：带 App 自己的 device 凭据从 m1 请求
    /// `https://gateway.example.com/api/v1/app-version?platform=macos`，连测三次 =
    /// **5.41s / 30s 卡死 / 30s 连接超时**（服务端内容本身正确：HTTP 200 + 0.7.95/412 清单）。
    /// 所以 4s 与 30s 都不够；取 **60s**：容得下最坏一次 30s 建连再加一趟清单往返，且仍是有限上界。
    static let transferTimeout: TimeInterval = 60
    /// 复用已下载包（sha256 命中）的次数 —— 自测与诊断都读它。
    @Published private(set) var reuseHits = 0
    /// 自测读数：状态迁移轨迹（只有 CLI 自测读它）。
    @Published private(set) var phaseTrace: [String] = []

    private func setPhase(_ p: Phase, _ why: String = "") {
        if phase != p {
            phase = p
            phaseTrace.append(p.rawValue)
        }
        Log.write("update state=\(p.rawValue) build=\(release?.build ?? 0) why=\(why)")
    }

    /// 失败后重试（界面上的「重试 n/3」）：清掉错误，重跑一次下载。
    /// 没有清单可下（release == nil，说明失败发生在"检查"这一步）时重试的是**检查**，
    /// 否则会对着一个不存在的 release 走下载、再次抛 badManifest，永远好不了。
    func retry() async {
        lastError = nil
        attempts = 0
        if release == nil {
            await check()
            return
        }
        setPhase(.downloading, "retry requested")
        _ = try? await ensureDownloaded()
    }

    /// 自测用：把清单直接装进来，走真实的下载/验签/落盘路径，但不碰网关。
    func loadTestRelease(_ r: AppRelease) {
        release = r
        setPhase(.available, "test-manifest")
    }
    private var prefetchTask: Task<Void, Never>?

    private var api: GatewayAPI?

    func bind(_ api: GatewayAPI?) { self.api = api }

    /// 当前包的版本与构建号（Info.plist；从 `swift run` 直接跑时都缺，按 0 处理）。
    static var currentVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "dev"
    }

    static var currentBuild: Int {
        Int((Bundle.main.infoDictionary?["CFBundleVersion"] as? String) ?? "") ?? 0
    }

    func check() async {
        guard !checking else { return }
        // 未配对 / 还没连上时也要**说出来**：静默 return 时 phase 留在 .idle、release 仍是 nil，
        // 界面会把它渲染成「已是最新」——检查根本没跑，却看着像"查过了，没有新版本"（M-380）。
        guard let api else {
            lastError = "尚未连接到网关，无法检查更新（请先完成配对并保持在线）"
            setPhase(.failed, "no api")
            return
        }
        checking = true
        defer { checking = false }
        do {
            let o = try await api.request("/api/v1/app-version?platform=macos")
            // 走 protocol/ 生成的类型：以前这里读 `build`，Android 读 `version_code`，网关哪天只发
            // 一个，另一端就静默拿到 0（更新提示整块不出现，不报错）。现在网关两种都发（见
            // `_normalize_release`），客户端只认契约里的一套。
            let v = try WireJSON.decode(Proto.HttpAppVersion.self, from: o)
            // 清单为空 = 网关没有配发布（合法状态）：这是"查过了、没有新版本"，
            // 必须回到 .idle 并清掉上一次的错误，否则会一直挂着「检查失败」。
            guard v.version_code > 0, !v.url.isEmpty else {
                release = nil
                lastError = nil
                setPhase(.idle, "manifest-empty")
                return
            }
            let r = AppRelease(version: v.version_name,
                               build: v.version_code,
                               url: v.url,
                               urlPublic: v.url_public ?? "",
                               sha256: v.sha256 ?? "",
                               size: v.size ?? 0,
                               notes: v.notes ?? "")
            // 只有真的更新才提示；同号或更旧的包（本地自己打的）不算。
            release = bash(v.version_code > Self.currentBuild) ? r : nil
            if release != nil { setPhase(.available, "manifest") } else { setPhase(.idle, "已是最新") }
            lastError = nil
            // 查到就下：用户点「更新」时不用再等 20MB。任务挂在 Updater 自己身上，
            // 关掉设置页不影响它 —— 与手机端 AppUpdate 同一条规则。
            if release != nil { prefetch() }
        } catch {
            // 失败必须切到 .failed（带原因）：旧写法只写 lastError、phase 留在 .idle，
            // 而 `SettingsView.updateRow` 在 `release == nil` 时恒渲染「已是最新」——
            // "网络坏了"于是被呈现成"已是最新"（M-380 的根因三）。四态口径与 Android `AppUpdate` 一致。
            lastError = error.localizedDescription
            setPhase(.failed, "check failed: \(error.localizedDescription)")
        }
    }


    /// 升级包缓存目录。用 Caches 而不是临时目录：临时目录会被系统清掉，
    /// 而"已经下好但还没装"的包正好要跨重启存活。
    /// `nonisolated`：存储页要在非主线程/纯函数里扫描同一目录，路径计算不碰任何状态。
    nonisolated static var cacheDir: URL {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("HermesLink/updates", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static func cachePath(build: Int) -> URL {
        cacheDir.appendingPathComponent("HermesLink-\(build).dmg")
    }

    private static func sha256OfFile(_ url: URL) -> String? {
        guard let fh = try? FileHandle(forReadingFrom: url) else { return nil }
        defer { try? fh.close() }
        var hasher = SHA256()
        while true {
            let chunk = (try? fh.read(upToCount: 1 << 20)) ?? nil
            guard let chunk, !chunk.isEmpty else { break }
            hasher.update(data: chunk)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// 已有同 sha256 的包就不再下载（半截文件会被删掉重下）。
    private func cachedValid(_ release: AppRelease) -> URL? {
        let path = Self.cachePath(build: release.build)
        guard FileManager.default.fileExists(atPath: path.path) else { return nil }
        guard !release.sha256.isEmpty else { return path }
        guard let digest = Self.sha256OfFile(path), digest.lowercased() == release.sha256.lowercased() else {
            Log.write("update: 缓存包 sha256 不符，删除重下")
            try? FileManager.default.removeItem(at: path)
            return nil
        }
        return path
    }

    /// 后台预下载：幂等，正在下或已下好时什么都不做。
    func prefetch() {
        guard let release else { return }
        if cachedImage != nil || prefetchTask != nil { return }
        if let hit = cachedValid(release) {
            cachedImage = hit
            return
        }
        prefetchTask = Task { [weak self] in
            defer { Task { @MainActor in self?.prefetchTask = nil } }
            do {
                let url = try await self?.ensureDownloaded()
                await MainActor.run { self?.cachedImage = url }
            } catch {
                await MainActor.run { self?.progress = nil }
                Log.write("update prefetch failed: \(error.localizedDescription)")
            }
        }
    }

    /// 确保包在本地：有同 sha256 的直接返回，否则流式下载到 .part 再验签改名。
    /// 失败最多重试 `maxAttempts` 次（状态留在 downloading），用完才进 failed。
    func ensureDownloaded() async throws -> URL {
        guard let release else { throw UpdaterError.badManifest }
        if let hit = cachedValid(release) {
            let size = (try? FileManager.default.attributesOfItem(atPath: hit.path)[.size] as? Int64) ?? 0
            await MainActor.run {
                self.cachedImage = hit
                self.bytesTotal = size
                self.bytesDone = size
                self.reuseHits += 1
                self.setPhase(.ready, "cache-hit sha=\(release.sha256.prefix(12))")
            }
            Log.write("update: 复用已下载的 \(hit.lastPathComponent) sha256=\(release.sha256.prefix(12))")
            return hit
        }

        var last: Error?
        for attempt in 1...maxAttempts {
            await MainActor.run { self.attempts = attempt }
            do {
                return try await downloadOnce(release)
            } catch {
                last = error
                Log.write("update attempt \(attempt)/\(maxAttempts) failed: \(error.localizedDescription)")
                if attempt < maxAttempts {
                    await MainActor.run { self.setPhase(.downloading, "retry \(attempt)") }
                    try? await Task.sleep(nanoseconds: 400_000_000)
                }
            }
        }
        await MainActor.run {
            self.progress = nil
            self.lastError = last?.localizedDescription
            self.setPhase(.failed, last?.localizedDescription ?? "unknown")
        }
        throw last ?? UpdaterError.badManifest
    }

    /// 一次完整的下载尝试：直连 → 隧道，验 sha256，落到缓存目录。
    private func downloadOnce(_ release: AppRelease) async throws -> URL {
        let dest = Self.cachePath(build: release.build)
        let part = dest.appendingPathExtension("part")
        try? FileManager.default.removeItem(at: part)
        var last: Error?
        let startedAt = Date()

        for candidate in [release.url, release.urlPublic] where !candidate.isEmpty {
            let label = candidate == release.url ? "直连" : "隧道"
            do {
                await MainActor.run {
                    self.source = label
                    self.progress = 0
                    self.bytesDone = 0
                    self.bytesTotal = max(0, release.size)
                    self.setPhase(.downloading, "start \(label)")
                }
                try await stream(candidate, to: part) { done, total in
                    Task { @MainActor [weak self] in
                        guard let self else { return }
                        self.bytesDone = done
                        if total > 0 { self.bytesTotal = total }
                        let denom = total > 0 ? total : max(release.size, 1)
                        self.progress = denom > 0 ? min(max(Double(done) / Double(denom), 0), 1) : 0
                    }
                }
                let digest = Self.sha256OfFile(part) ?? ""
                if !release.sha256.isEmpty && digest.lowercased() != release.sha256.lowercased() {
                    try? FileManager.default.removeItem(at: part)
                    throw UpdaterError.checksumMismatch(expected: release.sha256, actual: digest)
                }
                if FileManager.default.fileExists(atPath: dest.path) {
                    try? FileManager.default.removeItem(at: dest)
                }
                try FileManager.default.moveItem(at: part, to: dest)
                let secs = Date().timeIntervalSince(startedAt)
                let bytes = (try? FileManager.default.attributesOfItem(atPath: dest.path)[.size] as? Int64) ?? 0
                let kbps = secs > 0 ? Int(Double(bytes) / 1024.0 / secs) : 0
                await MainActor.run {
                    self.progress = nil
                    self.cachedImage = dest
                    self.bytesTotal = bytes
                    self.bytesDone = bytes
                    self.setPhase(.ready, "\(label) \(bytes) B in \(String(format: "%.1fs", secs)) (\(kbps) KB/s)")
                }
                Log.write("update: 下载完成 \(dest.lastPathComponent) \(bytes) B in "
                          + String(format: "%.1fs", secs) + " (\(kbps) KB/s) 源=\(label)")
                return dest
            } catch {
                last = error
                try? FileManager.default.removeItem(at: part)
                Log.write("update download failed on \(URL(string: candidate)?.host ?? "?") (\(label)): \(error.localizedDescription)")
            }
        }
        throw last ?? UpdaterError.badManifest
    }

    /// 下载到文件：有网关客户端就复用它的连接（证书固定、可断点提示），
    /// 没有（`--selftest --update-states` 用本地假包源）就直接走 URLSession。
    private func stream(_ urlString: String, to part: URL,
                        progress: @escaping @Sendable (Int64, Int64) -> Void) async throws {
        if let api {
            try await api.downloadFile(urlString, to: part) { done, total in progress(Int64(done), Int64(total)) }
            return
        }
        guard let url = URL(string: urlString) else { throw UpdaterError.badManifest }
        let (tmp, response) = try await URLSession.shared.download(from: url)
        if let http = response as? HTTPURLResponse, http.statusCode >= 400 {
            throw UpdaterError.badManifest
        }
        try? FileManager.default.removeItem(at: part)
        try FileManager.default.moveItem(at: tmp, to: part)
        let size = (try? FileManager.default.attributesOfItem(atPath: part.path)[.size] as? Int64) ?? 0
        progress(size, size)
    }

    /// 依次尝试直连 → 隧道，返回下载到的字节和实际用的地址。
    private func fetch(_ release: AppRelease) async throws -> (Data, String) {
        guard let api else { throw UpdaterError.badManifest }
        var last: Error?
        let startedAt = Date()
        for candidate in [release.url, release.urlPublic] where !candidate.isEmpty {
            do {
                let data = try await api.download(candidate)
                return (data, candidate)
            } catch {
                last = error
                Log.write("update download failed on \(URL(string: candidate)?.host ?? "?"): \(error.localizedDescription)")
            }
        }
        throw last ?? UpdaterError.badManifest
    }

    /// 只跑到"验签、挂载、找到 .app"为止，不换包、不退出。
    /// 换包那一步会杀掉自己、换掉 /Applications 里的包、再拉起来 —— 无人值守时不能自动跑。
    func dryRunInstall() async -> String {
        guard let release else { return "没有可用更新" }
        do {
            // 走和正式安装同一条路径（缓存 → 校验 → 挂载），这样干跑才能真正验证"不重复下载"。
            let tmp = try await ensureDownloaded()
            let mount = try mount(tmp)
            defer { detach(mount) }
            guard let app = findApp(in: mount) else { return "dmg 里没有 .app" }
            let size = (try? FileManager.default.attributesOfItem(atPath: tmp.path)[.size] as? Int) ?? 0
            return "干跑通过：\(size ?? 0) B，sha256 一致，缓存 \(tmp.lastPathComponent)，包名 \((app as NSString).lastPathComponent)"
        } catch {
            return "干跑失败：\(error.localizedDescription)"
        }
    }

    func install() async {
        guard let release, !installing else { return }
        installing = true
        lastError = nil
        defer { installing = false }

        let dest = Bundle.main.bundlePath
        // 从 `swift run` 起来的没有 .app，换包无从谈起 —— 直接说清楚，别装作在更新。
        guard dest.hasSuffix(".app") else {
            lastError = "当前不是以 .app 方式运行，无法自更新（用 make_app.sh 打出来的包才行）"
            return
        }
        let parent = (dest as NSString).deletingLastPathComponent
        guard FileManager.default.isWritableFile(atPath: parent) else {
            lastError = UpdaterError.notWritable(parent).localizedDescription
            return
        }

        do {
            // 不重新下载：用后台已经下好、且 sha256 已核对过的那一份。
            let tmp = try await ensureDownloaded()
            let mount = try mount(tmp)
            defer { detach(mount) }
            guard let app = findApp(in: mount) else { throw UpdaterError.noAppInImage }

            // 换包脚本：等本进程退出 → 替换 → 重新打开。跑在独立会话里，所以 App 退出了它也活着。
            let script = """
            #!/bin/bash
            set -e
            # 等旧进程真正退出（最多 30s），否则 rm 掉的是一个还在运行的可执行文件。
            for i in $(seq 1 150); do
              kill -0 \(ProcessInfo.processInfo.processIdentifier) 2>/dev/null || break
              sleep 0.2
            done
            rm -rf "\(dest)"
            /usr/bin/ditto "\(app)" "\(dest)"
            /usr/bin/xattr -dr com.apple.quarantine "\(dest)" 2>/dev/null || true
            /usr/bin/open "\(dest)"
            """
            let scriptURL = FileManager.default.temporaryDirectory
                .appendingPathComponent("hermeslink-update-\(UUID().uuidString).sh")
            try script.write(to: scriptURL, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: scriptURL.path)

            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/bash")
            p.arguments = [scriptURL.path]
            try p.run()

            Log.write("update: 交给外部脚本换包，退出重启（\(Self.currentVersion) → \(release.version)）")
            // CLI 模式（--update-install）里没有 NSApplication，terminate 是个空操作 ——
            // 进程不退，外部脚本就会一直等这个 PID，看起来像卡死。所以按有没有 NSApp 分流。
            if NSApp == nil { exit(0) } else { NSApp.terminate(nil) }
        } catch {
            lastError = error.localizedDescription
            Log.write("update failed: \(error.localizedDescription)")
        }
    }

    // MARK: - dmg

    private func mount(_ dmg: URL) throws -> URL {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/hdiutil")
        p.arguments = ["attach", dmg.path, "-nobrowse", "-readonly", "-noverify", "-plist"]
        let out = Pipe()
        p.standardOutput = out
        try p.run()
        p.waitUntilExit()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        let plist = (try? PropertyListSerialization.propertyList(from: data, format: nil)) as? [String: Any]
        guard let entities = plist?["system-entities"] as? [[String: Any]] else {
            throw UpdaterError.noAppInImage
        }
        // 只认"有挂载点"的那一条（.dmg 里还有分区条目，没有 mount-point）。
        guard let mp = entities.compactMap({ $0["mount-point"] as? String }).first else {
            throw UpdaterError.noAppInImage
        }
        return URL(fileURLWithPath: mp)
    }

    private func detach(_ mount: URL) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/hdiutil")
        p.arguments = ["detach", mount.path, "-quiet"]
        try? p.run()
        p.waitUntilExit()
    }

    private func findApp(in mount: URL) -> String? {
        let items = (try? FileManager.default.contentsOfDirectory(atPath: mount.path)) ?? []
        return items.filter { $0.hasSuffix(".app") }
            .map { mount.appendingPathComponent($0).path }
            .first
    }

    private func bash(_ v: Bool) -> Bool { v }
}
