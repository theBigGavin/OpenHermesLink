# M-812 · 链 hold 三道（device_chat_dates / device_choice_card / device_client_at_order）· android-4 · 2026-12-11

角色：HermesLink **android lane**（story M-812，迭代 `IT-2026-11-15-FIX-3`，工位
`/home/user/hermes_space/wt/android-4`，分支 `lane/android`，`HL_DEVICE_HOLDER=lane-android-M-812`）。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例：**当堂一次验收命令取读数 + m1 靶设备侧活体读数**。**判据断言 / 阈值 / 观察窗一字未改**。

## 0. 结论先行

| gate | 定性 | 读数（本实例 00:29 官方 run `20261211-002908-2fb4`） |
|---|---|---|
| `device_chat_dates` | **绿（无红源；夹具类已在 HEAD）** | `ok` — `after_divider=['Today','today line A','today line B']` 45.4s |
| `device_choice_card` | **绿（夹具类已在 HEAD）** | `ok` — `widths=[860,860,860]` 34.2s |
| `device_client_at_order` | **红 = 产品契约缺陷（网关侧）＋环境放大（staging 残留 ~1759）** | `FAIL` — `last visible=None` 78.9s |

一句话：**chat_dates / choice_card 已绿**；**client_at_order 的红在网关**——`gw/hermeslink_gateway/app.py`
对 `hello`/`subscribe` **整集替换** `client.subscriptions`（`:3869-3873`），而 App 因单帧
`MAX_TEXT_LEN=65536` 上限把订阅集**切块**成多个 `subscribe` 帧（`Link.kt:1272/1281`）⇒ 只有**末块**
存活。staging 残留把订阅集推到 >48KiB ⇒ 必然切块 ⇒ 探针（新会话，按活跃倒序落**首块**）被丢。
修点 `gw/hermeslink_gateway/`，**不在**本 lane 租约 `[gw/tests, app]` ⇒ **BLOCKED**（§5）。

## 1. 验收命令与读数

story 验收命令（原文）：`ops/hlops run --kind check --gates device_chat_dates device_choice_card device_client_at_order --wait`

本 lane 沙箱**未注入 `HLOPS_TOKEN`**（`env | grep HLOPS` 为空；`~/.hermes/hlops.token` 与
`~/.hermes/hlops-tokens/` 均不存在）⇒ 写操作 401。**这是「状态」不是「故障」**（同 M-811 第六实例）：

```
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android HLOPS_ACTOR=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-4 --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

台账权威读数 = coordinator/lane 启动器在**本 lane 启动后 61s**（lane 起 00:28:07 → run 起 00:29:08）
提交的同命令 run（`actor=hermes`），经只读口 `GET 127.0.0.1:7799/runs/<id>` 核对：

```
run 20261211-002908-2fb4  kind=check  actor=hermes  root=""  verdict=red exit=1
  started 2026-12-11T00:29:08+08:00 → ended 00:34:45+08:00
  device_chat_dates        ok     after_divider=['Today', 'today line A', 'today line B']  45.4s
  device_choice_card       ok     widths=[860, 860, 860]                                    34.2s
  device_client_at_order   FAIL   last visible=None                                          78.9s
```

同窗口重复读数（佐证红非偶发）：

| run | actor / root | chat_dates | choice_card | client_at_order |
|---|---|---|---|---|
| `20261211-002908-2fb4`（00:29） | hermes / 主仓 | ok 45.4s | ok 34.2s | **FAIL** `last visible=None` 78.9s |
| `20261211-002521-1600`（00:25） | ops / 主仓 | ok 46.1s | ok 35.5s | **FAIL** `last visible=None` 82.8s |
| `20261210-232916-8bf7`（前序本 lane / 工位态） | android / 工位 | ok 45.7s | ok 35.1s | **FAIL** 77.3s |
| `20261210-215240-ae59`（第 8 实例） | android / 工位 | ok 112.8s | ok 55.9s | **FAIL** 130.0s |
| `20261210-173004-1698` | android / wt/android | ok | ok | **ok** `fails=0` |

## 2. 逐条定性

- **`device_chat_dates` — 绿（无红源）。** 断言实值 `after_divider=[…]`（真跑进断言，非 SKIP）。
  本体 HEAD 已有：导入期前置 `devhost.device_present()`（`:251`）+ `devhost.env_value` 读凭据
  （`:111-117`）+ 握手前置 `app_linked()`（`:132`）+ 会话打开走有界轮询 `open_chat()`（`:223`）。
- **`device_choice_card` — 绿。** `widths=[860,860,860]`：三按钮并排成立。旧红是**夹具/工具**：
  导入 `hermeslink.adapter` 触发 hermes-agent lazy-install 换解释器后缺 `ruamel.yaml`，
  手写壳折成 `fails=1`。HEAD 已修：导入前 `HERMES_DISABLE_LAZY_INSTALLS=1`
  （`gw/tests/device_choice_card.py:61`）+ `_deps_ok` 探 `aiohttp,asyncpg,ruamel.yaml`（`:43`）。
- **`device_client_at_order` — 红 = 产品契约缺陷（网关侧），被环境（残留）放大且必然化**，见 §3。

## 3. `device_client_at_order` 根因（源码 file:line + 设备侧活体读数）

### 3.1 契约冲突（双侧源码）

- 网关 `gw/hermeslink_gateway/app.py`：`op in ("hello","subscribe")` 时
  `prev_pairs = set(client.subscriptions)`（`:3855`）后 **`client.subscriptions = {… for p in raw_profiles}`**
  （`:3869-3873`）= **整集替换**；扇出按该集合过滤 `wants()`（`:117-131`）。单帧上限
  `MAX_TEXT_LEN=65536`。`hello` 回放全部订阅；`subscribe` 只回放 `added = client.subscriptions - prev_pairs`
  （`:3957-3959`）——**注释写的语义是「subscribe 增量」**（`:3946-3953`），但赋值是替换：**实现与
  自己的注释/变量名（`prev_pairs`/`added`）矛盾，这就是缺陷本身**。
- App（设备上 `0.7.102 / 419`，§3.2）：`hello` 只带**首块** `chunks.firstOrNull()`，其余块作多个
  `subscribe` 追发（`app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1257/1272/1281`）；
  `pushSubscriptions()` 同口径切块（`:1158/1162`）。切块器/阈值 `LinkProfile.kt:45-73`
  （`SUBSCRIBE_FRAME_MAX_BYTES=48*1024`）。
- **合成**：`hello`(chunk0) → subs=chunk0（回放 chunk0，探针若在则 seed 可见）；`subscribe`(chunk1) →
  subs=**chunk1**（chunk0 丢）；…… 最终 subs=**末块**。探针是**最新**会话，按 `last_active DESC` 排进
  **首块** ⇒ live 帧被 `(node,profile)` 扇出丢弃 ⇒ burst 不可见。

### 3.2 m1 靶设备侧活体读数（本实例当堂，`ssh m1` → `adb -s emulator-5554`）

```
$ ssh m1 'adb -s emulator-5554 shell dumpsys package cd.hermes.hermeslink | grep version'
    versionCode=419  targetSdk=37   versionName=0.7.102          # 设备包 = HEAD 的切块修复版
$ ssh m1 'adb -s emulator-5554 shell logcat -d -v time -s HermesLink:V'
    … socket open -> https://staging.example.com:50191/app
    … socket device authenticated: d_QX-JlIxhgN8p
    … linked (hello.ack)                    # 连得上
    … unread counts n=1759 total=4599       # staging 残留活体读数（00:38:51）
    grep -c 'linked (hello.ack)' = 1 ; grep -c 1009 = 0 ; grep -c closed = 0
```

⇒ 靶上 App **已配对、已握手、0 条 `1009`/`closed`**，且**残留会话 `n=1759`** 是**活体事实**（不是
推断）。红**不是**「靶掉线」或「App 没连上」，而是「订阅集过大 → 切块 → 探针落首块被替换丢弃」。

### 3.3 修点归属（为什么本 lane 修不了）

`gw/hermeslink_gateway/` **不在**本 lane 租约 `gw/tests,app`。当堂只读实读：

```
GET :7799/lease/check?paths=gw/tests&cwd=<工位>          → covered=true  lane=android lease=752682819dd9 exp=2026-12-11T02:28:07
GET :7799/lease/check?paths=app&cwd=<工位>               → covered=true  （同上租约）
GET :7799/lease/check?paths=gw/hermeslink_gateway/app.py&cwd=<工位> → covered=false
```

且 `preflight_lease.py` 的 `PRODUCT_PREFIXES` 含 `gw/`，R6 会核。正确解都在网关：
① `subscribe` 改**并入**（`hello` 重置、`subscribe` 用 `|=`，与 `:3946-3959` 注释对齐），或
② 放大 `/app` `max_msg_size` 容纳整集。**App 侧无正确解**：单帧整集必 `1009`；切块（现状）则只有
末块存活；把切块顺序改成「探针进末块」只能救当前打开的会话、且会让其余会话**全部失去订阅**
（仍是局部补丁、且引入新缺陷）。故按「定位出根因、修点越界」交回。

## 4. 抖动记账

- **同码两态**：`20261210-173004-1698` 绿、此后各 run 红 —— 随「订阅集是否 >48KiB（是否切块）」
  而变。残留会话越多越必然切块 ⇒ 抖动**根因即本契约缺陷**，不是独立抖动。
- **sweep 窗口**：`device_client_at_order` 在本迭代长期在列（未闭环问题单 `#1017 ×27 check 红`，
  since 2026-12-10T17:42:49），与 `#1004 device_approval_shade ×58` 同窗口并发设备争用。
- **残留放大**：staging 残留（`np-/bmenu-/cc-/order-*-node-*` 测试会话，活体 `n=1759`）把订阅集推过
  48KiB。清残留属 ops lane（`hermeslink-infra/tools/prune_test_nodes.py`）；**本 lane 未对 staging 库做任何写**。
- **门体 vs 墙钟**：门体 78.9s，run 墙钟含**设备锁排队**（设备单消费者；`HL_DEVICE_HOLDER` 串行）。
  判据本身无慢化。

## 5. 改了哪些文件

- 仅本报告 `gw/tests/M-812-android-4-tenth-20261211.md`（在租约 `gw/tests` 内）。
- **未改**任何 `check(...)` 断言 / 阈值 / 观察窗 / 样例（`grep -cE '^\s*check\('`：chat_dates=9、
  choice_card=5、client_at_order=6，与 HEAD 同）；**未改** `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。
- 三道本体 blob 与 HEAD 一致：`device_chat_dates.py=02f01516`、`device_choice_card.py=c2614443`、
  `device_client_at_order.py=c9283c39`（HEAD `fd1b14d`）。
- 未 `git push`、未重启服务、未发版、未往真实会话发消息；设备侧只做只读
  `logcat -d` / `dumpsys package`；未打印任何密钥值或网关 env 值。

## 6. 未验证 / 边界（状态，非故障）

- **本 lane 未能自证 run**：沙箱无 `HLOPS_TOKEN`（写操作 401，同 M-811 第六实例）。权威读数取自
  lane 启动器提交的同命令 run `20261211-002908-2fb4`。
- **未在 `client_at_order` 的 burst 窗口内抓 logcat**：设备 `logcat -c` 在每道门禁开场清缓冲，
  本实例只能读到后续 run 的活体残留读数（`n=1759`）；client_at_order 的 `frame: op=`=0 /
  探针 `rows=0` 明细沿用前序第 9 实例（run `20261210-234552-7804`）读数，本实例未独立重取。
- **未清 staging 残留**（属 ops lane；且跑门禁期间禁动库）。
- 未跑全量设备扫（红线：仅发版前跑）。

---

BLOCKED（产品，修点越界）：`device_client_at_order` 的红 = **网关对 `hello`/`subscribe` 整集替换**
（`gw/hermeslink_gateway/app.py:3854-3877`；扇出 `:117-131`；自身注释 `:3946-3959` 写的却是增量语义）
与 **App 订阅切块**（`app/.../Link.kt:1257/1272/1281`；`LinkProfile.kt:45-73`）的契约冲突，被 staging
残留（活体 `n=1759`，m1 logcat 00:38:51）放大且必然化。本实例当堂读数：`20261211-002908-2fb4`
（chat_dates ok 45.4s / choice_card ok 34.2s / client_at_order FAIL `last visible=None` 78.9s），
并佐证 `20261211-002521-1600`（同形）。区分证据：m1-avd 上 App `linked (hello.ack)`、`0` 条 `1009`/`closed`，
即连得上但 burst 不到屏。`gw/hermeslink_gateway/` **不在**租约（`[gw/tests, app]`）⇒ 本 lane 无法修绿。
建议：开**网关 story**（`subscribe` 改 `|=` 并入，或放大 `/app` `max_msg_size`），其租约显式包含
`gw/hermeslink_gateway/`；并请 ops lane 清 staging 测试残留（`prune_test_nodes.py`）。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
