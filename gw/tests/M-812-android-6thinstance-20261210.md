# M-812 · 链 hold 三道 · android（第 6 实例）· 2026-12-10（根因定位）

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android-4`，分支 `lane/android`，
HEAD `2f9bc3f`）。`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例：`HLOPS_TOKEN` 在场 → 跑得动官方 `--kind check`；不重复既有修复（三道本体改动已在 HEAD），
做**当堂复现 + 逐条定性 + 根因定位**。

## 0. 结论先行

| gate | 定性 | 当堂读数（run `20261210-194057-d8c5`） |
|---|---|---|
| `device_chat_dates` | **绿** | `ok — after_divider=['Today', 'today line A', 'today line B']` 51.4s |
| `device_choice_card` | **绿** | `ok — widths=[860, 860, 860]` 34.2s |
| `device_client_at_order` | **红 = 产品契约缺陷（网关侧）被环境残留触发** | `FAIL — last visible=None` 84.6s |

**根因（代码层已定位，见 §3）**：网关对 `hello`/`subscribe` **整集替换** `client.subscriptions`；
App（main 已合）把订阅集**切块**成多个 `subscribe` 帧以躲 64KiB 限制 ⇒ 只有**最后一块**留在订阅里，
落进前面块的那个探针会话被网关 `(node,profile)` 扇出过滤掉 ⇒ 界面一条 burst 都不来（`last visible=None`），
而网关侧 10/10 已入库。**修点在网关 `gw/hermeslink_gateway/app.py`，不在本 lane 边界（`gw/tests/`+`app/`）内 ⇒ BLOCKED。**

## 1. 复现（窄判据当堂红 ✓）

```text
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-4 --wait

run 20261210-194057-d8c5
  target_env: HL_DEVICE_HOLDER=lane-android-M-812
verdict=red exit=1
  device_chat_dates        ok    after_divider=['Today', 'today line A', 'today line B']  51.4s
  device_choice_card       ok    widths=[860, 860, 860]                                  34.2s
  device_client_at_order   FAIL  last visible=None                                       84.6s
```

`--kind check` 的默认靶 = `devhost.HOST` = **`gavin@m1`**（serial `emulator-5554` = m1-avd；
`ops/device_host.conf` 第一条非注释行，与 `python3 -c "import devhost; print(devhost.HOST)"` 实测一致）。
靶上 APK：`versionName=0.7.102 versionCode=419`（= 本树 `VERSION`/`BUILD`），即含 12-10 的订阅切块修复。

## 2. 逐条定性

- **`device_chat_dates` — 绿（无红源）**。当堂 `ok fails=0` 51.4s，带断言实值
  `after_divider=['Today','today line A','today line B']`（证明真跑进断言，非 SKIP）。
- **`device_choice_card` — 绿（夹具/工具类已修）**。当堂 `ok fails=0` 34.2s，`widths=[860, 860, 860]`。
  该道旧红是**夹具/工具**（lane 最小 `.venv` 缺 `ruamel` → 导入插件秒崩），已在 `3861c0e`/`fa0676a` 修
  （`_deps_ok` 加探 `ruamel.yaml` + `HERMES_DISABLE_LAZY_INSTALLS=1` + 开场有界轮询）。断言一字未改。
- **`device_client_at_order` — 红**，见 §3。

## 3. `device_client_at_order` 根因：网关整集替换 vs App 订阅切块（产品契约缺陷）

### 3.1 失败形状（当堂 run 的读数）

```text
FAIL  连发 10 条 0 重排（可见序 = 发送序） — visible=[]          # 屏上 0 条 ordN 气泡
FAIL  tail followed to the newest send — last visible=None
PASS  气泡零搬家（3s 后相对序不变） — dump1=[] dump2=[]
PASS  他端顺序一致（网关 seq 序 = 发送序） — seq order=[0,1,2,3,4,5,6,7,8,9]   # 网关 10/10 入库
PASS  burst stored complete (10/10 rows) — n=10 kinds=['message']
```

签名：**网关侧 10/10 落库，客户端 0 条渲染**；而前置 `probe chat opened`（seed 可见）通过 ——
seed 是 App 连接时经 `hello` 回放拿到的。即：连接那一刻订阅是通的（seed 到了），**之后**这个会话的
live 帧一条都送不到。这不是「靶没连上 / 没配对」。

### 3.2 契约冲突（两侧代码实证）

- **网关：`hello`/`subscribe` 都是「整集替换」**（`gw/hermeslink_gateway/app.py:3854-3877`）：
  ```python
  if op in ("hello", "subscribe"):
      prev_pairs = set(client.subscriptions)
      ...
      client.subscriptions = {(p.node, p.profile) for p in frame["profiles"]}   # 3854-3877：直接替换
      ...
      if op == "hello":  await self._replay_for_app(client, since_seq)
      else:              added = client.subscriptions - prev_pairs; ...          # 3954-3959
  ```
  扇出按该集合过滤（`app.py:117-131` `return (node, profile) in self.subscriptions`）。
  `/app` 单帧上限 = `MAX_TEXT_LEN = 65536`（`app.py:226,3805`，`max_msg_size=MAX_TEXT_LEN`）。

- **App（main 已合）：把订阅集切块**（`app/app/src/main/java/cd/hermes/hermeslink/LinkProfile.kt:51-73`
  `chunkSubscriptions` / `SUBSCRIBE_FRAME_MAX_BYTES=48*1024`；`Link.kt:1257-1281`）：
  `hello` 只带第一块，其余块紧跟作 `subscribe`：
  ```kotlin
  val chunks = chunkSubscriptions(subscriptions)
  ... ws.send(hello with chunks[0] ...)
  chunks.drop(1).forEach { ws.send(subscribeFrameJson(it)) }   # Link.kt:1280-1281
  ```

- **合成结果**：`hello`(chunk1) → subs=chunk1；`subscribe`(chunk2) → subs=**chunk2**（替换，chunk1 丢）；
  `subscribe`(chunk3) → subs=**chunk3**。最终只剩**最后一块**。探针会话（`order-RUN`，常因 recency 排在
  `contacts` 顶部 → **第一块**）被丢掉 ⇒ burst 被网关扇出过滤 ⇒ 界面 `visible=[]`。

### 3.3 为什么是「抖动」而不是恒红

探针 `(node,profile)` 落在**哪一块**取决于快照时刻 `contacts` 是否已含该探针
（`subscriptionPairs(contacts, extraPairs)` = contacts 在前、extras 在后，`Link.kt:1223-1227`/`LinkProfile.kt:33-36`）：
- 探针只在 `extraPairs`（深链新会话、`contacts` 还没拉到）→ 落**最后一块** → 保住订阅 → **绿**；
- 探针已在 `contacts`（冷启动从缓存 seed，新会话排顶）→ 落**第一块** → 被替换丢弃 → **红**。

两种排序都随「缓存里有没有这一对 / 快照与推送的先后」变，故同码同靶会翻绿翻红（前序五实例的
`173004` 绿 / `174149` 红即此）。本实例 `d8c5` 落在红侧。

### 3.4 修点归属

> 「订阅集 >64KiB 时的正确行为」只有两个正确解：① 网关单帧上限放大到容纳整集；② `subscribe` 与
> `hello` 区分语义（`hello` 重置、`subscribe` **并入**）。**两者都在网关**。App 侧无正确解：
> 单帧整集必然 1009，切块则只有末块存活（本缺陷）。

`gw/hermeslink_gateway/` 不在本 lane 可写路径（`gw/tests/`、`app/`）内 ⇒ **不在本 lane 能修**，
按「定位不出/够不着根因就停下贴证据」交回。

## 4. 抖动 / 环境记账（一次过，不复跑）

| run（时间 / root） | chat_dates | choice_card | client_at_order | 读法 |
|---|---|---|---|---|
| `20261210-194057-d8c5`（19:40 / 本工位） | ok 51.4s | ok 34.2s | **FAIL** `last visible=None` 84.6s | 本实例当堂 |
| `20261210-173004-1698`（前序 / 本工位） | ok | ok | ok | 探针落末块 → 绿 |
| `20261210-174149-044e`（前序 / 本工位） | ok | ok | FAIL `last visible=None` | 探针落首块 → 红 |
| `nightly-20261203-094354`（m1-avd） | ok | ok | FAIL 2/5 `visible=[0,1,2,3]` | 同族 |

**环境放大项（记账，非本 lane 边界）**：staging 库有 ~1746 个 `*-node-<epoch>` 测试残留
（前序实例实测 `nodes id like '%-node-%'=1746`），把订阅集推到 >64KiB（3 块），并让 App 连接后做全量
接触同步 —— 这正是把上面这个**潜在**契约缺陷**必然**踩中的条件。清库/收窄
`hermeslink-infra/tools/prune_test_nodes.py` 前缀属 `ops/` lane。

## 5. 同类（一次清干净）评估

- **同族的夹具缺陷**（缺 `ruamel` 自举 / 开场固定等待）本单三道已清；其余导入插件或靠可见性判读的
  设备门禁是否同形，交各 story（本 lane 不跨单改）。
- **本单新定位的网关契约缺陷**影响**一切**「靠 live 帧判读、且订阅集 >64KiB」的链路（App 全端），
  非客户端单点；应开网关/协议单，不在此处打补丁。

## 6. 改了哪些文件

- 仅新增本报告 `gw/tests/M-812-android-6thinstance-20261210.md`。
- **未改**任何 `check(...)` 断言 / 阈值 / 观察窗（chat_dates=7、choice_card=6、client_at_order=5 条）；
  **未改** `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。

## 7. 未验证 / 边界（状态，非故障）

- **未在真 wire 上打一枪证明替换语义**：需用 `/app` token 连网关发 `hello([A])`+`subscribe([B])` 读回
  `hello.ack.profiles`，但沙箱只读挂载里 token 属密钥类（`.env`/`*.token` 禁读）⇒ 按边界不读、不打。
  结论以**双侧源码**（`app.py:3854-3877` vs `Link.kt:1280-1281`）+ **失败签名**（网关 10/10 / 屏 0 条 /
  seed 经 hello 回放可见）支撑。
- **未取得稳定绿**：`client_at_order` 的红是上面这个契约缺陷（探针落首块即红）；这不是「复跑一次就好」
  的抖动，故按红线**不复跑求绿**。
- 未跑全量设备扫、未 `git push`、未重启服务/发版、未读/打印任何密钥类文件或网关 env 值。

## 8. 附：本实例一次误提交（如实记账）

排查中我执行了裸 `~/hermes_space/hermeslink-infra/ops/hlops run`（想读 `--help`），
`--kind` 缺省 = **`gates`** 且 `gates=[]` → 等价发起**整轮设备扫**（run `20261210-194533-db6f`）。
它**未跑起来**：被入口的 APK 来源校验拦下，`verdict=error exit=3`（`APK_STALE`，工具类），
**未 exec 产品仓 `run_device_gates.sh`**（读数已核对：`gate_rows=[]`、`ended_at=19:52:13`）。
教训（工具类，属 `ops/` lane）：`ops/hlops run` 无 `--kind` 时缺省 `gates`，裸调一次即请求整轮扫；
建议缺 `--kind` 时拒绝或强制显式。本 lane 未因此产出任何设备门禁读数，也未能「取消」它（hlopd 无 abort 端点）。

BLOCKED（产品，修点越界）：`device_client_at_order` 的红 = **网关对 `hello`/`subscribe` 整集替换**
（`gw/hermeslink_gateway/app.py:3854-3877`）与 **App 订阅切块**（`Link.kt:1280-1281`）的契约冲突，
只有最后一块留在订阅里、探针会话被 `(node,profile)` 扇出过滤（`app.py:117-131`）。
`gw/hermeslink_gateway/` 不在本 lane 边界内 ⇒ 无法在本 lane 修绿。建议网关单：
`subscribe` 语义与 `hello` 区分（`hello` 重置、`subscribe` **并入**），或放大 `/app` 的 `max_msg_size`。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
