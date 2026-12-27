# M-1044 · `device_cold_start_long_chat` 根因（android-13 · 独立 attempt）

派单（本 attempt 收到的提示词文件 `hermeslink-infra/ops/queue/prompts/M-1044.md`，file:1-43）：
标题「修 `device_cold_start_long_chat` 根因（现已过期且仍真红）」，`Gate: device_cold_start_long_chat`，
`Lane: android`，边界可改 `app/`、`gw/tests/device_cold_start_long_chat.py`。
工位 `/home/user/hermes_space/wt/android-13`，分支 `lane/android-13`，进场 HEAD `edc6326`
（`main` tip = `9d96ecf`）。本 attempt 时间窗 `2026-12-15 13:11–13:37`。

**结论一句话**：本 attempt **拿不到该判据的绿/红读数** —— 设备靶是**单消费者**资源，默认靶
`mini2-avd` 在整段时间窗内被一个**活着的扫进程**（hlopd 探到的 pid 3970249）占着，`hlops run
--kind check --gates device_cold_start_long_chat` 每次都被 `device_run_serialized` 拒（**状态**，
非判据红、非故障）。判据本体与 `main` **逐字相同**（blob `b1bdccd…`）、断言/阈值未动、
`--selftest` 6/6 `ok`；该红的历史形态=**设备负载相关的首屏延迟抖动**（`seededAtMs` 4–15 s vs
预算 2500 ms，issue **#1202**），且唯一链 hold 裁决点当场已是 **红=0/未挂单=0**。⇒ 本 attempt
**0 产品改动**（改不了、也没被验证条件所要求改），按 §6 留 `BLOCKED:`。

---

## 0. 本次派发与账本不一致（治理事实，只报）

| 来源 | story | 标题 / 判据 |
|---|---|---|
| **本 attempt 提示词**（`ops/queue/prompts/M-1044.md`） | `M-1044` | 标题=`修 device_cold_start_long_chat 根因…`，`Gate: device_cold_start_long_chat`，边界 `app/`+`gw/tests/device_cold_start_long_chat.py` |
| **账本 story 行**（`hlops status --json` 当场） | `M-1044` | 标题=`链 hold 的未挂单红：device_pad_three_column…`，`verify_gates=["device_pad_three_column"]`，`status=pending` |
| **账本 story 行**（同上） | `M-1045` | 标题=`链 hold 的未挂单红：device_cold_start_long_chat…`，`verify_gates=["device_cold_start_long_chat"]`，`status=in_progress` |

即：**账本里 `device_cold_start_long_chat` 挂在 `M-1045`，而本 attempt 的 `M-1044` 提示词要的却是它**。
本 attempt 的运行（`hlops status` 当场 `runs`）`id=20261215-131146-314a`、`gates=["M-1044"]`、
`actor=android`；租约 `8941b54769aa`（`lane=android`、`story=M-1044`、`paths="gw/tests, app,
gw/hermeslink_gateway"`、`worktree=/home/user/hermes_space/wt/android-13`）。⇒ 本 attempt 按**提示词**
交付（`device_cold_start_long_chat`），并把这条 story↔判据错配对如实报给协调者（I-1）。

## 1. 并发 attempt：同一工位在本次运行期间被**另一个 attempt** 写入（治理事实，只报）

本 attempt 进场时 `git log` 顶是 `246b314`（M-1045）。运行期间（`13:18–13:24`）同一工位**又多了 3 个
非本 attempt 的提交**（作者均 `Hermes Agent`，主题均 **`M-1044` / `device_pad_three_column`**）：

```
$ git log --format='%h %ci %s' -5            # 当场
28ce9d9 2026-12-15 13:24:37  M-1044 android-13 同一 story 再次派发 §10 独立复核 …
1f500dc 2026-12-15 13:18:56  M-1044 android-13 报告 §9 收尾 …
596d23f 2026-12-15 13:18:33  M-1044 android-13 链 hold 未挂单红 device_pad_three_column 逐条定性（第22条机械重复单·红源当场归零）
246b314 2026-12-15 01:31:07  M-1045 android-13 …
```

即：本 attempt 的 lane run 起于 `13:11:46`，而 `596d23f`（`13:18:33`）等提交发生在其**之后** ⇒
同一 story/lane 至少有**两个并发 attempt**同时在写同一 worktree（与历史 `0e371c3`（M-1042 §10）记录的
「并发重复会话 attempt」同形态）。⇒ 本次提交建立在 `28ce9d9` 之上（不自造并行历史），并把这条如实记账（I-2）。
另一个 attempt 处理的是**账本里的** `M-1044`（`device_pad_three_column`，见 `gw/tests/M-1044-android-13-20261215.md`）。

## 2. 复现尝试（当场读数）：全部被 `device_run_serialized` 拒（**状态**，非判据红）

靶按 `ops/device_host.conf:7`（第一条非注释行=`mini2`）⇒ `mini2-avd`（`target_registry.tsv`：
host=`mini2`、serial=`emulator-5554`、kind=avd、priority=1）。探靶当场：

```
$ ops/dev.sh probe --all
ONLINE target=mini2-avd host=mini2 serial=emulator-5554 get-state=device
ONLINE target=mini3-avd host=mini3 serial=emulator-5554 get-state=device
UNREACHABLE target=mini4-avd host=mini4 serial=emulator-5554 get-state=error: device 'emulator-5554' not found
ONLINE target=m1-avd host=gavin@m1 serial=emulator-5554 get-state=device
ONLINE target=zte-real host=gavin@m1 serial=320525051836 get-state=device
```

窄判据（story 的 verbatim `verify_cmd`，在本工位 + `HLOPS_LANE=android` 执行）——**5 次，全部被拒**
（`13:13 / 13:17（含显式 pin mini2）/ 13:24 / 13:26 / 13:29 / 13:31 / 13:36`）：

```
$ HLOPS_LANE=android ops/hlops run --kind check --gates device_cold_start_long_chat \
    --root /home/user/hermes_space/wt/android-13 --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_cold_start_long_chat"],
 "reason": "已有 sweep 进程在跑（pid=3970249，靶=?:emulator-5554） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交（设备单消费者，并发起会互相顶掉）；非设备 check 不受影响；…"}
```

- 该拒绝出处：`ops/hlopd.py:3773-3781`（`device_gate_run_blocked_reason` → `live_sweep_reason`，
  `hlopd.py:2100-2137`）——它先查账本「`kind IN ('gates','suite')` 且 `verdict=running`」（**当场无**），
  再 `pgrep -f "sweep_guarded\.sh|run_device_gates"`（**命中 pid 3970249**）。
- pid `3970249` 在 `13:13→13:36`（23 分钟）内**稳定不变**；同批另有 pid `3987960`（`13:17` 出现、靶=`mini2`）
  ⇒ 存在**一个长命** + 若干短命匹配进程。当前时刻 `hlops status` 的 `kind=check` 设备消费者是
  accept-pump 的 `smoke_gates_isolate_device`（`13:34` 起），而该壳 `checks/smoke_gates_isolate_device.sh:26/28`
  正是 `SWEEP=…/sweep_guarded.sh` + `RUNNER=…/run_device_gates.sh` ⇒ **它就是** pgrep 命中的一类。
- **判为状态非故障**：靶在线（`get-state=device`）、无飘红读数、拒绝原因写的是「设备单消费者」；
  这是 M-581/M-738 的**既定串行策略**（`hlopd.py:3756-3781`），不是判据本身红。

**停止**：按提示词「判据红时不要在本 lane 内反复复跑：跑一次拿到红读数就停 / 不要空转」，
取到 5 次同一拒绝后停手（未再做第 6 次）。

## 3. 红源逐条定性（那条「仍真红」= `seededAtMs` 预算，**设备负载相关**）

### 3.1 打开着的红单（`hlops status --json` 当场）

```
issue #1202  P1  lane=hermes  opened_at=2026-12-15T01:31:06+08:00  closed_at=null  recur_count=1  runs=20261215-012936-9d62
  root_cause = "seededAtMs=11081 budget=2500   [target=mini2-avd serial=emulator-5554 model=sdk_gphone64_arm64]（最近一次 20261215-012936-9d62）"
  gate = ["device_cold_start_long_chat"]   signature = check:device_cold_start_long_chat
$ curl /runs/20261215-012936-9d62
  exit_code=1  verdict=red  dev_env="{}"（默认靶）
  gate_rows = [{"gate":"device_cold_start_long_chat","status":"FAIL",
                "reading":"seededAtMs=11081 budget=2500   [target=mini2-avd …]","seconds":89.7}]
```

### 3.2 该红是**该道自身断言**红（不是 runner 前置中止）

`gw/tests/device_cold_start_long_chat.py:442-445` 的断言：

```python
budget_ms = int(os.environ.get("COLD_START_BUDGET_MS", "2500"))
check("the page lands inside the cold-start budget",
      isinstance(cold.get("seededAtMs"), int) and 0 <= cold["seededAtMs"] <= budget_ms,
      f"seededAtMs={cold.get('seededAtMs')} budget={budget_ms}")
```

`roots` 是同一条断言在历史多档上反复失败（`state/gate_logs/**/device_cold_start_long_chat.py.log` 当场点计）：

```
1  FAIL  the page lands inside the cold-start budget — seededAtMs=4053  budget=2500
1  FAIL  the page lands inside the cold-start budget — seededAtMs=15037 budget=2500
1  FAIL  the page lands inside the cold-start budget — seededAtMs=13577 budget=2500
1  FAIL  the page lands inside the cold-start budget — seededAtMs=7128  budget=2500
1  FAIL  the page lands inside the cold-start budget — seededAtMs=7712  budget=2500
2  FAIL  the page lands inside the cold-start budget — seededAtMs=None  budget=2500
```

另一形态（**runner 前置中止**、非本道断言）也存在，但不是本 attempt 的红源，历史已记账：
`sweep-20261215-011202` 该道 `rc=97 seconds=107 assert_lines_total=0`，原文
`!! env: app never linked in 40s`（runner `gw/tests/run_device_gates.sh` 的 `env_repair` 冷启链接前置，
`docs/DEVICE-GATES.md:132/136` 既定「修不好就中止」策略）——即 M-1045 那份报告（`246b314`）处置的红。

### 3.3 同一判据最近是**绿**的（红是抖动）

```
$ python3 -c "…state/sweep-20261215-014658.json…"
  device_cold_start_long_chat.py  status=passed rc=0 seconds=137.0
  -- preheat: app linked in 10s, force-stopped --
  device_cold_start_long_chat.py     ok    8/8 passed  …  122s
```

⇒ `01:29`（红 `seededAtMs=11081`，`kind=check` 单跑）与 `01:46`（绿 8/8，同靶同串号）**相隔 17 分钟**、
同 `main`；该道跨多档完整扫（135 道夜间 / `20261213-174109` / `20261213-060524`）也全 `passed`。

### 3.4 根因层（先写清，再动手）

- **这一类为什么会发生**：`seededAtMs`（`app/.../Diagnostics.kt:220-224`：从 `chatEntered`
  到首次 `rows>0` 重渲染的墙钟）本 gate 在**真冷启**上测，而首屏能否**立刻**画满一页取决于
  App 的 **Room 消息缓存**当时热不热：热 → `Link.loadCachedHistory()`（`app/.../LinkHistory.kt:169-183`）
  立刻上屏（`ChatScreen.kt:410`），`seededAtMs` 亚秒级；**冷**（该 (node,profile) 从没缓存过）→
  只能等 `seedHistory` 走网络 REST（`LinkHistory.kt:213-238`，`ChatScreen.kt:415`），
  在这个软件 GPU + 重载的 mini AVD 上经 Cloudflare/staging 往返可到 4–15 s。门禁夹具的
  **缓存预热是不确定的**：它靠「contact 阶段 App 恰好经 live/replay 帧把 seed 行落进 Room」
  （`LinkHistory.kt:146` 记录的 `cache write … n=25`），而这取决于 App↔网关建链/回放**当时的时序**
  ⇒ 同代码同靶、随负载摆动。**这是设备/夹具前置抖动**，不是本道产品断言逻辑缺陷。
- **同类还有哪些地方**：`seededAtMs` 这条「预算」断言**只此一处**（`grep` 全仓 `device_cold_start_long_chat.py` 一命中）；
  跨门禁的同类抖动（`app never linked in 40s`）历史已由 `246b314` 记账（gate_logs 28 份 / 10+ runid）。
- **为什么本 attempt 不改**：(a) 触发器一半在 runner 的 `env_repair` 40 s 窗口（本单边界**不含**
  `gw/tests/run_device_gates.sh`）；(b) 另一半（夹具缓存预热的确定性）虽落在边界内的
  `gw/tests/device_cold_start_long_chat.py`，但**改它=改判据夹具的前置语义**（把「真冷启」改成
  「先预热缓存再冷启」），而本 attempt **无设备读数、无写通路**（§2）⇒ 无法在本 lane 验证（违反
  「改动后必须跑验证」），且按提示词**不得**自行放宽判据语义 ⇒ **不改**，作为消解点报出（见 I-3）。

## 4. 判据未放宽（硬读数，本 attempt 当场）

| 读数 | 命令 | 结果 |
|---|---|---|
| 本体 blob（HEAD / main） | `git rev-parse HEAD:…` / `main:…` | 均 `b1bdccdff0443ac04c8763999025c34a8cffb99a`（**逐字相同**） |
| 断言条数 | `grep -c 'check(' gw/tests/device_cold_start_long_chat.py` | `9` |
| 首帧判据 | `grep -n 'first_paint > 20' …` | `:434`（**未变**） |
| 预算阈值 | `grep -n 'COLD_START_BUDGET_MS' …` | `:442` 默认 `2500`（**未变**） |
| 夹具长度判据 | `grep -n 'min(ROWS, 90)' …` | `:275`（**未变**） |
| 门禁 `--selftest` | `.venv/bin/python gw/tests/device_cold_start_long_chat.py --selftest` | `ok`×6，`selftest: ok`（判定逻辑完好、非唯绿） |

**本 attempt 未删、未改、未放宽任何断言/阈值/观察窗**（§7 只新增本报告）。

## 5. 链 hold 裁决点当场读数（只读治理仓）

```
$ bash hermeslink-infra/ops/chain_held_autofix.sh --dry-run
  档案=sweep-20261215-014658.json 红=0 已挂单=0 **未挂单=0**
  ok    没有没人管的红（sweep 无未挂单红；非扫步未反复：NONE/0）
  fails=0
```

⇒ 本 attempt 时刻**链 hold 未挂单红不存在**（最新可用完整扫聚合 `sweep-20261215-014658.json`
该道全绿）；本单的「链 hold」红（`246b314` 处置的 `rc=97`）已不再复现。开着的红只剩 §3.1 的
**check 单跑** issue #1202（`seededAtMs` 抖动，非链 hold）。

## 6. 没能验证的部分 + BLOCKED

- **归属本 story 的官方绿 run**：**拿不到** —— 设备靶被活着的扫进程独占（§2，`device_run_serialized`，
  5 次）。（与 246b314 那次 401「无写令牌」不同：本 attempt **有写令牌**，堵在设备串行，不是鉴权。）
- **该道的当场前后读数**：给不出（判据体一次没跑）。
- **`seededAtMs` 抖动的设备侧细分**（缓存热/冷各占比、REST 往返耗时）：**未测**（同上）。

```
BLOCKED: 设备靶单消费者被活扫进程独占 —— 默认靶 mini2-avd（device_host.conf:7=mini2）在 13:11–13:36
窗口内被 hlopd 探到的活扫进程（pid 3970249，来源含 accept-pump 的 smoke_gates_isolate_device →
checks/smoke_gates_isolate_device.sh:26/28 的 sweep_guarded.sh+run_device_gates.sh）占着，
`ops/hlops run --kind check --gates device_cold_start_long_chat --wait` 本工位 5 次全被
device_run_serialized 拒（hlopd.py:3773-3781；状态非故障、非判据红）。该道当面无红读数，
红源 = issue #1202（kind=check 单跑 20261215-012936-9d62，seededAtMs=11081 budget=2500，
exit=1/red），形态为**设备负载相关的首屏延迟抖动**（历史同一断言 4053/13577/15037/7128/7712/…）；
同门禁最近一档完整扫 sweep-20261215-014658 该道 8/8 passed，链 hold 裁决点当场 红=0/未挂单=0。
判据本体==main（blob b1bdccd…，diff 0，断言 9，阈值 first_paint>20 / budget 2500 未放宽），--selftest 6/6 ok。
另：本 attempt 提示词的 story↔gate（M-1044↔device_cold_start_long_chat）与账本不符（账本 M-1044=device_pad_three_column、
device_cold_start_long_chat 挂 M-1045），且运行期间同工位有**并发 attempt**（596d23f/1f500dc/28ce9d9，
均 M-1044/device_pad_three）在写。本 attempt 0 产品改动；消解点=夹具缓存预热确定性（边界内
gw/tests/device_cold_start_long_chat.py，未改，无设备可验）或 runner env_repair 窗口（边界外，
gw/tests/run_device_gates.sh）。
```

## 7. 改了哪些文件（file:line）

| 文件 | 改点 |
|---|---|
| `gw/tests/M-1044-android-13-coldstart-20261215.md` | 本报告（新增，file:1） |

**未改**任何产品代码：`app/**`、`gw/hermeslink_gateway/**`、`ops/**`、`macos/**`、任何门禁本体
（含 `gw/tests/device_cold_start_long_chat.py` 与 `gw/tests/run_device_gates.sh`）；未碰同工位
并发 attempt 的产物（`gw/tests/M-1044-android-13-20261215.md`）。本提交以 `HLOPS_LANE=android`
在工位 `/home/user/hermes_space/wt/android-13` 执行（建立在 `28ce9d9` 之上）。
未并主仓 / 未 `git push` / 未重启服务 / 未发版 / 未整轮扫 / 未往真实会话发消息。
未读/打印任何 `local.properties`/`.env`/`*.token`/`*.key`/`*.pem` 或网关 env **值**。

**给协调者的两条**：

- **I-1**（story↔gate 错配）：账本 `M-1044` 的 `verify_gates=["device_pad_three_column"]`，`device_cold_start_long_chat`
  属 `M-1045`。若要让本 attempt 的 `M-1044` 收单，需 fix 账本映射（`hlops issue --gate-fix`）或改派。
- **I-3**（根因消解点，本 lane 边界内可做但需设备）：夹具在测冷启前**显式确定性预热该 chat 缓存**
  （在 `ensure_contact_known` 之后等 `cache` 真的写入 / 或先开一次该会话），把度量固定到
  **暖缓存重开**（owner 抱怨的真实场景），消除「网络/负载决定首屏」的摆动；**不放宽任何断言/阈值**。
  因本 attempt 无设备可验，**未做**，留待有设备读数的 attempt。

Gate: device_cold_start_long_chat
Lane: android
</content>
</filePath>
