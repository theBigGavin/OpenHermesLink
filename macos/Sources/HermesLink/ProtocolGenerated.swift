import Foundation

/// 由 `protocol/protocol.json` 生成，**不要手改**。
/// 改契约：编辑 protocol/protocol.json → `python3 tools/gen_protocol.py`。
///
/// Swift 侧用 Codable 而不是手写解析：字段名与 JSON 完全一致（契约里就是 snake_case），
/// 缺字段在可选类型上自动为 nil —— macOS 端之前手写 `init(from:)` 忘了 `certPins`，
/// 旧凭据文件直接解不出来（表现为"凭据消失"）。生成代码不存在"忘一个字段"这件事。
enum Proto {
    static let version = 1

    enum Op {
        static let hello = "hello"
        static let hello_app = "hello.app"
        static let hello_ack = "hello.ack"
        static let subscribe = "subscribe"
        static let deliver = "deliver"
        static let message = "message"
        static let ack = "ack"
        static let read = "read"
        static let receipt = "receipt"
        static let typing = "typing"
        static let pull = "pull"
        static let replay = "replay"
        static let message_deleted = "message.deleted"
        static let error = "error"
        static let ping = "ping"
        static let pong = "pong"
        static let auth_challenge = "auth.challenge"
        static let auth = "auth"
        static let auth_ok = "auth.ok"
        static let device_revoked = "device.revoked"
        static let approval = "approval"
        static let approval_resolve = "approval.resolve"
        static let approval_resolved = "approval.resolved"
        static let card = "card"
        static let card_resolve = "card.resolve"
        static let card_resolved = "card.resolved"
        static let audit = "audit"
        static let card_choice = "card.choice"
        static let conversation_deleted = "conversation.deleted"
        static let handoff_alert = "handoff.alert"
        static let handoff_config = "handoff.config"
        static let handoff_progress = "handoff.progress"
        static let handoff_resolved = "handoff.resolved"
        static let handoff_running = "handoff.running"
        static let manifest = "manifest"
        static let manifest_remove = "manifest.remove"
        static let manifest_upsert = "manifest.upsert"
        static let models = "models"
        static let presence = "presence"
        static let relay_closed = "relay.closed"
        static let relay_data = "relay.data"
        static let relay_error = "relay.error"
        static let server_restarting = "server.restarting"
        static let stop = "stop"
        static let stop_ack = "stop.ack"
        static let stream = "stream"
    }



    struct Attachment: Codable {
        let media_id: String
        let uri: String?
        let sha256: String?
        let name: String?
        let mime: String?
        let size: Int64?
    }

    struct Message: Codable {
        let seq: Int64
        let msg_id: String?
        let node: String
        let profile: String?
        let direction: String
        let text: String
        let at: String
        let kind: String?
        let media_id: String?
        let media_url: String?
        let reply_to: String?
        let deleted: Bool?
        let attachments: [Attachment]
        let meta: JSONValue?
        let delivered_at: String?
        let agent_read_at: String?
        let client_at: Int64?
    }

    struct Target: Codable {
        let profile: String?
        let node: String?
    }

    struct DeltaPatch: Codable {
        let base_version_code: Int
        let base_sha256: String
        let url: String
        let sha256: String
        let bytes: Int64
    }

    struct Release: Codable {
        let version_name: String
        let version_code: Int
        let build: Int?
        let url: String
        let url_public: String?
        let sha256: String?
        let size: Int64?
        let bytes: Int64?
        let notes: String?
        let published_at: String?
        let patch: DeltaPatch?
    }

    struct ProfileSubscription: Codable {
        let node: String
        let profile: String
    }

    /// 帧 `hello`
    struct Hello: Codable {
        let op: String
        let instance: String?
        let agent_version: String?
        let `protocol`: Int?
        let node: String
        let profiles: [String]
        let since_seq: Int64
        let cron: Bool?
    }

    /// 帧 `hello.app`
    struct HelloApp: Codable {
        let op: String
        let client_id: String?
        let app_version: String?
        let app_build: Int?
        let platform: String?
        let model: String?
        let device_name: String?
        let os_version: String?
        let profiles: [ProfileSubscription]
        let since_seq: Int64
    }

    /// 帧 `hello.ack`
    struct HelloAck: Codable {
        let op: String
        let cursor: Int64
        let profile: String?
    }

    /// 帧 `subscribe`
    struct Subscribe: Codable {
        let op: String
        let profiles: [ProfileSubscription]
    }

    /// 帧 `deliver`
    struct Deliver: Codable {
        let op: String
        let seq: Int64?
        let msg_id: String?
        let from: String?
        let from_name: String?
        let target: Target?
        let text: String?
        let media: String?
        let attachments: [Attachment]?
        let kind: String?
        let meta: JSONValue?
        let at: String?
        let key: String?
    }

    /// 帧 `message`
    struct MessageFrame: Codable {
        let op: String
        let profile: String
        let seq: Int64
        let direction: String
        let text: String
        let kind: String?
        let msg_id: String?
        let node: String?
        let meta: JSONValue?
        let at: String
        let delivered_at: String?
        let agent_read_at: String?
        let client_at: Int64?
        let reply_to: String?
    }

    /// 帧 `ack`
    struct Ack: Codable {
        let op: String
        let key: String
        let seq: Int64
    }

    /// 帧 `read`
    struct Read: Codable {
        let op: String
        let key: String
        let node: String?
        let seq: Int64
    }

    /// 帧 `receipt`
    struct Receipt: Codable {
        let op: String
        let key: String
        let seq: Int64
        let state: String?
    }

    /// 帧 `typing`
    struct Typing: Codable {
        let op: String
        let key: String
        let on: Bool
    }

    /// 帧 `pull`
    struct Pull: Codable {
        let op: String
        let key: String?
        let before: Int64?
        let limit: Int?
    }

    /// 帧 `replay`
    struct Replay: Codable {
        let op: String
        let key: String
        let messages: [Message]
        let more: Bool?
    }

    /// 帧 `message.deleted`
    struct MessageDeleted: Codable {
        let op: String
        let key: String
        let seq: Int64
        let msg_id: String?
    }

    /// 帧 `error`
    struct ErrorFrame: Codable {
        let op: String
        let code: String?
        let message: String?
    }

    /// 帧 `ping`
    struct Ping: Codable {
        let op: String
        let node: String?
        let since_seq: Int64?
    }

    /// 帧 `pong`
    struct Pong: Codable {
        let op: String
    }

    /// 帧 `auth.challenge`
    struct AuthChallenge: Codable {
        let op: String
        let nonce: String?
        let ts: Int64?
    }

    /// 帧 `auth`
    struct Auth: Codable {
        let op: String
        let nonce: String
        let ts: Int64
        let mac: String
    }

    /// 帧 `auth.ok`
    struct AuthOk: Codable {
        let op: String
        let device_id: String?
    }

    /// 帧 `device.revoked`
    struct DeviceRevoked: Codable {
        let op: String
        let device_id: String?
    }

    /// 帧 `approval`
    struct Approval: Codable {
        let op: String
        let profile: String
        let seq: Int64
        let direction: String
        let text: String?
        let kind: String?
        let meta: JSONValue?
        let node: String?
        let at: String?
    }

    /// 帧 `approval.resolve`
    struct ApprovalResolve: Codable {
        let op: String
        let session_key: String
        let card_id: String?
        let choice: String
    }

    /// 帧 `approval.resolved`
    struct ApprovalResolved: Codable {
        let op: String
        let seq: Int64?
        let session_key: String?
        let card_id: String?
        let node: String?
        let profile: String?
        let choice: String?
        let resolved: Int?
        let result_text: String?
        let state: String?
    }

    /// 帧 `card`
    struct Card: Codable {
        let op: String
        let profile: String
        let seq: Int64
        let direction: String
        let text: String?
        let kind: String?
        let meta: JSONValue?
        let node: String?
        let at: String?
    }

    /// 帧 `card.resolve`
    struct CardResolve: Codable {
        let op: String
        let card_id: String
        let value: JSONValue?
    }

    /// 帧 `card.resolved`
    struct CardResolved: Codable {
        let op: String
        let card_id: String
        let value: JSONValue?
        let seq: Int64?
    }

    /// 帧 `audit`
    struct Audit: Codable {
        let op: String
        let seq: Int64?
        let node: String?
        let profile: String?
        let tool_name: String?
        let status: String?
        let result_summary: String?
    }

    /// 帧 `card.choice`
    struct CardChoice: Codable {
        let op: String
        let label: String?
        let value: String?
    }

    /// 帧 `conversation.deleted`
    struct ConversationDeleted: Codable {
        let op: String
        let node: String?
        let profile: String?
    }

    /// 帧 `handoff.alert`
    struct HandoffAlert: Codable {
        let op: String
        let profile: String?
        let models: JSONValue?
    }

    /// 帧 `handoff.config`
    struct HandoffConfig: Codable {
        let op: String
        let enabled: Bool?
        let models: JSONValue?
    }

    /// 帧 `handoff.progress`
    struct HandoffProgress: Codable {
        let op: String
        let node: String?
        let profile: String?
        let step: String?
        let note: String?
    }

    /// 帧 `handoff.resolved`
    struct HandoffResolved: Codable {
        let op: String
        let node: String?
        let profile: String?
    }

    /// 帧 `handoff.running`
    struct HandoffRunning: Codable {
        let op: String
        let node: String?
        let profile: String?
        let started: Bool?
    }

    /// 帧 `manifest`
    struct Manifest: Codable {
        let op: String
        let node: String?
        let apps: JSONValue?
    }

    /// 帧 `manifest.remove`
    struct ManifestRemove: Codable {
        let op: String
        let node: String?
        let slug: String?
    }

    /// 帧 `manifest.upsert`
    struct ManifestUpsert: Codable {
        let op: String
        let node: String?
        let apps: JSONValue?
    }

    /// 帧 `models`
    struct Models: Codable {
        let op: String
        let node: String?
        let providers: JSONValue?
        let typing: Bool?
    }

    /// 帧 `presence`
    struct Presence: Codable {
        let op: String
        let node: String?
        let online: Bool?
    }

    /// 帧 `relay.closed`
    struct RelayClosed: Codable {
        let op: String
        let id: String?
    }

    /// 帧 `relay.data`
    struct RelayData: Codable {
        let op: String
        let id: String?
        let data: String?
    }

    /// 帧 `relay.error`
    struct RelayError: Codable {
        let op: String
        let id: String?
        let error: String?
    }

    /// 帧 `server.restarting`
    struct ServerRestarting: Codable {
        let op: String
        let at: String?
    }

    /// 帧 `stop`
    struct Stop: Codable {
        let op: String
        let profile: String?
        let target: JSONValue?
        let ok: Bool?
        let error: String?
    }

    /// 帧 `stop.ack`
    struct StopAck: Codable {
        let op: String
        let profile: String?
        let target: JSONValue?
        let stopped: Bool?
    }

    /// 帧 `stream`
    struct Stream: Codable {
        let op: String
        let seq: Int64?
        let node: String?
        let profile: String?
        let text: String
        let kind: String?
        let direction: String?
        let `final`: Bool?
        let reply_to: String?
        let msg_id: String?
        let audit: JSONValue?
    }

    /// HTTP `GET /api/v1/app-version`
    struct HttpAppVersion: Codable {
        let platform: String?
        let version_name: String
        let version_code: Int
        let build: Int?
        let url: String
        let url_public: String?
        let sha256: String?
        let size: Int64?
        let bytes: Int64?
        let notes: String?
        let published_at: String?
        let patch: DeltaPatch?
        let debug: Release?
    }

    /// HTTP `GET /api/v1/endpoints`
    struct HttpEndpoints: Codable {
        let endpoints: [String]
        let cert_pin: String?
        let cert_pins: [String]?
    }

    /// HTTP `POST /api/v1/send`
    struct HttpSend: Codable {
        let key: String
        let text: String
        let client_msg_id: String?
        let reply_to: String?
        let attachments: [Attachment]?
    }

    /// HTTP `GET /api/v1/messages`
    struct HttpMessagesPage: Codable {
        let messages: [Message]
        let more: Bool?
    }

    /// HTTP `POST /api/v1/pairing/redeem`
    struct HttpPairingRedeem: Codable {
        let code: String
        let device_name: String?
        let platform: String?
        let model: String?
    }
}
