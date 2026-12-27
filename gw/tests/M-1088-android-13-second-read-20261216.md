# M-1088 · 把红判据 device_list 修绿（问题单 #1183）· android-13 · **第二读（并发实例）** · 2026-12-16

角色：android lane（story `M-1088`，gate `device_list`，签名 `check:device_list`，问题单 #1183）。
本文件是**并发第二实例**的独立复核。**修复已由并发实例落地**（`commit 430a816`，只动
`gw/tests/device_list.py:devices_view()` + 其报告 `gw/tests/M-1088-android-13-20261216.md`）。
本 attempt 独立复算根因证据 + 尝试官方窄判据；**不改判据/断言/阈值**，**未改任何产品代码**。

## 0. 结论先行

- **根因确认（与并发实例一致）**：`gw/tests/device_list.py` 改前的 `devices_view()` 收行判据
  `gw/tests/device_list.py:168` 用子串 `"connected" in text.lower()` 判「组头已进读数」；而 R6 二级页
  顶栏标题逐字是 `Connected devices`（`app/.../res/values/strings.xml:90` `devices_title`）⇒ 该子串
  **恒成立**、循环提前收手、从不向上找组头 ⇒ `count_on_screen()` = `None` ⇒ 读数 `页 None / 服务端 N`
  且「本机」徽标缺。**夹具缺陷，非产品、非环境。**
- **修已在树**：`430a816` 把收行循环改为**有界等**（不把页首滚出屏）+ 收行判据改为 `count_on_screen`
  组头形态（顶栏 `Connected devices` 不含数字 ⇒ 不再误判）。`count_on_screen` 与全部 `check(...)`
  断言**一字未改**。
- **官方窄判据 `ops/hlops run --kind check --gates device_list --wait`：BLOCKED（状态，非故障）** ——
  设备单消费者被一个**持续循环**的 `sweep_guarded.sh|run_device_gates` 进程独占（靶 mini2），
  hlopd 准入逐次以 `device_run_serialized` 拒；见 §3。

## 1. 红读数（账本实测，非推断）

`GET /runs/20261214-113541-801c`（= #1183 `runs`）：
```
kind=check  gates=["device_list"]  actor=ops  verdict=red  exit_code=1  root=""  seconds=167.1
gate_rows=[{device_list FAIL, reading="页 None / 服务端 288   [target=mini2-avd serial=emulator-5554 model=sdk_gphone64_arm64]"}]
```
`页 None / 服务端 288` 逐字对应 `gw/tests/device_list.py:595`：
`check("组头与网关的已连接数一致", n == server_count, f"页 {n} / 服务端 {server_count}")`，
即 `n = count_on_screen(...) → None`。

同形红（`hermeslink-infra/ops/state/sweep-*.json` 的 `gate_evidence`）：`20261211-195248-c952`（mini3，
`页 None / 服务端 273` + `本机`）、`20261212-090847-a106`（mini2，`页 None / 服务端 280` + `本机`）、
`20261212-020601-9442`（mini2）。对照同靶同本体大量 `19/19 passed`（含 `nightly-20261216-010652`
`device_list.py ok 19/19 passed 168s`，main=7533968）⇒ **产品非红源**。

## 2. 独立复核读数（本 attempt 当场，全部实跑，无设备/无 DB）

| 项 | 命令 | 读数 |
|---|---|---|
| 语法 | `python3 -m py_compile gw/tests/device_list.py` | **OK**（rc=0） |
| 断言未动 | `grep -c 'check("' gw/tests/device_list.py` | **47**（与改前同） |
| 断言 diff | `git diff 2f10a6d..HEAD -- gw/tests/device_list.py \| grep -E '^[+-].*check\('` | **空**（无 `check(` 增删） |
| 本体自检 | `python3 gw/tests/device_list.py --selftest` | **26/26 passed** |
| 红→绿机制（纯函数） | `python3 /tmp/opencode/m1088_second_read_proof.py` | **ALL PASS (3/3)**：`A header-offscreen`：`count_on_screen=None`，`old_stop=True`（复现 #1183）/`new_stop=False`（继续找组头）；`B header-in-view`：`count_on_screen=280`，两版都收手（不回归绿） |
| 夹具映射 | `python3 tools/gate_fixture_map.py` | `gates=140 有映射=22 可疑=0` |

## 3. 官方窄判据 BLOCKED（设备单消费者被活扫独占）

本 attempt（`HLOPS_ATTEMPT_ID=1546`，有写令牌）在 **10:25–11:14** 多次提交官方入口
（`ops/hlops run --kind check --gates device_list --root <工位> [--dev-host mini2 --dev-serial emulator-5554] --wait`），
**逐次全是准入拒绝**（非红读数）：

```
{"error":"device_run_serialized","kind":"check","gates":["device_list"],
 "reason":"已有 sweep 进程在跑（pid=<变>，靶=mini2:emulator-5554） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）"}
```
观测到的 pid **每 ~2–3 分钟变一次**（`593907 → 623292 → 634914 → 648484 → 899381 → 909343 →
916863 → 926057 → 951147 → 963443`）⇒ 不是一条悬挂进程，而是**持续被重起的** sweep 类进程循环占用
mini2。判据来源 `ops/hlopd.py:2128-2147`（`pgrep -f "sweep_guarded\.sh|run_device_gates"`，poll 到进程
就按靶拒）。`ops/dev.sh probe --all` 当场 `mini2-avd/mini3-avd/m1-avd/zte-real` ONLINE、
`mini4-avd` UNREACHABLE；本 lane 自己的占用标记在 mini2（`~/.hermes-device-busy-emulator-5554` =
`lane-android-M-1088`）。

⇒ 官方绿 run **取不到**（环境/协调状态，非本单缺陷）。按 lane 规矩**停手**（已远超一次复跑，不再空转）。

**替靶尝试（记录在案）**：`--dev-host mini3-avd` 的官方 run **`20261216-103656-764f`** 被接受并跑完：
```
verdict=red exit=1  root=<工位>  1386.9s
gate_rows=[{device_list FAIL, reading="0 emulator row(s) / 320 total   [target=mini3-avd serial=emulator-5554 model=<unknown>]"}]
```
读数与 #1183 签名（`页 None / 服务端 N`）**不同**：mini3 的 adb 写/读通道不健康（`model=<unknown>`），
重配对未 mint 出设备行 ⇒ 是**替靶未就绪**，不是可用的对照。该 run 已把 #1183 `recur_count` 记到 2
（`runs=…113541-801c,20261216-103656-764f`）—— 如实记账，方向不指产品。

## 4. 改了哪些文件

| 文件 | 改点 |
|---|---|
| `gw/tests/M-1088-android-13-second-read-20261216.md` | **本报告（新增，仅此）** |

**未改**任何产品代码 / 判据壳 / 断言 / 阈值。`gw/tests/device_list.py` 的修复在 `430a816`（并发实例）。

## 5. 未能验证的部分（状态，非故障）

- **官方窄判据绿读数未取得**：§3 —— `device_run_serialized`（mini2 被持续 sweep 占用）。须由
  **能等到 mini2 空闲**的协调者/ops lane 在宿主跑官方入口取（`ops/hlops run --kind check --gates
  device_list --wait`，`root=工位`或并主仓后）。
- **设备端到端红→绿一次真实复跑（真靶 mini2）**：未做（同上；且本道窄判据≠整轮扫，红线亦不许整轮扫）。
- 未并主仓 / 未 push / 未重启服务 / 未杀任何占用进程 / 未读或打印密钥值。

Gate: device_list
Lane: android
