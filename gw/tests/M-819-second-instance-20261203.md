# M-819 · 第二实例独立复核：pairing_test · 2026-12-03

角色：android lane（story M-819，判别 `verify_gates=pairing_test`，工位 `wt/android-4`，分支 `lane/android`）。

本实例与并发实例**同工位**：开工时 HEAD=`9439a04`；运行中 HEAD 被另一实例推进到
`9911a69`（"pairing_test 的 Store import 改走被测树；M-819…"，09:47:07），它并交了
`gw/tests/M-819-20261203.md`。**那一条报告把官方绿读数记成 BLOCKED（401）**；本实例环境
**有** `HLOPS_TOKEN`，因此把当堂绿读数补上，并发现前一实例漏掉的**第二层根因**（解释器）。

本报告只认实测：命令输出、`run id`、`gate_logs` 原文、代码行号。

## 0. 结论先行

| 层 | 定性 | 依据（实测） |
|---|---|---|
| **环境** | **是（链 hold 红的主因）** | 红档 `ops/state/sweep-20261203-090610.json`：`pairing_test.py` `status=failed rc=97 seconds=106 assert_lines_total=0`。`gate_logs/20261203-090610/pairing_test.py.log`（12 行）里**没有任何门禁自己的 PASS/FAIL**，只有 `!! env: app never linked in 40s` + `!! refusing to keep going`——红在门禁**之前**的 `env_repair`（`run_device_gates.sh:420-474,520-525`）。同 sweep 前 11 道全绿；前一轮 `sweep-20261203-081104` 同靶同串号同一道 **P/74s**。 |
| **夹具（第 1 层）** | **是（同类，前一实例已清）** | `gw/tests/pairing_test.py` `main()` 里写死主仓 `sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")`（M-805/811/812/813/816/817/818 同族）。前一实例 `9911a69` 已改为被测树 `str(Path(__file__).resolve().parent.parent)`。 |
| **夹具（第 2 层）** | **是（本实例新发现，已清）** | 仅改路径**不足以**让工位态判据变绿：工位无 `.venv`，`ops/checks/pairing_test.sh:6` 回退 `command -v python3`，该解释器**没有 aiohttp**，`from hermeslink_gateway.store import Store` 触发包 `__init__` → `app.py:49 import aiohttp` → `ModuleNotFoundError`。已加 `_bootstrap()`（与 `e2e_test.py` 同法）。 |
| **产品** | **不是** | 12 道里 11 道全绿；唯一红在门禁自身执行之前的 `env_repair`；区间 `2d11176bbf→b76d7fdf24` 无 `app/` 改动。 |

**判据未放宽**：未改任何断言 / 阈值 / 观察窗 / `env_repair` 40s 窗口 / smoke 名单。只改了导入
来源与新增一段解释器自举。

## 1. 复现与当堂读数（本实例实跑，`ops/hlops run --kind check --gates pairing_test`）

| # | 命令（root） | run id | verdict | 读数 | 秒 |
|---|---|---|---|---|---|
| 红 | `--root <工位>`（改路径前 + debug 插桩） | `20261203-094122-fb4c` | **red** | `404` | 0.6 |
| 红 | 同上 | `20261203-094358-f852` | **red** | `404` | 0.4 |
| 绿 | `--root <工位>`（加 `_bootstrap()` 后） | `20261203-094812-e12e` | **green** | `[404, 404, 404, 429, 429, 429]` | 2.8 |
| 绿 | 无 `--root`（主仓，官方 verify 原样） | `20261203-094501-f20c` | **green** | `[404, 404, 404, 429, 429, 429]` | 46.5 |

- 绿读数 `[404, 404, 404, 429, 429, 429]` 是本体第 10 条 `check("guessing is rate-limited", …)`
  的 detail（`pairing_test.py:171`）：6 次错码里前 3 次 404、后 3 次 429 ⇒ **全部 10 条 check 通过**。
- `20261203-093848-7ba9`（09:38:48，无 `--root`）也是 green（同读数），是链/调度侧的基线绿。

## 2. 第 2 层根因：工位无 `.venv` → 回退解释器缺 aiohttp（贴证据）

`ops/checks/pairing_test.sh:5-7`：
```bash
WT="${WT:-${HL_RUN_ROOT:-$HOME/hermes_space/hermeslink}}"
PY="$WT/.venv/bin/python"; [ -x "$PY" ] || PY="$(command -v python3)"
BODY="$WT/gw/tests/pairing_test.py"
```
工位 `wt/android-4` 实测无 `.venv`（`ls -la .venv` → `No such file or directory`），于是回退到宿主
`command -v python3`（无 aiohttp）。插桩本体后抓到的原始栈（debug 版行号）：

```
EXC Traceback (most recent call last):
  File "…/wt/android-4/gw/tests/pairing_test.py", line 119, in _main
    from hermeslink_gateway.store import Store
  File "…/wt/android-4/gw/hermeslink_gateway/__init__.py", line 3, in <module>
    from .app import PROTOCOL_VERSION, Gateway, create_app
  File "…/wt/android-4/gw/hermeslink_gateway/app.py", line 49, in <module>
    import aiohttp
ModuleNotFoundError: No module named 'aiohttp'
```

- 插桩同时证明：前 7 条 check **全 PASS**（含 `minting… 401`、`a code is minted 200 8W25YR`、
  `redeem 200 token MISMATCH`、两次 `404`），失败**只**发生在 DB 段导入。所以工位红**不是**产品红、
  也不是断言红——是启动解释器缺依赖。
- 复现红读数 `404` 的由来：hlopd 对 check 取「最后一条 PASS/FAIL 的 detail」；崩溃发生在
  `_main` 中部，最后一条 PASS 是 `the same code cannot be used twice — 404`（`pairing_test.py:169`）。

## 3. 修复（`gw/tests/pairing_test.py`，断言一字未改）

- 新增依赖自举 `_bootstrap()`（`:36-73`，调用在 `:76`）：当前解释器 `import aiohttp, asyncpg`
  失败时，按「被测树 `.venv` → 完整检出 `~/hermes_space/hermeslink/.venv`」顺序 re-exec 到能导入
  全链的解释器；`HERMESLINK_PAIRING_BOOTSTRAPPED=1` 防循环。与 `e2e_test.py:61-94`（M-786）同一
  类/同一法（它注释里点的就是「lane worktree 的 venv 缺依赖 + 壳恒取树内 venv」这一根因）。
- `GW = REPO / "gw"`（`:29`）单一真源；DB 段 `sys.path.insert(0, str(GW))`（`main()` 内）。
- **不碰** `ops/`（壳在禁改区）、不碰 `env_repair` 窗口、不碰 `SMOKE_GATES`。

离线：`python3 -c "import ast; ast.parse(...)"` → `ok`；`Path(__file__).resolve().parent.parent`
→ 工位 `gw`，`gw/hermeslink_gateway/store.py` 存在。

## 4. 同类清点（一次清干净 vs 边界）

- **配对家族**：`grep 'sys.path.insert(0, "/home/user' gw/tests/pairing_*.py device_pairing*.py test_pairing_nav.py`
  → 0 命中（前一实例已清，本实例复核）。
- **解释器自举类**：现工位 `gw/tests/` 里直接 `import aiohttp` / `from hermeslink_gateway`
  且**无**自举的本体不止 pairing_test 一个（如 `chat_detail_test.py:30`、`history_paging_test.py:30`…）。
  这与本单 gate 无关、且清全会突破「最多改 6 个文件」，**本单边界内不动**；建议另立有界单按
  `_bootstrap()` 口径收口（与 M-801 §3 对「33 处主仓字面量」的处置同法）。

## 5. 抖动记账（口径 `ops/state/sweep-*.json`，P=passed / F=failed）

| 扫档 | main | pairing_test |
|---|---|---|
| `sweep-20261201-130603` | 182da96090 | P/58s |
| `sweep-20261201-190229` | a16a3fa149 | P/240s |
| `sweep-20261202-150122` | 985f1f8873 | P/127s |
| `sweep-20261203-001229` | fa859b735c | P/130s |
| `sweep-20261203-010851` | ec94ceaca0 | P/117s |
| `sweep-20261203-081104` | 2d11176bbf | P/74s |
| `sweep-20261203-090610` | b76d7fdf24 | **F/106s（rc=97，0 断言）** |

连续 6 次真跑全绿 → 1 次环境红（`env_repair` 40s 未 link）；`sweep-nightly-20261201-111913`
那轮是 `wedged/5s`（未真跑）。**1/8 环境红，非稳定产品红。**

## 6. 改了哪些文件 / 未验证

- **改** `gw/tests/pairing_test.py`（`:29` GW 单一真源、`:36-73` `_bootstrap()`、`:76` 调用）
- **新增** `gw/tests/M-819-second-instance-20261203.md`（本报告）
- 未动 `ops/`、`macos/`；未 `git add -A`；未夹带并发的 `M-805/808/809/810/816-second-instance-*.md`。
- **未测**：完整设备扫（lane 红线，不跑）；`env_repair` 那一次 40s 未 link 的设备侧细分
  （boot / dial / hello.ack 各自耗时）——需要跑器失败时落盘设备态，不是放宽窗口。

```
（无 BLOCKED：窄判据当堂绿读数已取得 —— `20261203-094812-e12e`（工位）与 `20261203-094501-f20c`（主仓））
```
