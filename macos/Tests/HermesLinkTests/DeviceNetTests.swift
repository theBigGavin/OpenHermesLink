import XCTest
@testable import HermesLink

/// M-220：本机「有没有公网 IPv6」的判定（与 Android `DeviceNetTest.kt` 同口径）。
///
/// 这个判据决定页面上那句提示是对是错，也决定「直连腿要不要探」：把 ULA（Tailscale 的 fd7a::）
/// 当成公网地址会承诺「走直连」然后连不上；把蜂窝的 2408:: 当成不可用又白白劝退一次能直连的会话。
final class DeviceNetTests: XCTestCase {

    func testGlobalUnicastCounts() {
        XCTAssertTrue(isGlobalV6("2408:8459:450:bd9:1c22:ddff:fe34:f049"))
        XCTAssertTrue(isGlobalV6("2400:cb00::1"))
        XCTAssertTrue(isGlobalV6("2a00:1450:4001:80f::200e"))
        // 2001:db8::/32 是文档保留段，但在 2000::/3 内 —— 判据只看是否全球单播，不做白名单。
        XCTAssertTrue(isGlobalV6("2001:db8::1"))
    }

    func testULALinkLocalLoopbackAndV4MappedDoNotCount() {
        XCTAssertFalse(isGlobalV6("fd7a:115c:a1e0::1"))   // Tailscale ULA
        XCTAssertFalse(isGlobalV6("fc00::1"))
        XCTAssertFalse(isGlobalV6("fe80::1"))
        XCTAssertFalse(isGlobalV6("::1"))
        XCTAssertFalse(isGlobalV6("::ffff:1.2.3.4"))
    }

    func testPicksFirstGlobalAndSkipsTheRest() {
        let picked = pickGlobalV6([
            "fe80::1", "fd7a:115c:a1e0::c301:e7aa", "2408:8459:450:bd9::1c22", "2408:1:2:3::9",
        ])
        XCTAssertEqual(picked, "2408:8459:450:bd9::1c22")
    }

    func testOnlyLocalAddressesMeansNoDirectLeg() {
        XCTAssertNil(pickGlobalV6(["fe80::1", "fd7a:115c:a1e0::1"]))
        XCTAssertNil(pickGlobalV6([]))
    }

    func testZoneIDIsStrippedBeforeJudging() {
        XCTAssertEqual(pickGlobalV6(["2408::1%rmnet1"]), "2408::1")
        XCTAssertFalse(isGlobalV6("fe80::1%en0".prefix { $0 != "%" }.description))
    }

    func testDeviceNetFlagComesFromTheAddress() {
        XCTAssertTrue(DeviceNet(v6: "2408::1", v6Seen: ["2408::1"], v4: "10.0.0.2").hasGlobalV6)
        XCTAssertFalse(DeviceNet(v6: nil, v6Seen: ["fe80::1"], v4: "10.0.0.2").hasGlobalV6)
        XCTAssertFalse(DeviceNet.empty.hasGlobalV6)
    }
}
