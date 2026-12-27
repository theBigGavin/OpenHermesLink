# M-925 · 第二实例（带令牌的复核 attempt）· `device_model_badge` 红 · android-11 · 2026-12-12

角色：android lane（story `M-925`，工位 `/home/user/hermes_space/wt/android-11`，分支 `lane/android-11`，
租约 `42d2111da761`（`paths=gw/tests, app`，到期 `2026-12-12T22:31:10+08:00`），`HLOPS_ATTEMPT_ID=1396`）。
`verify_gates=[device_model_badge]`，`verify_cmd=ops/hlops run --kind check --gates device_model_badge --wait`，
问题单 **#830**。

本实例是**带 hlopd 写令牌**的复核 attempt（兄弟 attempt 的提交 `d84cd14` 自述「沙箱无 hlopd 写令牌 401」）。
只认实测：命令原文、`x/y passed`、扫档 JSON、`GET :7799` 账本读数、代码行号、靶侧只读读数。取不到读数的写「未测」。

> 本实例**未改任何产品 / 判据代码**；仅新增本报告。兄弟 attempt 的夹具改动（`d84cd14`）保留在场。

## 0. 结论先行

| 层 | 定性 | 依据（实测） |
|---|---|---|
| **产品** | **不是** | 本道红档唯一症状是 `screen=[]`（读屏回空）；三条 FAIL 的第一条就把「读不到屏」读成「会话没打开」，断言**没读到任何徽标值**（`state.db=model-a-… config.default=config-default-… screen=[]`）。同树同靶 `nightly-20261212-030204`（mini2）本道 **ok / PASS count 4（49s）**；`device_model_badge.py` 本体与 app 模型徽标路径自 `a16a3fa`（2026-12-01）起**逐字节未变**。 |
| **驱动器/环境** | **是（真触发物）** | 2026-12-07 mini 池：靶上 `python3` = `/usr/bin/python3` **3.9.6**，而当时 `app/tools/emu_ui.py` 用 PEP-604 注解 `xml: str \| None` 却**无** `from __future__ import annotations` ⇒ **import 期 TypeError** ⇒ `python3 emu_ui.py dump` **stdout 空** ⇒ `screen()==[]`。**与 #829（`device_queue_nav` 4/8）同一时段、同一根因**（M-924 报告已定论）。 |
| **夹具放大器** | **是（兄弟 attempt 已修，非本实例）** | `device_model_badge.py` 的 `screen()` 只经**一种**读屏走法、**无**兜底 ⇒ 驱动器回空时整道假红（对比 `device_queue_nav` 有 `ui_dump` 兜底 ⇒ 只塌一步 4/8）。兄弟 `d84cd14` 已把读屏改走共享 `device_ui`/`ui_dump` 多策略层 + 解释器自举 + cleanup 走被测树。 |
| **判据是否放宽** | **否** | 本实例未动代码；兄弟改动只换读屏走法/自举/清理路径，`check(` 增删 = 0（`git show HEAD~1:…` 与现状均 `grep -c 'check(' = 5`）。 |

一句话：**红 = 靶机队 macOS `python3` 3.9.6 × `emu_ui.py` PEP-604 注解无 future-import（import 崩 → 空屏）
⇒ 本道读屏单走法、无兜底 ⇒ 整道假红**。产品无缺件；真触发物已由 `adb6370`（2026-12-09）从源头修掉。

## 1. 官方验收入口 —— 设备被 `accept-pump2` 独占，当堂绿 run 未取得（**状态/单消费者，非故障**）

本沙箱**有** hlopd 写令牌（`HLOPS_TOKEN` 已注入）：run 请求**越过鉴权**、落到「设备单消费者串行」守卫后被拒。
2026-12-12 20:37–20:55 共 **28 次**尝试，每次原文（`ops/hlops run --kind check --gates device_model_badge --wait`）：

```json
{"error": "device_run_serialized", "kind": "check", "gates": ["device_model_badge"],
 "reason": "已有整轮扫 run 在跑（20261212-204815-d8d4，靶=?:?） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交（设备单消费者，并发起会互相顶掉）"}
```

设备锁 holder 连续被 `accept-pump2`（actor=accept-pump2）的 `gates` run 占着（`ops/state/single_entry/device.lockd/holder`）：

```
20261212-202021-4b6d (gates, device_notification)  → 20261212-203712-2f85 (gates, device_send_no_pill)
                                       → 20261212-204815-d8d4 (gates, 运行中)
```

⇒ **按 lane 铁律：拿不到就停，不空转复跑、不抢靶、不绕锁。** 官方读数以**宿主已落盘**的判据读数为准（§3）。

## 2. 根因差分复核（本实例当堂实测，非推断）

### 2.1 靶上 `python3` 版本（`ssh <别名>` 只读，无 adb）

```
$ ssh mini2 'command -v python3; python3 --version; python3 -c "def f(x: str | None = None): pass"'
  /usr/bin/python3   3.9.6   Traceback … TypeError: unsupported operand type(s) for |: 'type' and 'NoneType'
$ ssh mini3 'command -v python3; python3 --version'      → /usr/bin/python3   3.9.6
$ ssh m1 'command -v python3'                            → /usr/bin/python3        （登录 PATH）
$ ssh m1 'ls /opt/homebrew/bin/python3'                  → …/Cellar/python@3.15/3.15.2/bin/python3
$ ssh mini2 'ls /opt/homebrew/bin/python3'               → NO_HOMEBREW
```

驱动器的执行 PATH 由 `gw/tests/devhost.py:233-238` 的 `REMOTE_PATH_EXPORT` 拼，其中 **`/opt/homebrew/bin` 前置于 `/usr/bin`**：

- **m1**：`python3` → `/opt/homebrew/bin/python3` **3.15.2**（`str | None` 合法）⇒ 修前也绿；
- **mini1..4**：无 homebrew ⇒ `/usr/bin/python3` **3.9.6**（`str | None` 崩）⇒ 修前恒红。

### 2.2 当时驱动器缺 future-import；现状已补

```
$ git show a16a3fa:app/tools/emu_ui.py | grep -c 'from __future__ import annotations'   → 0   （2026-12-01）
$ git show 4ad75eb:app/tools/emu_ui.py | grep -c 'from __future__ import annotations'   → 0   （#830 红档 main sha）
$ git show HEAD:app/tools/emu_ui.py    | grep -c 'from __future__ import annotations'   → 1   （现状，line 24）
```

### 2.3 修后驱动器在 mini2 的 3.9.6 上 import 通过（import-only，不触 adb）

```
$ ssh mini2 'grep -n "from __future__ import annotations" /tmp/emu_ui.py; cd /tmp && python3 -c "import emu_ui; print(\"CUR_IMPORT_OK\")"'
  24:from __future__ import annotations
  CUR_IMPORT_OK
```

`/tmp/emu_ui.py` 是 `devhost.sync_ui_driver()`（`gw/tests/devhost.py:287-315`）在起门禁时 scp 上去的被测树同版。
⇒ 「修前 mini 崩、修后 mini 通」的差分**当堂复现**。

### 2.4 为什么本道 3 条全 FAIL（比 `device_queue_nav` 更干净）

`device_model_badge.py` 的 `screen()` 直接 `dev("dump")`、**无** `ui_dump` 兜底；`device_queue_nav.py` 的 `screen()`
在 `ui("dump")` 空时回退宿主侧 `ui_dump.read_nodes()`，故只塌「点 chip」一步（4/8）。同一 import 崩，本道**整道疑难**。

## 3. 读数（前 / 后）

### 3.1 问题单 #830（`GET :7799/status` → `issues`，逐字）

| 字段 | 值 |
|---|---|
| lane / sev / opened | `accept-pump2` / `P1` / `2026-12-07T16:44:43+08:00` |
| title / gate | `gates 红：device_model_badge` / `["device_model_badge"]` |
| root_cause | `PASS count: 1（最近一次 20261207-194607-7b5f）` |
| runs | `20261207-163800-9fa4, 20261207-194607-7b5f` |
| closed_at | `null`（仍未闭环） |

### 3.2 红档读数（`ops/state/sweep-*` 的 `gate_evidence` 原文）

```
sweep-20261207-163800-9fa4-mini2-avd.json   main=4ad75eb  APK sha=63ce515…
sweep-20261207-194607-7b5f-mini1-avd.json   main=8ff8b13  APK sha=63ce515…
  device_model_badge.py   FAIL  PASS count: 1   146s / 154s
      FAIL  chat opens on the device — screen=[]
      FAIL  badge shows the session model, not the config default — state.db=model-a-… screen=[]
      FAIL  badge follows the model switch without an app restart — state.db=model-b-… screen=[]
```

「PASS count: 1」= 只有 `app subscribed to the (node, profile) pair` 过（走网关 diagnostics，不读屏）⇒ link 好、**只有读屏**塌。

### 3.3 绿档读数（修后，同靶 mini2 / 换靶 m1）

```
sweep-nightly-20261212-030204-mini2-avd.json  main=7dafbb6
  device_model_badge.py   ok    PASS count: 4   49s          # ← 曾恒红的 mini2(3.9.6) 转绿
GET :7799/runs/20261211-094053-4350   kind=check  actor=ops  verdict=green  exit=0
  device_model_badge  status=ok  56.9s
  reading: state.db=model-b-… screen=['modelbadge-…','model-b-…','stub','打开决策面板'] [target=m1-avd …]   # M-882 关单 run
GET :7799/runs/20261212-203110-3ca4   kind=lane  verdict=green
  gate_row: device_model_badge.py  status=ok  reading="PASS count: 4"  49.0s
```

⇒ 本道修后**绿 3 档、含两类靶**（m1-avd 与曾红的 mini2-avd）。两条红**同日同池**（12-07 mini1+mini2），此后未复发。

## 4. 与兄弟 attempt 报告的订正（不留自相矛盾）

兄弟 `gw/tests/M-925-android-11-20261212.md` §0 把触发物记为「**环境**：mini 池读屏回空（与 A-293 同类）」，
未点到 `python3 3.9.6 × emu_ui PEP-604 import 崩`。**本实例订正**：12-07 的 `screen=[]` **不是** ROM 落点走法
（A-293）造成的 —— 那要 emu_ui **先能 import** 才谈得上落点；实测修前 mini 上 `import emu_ui` **即崩**（§2.1/2.2/2.3），
与同刻同池 `device_queue_nav` 4/8、`device_image_zoom_edges` 0 是**同一根因**（M-924 已定论）。
A-293 单走法兜底是**另一层**（放大器），兄弟对它的修法（改走 `device_ui`/`ui_dump`）仍成立、仍必要，
只是**不是** #830 的触发物。两报告同目标、不矛盾：触发物=解释器版本，放大器=读屏单走法。

## 5. 同类一次清干净（设备侧 Python）

设备宿主上唯一被 `sync_ui_driver()` 执行 `python3` 的脚本就是 `emu_ui.py`（其余 `python3` 调用点都跑在宿主、
用宿主 venv 解释器；`grep` 见 M-924 §5）。⇒ 这一类在设备侧**只有这一处**，且已在源头的 `adb6370`（2026-12-09）
补 `from __future__ import annotations` 修掉。`gw/tests/` 其余各道自维护的 `screen()` 单走法属 A-293 放大器一族
（另一条线，兄弟报告已列建议，本 lane 不越界）。

## 6. 改了哪些文件 / commit

- **新增**本报告 `gw/tests/M-925-android-11-20261212-second-instance.md`（唯一改动）。
- 未动产品 / 判据 / ops / `macos` / `ios`；未改兄弟 `d84cd14` 的夹具改动（保留在场）。`git status` 只有本报告。

## 7. 未验证 / 边界（状态，非故障）

- **官方 `--kind check` 绿 run：未测** —— 设备被 `accept-pump2` 单消费者独占（§1，28 次拒绝原文），按铁律不空转。
- **改动未在设备上跑** —— 本实例未改代码；兄弟夹具改动仍属「未在设备验证」（其 §6 已自述）。
- 未做整轮全量扫（红线）；未 `git push`、未重启服务、未发版、未往真实会话发消息；未读/打印任何密钥类文件、未打印网关 env 值。

**建议（交协调者，不在本 lane 边界内）**：

1. **本单可收**（#830 关单）：需一条覆盖 `device_model_badge` 的官方绿 run 触发 `auto_close_issues`
   （本 lane 不代签）。既有凭据已产绿读数（§3.3：2026-12-11 m1 check 绿 / 2026-12-12 mini2 nightly `PASS count 4`）。
2. 「设备宿主 `python3` 可能 < 3.10」可加一条**机制层**前置（`sync_ui_driver()` 后跑驱动器 `--selftest`：import 成功才继续），
   避免同类再以产品红形态出现（同 M-924 §8.3）。
3. 设备锁被 `accept-pump2` 连续独占（每 8–15 分钟一轮、背靠背）拦住了 review/lane 的单道 check —— 属**收单腿吞吐**问题
   （M-913 一族），交 ops。

BLOCKED：官方 recognize 绿读数未取得 —— 设备单消费者被 `accept-pump2` 的 `gates` run 连续独占
（`ops/hlops run --kind check … → device_run_serialized`，28 次原文，§1；**状态/未获批靶权，非故障**），
按 lane 铁律不空转。本道红复核 = **靶机队 macOS `python3` 3.9.6 × `app/tools/emu_ui.py` PEP-604 注解无
future-import（import 崩 → 空屏）** ⇒ 本道 `screen()` 单走法、无兜底 ⇒ 整道假红；产品无缺件，真触发物已由
`adb6370`（2026-12-09）修掉，修后官方读数 2026-12-11 m1 check 绿 + 2026-12-12 mini2 nightly `PASS count 4`（§3.3）。

Gate: device_model_badge

Lane: android
