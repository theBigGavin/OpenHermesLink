import Foundation

/// M-6 真机探针：`HermesLink --vnc-route-probe`。只读。
/// 情形一：真分配 —— 从 `/api/v1/vnc/url` 取 `direct[]`，逐个实测择优，打印通的那条、耗时、ws、pin。
/// 情形一b：m1 直连中继回环 —— 合成一条指向本机 TLS 中继（`127.0.0.1:5902`）的候选，证明
///         「第一条可达就选它」且 `ws`+`pin` 一起交出（网关此刻没有真候选时的可复跑证据）。
/// 情形二：不可达条目 —— 打印「回退同源链路」结论与耗时（必须在总预算内）。
enum VncRouteProbe {
    static func runAndExit(_ args: [String]) -> Never {
        Task { @MainActor in
            guard let stored = CredentialsStore.load() else { fail("没有凭据") }
            let creds = await CredentialsStore.refresh(stored)
            CertPin.configure(pins: creds.allPins)
            let base = await Endpoints.resolve(creds)
            let api = GatewayAPI(base: base, deviceId: creds.deviceId, secret: creds.secret, timeout: 6)
            Log.out("endpoint: \(base) pins=\(creds.allPins.count)")
            for (i, p) in creds.allPins.enumerated() { Log.out("pin[\(i)]: \(p)") }

            // 情形一：真分配。
            var gatewayURL = ""
            do {
                let alloc = try await api.vncAllocation()
                gatewayURL = alloc.url
                VncDirectRoute.remember(alloc)
                Log.out("allocation: direct=\(alloc.direct.count) url=\(alloc.url)")
                for d in alloc.direct {
                    let pin = d.pin.isEmpty ? "-" : String(d.pin.prefix(12)) + "..."
                    Log.out("candidate: device=\(d.device) ws=\(d.ws) health=\(d.health) pin=\(pin) age=\(d.ageS)s")
                }
                let t0 = Date()
                let link = await VncDirectRoute.pick(alloc)
                let ms = Int(Date().timeIntervalSince(t0) * 1000)
                switch link {
                case .direct(let d):
                    Log.out("pick: direct device=\(d.device) elapsed=\(ms)ms ws=\(d.ws) pin=\(d.pin)")
                case .gateway:
                    Log.out("pick: fallback gateway elapsed=\(ms)ms (no reachable candidate)")
                }
                // 「选中后」的读数：本机有没有公网 IPv6、最终交给页面的 URL 里带没带 direct/dev6。
                let device = probeDeviceNet()
                Log.out("device: dev6=\(device.v6 ?? "-") dev4=\(device.v4 ?? "-") seen=\(device.v6Seen.count)")
                let decision = await VncDirectRoute.decide(alloc, device: device)
                switch decision.link {
                case .direct(let d):
                    Log.out("decide: direct device=\(d.device) url=\(decision.url)")
                case .gateway:
                    Log.out("decide: fallback gateway url=\(decision.url)")
                }
            } catch {
                Log.out("allocation: error=\(error.localizedDescription)")
            }

            // 情形一b：m1 直连中继回环（真的 TLS 中继，真的指纹，真的 200）。
            // 先读一次本机中继的叶子指纹（只用来构造可复跑输入，不参与择优口径），
            // 再交给 route 实测 —— 打印通的那条、耗时、ws、pin。
            if let relayPin = await relayLeafPin() {
                Log.out("reachable-pin: \(relayPin)")
                let reachable = VncAllocation(url: gatewayURL, direct: [
                    VncDirect(device: "m1-relay-loopback",
                              ws: "wss://127.0.0.1:5902/websockify",
                              health: "https://127.0.0.1:5902/",
                              pin: relayPin, ageS: 0),
                ])
                let t0 = Date()
                let link = await VncDirectRoute.pick(reachable)
                let ms = Int(Date().timeIntervalSince(t0) * 1000)
                switch link {
                case .direct(let d):
                    Log.out("reachable: direct device=\(d.device) elapsed=\(ms)ms ws=\(d.ws) pin=\(d.pin)")
                case .gateway:
                    Log.out("reachable: fallback gateway elapsed=\(ms)ms (loopback relay not reachable)")
                }
            } else {
                Log.out("reachable: skipped (no loopback relay)")
            }

            // 情形二：不可达条目，结论必须是回退且在总预算内。
            let dead = VncAllocation(url: "https://127.0.0.1:1/vnc/?t=x", direct: [
                VncDirect(device: "synthetic-dead",
                          ws: "wss://[::1]:1/websockify",
                          health: "https://127.0.0.1:1/",
                          pin: "deadbeef", ageS: 0),
            ])
            let t1 = Date()
            let link = await VncDirectRoute.pick(dead)
            let ms1 = Int(Date().timeIntervalSince(t1) * 1000)
            let label = link == .gateway ? "gateway" : "direct"
            Log.out("unreachable: link=\(label) elapsed=\(ms1)ms budget=\(Int(VncDirectRoute.totalBudget * 1000))ms")
            Log.out("vnc-route-probe ok")
            exit(0)
        }
        dispatchMain()
    }

    private static func fail(_ why: String) -> Never {
        Log.out("vnc-route-probe FAILED: \(why)")
        exit(1)
    }

    /// 读一次本机直连中继（`127.0.0.1:5902`）的叶子指纹。只用于构造探针输入。
    private static func relayLeafPin() async -> String? {
        guard let url = URL(string: "https://127.0.0.1:5902/") else { return nil }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 3
        cfg.waitsForConnectivity = false
        let capture = PinCapture()
        let session = URLSession(configuration: cfg, delegate: capture, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        _ = try? await session.data(for: URLRequest(url: url))
        return capture.value
    }

    /// 证书挑战里抓一次叶子指纹（自签中继，公网上到不了；这里只是为了拿到那张叶子）。
    private final class PinCapture: NSObject, URLSessionDelegate, @unchecked Sendable {
        private let lock = NSLock()
        private var pin: String?
        var value: String? { lock.lock(); defer { lock.unlock() }; return pin }

        func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            guard let trust = challenge.protectionSpace.serverTrust else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            let leaf = VncDirectRoute.leafPin(trust)
            lock.lock(); pin = leaf; lock.unlock()
            completionHandler(.useCredential, URLCredential(trust: trust))
        }
    }
}
