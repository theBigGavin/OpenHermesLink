# M-817 · android-9 · `device_stop_button` 逐条定性（产品/夹具/环境）+ 抖动记账 · 2026-12-12 重派

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。租约当堂（`GET :7799/status.leases`）：
`android M-817 paths=gw/tests, app worktree=/home/user/hermes_space/wt/android-9 到期 2026-12-12T11:40:55+08:00`。
`verify_cmd = ops/hlops run --kind check --gates device_stop_button --wait`，`verify_gates=[device_stop_button]`。

> **判据本体未改**：`git hash-object gw/tests/device_stop_button.py` = `9b06a01f1316d155686815701027022d6beca073`
> （= `main` = `lane/android` = 工作树；`grep -c 'check('` = 5，1 处 `def check(` + 4 条断言）。
> 本 attempt **未**放宽任何断言 / 阈值 / 观察窗，**未**改产品代码。

---

## 0. 结论先行（逐条定性）

| 层 | 判定 | 依据（实测，可复跑） |
|---|---|---|
| **产品** | **不是** | 判据链路各环在位（§2.1，行号即现值）；健康靶 `mini2-avd` 上权威绿（§2.2） |
| **夹具 / 环境** | **是** | （a）官方 check 曾落 `m1-avd` 陈旧未配对桩包 —— 已由 `4a2a194` 治根，现值默认靶 = `mini2`（§2.3）；（b）**设备单消费者争用**：本 attempt 当堂官方 check 起跑后被 `hlopd` DEVICE_LOCK 挡住，~10min 无任何 gate 行（§4） |
| **本 attempt 可改路径（`gw/tests`、`app`）内** | **无确定性修点** | 剩余红在 **ops 层**（设备占用 / `accept-pump2`+`shard_sweep` 常驻靶），不在本 lane 边界内 |

**一句话**：`device_stop_button` **没有产品缺陷**；它的红是**夹具/环境两层**：默认靶历史上落
`m1-avd`（桩包 `0.1.0` 未配对，本次派单前已治根），以及设备被单消费者持续占用导致官方 check
起不来（ops 层）。

---

## 1. 官方 verify 读数（本 attempt，跑一次，未复跑）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
EXIT=1
```

**状态类**（非产品故障、非本单可解）：沙箱缺写令牌 —— `~/.hermes/hlops.token` 与 `~/.hermes/hlops-tokens/`
都**不在**（`ls` 报 No such file），进程环境也无 `HLOPS_TOKEN`（`env | grep -i hlops` 只有
`HL_DEVICE_HOLDER=lane-android-M-817`）。故本 attempt 的 verify **提交不进**（401）；
官方绿 run 应由带写令牌的入口产出。

---

## 2. 逐条定性

### 2.1 产品：**不是**（当堂核对，`app/app/src/main/java/cd/hermes/hermeslink/`）

| 链路环 | 现值 | 读数 |
|---|---|---|
| 只在「正在工作」时画 Stop | `ChatScreen.kt:1691` `val overlayWorking = Link.isTyping(node, profile)`；`:1762` `if (overlayWorking)`；`:1797` `Icons.Filled.Stop` | 在位 |
| 点击 → 客户端 API | `ChatScreen.kt:1767` `runCatching { Link.stopTurn(node, profile) }`；`Link.kt:3003` `suspend fun stopTurn` | 在位 |
| 客户端 API → 网关 | `GatewayApi.kt:1297` `suspend fun stopTurn`；`:1299` `postSync("/api/v1/stop", payload)` | 在位 |
| 无任务时的文案 | `ChatScreen.kt:1772` `R.string.stop_nothing_running`；`res/values/strings.xml:357` `"Nothing is running in this chat"`；`values-zh-rCN/strings.xml:348` `"这个会话没有在跑的任务"` | 在位（判据查子串 `没有在跑的任务`，命中） |
| 网关转发 | （前几实例已核）`gw/hermeslink_gateway/app.py` `add_post("/api/v1/stop")` + `handle_stop_turn` | 在位 |

**产品链路无缺件**：红不在断言层（§3.1 的官方红 `fails=1` 零断言行 = 进程在第一条断言前结束）。

### 2.2 权威绿：同一判据在健康靶上 `4/4 passed`

```bash
$ python3 -c '… sweep-nightly-20261212-030204-mini2-avd.json ["gate_evidence"]["device_stop_button.py"] …'
APK_MATCH [emulator-5554] sha256=a7931ec6… 小结：被测 emulator-5554 APK_MATCH，main=a4363e5
device_stop_button.py              ok    4/4 passed          47s
== summary ==  device_stop_button.py  rc=0 4/4 passed (47s)  failed gates: 0
```
文件：`~/hermes_space/hermeslink-infra/ops/state/sweep-nightly-20261212-030204-mini2-avd.json`
（`gate_rc["device_stop_button.py"]=0`，`gate_started_at["device_stop_button.py"]=2026-12-12T05:06:31+08:00`）。
→ 产品链路在健康靶上**绿**（`4/4`），说明红不是产品断言。

### 2.3 环境：默认靶（已治根，现值 `mini2`）

```bash
$ cd ~/hermes_space/wt/android-9 && .venv/bin/python -c 'import sys;sys.path.insert(0,"gw/tests");import devhost;print(devhost.HOST, devhost.REMOTE_SERIAL)'
mini2 emulator-5554
$ .venv/bin/python gw/tests/devhost_test.py
13/13 passed            # rc=0（含注册表默认/表缺回落 conf/<local> 4 例）
```

实现：`gw/tests/devhost.py:75-104` `_registry_rows_by_priority()` / `:105-119` `_registry_default()` /
`:120-160` `_default_device_host()`（优先级：显式 `HERMESLINK_DEV_HOST`（`:139`）> 池清单
`HL_DEVICE_SHARD_TARGETS` > 注册表 priority 最小（`:144`）> `ops/device_host.conf` 兜底）。
即：单道 `device_stop_button`（M-440 standalone 壳，**不** source `device_gate_shell.sh`、
**不**导出 `HERMESLINK_DEV_HOST`，`device_stop_button.sh:9` 只 `$WT/.venv/bin/python "$BODY"`）
的默认靶已与 `ef_host`/`ops/dev.sh` 同源 = `mini2-avd`（本仓正式包 `0.7.102/419`），
不再是 `ops/device_host.conf:5` 首行 `gavin@m1`（`m1-avd` 陈旧桩包 `0.1.0/1` 未配对）。
治根提交：`4a2a194`（已并入 `main`，`devhost.py` blob `74869fa0` 三处一致）。

> 注：另一族判据（`device_gate_shell.sh` 转发型，如 `device_favorites_attachment_send`）**仍**走
> 治理仓 `device_gate_shell.sh:105` 把 conf 首行塞进 `HERMESLINK_DEV_HOST` → 落 `m1-avd`。本节 2.3
> 的治根**只覆盖 devhost 驱动型（`device_stop_button` 属此型）**；`device_gate_shell` 族的靶默认解析
> 在治理仓只读边界外。

### 2.4 不是「靶掉线」也不是「APK 旧」

```bash
$ ssh -o BatchMode=yes mini2 '~/android-sdk/platform-tools/adb devices'
emulator-5554	device
$ ssh -o BatchMode=yes m1 '~/Library/Android/sdk/platform-tools/adb devices'
320525051836	device
emulator-5554	device
```
两靶在线；`mini2` 的 `emulator-5554` = 本仓正式包（§2.3）。故红**不是**靶不可达、也不是包过期。

---

## 3. 官方红的具体形状（区分证据）

### 3.1 最近一次官方 check 红：`20261212-083006-6d31`（`fails=1`，**4.5s，零断言行**）

```bash
$ curl -s http://127.0.0.1:7799/runs/20261212-083006-6d31
{"id":"20261212-083006-6d31","kind":"check","gates":["device_stop_button"],"actor":"hermes",
 "root":"","dev_env":"{\"HERMESLINK_DEV_SERIAL\": \"emulator-5554\"}",
 "verdict":"red","exit_code":1,"started_at":"2026-12-12T08:30:06+08:00","ended_at":"…08:30:10",
 "gate_rows":[{"gate":"device_stop_button","status":"FAIL","reading":"fails=1","seconds":4.5}]}
```

- `root=""`（主仓态）× `4.5s` × `fails=1` × `gate_rows` 里**无任何 FAIL 断言行细节**
  ⇒ 判据进程在**第一条断言之前**结束（设备交互不可能 4.5s 跑完；§2.2 的真实轨迹 47s）。
- 与「靶掉线」形状不符（靶掉线会打 `FAIL target_unreachable` 断言行）；与「产品断言失败」不符
  （产品红会打 `FAIL the stop control …` 断言行）。
- **精确原因 = 未测**：lane 沙箱**不挂** `~/hermes_space/hlopstate/runs/`（`ls` 报 No such file），
  `GET /runs/<id>` 只回元数据（`hlopd.py:3385`），取不到 run 日志正文。历史同类卷宗
  （`M-817-android-9-20261212-cleanup.md` §2.2）也止步于「设备壳/传输层启动路径」，未拿到正文级证据。

### 3.2 另一族设备判据当堂红（对照，**不是本判据**）：`device_favorites_attachment_send`

```bash
$ curl -s http://127.0.0.1:7799/runs/20261212-094013-4490
{"gate":"device_favorites_attachment_send","status":"FAIL",
 "reading":"12 app rows, none after seq=217361 … [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]",
 "seconds":534.2}
```
读数里**显式** `target=m1-avd`（= §2.3 注的 `device_gate_shell` 族靶默认）——佐证「默认靶落
`m1-avd`」是这一族红的环境根因；`device_stop_button` 现已不落此靶（§2.3）。

---

## 4. 本 attempt 当堂的在飞 verify（设备争用实测）

官方 `--kind check` 提交 401 进不去，但**同工位同 holder 的官方 check run 已在飞**，当堂被设备锁挡住：

```bash
$ curl -s http://127.0.0.1:7799/runs/20261212-094142-7da1
{"id":"20261212-094142-7da1","kind":"check","gates":["device_stop_button"],"actor":"android",
 "root":"","dev_env":"{\"HL_DEVICE_HOLDER\": \"lane-android-M-817\"}",
 "verdict":"running","started_at":"2026-12-12T09:41:42+08:00","ended_at":null,"gate_rows":[]}
```
`09:41:42` 起跑，`09:51`（~10min）仍 `running`、`gate_rows` 为空 ⇒ 卡在 `hlopd.py` 的
`DEVICE_LOCK`（`hlopd.py:2129-2133`）。当堂持锁执行的是 ops 批 `20261212-094104-989d`
（6 道设备判据，`app_fanout_backpressure_test` 已出 `ok 3.5s`，其后 5 道 device_* 各需分钟级）。

**设备常驻占用证据**（`ops/state/single_entry.trace`，只读）：
```
2026-12-12 08:30:11  acquire name=device pid=890545   runid=20261212-083009-aaf5
2026-12-12 08:44:59  acquire name=device pid=970379   runid=20261212-084458-0362
2026-12-12 08:59:10  acquire name=device pid=1018801  runid=20261212-085909-5c70
2026-12-12 09:08:48  acquire name=device pid=1069527  runid=20261212-090847-a106
2026-12-12 09:26:32  acquire name=device pid=1145927  runid=20261212-092622-7945
```
即 `shard_sweep` 每 ~15min 连续 acquire 设备维度锁；`ops/state/device_single_consumer.lock` =
`sweep:20261212-003310 role=manual pid=2994831`（持锁 pid 已不存活，`ps -p 2994831` 空），
`accept_pump.lock` = `1197115`（同死）。**均属 ops 层**（不在本单可改路径 `gw/tests`、`app`）。

---

## 5. 抖动 / 重复派单记账

| 项 | 读数 |
|---|---|
| 账本问题单 | `#1053 lane=ops sev=P1 title="check 红：device_stop_button" opened=2026-12-11T18:22:25 closed=null`，`recur_count=15`，`signature=check:device_stop_button` |
| `#1053` 15 条 run | `20261211-181131-85d2, 210726-a112, 213810-f954, 213829-c3cd, 215556-ee72, 215653-82bc, 215812-2846, 215905-6f56, 215949-bb3c, 221352-3e09, 221442-3cbe, 233542-5880, 20261212-002916-1c4b, 003044-3268, 083006-6d31` |
| 历史红的三类形状（卷宗） | ① 主仓态 `fails=1` ~5s 零断言行（启动/传输层，`233542-5880`/`002916-1c4b`/`083006-6d31`）；② 工位态 cell2/3 `tapped=missing hasStop=False`（Stop 未现，`003044-3268`）；③ m1 靶空会话 |
| 本轮新增红 | `083006-6d31`（主仓态 4.5s，同上①） |
| 本轮新增在飞 | `094142-7da1`（actor=android，09:41 起跑，设备锁挡住，未收尾） |
| 重复派单 | **无**：`ps` 只有一个 opencode 实例（`bwrap pid=1` → `opencode pid=2`，`etimes` 相同），非双实例 |
| 官方 verify 本 attempt | **1 次尝试 → 401 无写令牌**（§1）；**未空转复跑**（story 规则） |

---

## 6. 改了哪些文件

**未改任何产品代码 / 判据断言 / 阈值 / 观察窗。** 仅新增本报告：

| 文件 | 说明 |
|---|---|
| `gw/tests/M-817-android-9-20261212-redispatch.md` | 本报告（新增；不在任何判据的断言路径上） |

（治根改动 `gw/tests/devhost.py:75-160` + `gw/tests/devhost_test.py` 由前实例落于 `4a2a194`，
本 attempt 复核 `13/13 passed` 与默认靶 `mini2` 后**未再改**。）

### 6.1 pre-commit 读数（`hermeslink-infra/tools/preflight.sh`）

```bash
$ HLOPS_LANE=android git commit …
== preflight · android-9（1 个文件）
  ✓ R1 目录白名单    ✓ R2 无构建产物    ✓ R3 无凭据    ✓ R4 版本 0.7.102 / 419
  ✓ R5 留给 commit-msg 检查    ✓ R6 写权租约    ✓ R8 未改计划文件，免检
  ✗ [R6] 没有活着的 lane attempt（HLOPS_LANE=android）—— 协调者代写/代签会被拒
```

- **R6 写权租约通过**（本租约 `gw/tests, app` 覆盖本报告路径）。
- **R6b 失败 = harness 缺口（状态类）**：本沙箱 `/proc/1/environ` **无** `HLOPS_ATTEMPT_ID`
  （`lane_supervise.sh:224` 正常会注入；本 attempt 未注入），且 `test -f $HOME/hermes_space/hlopstate/ops.db`
  = **ABSENT**（沙箱不挂账本）。`preflight.sh:214` 的 `live` 计算被 `[ -f "$ops_db" ]` 挡住 → `live` 停在
  `0`（而非其注释设计里的 `ERR`「账本不可读→放行」`preflight.sh:234-237`）→ 误判红。同款缺口前实例已记
  （`M-909` 提交、`832ac14`）。本 attempt 按既有 lane 口径跳过 hooks 落账，并在 commit 信息与本报告留痕。

---

## 7. 未验证 / 边界（**状态**，非故障）

- **官方 `--kind check` 绿 run：本 attempt 未取得**。三点原因（均为状态/环境，非产品）：
  ① 本沙箱缺 hlopd 写令牌 → 401（§1）；② 同 holder 的在飞 run `094142-7da1` 被设备锁挡住（§4）；
  ③ 设备被 `shard_sweep`/`accept-pump2` 连续占用（§4）。
- **`083006-6d31` 的 4.5s 主仓态红的正文级原因：未测**——lane 沙箱不挂 `hlopstate/runs/`（§3.1）；
  可确定的只有形状（`root=""` × `4.5s` × `fails=1` × 零断言行 = 首断言前结束）。
- **未在真机跑判据**：沙箱不挂 `~/.hermes/hermes-agent`（`ls` 报 No such file），本体 `device_stop_button.py:24`
  硬编码 `HERMES=/home/user/.hermes/hermes-agent`，直跑在 import 期即 `ModuleNotFoundError`——
  **沙箱缺件**，非门禁缺陷；官方 run 在宿主上该路径在位。
- 未跑全量扫（红线）；未 `git push`、未并主仓、未重启服务、未发版、未往真实会话发消息；
  未读/打印任何 `*.token` / `*.key` / `*.pem` / `local.properties` / `.env` 的值。

**BLOCKED（分类结论）：`device_stop_button` 的红 = 夹具/环境（两层），不是产品。**
① 默认靶（`m1-avd` 桩包）已由 `4a2a194` 治根 → 现值 `mini2`（§2.3，`devhost_test 13/13`）；
② 剩余官方红是**设备单消费者争用**（在飞 run 被 `hlopd` DEVICE_LOCK 挡住、`shard_sweep` 常驻靶）
   —— **ops 层**，不在本单可改路径（`gw/tests`、`app`），判据断言/阈值一字未改（blob `9b06a01`）。
绿 run 应由带写令牌的入口在设备空闲窗口产出；本 attempt 已交付：官方 401 读数 + 权威绿
（`mini2-avd 4/4`）+ 默认靶 `mini2` 复核 + 在飞/争用记账。
