# HermesLink for macOS（Swift / SwiftUI）

原生 macOS 客户端。与 Android 端**同一个网关、同一套协议**，但不再共用代码 —— 换来的
是原生体验与体积（见下），代价是协议多一份实现，所以这一份必须能自测。

## 为什么是 Swift

旧桌面端是 Compose Desktop（JVM）：110 MB、冷启动秒级、通知只能靠 `TrayIcon` 绕路，
而且和 Android 分叉严重（少 19 个 REST 端点、WS 订阅字段缺失导致收不到推送）。
Mac 端要的是"原生存在感"，不是复用 Kotlin。iOS 端以后可以直接吃这里的协议层与大部分视图。

## 构建

```bash
cd macos
swift build -c release          # 需要 Xcode（命令行工具不够：要 SwiftUI + SDK）
./tools/make_app.sh 0.1.0       # 产出 build/HermesLink.app 与 build/HermesLink-0.1.0.dmg
```

## 协议自测（不需要打开 GUI）

```bash
HERMESLINK_PAIR_CODE=<6位码> swift run HermesLink --selftest          # 只读：连接/订阅/收帧/搜索
HERMESLINK_PAIR_CODE=<6位码> swift run HermesLink --selftest --media  # 再加：上传→签名→下载 全链路（不发送，不产生聊天记录）
HERMESLINK_PAIR_CODE=<6位码> swift run HermesLink --selftest --send   # 再加：写路径（会真的发一条消息到会话里）
```

判据（确定性）：WS 上线 + REST 发送成功 + 至少收到一帧推送。
"6 秒内必须有 node 回复"不稳定（智能体一轮可能跑几分钟），所以只作为采样输出。

## 自更新

```bash
./tools/make_app.sh 0.5.0 5          # 打包（第二个参数是 build 号，自更新按它比较）
SKIP_BUILD=1 ./tools/publish_mac.sh 0.5.0 5 "更新说明"   # 上传 + 写平台清单 + 回读网关
```

- 清单按平台分开（`app-latest-macos.json`）：同一份清单会让 Mac 端拿到 APK 的下载链接。
- 下载走**pinned session**（更新包故意挂在直连端点上，那张证书自签，`URLSession.shared` 会直接拒绝）。
- 换包由独立脚本做（等本进程退出 → `ditto` → 重开），因为删改正在运行的执行文件会留下半死进程。
- `--check-update` / `--update-dry-run` 供无界面验证；换包那一步不在自动化里跑。

## 两条容易踩的协议契约（都踩过）

| 契约 | 错误表现 |
|---|---|
| WS `/app` 的 `Authorization` 只送 **device id**（REST 才是 `id.secret`）| 401，日志里只有 "bad response from the server" |
| `hello` 必须带 `profiles: [{node, profile}]` | 连接显示在线，但一条推送都收不到 |
| 同一端口只能有**一张**证书（客户端只有一个指纹槽位）| 走 IP 的客户端报 "certificate is invalid"，走主机名的正常 |

## 已实现

- 配对 / 会话列表（节点标签 + 节点筛选）/ 聊天（流式、审批按钮、停止）
- 附件：选文件上传（原始 body + X-SHA256 去重），图片显示缩略图，点开大图（缩放/拖拽）
- 搜索：会话名本地筛 + 正文服务端搜（`/messages/search`），命中可跳转到那条消息
- 小应用：网页版，应用内 WebView 打开（与应用同一套 Bridge）
- 设置：连接 / 本机（解绑二次确认）/ 已登录设备
- 通知：窗口不在前台时弹，前台不打扰

## 体积对照

| 实现 | dmg 大小 |
|---|---|
| Compose Desktop（旧） | 110,335,164 B |
| Swift / SwiftUI（本目录） | **559,760 B** |

## 签名

ad-hoc（`codesign --sign -`）：没有 Developer ID、没有公证，别的机器下载后会被 Gatekeeper 拦，
需要右键"打开"或 `xattr -dr com.apple.quarantine /Applications/HermesLink.app`。
