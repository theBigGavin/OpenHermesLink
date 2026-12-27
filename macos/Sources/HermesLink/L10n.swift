import Foundation

/// 轻量本地化：**中文原文就是 key**，英文表按需补齐。
///
/// 为什么不用 .lproj / String Catalog：这个可执行文件既能被装成 .app，也能用
/// `swift run` / `--selftest` 直接跑。.lproj 依赖 bundle 结构，裸跑时取不到资源，
/// 就会出现"命令行自测里全是中文、界面里是英文"这种错位。用代码里的表，两种模式一致。
///
/// 缺译文就回落中文原文 —— 不会出现 key 泄露到界面上（这是最常见的本地化事故）。
enum L10n {
    static var isChinese: Bool {
        let lang = Locale.preferredLanguages.first ?? "zh"
        return lang.hasPrefix("zh")
    }

    static func t(_ key: String) -> String {
        guard !isChinese else { return key }
        return en[key] ?? key
    }

    /// 英文表。key 必须与代码里的中文原文完全一致（复制粘贴，别手打）。
    static let en: [String: String] = [
        // 侧栏 / 会话
        "搜索": "Search",
        "搜索会话或消息…（至少 2 个字符）": "Search chats or messages… (2+ characters)",
        "会话": "Chats",
        "消息": "Messages",
        "置顶": "Pin",
        "取消置顶": "Unpin",
        "免打扰": "Mute",
        "取消免打扰": "Unmute",
        "标记已读": "Mark as read",
        "从列表移除…": "Remove from list…",
        "移除": "Remove",
        "取消": "Cancel",
        "关闭": "Close",
        "新建窗口": "New Window",
        "正在输入…": "typing…",
        "正在输入": "typing",

        // 聊天
        "回复": "Reply",
        // 通知动作（macOS 横幅按钮）。与 Android 的 notif_reply_action / notif_approve_once 同一口径。
        "回复…": "Reply…",
        "发送回复": "Send reply",
        "批准一次": "Approve once",
        "拒绝": "Deny",
        "复制文字": "Copy text",
        "回复自己": "Replying to yourself",
        "原消息": "Original message",
        "（找不到原消息）": "(original not loaded)",
        "加载更早的消息": "Load earlier messages",
        "上一条发送失败": "Last message failed to send",
        "重发": "Retry",
        "添加附件": "Attach file",
        "上传中…": "Uploading…",
        "停止": "Stop",
        "重新读取": "Reload",
        "在线": "online",
        "离线": "offline",
        // 状态灯四态（M-382）。stale = 链路在但心跳停；unknown = 网关还没给出状态。
        "未知": "unknown",
        // M-442：收藏夹会话（本地，不接节点）标题栏副标题。
        "本地收藏 · 不经过节点": "Local notes · never sent to a node",
        "链路失联": "Link lost",
        "最后活跃": "last active",
        "刚刚": "just now",
        "分钟前": "min ago",
        "小时前": "h ago",
        "正在工作…": "working…",
        "已选择：": "Chosen: ",

        // 小应用
        "小应用": "Mini apps",
        "刷新": "Refresh",
        "在浏览器打开": "Open in browser",
        "编辑": "Edit",
        "抖动": "Wiggle",
        "点空白处退出编辑": "Tap empty space to finish",
        "添加小应用": "Add mini app",
        "名称": "Name",
        "地址": "Address",
        "恢复": "Restore",
        "全部恢复": "Restore all",
        "已隐藏": "Hidden",
        "没有已隐藏的小应用": "No hidden mini apps",
        "原生小程序（移动端）": "Native mini app (mobile only)",
        "还没有主机。点 + 添加，或用终端里的 ssh 直接连。": "No hosts yet. Tap + to add one.",

        // 终端
        "主机": "Hosts",
        "添加主机": "Add host",
        "名称（可留空）": "Name (optional)",
        "地址（host 或 IP）": "Address (host or IP)",
        "用户": "User",
        "端口": "Port",
        "添加": "Add",
        "删除": "Delete",
        "选一台主机开始会话": "Pick a host to start a session",
        "认证走系统 ssh（agent/keychain/known_hosts），App 不保存任何密码或私钥。":
            "Uses the system ssh (agent/keychain/known_hosts); the app stores no passwords or keys.",

        // 设置
        "连接": "Connection",
        "网关": "Gateway",
        "实际端点": "Endpoint",
        "状态": "Status",
        "本机": "This device",
        "已连接设备": "Connected devices",
        "退出该设备": "Sign out",
        "确认退出": "Yes, sign out",
        "该设备会立刻断开，需要重新配对才能连回来。": "It disconnects immediately and has to pair again to come back.",
        "已退出该设备": "Signed out",
        "设备名": "Device name",
        "设备 ID": "Device ID",
        "解绑这台 Mac": "Unpair this Mac",
        "解绑": "Unpair",
        "已登录设备": "Signed-in devices",
        "本机（设备）": "this Mac",
        "检查更新": "Check for updates",
        "检查中…": "Checking…",
        "已是最新": "Up to date",
        "可用": "Available",
        "版本": "Version",
        "立即更新并重启": "Update and restart",
        "更新包从直连端点下载（不经 Cloudflare），替换后自动重启。":
            "The update downloads from the direct endpoint (no Cloudflare) and restarts after replacing.",
        "诊断": "Diagnostics",
        "上传日志到网关": "Upload log to gateway",
        "打开日志文件夹": "Show log folder",
        "复制状态": "Copy state",
        "日志只记事件（帧、入库、错误），不记消息正文与凭据。":
            "Logs record events only (frames, storage, errors) — never message text or credentials.",
        "关于": "About",
        "维护": "Maintenance",
        "安全": "Security",
        "通知": "Notifications",
        "安装": "Install",
        "重试": "Retry",
        "小程序加载失败": "Mini app failed to load",
        "证书不被信任": "Certificate not trusted",
        "连接超时": "Connection timed out",
        "找不到主机": "Host not found",
        "服务器返回错误": "Server returned an error",
        "网络不可达": "Network unreachable",
        "加载失败": "Failed to load",
        "小程序没有可加载的地址": "This mini app has no loadable address",
        "小程序地址无法解析": "Could not parse the mini app address",
        "（未知地址）": "(unknown address)",
        "该地址不是客户端 pin 认得的直连腿；需要节点提供直连地址（*.d.example.com）。":
            "This address is not a direct-leg host the client pins; the node must publish a direct address (*.d.example.com).",
        "图片解码失败": "Could not decode image",
        "后台接收": "Background delivery",
        "发送缓冲（撤回窗口）": "Send undo window",
        "发出的消息先在本机停留这么久才发给 agent，期间长按可撤回。关闭则立即发送。":
            "Messages you send stay on your device for this long before reaching the agent, with a countdown you can withdraw from. Off sends immediately.",
        "通知已允许": "Notifications are allowed",
        "通知被禁用——回复只会出现在 App 里": "Notifications are blocked — replies will only appear in the app",
        "通知设置": "Notification settings",
        "静音时段：夜里 agent 的动静不该变成一夜的横幅":
            "Quiet hours, so a night of agent chatter is not a night of banners",
        "静音时段": "Quiet hours",
        "开始": "From",
        "结束": "To",
        "此时段内消息不提醒；审批仍会到（它会卡住节点）。跨午夜的时段可以直接填，如 22:00 → 07:00。":
            "Inside this window messages stay silent; approvals still arrive (they block the node). Overnight windows wrap midnight.",
        "存储与清理": "Storage",
        "附件、待发送文件、已下载安装包与诊断文件。这里的清理不会动聊天数据库。":
            "Attachments, pending files, downloaded installers and diagnostics. The chat database is never touched here.",
        "发送队列": "Send queue",
        "还没送达网关的消息：卡在哪一步、重试了几次，以及「立即发送 / 删除」。":
            "Messages that have not reached the gateway yet, with the reason and the two actions.",
        "队列是空的——所有消息都已离开这台设备。":
            "Nothing is waiting — every message has left this device.",
        "全部重试": "Retry all",
        "尝试 %d 次": "Attempts: %d",
        "（附件）": "(attachment)",
        "图片缓存": "Picture cache",
        "视频": "Videos",
        "文档": "Documents",
        "压缩包": "Archives",
        "其他小文件": "Other small files",
        "缓存合计": "Cache total",
        "个文件": "files",
        "清理": "Clear",
        "清理全部缓存": "Clear all caches",
        "已释放": "Freed",
        "没有可清理的内容": "Nothing to clear",
        "保留最新": "Keep newest",
        "清理旧文件": "Clean old files",
        "超出数量的旧缓存按修改时间删除，最旧的先删。":
            "Old cache files beyond the limit are deleted oldest-first by modification time.",
        "仪表盘": "Dashboard",
        "本机每 15 分钟采一次，保留 14 天，不上传。":
            "Sampled on this device every 15 minutes, kept 14 days, never uploaded.",
        "还没有样本——开着 App 就会落下第一个。":
            "No sample yet — the first one lands as soon as the app is open.",
        "维护操作": "Maintenance actions",
        "重同步本机，或把管道日志发给 agent":
            "Resync this device, or send the pipeline log to the agent",
        "耗电（最近 7 天，15 分钟一格）": "Battery, last 7 days (15-min buckets)",
        "与服务连通性（15 分钟一格）": "Connectivity, 15 minutes per cell",
        "充电中": "charging",
        "使用电池": "on battery",
        "目前只有 1 个样本，等下一个 15 分钟的采样后就会出现曲线。":
            "One sample so far; the line appears after the next 15-minute sample.",
        "这个窗口还没有采样。": "Nothing sampled in this window yet.",
        "无数据": "no data",
        "快": "fast",
        "慢 / 断": "slow / down",
        "每小时掉电 %1$.1f%%": "Dropping %1$.1f%% per hour",
        "发送诊断日志": "Send diagnostics log",
        "性能测试": "Performance test",
        "测试中…": "Running…",
        "证书指纹（sha256, base64）": "Certificate pin (sha256, base64)",
        "保存指纹": "Save pin",
        "macOS 通知只在 App 运行时投递。": "Notifications are delivered only while the app is running on macOS.",
        "缓冲时长": "Undo window length",
        "检查": "Check",
        "未配置": "Not configured",

        // 关于页
        "开源许可": "Open source licenses",
        "完成": "Done",

        // 文本附件预览
        "用其他应用打开": "Open in another app",
        "预览": "Preview",
        "表格": "Table",
        "源码": "Source",
        "看起来是二进制文件，请用其他应用打开。": "This looks like a binary file — open it in another app.",
        "这个文件读不出来，请用其他应用打开。": "This file could not be read — open it in another app.",

        // 智能交接（文案与 Android 的 handoff_* 一一对应，登记在 i18n/glossary.tsv）
        "智能交接": "Smart handoff",
        "交接进行中…": "Handoff in progress…",
        "交接已在其他端处理": "Handoff running on another device",
        "上下文已超过压缩阈值且压缩被阻塞。建议交接——这条提示不会自动发送任何消息。":
            "Context hit the compression ceiling and cannot compact. Handoff will help — this hint sends nothing.",
        "交接会先写文档，再开新会话并接着做。":
            "Handoff writes a document, opens a new session and resumes from it.",
        "立即交接": "Start handoff",
        "继续交接": "Take over",
        "知道了": "Got it",
        "正在让 agent 写交接文档…": "Writing the handoff document…",
        "正在停止 agent 当前工作…": "Stopping the agent's current turn…",
        "交接文档已就绪，正在开新会话…": "Document ready — opening a new session…",
        "新会话已开，正在让它读交接文档…": "New session opened — reading the handoff document…",
        "交接完成": "Handoff complete",
        "到阈值就自动写交接单并开新会话":
            "Write the handoff document and start a fresh session automatically",
        "上下文压缩失效时，自动写交接文档、开新会话，并按节点切换模型。按节点配置——swarm 里每个 Hermes 的模型清单不同。":
            "When the context stops compressing, write a handoff, start a new session and switch this node's model. Per node, because a swarm has several Hermes with different model catalogues.",
        "还没有配置节点——新会话沿用当前模型。":
            "No node configured — the new session keeps its current model.",
        "+ 添加节点模型": "+ Add node model",
        "节点与模型": "Node and model",
        "先选节点，再选模型": "Pick a node, then a model",
        "节点": "Node",
        "尚未选择模型": "No model chosen",
        "该节点还没有上报模型。": "This node reported no models yet.",
        "还没有节点注册。": "No node has registered yet.",
        "模型名（清单里没有可直接填写）": "Model name (type it if the list lacks it)",
        "保存": "Save",

        // 配对
        "配对": "Pair",
        "输入网关给出的 6 位配对码": "Enter the 6-digit pairing code from the gateway",
        "配对码": "Pairing code",
        "连接中…": "Connecting…",
        "配对失败：": "Pairing failed: ",

        "只从这台 Mac 的列表里隐藏，消息仍保留在服务器上，其他设备不受影响。":
            "Hides it on this Mac only; messages stay on the server and other devices are unaffected.",
        "图片加载失败": "Image failed to load",
        "在这台 Mac 之外签发的 6 位配对码（10 分钟内有效、只能用一次）。":
            "A 6-digit code issued by the gateway (valid 10 minutes, single use).",
        "更新": "Update",
        "本机保存的设备凭据会被删除，之后必须由网关重新签发配对码才能再登录。":
            "The credential stored on this Mac is deleted; you will need a new pairing code.",
        "正在下载并替换…": "Downloading and replacing…",
        "私有、自托管的智能体通道。所有流量只经过你自己的服务器。":
            "A private, self-hosted agent channel. All traffic goes through your own server.",
        "私有、自托管的智能体通道": "A private, self-hosted agent channel",
        "移动端": "mobile",
        "解绑只删除这台 Mac 上的凭据；网关上的设备行要在设备列表里撤销。":
            "Unpairing only deletes the credential on this Mac; revoke the device row to disable it.",
        "设置": "Settings",
        "选一个会话": "Pick a chat",
        "重新读取当前会话": "Reload current chat",

        "直连地址（每行一个，如 https://203.0.113.10:50191）": "Direct endpoints (one per line)",
        "保存并重连": "Save and reconnect",
        "重新探测": "Re-probe",
        "发送": "Sending",
        "发送宽限": "Send grace",
        "关闭（立即发送）": "Off (send immediately)",
        "宽限内可以撤回：消息不会离开这台 Mac，内容回到输入框。":
            "Within the grace window you can withdraw: the message never leaves this Mac and its text returns to the composer.",
        "撤回": "Withdraw",
        "立即发送": "Send now",
        "转发": "Forward",
        "转发到": "Forward to",
        "搜索会话": "Search chats",
        "多选": "Select",
        // 空状态 / 状态胶囊（M-2c）
        "已解绑": "Unpaired",
        "还没有会话": "No chats yet",
        "这个节点还没有会话": "No chats on this node",
        "节点连上并上报 profile 后，会话会出现在这里。":
            "Chats appear here after a node connects and reports its profiles.",
        "切回「全部」可以看到其他节点的会话。":
            "Switch back to All to see chats from other nodes.",
        "查看全部": "Show all",
        "从左侧列表选一个会话开始聊天。": "Pick a chat from the list on the left.",
        "队列是空的": "Queue is empty",
        "所有消息都已离开这台设备。": "Every message has left this Mac.",
        "等待发送": "Waiting",
        "发送中": "Sending",
        "已发送": "Sent",
        "发送失败": "Failed",
        "已丢弃": "Discarded",
        "输入关键词开始搜索": "Type a keyword to search",
        "没有找到匹配的内容": "No matches",
        "会话名在本地筛选，正文由网关搜索。":
            "Chat names are filtered locally; message bodies are searched on the gateway.",
        "换个关键词，或检查网关连接后再试。":
            "Try another keyword, or check the gateway connection.",
        "还没有小应用": "No mini apps yet",
        "节点注册小应用后会出现在这里，也可以手动添加。":
            "Mini apps appear here after a node registers them; you can also add one manually.",
        "还没有主机": "No hosts yet",
        "点 + 添加，或用终端里的 ssh 直接连。": "Tap + to add one, or use ssh in a terminal.",
        "隐藏后的小应用会在这里，随时可以恢复。":
            "Hidden mini apps show up here and can be restored at any time.",
        "正在从网关读取已连接设备。": "Reading connected devices from the gateway.",
        // 通用
        "读取中…": "Loading…",
        "不上传": "Don't upload",

        // 会话详情页（M-1，与 Android profile_page 同字段）
        "会话详情": "Chat details",
        "身份": "Identity",
        "动作": "Actions",
        "附件": "Attachments",
        "切换模型": "Switch model",
        "提供商": "Provider",
        "目录上报": "Catalogue reported",
        "运行状态": "Run state",
        "未读 / 队列": "Unread / queue",
        "当前模型": "Current model",
        "未知（发 /model 查看）": "Unknown (send /model to check)",
        "未上报": "Not reported",
        "可升级——网关上是 %@": "Upgrade available — gateway has %@",
        "取证": "Capture evidence",
        "会先停掉助手当前这一轮": "Stops the agent's current turn first",
        "没有记录": "No record",
        "没有这个会话": "No such chat",
        "读取失败：%@": "Load failed: %@",
        "空闲": "Idle",
        "组件版本": "Component versions",
        "从未上报": "never reported",
        "刚刚上报": "just reported",
        "最后上报 %d 分钟前": "Reported %d min ago",
        "最后上报 %d 小时前": "Reported %d h ago",
        "图片": "Pictures",
        "这个桶里没有附件": "No attachments in this bucket",
        "加载更多": "Load more",
        "附件计数来自服务端，未连上时不显示。":
            "Attachment counts come from the server and are hidden while offline.",
        "确认": "Confirm",
        "切换模型？": "Switch model?",
        "立即交接？": "Start handoff?",
        "发送诊断日志？": "Send diagnostics log?",
        "将发送 /model %@ 到这条会话。": "Will send /model %@ to this chat.",
        "将发送 /model %@ --provider %@ 到这条会话。":
            "Will send /model %@ --provider %@ to this chat.",
        "交接会先停掉当前回合、写文档、开新会话并接着做。":
            "Handoff stops the current turn, writes a document, opens a new session and resumes.",
        "把本机诊断日志上传到网关，供维护者排查。":
            "Uploads this Mac's diagnostics log to the gateway for troubleshooting.",
    ]
}
