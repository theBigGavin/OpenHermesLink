# M-812 · 链 hold 三道（device_chat_dates / device_choice_card / device_client_at_order）· android-4 工位 · 2026-12-11 第十一实例

角色：HermesLink **android lane**（story M-812，迭代 `IT-2026-11-15-FIX-3`，工位
`/home/user/hermes_space/wt/android-4`，分支 `lane/android`，`HL_DEVICE_HOLDER=lane-android-M-812`，
`HLOPS_ATTEMPT_ID=1295`）。`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。

本实例与既有 `gw/tests/M-812-android-4-tenth-20261211.md`（`7d7a4ec`，同工位、同分支）**独立并发**：本实例
**持写令牌**（`HLOPS_TOKEN` 在进程 env 里），当堂提交并取到 **actor=android / root=本工位** 的官方 run
（`20261211-004043-1b07`）—— 补上前序实例「沙箱无令牌只能取 ops/hermes 提交的 run」的缺口。
**判据断言 / 阈值 / 观察窗一字未改**；**未改任何产品码 / 夹具**。

## 0. 结论先行

| gate | 定性 | 本实例官方 run（`20261211-004043-1b07`，actor=android，root=本工位） |
|---|---|---|
| `device_chat_dates` | **绿（无红源）** | `ok` — `after_divider=['Today','today line A','today line B']` 49.8s |
| `device_choice_card` | **绿（红源为夹具/工具，HEAD 已修）** | `ok` — `widths=[860,860,860]` 35.8s |
| `device_client_at_order` | **红 = 产品契约缺陷（网关侧）+ 环境放大（staging 残留）** | `FAIL` — `last visible=None` 86.1s |

一句话：**chat_dates / choice_card 已绿**；`device_client_at_order` 的红在**网关**（`gw/hermeslink_gateway/`）
——`hello`/`subscribe` 对 `client.subscriptions` **整集替换**，而 App 因单帧 64 KiB 上限把订阅集**切块**成多个
`subscribe` 帧 ⇒ 只有**末块**存活；staging 残留（~1759 会话）把订阅集推过 48 KiB ⇒ 必然切块 ⇒ 探针（最新会话，
按 `last_active DESC` 落**首块**）被丢。修点**不在**本 lane 租约（`gw/tests, app`）⇒ **BLOCKED**（§5）。

## 1. 验收命令与读数

```
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-4 --wait

run 20261211-004043-1b07   kind=check actor=android   root=/home/user/hermes_space/wt/android-4
  dev_env={"HL_DEVICE_HOLDER": "lane-android-M-812"}   verdict=red exit=1
  started 2026-12-11T00:40:43+08:00 → ended 00:45:54+08:00（墙钟 5m11s，含设备锁排队）
  device_chat_dates        ok    after_divider=['Today', 'today line A', 'today line B']  49.8s
  device_choice_card       ok    widths=[860, 860, 860]                                    35.8s
  device_client_at_order   FAIL  last visible=None                                          86.1s
```

> 第一次提交被设备单消费者**同批去重**（`{"error":"device_run_duplicate","run":"20261211-003747-253e"}`）——
> 非故障，正是「同一批判据已有 run 在跑，别重复提交」的既有语义；等该 run 出读数后本实例重提即拿到自己的 run。
> 三条读数经只读口 `GET 127.0.0.1:7799/runs/20261211-004043-1b07` 逐字核对。

同窗口佐证红非偶发（均为 `last visible=None`）：

| run（时间 / actor / root） | chat_dates | choice_card | client_at_order |
|---|---|---|---|
| `20261211-004043-1b07`（00:40 / android / 工位） | ok 49.8s | ok 35.8s | **FAIL** 86.1s |
| `20261211-003747-253e`（00:37 / ops / 主仓） | ok 46.0s | ok 37.2s | **FAIL** 81.5s |
| `20261211-002908-2fb4`（00:29 / hermes / 主仓） | ok 45.4s | ok 34.2s | **FAIL** 78.9s |
| `20261211-002521-1600`（00:25 / ops / 主仓） | ok 46.1s | ok 35.5s | **FAIL** 82.8s |
| `20261210-173004-1698`（前序 / 绿的那次） | ok | ok | **ok** `fails=0` |

## 2. 逐条定性

- **`device_chat_dates` — 绿（无红源）。** 断言实值 `after_divider=[…]`（真跑进断言，非 SKIP）。本体 HEAD 已有
  M-471 前置 + `devhost.env_value` 读凭据 + `summary()` 补 `fails=` 行 + 会话打开有界轮询 `open_chat()`
  （`gw/tests/device_chat_dates.py:223/287`）。**未改一字**。
- **`device_choice_card` — 绿。** `widths=[860,860,860]`：三按钮并排成立。旧红是**夹具/工具**（导入
  `hermeslink.adapter` 触发 lazy-install 换解释器后缺 `ruamel.yaml`，手写壳折成 `fails=1`）；HEAD 已修：
  `HERMES_DISABLE_LAZY_INSTALLS=1`（`gw/tests/device_choice_card.py:61`）+ `_deps_ok` 探 `ruamel.yaml`（`:43`）
  + 开场轮询（`:245-250`）。**未改一字**。
- **`device_client_at_order` — 红 = 产品契约缺陷（网关侧），被环境（残留）放大且必然化**，见 §3。

## 3. `device_client_at_order` 根因（源码 file:line + 设备侧区分证据）

### 3.1 契约冲突（双侧源码）

- **网关** `gw/hermeslink_gateway/app.py`：`op in ("hello","subscribe")` 时
  `prev_pairs = set(client.subscriptions)`（`:3855`）后 **`client.subscriptions = {… for p in raw_profiles}`**
  （`:3869-3873`）= **整集替换**；扇出按该集合过滤 `wants()`（`:117-131`：`(node,profile) in self.subscriptions`
  否则丢帧）。单帧上限 `MAX_TEXT_LEN=65536`（`:226`；`/app` socket `max_msg_size=MAX_TEXT_LEN`，`:3805`）。
  `hello` 回放全部订阅，`subscribe` 只回放 `added = client.subscriptions - prev_pairs`（`:3957-3959`）——
  **注释/变量名（`prev_pairs`/`added`）写的都是「subscribe 增量」，赋值却是替换：实现与自身契约矛盾。**
- **App**（设备上 `0.7.102 / 419`）：`hello` 只带**首块** `chunks.firstOrNull()`，其余块作多个 `subscribe`
  追发（`app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1257/1272/1281`）；`pushSubscriptions()` 同口径
  切块（`:1158/1162`）。切块器/阈值 `app/.../LinkProfile.kt:45-73`（`SUBSCRIBE_FRAME_MAX_BYTES=48*1024`）；
  订阅集顺序 `subscriptionPairs(contacts, extras).distinct()`（`LinkProfile.kt:33-36`，contacts 在前，被
  `SubscriptionPairsTest.contactsComeFirstThenExtras` 钉死）。
- **合成**：`hello`(chunk0) → subs=chunk0（**回放** chunk0，探针若在则 seed 可见）；`subscribe`(chunk1) →
  subs=**chunk1**（chunk0 丢）；…… 最终 subs=**末块**。探针是**最新**会话，按 `last_active DESC` 排进
  **首块** ⇒ burst 的 live 帧被 `(node,profile)` 扇出丢弃 ⇒ 屏幕上不可见（`order1=[]`）。
  同一机制也解释了「seed 可见但 burst 不可见」：seed 由承载探针的块在切块过程中的 `added` 回放送出。

### 3.2 设备侧区分证据（m1-avd）

- 靶解析：`devhost._default_device_host()` 读 `hermeslink-infra/ops/device_host.conf` 第一条非注释行 =
  `gavin@m1` ⇒ 本道跑在 **m1-avd**（`ops/dev.sh probe m1-avd` = `ONLINE … get-state=device` 实测）。
- m1-avd 上 App：`ops/dev.sh version` = `versionName=0.7.102`（切块修复版）；logcat 实测
  `socket open -> https://staging.example.com:50191/app` + `socket device authenticated: d_QX-JlIxhgN8p`
  ⇒ **连接与鉴权成立**（不是「靶掉线」/「App 没连上」）。
- 读循环洪水的活体读数（成片 `unread chat=<*-node-*>`、`unread counts n=1759 total=4599`）证明 **staging 残留
  把读循环占满**；`logcat -c` 在每道门禁开场清缓冲 → 本实例 249 行缓冲窗内未再抓到探针 `frame: op=` 明细，
  沿用前序第 9 实例（run `20261210-234552-7804`）的同类读数：App `linked (hello.ack)`、0 条 `1009`/`closed`、
  探针会话 `rows=0`、整段 `frame: op=`=0（live 帧根本没到 handler）。

### 3.3 修点归属（为什么本 lane 修不了）

- 租约当堂实测（`GET :7799/lease/check?paths=…&cwd=<工位>`）：`gw/tests` = covered、`app` = covered、
  `gw/hermeslink_gateway/app.py` = **covered=false**。schema 也钉死：`AGENTS.md` §边界「可改路径：`gw/tests/`、`app/`」。
- 正确解都在网关：① `subscribe` 改**并入**（`hello` 重置、`subscribe` 用 `|=`，与 `:3946-3959` 注释对齐），
  或 ② 放大 `/app` `max_msg_size` 容纳整集。
- **App 侧无正确解**：单帧整集必 `1009`（正被切块修的就是它）；切块（现状）则只有末块存活；把切块顺序改成
  「探针进末块」只能救**当前打开**的会话、且会让其余会话全部失去订阅（仍是局部补丁且引入新缺陷）；把 extras
  去重去掉会在帧里塞重复对 —— 违反 `SubscriptionPairsTest` 既有不变量。按「定位出根因、修点越界」交回。

## 4. 抖动记账 / 同类面

- **同码两态**：`20261210-173004-1698` 绿、此后各 run 红 —— 随「订阅集是否 >48 KiB（是否切块）」而变；
  残留越多越必然切块 ⇒ 抖动根因即本契约缺陷，不是独立抖动。
- **同类面（一次清干净的范畴）**：凡触发 App 切块（订阅集 >48 KiB）的连接，**除末块外的所有 `(node,profile)`
  的 live 投递全部静默丢失** —— 影响所有会话，不止本道门禁。这是同一条网关契约缺陷的扇出面，须与
  `device_client_at_order` 同批在网关侧修。
- **残留放大**：staging 测试会话（`order-*/bmenu-*/cc-*/ct-*/lo-*/kb-*/notif-*-node-*` 等）累积到活体 `n=1759`；
  清残留属 ops lane（`hermeslink-infra/tools/prune_test_nodes.py`）。**本 lane 未对 staging 库做任何写。**
- **设备单消费者**：本实例首次提交被 `device_run_duplicate` 去重到并发 run；run 墙钟 5m11s − 门体 171.7s
  的差即**设备锁排队** —— 与门禁本体无关，判据无慢化。
- **未闭环问题单** `#1017 [P1] ×30 check 红：device_client_at_order`（since 2026-12-10T17:42:49）即本缺陷。

## 5. 改了哪些文件

- 仅本报告 `gw/tests/M-812-android-4-eleventh-20261211.md`（在租约 `gw/tests` 内）。
- **未改**任何 `check(...)` 断言 / 阈值 / 观察窗 / 样例（`grep -cE '^\s*check\('`：chat_dates=9、
  choice_card=5、client_at_order=6，与 HEAD 同）；**未改** `app/`、`gw/hermeslink_gateway/`、`ops/`、
  `macos/`、`ios/`。
- 三道本体 blob（`git hash-object`，与既有实例一致）：`device_chat_dates.py=02f01516`、
  `device_choice_card.py=c2614443`、`device_client_at_order.py=c9283c39`。
- 未 `git push`、未重启服务、未发版、未往真实会话发消息；设备侧只做只读
  `logcat -d` / `dumpsys package` / `dev.sh probe` / `dev.sh version`；未打印任何密钥值或网关 env 值。

## 6. 未验证 / 边界（状态，非故障）

- **未在 `client_at_order` 的 burst 窗口内独立抓 logcat**：设备 `logcat -c` 开场清缓冲且日志洪水秒级回卷，
  本实例缓冲窗内只剩后续 run 的活体残留读数；探针 `frame: op=`=0 / `rows=0` 明细沿用前序第 9 实例读数。
- **未独立复验** `GET /api/v1/diagnostics` 的逐对订阅读数：本 lane 沙箱读不到
  `~/.hermes/hermeslink-gw-staging.env`（且属密钥类禁读）——以源码 + 设备侧 logcat 为独立证据。
- **未清 staging 残留**（属 ops lane；且跑门禁期间禁动库）。
- 未跑全量设备扫（红线：仅发版前跑一次）。

---

BLOCKED（产品，修点越界）：`device_client_at_order` 的红 = **网关对 `hello`/`subscribe` 整集替换**
（`gw/hermeslink_gateway/app.py:3854-3877`；扇出 `:117-131`；自身注释 `:3946-3959` 写的却是增量语义）
与 **App 订阅切块**（`app/.../Link.kt:1257/1272/1281`；`LinkProfile.kt:45-73`）的契约冲突，被 staging 残留
（活体 `n=1759`）放大且必然化。本实例当堂读数：`20261211-004043-1b07`（actor=android / root=本工位；
chat_dates ok 49.8s / choice_card ok 35.8s / client_at_order FAIL `last visible=None` 86.1s），并佐证
`20261211-003747-253e`(81.5s) / `20261211-002908-2fb4`(78.9s) / `20261211-002521-1600`(82.8s) 同形红。
区分证据：m1-avd 上 App `socket open` + `device authenticated`（连得上、0 条 `1009`/`closed`），
即红不是「靶掉线」或「App 没连上」。`gw/hermeslink_gateway/` **不在**租约（`[gw/tests, app]`）⇒ 本 lane 无法修绿。
建议：开**网关 story**（`subscribe` 改 `|=` 并入，或放大 `/app` `max_msg_size`），其租约显式包含
`gw/hermeslink_gateway/`；并请 ops lane 清 staging 测试残留（`prune_test_nodes.py`）。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
