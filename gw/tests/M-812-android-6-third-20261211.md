# M-812 · 链 hold 的未挂单红（三道）· android-6 工位（第三实例）· 2026-12-11

角色：HermesLink **android lane**（story M-812，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-6`，分支 `lane/android`（HEAD `753d2b9`），
租约 `4f4d862bdf4f`（`["gw/tests","app"]`，到期 `2026-12-11T06:02:27+08:00`，worktree=本工位），
`HL_DEVICE_HOLDER=lane-android-M-812`。`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
**判据断言 / 阈值 / 观察窗一字未改**；本实例不写 `gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。

> 本实例与同工位并发实例 `ec4e00c`（`M-812-android-6-20261211.md`）、`476651d`
> （`M-812-android-6-second-20261211.md`）**结论一致**；新增两条当堂只读设备证据（§1.3 / §2.3 区分证据）
> 与逐行 `git blame` 根因定位（§3），用于把「产品红在哪一层」钉死。

## 0. 结论先行（逐条定性）

| gate | 当堂读数（权威 run `20261211-035935-cf03`，hlopd 只读口） | 定性 | 本 lane 可改？ |
|---|---|---|---|
| `device_chat_dates` | **ok** `after_divider=['Today','today line A','today line B']` 48.1s | **绿（无红源）**；链 hold 那条红=`wt/android-5` 工位 0.2s 夹具/环境假红 | 夹具已在 HEAD，无需改 |
| `device_choice_card` | **ok** `widths=[860,860,860]` 37.2s | **绿（无红源）**；同上假红同族 | 夹具已在 HEAD，无需改 |
| `device_client_at_order` | **FAIL** `last visible=None` 85.0s | **产品红**（网关对 `hello`/`subscribe` **整集替换**，与 App 订阅**切块**冲突）；被**环境**（staging 残留会话把订阅表撑过一块）触发 | 修点在 `gw/hermeslink_gateway/app.py`，`/lease/check` 实读 `covered=false` ⇒ **BLOCKED** |

- 当前三道里唯一未闭环问题单 = **#1017 [P1] `device_client_at_order`**（since `2026-12-10T17:42:49`，
  `recur_count=49`，最近一次 `20261211-035935-cf03`）。`device_chat_dates` / `device_choice_card`
  名下**无未闭环单**（链 hold 的假红已被上两个实例证伪）。

## 1. 复现命令与读数（只认实测）

### 1.1 官方组合验收命令 —— 401（沙箱无写令牌，**状态非故障**）

```bash
$ cd /home/user/hermes_space/wt/android-6 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-6 --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
EXIT=1
```

- `env | grep -iE 'HLOPS'` → 只有 `HL_DEVICE_HOLDER=lane-android-M-812`；`HLOPS_TOKEN` **未注入**，
  `~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/` 在沙箱内**不可见**。`127.0.0.1:7799/health` → **200**
  （hlopd 在跑，只是**写**被鉴权挡下）——读数=**鉴权状态**，不是门禁红。（与既有各实例同口径。）
- 故事的 `ops/hlops` 是相对路径；工位无 `ops/hlops`，官方入口在治理仓
  `~/hermes_space/hermeslink-infra/ops/hlops`。

### 1.2 权威读数（hlopd 只读口）

```
GET http://127.0.0.1:7799/runs/20261211-035935-cf03
actor=ops  exit_code=1  verdict=red  03:59:35 → 04:02:26
  device_chat_dates      ok     after_divider=['Today', 'today line A', 'today line B']   48.1s
  device_choice_card     ok     widths=[860, 860, 860]                                   37.2s
  device_client_at_order FAIL   last visible=None                                        85.0s
```

与上两实例（`20261211-032354-04a7` / `20261211-025354-09a7`）同形：`chat_dates`/`choice_card` **每档绿**，
`client_at_order` **恒红同一行 `last visible=None`**。

### 1.3 当堂只读设备实测（本实例新增，靶 = m1-avd，`gavin@m1` / `emulator-5554`）

```bash
HERMESLINK_DEV_HOST=gavin@m1 HERMESLINK_DEV_SERIAL=emulator-5554 \
  bash ops/dev.sh shell -- logcat -d -s HermesLink:V      # 只读
```

| 读数 | 值 |
|---|---|
| logcat 行数 | 2296 |
| `linked (hello.ack)` | **6**（发生了完整握手） |
| `1009`（message too big） | **0** |
| `closed` | **0** |
| `unread chat=<pair>` distinct | **1130** |
| 样本 | `socket open -> https://staging.example.com:50191/app` · `socket device authenticated: d_QX-JlIxhgN8p` · `linked (hello.ack)` |

读法（区分证据）：
- **不是 1009 死循环**：`1009=0` ⇒ 靶上装的是**切块后的** App（`chunkSubscriptions` 已生效），
  「App 把整表塞一帧 → 网关 close 1009」那条旧红**已消**（`7163ea6` 的 App 切块）。
- **不是掉线 / 未认证**：`socket device authenticated` + `linked (hello.ack)` 成立。
- **环境放大器当堂坐实**：App 一连上就为 **≥1130 个 `*-node-<epoch>` 残留会话**逐个重算未读
  （`unread chat=adaptive-node-1795146977/…`、`cc-node-…`、`cd-node-…` 连续刷屏）⇒ 订阅表远大于 48 KiB
  一块，被切多帧。

## 2. 逐条定性（产品 / 夹具 / 环境）

### 2.1 `device_chat_dates` —— 绿
当堂 ok 48.1s（真跑进断言，非 SKIP）。夹具既有修复（M-471 前置、`devhost.env_value`、有界轮询）
已在 HEAD；本体 blob `02f01516`（与上两实例逐字节相同）。链 hold 的红是 §2.3 同族的工位秒败。

### 2.2 `device_choice_card` —— 绿
当堂 ok `widths=[860,860,860]`（三按钮并排成立）。`HERMES_DISABLE_LAZY_INSTALLS=1` 夹具修复已在
HEAD（`gw/tests/device_choice_card.py:49-54`）；本体 blob `c2614443`。

### 2.3 `device_client_at_order` —— 产品红（网关契约），环境放大

代码事实（HEAD `753d2b9`，只读）：

| 侧 | 位置 | 行为 |
|---|---|---|
| 网关 | `gw/hermeslink_gateway/app.py:3869-3877` | `hello` 与 `subscribe` **都整集替换** `client.subscriptions = {…}`（**只留最后一帧**） |
| 网关 | `app.py:131` `wants()` | `return (node, profile) in self.subscriptions` —— 不在集合里的 `(node,profile)` live 帧被**静默丢** |
| 网关 | `app.py:3946-3959` | 注释写「`subscribe` **只回放这次新增的那几对**」，实现却先替换再 `added = client.subscriptions - prev_pairs` ⇒ **语义自相矛盾** |
| App | `app/.../LinkProfile.kt:45-73` | `SUBSCRIBE_FRAME_MAX_BYTES=48*1024` + `chunkSubscriptions`（订阅集超预算就**切多帧**） |
| App | `app/.../Link.kt:1129/1223-1226/1257-1281` | `subscriptionPairs = contacts + extras`；`hello` 只带**首块**、其余块作多个 `subscribe` 帧 |
| App | `app/.../LinkProfile.kt:33-36` | 探针（打开着的会话）在 `extras`；但 seed 已把它放进 `contacts` **最前**（最新 seq）⇒ 落**首块** |

合成：`hello(chunk0)` → subs=chunk0（探针可见）；`subscribe(chunk1..k)` 每次**替换** ⇒ 最终 subs=**末块**，
探针所在的 chunk0 被丢 ⇒ burst 的 live 帧按 `(node,profile)` 扇出丢弃 ⇒ 屏幕 `order1=[]` ⇒
`last visible=None`。

区分证据（本实例当堂，§1.3）：`1009=0`（**非**整表一帧的 1009 死循环）、`linked (hello.ack)=6`
（**非**未连/未认证）、distinct 残留会话 **1130**（**是**环境放大器）。三条合起来唯一指向：
**探针订阅被网关末帧替换丢掉**。

## 3. 根因层（逐行 blame，本实例新增）

```bash
git blame -L 3946,3959 gw/hermeslink_gateway/app.py
  3946 b940f075 # `hello` 回放全部订阅；`subscribe` **只回放这次新增的那几对**。
  3955 b940f075 if op == "hello": await self._replay_for_app(...)
  3957 b940f075 else: added = sorted(client.subscriptions - prev_pairs)
```

- **赋值 `client.subscriptions = {…}` 是初始代码**（`980d36d0`，2026-10-27，见 `:3869` blame）——
  原契约是「客户端每帧送**完整**订阅集，服务端**替换**」。
- **M-603（`b940f075`，2026-11-30 22:30）** 加了 `prev_pairs` / `added = … - prev_pairs` 与
  「subscribe 只补**新增**的 pair」注释，但**漏改赋值**（仍是替换）⇒「新增」永远等于「这一帧的全集」，
  注释与实现自相矛盾。
- App 侧 M-812（`7163ea6`）为避免 1752 对超 64 KiB 被 `close 1009`，把整表**切多帧**——
  在「替换」语义下**只有末帧存活**，于是探针被丢。
- **正确解在网关**：`subscribe` 改**并入**（`client.subscriptions |= {…}`，与 `:3946-3959` 注释对齐），
  或把 `/app` 的 `max_msg_size`（`app.py:226 MAX_TEXT_LEN=65536`、`:3805`）放大到能容一帧。
  **App 侧无正确解**：单帧整集必 `1009`；切块 + 网关替换必只留末块。

## 4. 修点归属（租约实测）

```bash
$ curl -s 'http://127.0.0.1:7799/lease/check?paths=gw/hermeslink_gateway'
{"covered": false}
$ curl -s 'http://127.0.0.1:7799/lease/check?paths=gw/tests,app'
{"covered": true, "lane":"android", "lease":"4f4d862bdf4f", "paths":["gw/tests","app"],
 "expires_at":"2026-12-11T06:02:27+08:00"}
```

`pool_autofeed.sh:116` 对 android lane **显式 deny `gw/hermeslink_gateway/,macos/`**。⇒ 本 lane 无法修绿。

**两条能清干净的路（都在本 lane 边界外，交协调者）**：
1. **网关故事**（推荐，治根因）：`gw/hermeslink_gateway/app.py:3869-3877` 的 `subscribe` 改并入
   （或放大 `/app` `max_msg_size`）；租约含 `gw/hermeslink_gateway/`。
2. **环境清理（ops）**：清 staging 残留 `*-node-<epoch>` 会话（当堂 distinct ≥1130，实测 1752/840845B）。
   订阅集缩回一块以内后，App 只发一帧、网关替换=全集，本道自绿。
   ⚠ 按 `AGENTS.md` 纪律：**只在没有 sweep/gate 在跑时清**，否则并发门禁夹具被删、当场变红。

> **重复派发不会改变结论**：本工位三次实例（`ec4e00c`/`476651d`/本单）读数与定性完全一致；
> 在网关或 staging 未动之前，android lane 再跑多少次都恒红同一行。

## 5. 抖动记账（P=passed / F=failed）

| 档（时间 / run / 靶） | chat_dates | choice_card | client_at_order | 备注 |
|---|---|---|---|---|
| 12-10 17:30 `20261210-173004-1698` | P 57.8s | P 52.8s | **P 51.0s** | 健康窗口（订阅集未跨多块） |
| 12-11 00:25–00:40 多档（ops/hermes/android） | P 45–50s | P 34–37s | F 79–86s | 同形 |
| 12-11 01:39 `20261211-013906-1b64`（`wt/android-5`） | F 0.2s | F 0.2s | F 0.2s | **夹具/环境假红**（工位无解释器；`#1027`/`#1028` 来源） |
| 12-11 02:12–03:16 多档 | P 45–58s | P 33–46s | F 72–86s | ops / android |
| 12-11 03:59 `20261211-035935-cf03`（**本段最新**） | **P 48.1s** | **P 37.2s** | **F 85.0s** | 权威组合 run |

读法：`chat_dates`/`choice_card` **无产品红源**（唯一红是坏扫窗口 + 01:39 秒败假红）；
`client_at_order` **同一代码两态**（12-10 17:30 绿 → 其后恒红），翻转条件 = 订阅集是否跨多块 ⇒
**确定性契约缺陷，非随机抖动**（抖动根因即 §3）。

## 6. 改了哪些文件

- **新增** `gw/tests/M-812-android-6-third-20261211.md`（本报告，在租约 `gw/tests` 内）。
- **未改任何代码 / 判据 / 断言 / 阈值 / 观察窗 / 样例**：三道本体 blob 与 HEAD 逐字节相同 ——
  `device_chat_dates=02f01516`、`device_choice_card=c2614443`、`device_client_at_order=c9283c39`。
- 未动 `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`；未 `git push`、未重启服务、未发版、
  未往真实会话发消息；设备侧只读（`dev.sh shell -- logcat -d`）；未读/打印任何密钥或网关 env 值。

## 7. 未验证 / 边界（**状态，非故障**）

- **官方 `ops/hlops run … --wait` 当堂读数：未测** —— 沙箱无 `HLOPS_TOKEN`（§1.1，401 状态）。
- **`device_client_at_order` 端到端绿读数：未测** —— 修点在 `gw/hermeslink_gateway/`，
  `/lease/check` 实读 `covered=false` ⇒ 越出租约；且每帧订阅读数需网关诊断鉴权，未绕。
- **触发的确切会话数**：当堂 logcat distinct `unread chat=` = **1130**（非全量 1752，logcat 窗口有限），
  以「≥1130 残留 × 恒红 × `1009=0`」三条反推订阅集跨多块。
- 未跑全量设备扫（红线：仅发版前跑一次）。

---

BLOCKED（产品，修点越界）：`device_chat_dates` / `device_choice_card` 当堂 **绿**（权威 run
`20261211-035935-cf03` ok 48.1s/37.2s；链 hold 的红=工位解释器/env 假红）。`device_client_at_order` 红 =
**网关对 `hello`/`subscribe` 整集替换**（`app.py:3869-3877`，扇出 `:131`；自身注释 `:3946-3959` 写的是增量，
逐行 blame 定位为 **M-603 `b940f075` 加了增量 `added` 却漏改赋值**）与 **App 订阅切块**
（`LinkProfile.kt:45-73`、`Link.kt:1257-1281`）的契约冲突，被 **staging 残留会话**（当堂 distinct ≥1130）放大。
区分证据：`1009=0`（非整表一帧死循环）、`linked (hello.ack)` 成立（非掉线/未认证）、残留会话刷屏（环境）。
本 lane 租约 `gw/tests, app`（`gw/hermeslink_gateway/` 实读 `covered=false`，
`pool_autofeed.sh:116` 显式 deny）⇒ 无法修绿。对应 **#1017**。建议：开**网关故事**（`subscribe` 并入
`|=`；或放大 `/app` `max_msg_size`），或由 ops **在无 sweep 时**清 staging 残留。**判据断言/阈值一字未改。**

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
