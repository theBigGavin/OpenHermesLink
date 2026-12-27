import Foundation
import CryptoKit

/// 证书指纹：只认这一张。
///
/// 直连地址（203.0.113.10:50191）是自签证书，系统信任链里没有它。App 端一直是"钉指纹"：
/// 把叶子证书 DER 做 SHA-256 再 base64，与 Credentials.certPin 比对。Swift 用 URLSession 的
/// 挑战回调做同一件事 —— 不做 TOFU，也不信任系统里任何别的根。
enum CertPin {
    // Swift 6 的并发检查不允许裸的可变全局；这里用锁保护，而不是 nonisolated(unsafe) 了事 ——
    // 这份集合会被 URLSession 的回调线程读、被主线程写。
    private static let lock = NSLock()
    nonisolated(unsafe) private static var pins: Set<String> = []

    static func configure(_ pin: String) {
        configure(pins: pin.isEmpty ? [] : [pin])
    }

    static func configure(pins new: [String]) {
        lock.lock(); defer { lock.unlock() }
        pins = Set(new.filter { !$0.isEmpty })
    }

    static var isActive: Bool {
        lock.lock(); defer { lock.unlock() }
        return !pins.isEmpty
    }

    private static func activePins() -> Set<String> {
        lock.lock(); defer { lock.unlock() }
        return pins
    }

    static func matches(_ trust: SecTrust) -> Bool {
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], !chain.isEmpty else {
            return false
        }
        let der = SecCertificateCopyData(chain[0]) as Data
        let digest = SHA256.hash(data: der)
        let encoded = Data(digest).base64EncodedString()
        guard activePins().contains(encoded) else { return false }
        // 指纹命中即放行 —— 这就是 pinning 的全部语义：身份由指纹证明，主机名和系统根都无关。
        //
        // 为什么不再调 SecTrustEvaluateWithError：直连地址（203.0.113.10:50191）与证书 SAN
        // （*.d.example.com）不匹配，默认策略会以 "The certificate for this server is
        // invalid" 拒绝；换成 basicX509 又因为这张叶子是 CA:TRUE（当初为了让 curl --cacert
        // 能拿它当锚点才这么签的）被判"终端实体不能是 CA"而失败。
        // 所以有效期改成自己查 —— 指纹之外唯一还需要验的东西就是"没过期"。
        // 指纹命中即放行（pinning 的全部语义：身份由指纹证明，与主机名/系统根无关）。
        // 有效期自查，这是指纹之外唯一还需要验的东西。
        // 试过用 SecTrustSetAnchorCertificates 把叶子当锚点重建信任链 —— 对 CA:FALSE 的自签
        // 叶子会被判"锚点不是 CA"而失败，比现在这条路更糟。.app 里 URLSession 自身的校验
        // 过不去（-9802），所以 Mac 走 *.d 域名那张 CA:TRUE 的证书，见 deploy/README-app-hosts.md。
        let notAfter = Self.expiry(of: chain[0])
        if let notAfter, notAfter < Date() {
            Log.write("cert pin matched but leaf expired at \(notAfter)")
            return false
        }
        return true
    }

    /// 只给日志用：当前叶子的指纹（不是秘密，证书本来就是公开的）。
    static func debugPin(_ trust: SecTrust?) -> String? {
        guard let trust,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first else { return nil }
        let der = SecCertificateCopyData(leaf) as Data
        return Data(SHA256.hash(data: der)).base64EncodedString()
    }

    /// 证书的 notAfter。拿不到就返回 nil（不因为解析失败而拒绝已钉住的证书）。
    private static func expiry(of cert: SecCertificate) -> Date? {
        guard let values = SecCertificateCopyValues(cert, [kSecOIDX509V1ValidityNotAfter] as CFArray, nil)
                as? [String: Any],
              let entry = values[kSecOIDX509V1ValidityNotAfter as String] as? [String: Any],
              let date = entry[kSecPropertyKeyValue as String] as? Date else { return nil }
        return date
    }
}

/// URLSession 的挑战回调：遇到钉过的证书时，用指纹代替系统信任链。
final class PinnedSessionDelegate: NSObject, URLSessionDelegate, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        let host = challenge.protectionSpace.host
        guard CertPin.isActive,
              challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust,
              CertPin.matches(trust) else {
            // 记下"为什么没接"：不然客户端只会看到一句 certificate is invalid，
            // 分不清是没配指纹、还是链里取不到叶子、还是指纹对不上。
            Log.write("pin skip host=\(host) active=\(CertPin.isActive) "
                      + "method=\(challenge.protectionSpace.authenticationMethod) "
                      + "leaf=\(CertPin.debugPin(challenge.protectionSpace.serverTrust) ?? "nil")")
            completionHandler(.performDefaultHandling, nil)
            return
        }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }
}
