import Foundation

/// 把 `GatewayAPI.request` 拿到的 `[String: Any]` 喂给 `protocol/` 生成的 Codable 类型。
///
/// 为什么不改 `request()` 直接返回 Data：那条路径被十几个调用点用着（聊天、终端、
/// 小程序），改签名会连带改一堆与协议无关的代码。这里只做一层转译，解析规则仍然只有
/// `ProtocolGenerated.swift` 一份。
enum WireJSON {
    static func decode<T: Decodable>(_ type: T.Type, from object: [String: Any]) throws -> T {
        let data = try JSONSerialization.data(withJSONObject: object)
        return try JSONDecoder().decode(type, from: data)
    }

    /// 生成的类型 → 线上 JSON 字符串。手拼字符串出过两次真实事故（`\#(sinceSeq)` 不插值、
    /// 名字里带引号把整帧弄坏），所以出站帧也走生成类型。
    static func encode<T: Encodable>(_ value: T) -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let data = try? encoder.encode(value) else { return "{}" }
        return String(data: data, encoding: .utf8) ?? "{}"
    }
}
