# HermesLink for iOS（SwiftUI）

原生 iOS 客户端**起步骨架**（M-620）。与 Android / macOS **同一个网关、同一套协议**；iOS 这层
不另造协议 —— 线上帧格式与 `macos/Sources/HermesLink/GatewayLink.swift` 逐字同源：

| 契约 | 取值（与 mac/Android 同口径） |
|---|---|
| WS 路径 | `wss://<base>/app` |
| WS 握手头 | `Authorization: Bearer <deviceId>`（**只送 device id**，不是 `id.secret`；REST 才用 `id.secret`） |
| 认证 | 收到 `auth.challenge` → 回 `auth`，`mac = HMAC-SHA256(secret, "<nonce>|<ts>")` |
| hello | `op=hello`，**必须带 `profiles:[{node,profile}]`**（不带 = 空订阅、什么都收不到） |
| 订阅来源 | `GET /api/v1/contacts`（`node_id` + `profile`） |

## 结构

```
ios/
  HermesLink.xcodeproj/   工程文件（xcodebuild 的入口；版本号由构建时注入）
  HermesLink/
    HermesLinkApp.swift   入口；带 --link-selftest 时跑无头自测
    ContentView.swift     最小 UI（填 base/deviceId/secret → 连接，显示链路状态）
    GatewayLink.swift     WS 客户端（认证/hello/订阅/接收帧）
    AppConfig.swift       三要素：env 优先，再 UserDefaults
    LinkSelftest.swift    无头自测：连接→认证→hello→订阅→收帧，打印读数
    Info.plist            应用清单（$(MARKETING_VERSION)/$(CURRENT_PROJECT_VERSION) 构建时替换）
  tools/
    build_sim_app.sh      xcodebuild 编模拟器 .app（需要完整 Xcode）
    run_link_selftest.sh  启动模拟器 → 安装 → 启动自测 → 打印读数
    run_link_selftest_with_creds.py  凭据桥：stdin 收 creds → 设 env → exec run_link_selftest.sh
  tests/
    ios_app_builds_and_runs.py   骨架判据（M-620）
    ios_runs_on_mini1_sim.py     mini1 全闭环判据（M-867）
```

## 构建与运行（需要完整 Xcode 的 macOS）

```bash
cd ios
./tools/build_sim_app.sh                 # xcodebuild → build/HermesLink.app（模拟器切片）
HERMESLINK_CREDS_FILE="$HOME/Library/Application Support/HermesLink/credentials.json" \
  ./tools/run_link_selftest.sh           # 起模拟器、装、跑自测，读到 ios_link=PASS
```

实测（m1，Xcode 27.2 / 模拟器 udid 60947FC9-…）：
`app_bin_bytes=443016`、`ws_status=online`、`frames=2 ops=hello.ack,replay`、
`subscriptions=12`、`ios_link=PASS`。

## 判据

### ios_builds_and_links（M-855，主判据）

端到端最小闭环：构建产物存在 + 与网关建链 + **收发一条消息**。本体在
`gw/tests/ios_builds_and_links.py`（治理壳 `ops/checks/ios_builds_and_links.sh` 按此路径取本体），
由 `ios/tools/build_sim_app.sh` + `ios/tools/run_link_selftest.sh` 驱动：

```bash
# 真跑：编 + 模拟器 + 建链 + 收发（默认靶 m1，机队里唯一有完整 Xcode 27.2 的机台）
python3 gw/tests/ios_builds_and_links.py
# 纯函数自证能红能绿（不碰机台）
python3 gw/tests/ios_builds_and_links.py --selftest
```

绿 = `app_bin_bytes>0` + plist 版本/构建 == 仓库 `VERSION`/`BUILD` + `sim_device` + `ws_status=online`
+ `frames>0` + `sent_seq>0` + `recv_seq==sent_seq`（`ios_link=PASS`、`ios_echo=PASS`）。

收发靶固定为**无节点的收藏夹坐标** `(_favorites, ios-selftest)`：网关对收藏夹只落库 + 广播、
**绝不投给节点**（`gw/hermeslink_gateway/app.py:3599`），所以测试消息不会进任何真实会话、不触发任何
节点的 agent turn；自测收完回显后 `DELETE /api/v1/conversation?...&drop_contact=1` 自清（可重复跑）。

### ios_runs_on_mini1_sim（M-867，mini1 靶）

在 **mini1**（机队里 2026-12-04 起有完整 Xcode 27.2 的机台）上把最小闭环全跑一遍：
构建产物存在 + 装进模拟器可枚举 + 与网关建链并收发一条消息。本体在
`ios/tests/ios_runs_on_mini1_sim.py`：

```bash
python3 ios/tests/ios_runs_on_mini1_sim.py              # 真跑（mini1 编 + iPhone 17 模拟器 + 建链 + 收发）
python3 ios/tests/ios_runs_on_mini1_sim.py --selftest   # hermetic，自证能红能绿（不碰机台）
```

绿 = `app_bin_bytes>0` + plist 版本/构建 == 仓库 `VERSION`/`BUILD` + `sim_device` + `app_installed=true`
+ `screenshot_bytes>0` + `ws_status=online` + `frames>0` + `sent_seq>0` + `recv_seq==sent_seq`
（`ios_link=PASS`、`ios_echo=PASS`）。

**mini1 的凭据口径**：mini1 没有 `~/Library/Application Support/HermesLink/credentials.json`，
判据在发起端读现有凭据经 **stdin** 流给靶机的 `ios/tools/run_link_selftest_with_creds.py`
（不打印、不落盘）。凭据来源优先级：显式 `HERMESLINK_DEVICE_ID/SECRET` → 靶机自己的
`credentials.json` → `HL_IOS_CREDS_HOST`（默认 `m1`，带重试）。网关基址默认
`http://127.0.0.1:18890`（mini 的反向隧道 loopback，`ops/docs/env-facts.md` §7）。

实测（2026-12-04，mini1 → iPhone 17 `10A0ED69-…`）：`app_bin_bytes=482872`、
`app_plist=0.7.102/419`、`screenshot_bytes=127164`、`ws_status=online`、`frames=13`、
`sent_seq=126982`、`recv_seq=126982`、`6/6 checks passed`。详见 `ios/M867-report.md`。

**判据壳**：`ops/checks/ios_runs_on_mini1_sim.sh`（产品仓，薄转发壳 → `$WT/ios/tests/ios_runs_on_mini1_sim.py`）。
治理仓 `hermeslink-infra/ops/checks/` 对本 lane **只读**，但 `ops/lane_land.sh` 收尾时会从产品仓
同名路径把壳补进治理仓（`ops/lane_land.sh:57-76`），随后 `ops/hlops run --kind check --gates
ios_runs_on_mini1_sim --wait` 才有入口。

### ios_app_builds_and_runs（M-620，骨架判据）

`ios/tests/ios_app_builds_and_runs.py`：

```bash
# 默认靶 = 机队里 role 带 ios 的机台（mini1）
python3 ios/tests/ios_app_builds_and_runs.py
# 排障 / 另择已有完整 Xcode 的机台
HL_IOS_HOST=m1 python3 ios/tests/ios_app_builds_and_runs.py
```

绿 = 构建出 `app_bin_bytes` + 模拟器 `sim_device` 起来 + 应用日志 `ios_link=PASS`（带 `frames=N`>0）。

## 未决（需要 owner 拍板，M-620 停止条件）

- **形态**：iOS 是复用 macOS 端的视图层，还是走独立原生 UI？骨架阶段只做了"能连上网关"的最小
  SwiftUI 界面，**没有**照搬 mac 的视图 —— 按 story 停止条件留待 owner 决定。
- **配对**：目前三要素手填/注入；配对流程（`/api/v1/pairing/redeem`）照搬 mac 端后再替换。
- **发版链**（M-855 ④）：iOS 是否与 mac 同批发布、还是分批发，**需 owner 拍板**；未拍板前
  `ops/release-*` 不纳入 iOS（本 lane 未改发版链）。
- **靶机文档过时**：`ops/docs/env-facts.md` §7 写「mini 机队缺完整 Xcode」（2026-12-01 实测）；
  但 2026-12-04 实测 **mini1 / mini3 已有完整 Xcode 27.2**（`xcodebuild -version` 有读数），
  mini2/mini4 仍只有 CommandLineTools。本判据默认靶 `m1`（唯一同时有完整 Xcode + mac 端配对
  凭据的机台）；mini1/mini3 需先放配对凭据才能建链。治理仓文档待协调者同步。
