import CommonCrypto
import Foundation

/// PIN 锁（mac）。逐条对齐 Android 的 `Pin.kt` / `PinStore`：
///
/// * PIN **本身不落盘**，只存 PBKDF2-HMAC-SHA256（120k 轮、256 位）与每台机器随机的 16 字节 salt；
///   4–6 位数字的键空间很小，靠迭代次数让"偷到哈希"变得不划算。
/// * 连续 5 次错误 → 冷却 30 秒（存 `lockedUntil`，不是内存里的计数器：重启也照样生效）。
/// * 只额外存 PIN 的**长度**，用于"输满最后一位就自动提交"，不存 PIN。
/// * 这是界面门，不是第二个凭据：设备密钥仍在本地凭据文件里，协议里没有 PIN。
enum Pin {
    static let iterations: UInt32 = 120_000
    static let keyBits = 256
    static let saltBytes = 16

    struct Stored: Codable, Equatable {
        var hash: String
        var salt: String
        var length: Int
        var failures: Int = 0
        var lockedUntil: Double = 0
    }

    static func derive(pin: String, saltB64: String? = nil) -> (hash: String, salt: String) {
        var saltData: Data
        if let saltB64, let d = Data(base64Encoded: saltB64) {
            saltData = d
        } else {
            var bytes = [UInt8](repeating: 0, count: saltBytes)
            _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
            saltData = Data(bytes)
        }
        var derived = [UInt8](repeating: 0, count: keyBits / 8)
        let pinBytes = Array(pin.utf8)
        let status = saltData.withUnsafeBytes { saltPtr -> Int32 in
            CCKeyDerivationPBKDF(
                CCPBKDFAlgorithm(kCCPBKDF2),
                pin, pinBytes.count,
                saltPtr.bindMemory(to: UInt8.self).baseAddress, saltData.count,
                CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256),
                iterations,
                &derived, derived.count)
        }
        precondition(status == kCCSuccess, "PBKDF2 failed: \(status)")
        return (Data(derived).base64EncodedString(), saltData.base64EncodedString())
    }

    static func verify(pin: String, stored: Stored) -> Bool {
        let (candidate, _) = derive(pin: pin, saltB64: stored.salt)
        return candidate == stored.hash
    }
}

/// 落盘位置与 Android 的 SharedPreferences 对应：本地文件，权限 600。
/// 不放 Keychain 的原因：无 GUI 会话（ssh 里跑 `--selftest --pin`）取不到 Keychain 授权，
/// 而这里存的是**哈希**不是凭据本身。
final class PinStore {
    static let maxFailures = 5
    static let cooldown: TimeInterval = 30
    /// 离开超过这么久就重新上锁（与 Android `RELOCK_AFTER_MS` 一致）。
    static let relockAfter: TimeInterval = 60

    private let url: URL
    private var stored: Pin.Stored?

    init(url: URL? = nil) {
        if let url {
            self.url = url
        } else {
            let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
                .appendingPathComponent("HermesLink", isDirectory: true)
            try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
            self.url = base.appendingPathComponent("pin.json")
        }
        load()
    }

    private func load() {
        guard let data = try? Data(contentsOf: url) else { stored = nil; return }
        stored = try? JSONDecoder().decode(Pin.Stored.self, from: data)
    }

    private func save() {
        guard let stored else {
            try? FileManager.default.removeItem(at: url)
            return
        }
        if let data = try? JSONEncoder().encode(stored) {
            try? data.write(to: url, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        }
    }

    /// 自测要能证明"PIN 本身不落盘"：只暴露路径，不暴露内容。
    var storagePath: String { url.path }

    var isEnabled: Bool { stored != nil }
    var pinLength: Int? { stored?.length }
    var failures: Int { stored?.failures ?? 0 }
    var lockedUntil: Date? {
        guard let t = stored?.lockedUntil, t > 0 else { return nil }
        return Date(timeIntervalSince1970: t)
    }

    func setPin(_ pin: String) {
        let (hash, salt) = Pin.derive(pin: pin)
        stored = Pin.Stored(hash: hash, salt: salt, length: pin.count)
        save()
        Log.write("pin: 已设置（长度 \(pin.count)）")
    }

    func disable() {
        stored = nil
        save()
        Log.write("pin: 已关闭")
    }

    enum CheckResult: Equatable {
        case ok
        case wrong(remaining: Int)
        case cooling(seconds: Int)
    }

    func check(_ pin: String, now: Date = Date()) -> CheckResult {
        guard var s = stored else { return .ok }      // 没设 PIN 就等于没锁
        if s.lockedUntil > now.timeIntervalSince1970 {
            let secs = Int((s.lockedUntil - now.timeIntervalSince1970).rounded(.up))
            return .cooling(seconds: secs)
        }
        if Pin.verify(pin: pin, stored: s) {
            s.failures = 0
            s.lockedUntil = 0
            stored = s
            save()
            Log.write("pin: 解锁成功")
            return .ok
        }
        s.failures += 1
        if s.failures >= Self.maxFailures {
            s.failures = 0
            s.lockedUntil = now.addingTimeInterval(Self.cooldown).timeIntervalSince1970
            Log.write("pin: 连续 \(Self.maxFailures) 次错误 → 冷却 \(Int(Self.cooldown))s")
            stored = s
            save()
            return .cooling(seconds: Int(Self.cooldown))
        }
        stored = s
        save()
        Log.write("pin: 密码错误（剩 \(Self.maxFailures - s.failures) 次）")
        return .wrong(remaining: Self.maxFailures - s.failures)
    }
}
