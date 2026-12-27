import Foundation

// 协议模型。字段名与网关一致（见 gw/hermeslink_gateway/app.py 的 _json 载荷），
// 不改名、不做"更好听"的重命名：这些名字是跨端契约，改了就对不上。

/// 节点状态四态（M-382）。前三态由网关 `node_state` **单点判定**；`unknown` 是客户端本地补的
/// 一态：字段缺失（网关还没上这个字段）或本地没有该 (node, profile) 行。
///
/// 关键不变量：**字段缺失一律降级为 `.unknown`，绝不回退到旧 `online` 布尔** —— 否则"网关还没
/// 给出状态"会被渲染成"在线/离线"，正是二值圆点的病根。取值名与网关/Android 逐字对齐。
enum NodeState: String, CaseIterable {
    case online
    case stale
    case offline
    case unknown

    /// 从网关的 `node_state` 字符串取数；nil / 空 / 未知取值 → `.unknown`。
    init(gateway: String?) {
        switch gateway ?? "" {
        case "online": self = .online
        case "stale": self = .stale
        case "offline": self = .offline
        default: self = .unknown
        }
    }
}

struct Contact: Identifiable, Hashable {
    var node: String
    var profile: String
    var preview: String
    var lastSeq: Int64
    var readSeq: Int64
    var lastMessageAt: String?
    /// 待决策卡片数（网关 `pending_approvals`）。橙色小胶囊，跟 Android 的 StateChip 同一个含义。
    var pending: Int = 0
    /// 最新一条已被删除：列表要显示「这条消息已删除」，而不是它的旧正文。
    var lastDeleted: Bool = false
    /// 网关 `handoff_state`：pending | running | resolved | nil。会话级交接状态的权威值
    /// （它处理租约过期，见 `HandoffMirror.applyContacts`）。
    var handoffState: String? = nil
    /// 节点状态四态（网关 `node_state`）。状态灯与 chip 的唯一真源；缺失/未知 → `.unknown`。
    var nodeState: NodeState = .unknown
    /// 该节点最后一次任意帧的 ISO8601 时间；nil = 未知，界面不编造时间。
    var lastActiveAt: String? = nil
    /// owner 给这个会话起的显示名（`profiles.title`）；几乎每个会话都是 nil。收藏夹（M-441）
    /// 用它给出「收藏夹」这类可辨名字 —— 与 Android `Contact.displayTitle` 同一规则。
    var title: String? = nil
    /// M-441/M-442：网关的本地收藏夹会话（`/api/v1/contacts` → `favorites: true`）。
    /// 它是一个真的 `(node, profile)` 行（收发/历史/附件都走同一条链路），但它的 node 是合成的，
    /// 从来不是一台机器 —— 所以不显示状态灯、恒置顶。**不许硬编码保留 node id，读这个标记。**
    var favorites: Bool = false

    var id: String { "\(node)/\(profile)" }
    var unread: Int64 { max(0, lastSeq - readSeq) }
    /// 列表/标题栏要显示的名字：自定义标题优先，否则 `node · profile`（与 Android 同一规则）。
    var displayTitle: String {
        if let t = title, !t.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return t }
        return [node, profile].filter { !$0.isEmpty }.joined(separator: " · ")
    }
    /// 布尔便捷版：`online == (nodeState == .online)`，留给旧调用点；新代码请读 `nodeState`。
    var online: Bool { nodeState == .online }
}

/// 会话状态文案 / 语义色 / 圆点样式（四态）。纯逻辑，离屏单测直接断言（M-382）。
enum ContactStatus {
    /// chip 文案：`在线` / `链路失联（最后活跃 3 分钟前）` / `离线（最后活跃 2 小时前）` / `未知`。
    /// `last_active_at` 缺失时只显示状态词，**不编时间**。`localize` 供界面传 `L10n.t`；
    /// 单测用恒等映射，保证断言与语言环境无关。
    static func label(_ state: NodeState, lastActiveAt: String?, now: Date = Date(),
                      localize: (String) -> String = { $0 }) -> String {
        switch state {
        case .online: return localize("在线")
        case .unknown: return localize("未知")
        case .stale: return aged(localize("链路失联"), lastActiveAt, now, localize)
        case .offline: return aged(localize("离线"), lastActiveAt, now, localize)
        }
    }

    /// chip 语义色（`ChipTone`）：stale 是"链路在但心跳停"，用 attention；未知/离线用 neutral。
    static func tone(_ state: NodeState) -> ChipTone {
        switch state {
        case .online: return .live
        case .stale: return .attention
        case .offline, .unknown: return .neutral
        }
    }

    /// 相对年龄：`刚刚` / `N 分钟前` / `N 小时前`；无法解析（缺字段 / 坏格式）返回 nil。
    static func relativeAge(_ raw: String?, now: Date = Date(),
                            localize: (String) -> String = { $0 }) -> String? {
        guard let date = WireDate.parse(raw) else { return nil }
        let secs = max(0, now.timeIntervalSince(date))
        if secs < 60 { return localize("刚刚") }
        let mins = Int(secs) / 60
        if mins < 60 { return "\(mins) \(localize("分钟前"))" }
        return "\(mins / 60) \(localize("小时前"))"
    }

    private static func aged(_ base: String, _ raw: String?, _ now: Date,
                             _ localize: (String) -> String) -> String {
        guard let age = relativeAge(raw, now: now, localize: localize) else { return base }
        return "\(base)（\(localize("最后活跃")) \(age)）"
    }
}

/// 状态圆点样式（四态）。纯数据，单测断言"实心/空心"与"彩/灰"：
///   online = 实心彩；stale = 空心描边彩（有环无芯）；offline = 实心灰；unknown = 空心灰。
/// 颜色在视图侧取（model 不 import SwiftUI）。
struct ContactDotStyle: Equatable {
    var halo: Bool    // 外圈 18% 彩环
    var solid: Bool   // 有芯（实心）
    var accent: Bool  // 用强调色（否则灰）

    init(_ state: NodeState) {
        switch state {
        case .online:  halo = true;  solid = true;  accent = true
        case .stale:   halo = true;  solid = false; accent = true
        case .offline: halo = false; solid = true;  accent = false
        case .unknown: halo = false; solid = false; accent = false
        }
    }
}

/// 会话列表排序（M-442），与 Android `orderConversations` 同一语义，纯函数可单测。
enum ConversationOrder {
    /// 收藏夹恒最前（凌驾于用户置顶之上），其余：置顶在前、保持服务端"最近活跃"顺序。
    static func arrange(_ rows: [Contact], pinned: Set<String>) -> [Contact] {
        let favorites = rows.filter { $0.favorites }
        let rest = rows.filter { !$0.favorites }
        let pinnedRows = rest.filter { pinned.contains($0.id) }
        let others = rest.filter { !pinned.contains($0.id) }
        return favorites + pinnedRows + others
    }
}

/// `/api/v1/contacts` 一行 → `Contact`（纯函数，单测直接喂网关载荷）。
enum ContactsParser {
    static func contact(from r: [String: Any]) -> Contact? {
        let profile = (r["profile"] as? String) ?? ""
        guard !profile.isEmpty else { return nil }
        return Contact(
            node: (r["node_id"] as? String) ?? "",
            profile: profile,
            preview: (r["preview"] as? String) ?? "",
            lastSeq: Int64((r["last_seq"] as? NSNumber)?.int64Value ?? 0),
            readSeq: Int64((r["read_seq"] as? NSNumber)?.int64Value ?? 0),
            lastMessageAt: r["last_message_at"] as? String,
            pending: (r["pending_approvals"] as? NSNumber)?.intValue ?? 0,
            lastDeleted: (r["last_deleted"] as? Bool) ?? false,
            handoffState: (r["handoff_state"] as? String).flatMap { $0.isEmpty ? nil : $0 },
            nodeState: NodeState(gateway: r["node_state"] as? String),
            lastActiveAt: (r["last_active_at"] as? String).flatMap { $0.isEmpty ? nil : $0 },
            title: (r["title"] as? String).flatMap { $0.isEmpty ? nil : $0 },
            favorites: (r["favorites"] as? Bool) ?? false)
    }
}

struct Attachment: Identifiable, Hashable, Codable {
    let mediaId: String
    let name: String
    var id: String { mediaId }

    /// 只按扩展名判断：网关不做内容嗅探，客户端也不该假装知道更多。
    var isImage: Bool {
        let ext = (name as NSString).pathExtension.lowercased()
        return ["png", "jpg", "jpeg", "gif", "webp", "heic"].contains(ext)
    }
}

/// 一条搜索命中。跨会话，所以带 node/profile，点进去要能定位到那条 seq。
struct SearchHit: Identifiable, Hashable {
    let node: String
    let profile: String
    var seq: Int64
    var direction: String
    var text: String
    var at: String?

    var id: String { "\(node)/\(profile)/\(seq)" }
}

/// 线上时间戳的解析器。
///
/// 用 `Date.ISO8601FormatStyle`（值类型、Sendable）而不是 `ISO8601DateFormatter` 实例：
/// 后者不是 Sendable，Swift 6 会拒；更关键的是这个函数在每次重绘里被每行调用一次，
/// 修复前每行 new 一个 formatter，初始化要走 ICU（`udat_open`）—— 700 行足以卡死主线程。
///
/// 实测 `ISO8601FormatStyle()` 对带小数秒和不带小数秒两种线上形状都能解析。
enum WireDate {
    private static let style = Date.ISO8601FormatStyle()

    static func parse(_ raw: String?) -> Date? {
        guard let raw, !raw.isEmpty else { return nil }
        return try? style.parse(raw)
    }
}

struct Msg: Identifiable, Hashable, Codable {
    var seq: Int64
    var msgId: String
    var direction: String       // "app" = 自己发的；"node" = 智能体
    /// 软删除后要清空正文，所以是 var（其余字段保持 let，能改的地方越少越好）。
    var text: String
    var kind: String            // message | approval | card
    let at: String?
    let node: String
    let profile: String
    var mediaUrl: String?
    /// 引用的是哪条消息（对方或自己的 msg_id）。网关的 `reply_to` 字段。
    var replyTo: String?
    var attachments: [Attachment] = []
    var resolvedChoice: String? // 卡片被谁答过（approval.resolved 回填）
    /// 已删除（网关 `meta.deleted`）。客户端渲染成占位而不是把整行抹掉 —— 抹掉会让上下文跳跃。
    var deleted: Bool = false
    /// 卡片/消息的 `meta`，以原始 JSON 字符串保存。
    ///
    /// 不放 `[String: Any]`：Msg 是 Codable（要落盘缓存），而 `Any` 不能自动合成 Codable。
    /// 卡片渲染时才解析，解析失败就当普通消息 —— 一张坏卡片不该让整条消息消失。
    var metaJson: String? = nil

    /// `at` 解析成 Date 一次，渲染时直接用。
    ///
    /// 为什么：`ChatGrouping.stamps` 在每次 body 求值里逐行比较日期，而 `at` 带小数秒
    /// （`2026-10-30T09:03:00.123456+00:00`），旧的 `MessageRow.date` 主解析失败后**每行新建一个**
    /// `ISO8601DateFormatter`。ICU 初始化一次就要几百微秒，700 行 × 每次重绘直接主线程卡死 ——
    /// 2026-10-30 09:06 的 hang 报告里主线程 14 个样本全落在
    /// `NSISO8601DateFormatter.__allocating_init() → udat_open → icu::DateFormat::create`。
    var atDate: Date? = nil

    /// 解析后的 meta；没有或解析失败返回 nil。
    var meta: [String: Any]? {
        guard let metaJson, let d = metaJson.data(using: .utf8) else { return nil }
        return (try? JSONSerialization.jsonObject(with: d)) as? [String: Any]
    }

    /// 列表身份必须**唯一**：网关对节点自动生成的消息不总带 msg_id，若直接用 msgId 当 id，
    /// 多条空 msg_id 会挤成同一个 id，SwiftUI 的 ForEach 只保留一条 —— 表现就是"很多消息加载不出来"。
    var id: String { "\(seq):\(msgId)" }

    /// 展示顺序：已落库的按 seq 升序；还没拿到回执的乐观消息（seq <= 0）永远排在最后，
    /// 且彼此保持插入顺序。之前一律 `sorted { $0.seq < $1.seq }`，负 seq 会被排到**最上面**，
    /// 于是刚发出的那条先跳到顶部、回执到了再跳回底部（"气泡乱跳"）。
    static func ordered(_ rows: [Msg]) -> [Msg] {
        var seen = Set<String>()
        let real = rows.filter { $0.seq > 0 }
            .sorted { $0.seq < $1.seq }
            .filter { seen.insert($0.id).inserted }
        let pending = rows.filter { $0.seq <= 0 }.filter { seen.insert($0.id).inserted }
        return real + pending
    }
    var isMine: Bool { direction == "app" }
    var isCard: Bool { kind == "approval" || kind == "card" }
}

struct DeviceRow: Identifiable, Hashable {
    let deviceId: String
    let kind: String
    let name: String
    let platform: String
    /// 与 Android 设备列表同口径的四项：系统版本、机型、App 版本、最后在线。
    let osVersion: String
    let model: String
    let appVersion: String
    let lastSeen: String?
    let current: Bool
    let revocable: Bool
    let revoked: Bool

    var id: String { deviceId }
}

struct MiniApp: Identifiable, Hashable {
    let slug: String
    let title: String
    let url: String
    let node: String
    let icon: String
    let runtime: String
    let publicUrl: String

    var id: String { "\(node)/\(slug)" }

    /// 交给浏览器/Safari 的地址：手机端专用域名（*.d.example.com，自签证书 + 非标准端口）
    /// 在浏览器里打不开，必须换回发布时的原域名。
    var browserURL: String {
        if !publicUrl.isEmpty { return publicUrl }
        guard url.contains(".d.example.com") else { return url }
        // 用 URLComponents 取 host：手工 split("/") 在带端口/无尾斜杠的写法上会切空，
        // 拿到的就是 "https:///" 这种废地址（有单测卡住这一点）。
        guard let host = URLComponents(string: url)?.host, !host.isEmpty else { return url }
        return "https://" + host.replacingOccurrences(of: ".d.example.com", with: ".example.com") + "/"
    }

    /// 交给**内嵌 WKWebView** 的地址：一律走清单给的直连腿（`url`，即 `*.d.example.com`）。
    ///
    /// `browserURL`（CF 隧道域名）只给系统浏览器用 —— 它的证书不在客户端 pin 集合里，
    /// 塞进 WebView 必被 TLS 挑战拒掉，页面静默空白（M-431）。两条入口
    /// （`MiniAppWeb` 单视图与 `MiniAppSessionHost` 浮窗/整页宿主）都读这一个属性，
    /// 不再各自挑地址；回归由 `macos/tools/gate.sh` 的 G9 守（browserURL 不得进 WebView）。
    ///
    /// `url` 为空时**不回退到 `browserURL`**：那是浏览器域名（CF 隧道），进了 WebView 就是
    /// M-431 的静默空白形状。空 / 不可用地址由 `MiniAppAddress.resolve` 转成**可见失败**
    /// （M-428），而不是拿隧道域名顶替直连腿（回归由 `MiniAppWebURLTests` 的 host-suffix 断言守）。
    var webViewURL: String { url }

    /// `url` 是否是客户端 pin 认得的**直连腿**（`*.d.example.com`）。隧道域名不是直连腿 ——
    /// 加载失败时据此给可操作提示，而不是把「地址本身就进不了 WebView」读成网络抖动。
    var isDirectLeg: Bool {
        guard let host = URLComponents(string: url)?.host else { return false }
        return host.hasSuffix(".d.example.com")
    }
}

struct Credentials: Codable {
    var server: String
    var deviceId: String
    var secret: String
    var clientId: String
    var deviceName: String
    var direct: [String]
    /// 主指纹（IP 直连端点服务的那张证书）。
    var certPin: String
    /// 网关下发的全部可接受指纹。一个端口上可能有两张叶子（IP 用一张、*.d 域名用一张），
    /// 客户端只有一个槽位，所以按集合接受 —— 两张都是我们自己的证书，地址决定看到哪张。
    var certPins: [String] = []

    /// 实际用于握手的指纹集合：`certPins` 为空时退回单值 `certPin`（旧凭据文件）。
    var allPins: [String] { certPins.isEmpty ? (certPin.isEmpty ? [] : [certPin]) : certPins }

    /// 手写解码：`certPins = []` 这个默认值**不会**让合成的解码器容忍缺字段，
    /// 缺了它就整个 Credentials 解不出来 —— 表现是"升级后凭据消失、要重新配对"。
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        server = try c.decode(String.self, forKey: .server)
        deviceId = try c.decode(String.self, forKey: .deviceId)
        secret = try c.decode(String.self, forKey: .secret)
        clientId = try c.decode(String.self, forKey: .clientId)
        deviceName = try c.decode(String.self, forKey: .deviceName)
        direct = try c.decode([String].self, forKey: .direct)
        certPin = try c.decode(String.self, forKey: .certPin)
        certPins = try c.decodeIfPresent([String].self, forKey: .certPins) ?? []
    }

    init(server: String, deviceId: String, secret: String, clientId: String,
         deviceName: String, direct: [String], certPin: String, certPins: [String] = []) {
        self.server = server
        self.deviceId = deviceId
        self.secret = secret
        self.clientId = clientId
        self.deviceName = deviceName
        self.direct = direct
        self.certPin = certPin
        self.certPins = certPins
    }
}

/// 网关返回的错误。带上状态码，因为 401（凭证被吊销）和 409（seq 冲突）要区别处理。
struct GatewayError: LocalizedError {
    let status: Int
    let body: String
    var errorDescription: String? { "HTTP \(status): \(body.prefix(200))" }
}
