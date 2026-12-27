# M-812 · 链 hold 三道（device_chat_dates / device_choice_card / device_client_at_order）· android-4 工位 · 2026-12-10

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android-4`，分支 `lane/android`，
`HL_DEVICE_HOLDER=lane-android-M-812`）。`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例：**持令牌当堂复现三道官方 run** + m1-avd 设备侧 logcat 区分证据。**判据断言 / 阈值 / 观察窗一字未改**。

## 0. 结论先行

| gate | 定性 | 本实例官方读数（run `20261210-232916-8bf7`） |
|---|---|---|
| `device_chat_dates` | **绿（无红源）** | `ok` — `after_divider=['Today','today line A','today line B']` 45.7s |
| `device_choice_card` | **绿（夹具/工具类已在 HEAD 修）** | `ok` — `widths=[860,860,860]` 35.1s |
| `device_client_at_order` | **红 = 产品契约缺陷（网关侧），被 staging 残留放大且必然化** | `FAIL` — `last visible=None` 77.3s |

一句话：**chat_dates / choice_card 已绿**；**client_at_order 的红在网关**（`hello`/`subscribe` 用
`client.subscriptions = {…}` **整集替换**，而 App 因单帧 64KiB 上限把订阅集**切块**成多个 `subscribe` 帧
⇒ 只有**末块**存活），被 staging 的 ~1760 个测试会话（>48KiB）放大成必然红。修点
`gw/hermeslink_gateway/`，**不在**本 lane 租约（`[gw/tests, app]`）⇒ **BLOCKED**（§5）。

## 1. 官方 run 读数（本实例，`HLOPS_LANE=android`，`--root` = 本工位）

```
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-4 --wait

run 20261210-232916-8bf7   kind=check actor=android   root=/home/user/hermes_space/wt/android-4
  dev_env={"HL_DEVICE_HOLDER": "lane-android-M-812"}   verdict=red exit=1
  device_chat_dates        ok    after_divider=['Today', 'today line A', 'today line B']  45.7s
  device_choice_card       ok    widths=[860, 860, 860]                                    35.1s
  device_client_at_order   FAIL  last visible=None                                          77.3s
```

窄判据复现（只跑红那道，各一次，用于区分证据）：

```
run 20261210-233944-463e   device_client_at_order  FAIL  last visible=None  70.7s
run 20261210-234552-7804   device_client_at_order  FAIL  last visible=None  75.0s
```

三条读数均经只读口 `GET 127.0.0.1:7799/runs/<id>` 核对（`verdict`/`gate_rows.reading`）。

## 2. 逐条定性

- **`device_chat_dates` — 绿。** 带断言实值 `after_divider=[…]`（真跑进断言，非 SKIP）。本体 HEAD 已有
  M-471 前置（`device_present`/`app_linked`）+ `devhost.env_value` 读凭据 + `summary()` 补 `fails=` 行；
  会话打开走有界轮询 `open_chat()`（`gw/tests/device_chat_dates.py:223/287`，**:259 起**）。**无红源**。
- **`device_choice_card` — 绿。** `widths=[860,860,860]`：三按钮并排成立。旧红是**夹具/工具**——导入
  `hermeslink.adapter` 触发 hermes-agent lazy-install 换解释器后缺 `aiohttp`，手写壳折成 `fails=1`。
  HEAD 已修：导入前 `HERMES_DISABLE_LAZY_INSTALLS=1`（`device_choice_card.py:61`）、`_deps_ok` 探
  `ruamel.yaml`（`:43`）、开场「等卡出现」有界轮询（`:245-250`）。断言一字未改。
- **`device_client_at_order` — 红 = 产品契约缺陷（网关侧）**，见 §3。

## 3. `device_client_at_order` 根因（源码 + 设备侧区分证据）

### 3.1 契约冲突（双侧源码，file:line）

- 网关 `gw/hermeslink_gateway/app.py:3854-3877`：`op in ("hello","subscribe")` 时
  `prev_pairs = set(client.subscriptions)`（:3855）后 **`client.subscriptions = {… for p in raw_profiles}`**
  （:3869-3873）= **整集替换**；扇出按该集合过滤（`wants()` :117-131）。单帧上限
  `MAX_TEXT_LEN=65536`（:226，`WebSocketResponse(max_msg_size=…)` :3805）。
  仅 `op=="hello"` 全量回放；`subscribe` 只回放 `added = client.subscriptions - prev_pairs`（:3957-3961）。
- App（0.7.102）：`hello` 只带**首块** `chunks.firstOrNull()`，其余块作多个 `subscribe` 追发
  （`app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1257/1272/1280-1281`）；`pushSubscriptions()`
  同口径（`:1150-1165`）。切块器 `LinkProfile.kt:51-73`（`SUBSCRIBE_FRAME_MAX_BYTES=48KiB`）。
- **合成**：`hello`(chunk0) → subs=chunk0（**回放** chunk0，含探针 ⇒ seed 可见）；`subscribe`(chunk1) →
  subs=**chunk1**（chunk0 丢）；…… 最终 subs=**末块**。探针若落**首块** ⇒ live 帧被 `(node,profile)`
  扇出丢弃 ⇒ burst 不可见。

### 3.2 设备侧区分证据（本实例新增；m1-avd = `devhost` 默认靶）

靶解析：`devhost._default_device_host()` 读 `hermeslink-infra/ops/device_host.conf` 第一条非注释行
= `gavin@m1` ⇒ 本道跑在 **m1-avd**（非 dev.sh 的 mini1，见 §4）。本实例在 `run 20261210-234552-7804`
期间于 m1-avd 抓 `logcat -v time -s HermesLink:V`（run 窗口 23:45:52→23:47:49）：

| 读数（App PID 25797，该 run） | 值 | 出处 |
|---|---|---|
| `linked (hello.ack)` | **有**（23:46:48 / 23:47:05 / …；整段 0 条 `closed 1009`） | 连接正常，非 1009 死链 |
| `chat open node=order-node-1796917596 profile=order-1796917596` | 有（23:47:00） | 深链**确实打开**了探针会话 |
| `queued order-node-…\|order-… paint=3938ms rows=0 cached=0` | **rows=0** | 打开时会话 0 行 |
| `report order-node-…/order-… paint=3938ms rows=0 render=1/0u` | **rows=0** | 该会话始终 0 行 |
| `frame: op=`（live 节点帧，`Link.kt` 仅 live 打） | **0** | live 一帧没进 App |
| `unread counts n=1657 / n=1759`、成片 `unread chat=<*-node-*>` | 洪水 | staging 残留会话把读循环占满 |

⇒ 靶上 App **连得上、深链会话也开得了**，但探针会话 `rows=0`、`frame: op=`=0：**live 帧根本没到 handler**
（不是「到了被抑制」），与 §3.1 的「探针落首块被替换丢弃」自洽。红**不是**「App 没连上」或「靶掉线」。
（探针 `order-`/`cd-`/`adaptive-`/`poll-` 前缀全 0 的线上活体订阅态，见前序实例第 8/9 实例只读口读数
`GET /api/v1/diagnostics`：真实 App 订阅表只剩 **264/1760**，`order-/cd-/adaptive-/poll-` 各 0。）

### 3.3 修点归属（为什么本 lane 修不了）

`gw/hermeslink_gateway/` **不在**本 lane 租约 `[gw/tests, app]`（`preflight_lease.py` 的 R6 核写权），
schema **禁改** `gw/`（`AGENTS.md` §边界「可改路径：`gw/tests/`、`app/`」）。正确解都在网关：
① `subscribe` 改**并入**（`hello` 重置、`subscribe` 用 `|=`），或 ② 放大 `/app` `max_msg_size` 容纳整集。
**App 侧无正确解**：单帧整集必 `1009`；切块则只有末块存活（本缺陷）；把末块改成首块会让旧会话丢，
且违反既有单测 `SubscriptionPairsTest.contactsComeFirstThenExtras`（钉死 `contacts` 在前）——仍是局部补丁。
故按「定位出根因、修点越界」交回。

## 4. 抖动 / 环境记账

- **staging 残留** = 各设备门禁的 `*-node-<epoch>` 测试会话累积到 **~1760**（profiles），把订阅集推到
  >48KiB ⇒ 多块；并把新探针推进按 `last_active DESC` 排序的 `contacts` 首块。清残留属 ops lane
  （`hermeslink-infra/tools/prune_test_nodes.py`）；**本 lane 未对 staging 库做任何写**。
- **靶争抢**：m1-avd 上同一时段并存多个 App PID（25284/25364/25499/25705/25797/26091/26176/26386…），
  即多道并发门禁共用同一台模拟器；与残留洪水一起把 App 读循环占满，放大「live 帧排不上」。
- **同码两态**：`20261210-173004-1698` 绿、`…-215240-ae59`/`…-232916-8bf7` 红，随「连接快照时探针是否
  已进 `contacts`（首块）」而变 ⇒ 抖动根因即本契约缺陷，不是独立抖动。
- **环境观察（非本道靶）**：默认 dev.sh 靶 mini1（`target_registry` priority=1，但 `devhost` 用
  `device_host.conf` ⇒ 本道跑 m1-avd）上的 App（versionCode=419/0.7.102）整缓冲 **0 条 `linked`、552 条
  `closed 1009`、0 条 `socket open`**，端点是 `staging.example.com`（Cloudflare 腿）；而 m1-avd 用
  `staging.example.com:50191`（直连腿）0 条 1009。mini1 属**全量扫池**，其 App 死链会拖红池内门禁 ——
  属环境/工具类（换靶重装包），不在本单边界，记录待 ops 处置。

| run（时间 / root） | chat_dates | choice_card | client_at_order |
|---|---|---|---|
| `20261210-232916-8bf7`（23:29 本工位） | ok 45.7s | ok 35.1s | **FAIL** `last visible=None` 77.3s |
| `20261210-233944-463e`（23:39 本工位，单道） | — | — | **FAIL** 70.7s |
| `20261210-234552-7804`（23:45 本工位，单道） | — | — | **FAIL** 75.0s |
| `20261210-215240-ae59`（21:52 本工位，前序实例） | ok 112.8s | ok 55.9s | **FAIL** 130.0s |
| `20261210-173004-1698`（17:30 wt/android，前序实例） | ok | ok | **ok** `fails=0` |

## 5. 改了哪些文件

- 仅本报告 `gw/tests/M-812-android-4-ninth-20261210.md`（在租约 `gw/tests` 内）。
- **未改**任何 `check(...)` 断言 / 阈值 / 观察窗；**未改** `app/`、`gw/hermeslink_gateway/`、`ops/`、
  `macos/`、`ios/`。三道本体 blob 与 HEAD 同。
- 未 `git push`、未重启服务、未发版、未向真实会话发消息；设备侧只做只读 `logcat -d` / `dumpsys`，
  未打印任何密钥值或网关 env 值。

## 6. 未验证 / 边界（状态，非故障）

- **未清 staging 残留**（属 ops lane；且跑门禁期间禁动库）。
- **本实例未独立复验**前序实例的 `GET /api/v1/diagnostics` 逐对读数（本 lane 沙箱读不到
  `~/.hermes/hermeslink-gw-staging.env`，且该文件属密钥类禁读）——以 §3.2 设备侧 logcat + 源码为独立证据。
- **未修 mini1 的 App 死链**（换靶/重装包属 ops；本道靶是 m1-avd）。
- 未跑全量设备扫（红线：仅发版前跑）。

---

BLOCKED（产品，修点越界）：`device_client_at_order` 的红 = **网关对 `hello`/`subscribe` 整集替换**
（`gw/hermeslink_gateway/app.py:3854-3877`；扇出 `:117-131`）与 **App 订阅切块**
（`app/.../Link.kt:1257/1272/1280-1281`；`LinkProfile.kt:51-73`）的契约冲突，被 staging 残留（~1760 会话）
放大且必然化。本实例当堂三读数：`20261210-232916-8bf7`（chat_dates ok 45.7s / choice_card ok 35.1s /
client_at_order FAIL `last visible=None` 77.3s），并复现 `-463e`（70.7s）、`-7804`（75.0s）。
区分证据：m1-avd 上 App 连得上（`linked (hello.ack)`、0 条 1009）、深链会话也打开，但探针会话
`rows=0`、整段 `frame: op=`=0 ⇒ live 帧根本没到 handler。
`gw/hermeslink_gateway/` **不在**租约（`[gw/tests, app]`）⇒ 本 lane 无法修绿。
建议：开**网关 story**（`subscribe` 改并入 `|=`，或放大 `/app` `max_msg_size`），其租约显式包含
`gw/hermeslink_gateway/`；并请 ops lane 清 staging 测试残留、处置 mini1 靶 App 死链。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
