# M-818 · 第二实例独立复核（并发重复派单）· 2026-12-03

角色：android lane **第二实例**（story M-818，工位 `wt/android-4`，分支 `lane/android`）。
本工位在同一时段被**另一个 M-818 实例**驱动（与 M-803/804/805/808/809/810/813/814/815/816/817
记录的「并发重复实例」同现象）。本实例**未改任何代码 / 判据 / 断言 / 阈值 / 观察窗**，只做独立复核。

## 0. 结论先行

- 首实例已在本工位产出（本实例观察时处于 `git status` staged，未提交）：
  * **改** 5 个 `device_*` 本体的 Store import —— 写死主仓字面量 `/home/user/hermes_space/hermeslink/gw`
    改为被测树 `str(Path(__file__).resolve().parent.parent)`（`device_tall_bubble.py:37,193`、
    `device_typewriter.py:93`、`device_typing_under_load.py:100`、`device_unread_pill.py:260`、
    `device_withdraw_image.py:359`）。断言 / 阈值 / 观察窗**一字未改**。
  * **新增** `gw/tests/M-818-20261203.md`（首实例报告，`:1-152`）。
- 本实例逐条复算：**与首实例一致**（§1.3–§1.5）。两处按**实测**细化（不沿用首实例措辞）：
  1. 本沙箱**有** `HLOPS_TOKEN`（`env | grep -c HLOPS_TOKEN` = 2；`HLOPS_ATTEMPT_ID` 也在）——
     设备门禁当堂读数是 **`device_run_serialized`**（设备被 `role=manual` 全量扫 `20261203-081104`
     单消费者占用），**不是**首实例 §2 的 `401`。两者都是**状态**、非门禁红 / 非产品故障。
  2. 非设备门禁 `app_fanout_backpressure_test` 本实例**拿到了当堂红读数**（run `20261203-082816-0fee`，
     `FAIL … fails=1 0.2s`）：原因是沙箱工位**无 `.venv`**、check 壳回落 `python3`（无 `aiohttp`）
     → `ModuleNotFoundError`。这是**解释器/工具层**的红（`ops/checks/app_fanout_backpressure_test.sh`
     的解释器选择，属 `ops/` 禁改面），**不是** 12-03 夜间扫那道 `F/9s`，也**不是**产品红。
- 红定性（同意首实例）：**环境（主因）+ 夹具字面量（同类，已清，非本轮触发器）**；产品链路无缺件。
- 官方窄判据**当堂绿读数未测**：设备单消费者被在跑的全量扫占用（§1.1）。按 lane 铁律不抢靶、
  不绕锁、不空转复跑。

## 1. 独立复核（只认实测）

### 1.1 设备门禁当堂 verify：`device_run_serialized`（本沙箱有令）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    timeout 120 ops/hlops run --kind check --gates device_tall_bubble \
    --root /home/user/hermes_space/wt/android-4 --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_tall_bubble"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，
            拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交（设备单消费者，并发起会互相顶掉）..."}
```

- 占用者（只读，本实例实测）`ops/state/device_single_consumer.lock` =
  `sweep:20261203-081104 role=manual runid=20261203-081104 pid=831170 at=2026-12-03T08:11:04+08:00`。
- **与首实例读数的差异（如实分列）**：首实例沙箱无 `HLOPS_TOKEN`（`/runs` 恒 401）；本沙箱
  `env | grep -c HLOPS_TOKEN` = **2**（`HLOPS_TOKEN` / `HLOPS_TOKEN_FILE`），另有 `HLOPS_ATTEMPT_ID`。
  `hlopd` 的 `POST /runs` **先**核令牌（无令即 401），设备单消费者守卫在**其后** —— 本沙箱带令，
  故走到守卫并得到 `device_run_serialized`。两者都是**状态**，不是门禁红。
- 读接口正常（无 401）：`GET :7799/health` → `{"ok": true}`；`:7799/status` 通，本 lane 租约在
  （`lane=android story=M-818 worktree=/home/user/hermes_space/wt/android-4`，`M-818` lane run
  `running`，起 `2026-12-03T08:26:45`）。

### 1.2 非设备门禁当堂 verify：`app_fanout_backpressure_test` = 解释器层红（非产品）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    timeout 300 ops/hlops run --kind check --gates app_fanout_backpressure_test \
    --root /home/user/hermes_space/wt/android-4 --wait
run 20261203-082816-0fee 已提交（判定由 hlopd 写）
verdict=red exit=1 ...
  app_fanout_backpressure_test               FAIL       fails=1  0.2s
```

- 直接复现根因（0.2s = import 期即失败）：
  ```bash
  $ cd ~/hermes/hermes_space/wt/android-4 && python3 gw/tests/app_fanout_backpressure_test.py
  ModuleNotFoundError: No module named 'aiohttp'
  $ ls .venv  → 不存在；for p in python3 .../tools/python-3.14.9/bin/python3; do … import aiohttp; done
  → 均 ModuleNotFoundError
  ```
- check 壳 `ops/checks/app_fanout_backpressure_test.sh:20` 取 `PY="$WT/.venv/bin/python"`，工位无
  `.venv` → 回落 `command -v python3`（无 `aiohttp`）⇒ 本体 import 即败。**这是工具层（解释器选择）
  的红**；`ops/` 属禁改面，本 lane 只记录。**不是**产品红、也**不是** 12-03 夜间扫那道 `F/9s`
  （夜间扫走 `gw/tests/run_device_gates.sh`，用主仓 `.venv`，有 `aiohttp`）。

### 1.3 本体离线自检（本实例复跑）

```bash
$ PY=/home/user/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3
$ for f in device_tall_bubble device_typewriter device_typing_under_load device_unread_pill \
           device_withdraw_image; do $PY -m py_compile gw/tests/$f.py; done
5/5 rc=0
$ # 路径解析：str(Path(__file__).resolve().parent.parent) == 工位 gw/
device_tall_bubble: gw=…/wt/android-4/gw match=True store=True
device_typewriter: gw=…/wt/android-4/gw match=True store=True
device_typing_under_load: gw=…/wt/android-4/gw match=True store=True
device_unread_pill: gw=…/wt/android-4/gw match=True store=True
device_withdraw_image: gw=…/wt/android-4/gw match=True store=True
$ grep -c 'sys.path.insert(0, "/home/user' <5 本体>   → 0 0 0 0 0
$ git diff --cached --stat
 6 files changed, 178 insertions(+), 5 deletions(-)   # 5 本体 + 首实例报告
```

⇒ 选路正确：改后指向**被测树**的 `gw/`（`hermeslink_gateway/store.py` 真在），主仓态下
`parent.parent` 与原字面量等值 ⇒ 行为不变。

### 1.4 同轮同字面量**全绿**（复算，证明夹具字面量非触发器）

12-03 `nightly-20261203-033003` 同轮、写死同一 `/home/user/hermes_space/hermeslink/gw`
字面量、且**全绿**的门禁（本实例用 `grep -c 'hermes_space/hermeslink/gw'` 逐条确认本体确带字面量）：

| gate | 读数（12-03） | 本体命中字面量 |
|---|---|---|
| `device_follow_anchor` | P/129s（06:09:17） | 1 |
| `device_image_viewer` | P/113s（06:23:14） | 1 |
| `device_keyboard_scroll` | P/158s（06:27:07） | 1 |
| `device_links` | P/172s（06:29:52） | 1 |
| `device_model_badge` | P/155s（06:44:11） | 2 |
| `device_receipts` | P/184s（07:16:26） | 1 |
| `device_remote_input` | P/295s（07:25:18） | 1 |

⇒ 同靶同刻同字面量，绿红不一；字面量在扫的命名空间里可解析（扫从主仓跑，字面量==主仓），
不构成本轮红。

### 1.5 产品侧旁证（区间零相关改动）—— 一处对首实例的细化

```bash
$ git log --oneline --since='2026-12-01 00:00' -- app/ | wc -l   → 6
```
首实例 §1 写「5 个提交」；本实例按 `--since=2026-12-01 00:00` 复算为 **6**（含 12-01 的
`a16a3fa` 发版收口 / `db69d34` M-603）。这 6 条为 `a16a3fa` / `db69d34` / `ee41cf7`（N10 通知）/
`473e95c`、`28542ae`（HlLog 日志门面）/ `3560a6b`（A-502 收藏夹身份）—— **无一**触及本 6 道被测功能
（tall bubble 跟随 / typewriter 流式 / 输入框打字性能 / 未读胶囊 / 带图撤回 / 扇出背压）。
计数口径不同（5 vs 6）不影响结论。

## 2. 抖动记账（复算 `ops/state/sweep-*.json`，P=passed / F=failed）

| 扫档 / main_sha | target | 本 6 道 | 整轮 | 判定 |
|---|---|---|---|---|
| `nightly-20261201-111913` / `4d1fe25190` | gavin@m1 / emulator-5554 | tall_bubble **F/247s**、typewriter **F/198s**、typing_under_load **P/146s**、unread_pill **F/414s**、withdraw_image **F/601s**、app_fanout **P/66s** | 115 道 / **31 红**（11:19→16:59，~5h40m）| **宽坏窗口**（13:26 起成片红） |
| `nightly-20261202-033000` / `979ee3799e` | gavin@m1 | —（未跑到；`whole_run_wedge=true`） | — | 整轮 wedge，无本道读数 |
| `nightly-20261203-033003` / `f9e6c12b76` | gavin@m1 / emulator-5554 | stop_button F/242s（07:51）→ storage_buckets P/200s（07:55）→ tall_bubble F/258s（07:58）→ typewriter F/126s（08:03）→ typing_under_load **F/11s**（08:05:30）→ unread_pill **F/8s** → withdraw_image **F/9s** → app_fanout **F/9s** | 65 道 / **31 红**（03:30→08:06，~4h36m）| **末段退化簇**（末 4 道 8–11s 速红） |
| `sweep-20261203-081104`（`role=manual`，本实例读时在跑） | gavin@m1 / emulator-5554 | 不在单内 | 8 道**全绿**（pairing 18/18、cold_start_long_chat、notification、reply、send_follow、send_no_pill、chat_detail、e2e）| 设备 08:11 起**已恢复** |

- **末段退化签名（12-03）**：末 4 道 `11s / 8s / 9s / 9s` —— 本体 `main()` 起手即
  `node_credential() / Store.connect() / ws_connect()`，秒级失败＝取令牌/连网关即败，非某条 `check()`
  断言 FAIL；与「长扫把靶拖垮」形状吻合。
- **恢复反证**：08:11 的另一轮扫（仅隔 ~5 分钟）各道 1xx 秒正常完成、全绿。
- **靶存活反证**：`ops/state/target_watchdog.trace` 235 行、末条 `2026-12-03 08:30:46
  ok: 靶在线（gavin@m1:emulator-5554）` ⇒ 红不是「宿主不可达」，是长扫里设备/链路退化。
- **代码不变旁证**：5 个 `device_*` 本体自 `a16a3fa`（M-616 发版收口）起未变
  （`git log --oneline -3 -- gw/tests/<f>.py`），红不来自本体被改。

## 3. 改了哪些文件（本实例）

- 本实例只新增 `gw/tests/M-818-second-instance-20261203.md`（本文件）。
- 首实例的 5 个 `device_*`（+26/−5）与 `gw/tests/M-818-20261203.md` 由首实例 staged（本实例观察时
  未提交）；本实例**不重复改、不覆盖**。
- 未动 `ops/`（禁改）、`macos/`（禁改）；未 `git add -A`；未夹带并发实例的其它未跟踪文件
  （`M-805/808/809/810/816-second-instance`）。

## 4. 未验证 / 边界（状态，非故障）

- **官方 verify 绿读数：未测** —— 设备被 `role=manual` 全量扫 `20261203-081104` 单消费者占用
  （`ops/state/device_single_consumer.lock` 在持；`hlops run --kind check --gates device_<x>` →
  `{"error":"device_run_serialized",...}`）；非设备门禁 `app_fanout` 又因沙箱工位无 `.venv`
  （无 `aiohttp`）在 import 期即红（§1.2，工具层）。按 lane 铁律不抢靶、不绕锁、不空转复跑。
- **逐道 FAIL 原文：未测** —— 12-03 夜间扫早于 M-799「逐道原文落盘」接线，`ops/state/gate_logs/`
  只有 `20261203-080458/`（空）、`20261203-081104/`；`nightly-20261203-033003` 无逐道 reason。
  本报告只给**形状**（速红 + 末段簇 + 5 分钟后全绿），不猜「第几条断言」。
- **真靶端到端数字（推送耗时 / install 回显 / 点击后 toast）：未测** —— 同上。
- **建议（属 `ops/`，本 lane 不改）**：check 壳（如 `ops/checks/app_fanout_backpressure_test.sh:20`、
  `ops/checks/device_gate_shell.sh:238`）在被测树无 `.venv` 时回落宿主 `python3`；若宿主 `python3`
  无 `aiohttp`，非设备网关门禁会在 import 期恒红。工位建 `.venv`（或壳按 `aiohttp` 可用性挑解释器，
  与 `gw/tests/run_device_gates.sh:36,544` 同口径）可根治。本单**未触碰**此层。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息；未读或打印任何密钥类文件、
  未打印网关 env 值。

BLOCKED: 窄判据当堂绿读数未取得 —— 设备被 `role=manual` 全量扫 `20261203-081104` 单消费者占用
（`ops/state/device_single_consumer.lock` 在持；`hlops run --kind check --gates device_tall_bubble
--root /home/user/hermes_space/wt/android-4 --wait` → `{"error":"device_run_serialized",...}`），
属**状态**而非门禁红 / 产品故障；非设备门禁 `app_fanout_backpressure_test` 当堂红（run
`20261203-082816-0fee`，`fails=1 0.2s`）经复现为**解释器层**（沙箱工位无 `.venv` → `python3` 无
`aiohttp` → import 期 `ModuleNotFoundError`，`ops/` 禁改面），非产品红。本实例独立复核与首实例一致：
产品链路无缺件；5 个 `device_*` 主仓字面量已改走被测树（同轮同字面量 7 道全绿 ⇒ 非本轮触发器）；
红定性环境（12-01 宽坏窗口 + 12-03 长扫末段退化簇，末 4 道 8–11s 速红，5 分钟后另一轮全绿）。
