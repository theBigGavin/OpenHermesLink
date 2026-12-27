import Foundation

/// 节点对「这个会话当前用什么模型」的回答（`op=runtime`，issue #21）。
///
/// 权威来源是节点读自己的 `sessions.model`（`/model` 写的就是它），**不是** profile 默认值：
/// `config.yaml` 的 `model.default` 在 `/model` 切换后不会变，拿它冒充"会话当前模型"是错的
/// （Android `LinkProfile.kt:125-146` 同一规则）。`base_url` 是节点侧的目录地址，仅诊断用。
struct RuntimeModel: Equatable {
    var model: String
    var provider: String
    var baseUrl: String
}

/// `runtime` 帧 → `(会话键, 模型)`。缺 node/profile/model 任一即 nil（不产生有效回答）。
///
/// 纯函数：单测直接喂帧，不建 socket。与 Android `Link.kt:1595-1613` 同口径 —— 只认非空的
/// `model`；空 model 表示"节点也没底"，界面照旧显示「未知」，绝不拿别的值顶上去。
enum RuntimeFrame {
    /// 每会话模型的键是 **(node, profile)**，不是裸 profile：五台节点都发布 `default`，
    /// 用裸 profile 会让两个节点互相覆盖（Android `Link.kt:142-147` 同键）。
    static func key(node: String, profile: String) -> String { "\(node)/\(profile)" }

    static func parse(_ frame: [String: Any]) -> (key: String, model: RuntimeModel)? {
        let node = (frame["node"] as? String) ?? ""
        let profile = (frame["profile"] as? String) ?? ""
        let model = (frame["model"] as? String) ?? ""
        guard !node.isEmpty, !profile.isEmpty, !model.isEmpty else { return nil }
        return (key(node: node, profile: profile),
                RuntimeModel(model: model,
                             provider: (frame["provider"] as? String) ?? "",
                             baseUrl: (frame["base_url"] as? String) ?? ""))
    }
}

/// `runtime.get` 请求帧（App → 网关 → 节点）。node/profile 任一为空就不发。
///
/// 与 Android `Link.kt:1130-1136` 同形状：`{"op":"runtime.get","node":…,"profile":…}`。
/// 网关据此转发给节点，答案以 `op=runtime` 帧扇出给订阅该会话的所有设备。
enum RuntimeGet {
    static func frame(node: String, profile: String) -> [String: Any]? {
        guard !node.isEmpty, !profile.isEmpty else { return nil }
        return ["op": "runtime.get", "node": node, "profile": profile]
    }

    static func json(node: String, profile: String) -> String? {
        guard let f = frame(node: node, profile: profile),
              JSONSerialization.isValidJSONObject(f),
              let data = try? JSONSerialization.data(withJSONObject: f) else { return nil }
        return String(data: data, encoding: .utf8)
    }
}

/// 会话当前模型的**唯一**解析口径：先认节点实时上报的 `runtime`，再退回 `/model` 卡片里的
/// `current_model`（冷启动 / 旧插件没有 runtime 帧时）。
///
/// 两条都没有就是 nil → 界面说「未知」。**绝不**拿节点配置的默认模型冒充：`/model` 只改
/// 当前会话，`config.yaml` 不跟着变（Android `LinkProfile.kt:133` 同一规则）。
enum CurrentModelResolver {
    static func resolve(runtime: RuntimeModel?, rows: [Msg]) -> (provider: String, model: String)? {
        if let r = runtime, !r.model.isEmpty { return (r.provider, r.model) }
        return SessionDetailFormat.currentModel(rows: rows)
    }
}

/// 会话标题栏那个「当前模型」徽标的文案。
///
/// 规则：模型名为主，provider 是次信息（有才拼，` · ` 连接，与 Android 浮层一致）；
/// 取不到任何源就说「模型未知」，**不**显示 `—`、也不留空 —— 空会让人以为"没这条数据"。
enum ModelBadge {
    static func label(runtime: RuntimeModel?, rows: [Msg]) -> String {
        guard let c = CurrentModelResolver.resolve(runtime: runtime, rows: rows) else {
            return L10n.t("模型未知")
        }
        return c.provider.isEmpty ? c.model : "\(c.model) · \(c.provider)"
    }
}

/// 出站帧的传输口。真实实现是 `GatewayLink`（一条到网关的 WebSocket）；测试注入假实现，
/// 断言"打开会话时确实把 `runtime.get` 交给传输层"，而不去建真 socket。
///
/// 故意不加 `@MainActor`：`GatewayLink.send` 本身就是线程无关的（URLSessionWebSocketTask.send
/// 任意线程可调），且实现方是 `@unchecked Sendable` 的 `GatewayLink`。协议保持 nonisolated，
/// 让两个实现都无需改 actor 归属。
protocol RuntimeFrameTransport: AnyObject {
    /// 发一帧 `runtime.get`（JSON 文本）。连接不在时是 no-op。
    func sendRuntimeGet(_ json: String)
}
