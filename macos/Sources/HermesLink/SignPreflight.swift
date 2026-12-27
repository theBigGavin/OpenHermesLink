import Foundation

/// M-5（#58）：打包签名前置检查。
///
/// m1 停在登录窗口时 `/dev/console` 属主是 **root**，登录 keychain 锁着，`codesign --sign`
/// 只会抛 `errSecInternalComponent` —— 真因看不出来，容易被当成「证书坏了」。这里在签名前
/// 判 console 用户 + keychain 可用性并给可执行提示。只判「能不能用」，不读任何私钥内容。
enum SignPreflight {
    enum ConsoleUser: Equatable { case guiUser(String), loginWindow, unknown(String) }
    enum KeychainState: Equatable { case usable, locked, identityMissing, unknown(String) }
    /// 判定结果要能区分**状态**与**故障**（#259）：
    /// - `.notSpecified` / `.adHoc` 是正常状态（没传身份 / 明确要 ad-hoc），不是错误；
    /// - `.ok` 是「指定了身份且钥匙串里确实有」；
    /// - `.blocked` 是故障（指定了身份但前置不满足）。
    enum Verdict: Equatable { case ok, notSpecified, adHoc, blocked(String) }

    /// 纯判定表（单测锁住）。未传身份 → `.notSpecified`；`-` → `.adHoc`；两者都不需要钥匙串。
    static func evaluate(identity: String, console: ConsoleUser, keychain: KeychainState) -> Verdict {
        if identity.isEmpty { return .notSpecified }
        if identity == "-" { return .adHoc }
        // 停在登录窗口 → 登录 keychain 必锁；这是 m1 上 errSecInternalComponent 的根因，优先报它。
        if case .loginWindow = console {
            return .blocked("""
            /dev/console 属主是 root：机器停在登录窗口，登录 keychain 没解锁。
            此时 codesign --sign "\(identity)" 会以 errSecInternalComponent 失败（真因不是证书）。
            处理：在图形会话里登录后再打包，或改用 ad-hoc（不传 --identity / SIGN_IDENTITY）。
            """)
        }
        switch keychain {
        case .usable:
            return .ok
        case .locked:
            return .blocked("""
            登录 keychain 锁着（security 报 "User interaction is not allowed"）。
            处理：在图形会话里解锁钥匙串后重跑；SSH 下拿不到解锁态。
            """)
        case .identityMissing:
            return .blocked("""
            签名身份不存在（故障）：钥匙串里没有 "\(identity)"（security find-identity -v -p codesigning 无此条目）。
            处理：用该命令列出的身份名，或先导入对应证书；要 ad-hoc 就不要传 --identity。
            """)
        case .unknown(let why):
            if case .unknown(let c) = console { return .blocked("无法判断 console 用户（\(c)）与 keychain（\(why)）") }
            return .blocked("无法判断 keychain 状态：\(why)")
        }
    }

    /// `stat -f %Su /dev/console` 的原始输出 → 用户分类。root / 空 = 停在登录窗口。
    static func consoleUser(rawOwner: String) -> ConsoleUser {
        let u = rawOwner.trimmingCharacters(in: .whitespacesAndNewlines)
        if u.isEmpty || u == "root" { return .loginWindow }
        return .guiUser(u)
    }

    /// security 两条探测的原始输出 → keychain 分类。「用户交互不允许」= 锁着。
    static func keychainState(identity: String, findIdentityOutput: String,
                              findIdentityStatus: Int32, showInfoOutput: String) -> KeychainState {
        let probe = findIdentityOutput + "\n" + showInfoOutput
        if probe.contains("User interaction is not allowed") { return .locked }
        if findIdentityStatus != 0 { return .unknown("find-identity exit=\(findIdentityStatus)") }
        if findIdentityOutput.contains(identity) { return .usable }
        return .identityMissing
    }

    /// 真机读：`HermesLink --sign-preflight <身份>`。0=可签名（含未指定/ad-hoc 的正常状态），1=前置不满足（stderr 给提示原文）。
    static func runAndExit(identity: String) -> Never {
        // 先判是否需要钥匙串探测：未指定身份 / 显式 ad-hoc 与钥匙串无关，
        // 探测只会打印误导性的 `keychain=identityMissing`（#259，读起来像故障）。
        // 这两种是**状态**，明确报出来直接放行。
        let pre = evaluate(identity: identity, console: .unknown("未探测"), keychain: .unknown("未探测"))
        switch pre {
        case .notSpecified:
            Log.out("""
            sign-preflight: ok — 未指定签名身份（非故障）。
            要正式签名：传 --identity <名字>（列可用身份：security find-identity -v -p codesigning）。
            要显式 ad-hoc：传 --identity -。
            """)
            exit(0)
        case .adHoc:
            Log.out("sign-preflight: ok — 显式 ad-hoc（--identity -），不需要钥匙串（非故障）。")
            exit(0)
        case .ok, .blocked:
            break
        }
        let owner = run("/usr/bin/stat", ["-f", "%Su", "/dev/console"]).out
        let find = run("/usr/bin/security", ["find-identity", "-v", "-p", "codesigning"])
        let info = run("/usr/bin/security",
                       ["show-keychain-info", NSHomeDirectory() + "/Library/Keychains/login.keychain-db"])
        let console = consoleUser(rawOwner: owner)
        let kc = keychainState(identity: identity, findIdentityOutput: find.out,
                               findIdentityStatus: find.status, showInfoOutput: info.out)
        switch evaluate(identity: identity, console: console, keychain: kc) {
        case .ok:
            Log.out("sign-preflight: ok identity=\"\(identity)\" console=\(console) keychain=\(kc)")
            exit(0)
        case .blocked(let msg):
            FileHandle.standardError.write(Data(("sign-preflight: BLOCKED\n" + msg + "\n").utf8))
            exit(1)
        case .notSpecified, .adHoc:
            exit(0)   // 上面已处理不可达；identity 非空时 evaluate 不会返回这两种
        }
    }

    private static func run(_ path: String, _ args: [String]) -> (status: Int32, out: String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let pipe = Pipe(); p.standardOutput = pipe; p.standardError = pipe
        do { try p.run() } catch { return (-1, "\(error)") }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return (p.terminationStatus, String(decoding: data, as: UTF8.self))
    }
}
