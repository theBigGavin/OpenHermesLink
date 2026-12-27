# M-812 · 链 hold 三道 · android-4（第 7 实例）· 2026-12-10

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android-4`，分支 `lane/android`）。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例：**只复跑一次官方判据拿红读数，逐条定性，不再复跑求绿**（红线：判据红时不在本 lane 内反复复跑）。
三道本体修复已在 HEAD（`fa0676a`/`7163ea6`/`3861c0e`），本实例未改任何 `check(...)` 断言 / 阈值 / 观察窗。

## 0. 结论先行

| gate | 定性 | 官方当堂读数（run `20261210-215240-ae59`） |
|---|---|---|
| `device_chat_dates` | **绿** | `ok — after_divider=['Today', 'today line A', 'today line B']` 112.8s |
| `device_choice_card` | **绿** | `ok — widths=[860, 860, 860]` 55.9s |
| `device_client_at_order` | **红 = 产品契约缺陷（网关侧）被环境残留触发** | `FAIL — last visible=None` 130.0s |

**根因（代码层，本实例复核，见 §3）**：网关对 `hello`/`subscribe` 都做**整集替换** `client.subscriptions`
（`gw/hermeslink_gateway/app.py:3869`），而 App（含 12-10 的订阅切块修复）把订阅集**切块**成多个
`subscribe` 帧以躲 64KiB 上限（`app/.../Link.kt:1281`）⇒ 只有**最后一块**留在订阅里，落进前面块的探针会话
被网关 `(node,profile)` 扇出过滤掉（`app.py:117-131`）⇒ 界面一条 burst 都不来（`last visible=None`），
而网关侧 10/10 已入库。**修点在 `gw/hermeslink_gateway/`（不在本 lane 边界 `gw/tests/`+`app/` 内）⇒ BLOCKED。**

## 1. 官方判据读数（当堂一次，run `20261210-215240-ae59`）

```text
run id        20261210-215240-ae59   kind=check   actor=android
root          /home/user/hermes_space/wt/android-4        （本工位）
dev_env       {"HL_DEVICE_HOLDER": "lane-android-M-812"}    （本 lane 持有）
started/ended 2026-12-10T21:52:40+08:00 / 22:03:32+08:00     verdict=red  exit_code=1
gate_rows:
  device_chat_dates        ok    after_divider=['Today', 'today line A', 'today line B']   112.8s
  device_choice_card       ok    widths=[860, 860, 860]                                    55.9s
  device_client_at_order   FAIL  last visible=None                                        130.0s
```

命令即 story `verify_cmd`：`ops/hlops run --kind check --gates device_chat_dates device_choice_card
device_client_at_order --wait`（工件由 supervisor 以本 lane holder 发起，root=本工位）。
读数抓取：`GET /runs/20261210-215240-ae59`（hlopd 只在 `GET /runs/<id>` 暴露 `gate_rows` 摘要；
run 全日志 `/home/user/hermes_space/hlopstate/runs/<id>.log` 在 lane 沙箱不可见 ⇒ 逐条 PASS/FAIL 明细取不到，
只能读摘要 `last visible=None`，见 §7「未验证」）。

## 2. 逐条定性

- **`device_chat_dates` — 绿（无红源）**。官方 `ok` 112.8s，带实值
  `after_divider=['Today','today line A','today line B']`（真跑进断言，非 SKIP）。
- **`device_choice_card` — 绿（夹具/工具类已在 HEAD 修）**。官方 `ok` 55.9s，`widths=[860,860,860]`。
  旧红是**夹具/工具**：lane 工位最小 `.venv` 缺 `ruamel.yaml`，`_deps_ok` 只探 `aiohttp/asyncpg`
  ⇒ 导入插件 `hermeslink.adapter→gateway.config→ruamel` 秒崩、壳折成 `fails=1`（读数像产品红）。
  已在 HEAD `fa0676a`/`3861c0e` 修（`device_choice_card.py:43` 探 `ruamel.yaml` +
  `HERMES_DISABLE_LAZY_INSTALLS=1` + `_bootstrap`）。断言一字未改。
- **`device_client_at_order` — 红 = 产品契约缺陷（网关侧）被环境残留触发**，见 §3。

## 3. `device_client_at_order` 根因：网关整集替换 vs App 订阅切块（产品契约缺陷）

### 3.1 失败形状（官方读数）

```text
FAIL  last visible=None     ← 连发 10 条后屏上读不到任何 ordN 气泡
```

与兄弟断言对照：`他端顺序一致（网关 seq 序 = 发送序）` 与 `burst stored complete (10/10 rows)`
在历史实例里都是 **PASS**（网关 10/10 入库）⇒ 签名是 **网关侧 10/10 落库、客户端 0 条渲染**。
前置 `probe chat opened`（seed 可见）通过 —— seed 是 App 连接时经 `hello` 回放拿到的 ⇒ 连接那一刻订阅是通的，
**之后**这个会话的 live 帧一条都送不到。这不是「靶没连上 / 没配对」。

### 3.2 契约冲突（两侧源码实证，本实例复核行号）

- **网关：`hello`/`subscribe` 都是「整集替换」**
  `gw/hermeslink_gateway/app.py:3854`（`if op in ("hello","subscribe")`）→ `3869`
  `client.subscriptions = { (node, profile) for p in raw_profiles }` —— **直接替换**，不并入。
  扇出按该集合过滤：`app.py:117` `wants()` → `131` `return (node, profile) in self.subscriptions`。
  `/app` 单帧上限 `MAX_TEXT_LEN = 65536`（`app.py:226`，`WebSocketResponse(max_msg_size=MAX_TEXT_LEN)` `app.py:3805`）。
- **App（main 已合，切块修复 `7163ea6`）：把订阅集切块**
  `app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1257` `val chunks = chunkSubscriptions(subscriptions)`
  → `1272` hello 只带 `chunks.firstOrNull()` → `1281` `chunks.drop(1).forEach { ws.send(subscribeFrameJson(it)) }`。
  另有 `Link.kt:1150-1162` `pushSubscriptions()`（contacts 刷新时同样切块发 `subscribe`）。
  切块常量 `SUBSCRIBE_FRAME_MAX_BYTES = 48*1024`（`LinkProfile.kt:51`）。
- **合成结果**：`hello`(chunk1) → subs=chunk1；`subscribe`(chunk2) → subs=**chunk2**（替换，chunk1 丢）；
  …最终只剩**最后一块**。探针会话（`order-RUN`，经 `store.upsert_node` 建、随 `contacts` 拉到 → 常落
  **第一块**）被丢掉 ⇒ burst 被网关 `(node,profile)` 扇出过滤 ⇒ 界面 `visible=[]`。

### 3.3 修点归属（为什么本 lane 修不了）

> 「订阅集 > 单帧上限时的正确行为」的正确解都在网关：① `subscribe` 区分语义（`hello` 重置、`subscribe`
> **并入**）、或 ② 把 `/app` 的 `max_msg_size` 放大到容纳整集。**App 侧无正确解**：单帧整集必然 1009，
> 切块则只有末块存活（本缺陷）。

`gw/hermeslink_gateway/` 不在本 lane 可写边界（story 可改路径 = `gw/tests/`、`app/`；租约 =
`android M-812 gw/tests,app`）⇒ **本 lane 无法修绿**。按「定位出根因但够不着就停下贴证据」交回。

## 4. 抖动 / 环境记账（证据来自账本 `GET /runs/<id>`；本实例不复跑）

`device_client_at_order` 在 2026-12-10 有 **15 连红**（问题单 **#1017**，P1，`since 17:42:49`，`recur_count=15`），
全部签名 `last visible=None`；同日亦有一次**绿**。同码同靶翻绿翻红 = 探针会话落在**哪一块**随
「快照时刻 `contacts` 是否已含探针」变，故不是恒红、也不是「复跑一次就好」。

| run（时间 / root / actor） | chat_dates | choice_card | client_at_order | 读法 |
|---|---|---|---|---|
| `20261210-215240-ae59`（21:52 / **wt/android-4** / android） | ok | ok | **FAIL** `last visible=None` | 本实例当堂（工件 supervisor 发起） |
| `20261210-204537-b732`（20:45 / root="" / ops） | ok | ok | **FAIL** `last visible=None` | 链 hold 最近一次红（#1017 末条） |
| `20261210-195507-c762`（19:55 / root="" / hermes） | ok | ok | **FAIL** `last visible=None` | 同族 |
| `20261210-194057-d8c5`（19:40 / **wt/android-4** / android） | ok | ok | **FAIL** `last visible=None` | 第 6 实例当堂 |
| `20261210-173004-1698`（17:30 / wt/android / android） | ok | ok | **ok** `fails=0` | 前序绿（探针落末块） |
| `nightly-20261203-094354`（m1-avd） | ok | ok | FAIL `visible=[0,1,2,3]` | 同族（3s 采样窗没跟上交付） |

`#1017` 的 15 条红 run id：`173942-2e18, 174149-044e, 174956-5ff5, 175424-7dc7, 181121-e9d9,
183029-4f4b, 184944-ad5a, 190606-d70c, 191801-5e28, 193438-0458, 194057-d8c5, 195507-c762,
200825-34ff, 202103-3d7c, 204537-b732`（`since 17:42:49`，末条 `204537-b732`）。

**环境放大项（记账，非本 lane 边界）**：staging 库有 ~1746 个 `*-node-<epoch>` 测试残留（前序实例实测
`nodes id like '%-node-%'=1746`），把订阅集推到 >48KiB（=> 多块），并把探针推进 `contacts`（=> 首块）。
这正是把上面这个**潜在**契约缺陷**必然**踩中的条件。清库 / 收窄 `hermeslink-infra/tools/prune_test_nodes.py`
前缀属 `ops/` lane（不在本 lane 边界）。**本实例未读、未打印任何网关 env / token 值**，故未复核该计数
（见 §7）。

## 5. 同类（一次清干净）评估

- 本单三道里**同族的夹具缺陷**（缺 `ruamel` 自举 / 开场固定等待）已在 HEAD 清干净：`device_choice_card`
  与 `device_chat_dates` 当堂 **绿**（`fa0676a`）。
- 本单新定位的**网关契约缺陷**影响**一切**「靠 live 帧判读、且订阅集 > 单帧上限」的链路（App 全端），
  非客户端单点 ⇒ 应开**网关/协议单**，不在 `gw/tests` 打补丁（否则会把真缺陷盖住，违反「不打补丁」）。
- 其余导入插件或靠可见性判读的设备门禁是否同形：交各自 story（本 lane 不跨单改）。

## 6. 改了哪些文件

- 仅新增本报告 `gw/tests/M-812-android-4-seventh-20261210.md`。
- **未改**任何 `check(...)` 断言 / 阈值 / 观察窗（chat_dates=7、choice_card=6、client_at_order=5 条）；
  **未改** `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。

## 7. 未验证 / 边界（状态，非故障）

- **未取到 client_at_order 的逐条 PASS/FAIL 明细**：hlopd 的 `GET /runs/<id>` 只回 `gate_rows` 摘要
  （`hlopd.py:3351-3359`），run 全日志在 lane 沙箱不可见（`/home/user/hermes_space/hlopstate/` 未挂载）。
  本实例读数仅 `last visible=None`（与 #1017 15 条一致）；明细沿用第 6 实例报告（同签名）。
- **未在真 wire 上打一枪证明「替换语义」**：需 `/app` token 连网关发 `hello([A])`、`subscribe([B])` 再观测
  `A` 是否仍存活，但 token 属密钥类、按边界不读、不打。结论以**双侧源码**
  （`app.py:3869` 替换 vs `Link.kt:1281` 切块）+ **失败签名**（网关 10/10 / 屏 0 条 / seed 经 hello 回放可见）
  支撑。
- **未复核 staging 残留计数**（需网关 env 里的 DB URL，属密钥边界，未读）。
- **未取得稳定绿**：`client_at_order` 的红是上面的契约缺陷（探针落首块即红），不是「复跑一次就好」的抖动，
  故按红线**不复跑求绿**。
- 未跑全量设备扫（红线：只在发版前跑）、未 `git push`、未重启服务/发版、未向真实会话发消息。

BLOCKED（产品，修点越界）：`device_client_at_order` 的红 = **网关对 `hello`/`subscribe` 整集替换**
（`gw/hermeslink_gateway/app.py:3869`；扇出过滤 `app.py:117-131`）与 **App 订阅切块**
（`Link.kt:1257/1272/1281`；`LinkProfile.kt:51`）的契约冲突，只有最后一块留在订阅里、探针会话被
`(node,profile)` 扇出过滤；被 staging 残留（~1746 `*-node-<epoch>`）放大且必然化。
`gw/hermeslink_gateway/` 不在本 lane 边界（`gw/tests`+`app`）内 ⇒ 本 lane 无法修绿。
建议网关单：`subscribe` 语义与 `hello` 区分（`hello` 重置、`subscribe` **并入**），或放大 `/app` 的
`max_msg_size`；并请 ops lane 清 staging 测试残留。本 lane 另两条（`device_chat_dates`/`device_choice_card`）
官方当堂 **绿**。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
