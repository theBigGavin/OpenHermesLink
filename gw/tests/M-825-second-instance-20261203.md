# M-825 · 第二实例独立复核：device_adaptive · 2026-12-03

角色：android lane（story M-825，`verify_gates=device_adaptive`，工位 `wt/android-4`，分支 `lane/android`）。
工单要求：逐条定性（产品 / 夹具 / 环境）并一次清干净，**判据不许放宽**；抖动要记账。

本实例与并发实例**同工位同 story**：开工时 HEAD=`bf5fbb7`；运行期另一实例在工位写下了
`gw/tests/M-825-20261203.md`（首实例报告，已 `git add` 未提交）。本实例不争改该文件，另立本复核报告，
并对首实例的逐条定性做**独立复算**（只读命令重跑）。**两实例读数有一处关键差异**：首实例沙箱无
hlopd 写令牌（`ops/hlops run …` 恒 401，见其 §2.1）；**本实例沙箱有**
`HLOPS_TOKEN` / `HLOPS_TOKEN_FILE` / `HLOPS_ATTEMPT_ID`（仅核变量名，不打印值），
但设备被单消费者占着 → `ops/hlops run` 返回 **409 `device_run_serialized`**（§1）。

本报告只认实测：`ops/hlops` 回读、`ops/state/sweep-*.json`、`ops/state/gate_logs/`、
`ops/state/*.lock`、`ops/tools/sweep_waiver_check.py`、本工位 `git` 读数、
经 `ops/dev.sh`（唯一设备入口）的只读读数。取不到读数的地方写「未测」。

```
BLOCKED: 窄判据当堂绿读数未取得 —— 设备被**受保护的夜间全量扫**占着（单消费者）：
ops/state/device_single_consumer.lock = sweep:nightly-20261203-094354 protected=1 pid=1310450；
另有 release_chain.lock（pid=1305000，10:30:52 起）同持。本实例 `ops/hlops run --kind check
--gates device_adaptive` 实测被 hlopd 以 **409 device_run_serialized** 拒（非 401；本沙箱有令牌）。
红读数取自该扫档 state 文件与 gate_logs（§2）。**判据一字未动、未重跑碰运气**。
```

## 0. 结论先行

| 层 | 定性 | 依据（本实例独立复算，实测） |
|---|---|---|
| **产品** | **不是（无回归）** | 本体 `gw/tests/device_adaptive.py` 在 last-green 与两轮红之间**逐字节未变**；共享件 `device_ui.py`/`ui_dump.py`/`devhost.py` 同区间零改动；区间内 `app/` 唯一改动是 A-502（不在自适应布局路径）。§3.1 |
| **夹具** | **不是（本道无缺陷）** | 本道唯一 `hermes_space/hermeslink` 命中是 docstring 用法行 `:36`；`GW` 已指向被测树（`device_adaptive.py:55`）。§3.2 |
| **环境** | **是（主因：靶态退化 → 累计撞 `GATE_TIMEOUT`）** | 红性质是**超时**不是断言红：两轮皆 `rc=124`、`assert_lines_total=1`（只有收尾行）。靶 `gavin@m1/emulator-5554` 的 AVD 久未重启（guest `/proc/uptime` 实测 **510287s ≈ 5.9 天**）。本门禁 dump-bound，靶慢即墙钟翻倍撞 420s 天花板。§2、§3.3 |
| **判据是否放宽** | **否** | 未改任何断言 / 阈值 / 观察窗 / `GATE_TIMEOUT` / `SMOKE_GATES`。§6 |
| **重复单** | **是（同门禁已有单）** | `device_adaptive` 已有 M-534（`awaiting_acceptance`）+ A-342 / A-419；`chain_held_autofix.sh` 只按 `status in ('pending','in_progress')` 算覆盖 → `awaiting_acceptance` 不算，又开 M-825。 |
| **窄判据** | **未取得（BLOCKED：设备单消费者）** | §1；非门禁红、非产品红。 |

## 1. 窄判据当堂读数：409（**状态**，非门禁红）

```bash
$ cd ~/hermes/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_adaptive \
    --root /home/user/hermes_space/wt/android-4 --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_adaptive"],
 "reason": "发版链在跑（持排他锁 …/ops/state/release_chain.lock）——设备是单消费者资源，
            拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交…"}
```

- 本沙箱令牌在：`env | grep -i HLOPS` → `HLOPS_TOKEN` / `HLOPS_TOKEN_FILE` / `HLOPS_ATTEMPT_ID`
  **均为 `<set>`**（只核变量名）。与首实例 §2.1 的 401 不同源 —— 本实例被拒是**设备占用**，不是缺令牌。
- 三把锁实测（`ops/state/`）：

  ```
  release_chain.lock        : 2026-12-03 10:30:52 pid=1305000 start=2026-12-03 10:30:52
  nightly_sweep.lock        : <held>   （flock -n 取不到）
  device_single_consumer.lock: sweep:nightly-20261203-094354 role=nightly runid=nightly-20261203-094354
                               pid=1310450 protected=1 at=2026-12-03T10:32:04+08:00
  ```

- hlopd 的准入守卫（`ops/hlopd.py` `device_gate_run_blocked_reason`）：`chain_lock_held()` 或
  `live_sweep_reason()` 任一为真即 409。本刻两者都真 ⇒ 设备类 check 一律拒（非设备 check 不受影响）。
- 这是**单消费者约束**（正确行为），不是门禁判红。按铁律跑一次即停，**不等、不重跑碰运气**。

## 2. 红档读数（来源 `ops/state/`，只读）

`ops/state/sweep-nightly-20261203-094354.json`：

```
runid = nightly-20261203-094354   main_sha = b76d7fdf24   target = {gavin@m1, emulator-5554}
apk_sha256 = e59c9f6d…7c578       device_adaptive.py = {status: failed, rc: 1(=跑器分类), seconds: 969.0}
```

门禁自身两轮读数（`gate_logs/nightly-20261203-094354/device_adaptive.py.log`，本实例 `wc -l`=13）：

```
# 首轮（09:43 夜间扫）
-- retry device_adaptive.py (first attempt rc=124)
device_adaptive.py                 TIMEOUT (928s)      ← rc=124
# 续跑（10:32 sweep 重入，只跑未过的道 → 又从本道起；同文件被覆盖）
-- retry device_adaptive.py (first attempt rc=124)
device_adaptive.py                 TIMEOUT (910s)      ← 再次超时
```

两轮都 `rc=124`，`seconds ≈ 2×420 + env 开销` ⇒ **两次尝试都撞 `GATE_TIMEOUT`**。
上限出处：`gw/tests/run_device_gates.sh:554,566` 的 `timeout "${GATE_TIMEOUT:-420}"`；
超时分支 `:614-618` **不回显**被捕获的门禁 stdout（只留一行 `TIMEOUT`）⇒ 看不到红在哪一档（§5 建议②）。

## 3. 逐条独立复算

### 3.1 产品：不是

```
$ cd ~/hermes/hermes_space/wt/android-4
$ git diff --name-only f9e6c12b76 b76d7fdf24 -- gw/tests/device_adaptive.py \
     gw/tests/device_ui.py gw/tests/ui_dump.py gw/tests/devhost.py
(empty)                                          # 本体 + 共享件逐字节未变
$ git log --oneline f9e6c12b76..b76d7fdf24 -- app/
3560a6b fix(app): 收藏夹冷启动首帧即判身份（A-502）；M-814 链 hold 红定性产品缺陷 + 抖动记账
```

last-green = `f9e6c12b76`（nightly-20261203-033003，392s passed）。区间内 `app/` 只有 A-502
（收藏夹冷启动身份判定），收缩在 `Link.isFavoritesSession` / `refreshMiniApps()` 路径，
**不在自适应布局路径**（同首实例 §2.3 结论，本实例复核一致）。**未测**其冷启量化影响（无法 A/B），
故不作因果断言。

### 3.2 夹具：不是（本道无缺陷）

```
$ grep -n 'hermes_space/hermeslink' gw/tests/device_adaptive.py
36:    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_adaptive.py   # docstring 用法行
```

唯一命中是 docstring，不可执行；`python3 -m py_compile gw/tests/device_adaptive.py` 编译通过；
`GW = Path(__file__).resolve().parent.parent`（`:55`）已指向被测树，`Store` import 走 `GW`。
本道**无**「硬编码主仓路径」类缺陷（同族仍是主仓字面量的门禁在本轮同扫里能绿 ⇒ 非本红触发器，§4）。

### 3.3 环境：是（主因）

- 靶态退化（只读，经 `ops/dev.sh` 唯一入口）：

  ```
  $ ops/dev.sh shell -- cat /proc/uptime
  510287.26 1819989.12            # guest 已连续运行 ≈ 5.9 天（整轮扫期间模拟器未重启）
  $ ops/dev.sh version
      versionName=0.7.102
  ```

- 本门禁是 **dump-bound**：`nodes()`（`device_adaptive.py:173-207`）每次先 `ensure_app_foreground()`
  （`dumpsys window`）再 `ui_dump.read()`；`stable_nodes`（`:231-249`）要求**连续两次**签名一致；
  `open_seeded_chat` 更多达 3 轮 × `stable_nodes`。远程靶的 `restart_device()` 无效（`docs/DEVICE-GATES.md`
  U-343 段）⇒ 退化只累积、不复位；靶 dump 变慢时墙钟从 ~390s 越 420s。
  （dump 单次耗时首实例实测 2.14–2.59s；本实例**未复测**——夜间扫在跑，避免并发 `uiautomator` 扰动其读数。）
- **同扫邻居反证**：本轮 12 道里红 2 道（本道超时 + `device_approval_shade` rc=1，后者另单 M-808）；
  其余道正常完成 —— 设备/网关整体在线，只是慢。

### 3.4 抖动记账（口径 `ops/state/sweep-*.json`，target 均 `gavin@m1/emulator-5554`）

| 扫档 | main | device_adaptive |
|---|---|---|
| `nightly-20261201-111913` | `4d1fe25190` | passed 432s |
| `nightly-20261202-033000` | `979ee3799e` | passed 343s |
| `nightly-20261203-033003` | `f9e6c12b76` | **passed 392s**（last-green） |
| `nightly-20261203-094354` | `b76d7fdf24` | **failed rc=124**（10:01 TIMEOUT 928s），续跑 **failed rc=124**（10:32 TIMEOUT 910s） |

- 读法：**同 tree 连续两次超时**，且两轮的绿档也贴天花板（392/432s）⇒ 是「逼近上限 + 靶慢」叠加，
  不是随机单点。12-03 03:30 之后本道与共享件未变、`app/` 只有 A-502。
- **owner 抖动豁免（只读复跑）**：

  ```
  $ python3 ops/tools/sweep_waiver_check.py --state ops/state/sweep-nightly-20261203-094354.json
  == 完整扫（nightly-20261203-094354，主仓 b76d7fdf2）：未过的门禁 2 条 ==
    FLAKE-WAIVED device_adaptive.py             策略行(owner=owner) ｜ 同窗口内有过 ok 读数：nightly-20261203-033003@08:06
  FAIL  sweep_waiver_missing — 未豁免的红：device_approval_shade.py
  fails=1
  ```

  ⇒ 本道红被 owner 署名策略行（`ops/docs/SWEEP-WAIVER.tsv:2`，`*`，2026-12-03→12-04）判为抖动放行；
  同档 `device_approval_shade` 不在本单（归 M-808）。

## 4. 同类清点（本单边界外，交协调者）

`gw/tests/` 全树仍有**可执行**主仓路径字面量（同 M-805/808/809/810/811/812/813/816/817/818 一族）：

```
device_follow_anchor.py:80     "/home/user/hermes_space/hermeslink/gw"
device_image_viewer.py:228     "/home/user/hermes_space/hermeslink/gw"
device_keyboard_scroll.py:156  "/home/user/hermes_space/hermeslink/gw"
device_links.py:303            "/home/user/hermes_space/hermeslink/gw"
device_receipts.py:181         "/home/user/hermes_space/hermeslink/gw"
device_remote_input.py:221     "/home/user/hermes_space/hermeslink/gw"
device_model_badge.py:223      "/home/user/hermes_space/hermeslink/gw"
（外加 handoff_refusal_test / manifest_cascade_test / queue_test / readonly_cmd_test / backup_restore_test 等）
```

- **不含** `device_adaptive.py`（本道已清）。计数远超「最多改 6 文件」上限，且不属本道本体/壳
  ⇒ 不并进本单（与 M-810/M-818 §4 同处置），建议并入后续有界单统一收口。

## 5. 根因（先写清）

- **这一类为什么会发生**：门禁墙钟对**设备 dump 延迟**灵敏（每次 `nodes()` 都 dump + `dumpsys window`，
  `stable_nodes` 至少两次），而 `GATE_TIMEOUT` 固定 420s；远程靶整轮扫**从不重启模拟器**
  （远端 `restart_device()` 无效，`docs/DEVICE-GATES.md` U-343），靶连续运行数天后退化只累积。
  本道 ~390s 的正常墙钟叠加设备变慢即越 420s ⇒ 超时（同 M-810 §2.1 的「设备态退化」一族）。
- **同类还有哪些地方**：所有 dump 密集的 `device_*` 都吃这一刀（本轮同扫 `device_approval_shade` 亦红）。
  M-797 的 `GATE_ISOLATE=1` 硬隔离（`gw/tests/run_device_gates.sh:353-394`）默认关、`ops/` 启动器未导出。
- **为什么本 lane 不能治根因**：
  ① 根因修复 = 在 `ops/` 启动器（`nightly_sweep.sh` / `sweep_guarded.sh` / `release_now.sh`）导出
     `GATE_ISOLATE=1`，或对远端靶做真重启 —— **`ops/` 是本 lane 禁改路径**；
  ② 放宽 `GATE_TIMEOUT` = 放宽判据，工单明令**不许**（且未验证的 `device_adaptive.py` 性能改动
     同样无法在本 lane 验证 —— 设备被占，改了不可测 = 打补丁，故不改）。

## 6. 改了哪些文件 / 提交口径

- **新增** `gw/tests/M-825-second-instance-20261203.md`（本报告）。
- 保留并发首实例的 `gw/tests/M-825-20261203.md`（已 `git add`，不争改）。
- **未改**任何产品代码 / 判据 / 断言 / 阈值 / 观察窗 / `run_device_gates.sh` / `GATE_TIMEOUT` / `SMOKE_GATES`。
  未动 `ops/`（禁改）、`macos/`（禁改）；未 `git add -A`（工位既有未跟踪
  `M-805/808/809/810/816/823-second-instance-*.md` 非本单产物，不带入）。
- 提交：`HLOPS_LANE=android git commit`（工位目录内）。结果见 §6 提交行（若被 R6/R6b 拦则如实记）。

## 7. 未验证 / 状态（非故障）

- **窄判据当堂绿读数：未测** —— 设备被受保护的夜间全量扫单消费者占着（§1，409 `device_run_serialized`）。
- **本道在哪一档越过 420s：未测** —— 跑器超时分支丢弃门禁 stdout（`run_device_gates.sh:614-618`）。
- **A-502 对冷启的量化影响：未测**（无法 A/B 旧包）⇒ 不作本单结论，仅记可复核线索。
- **建议（未在本单落地，交协调者/后续单）**：① `ops/`：把 `GATE_ISOLATE=1` 接进夜间/发版启动器（M-797），
  或对远端靶做真重启；② `gw/tests/run_device_gates.sh`：`rc=124` 分支回显被捕获 stdout 尾，补
  M-799「红门禁留原文」在超时这类上的缺口；③ `device_adaptive.py`：减少重复 dump 拉开与 420s 的余量
  —— 属性能优化，非放宽（**均需设备可用来验证**，故本 lane 不落地）。
- 未发版 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥类文件、未打印网关 env 值。
