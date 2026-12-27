import XCTest
@testable import HermesLink

/// M-5（#58）：签名前置检查。先红：改前没有 `SignPreflight`（`macos/tools/make_app.sh:137` 那句
/// 裸 `codesign` 直接抛 errSecInternalComponent），测试引用不存在的类型 → 编译失败即红。
final class SignPreflightTests: XCTestCase {
    private let id = "Apple Development: guowei_man@126.com (NN4D5A8358)"
    /// #259：不传身份是**状态**（未指定），不是故障 —— 必须与 `.ok`/`.blocked` 分得开，
    /// 否则 CLI 会打印 keychain=identityMissing 把正常状态读成故障。
    func testNotSpecifiedIsNotAFailure() {
        XCTAssertEqual(SignPreflight.evaluate(identity: "", console: .loginWindow, keychain: .identityMissing), .notSpecified)
        XCTAssertEqual(SignPreflight.evaluate(identity: "", console: .guiUser("gavin"), keychain: .usable), .notSpecified)
    }

    func testExplicitAdHocIsNotAFailure() {
        XCTAssertEqual(SignPreflight.evaluate(identity: "-", console: .loginWindow, keychain: .locked), .adHoc)
    }

    func testLoginWindowBlocksRealIdentity() {
        // 即使 find-identity 能看到身份，停在登录窗口也必锁 → 必须拦，且点出真因不是证书。
        let v = SignPreflight.evaluate(identity: id, console: .loginWindow, keychain: .usable)
        guard case .blocked(let m) = v else { return XCTFail("停在登录窗口必须拦") }
        XCTAssertTrue(m.contains("登录窗口"))
        XCTAssertTrue(m.contains("errSecInternalComponent"))
    }

    func testLockedKeychainBlocks() {
        let v = SignPreflight.evaluate(identity: id, console: .guiUser("gavin"), keychain: .locked)
        guard case .blocked(let m) = v else { return XCTFail("keychain 锁着必须拦") }
        XCTAssertTrue(m.contains("User interaction is not allowed"))
    }

    func testIdentityMissingBlocks() {
        let v = SignPreflight.evaluate(identity: id, console: .guiUser("gavin"), keychain: .identityMissing)
        guard case .blocked(let m) = v else { return XCTFail("指定了不存在的身份必须红（反向自检）") }
        XCTAssertTrue(m.contains("find-identity"))
        XCTAssertTrue(m.contains(id), "必须点名缺的是哪个身份")   // 点名缺哪个，而不是笼统一句"钥匙串没身份"
    }

    func testHappyPathIsOk() {
        XCTAssertEqual(SignPreflight.evaluate(identity: id, console: .guiUser("gavin"), keychain: .usable), .ok)
    }

    func testConsoleOwnerClassification() {
        XCTAssertEqual(SignPreflight.consoleUser(rawOwner: "root\n"), .loginWindow)
        XCTAssertEqual(SignPreflight.consoleUser(rawOwner: "\n"), .loginWindow)
        XCTAssertEqual(SignPreflight.consoleUser(rawOwner: "gavin\n"), .guiUser("gavin"))
    }

    func testKeychainProbeClassification() {
        XCTAssertEqual(SignPreflight.keychainState(identity: id,
            findIdentityOutput: "  1) ABC \"\(id)\"", findIdentityStatus: 0, showInfoOutput: ""), .usable)
        XCTAssertEqual(SignPreflight.keychainState(identity: id,
            findIdentityOutput: "", findIdentityStatus: 1,
            showInfoOutput: "security: SecKeychainCopySearchList: User interaction is not allowed."), .locked)
        XCTAssertEqual(SignPreflight.keychainState(identity: id,
            findIdentityOutput: "     0 valid identities found", findIdentityStatus: 0, showInfoOutput: ""), .identityMissing)
    }
}
