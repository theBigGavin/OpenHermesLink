# M-812 · 第二实例复核（并发重复派单）· 2026-12-03

角色：android lane **第二实例**（story M-812，attempt #882，`verify_gates=device_chat_dates device_choice_card device_client_at_order`）。
本工位 `wt/android-4` 在同一时段被另一个 M-812 实例驱动（同 M-803 / M-804 / M-805 / M-808 / M-809 / M-810 / M-811
记录的「并发重复实例」现象）。本实例**未改任何代码 / 判据 / 断言 / 阈值**，只做独立复核与对账。

## 0. 结论先行

- 另一实例已在本工位提交两条：
  - `fa0dcca0f38ad682c0c1d69caf1789210a21a00e`（2026-12-03 06:02:11）
    `fix(gates): device_chat_dates/choice_card/client_at_order 夹具路径改走被测树；M-812 链 hold 三红定性环境 + 抖动记账`
    （4 文件 = `gw/tests/device_{chat_dates,choice_card,client_at_order}.py` + `gw/tests/M-812-20261203.md`）。
  - `763f1e2e27b344b4bb65390dc188438e7b61befd`（06:02:27）报告补「§6 提交口径」7 行。
- 本实例独立复核（§1）：行号 / 路径解析 / `py_compile` / 绿红 gate blob 同哈希 / 区间 `app/` 零碰产品面，
  逐条与首实例报告对得上。⇒ **无需再改代码**，按重复实例处置。
- 一处按铁律如实分列（不沿用首实例措辞）：**首实例报告 §1.1 记「沙箱无写令牌 ⇒ 401」；
  本实例当堂实测是 409 `device_run_serialized`** —— 本沙箱**有** `HLOPS_TOKEN` 与 `HLOPS_ATTEMPT_ID=882`，
  设备单消费者守卫可达（401 与 409 都是**状态**，不是门禁红、也不是产品故障；§1.2）。

## 1. 独立复核（只认实测）

### 1.1 交付与行号（本工位 `git show` 实测）

```
$ git log --oneline -3
763f1e2 docs(gates): M-812 报告补提交口径留痕（R6b 账本不可读分支，未伪造 attempt）
fa0dcca fix(gates): device_chat_dates/choice_card/client_at_order 夹具路径改走被测树；M-812 链 hold 三红定性环境 + 抖动记账
9018ef0 fix(gates): device_catchup_poll Store 改走被测树；M-811 链 hold 红定性环境 + 抖动记账
```

`git show fa0dcca --stat`：`gw/tests/{M-812-20261203.md,device_chat_dates.py,device_choice_card.py,device_client_at_order.py}`
共 **4 文件 +172/-4**；未夹带别的实例文件（未 `git add -A`，其余第二实例报告仍 `??`）。

报告 §3 声称的行号，本实例 `grep -n` 逐条复核**一致**：

| gate | 报告行号 | 本实例实测 |
|---|---|---|
| `device_chat_dates.py` | `:32` GW_DIR，`:111`/`:129` 使用 | `32:GW_DIR = str(Path(__file__).resolve().parent.parent)`；`111:`、`129: sys.path.insert(0, GW_DIR)` ✓ |
| `device_client_at_order.py` | `:124` | `124: sys.path.insert(0, device_ui.gw_dir())` ✓ |
| `device_choice_card.py` | `:30` | `30: sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin"))` ✓ |

三文件里 `/home/user/hermes_space/hermeslink` 只剩**注释**（无活动字面量）。

### 1.2 窄判据当堂读数：**409 `device_run_serialized`**（首实例记 401）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ./ops/hlops run --kind check --gates device_chat_dates device_choice_card device_client_at_order --wait
{"error": "device_run_serialized", "kind": "check",
 "gates": ["device_chat_dates", "device_choice_card", "device_client_at_order"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交（设备单消费者，并发起会互相顶掉）；非设备 check 不受影响；确实要发版走 ops/release_chain_run.sh"}
EXIT=1
```

- 与首实例的差异（同源核对）：本实例 env 里 `HLOPS_TOKEN` **已设**、`HLOPS_ATTEMPT_ID=882`（`env` 实测），
  `POST /runs` 的 `X-HLOPS-Token` 校验通过 ⇒ 到得了**设备单消费者守卫**（`hlopd.py` 的 `device_run_serialized`）。
  首实例的 401 是**它的**沙箱没被注入令牌，不是 lane/沙箱的固有性质。⇒ 两读数都属**状态**，非门禁红。
- 占位者（只读）`ops/state/device_single_consumer.lock` =
  `sweep:nightly-20261203-033003 role=nightly pid=4018644 at=2026-12-03T03:30:04+08:00`；
  `ops/state/sweep-nightly-20261203-033003.json` **06:01:44 仍在推进**（24 道 / 4 P / 20 F）。
  按「判据红不反复复跑」未再刷取，窄判据当堂绿读数记 **未测**。

### 1.3 绿红 gate blob 同哈希（独立复算）

```
$ for s in 979ee3799e f9e6c12b76; do for g in device_chat_dates device_choice_card device_client_at_order; do
    printf '%s %s ' "$s" "$g"; git rev-parse "$s:gw/tests/$g.py"; done; done
979ee3799e device_chat_dates      496d7bc69d866db7305683e5587263b62064c446
979ee3799e device_choice_card     219be814143916f8b04fea4ca77bd153d01bf578
979ee3799e device_client_at_order cf829e9bf63147cbae4e778ec7252230ca0193ed
f9e6c12b76 device_chat_dates      496d7bc69d866db7305683e5587263b62064c446
f9e6c12b76 device_choice_card     219be814143916f8b04fea4ca77bd153d01bf578
f9e6c12b76 device_client_at_order cf829e9bf63147cbae4e778ec7252230ca0193ed
```

12-02（绿档）与 12-03（红档）跑的是**逐字节相同**的三道本体 ⇒ 不是本体回归。
（首实例报告另列 12-01 档 `4d1fe25190`：该对象在本仓**已不可解析**（`git rev-parse` = `invalid object name`，
已 GC/重写），本实例不复核这一档。）

### 1.4 区间 `app/` 未碰三道读的产品面（独立复算）

```
$ git diff --stat 979ee3799e..f9e6c12b76 -- app/
 app/app/build.gradle.kts | 10 ++
 .../DebugLog.kt | 25 +--- .../GatewayApi.kt | 81 ++++-- .../GatewaySocket.kt | 36 ++--
 .../HlLog.kt | 162 +++++ .../HlLogSelfTest.kt | 37 + .../MainActivity.kt | 9 +- .../MediaCache.kt | 9 + .../Notify.kt | 13 ++
$ git diff --name-only 979ee3799e..f9e6c12b76 -- app/ | grep -iE 'ChatScreen|ChatGrouping|DecisionPanel' || echo NONE
NONE
```

`ChatScreen.kt` / `ui/ChatGrouping.kt`（跨天日期头）/ `DecisionPanel*.kt`（选择卡）在本区间**零改动**
（后二者末改 `a16a3fa` / `35346ac`）⇒ 与三道红无关。

### 1.5 夹具修复表达式解析（本工位实测）

```
chat_dates GW_DIR = /home/user/hermes_space/wt/android-4/gw | hermeslink_gateway there = True
choice_card plugin = /home/user/hermes_space/wt/android-4/plugin | hermeslink pkg = True
client_at_order parent.parent = /home/user/hermes_space/wt/android-4/gw | hermeslink_gateway there = True
device_ui.gw_dir() = /home/user/hermes_space/wt/android-4/gw
```

`python3 -m py_compile gw/tests/device_{chat_dates,choice_card,client_at_order}.py` = **rc=0**。
主仓态下三者表达式 == 原字面量（行为不变）；工位态才纠正成「描述被测树」。

## 2. 并发的证据（本工位实测）

- 本实例 05:55 由 `bwrap` 起（`/proc/1/cmdline` 固定 `--chdir /home/user/hermes_space/wt/android-4 … M-812`，attempt #882）；
  开工时三文件**未改**（`git status` 干净）。05:58:46–05:58:50 三文件被**另一进程**写入（`stat` mtime），
  随后 05:59 出现 `A gw/tests/M-812-20261203.md`（另一实例 `git add`），06:02:11 落 `fa0dcca`，06:02:27 落 `763f1e2`。
- ⇒ 同一工位、同一 story 的两条 attempt 并行；首实例先提交，本实例按重复实例写复核报告（不与其争改）。

## 3. 抖动记账（独立复算，口径 `ops/state/sweep-*.json`；P=passed / F=failed）

| 扫档（时间 / main_sha） | chat_dates | choice_card | client_at_order | 全轮分布 |
|---|---|---|---|---|
| `nightly-20261201-111913` / `4d1fe25190` | **P** 74s | **P** 75s | **P** 84s | 115：81 P / 31 F |
| `nightly-20261202-033000` / `979ee3799e` | **F** 134s | **P** 57s | **P** 138s | 28：14 P / 11 F |
| `nightly-20261203-033003` / `f9e6c12b76` | **F** 329s | **F** 358s | **F** 150s | 24：4 P / 20 F（06:01 仍在跑） |

三条只在**同轮多道一起红**的 12-03 坏窗口里同红（含 `device_app_not_prod_selftest` `needs_device=no` 也红）；
12-01 全绿 ⇒ 环境（扫窗口）而非产品回归。`f9e6c12b76` 含隔离提交 `146f382`（`git merge-base --is-ancestor` = YES），
但 `GATE_ISOLATE` 未接进扫启动器（`grep -rln GATE_ISOLATE` 仅 `ops/checks/smoke_gates_isolate_device.sh`），
隔离未生效——属 `ops/`，本 lane 禁改。

## 4. 改了哪些文件

- **新增** `gw/tests/M-812-second-instance-20261203.md`（本复核）。**未改任何代码 / 判据 / 断言 / 阈值**。
- 未动 `ops/`（禁改）、`macos/`（禁改）、`app/`（无产品缺陷可改）；未覆盖首实例已提交的三夹具与报告。

## 5. 未验证 / 边界（状态，非故障）

- **窄判据当堂绿读数：未测** —— hlops 返回 409 `device_run_serialized`（设备被 `nightly-20261203-033003`
  单消费者占用，§1.2）。不空转复跑、不抢靶、不绕单消费者锁。
- **端到端设备数字：未测**。静态证据 = 三档扫历史（§3）+ 绿红 gate blob 同哈希（§1.3）+
  区间 `app/` 零碰产品面（§1.4）+ `py_compile` rc=0 + 路径解析（§1.5）。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未读或打印任何密钥类文件、未打印网关 env 值。

BLOCKED: 本单交付已由**并发的另一个 M-812 实例**在本工位完成（`fa0dcca` 夹具路径改走被测树 + 报告、
`763f1e2` 报告补提交口径）；本实例独立复核逐条通过、无需新增代码改动。窄判据当堂绿读数**未取得**
（hlops 返回 409 `device_run_serialized`，设备被 `nightly-20261203-033003` 全量扫单消费者占用，属状态非故障；
本沙箱有 `HLOPS_TOKEN`/`HLOPS_ATTEMPT_ID=882`，故读到 409 而非首实例的 401；本实例不抢靶）。
