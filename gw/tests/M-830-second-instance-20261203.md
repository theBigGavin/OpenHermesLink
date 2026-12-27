# M-830 · 第二实例独立复核 + 修复（multinode_isolation_test 解释器自举）· 2026-12-03

角色：android lane（story M-830，`verify_cmd=ops/hlops run --kind check --gates handoff_signal_test
markdown_blocks_test multinode_isolation_test --wait`，工位 `/home/user/hermes_space/wt/android-4`，
分支 `lane/android`）。本实例与**并发首实例**同工位同 story：首实例 `run=1efd0feb` 已把
`gw/tests/M-830-20261203.md`（203 行）写并 `git add`（未提交），其结论为「多节点判据无产品缺陷、
不修，如实写未测」。

本实例**当堂跑通了 story 的 `verify_cmd`**（本沙箱**有** hlopd 写令牌，首实例没有），并独立定位到
首实例漏掉的**夹具层根因**：`multinode_isolation_test.py` 缺「解释器依赖自举」，与同族
`pairing_test.py`（M-819）/ `e2e_test.py`（M-786）同一类、同一修法。**本报告修正首实例 §2.3 的
「本单不做」结论**：该夹具红**可修、已修、已绿**，且**未放宽任何判据**（断言 / 阈值 / 观察窗一字未动）。

## 0. 结论先行

| gate | 链 hold 红（sweep nightly-20261203-094354） | 窄判据红（工位可复现那条） | 定性 | 现状 |
|---|---|---|---|---|
| `handoff_signal_test` | **环境**（`env_repair` 断链 → rc=97 级联，0 断言） | **产品**（包 `__init__` 急加载 `app.py`→aiohttp），已由 **c8715eb** 修 | 产品（已修）+ 环境级联 | 工位/主仓**绿** |
| `markdown_blocks_test` | **环境**（同上 rc=97） | **产品**（同一 `__init__` 根因），已由 **c8715eb** 修 | 产品（已修）+ 环境级联 | 工位/主仓**绿** |
| `multinode_isolation_test` | **环境**（同上 rc=97，本体未执行） | **夹具**：本体 `:19` 直接 `import aiohttp`，工位无 `.venv` → 壳回退系统 python3 秒败 | **夹具（本实例已修）** | 工位/主仓**绿** |

| 维度 | 结论 | 依据 |
|---|---|---|
| **判据是否放宽** | **否** | 只给 `multinode_isolation_test.py` 加**解释器自举**（`_bootstrap()`），断言 / 阈值 / 输入 / 期望值 / 观察窗**一字未改**；判据壳在 `ops/`（禁改）未动。 |
| **同类一次清干净** | **本单边界内是** | 两个纯函数判据同源（c8715eb 一处 `__init__.py` 覆盖全类）；`multinode` 是「真依赖 aiohttp 的网络判据」，用同族既有的自举修法一处补齐。全仓同类存量见 §3。 |
| **抖动** | **已记账** | 含这三道的扫描档只有 2 个：`nightly-20261201-111913` 三道全 passed / `nightly-20261203-094354` 三道全 failed rc=97（1/2，同档 rc=97 成群）。 |

## 1. 当堂读数（前后对照，run id 可查）

本沙箱**有** hlopd 写令牌（`ops/hlops run` 成功建 run），故**直接跑 story 的 `verify_cmd`**，
不必像首实例那样只直跑壳。

### 1.1 修前（工位口径 `--root`，暴露产品/夹具红）

| run id | gate | root | verdict | reading | 秒 |
|---|---|---|---|---|---|
| `20261203-145247-33c6` | handoff_signal_test | 工位 | green | None | 0.1 |
| `20261203-145255-b941` | markdown_blocks_test | 工位 | green | set() | 0.1 |
| `20261203-145255-d616` | **multinode_isolation_test** | 工位 | **red** | **fails=1** | **0.2** |

`0.2s` + `fails=1` = import 期秒败。本实例直跑壳复现了原始异常：

```
$ HL_RUN_ROOT=/home/user/hermes_space/wt/android-4 \
    bash /home/user/hermes_space/hermeslink-infra/ops/checks/multinode_isolation_test.sh
  File "/home/user/hermes_space/wt/android-4/gw/tests/multinode_isolation_test.py", line 19, in <module>
    import aiohttp
ModuleNotFoundError: No module named 'aiohttp'
fails=1
```

根因链（行号）：判据壳 `ops/checks/multinode_isolation_test.sh:6` 选解释器
`PY="$WT/.venv/bin/python"; [ -x "$PY" ] || PY="$(command -v python3)"`；工位 worktree 无 `.venv`
（gitignore）⇒ 回退系统 `python3`（无 aiohttp）⇒ 本体 `:19 import aiohttp` 秒败。**这是夹具/环境层，
不是产品**：同一份本体在主仓（有 `.venv`）当堂绿（`20261203-145517-ac85`，`a=424242 b=None`，7.5s）。

### 1.2 修后（同口径复跑）

| run id | gate | root | verdict | reading | 秒 |
|---|---|---|---|---|---|
| `20261203-145711-385b` | **multinode_isolation_test** | 工位 | **green** | **a=424242 b=None** | 8.3 |

### 1.3 唯一验收口径（story 的 `verify_cmd`，主仓口径、无 `--root`）

```
$ export HLOPS_LANE=android
$ /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check \
    --gates handoff_signal_test markdown_blocks_test multinode_isolation_test --wait
run 20261203-145729-cc48 已提交
verdict=green exit=0
  handoff_signal_test                        ok         None  0.1s
  markdown_blocks_test                       ok         set()  0.1s
  multinode_isolation_test                   ok         a=424242 b=None  7.4s
```

修前同口径（本实例未改代码时）：`20261203-145517-ac85` 亦 green（三道全 ok，multinode 7.5s）
—— 主仓有 `.venv`，本就不暴露工位那条红。**故本单的产品/夹具红只在工位口径可见**（与 M-828 §1.2 /
M-829 §1.2 同源），grep 判据绿读数即为 §1.3。

## 2. 逐条定性

### 2.1 handoff_signal_test —— 产品（已修 c8715eb）+ 环境级联

- 本体 `:11` 只 import 纯子模块 `hermeslink_gateway.handoff_signal`；修前包 `__init__.py:3`
  包级 `from .app import …` 使该 import 连带 `app.py:49 import aiohttp` → 工位无 `.venv` 秒败。
- c8715eb（M-828，已在 HEAD `535ad7a` / 主仓 `2837023`）改 PEP 562 懒加载后，工位复跑
  `20261203-145247-33c6` green（正文 12/12，见 M-828 §1.2）。**产品层，非夹具。**
- sweep 红（§4）为环境级联，与断言无关。

### 2.2 markdown_blocks_test —— 产品（同一 c8715eb）+ 环境级联

- 本体 `:27-28` import `hermeslink_gateway.markdown_blocks` / `.markdown`，与 §2.1 同一 `__init__`
  急加载根因；c8715eb 一处覆盖。工位复跑 `20261203-145255-b941` green（28 PASS / 0 FAIL，见 M-829 §1.3）。
- sweep 红为环境级联。

### 2.3 multinode_isolation_test —— 夹具（本实例修复，**修正首实例 §2.3**）

- **本体性质**：真网络集成判据（`aiohttp` WebSocket 客户端 + 活 staging 网关 + staging env 凭据），
  `import aiohttp`（`:19`）是**真实必需依赖**，不属 c8715eb 覆盖的「只 import 纯子模块」类。
- **夹具根因（类）**：判据壳在 `$WT/.venv` 缺失时回退 `command -v python3`（无 aiohttp）；
  任何**依赖网关三方栈**的门禁从无 `.venv` 的工位树跑都会以「秒败 + 0 断言」的**假产品红**出现。
  这不是「给网络用例静默降级」——是让本体跑在**能 import aiohttp 的正确解释器**上，断言照跑。
- **修法（同族既有口径，非新造）**：加 `_bootstrap()`：当前解释器 `import aiohttp` 失败时，
  按「被测树 `.venv` → 完整检出 `~/hermes_space/hermeslink/.venv`」逐候选 re-exec，带
  `HERMESLINK_MULTINODE_BOOTSTRAPPED=1` 防环，并清掉继承的 `PYTHONPATH`。逐字节对齐
  `pairing_test.py:36-76`（M-819）与 `e2e_test.py:45-94`（M-786）——这是本仓对**同类**的既有修法，
  前两单均已落地验收。
- **判据未放宽**：断言 `check(...)` 五条、`need/window`、`424242` 期望值、`ENV_FILE`、
  清理逻辑**全未动**；只新增启动期自举（§2.4 diff）。
- **首实例结论修正**：首实例 §2.3/§5 判该夹具红「无产品缺陷可改、本单不做、如实写未测」。
  本实例**证否**：该红可修且已修，修法与同族一致，且**不触碰判据壳/断言**（首实例误把「解释器自举」
  当成了「补 aiohttp 静默降级」）。首实例自身也无法跑 `verify_cmd`（其沙箱无写令牌），故未拿到
  `--root` 修前 / 修后前后读数；本实例两项都拿到了（§1.1 / §1.2）。

## 3. 根因（类）与同类清点

- **这一类为什么会发生**：lane 工位 worktree **不带 `.venv`**（gitignore），而 `ops/checks/<gate>.sh`
  普遍以 `$WT/.venv/bin/python || command -v python3` 选解释器 ⇒ 依赖网关三方栈（aiohttp/asyncpg）
  的判据在工位口径**秒败**，形状像产品红（0.x 秒、0 断言）。真正的 root 在**跑器/壳的选解释器口径**
  （在 `ops/`，本单禁改），产品/夹具层只能各自自举或让包不牵连可选依赖。
- **两条治标→治根**（本单都做了，且都是本仓既有口径）：
  1. 纯函数判据：包 `__init__` 懒加载（c8715eb）⇒ **一处覆盖全类**，不再拉 aiohttp；
  2. 真依赖判据：本体 `_bootstrap()` 自举到含依赖的解释器（本单 `multinode`，同 `pairing_test`/`e2e_test`）。
- **同类存量（只读清点，**不在本单 6 文件边界内**）**：`grep -rln "import aiohttp" gw/tests/*.py` 中
  仍无 `_bootstrap` 的 **90 个**文件；其中多数是设备门禁本体（由 `run_device_gates.sh` 在宿主以完整
  解释器跑，不暴露此红）或由壳以主仓口径跑的判据。**本单只修 story 点名的 `multinode`**；
  若要把「工位口径任意 `--root` 都跑得起来」设为硬口径，应在**跑器/壳层**统一选解释器（`ops/`，
  交 ops lane），而非逐文件打补丁——故本单不做 90 文件的扩散修。

## 4. 抖动记账（口径 `ops/state/sweep-*.json`）

本实例按文件名全扫 `state/sweep-*.json`，含这三道的扫描档**只有 2 个**：

| 扫档 | main | 靶 | handoff_signal | markdown_blocks | multinode_isolation |
|---|---|---|---|---|---|
| `nightly-20261201-111913` | `4d1fe25190` | gavin@m1/emulator-5554 | **passed 67.0s** | **passed 85.0s** | **passed 75.0s** |
| `nightly-20261203-094354` | `b76d7fdf24` | gavin@m1/emulator-5554 | **failed rc=97 83s** | **failed rc=97 86s** | **failed rc=97 116s** |

- 三道 `assert_lines_total=0`、证据行同是 `!! env: app never linked in 40s` … `refusing to keep going`
  ⇒ **本体根本没跑**，是 `env_repair` 40s 内 app 没连上 staging 的**环境级联**（同档 `e2e_test` /
  `message_format_test` 同证据）。1 红 1 绿 ⇒ 不判「同码稳定红」。
- `multinode` 24h 窗口内的绿读数：本实例当堂两条（`20261203-145517-ac85` / `20261203-145729-cc48`，
  主仓口径 `a=424242 b=None`）+ 一条 `--root` 工位绿（`20261203-145711-385b`）—— 均有 run id。
- 注：`gate_logs/nightly-20261203-094354/*.log` 的 APK 行写 `main=2585dc9`，与 json 的
  `main_sha=b76d7fdf24` 不一致 —— 属该轮扫身份中途漂移，不据此改判（同首实例 §3 注）。

## 5. 改了哪些文件 / 提交

- **改** `gw/tests/multinode_isolation_test.py`（+53/-2）：`:29-66` 新增 `_deps_ok()` / `_bootstrap()`，
  `:68` 调用 `_bootstrap()`，`:70-71` `import aiohttp` / `import devhost` 移到自举之后（加 `# noqa: E402`），
  新增 `import os` / `import subprocess`（`:14-15`）。**未改任何断言 / 阈值 / 输入 / 期望值 / 判据壳。**
- **新增** `gw/tests/M-830-second-instance-20261203.md`（本报告）。
- 未动 `ops/`（禁改）、`macos/`（禁改）、`app/`；未动首实例 `gw/tests/M-830-20261203.md`
  的文件内容（但本实例 `git commit` 会把它一并入库——首实例已 `git add`，见 §6）。
- 未 `git add -A`（防工位误带并发实例的 `M-805/808/.../829-second-instance-*.md`）。

## 6. 未验证 / 边界（状态，非故障）

- **`multinode` 五条断言的逐条 PASS 原文**：本实例拿到的是 gate 壳尾读数 `a=424242 b=None`（= 第 4 条
  读游标断言的 `a_row/b_row` 值，全绿才会打印到末尾）；**逐行 PASS 文本未单独取**（run 日志在宿主
  `hlopstate/runs/`，沙箱不挂载）。按壳语义 `fails` 由输出 `N/…` 末行解析，`a=424242 b=None` 即全绿。
- **sweep rc=97 的靶侧取证**（m1 上 `/tmp/emu.log`、当时 staging 网关）：**未测**（不登录靶、不重启服务）。
  定性依据 = 扫描证据行 + 同档 rc=97 成群 + `assert_lines_total=0`。
- **同类 90 文件的全量自举**：**未做**（超 6 文件上限、且 root 在 `ops/` 跑器层）；
  交协调者/ops lane 定夺（§3）。
- 未发版 / 未整轮设备扫 / 未 `git push` / 未重启服务 / 未发真实会话消息 / 未读或打印任何密钥类文件、
  未打印网关 env 值。

BLOCKED: 无。本实例已跑通 story 的 `verify_cmd`（`20261203-145729-cc48` green，三道全 ok）；
`multinode` 的工位口径红**已用同族解释器自举修复**（`--root` 复跑 `20261203-145711-385b` green），
判据未放宽。唯一残余是**同类存量扩散**（90 文件、root 在 `ops/`），已如实登记交协调者，不属本单。

> **与首实例的差异（如实分列，不沿用其措辞）**：首实例 §2.3 判 `multinode` 红「无产品缺陷可改、
> 本单不做」——本实例**证否并已修**（§2.3）；首实例 §5 记其沙箱无 `~/.hermes/hlopd` 写令牌、
> `verify_cmd` 未测——本实例沙箱**有**令牌，`verify_cmd` 当堂绿（§1.3）。以本实例实测为准。
