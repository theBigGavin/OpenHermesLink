# M-812 · 链 hold 三道 · android-11 第四实例 · 2026-12-10

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android-11`，分支 `lane/android-11`）。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例 env：`HL_DEVICE_HOLDER=lane-android-M-812`（hlopd 写令牌可用，能提交 run；靶 = 默认 `gavin@m1` / `emulator-5554`）。

前序：`fa0dcca`（12-03）、`3861c0e`（12-09，把三道本体的「M-471 前置 + `fails=` 收尾」就地落到
落位分支 `lane/android`，已在 main）。本实例三道**逐条定性**，并对两道**真红源**动手。

## 0. 结论先行（逐条定性）

| gate | 定性 | 根因（实测） | 处置 | 读数 |
|---|---|---|---|---|
| `device_chat_dates` | 已绿 | — | 无 | run `20261210-112855-94b0` `ok`（7/7，45.5s） |
| `device_choice_card` | **夹具/工具** | 本体 `from hermeslink import adapter` 触发 hermes-agent 的 lazy-install **换解释器**（re-launch 到不带 aiohttp 的解释器），从头再跑卡在 `import aiohttp` → 壳折成 `fails=1` | 本体导入插件前设 `HERMES_DISABLE_LAZY_INSTALLS=1`（同 `e2e_test.py:71`） | run `20261210-113327-dfaf` `ok`（6/6，`widths=[860,860,860]`，28.9s） |
| `device_client_at_order` | **产品（App 出站帧无上限）+ 环境（staging 1752 个残留会话）** | App 把**整张订阅表**塞进一帧 `hello`/`subscribe`；staging 实测 **1752 个会话 / 840 845 B** ⇒ 单帧 ≈100 KB > 网关 `/app` 的 `MAX_TEXT_LEN=65536` ⇒ 服务端 **close 1009**，App 每 2–10s 重连又发同一帧（永久聋） | App：订阅帧按字节**切块**（`chunkSubscriptions`）；**已装新包实测 1009 死循环消失**（链路 `online`） | 见 §3（残留是环境层，未清） |

一句话：三道里 **chat_dates 全绿**；**choice_card 是「换解释器」夹具红，一行修好并当场复绿**；
**client_at_order 是产品（订阅帧无上限→网关 1009）叠加环境（staging 残留 1752 会话）**——产品层已修
（1009 消失），环境层（残留会话把 App 的入站渲染拖慢）未清，本 lane 边界内不清库。

## 1. 复现读数（只认实测）

```
$ ops/hlops run --kind check --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-11 --wait
run 20261210-112855-94b0  verdict=red
  device_chat_dates       ok     after_divider=['Today', 'today line A', 'today line B']  45.5s
  device_choice_card      FAIL   fails=1                                                   14.1s
  device_client_at_order  FAIL   last visible=None                                         44.9s
```

与协调者当场的 run `20261210-112109-9192`（`root=""`）同形（`choice_card fails=1`、`client_at_order last visible=None`）。

## 2. device_choice_card —— 夹具/工具（换解释器），已修 ✅

在**同一道窄判据**里加临时 tee 抓全输出，证据（`_m812_debug_choice_card.txt`，跑完已删）：

```
Traceback (most recent call last):
  File "<string>", line 1, in <module>
    import sys, runpy; sys.path.insert(0, '/home/user/.hermes/hermes-agent'); sys.argv = ['/data/.../device_choice_card.py']; sys._hermes_relaunched = True; runpy.run_path('/data/.../device_choice_card.py', run_name='__main__')
  File "/data/.../device_choice_card.py", line 99, in <module>
    import aiohttp
ModuleNotFoundError: No module named 'aiohttp'
```

根因：`device_choice_card.py` 要 `from hermeslink import adapter`（插件），导入触发 hermes-agent 的
lazy-install **换解释器**；换完后脚本**从头再跑**，而本体的 `_bootstrap()` 用 `HERMESLINK_CHOICE_CARD_
BOOTSTRAPPED=1` 防循环 ⇒ 不再自举 ⇒ 卡在 `import aiohttp` ⇒ 手写壳兜底 `fails=1`（读数像产品红）。
完整设备扫（`gw/tests/run_device_gates.sh:43` 导出该开关）从不复发，只有 `--kind check` 单跑踩到。

修：`gw/tests/device_choice_card.py:49-54` 在 `_bootstrap()` 里、导入插件**之前**加
`os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"`（口径同 `e2e_test.py:71`、`plugin_send_video_test.sh`）。
断言/阈值一字未改。

复绿：run `20261210-113327-dfaf` → `device_choice_card ok widths=[860, 860, 860]`（6/6，28.9s）。

## 3. device_client_at_order —— 产品（订阅帧无上限）+ 环境（残留会话），产品层已修 ⚠️

**证据链（run `20261210-113629-1e35` / `20261210-115917-5ac5`，临时 tee + logcat）：**

```
DBG contacts=1752 bytes=840845          # 网关 /api/v1/contacts：1752 个会话、840 KB（全是 *-node-<epoch> 残留）
logcat: linked (hello.ack) ... closed 1009 ... link ended: closed 1009; retry in 2s ... （每 2–10s 复读）
        rx message ... seq=185907/185908/185909       # 连发 10 条只到了前 3 条
visible=[0, 1, 2]  或  []                             # 采样窗口内只上屏 0–3 条
他端顺序一致 seq order=[0..9] / burst stored complete 10/10   # 网关侧 10 条齐全、顺序正确
```

- **产品根因**：App 在 `Link.kt` 把**每一个** `(node, profile)` 塞进**一帧** `hello`/`subscribe`
  （`profiles = subscriptions.map{…}` / `pushSubscriptions` 整表一帧）。网关 `/app` 是
  `web.WebSocketResponse(max_msg_size=MAX_TEXT_LEN=65536)`（`gw/hermeslink_gateway/app.py:226,3805`），
  客户端帧 >64 KiB ⇒ aiohttp **close 1009（message too big）**。会话越多帧越大，**一到 1752 个会话必炸**，
  且重连发同一帧 ⇒ 永久 1009 死循环、一条消息都进不来（本道断言恒红/抖动）。
- **环境根因**：staging 库残留 **1752** 个测试会话（门禁各自只清自己那一个 node，跑挂/被杀的 run 留残）。
  这是把"订阅帧涨过 64 KiB"这条潜伏缺陷**触发**出来的直接条件。

**修（App，边界内，根因层，非补丁）：**
- `LinkProfile.kt:38-74`：新增纯函数 `chunkSubscriptions(pairs, maxBytes=48 KiB)` + 常量
  `SUBSCRIBE_FRAME_MAX_BYTES`。按 `len(node)+len(profile)+32` 估每对的帧占比，把整表切成**每块都在
  预算内**的若干块（顺序不变、一块不丢）。
- `Link.kt:1144-1162`：`pushSubscriptions` 改为 `chunks.all { ws.send(subscribeFrameJson(it)) }`
  （新增 `subscribeFrameJson`）。
- `Link.kt:1252-1281`：`hello` 只带**第一块** `profiles`，其余块紧跟其后作为 `subscribe` 帧发出
  （都先入 `pending`，`auth.ok` 后按序 flush）。
- `SubscriptionPairsTest.kt`：+3 例（1752 对必切多块 / 每块 ≤ 预算 / 切块不丢不改序；空集不产帧）。
  `./gradlew :app:testDebugUnitTest --tests 'cd.hermes.hermeslink.SubscriptionPairsTest'` →
  `tests="7" skipped="0" failures="0" errors="0"`。

**装包复测（`prepare_device.sh` + `install -r -d`，靶上原为同源 debug 包，数据/配对保留）：**
run `20261210-115538-016a`：header 变 **`online`**、logcat 里 **`closed 1009` 死循环消失**、消息能收
（`rx message … seq=…`）⇒ **产品层的 1009 红已消**。

**残留红 = 环境层**：同一 run `20261210-115917-5ac5` 里 App 仍 `visible=[]`（`dump2=[0]`），因为
它一连上就要为 1752 个残留会话逐个重算未读并渲染（logcat 刷 `unread chat=*-node-*…` 连续上百条），
把连发的 10 条气泡**拖延出**判据的固定采样窗（burst 后 3s 采 `order1`、再 3s 采 `order2`）。
断言一字未改；**不靠清库/放宽窗口来"转绿"**。

**环境层处置（不在本 lane 边界内，交协调者）**：staging 残留 1752 个 `*-node-<epoch>` 会话需清理
（`AGENTS.md` 已知纪律：**只在没有 sweep/gate 在跑时**清，别在扫中途清，否则并发门禁夹具被删、当场变红）。
清掉残留后 App 订阅集合变小、入站渲染不再被拖慢，本道应即绿（产品层已修，链路已 `online`）。

## 4. 抖动记账（P=pass / F=fail）

| 档（时间 / 运行） | chat_dates | choice_card | client_at_order | 读法 |
|---|---|---|---|---|
| 协调者 `20261210-112109-9192`（root=""，旧包） | P | F `fails=1` | F `last visible=None` | 复现前读数 |
| 本 lane `20261210-112855-94b0`（worktree，旧包） | P 7/7 | F `fails=1` | F `last visible=None` | 同形 |
| 本 lane `20261210-113327-dfaf`（choice_card 修后） | — | **P** 6/6 | F | choice_card 转绿 |
| 本 lane `20261210-115538-016a`（装新包后） | P | P | F `last visible=None` | 1009 死循环已消，残留=环境 |
| 本 lane `20261210-115917-5ac5`（装新包后） | — | — | F `dump1=[] dump2=[0]` | 同一环境红，抖动幅度 0–3 条 |

`client_at_order` 的抖动**不是随机**：可见条数 = 采样窗前 App 从 1752 个残留会话里抢出多少入站渲染，
故 `[]`/`[0]`/`[0,1,2]`/`[0,1,2,3]` 都出现过。属**环境负载**，非"产品偶发"。

## 5. 改了哪些文件（file:line）

| 文件 | 改动 |
|---|---|
| `gw/tests/device_choice_card.py:49-54` | `_bootstrap()` 内导入插件前设 `HERMES_DISABLE_LAZY_INSTALLS=1`（夹具/工具红） |
| `app/app/src/main/java/cd/hermes/hermeslink/LinkProfile.kt:38-74` | `SUBSCRIBE_FRAME_MAX_BYTES` + `chunkSubscriptions`（纯函数） |
| `app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1144-1162,1252-1281` | 订阅帧切块发送（`subscribeFrameJson` / 分块 `pushSubscriptions` / hello 只带首块 + 后续块） |
| `app/app/src/test/java/cd/hermes/hermeslink/SubscriptionPairsTest.kt:53-84` | `chunkSubscriptions` 三例单测 |
| `gw/tests/M-812-android-11-fourth-instance-20261210.md` | 本报告 |

未动判据断言/阈值/观察窗；未动 `macos/`、`ios/`、`gw/hermeslink_gateway/`、`ops/`；`check(` 增删=0。

## 6. 未验证 / 边界（状态，非故障）

- **`client_at_order` 当堂窄判据绿：未达**——产品层已修（1009 死循环消失、链路 `online`），残留红是
  **环境层**（staging 1752 个残留会话拖慢入站渲染）。清库（在无 sweep 时）后即应绿；本 lane 不动库
  （边界 + `AGENTS.md` 纪律），交协调者。
- **`chat_dates` / `choice_card` 绿：已达**（run `…-94b0` / `…-dfaf`）。
- 本 lane 只跑这三道窄判据，未跑全量设备扫；未 `git push`、未重启服务、未发版、未往真实会话发消息。
- 未读/打印任何密钥类文件或网关 env 值。

BLOCKED(部分): `device_client_at_order` 的**当堂绿**受**环境层**（staging 残留 1752 会话）阻塞——
产品层根因（订阅帧无上限 → 网关 1009）已在 `app/` 修并**装包复测**（1009 死循环消失、链路 `online`），
但残留会话把连发气泡拖延出固定采样窗；按纪律不在 lane 内清库/放宽窗口。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
