import XCTest
@testable import HermesLink

/// M-6：mac 侧 VNC 直连择优。口径与 Android `VncDirectRoute` 一致 ——
/// 逐个探针取第一个可达的 `ws`，全不可达就明确回退同源链路。
final class VncDirectRouteTests: XCTestCase {

    private func direct(_ device: String, pin: String = "pin-x") -> VncDirect {
        VncDirect(device: device,
                  ws: "wss://[\(device)]:5902/websockify",
                  health: "https://[\(device)]:5902/",
                  pin: pin, ageS: 5)
    }

    /// 记录探过哪些条目（探针是 @Sendable，用锁保护；只测顺序，不测并发）。
    private final class Calls: @unchecked Sendable {
        private let lock = NSLock()
        private var devices: [String] = []
        func note(_ device: String) { lock.lock(); devices.append(device); lock.unlock() }
        var probed: [String] { lock.lock(); defer { lock.unlock() }; return devices }
    }

    // ① 第一条可达就选它，不再探后面的。
    func testPicksFirstReachableAndStops() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa"), direct("bb")])
        let calls = Calls()
        let link = await VncDirectRoute.pick(a) { entry in
            calls.note(entry.device)
            return true
        }
        XCTAssertEqual(link, .direct(a.direct[0]))
        XCTAssertEqual(calls.probed, ["aa"], "第一条就通，不该再探第二条")
    }

    // ② 全部不可达 → 明确的回退结论（不是 nil、不是卡住）。
    func testAllUnreachableFallsBackToGateway() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa"), direct("bb")])
        let calls = Calls()
        let link = await VncDirectRoute.pick(a) { entry in
            calls.note(entry.device)
            return false
        }
        XCTAssertEqual(link, .gateway)
        XCTAssertEqual(calls.probed, ["aa", "bb"], "每条都要探过才回退")
    }

    // ②b 没有候选也是回退（空 direct 是正常状态，不能当错误/卡住）。
    func testEmptyAllocationFallsBack() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [])
        let link = await VncDirectRoute.pick(a) { _ in true }
        XCTAssertEqual(link, .gateway)
    }

    // ③ 探针抛错的条目被跳过，整轮不失败。
    func testProbeErrorIsSkipped() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa"), direct("bb")])
        let calls = Calls()
        let link = await VncDirectRoute.pick(a) { entry in
            calls.note(entry.device)
            if entry.device == "aa" { throw GatewayError(status: 0, body: "boom") }
            return true
        }
        XCTAssertEqual(link, .direct(a.direct[1]))
        XCTAssertEqual(calls.probed, ["aa", "bb"])
    }

    // ③b 超时条目被跳过：给必超的探针 + 一个正常探针，总耗时由 timeout 兜住，不拖到 sleep 结束。
    func testProbeTimeoutIsSkipped() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa"), direct("bb")])
        let started = Date()
        let link = await VncDirectRoute.pick(a, timeout: 0.1) { entry in
            if entry.device == "aa" {
                try await Task.sleep(nanoseconds: 2_000_000_000)
                return true
            }
            return true
        }
        let elapsed = Date().timeIntervalSince(started)
        XCTAssertEqual(link, .direct(a.direct[1]))
        XCTAssertLessThan(elapsed, 1.0, "超时条目应在 timeout 内判不通，不拖到 sleep 结束")
    }

    // 指纹不许丢：选中的直连要把 pin 一起交出来，并登记进 acceptedPins。
    func testKeepsPinAndRegistersIt() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa", pin: "fingerprint-aa")])
        VncDirectRoute.remember(a)
        XCTAssertTrue(VncDirectRoute.acceptedPins().contains("fingerprint-aa"))
        let link = await VncDirectRoute.pick(a) { _ in true }
        guard case .direct(let picked) = link else { return XCTFail("应选中直连") }
        XCTAssertEqual(picked.pin, "fingerprint-aa")
    }

    // 解析：缺 ws/health 的条目被丢弃；age_s 正确落位。
    func testParseDropsIncompleteEntries() {
        let a = VncDirectRoute.parse([
            "url": "https://gw/vnc/?t=1",
            "direct": [
                ["device": "aa", "ws": "wss://[aa]:5902/websockify", "health": "https://[aa]:5902/",
                 "pin": "p", "age_s": 7],
                ["device": "bb", "ws": "", "health": "https://[bb]:5902/"],
                ["device": "cc", "ws": "wss://[cc]:5902/websockify", "health": ""],
            ],
        ])
        XCTAssertEqual(a.url, "https://gw/vnc/?t=1")
        XCTAssertEqual(a.direct.map(\.device), ["aa"])
        XCTAssertEqual(a.direct.first?.pin, "p")
        XCTAssertEqual(a.direct.first?.ageS, 7)
    }

    // 解析空响应：不崩，回退成空分配。
    func testParseEmptyResponse() {
        let a = VncDirectRoute.parse([:])
        XCTAssertEqual(a.url, "")
        XCTAssertTrue(a.direct.isEmpty)
    }

    // MARK: - M-220：直连腿「被选中 + 被采用」判据
    //
    // 改前红：本组引用 `VncDirectRoute.decide/pageURL/trustsWebViewLeaf` 与 `DeviceNet` ——
    // 改前这些都不存在，测试**编译失败即红**（与 `SignPreflightTests.swift` 同一套「先红」写法）。
    // 反向自检见末尾 `testReverseSelfCheckLegacyCompositionIsRed`。

    private func device(v6: String?, v4: String? = "10.0.0.2") -> DeviceNet {
        DeviceNet(v6: v6, v6Seen: v6.map { [$0] } ?? ["fe80::1"], v4: v4)
    }

    // 本机有公网 IPv6 且候选可达 → 选中直连，并把所选 ws 与本机网络事实一起交给页面。
    func testDecideSelectsDirectAndReportsSelectedURL() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa")])
        let calls = Calls()
        let d = await VncDirectRoute.decide(a, device: device(v6: "2408:8459:610:9f55::1")) { entry in
            calls.note(entry.device)
            return true
        }
        XCTAssertEqual(d.link, .direct(a.direct[0]))
        XCTAssertTrue(d.url.contains("&direct="), "选中直连必须把所选 ws 交给页面")
        XCTAssertTrue(d.url.contains("&dev6=2408"), "必须把本机 IPv6 事实交给页面")
        XCTAssertTrue(d.url.contains("&dev4=10.0.0.2"))
        XCTAssertEqual(calls.probed, ["aa"], "有 v6 才逐条实测，第一条通即停")
    }

    // 本机没有公网 IPv6 → 不探（省一次注定失败的 2.5s 白等），明确回退，并如实告诉页面 dev6 为空。
    func testDecideWithoutGlobalV6SkipsProbeAndFallsBack() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa")])
        let calls = Calls()
        let d = await VncDirectRoute.decide(a, device: device(v6: nil)) { entry in
            calls.note(entry.device)
            return true
        }
        XCTAssertEqual(d.link, .gateway)
        XCTAssertTrue(calls.probed.isEmpty, "没有公网 v6 就不该去探一个注定连不上的地址")
        XCTAssertFalse(d.url.contains("&direct="), "没有可用的直连腿，就不该把 direct 交给页面")
        XCTAssertTrue(d.url.contains("&dev6=&"), "dev6 必须带且为空，页面据此显示「直连不可用」")
        XCTAssertTrue(d.url.contains("&dev4=10.0.0.2"))
    }

    // 有 v6 但候选全不可达 → 回退网关，但网络事实仍要交给页面（页面与诊断据此读数）。
    func testDecideUnreachableWithV6StillReportsNetworkFacts() async {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa")])
        let d = await VncDirectRoute.decide(a, device: device(v6: "2408::1")) { _ in false }
        XCTAssertEqual(d.link, .gateway)
        XCTAssertFalse(d.url.contains("&direct="))
        XCTAssertTrue(d.url.contains("&dev6=2408"))
    }

    // 直连叶子必须被 WebView 信任：登记过的直连指纹放行，其它一律不放（受信来源 = 网关响应）。
    func testDirectLeafIsTrustedForWebView() {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa", pin: "leaf-aa")])
        VncDirectRoute.remember(a)
        XCTAssertTrue(VncDirectRoute.trustsWebViewLeaf("leaf-aa"), "登记过的直连叶子必须放行")
        XCTAssertFalse(VncDirectRoute.trustsWebViewLeaf("not-registered"))
        XCTAssertFalse(VncDirectRoute.trustsWebViewLeaf(""))
    }

    // 反向自检（hermetic）：把改前 openDesktop 的拼法（只 pick + 拼 &direct=，从不带 dev6/dev4）
    // 喂进**同一套**断言，必须红 —— 证明判据不是恒绿。
    func testReverseSelfCheckLegacyCompositionIsRed() {
        let a = VncAllocation(url: "https://gw/vnc/?t=1", direct: [direct("aa")])
        let dev = device(v6: "2408:8459:610:9f55::1")
        let legacy = a.url + "&direct=" + a.direct[0].ws          // 改前实现
        let fixed = VncDirectRoute.pageURL(a.url, direct: a.direct[0].ws, device: dev)
        XCTAssertFalse(legacy.contains("&dev6="), "改前 URL 不带 dev6 —— 同一断言喂旧实现必红")
        XCTAssertTrue(fixed.contains("&dev6=2408"), "改后必须把本机 IPv6 事实交给页面")
    }
}
