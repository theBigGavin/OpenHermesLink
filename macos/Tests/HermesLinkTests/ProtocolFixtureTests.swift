import Foundation
import XCTest
@testable import HermesLink

/// 用 `protocol/fixtures/` 里的同一批文件验证 Swift 侧解析：decode → 再编码，必须与 fixture 一致。
///
/// 这份测试的价值不在"能编译"，而在于 Swift 端曾经因为手写 `init(from:)` 漏字段（`certPins`）
/// 让旧凭据解不出来、因为 `optString` 把 null 变成 "null" 让气泡显示 `null`。生成代码不会有
/// "忘了一个字段"这件事，但生成器本身可能错 —— 所以要用同一批字节在三种语言里各跑一遍。
final class ProtocolFixtureTests: XCTestCase {

    private var fixturesDir: URL {
        // .../macos/Tests/HermesLinkTests/ProtocolFixtureTests.swift → 仓库根
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()  // HermesLinkTests
            .deletingLastPathComponent()  // Tests
            .deletingLastPathComponent()  // macos
            .deletingLastPathComponent()  // repo root
            .appendingPathComponent("protocol/fixtures")
    }

    private func asDictionary(_ data: Data) throws -> NSDictionary {
        let obj = try JSONSerialization.jsonObject(with: data)
        return try stripNulls(obj) as? NSDictionary ?? [:]
    }

    /// 去掉 null，让"写回时多了个 nil 字段"不算差异（三端的归一规则一致）。
    private func stripNulls(_ value: Any) -> Any {
        if let dict = value as? [String: Any] {
            var out: [String: Any] = [:]
            for (k, v) in dict where !(v is NSNull) {
                out[k] = stripNulls(v)
            }
            return out
        }
        if let arr = value as? [Any] {
            return arr.map { stripNulls($0) }
        }
        return value
    }

    private func check<T: Codable>(_ type: T.Type, _ name: String) throws {
        let url = fixturesDir.appendingPathComponent("\(name).json")
        let data = try Data(contentsOf: url)
        let decoded = try JSONDecoder().decode(T.self, from: data)
        let reencoded = try JSONEncoder().encode(decoded)
        XCTAssertEqual(try asDictionary(data), try asDictionary(reencoded), "\(name): 往返不一致")
    }

    func testEveryFixtureRoundTrips() throws {
        let files = try FileManager.default.contentsOfDirectory(at: fixturesDir, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "json" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        XCTAssertGreaterThanOrEqual(files.count, 10, "fixture 太少，契约没被覆盖")

        for file in files {
            switch file.deletingPathExtension().lastPathComponent {
            case "ack": try check(Proto.Ack.self, "ack")
            case "approval": try check(Proto.Approval.self, "approval")
            case "approval.resolve": try check(Proto.ApprovalResolve.self, "approval.resolve")
            case "approval.resolved": try check(Proto.ApprovalResolved.self, "approval.resolved")
            case "audit": try check(Proto.Audit.self, "audit")
            case "auth": try check(Proto.Auth.self, "auth")
            case "auth.challenge": try check(Proto.AuthChallenge.self, "auth.challenge")
            case "auth.ok": try check(Proto.AuthOk.self, "auth.ok")
            case "card": try check(Proto.Card.self, "card")
            case "card.choice": try check(Proto.CardChoice.self, "card.choice")
            case "card.resolve": try check(Proto.CardResolve.self, "card.resolve")
            case "card.resolved": try check(Proto.CardResolved.self, "card.resolved")
            case "conversation.deleted": try check(Proto.ConversationDeleted.self, "conversation.deleted")
            case "deliver": try check(Proto.Deliver.self, "deliver")
            case "device.revoked": try check(Proto.DeviceRevoked.self, "device.revoked")
            case "error": try check(Proto.ErrorFrame.self, "error")
            case "handoff.alert": try check(Proto.HandoffAlert.self, "handoff.alert")
            case "handoff.config": try check(Proto.HandoffConfig.self, "handoff.config")
            case "handoff.progress": try check(Proto.HandoffProgress.self, "handoff.progress")
            case "handoff.resolved": try check(Proto.HandoffResolved.self, "handoff.resolved")
            case "handoff.running": try check(Proto.HandoffRunning.self, "handoff.running")
            case "hello": try check(Proto.Hello.self, "hello")
            case "hello.ack": try check(Proto.HelloAck.self, "hello.ack")
            case "hello.app": try check(Proto.HelloApp.self, "hello.app")
            case "manifest": try check(Proto.Manifest.self, "manifest")
            case "manifest.remove": try check(Proto.ManifestRemove.self, "manifest.remove")
            case "manifest.upsert": try check(Proto.ManifestUpsert.self, "manifest.upsert")
            case "message": try check(Proto.MessageFrame.self, "message")
            case "message.deleted": try check(Proto.MessageDeleted.self, "message.deleted")
            case "models": try check(Proto.Models.self, "models")
            case "ping": try check(Proto.Ping.self, "ping")
            case "pong": try check(Proto.Pong.self, "pong")
            case "presence": try check(Proto.Presence.self, "presence")
            case "pull": try check(Proto.Pull.self, "pull")
            case "read": try check(Proto.Read.self, "read")
            case "receipt": try check(Proto.Receipt.self, "receipt")
            case "relay.closed": try check(Proto.RelayClosed.self, "relay.closed")
            case "relay.data": try check(Proto.RelayData.self, "relay.data")
            case "relay.error": try check(Proto.RelayError.self, "relay.error")
            case "replay": try check(Proto.Replay.self, "replay")
            case "server.restarting": try check(Proto.ServerRestarting.self, "server.restarting")
            case "stop": try check(Proto.Stop.self, "stop")
            case "stop.ack": try check(Proto.StopAck.self, "stop.ack")
            case "stream": try check(Proto.Stream.self, "stream")
            case "subscribe": try check(Proto.Subscribe.self, "subscribe")
            case "typing": try check(Proto.Typing.self, "typing")
            case "app_version": try check(Proto.HttpAppVersion.self, "app_version")
            case "endpoints": try check(Proto.HttpEndpoints.self, "endpoints")
            case "messages_page": try check(Proto.HttpMessagesPage.self, "messages_page")
            case "pairing_redeem": try check(Proto.HttpPairingRedeem.self, "pairing_redeem")
            case "send": try check(Proto.HttpSend.self, "send")
            case "app_version_macos": try check(Proto.HttpAppVersion.self, "app_version_macos")
            default:
                XCTFail("fixture \(file.lastPathComponent) 没有对应的 Swift 类型：先在 ProtocolFixtureTests 登记")
            }
        }
        print("Swift 侧 \(files.count) 个 fixture 往返一致")
    }

    /// 直接守住那个真实事故：`hello` 的 since_seq 曾经因为 raw string 不插值恒为 0，
    /// 表现是"重连不回放历史"。这里断言编码结果里带着真实值。
    func testHelloFrameCarriesSinceSeq() throws {
        let frame = Proto.HelloApp(op: "hello", client_id: "dev_1", app_version: "0.5.9", app_build: 282,
                                   platform: "macos", model: "m1", device_name: "m1",
                                   os_version: "Version 26.6.2",
                                   profiles: [Proto.ProfileSubscription(node: "m1", profile: "owner")],
                                   since_seq: 27601)
        let json = WireJSON.encode(frame)
        XCTAssertTrue(json.contains(#""since_seq":27601"#), "hello 没带 since_seq: \(json)")
        let back = try JSONDecoder().decode(Proto.HelloApp.self, from: Data(json.utf8))
        XCTAssertEqual(back.since_seq, 27601)
        XCTAssertEqual(back.profiles.first?.node, "m1")
    }

    func testMissingRequiredFieldIsRejected() {
        let bad = #"{"op":"deliver","key":"k"}"#.data(using: .utf8)!
        XCTAssertThrowsError(try JSONDecoder().decode(Proto.Message.self, from: bad),
                             "Message 解码接受了缺必填字段的输入")
    }
}
