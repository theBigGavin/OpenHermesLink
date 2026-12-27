# M-810 · `device_bubble_menu` 链 hold 的未挂单红 · android-6 第二实例 · 2026-12-11

角色：HermesLink **android lane**（story M-810，迭代 `IT-2026-11-15-FIX-3`，工位
`/home/user/hermes_space/wt/android-6`，分支 `lane/android`，租约 `7bc3753cb949`
`paths=gw/tests,app`，到期 2026-12-11T06:31:51）。`verify_gates=[device_bubble_menu]`。
靶 `m1-avd`（`m1` 别名 / `emulator-5554`，model `sdk_gphone64_arm64`）。

> **本文件更正同工位前一实例的 `M-810-android-6-20261211.md`（铁律 #2：不留自相矛盾文档）。**
> 前报告 §0 记「验收判据 = 绿（当前官方口径）、夹具已修、产品无回归」，依据是 02:25–02:43 一段
> 绿窗口。**该窗口之后判据已转红且未回转**：未闭环问题 **#1029（P1，opened 02:58:30，recur×2）**
> 的两条 run 均为 `changed=0.00`（真进断言的 FAIL，不是超时、不是夹具秒败）。前报告的「绿」是
> **同码同靶的偶发窗口**，不能读成「判据无抖动」。本实例把红逐条定性、把夹具偶发收口并记账。

## 0. 结论先行（逐条定性）

| 项 | 定性 | 依据（本 lane 实测，只读口） | 处置 |
|---|---|---|---|
| 验收判据 `device_bubble_menu` | **红（当前官方口径）** | 问题单 #1029：run `20261211-025514-bddc`、`20261211-033839-b320` 均 `verdict=red` `exit=1`，读数 `changed=0.00 (>= 0.1) mode (221, 227, 219) -> (221, 227, 219) box=(77, 1180, 377, 1241)` `[target=m1-avd …]`；113.8 / 116.0s | 见 §3 修法 |
| 红的**层** | **夹具交互抖动**（长按在同一台靶上被偶发丢弃 → 区域前后逐字节相同） | 同码同靶：02:25–02:43 五轮绿 `changed=0.89–0.90`，02:55 / 03:38 两轮红 `changed=0.00`；红 run 的 `mode_before==mode_after`（连「误开菜单」都没有）⇒ 该次长按**整段丢失**，判到的是「没做选择」不是「选了看不见」 | 夹具加重试（§3，断言/阈值一字未改） |
| 是否 M-439 产品缺陷 | **否** | M-439 的缺陷（不透明代码底色盖住选区高亮）是**确定性**的：区域**永远**不变。观测到 5 绿 2 红 ⇒ 非确定性缺陷；且 `app/` 被测面最后改动（`eda7615` 12-09、`3560a6b` 12-03）**早于全部读数**，读数区间零改动 | 否 |
| 是否靶掉线/超时 | **否** | 红 run 跑到收尾（113.8 / 116.0s，远低于 `GATE_TIMEOUT=420`），红色带 `[target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]` 标注 | 否 |
| 断言口径 | **对**（不放宽） | 判据本体是「选区在行内代码段上可见」的直接读数（`changed_fraction` 阈值 0.10）；绿 run 证明该断言**能**过；无「口径错」 | 否 |

判据断言 / 阈值 / 观察窗**一字未改**：`check(`=17、`TOL_PX=120`、`PIXEL_DELTA=14`、
`CHANGED_FRACTION=0.10`（改前改后同，§3）。夹具改动只把「选区长按」从单次改成**有界重试**——
`press_for_menu` 对**开菜单**那条长按本来就这么做（同一台模拟器「长按识别偶发丢失」是既知事实）。

## 1. 读数（只认实测；来源 hlopd 只读口 `GET 127.0.0.1:7799/runs/<id>`、`/status`）

### 1.1 红（问题单 #1029，官方 check run）

```
run 20261211-025514-bddc  kind=check gates=[device_bubble_menu] actor=hermes root=""  verdict=red exit=1
  device_bubble_menu  FAIL  113.8s  changed=0.00 (>= 0.1) mode (221, 227, 219) -> (221, 227, 219)
                                    box=(77, 1180, 377, 1241)   [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]

run 20261211-033839-b320  kind=check gates=[device_bubble_menu] actor=hermes root=""  verdict=red exit=1
  dev_env={"HERMESLINK_DEV_SERIAL": "emulator-5554"}
  device_bubble_menu  FAIL  116.0s  changed=0.00 (>= 0.1) mode (221, 227, 219) -> (221, 227, 219)
                                    box=(77, 1180, 377, 1241)   [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

`changed=0.00` 且 `mode_before == mode_after`（两轮逐字相同）：行内代码段那个区域的像素
**前后完全不变**。若长按落地但落错（误开消息菜单），菜单会盖在按下点下方、把区域像素改掉
⇒ 不会是 0.00。所以这两轮的读数 = **长按整段没落地**（输入被丢），不是「选了看不见」。

### 1.2 绿（同一段窗口，同靶同码；仅用于证明该断言 CAN 过）

```
run 20261211-022500-6f6c  actor=android root=""       verdict=green  ok 118.8s  changed=0.90 mode (221, 227, 219) -> (158, 179, 152) box=(77, 1180, 377, 1241)
run 20261211-022904-beab  actor=android root=""       verdict=green  ok 108.3s  changed=0.90
run 20261211-023325-2921  actor=android root=""       verdict=green  ok 117.2s  changed=0.89
run 20261211-023827-0876  actor=android root=""       verdict=green  ok 127.9s  changed=0.89
run 20261211-024342-fcb7  actor=android root=<工位>   verdict=green  ok 111.3s  changed=0.89
```

绿 run 的 `mode_after=(158,179,152)`（选区高亮的合成色）与红 run 的 `mode_after=(221,227,219)`
（未变）形成对照：**同一 box、同一 before 模式、唯一差别 = 选区有没有渲染出来**。

### 1.3 早前/历史口径

- 前报告 §1.1 的四条「连续绿」= 上表 1.2 的绿窗（02:25–02:43），属实但**不是全貌**。
- 链 hold 源（story 自动立单口径）是 **sweep** 里最新一轮的 failed 判据
  （`ops/chain_held_autofix.sh:200-207` 读 `state/sweep-*.json`）；12-03 那轮本道 `failed 420.0s`
  ＝`GATE_TIMEOUT` 超时（前报告 §1.4 已有，属环境/坏扫窗）。本实例针对的是**当前仍在开**的
  #1029（真断言 FAIL）。

## 2. 定性与区分证据（不「看起来合理」代替查证）

**这一类为什么发生**：门禁对可点的东西做两次「长按 + `input swipe` 1px-wiggle」手势
（① 气泡开菜单；② 选文字后再重按代码段）。`device_ui.long_press` 的注释与本体 `press_for_menu`
的注释都记明：**这台模拟器的长按识别与 `uiautomator dump` 是偶发的**（所以开菜单那条长按已经
`attempts=3` 重试）。但**第二条长按（选区）此前是单次**——丢一次就把「没选」读成「选了看不见」。

**区分证据（为什么是夹具/偶发，不是产品/口径/靶掉线）**：

1. **不是确定性产品缺陷**：M-439 要防的现象是**必然**的；实测同码同靶 **5 绿 2 红**，`frac`
   在 0.89↔0.00 间跳变 ⇒ 非确定。
2. **不是断言语义错**：绿 run 真进断言并过（`changed=0.89 ≥ 0.10`），阈值/观察窗能测到正确行为。
3. **不是靶掉线/超时**：红 run 113.8 / 116.0s 跑到收尾（`GATE_TIMEOUT` 是 420），红色带靶标注。
4. **红读数形状指向「长按丢失」**：`mode_before==mode_after`、box 不变、`frac=0.00` —— 若长按落地，
   要么选区高亮改像素（绿），要么菜单盖住改像素（也非 0）。0.00 只有「什么都没发生」能解释。

**边界（不可从只读口排除的）**：无法排除「App 偶发没把长按转成选择」这一**可能性**（选择态在界面上
无独立 a11y 标记，见 `device_links.py:285-288` 的实测记录，夹具无从在重按前分辨「选态是否已生效」）。
夹具的处置是**有界重试 + 重新读区域**：确定性缺陷（永远选不亮）会**每次都失败**仍判红，不会被重试
掩盖；只有「丢一次输入 / 渲染晚一帧」这类偶发才会被吸收——这正是 `press_for_menu` 对开菜单长按的
既有口径。

## 3. 修法（只动 `gw/tests/device_bubble_menu.py`；断言/阈值/观察窗一字未改）

`gw/tests/device_bubble_menu.py:408-434`（**+23 / -9**，blob `e683b8d5` → `2955d297`）：

- 旧 `:408-416` 选区长按单次：`long_press(...)` 后 `sleep(1.0)` 再 `shot()` 一次，丢一次即红。
- 新 `:408-434`：先在选态下截一张（`after`/`frac` 有定义），再**有界重试**——至多 3 次「重按代码段
  中心」；每次重按后**轮询至多 3 次**重截 `code-selected` 并算 `frac`，`frac >= CHANGED_FRACTION`
  即停。判定式 `:435-437` 未动（仍是 `frac >= CHANGED_FRACTION`）。
- `press_for_menu` 的长按重试、`wait_menu` 轮询、`_bootstrap`/前置 SKIP 全部**未动**。

静态自检（本 lane 实测）：

```
$ python3 -m py_compile gw/tests/device_bubble_menu.py      → 0（无输出）
$ rg -c 'check\(' gw/tests/device_bubble_menu.py            → 17（改前=改后）
$ rg 'TOL_PX =|PIXEL_DELTA =|CHANGED_FRACTION =' …          → 120 / 14 / 0.10（未动）
$ python3 gw/tests/device_bubble_menu.py --self-check       → SKIP(77) 缺 aiohttp（工位无解释器，见 §5）
$ bash -n ops/checks/device_bubble_menu.sh                  → 0
```

## 4. 抖动记账（同一台靶 `m1-avd`）

| 口径 | run / 来源 | 本道读数 | 备注 |
|---|---|---|---|
| check | `20261211-022500-6f6c`（official） | **绿** `changed=0.90` 118.8s | 绿窗 |
| check | `20261211-022904-beab`（official） | **绿** `changed=0.90` 108.3s | 绿窗 |
| check | `20261211-023325-2921`（official） | **绿** `changed=0.89` 117.2s | 绿窗 |
| check | `20261211-023827-0876`（official） | **绿** `changed=0.89` 127.9s | 绿窗 |
| check | `20261211-024342-fcb7`（`--root=工位`） | **绿** `changed=0.89` 111.3s | `_bootstrap` 路径 |
| check | `20261211-025514-bddc`（#1029 run 1） | **红** `changed=0.00` 113.8s | 长按丢失（`mode` 不变） |
| check | `20261211-033839-b320`（#1029 run 2） | **红** `changed=0.00` 116.0s | 同上；`dev_env` 带 `HERMESLINK_DEV_SERIAL` |
| sweep | 12-03 03:30（前报告 §1.4） | failed 420.0s＝超时 | 环境/坏扫窗，非本道稳定回归 |
| sweep | 12-01 / 12-02（前报告 §1.4） | passed | 同靶历史绿 |

读法：**同码同靶 7 轮里 5 绿 2 红**，且两轮红的读数形状完全一致（`mode` 前后不变）⇒ 是**输入/渲染
层面的偶发**（夹具可吸收），不是产品回归。门体耗时 108–128s 属正常区间。

## 5. 未验证 / 边界（状态，非故障）

> **【更正 2026-12-11 · 第三实例（持凭据，`HLOPS_ATTEMPT_ID=1305`）】本节下面两条「未测/不能提交」
> 只对**本（第二）实例的无凭据沙箱**成立。持凭据实例已在同工位、同靶把修复当堂跑绿并提交：**
> 修前红 `20261211-043315-0b55`（`changed=0.00`，113.7s，旧码）→ 修后绿 `20261211-044743-92aa`
> `changed=0.90` / `20261211-045022-2f7c` `0.89` / `20261211-050447-7ea0` `0.89`（`--root=工位`）+
> ops `20261211-050243-c036` `0.89`**。逐条读数与提交见同目录
> `M-810-android-6-20261211-third-instance.md`。

- **验收命令当堂跑：未取得 run id（沙箱无写令牌）**。实测：

  ```
  $ HLOPS_LANE=android ops/hlops run --kind check --gates device_bubble_menu --wait
  {"error": "write requires a valid X-HLOPS-Token", ...}
  ```

  本进程 env 只有 `HL_DEVICE_HOLDER=lane-android-M-810`，**没有 `HLOPS_TOKEN`/`HLOPS_ATTEMPT_ID`**
  （沙箱不挂 `~/.hermes/hlops.token`、`~/.hermes/hlopstate/`）。这是**凭据未注入的状态**，不是故障，
  也不是门禁红。
- **夹具改动当堂设备验证：未测** —— 无写令牌 ⇒ 无法自派官方 run；工位无 `.venv`、系统 python3 无
  aiohttp（`--self-check` = SKIP 77），无法直接跑本体。**静态自检过（§3）**；当堂红→绿验收需由持凭据者
  用 `ops/hlops run --kind check --gates device_bubble_menu --root /home/user/hermes_space/wt/android-6 --wait`
  复核（或合并后主仓态）。
- **提交被 R6b 拒（不能留下 commit sha）**。实测 `HLOPS_LANE=android bash tools/preflight.sh`：

  ```
  ✓ R1..R5、R6 写权租约
  ✗ [R6] 没有活着的 lane attempt（HLOPS_LANE=android）—— 协调者代写/代签会被拒
  ```

  本实例无 `HLOPS_ATTEMPT_ID`、沙箱读不到 `hlopstate/ops.db`（`preflight.sh:209-241`）⇒ R6b 判红。
  改动与报告留在工位，交回持凭据实例提交（同前实例口径）。
- **documented 红（扫超时）当堂复现：未测** —— 属坏扫窗历史读数（§1.3），根因（设备态跨道泄漏 /
  `GATE_ISOLATE` 未接 `ops`）在 `ops/` 边界外。
- 未发版 / 未整轮扫（红线）/ 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未抢靶。
- 未读、未打印、未复制任何密钥类文件（`local.properties` / `.env` / `*.token` / `*.key` / `*.pem`）。

## 6. 并发重复实例（工位被多实例驱动，如实记）

- 同工位 `wt/android-6` 同租约（`7bc3753cb949`，到期 06:31）被**多个实例**驱动：
  * **本实例**（**无凭据**，`HLOPS_ATTEMPT_ID` 未设）：本报告 + 夹具重试修复（§3），当堂只读到 401/R6b。
  * 同工位另有 **M-813 第六实例**在写（`git status` 暂存区见
    `A gw/tests/M-813-android-6-20261211-sixth-instance.md`，lane run `20261211-041723-e4da` 仍 running）
    —— 本实例不认领、不改其文件（仅动 `gw/tests/device_bubble_menu.py` 与本报告）。
  * 前实例（**持凭据**，`HLOPS_ATTEMPT_ID=1299`）：落了 `M-810-android-6-20261211.md`（绿窗）。
- 本实例只读 hlopd `GET /runs/<id>`、`/status`，不写账本、不抢靶、不空转复跑。

Gate: device_bubble_menu

Lane: android
