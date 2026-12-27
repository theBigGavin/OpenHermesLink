# M-817 · android-9 · `device_stop_button` 逐条定性 + 默认靶根治 + 重复派单记账 · 2026-12-12

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。租约当堂（`GET :7799/status`）：
`android  M-817  gw/tests,app  到期 2026-12-12T07:33:30+08:00`。
`verify_cmd = ops/hlops run --kind check --gates device_stop_button --wait`，`verify_gates=[device_stop_button]`。

> 判据本体（`gw/tests/device_stop_button.py`）的**断言 / 阈值 / 观察窗一字未改**
> （`git hash-object` = `9b06a01f1316d155686815701027022d6beca073`，与 `main`/`lane` 一致）。

---

## 0. 结论先行（逐条定性）

| 层 | 判定 | 依据（实测） |
|---|---|---|
| **产品** | **不是** | 判据链路在健康靶上绿（见 §2.1）；`main` 三处 blob 一致，无缺件 |
| **夹具 / 环境** | **是（默认靶）** | 官方 `--kind check`（无 `--dev-targets`）落到 `devhost` 默认靶 = `ops/device_host.conf` 首行 `gavin@m1`（m1-avd）；而 ops 侧默认靶是注册表 priority 最小且**可用**的 `mini2`。m1-avd 上是陈旧未配对桩 App（`0.1.0/1`），mini2-avd 上是本仓正式包（`0.7.102/419`）⇒ 同一份判据一红一绿（见 §2.2、§2.3） |
| **修复** | devhost 默认靶改为与 `ef_host`/`dev.sh` **同源**（注册表 priority 最小），conf 降为**兜底**；不碰任何断言 | §3 |

**一句话**：`device_stop_button` 在官方口径下**没有产品缺陷**——它红是因为官方 run 把靶定在了
`ops/device_host.conf` 里那台**没配对/装的是桩 App** 的 `m1-avd`；治理侧（`ops/dev.sh`、
`env_facts.sh:ef_host`）一直按注册表 priority 挑 `mini2`，只有 `gw/tests/devhost.py` 这一处还只看 conf，
两个默认各说各话（W-398 的「入口不许各带一份默认」）。

---

## 1. 官方 verify：本 attempt **无法提交**（状态，非故障）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

沙箱环境事实：`~/.hermes/hlops.token` 与 `~/.hermes/hlops-tokens/` 都**不在**（`lane.sh:144-154`
的沙箱挂载清单里没有它们，`HLOPS_TOKEN` 也不在进程环境）。**状态类**（未配置写令牌），非产品故障、
非本单可解（需带令牌的入口产出）。

---

## 2. 逐条定性

### 2.1 产品：不是（当堂核对 + 历史绿 run）

`device_stop_button.py` 的 stop 链路各环在位：`ChatScreen.kt` 仅 `overlayWorking` 时显示 Stop /
点击 → `Link.stopTurn` → `GatewayApi` / 无任务文案；网关 `POST /api/v1/stop`；节点回 `stop.ack`。
历史**当堂官方绿 run** 已存在：`20261211-174738-5e29`（root=`wt/android-9`，actor=android，
`device_stop_button ok`，65.4s；另有 `135810-deea` 54.2s / `140420-7b73` 58.6s / `164358-f650` 65.7s）。
同族 `M-909`（同工位）也实测：健康靶 `mini2-avd` 上 `5/5 passed`（`M-909-android-9-20261212.md` §3）。

### 2.2 环境：默认靶两台各挑一台（根因）

```bash
$ ops/dev.sh where
host=mini2 serial=emulator-5554           # ops 口径：注册表 priority 最小（ef_target_row ""）
$ (source ops/lib/env_facts.sh; ef_host)
mini2                                      # ef_host 走 ef_pick_target（可用靶里 priority 最小）
$ cd ~/hermes_space/wt/android-9 && .venv/bin/python -c 'import sys;sys.path.insert(0,"gw/tests");import devhost;print(devhost.HOST)'
gavin@m1     # ← 修前：devhost 只读 ops/device_host.conf 首行；与上面两台两个默认
```

`ops/device_host.conf:5` 是唯一有效行 `gavin@m1`（文件自述是「兜底值」，正常路径按 priority 挑靶）。

### 2.3 两台靶的健康差异（只读 ssh 实测）

```bash
$ ssh -o BatchMode=yes m1 '~/Library/Android/sdk/platform-tools/adb -s emulator-5554 shell dumpsys package cd.hermes.hermeslink | grep -m2 -E "versionName|versionCode"'
    versionCode=1 minSdk=26 targetSdk=37
    versionName=0.1.0        # m1-avd：陈旧桩包（无配对；历史 logcat 六连 link not configured，见 #1053/#776 族）
$ ssh -o BatchMode=yes mini2 '~/android-sdk/platform-tools/adb -s emulator-5554 shell dumpsys package cd.hermes.hermeslink | grep -m2 -E "versionName|versionCode"'
    versionCode=419 minSdk=26 targetSdk=37
    versionName=0.7.102      # mini2-avd：本仓正式包
$ ops/dev.sh probe --all
SIDE-EFFECT-CHECK: probed=5 online=4 unreachable=1 (probe --all)   # mini4-avd 掉线，其余在线
```

- 账本问题单 [#1053](http://127.0.0.1:7799/status)（`check:device_stop_button`，`recur_count=14`）
  的 `root_cause` 就是「空会话、模型 `Unknown`、无 seed」的 m1 靶形态
  （最近一次 `20261212-003044-3268`：`tapped=missing … hasStop=False`）。

---

## 3. 修复（治根因，判据/断言一字未改）

**唯一传输层 `gw/tests/devhost.py`**：默认靶真源从「只看 conf」改为
**注册表 priority 最小的一条**（与 `ops/dev.sh` / `env_facts.sh:ef_host` 同源），conf 降为表缺时的兜底。

- 新增 `_registry_rows_by_priority()` / `_registry_default()`（`gw/tests/devhost.py:75-124`）：
  读 `ops/checks/target_registry.tsv`（`HL_TARGET_REGISTRY` 可覆盖），按 `priority` 列（第 10 列，
  1 最高）取最小的一条 `(host, serial)`；`<local>`/`-` → host=""（本机）。
- `_default_device_host()`（`:125-176`）优先级：`HERMESLINK_DEV_HOST`（显式，含空串=本机）
  **> 跑器池清单 `HL_DEVICE_SHARD_TARGETS`**（M-818）**> 注册表 priority 默认**（本修）
  **> `ops/device_host.conf`**（兜底）。host/serial 取**同一台**（`_default_serial()` `:163-176`），
  避免 host 换成 mini2 而 serial 还指着别的串。
- 无 `HERMESLINK_DEV_HOST`、无池清单、表缺时行为**逐字不变**（回落 conf）；发版链/整轮扫都**显式**传
  `HERMESLINK_DEV_HOST`（`sweep_guarded.sh`）→ 走第一优先级，本修对既有链路零影响。

**为什么是治根因而不是补丁**：所有经 `devhost` 驱动设备的门禁一次对齐到「ops 问的同一台靶」；对
`device_stop_button` 这类 **M-440 模板壳**（不 `source device_gate_shell.sh`、不导出
`HERMESLINK_DEV_HOST`）正是唯一生效点。

---

## 4. 本 attempt 实测读数（可复跑）

```bash
$ cd ~/hermes_space/wt/android-9 && .venv/bin/python gw/tests/devhost_test.py
... 13/13 passed            # rc=0（原 9/9 + 新增 4 例：注册表默认 priority/表缺回落 conf/<local>）
$ .venv/bin/python -c 'import sys;sys.path.insert(0,"gw/tests");import devhost;print(devhost.HOST, devhost.REMOTE_SERIAL)'
mini2 emulator-5554         # 与 ef_host=mini2 一致（修前 gavin@m1）
$ (source ops/lib/env_facts.sh; echo ef_host=$(ef_host))
ef_host=mini2
```

判据本体 blob 未变：`git hash-object gw/tests/device_stop_button.py` = `9b06a01f1316d155686815701027022d6beca073`
（= `main:…` = `lane/android:…`）。

---

## 5. 抖动 / 重复派单记账

| 项 | 读数 |
|---|---|
| 官方 verify 提交 | **1 次尝试 → 401 无写令牌**（§1）；本 attempt **未空转复跑**（story 规则） |
| **重复派单（同工位两实例）** | 本工位 `wt/android-9` 当堂**同时跑了两个 M-817 实例**：opencode 日志里 `run=b4e252f0`（本会话）与 `run=e27b9da0`（另一实例）**都在** `2026-12-12T21:33:34Z` 记录 `creating instance directory=…/wt/android-9`；`run=e27b9da0` 于 `21:44:10Z` 对 `gw/tests/devhost.py` 发起 `edit`（4 次）、`devhost_test.py`（1 次）——即 §3 的修复代码。本 attempt 接手时工作树已**只剩**这两处未提交改动（`git status --short` = ` M gw/tests/devhost.py` + ` M gw/tests/devhost_test.py`），本 attempt 复核（13/13）后落账，未与另一实例争改同一文件 |
| 历史抖动面 | `#1053 recur_count=14`（`181131-85d2`/`210726-a112`/`213810-f954` = 主仓 `fails=1` 启动假红；`213829-c3cd` = 工位 cell3 提示窗；`215556-ee72` = 工位 `fails=1`；`003044-3268` = m1 靶空会话）——即 §2 三类：夹具启动/读屏竞态/默认靶未配对 |

---

## 6. 改了哪些文件

| 文件 | 说明 |
|---|---|
| `gw/tests/devhost.py:75-176` | 默认靶改注册表 priority（与 `ef_host` 同源），conf 降兜底；host/serial 同源 |
| `gw/tests/devhost_test.py:171-216` | 新增 4 例：注册表默认 / 表缺回落 conf / `<local>` 默认 |
| `gw/tests/M-817-android-9-20261212-default-target.md` | 本报告（新增） |

> 说明：`devhost.py`/`devhost_test.py` 的改动由**同工位并发实例** `run=e27b9da0` 于本会话期间写入
> （见 §5）；本 attempt 独立复核判据本体未改、跑通 `devhost_test 13/13` 后随本报告一并提交。

---

## 7. 未验证 / 边界（状态，非故障）

- **官方 `--kind check` 绿 run：本 attempt 未取得**——沙箱缺 hlopd 写令牌（§1，401）。三点读数为证：
  ① 默认靶已与 ops 对齐到 `mini2`（§4）；② `devhost_test 13/13`；③ 治理侧对同一台靶的历史绿
  （M-909 §3 `mini2-avd 5/5`；本单 `20261211-174738-5e29` 工位绿 65.4s）。绿 run 应由带写令牌的
  入口（协调者/accept-pump）产出。
- **未在真机跑判据**：lane 沙箱**不挂** `~/.hermes/hermes-agent`（本单直接跑本体在 import 期即
  `ModuleNotFoundError: No module named 'gateway'`——这是**沙箱缺件**，非门禁缺陷）。
- 未跑全量扫（红线）；未 `git push`、未并主仓、未重启服务、未发版、未往真实会话发消息；
  未读/打印任何 `*.token` / `*.key` / `*.pem` / `local.properties` / `.env` 的值。

---

## 8. 并发实例 `e27b9da0` 独立复核追加 · 2026-12-12（本实例读数）

> §1 记的是实例 `b4e252f0` 的环境（无写令牌 → 401）。实例 `e27b9da0`（本追加）环境**有**写令牌
> （`HLOPS_TOKEN` 在进程环境里），官方 `--kind check` 提交能过鉴权，但被**设备单消费者**拒：

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_stop_button"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，
            拒绝再起 kind=check（设备类）"}
```

含 `--root /home/user/hermes_space/wt/android-9`（验本实例的 devhost 改动）的窗口轮询：共 **15 次**
提交**全部** `device_run_serialized`（每次间隔 40s，跨 ~10 分钟），**0 次**拿到执行窗口 —— 与 §5
「设备被 sweep/accept-pump 常驻占用」同形。

本实例独立复核读数（与 §4 一致）：
- 修前 `devhost.HOST` = `gavin@m1`，修后 = `mini2`（`(source ops/lib/env_facts.sh; ef_host)` 亦 `mini2`）。
- `python3 gw/tests/devhost_test.py` → **13/13 passed**（含新增 4 例：注册表默认 / 表缺回落 conf / `<local>`）。
- 工位态直接跑判据本体：import 期即 `ModuleNotFoundError: No module named 'gateway'`
  （`device_stop_button.py:24` 硬编码 `HERMES=/home/user/.hermes/hermes-agent`，lane 沙箱不挂该路径
  —— 与 §7 同一沙箱缺件，**非门禁缺陷**；官方 run 在宿主上该路径在位）。
- 改动对显式 pin 的链路零影响：`sweep_guarded.sh:505` / `run_device_gates_guarded.sh:34` /
  `run_device_gates_sharded.sh:224,329` 都显式 `export HERMESLINK_DEV_HOST`（override 优先级最高）。

**BLOCKED：官方 `--kind check --gates device_stop_button` 绿 run 本实例未取得** —— 原因 = 设备被
`sweep_guarded.sh / run_device_gates` 常驻占用（15 次提交全 409 `device_run_serialized`），属 **ops 层**
（不在本单可改路径 `gw/tests`、`app`）。根因修复（默认靶与 ops 同源）已落 `4a2a194`；绿 run 应由带
写令牌的入口在设备空闲窗口产出（判据断言/阈值一字未改，`device_stop_button.py` blob=`9b06a01`）。
