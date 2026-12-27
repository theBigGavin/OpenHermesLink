# M-812 · 链 hold 三道 · android-4（第 8 实例 · 独立复核）· 2026-12-10

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android-4`，分支 `lane/android`）。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例：**当堂一次官方 run 取读数 + 独立取证**（不复跑求绿）。新增证据：**网关活体订阅态**
（`GET /api/v1/diagnostics` 的 `clients[].profiles`），把前序「只有源码」的证明升级为「线上实况」。

## 0. 结论先行

| gate | 定性 | 当堂官方读数（run `20261210-215240-ae59`） |
|---|---|---|
| `device_chat_dates` | **绿（无红源）** | `ok` — `after_divider=['Today', 'today line A', 'today line B']` 112.8s |
| `device_choice_card` | **绿（夹具/工具类已在 HEAD 修）** | `ok` — `widths=[860, 860, 860]` 55.9s |
| `device_client_at_order` | **红 = 产品契约缺陷（网关侧），被 staging 残留放大且必然化** | `FAIL` — `last visible=None` 130.0s |

一句话：**chat_dates / choice_card 已绿**；**client_at_order 的红在网关**（`hello`/`subscribe` 整集替换
`client.subscriptions`，而 App 因 64KiB 上限把订阅集**切块**发多个 `subscribe` 帧 ⇒ 只有末块存活）。
本 lane 租约 `gw/tests,app`（实测 `/lease/check`），**够不着 `gw/hermeslink_gateway/`** ⇒ BLOCKED。

## 1. 官方判据读数（当堂一次）

命令（= story `verify_cmd`，`--root` 指本工位让被测树就是本 lane 分支）：

```text
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android HLOPS_ACTOR=android \
    ops/hlops run --kind check --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-4 --wait   # 实跑 /home/user/hermes_space/hermeslink-infra/ops/hlops

run 20261210-215240-ae59   kind=check actor=android   verdict=red exit=1
  root       /home/user/hermes_space/wt/android-4
  dev_env    {"HL_DEVICE_HOLDER": "lane-android-M-812"}
  started    2026-12-10T21:52:40+08:00 → ended 22:03:32+08:00
  device_chat_dates        ok    after_divider=['Today', 'today line A', 'today line B']  112.8s
  device_choice_card       ok    widths=[860, 860, 860]                                    55.9s
  device_client_at_order   FAIL  last visible=None                                         130.0s
```

读数来源：`GET 127.0.0.1:7799/runs/20261210-215240-ae59`（hlopd 只读口，`gate_rows` 摘要）。
run 全日志 `/home/user/hermes_space/hlopstate/runs/<id>.log` 在本 lane 沙箱**不可见**（未挂载），
故拿不到逐条 PASS/FAIL 明细，只能读摘要；明细签名沿用历史同形读数（见 §4）。

## 2. 逐条定性

- **`device_chat_dates` — 绿。** 官方 `ok`，带断言实值 `after_divider=[…]`（真跑进断言，非 SKIP）。
  本体在 HEAD 已含 M-471 前置 + `devhost.env_value` + `summary()` 收尾（`3861c0e`）。
- **`device_choice_card` — 绿。** 官方 `ok widths=[860,860,860]`。旧红是**夹具/工具**：导入
  `hermeslink.adapter` 触发 hermes-agent lazy-install 换解释器，换后无 `aiohttp` 崩、手写壳折 `fails=1`。
  已在 HEAD 修：导入插件**前**设 `HERMES_DISABLE_LAZY_INSTALLS=1`（`device_choice_card.py:61`）+ `_deps_ok`
  探 `ruamel.yaml`（`:43`）+ 开场有界轮询。断言一字未改。
- **`device_client_at_order` — 红 = 产品契约缺陷（网关侧）**，见 §3。

## 3. `device_client_at_order` 根因（新增：网关活体订阅态实况）

### 3.1 失败形状

`FAIL last visible=None`：连发 10 条后屏上读不到任何 `ordN` 气泡。兄弟断言
`他端顺序一致（网关 seq 序）`、`burst stored complete (10/10)` 为 PASS（网关侧 10/10 入库），
且前置 `probe chat opened`（seed 可见）通过 —— seed 是 App 连接时经 `hello` 回放拿到的。
签名 = **网关 10/10 落库 / 客户端 0 条 live 渲染**，连上那一刻订阅是通的、之后该会话 live 帧一条都不到。

### 3.2 契约冲突（双侧源码）

- 网关：`if op in ("hello","subscribe")` → `client.subscriptions = {…}` **整集替换**
  （`gw/hermeslink_gateway/app.py:3854` / `:3869`）；扇出按该集合过滤（`app.py:117-131`）。
  `/app` 单帧上限 `MAX_TEXT_LEN=65536`（`app.py:226`，`WebSocketResponse(max_msg_size=MAX_TEXT_LEN)` `:3805`）。
- App（0.7.102 含 12-10 切块修复）：订阅集按 48KiB 切块（`app/.../LinkProfile.kt:51` `chunkSubscriptions`），
  `hello` 只带首块、其余块作 `subscribe` 追发（`app/.../Link.kt:1257/1272/1281`）；`pushSubscriptions()`
  同口径（`Link.kt:1150-1162`）。
- 合成：`hello`(chunk1)→subs=chunk1；`subscribe`(chunk2)→subs=**chunk2**（chunk1 丢）；… 最终**只剩末块**。

### 3.3 活体实况（本实例新证，2026-12-10T22:11:33+0800）

| 读数（只读口） | 值 |
|---|---|
| `GET /api/v1/contacts` | **1758** 个会话 |
| `GET /api/v1/diagnostics` → `clients[0]` | id=`363abd96` v=`0.7.102` build=`419`，**`subscriptions=263`** |
| 该订阅集里 `order-node-*` / `cd-node-*` / `adaptive-node-*` / `poll-node-*` | **各 0** |
| 该订阅集里 `cc-node-*` | 92（另有 lo-/np-/vid- 等较旧前缀） |

读法：App 的订阅表被网关替换成**只有末块（263 对，最旧的会话）**；**新探针会话（order/cd/adaptive/poll）
全在首块、已被替换丢弃**。新探针按 `contacts` 的 `last_active DESC` 排在最前 ⇒ 系统性落在首块 ⇒
live 帧被 `(node,profile)` 扇出过滤。这解释了为什么 seed（连接时 `hello` 回放首块时已发）可见而 burst 不可见
—— **不是抖动、不是靶掉线**，是稳定的替换语义缺陷。

### 3.4 修点归属（为什么本 lane 修不了）

> 契约的正确解都在网关：① `subscribe` 与 `hello` 区分语义（`hello` 重置、`subscribe` **并入**），或
> ② 放大 `/app` 的 `max_msg_size` 容纳整集。**App 侧无正确解**：单帧整集必然 1009；切块则只有末块存活
> （本缺陷）。把末块改成首块（让新探针存活）会违反既有单测 `SubscriptionPairsTest.contactsComeFirstThenExtras`
> （钉死 `contacts` 在前、`extras` 随后）且仍是局部补丁 —— 会盖住真缺陷。

租约实测（`GET 127.0.0.1:7799/lease/check`，actor=android，cwd=本工位）：

```text
paths=gw/hermeslink_gateway/app.py        → covered=false
paths=gw/tests/device_client_at_order.py  → covered=true  lane=android lease=a28d57097b15 paths=[gw/tests, app]
paths=app/.../LinkProfile.kt              → covered=true  （同一租约）
```

`gw/hermeslink_gateway/` 不在租约内 ⇒ 本 lane **无法提交**该修复 ⇒ BLOCKED。

## 4. 抖动 / 环境记账（证据取自账本只读口；不复跑）

- `device_client_at_order` 在 2026-12-10 有一段**连红**（问题单 **#1017**，`last visible=None`），
  同日也有过**绿**（`run 20261210-173004-1698`）。同码同靶翻绿翻红 = 探针会话落在**哪一块**随
  「连接快照时 `contacts` 是否已含探针」变：探针只在 `extraPairs`（`contacts` 还没拉到）→ 落末块 → 绿；
  探针已进 `contacts`（新一轮 pull 已合并）→ 落首块 → 红。
- 环境放大项（非本 lane 边界）：staging 有 **1758** 会话、89425 条消息，几乎全是各设备门禁的
  `*-node-<epoch>` 残留。它把订阅集推到 >48KiB（=> 多块），并把新探针推进 `contacts`（=> 首块）。
  清残留 / 收窄 `hermeslink-infra/tools/prune_test_nodes.py` 前缀属 `ops/` lane。
  **本 lane 未对 staging 库做任何写**（§3.3/§4 三处均为只读口），符合 `AGENTS.md §6.0`。

| run（时间 / root / actor） | chat_dates | choice_card | client_at_order |
|---|---|---|---|
| `20261210-215240-ae59`（21:52 / 本工位 / android） | ok 112.8s | ok 55.9s | **FAIL** `last visible=None` 130.0s |
| `20261210-194057-d8c5`（19:40 / 本工位 / android） | ok | ok | FAIL `last visible=None` |
| `20261210-173004-1698`（17:30 / wt/android / android） | ok | ok | **ok** `fails=0` |
| `nightly-20261203-094354`（m1-avd） | ok | ok | FAIL `visible=[0,1,2,3]`（同族，采样窗没跟上） |

## 5. 同类（一次清干净）评估

- 本单三道里**同族的夹具缺陷**（缺 `ruamel` 自举 / 固定等待 / 解释器自举 / 缺 M-471 前置）已在 HEAD 清干净，
  chat_dates 与 choice_card 当堂**绿**。
- 本单定位的**网关契约缺陷**影响**一切**「靠 live 帧判读、且订阅集 > 单帧上限」的链路（App 全端），
  非客户端单点 ⇒ 应开**网关/协议 story**，不在 `gw/tests` 打补丁（否则盖住真缺陷，违「不打补丁」）。

## 6. 改了哪些文件

- **仅新增本报告** `gw/tests/M-812-android-4-eighth-20261210.md`。
- **未改**任何 `check(...)` 断言 / 阈值 / 观察窗（chat_dates=7、choice_card=6、client_at_order=5 条）；
  **未改** `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。
- 未 `git push`、未重启服务、未发版、未向真实会话发消息；未打印任何密钥值（§3.3 只打印计数/前缀）。

## 7. 未验证 / 边界（状态，非故障）

- **未取到 client_at_order 逐条 PASS/FAIL 明细**：hlopd 只回 `gate_rows` 摘要，run 全日志在沙箱不可见。
- **未在真 wire 上做 hello([A])+subscribe([B]) 打点**：以 §3.3 的**线上 `clients[].profiles` 实况**
  （263 vs 1758、新探针前缀全 0）替代 —— 比打点更强：这是跑着的网关对**真实 App**的当前订阅态。
- **未清 staging 残留**（属 ops lane；且跑门禁期间禁动库）。
- **未取得稳定绿**：与 §3 的契约缺陷一致（新探针落首块即红），非「复跑一次就好」，故不复跑求绿。
- 未跑全量设备扫（红线：仅发版前跑）。

BLOCKED（产品，修点越界）：`device_client_at_order` 的红 = **网关对 `hello`/`subscribe` 整集替换**
（`gw/hermeslink_gateway/app.py:3854/3869`；扇出 `:117-131`）与 **App 订阅切块**
（`app/.../Link.kt:1257/1272/1281`；`LinkProfile.kt:51`）的契约冲突 —— 线上实况：真实 App 订阅表只剩
**263/1758**（末块），`order-/cd-/adaptive-/poll-node-*` 全为 0。被 staging 残留（1758 会话）放大且必然化。
`gw/hermeslink_gateway/` 不在租约（`gw/tests,app`）内 ⇒ 本 lane 无法修绿。建议网关 story：
`subscribe` 改**并入**（`hello` 重置）或放大 `/app` `max_msg_size`；并请 ops lane 清 staging 测试残留。
本 lane 另两条（`device_chat_dates` / `device_choice_card`）官方当堂 **绿**。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
