# 远程桌面（VNC）

**这份文件支撑什么决策**：远程桌面坏了怎么定位、改哪里、哪些是平台限制不用再试。

## 链路

```
客户端 WebView ── HTTPS/WS ──> 网关 /vnc/?target=m1 (50191) ──> websockify 127.0.0.1:5902
                                                              └─> ssh -L 127.0.0.1:5901 ──> m1:5900

客户端 WebView ── HTTPS/WS ──> 网关 /vnc/?target=m4 ─────────> websockify 127.0.0.1:5904
                                                              └─> ssh -L 127.0.0.1:5903 ──> m4:5900
                                                                  (走 Tailscale 100.86.72.93)
```

m1、m4 都不开任何入站端口；两端小程序前两格「远程桌面 · m1」「远程桌面 · m4」，点开时按设备身份换 5 分钟短票（`/api/v1/vnc/url?target=m4`）。

两台机器的差别只有一处，但决定了整条链路：**m1 在 tailnet 上只能走 DERP(lax)，m4 是 P2P 直连**（2026-11-02 实测 `tailscale ping`：m4 8ms direct `27.47.8.147:6938`、m1 342ms DERP）。所以 m4 这一格不需要、也没有 IPv6 直连那条腿。

### target 参数（多机扩展点）

- 白名单在 `app.py` 的 `VNC_TARGETS`：`m1 → 5902`、`m4 → 5904`（值都是 **websockify 端口**）。
- 页面把 `target` 带进 WS 那一跳（`/vnc/ws?target=m4`），页面与画面因此一定去同一台。
- 白名单之外的名字**静默回默认**（m1），不报错：老链接不带参数，报错会把它们打死；真实用的值会写进 probe 的 `target` 字段与网关日志 `vnc ws: target=…`。
- 加第三台：起一对 `hermes-vnc-<name>-tunnel/web.service`，在 `VNC_TARGETS` 加一行，客户端加一格。**不要**把 target 当端口透传 —— 那等于把本机任意端口开放给持票人。

## 会话遥测（先看这个，再动手）

页面每 6/20 秒、以及每次输入后，把读数 `POST /vnc/probe`，网关写进 journal：

```bash
journalctl --user -u hermeslink-gw -f | grep "vnc probe"
```

| 字段 | 含义 | 怎么用 |
|---|---|---|
| `w`,`h` | 服务端给的画面尺寸 | 变了说明 m1 的分辨率/显示模式变了 |
| `frames`,`fps`,`decodeMs` | 收到多少帧、帧率、单帧解码耗时 | `decodeMs` 远小于帧间隔 → 不是手机的问题 |
| `rxKB`,`txB` | 收到/发出的字节 | `rxKB`/时长 = 实际带宽 |
| `depth` | 24 或 16 位色 | 16 位实测全黑，已撤掉该开关 |
| `bright`,`nonBlack` | 画面平均亮度、非黑像素占比 | **全 0 = 服务端发的是黑帧**（锁屏/显示器休眠） |
| `active`,`focusHits`,`keysSent` | 焦点落在谁身上、聚焦几次、发了几个按键 | 三者一起看才分得清“没聚焦 / 没输入法 / 输入没发出去” |
| `canResize` | 服务端是否支持 RFB 改分辨率 | 一直 false，别指望客户端改 |

## 平台限制（已实测，不用再试）

- **锁屏 = 黑帧**：`CGSSessionScreenIsLocked: True` 时 macOS 给远程端的是黑帧，且不推登录窗口。要远程用就得保持会话解锁（显示器不睡 → 不会自动锁）。
- **不支持 RFB 改分辨率**：`canResize=false`。只能改 m1 的显示模式：`~/bin/hldisplay set 1920x1200`（`list` 看可选、`restore` 回滚）。
- **帧率上限约 8.5 fps**（1920×1200，ZRLE）：手机解码 2.8ms/帧、RTT 1.8ms、带宽约 2.7 Mbps，都不是瓶颈，是苹果服务端自己的上限。
- **16 位色不可用**：苹果不按 RGB565 送，noVNC 解出来全黑。

## 横屏 / 全屏

- **横屏不重新登录**：`MainActivity` 声明了 `configChanges`（orientation/screenSize/…），旋转时
  Activity 与 WebView 都不重建。默认行为是重建 → 重建整个 Compose 树 → 页面重新加载 →
  又要输一次 VNC 密码（这是"横屏就掉登录"的唯一原因，不是会话过期）。
- **全屏**：按钮状态以前读 `document.fullscreenElement`，而 WebView 没有
  `WebChromeClient.onShowCustomView`，这个值永远是 null → 每次点击都在"请求打开"，
  看起来就是不可用。现在页面自己记状态，宿主 `onUiRequest` 除了收顶栏还会用
  `WindowInsetsController` 收系统栏（沉浸式）；离开小程序时恢复。
- 页面里 `screen.orientation.lock()` 在 WebView 中不可用，方向一律走宿主桥。

## 输入

- **单指/鼠标**：直接交给 noVNC。**不要**在 `pointerdown` 里碰焦点 —— 输入法一起来，触摸序列会被 `pointercancel` 打断，表现为“点一下弹键盘、但屏幕点不动”。
- **键盘**：软键盘只产生 `input/composition`，noVNC 只认 canvas 上的物理 `keydown`。所以页面里有一个隐藏 `<input id="kbd">`，按字符转 X11 keysym 发出去；工具栏「键盘」按钮聚焦它，并让宿主调 `showSoftInput`。
- **组合键**：软键盘发不出 ⌘/Ctrl，用工具栏的粘滞键：点 ⌘ 再打 `s` = ⌘S。
- **别用 `HIDIdleTime` 判断远程输入有没有到**：实测 VNC 注入的键鼠**不会**让 `ioreg -c IOHIDSystem`
  的 HIDIdleTime 归零（键盘明明落了字也不归零）。要判输入，用一个真实控件做靶子（TextEdit 打开
  一个文件、打字符、读文件字节）—— 那才是证据。
- **TCC 安全对话框会吞掉整段输入**：屏幕上出现「xxx 想要控制 通讯录/麦克风」这类系统权限框时，远程键鼠全部失效（系统安全输入状态）。处理：`tccutil reset <Service>` + `killall UserNotificationCenter` 清掉，或在本机点掉。

## m4 的实测读数（2026-11-02）

| 项 | m4 | m1 | 用法 |
|---|---|---|---|
| VPS→机器 `tailscale ping` | **8ms direct** `27.47.8.147:6938` | 342ms DERP(lax)，direct 未建立 | m4 这条腿在 tailnet 上是 P2P，不需要 IPv6 中继 |
| 屏幕 | 3024×1964 Retina（MacBook Pro M4 Max），**已切到 1920×1200 @1x** | 2048×1280（已降过） | 见下「分辨率与点数」 |
| 会话状态 | `CGSSessionScreenIsLocked=Yes`（锁于 00:56） | 需解锁 | 锁屏 = 黑帧（见上）；要么保持解锁，要么用 ARD 类型 30 走登录窗口 |
| 安全类型 | `[30,33,36,2,35]`（与 m1 完全一致） | 同 | 可用 30=ARD（账号+密码）/ 2=VNC 密码 |
| 睡眠 | `sleep 0 (prevented by caffeinate)` | — | 不会睡，但会锁 |

### 分辨率与点数（为什么"VNC 的分辨率"跟设置里不一样）

系统设置里报的是**点**，屏幕共享推的是**像素**，Retina 下差 2 倍：

| m4 显示模式 | 系统设置显示 | VNC 推流 |
|---|---|---|
| 3024×1964 面板原生 | 1512×982 @2x | 2294×1490（服务端缩到 76%，`canResize=false` 改不了） |
| 1147×745 @2x | 1147×745 | 2294×1490（1:1，正好是它的像素数） |
| **1920×1200 @1x（现在）** | 1920×1200 | 1920×1200（1:1，2.3MP） |

**切换 1x 只能用工具，系统设置里选不到**（内置屏只列 HiDPI 档）。本机装了 `~/bin/dispmode`（源码 `macos/tools/dispmode.swift`）：

```bash
dispmode list            # 全部模式，1x 会标出来
dispmode set 1920x1200   # 优先 1x
dispmode restore         # 回上一个模式
```

**从 ssh 直接跑会被拒**：在 m4（较新的 macOS）上 `CGCompleteDisplayConfiguration` 返回 `CGError 1014`（not permitted）—— 显示配置只能在 GUI 会话里改。可行做法是把它塞进 `gui/501` 域的 LaunchAgent 跑一次再卸掉（`launchctl bootstrap gui/501 <plist>`，同用户可用；`launchctl asuser` 需要 root）。实测这样切成了 1920×1200 @1x。

m1 相反：同样从 ssh 调 `~/bin/hldisplay set 1920x1200` 直接就成了（那台 macOS 允许非 GUI 会话改显示配置），已经切到 1920×1200 @1x（点=像素=1920×1200）。**同一句命令在两台机器上的结果不同，别照抄**：先跑，再读 `_spdisplays_resolution` / `_spdisplays_pixels` 确认真的生效。

**结论（按收益排序）**：① 解锁/不自动锁是前置条件，锁着就是黑屏，别的优化都白做；② 分辨率是最大变量：m4 原生的 3024×1964 对手机没有意义，已切到 **1920×1200 @1x**（2.3MP，比原生少 44%，且点数=像素数、不再被服务端重采样）；③ 链路已经不是瓶颈（8ms），手机→VPS 那一跳才是，真要再提就得让手机用 Tailscale 直连 m4（页面 `direct` 机制已经在，缺的是 m4 侧的 websockify+TLS 与上报）。

## 延迟：结论是链路，不是协议实现

排查顺序与读数（2026-10-30）：

| 假设 | 实测 | 结论 |
|---|---|---|
| 分辨率太高 | 已降到 1920×1200（该机下限），仍 2–11s | 与分辨率无关 |
| 手机解码慢 | `decodeMs` 1.5–2.8ms、`rafLagMs` 14ms | 不是客户端 |
| m1 编码/负载 | screensharingd 0.1% CPU、load 2.4 | 不是 m1 |
| Clash 代理 | 开 0.22–0.28s / 关 0.50–0.70s（带状态码复测） | 不是瓶颈；注意"绑 en0 2ms"是 code=000 的失败，别当快 |
| 手机链路 | RTT 40–215ms、重传 4 万+、cwnd 2–9 | **就是这里**：TCP 丢包 HOL 阻塞 → 队列堆积 |
| Tailscale P2P | m1↔手机 DERP(lax) 450ms，direct 未建立 | 打洞不可用（双端 NAT） |

**已验证的解法**：手机走 **IPv6 直连** m1（蜂窝网有公网 IPv6，热点侧做端口转发），延迟从 2–11s 降到"非常流畅"，且省掉 VPS 与前置代理两跳。

## 认证

服务端安全类型实测 `[30, 33, 36, 2, 35]`：33/36/35 是苹果私有类型（noVNC 未实现），可用的只有 **30 = ARD（要 macOS 账号+密码，锁屏时才有登录窗口）** 和 **2 = 标准 VNC（只要 VNC 密码，需会话已解锁）**。页面填了账号就走 30，否则走 2。

## 证书

VNC 页的 origin 跟着客户端实际连的地址走（直连 IP / `*.d.` / 隧道）。WebView 的信任集合必须是「网关下发的叶子 + 本端正在用的直连 pin」：只钉一张会让请求在 TLS 阶段就被 cancel，网关一条 `/vnc/` 都收不到。

## 直连（IPv6）入口：谁上报、谁选、怎么退

**只在画面那条流上绕路**：页面仍然由网关下发（几百 KB、一次），
`?direct=wss://[手机v6]:8889/websockify` 让 noVNC 把 WS 直接连到中继上，跳过 VPS 与前置代理两跳。

```
客户端 ──HTTPS──> 网关 /vnc/ 页面（含 tickets、手势、键盘、遥测）
   └──WSS────────────────────────────────> [手机公网 v6]:8889 ──中继──> m1 websockify:5902 ──> 屏幕共享:5900
```

### 拓扑前提（别记反）

- **m1 没有公网 IPv6**：USB 共享那条腿只转 v4，NDP 不通（手机侧 `ip -6 neigh` 对 Mac 的 v6 一直是 FAILED）。
  所以"上报 m1 自己的地址"取不到值，上报的必须是**手机的公网 v6 + 中继端口**。
- 网段内地址：m1 `192.168.32.111`，手机 A（USB 网关）`192.168.32.158`；公网只认手机的 v6。
- 手机 A 上的中继（Termux，`relay5900.py`）是**纯 TCP 转发**，按源 `/64` 允许列表过滤；
  Clash for Android 是出站代理 + TUN VPN，**不能做入站端口转发**（别在这条路上再试）。

### 上报（节点 → 网关，低频）

`POST /api/v1/vnc/announce`，`X-App-Token: nk.<node>.<secret>`（认节点凭据；共享节点令牌也行）：

```json
{"device":"m1","ipv6":"<手机公网 v6>","ports":{"5902":8889,"5900":8888},
 "maps":"8888=5900,8889=5902","lan_v4":"192.168.32.111","updated_at":"…","pin":"<叶子 sha256 base64>"}
```

- `ports` 是**内部端口 → 中继上的外部端口**；`5902` 必须在（TLS websockify）。
- `pin` 省略时网关用自己的证书指纹兜底（m1 现在装的就是网关那张叶子）。
- 地址变化立刻报一次，之后每 300 s 心跳；网关内存保存，**900 s 没心跳就不再下发**
  （地址是易变事实，写库只会留过期行；重启后下一条心跳 ≤300 s 补回来）。
- m1 侧实现：`~/.hermes/vnc6/supervise.py` 的 `announce()` + `report.json`。
  TLS 用**指纹校验**而不是 CA 链：目标是 IP 字面地址、叶子自签，LibreSSL 拿它当 cafile 会
  `CERTIFICATE_VERIFY_FAILED`（实测），而指纹是全项目统一的信任方式。

### 下发与客户端择优

`GET /api/v1/vnc/url` 多一个 `direct` 数组，每条带 `ws` / `health` / `pin` / `age_s`。

- **必须实测**：中继按源前缀放行，前缀变了它会**先接受 TCP 再断开** —— 只连 TCP 探不出来。
  客户端对 `health` 发一次 HTTPS GET（带 pin 校验），200 才算通；不通就走网关链路。
- Android：`VncDirectRoute.pick()` 选路 → 打开 `alloc.url + "&direct=" + ws`；
  选路结果记进诊断（`vnc.link` / `vnc.route`）。
- 页面兜底：直连 WS 一次都没连上就断开时，自动换回同源地址重连一次，
  遥测里 `direct`/`directFallback` 两个字段能看出走的哪条腿。**没有这层兜底，用户看到的是"一直连接中"。**

### 本机没有 IPv6 时要说出来

直连那条腿要的是**手机自己的**公网 IPv6（蜂窝才有；Wi-Fi 热点常常只发 IPv4）。没有时只能走网关，
体验会明显更差，而用户只看得到"今天特别卡"。所以：

- App 打开远程桌面之前枚举本机网卡（`DeviceNet.kt`），只认 `2000::/3` 全球单播：
  ULA（Tailscale 的 `fd7a::`）、链路本地、回环都不算；zone id（`%en0`）会去掉。
- 结果随 URL 传给页面：`&dev6=<地址或空>&dev4=<IPv4>`。
- 页面顶部据此显示一行：有就写「本机 IPv6 …· 画面走直连」，没有就写
  「本机没有公网 IPv6（当前 <IPv4>）· 直连不可用，画面走网关、延迟可能明显更高」。
- `dev6` 为空时页面**直接忽略** `direct` 参数，省掉一次注定失败的握手。
- 判定与展示都有读数可查：探针里带 `dev6`/`dev4`，诊断里记 `net.device`。

### 允许列表会自己失效

中继的 `allow.txt` 按源 `/64` 放行（B 手机当前的蜂窝前缀）。换网、换运营商、重新拨号都可能换前缀，
表现就是客户端探针失败、退回网关。修复方式（m1 侧）：改 `~/.hermes/vnc6/allow.txt` 加新前缀 →
中继进程重启后生效（守护会自动推下去，但**进程要重启才读**）。

## 小程序图标：为什么改了两版都没出现（教训）

图标**有两份渲染实现**：`MiniApps.kt` 的 `MiniAppIcon`（详情/旧格子用）和
`MiniAppGrid.kt` 的 `MiniAppIconShared`（网格实际用的那份）。后者只认 `http` 开头的字符串，
`file:` 或 `file:///android_asset/` 一律掉进"当文字显示"的分支 —— 所以换图片来源没用。
现在 `MiniAppIconShared` 直接委托给 `MiniAppIcon`，只有一个实现。

同一轮还修了：离线时清单为空，`else` 分支把整个网格换成空状态，**远程桌面那格会整格消失**；
以及编辑对话框自己又写了一份图标预览（内置图标在那里是空白）。

验证方式：模拟器 `emulator-5554` 常驻，`adb install -r -d app-debug.apk` → `am start` →
`uiautomator dump` 拿控件坐标 → `input tap` → `screencap` 看真实渲染。**UI 改动不要只看代码路径。**
