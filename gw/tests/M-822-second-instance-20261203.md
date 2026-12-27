# M-822 · 第二实例独立复核：pairing_test · 2026-12-03

角色：android lane（story M-822，`verify_gates=pairing_test`，工位 `wt/android-4`，分支 `lane/android`）。

本实例与并发实例**同工位同 story**：开工时 HEAD = `89b9d6adf834b1d8cc9fb3c544e5e9c7995a8a3b`；
运行中另一实例在 `0f758ce`（10:04:57）并入 `gw/tests/M-822-20261203.md`（其首实例报告）。
本实例随后误以同名文件覆盖（见 §6），已把首实例报告**按 `0f758ce` 还原**，本复核另立此文件。

首实例报告把官方绿读数记成 **BLOCKED（401，沙箱无写令牌）**；本实例环境**有** `HLOPS_TOKEN`
（`env | grep HLOPS` → `HLOPS_TOKEN=81394bdb…`、`HLOPS_ATTEMPT_ID=892`），因此把**当堂绿读数**补上，
并对首实例的逐条定性做独立复算。

本报告只认实测：`ops/hlops run` 的 run id、`sweep-*.json`、`gate_logs` 原文、代码行号。

## 0. 结论先行

| 层 | 定性 | 依据（实测） |
|---|---|---|
| **重复单** | **是（与 M-819 同红同 gate）** | 与首实例一致：本单唯一红档 `sweep-20261203-090610` 的 `pairing_test.py`，与 M-819 处理的是同一条；M-819 修复已在 HEAD `89b9d6a`（本实例复算，§2）。 |
| **环境** | **是（链 hold 红主因）** | `sweep-20261203-090610`：`failed rc=97 seconds=106 assert_lines_total=0`；`gate_logs/…/pairing_test.py.log`（12 行）**无任何门禁 PASS/FAIL**，只有 `!! env: app never linked in 40s` + `refusing to keep going`。`run_device_gates.sh` `env_repair()` `:469/472` → 主循环 `:520-525` `exit 97`。同 sweep 前 11 道全绿；前一轮 `sweep-20261203-081104` 同靶同串号同 gate **P/74s**（§4）。 |
| **夹具** | **已清（M-819，复核 0 可执行残留）** | pairing 家族 7 文件 `grep -rniE 'hermes_space/hermeslink'` 命中项逐条核 = 仅 docstring / 字符串 marker / 解释器兜底常量，**无可执行主仓 import 字面量**（§2）。 |
| **产品** | **不是** | 红在 gate 执行前；区间 `2d11176bbf→b76d7fdf24` 无 `app/`、无 `pairing_test.py` 改动（本实例 `git diff --name-only` 复核，§4）。 |
| **窄判据** | **当堂绿**（首实例未取得） | 官方口径 `ops/hlops run --kind check --gates pairing_test`：**4 连绿**（§1）。 |

**判据未放宽**：本实例未改任何断言 / 阈值 / 观察窗 / `env_repair` 40s 窗口 / `SMOKE_GATES` 名单，
也未改任何代码（修复已在 HEAD）。本实例只新增本报告 + 还原首实例报告。

## 1. 窄判据当堂读数（官方口径，本实例实跑）

| # | 命令 | run id | verdict | 读数（本体第 10 条 detail） | 秒 |
|---|---|---|---|---|---|
| 1 | `--root <工位>` | `20261203-100102-7c05` | **green** | `[404, 404, 404, 429, 429, 429]` | 2.0 |
| 2 | `--root <工位>` | `20261203-100300-6b21` | **green** | `[404, 404, 404, 429, 429, 429]` | 1.7 |
| 3 | `--root <工位>` | `20261203-100306-388a` | **green** | `[404, 404, 404, 429, 429, 429]` | 1.6 |
| 4 | 无 `--root`（主仓官方口径） | `20261203-100413-2138` | **green** | `[404, 404, 404, 429, 429, 429]` | 1.6 |

命令（本实例实测，`cd ~/hermes_space/hermeslink-infra`）：
```bash
HLOPS_LANE=android ops/hlops run --kind check --gates pairing_test \
    --root /home/user/hermes_space/wt/android-4 --wait
# → run 20261203-100102-7c05 已提交；verdict=green exit=0
#   pairing_test  ok  [404, 404, 404, 429, 429, 429]  2.0s
```
- 读数为本体第 10 条 `check("guessing is rate-limited", …)`（`pairing_test.py:171`）的 detail：
  6 次错码前 3 次 `404`、后 3 次 `429` ⇒ 限速生效；`10/10 passed`。
- 三次 `--root <工位>` 覆盖被测树本体；第 4 次无 `--root` 覆盖主仓官方口径。四次同读数 ⇒ 稳定。
- 按铁律：判据是绿、连跑 4 次只为记账稳定性，随后即停，不空转。

## 2. 夹具复核（M-819 已修，本实例独立复算）

`gw/tests/pairing_test.py`（HEAD `89b9d6a`）关键行（本实例 `grep -n` 实测）：
```
30: GW = REPO / "gw"
33: SRC_REPO = Path("/home/user/hermes_space/hermeslink")   # 仅 _bootstrap 解释器兜底，非 import
47: def _bootstrap(): …      # :63 for cand in (VENV_PY, SRC_REPO/".venv"/"bin"/"python")
76: _bootstrap()
152: sys.path.insert(0, str(GW))   # 旧字面量 "/home/user/hermes_space/hermeslink/gw" 已清
```

配对家族 7 文件（`pairing_test.py pairing_nav.py test_pairing_nav.py pairing_intent_coverage_test.py
pairing_audit_test.py device_pairing.py device_pairing_intent.py`）`grep -rniE 'hermes_space/hermeslink'`
命中项逐条定性：

| 命中 | 性质 |
|---|---|
| `pairing_test.py:13` / `pairing_audit_test.py:15` / `device_pairing.py:20,21` / `device_pairing_intent.py:17` | docstring 用法示例，不执行 |
| `pairing_test.py:33` | `_bootstrap()` 解释器**兜底**候选，不是 import 路径（设计内） |
| `pairing_intent_coverage_test.py:84` | 字符串 marker（搜索用），不是解释器引用 |

⇒ **配对家族的可执行主仓 import 字面量 = 0**（复核一致）。`python3 -m py_compile gw/tests/pairing_test.py`
→ `rc=0`（本实例实测）。

**同类（解释器）残留（本单边界外）**：本实例另查全树**解释器**写死主仓 venv 的：
`gw/tests/device_pairing_intent.py:114`（`py = "/home/user/hermes_space/hermeslink/.venv/bin/python"`）、
`gw/tests/record_gate.py:27`（`PYTHON = … or "/…/hermeslink/.venv/bin/python"`）。
这两处走**另一个 gate**（`device_pairing_intent`），且当前远端靶（`gavin@m1`）下
`device_pairing_intent.py:88` 早退返回 `78 UNCOVERED`（本轮 nightly 实测 `rc=78 uncovered`），
**到不了 `:114`**；按「不动本单边界外文件 / 最多改 6 文件」不碰，建议另立有界单收口
（与 M-819 §4 处置同法）。

## 3. 红档逐条定性（与首实例独立复算一致）

红档 `ops/state/sweep-20261203-090610.json`（`main=b76d7fdf24`）：
```
"pairing_test.py": {"status":"failed","rc":97,"seconds":106.0,"assert_lines_total":0, …}
```
`ops/state/gate_logs/20261203-090610/pairing_test.py.log`（12 行）关键行实录：
```
-- preheat: app linked in 15s, force-stopped --
   PASS  靶 App 指向非生产网关 — endpoint=https://staging.example.com
!! env: app never linked in 40s
!! the app could not be brought back to a configured, linked state before pairing_test.py
!! refusing to keep going: every later gate would red for this reason (see docs/DEVICE-GATES.md)
```
- `rc=97`、`assert_lines_total=0` ⇒ 红在 `env_repair`（gate 本体一次没跑），**非断言红、非产品红**。
- `env_repair` 出处：`gw/tests/run_device_gates.sh:420-474`（40s 等 `linked (hello.ack)`，`:458-465`），
  等不到 `:469` 打印 + `:472 SystemExit(1)` → 主循环 `:520-525` 转 `exit 97`。
- **同窗邻居反证**：`sweep-20261203-090610` 12 道里前 11 道全绿（`device_pairing 211s`/`e2e_test 90s` …），
  只有最后一道红。
- **区间零产品改动**（本实例 `git diff --name-only 2d11176bbf b76d7fdf24` 复核）：
  10 文件全部 `gw/tests/`（6 个前序门禁夹具 + 4 个 M-817/M-818 报告），`app/` 命中 **0**、
  `pairing_test` 命中 **0**。

## 4. 抖动记账（本实例独立回读 `ops/state/sweep-*.json`）

| 扫档 | main | 靶 | pairing_test |
|---|---|---|---|
| `sweep-nightly-20261201-111913` | 4d1fe25190 | gavin@m1 | wedged/5s（未真跑） |
| `sweep-20261201-130603` | 182da96090 | gavin@m1 | P/58s |
| `sweep-20261201-190229` | a16a3fa149 | gavin@m1 | P/240s |
| `sweep-20261202-150122` | 985f1f8873 | gavin@m1 | P/127s |
| `sweep-20261203-001229` | fa859b735c | gavin@m1 | P/130s |
| `sweep-20261203-010851` | ec94ceaca0 | gavin@m1 | P/117s |
| `sweep-20261203-081104` | 2d11176bbf | gavin@m1 | **P/74s（rc=0，1 断言）** |
| `sweep-20261203-090610` | b76d7fdf24 | gavin@m1 | **F/106s（rc=97，0 断言）= 本单红档** |

- **连续 6 次真跑全绿 → 1 次环境红（1/8，含 wedged 档则 1/7 真跑）**；同靶同串号，区间无产品改动。
- 本轮新档 `sweep-nightly-20261203-094354`（10:00:56 时 updated）跑了 6 道（`device_first_run`…
  `device_gw_restart`），**尚未跑到 `pairing_test`**（该档 smoke 列表里它在末段）；截至本报告无新增红。
- 判据侧稳定性：本实例 4 连绿、逐次同读数（§1），耗时 1.6–2.0s。

## 5. 本单是否需改代码

**否**。M-819 已把 pairing_test 的夹具问题（主仓字面量 + 解释器自举）清干净（§2，HEAD 复核 0 残留）；
链 hold 红是**环境**（`env_repair` 40s 未 link，§3），在 lane 写权内**不可修**
（不碰设备 / 不重启服务 / 不放宽窗口）。⇒ 本单交付 = 复核报告，无代码改动。

## 6. 改了哪些文件（含覆盖还原留痕）

- **还原** `gw/tests/M-822-20261203.md` = 首实例 `0f758ce`（10:04:57）版本。
  **覆盖事故留痕**：本实例先以同名文件写入本复核内容并提交 `9a9c9c1`（10:05:28），
  当时未察觉并发实例已在 `0f758ce` 落同名报告 → `9a9c9c1` 把首实例报告覆盖了。
  发现后 `git checkout 0f758ce -- gw/tests/M-822-20261203.md` 还原，本复核另立本文件（不争改）。
- **新增** `gw/tests/M-822-second-instance-20261203.md`（本报告）。
- 未改任何代码 / 断言 / 阈值 / 观察窗；未动 `ops/`（禁改）、`macos/`（禁改）；未 `git add -A`；
  未夹带并发实例的 `M-805/808/809/810/816-second-instance-*.md`（工位既有未跟踪文件，非本单产物）。

## 7. 未验证 / 边界（状态，非故障）

- **`env_repair` 那一次 40s 未 link 的设备侧细分**（boot / dial / hello.ack 各耗时）：**未测** ——
  需跑器失败时落盘设备态（红档 `log tail` 已给线索：App 起来、`dialing … attempt 2`、未握手），
  不是放宽窗口能解决的事。
- **`device_pairing_intent.py:114` / `record_gate.py:27` 同类字面量修复**：**未做**（本单边界外，§2）。
- **完整设备扫**：未跑（lane 红线，只在发版前跑一次）。
- 未发版 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥类文件、未打印网关 env 值。

BLOCKED: 无。窄判据当堂绿读数**已取得**（首实例 §4.1 的 401 是缺写令牌的**状态**，本实例有
`HLOPS_TOKEN`）：`20261203-100102-7c05` / `20261203-100300-6b21` / `20261203-100306-388a`
（工位 `--root`）+ `20261203-100413-2138`（主仓官方口径），逐次 `verdict=green`、
`[404,404,404,429,429,429]`、10/10 条 check 通过。首实例的逐条定性（重复单 / 环境 `env_repair`
`rc=97/106s/0 断言` / 夹具已在 HEAD 清 / 产品无缺件）本实例独立复算一致。本单无需再改代码。
