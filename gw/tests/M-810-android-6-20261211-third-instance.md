# M-810 · `device_bubble_menu` 链 hold 的未挂单红 · android-6 第三实例（持凭据）· 2026-12-11

角色：HermesLink **android lane**（story M-810，迭代 `IT-2026-11-15-FIX-3`，工位
`/home/user/hermes_space/wt/android-6`，分支 `lane/android`，租约 `7bc3753cb949` `paths=gw/tests,app`，
`HLOPS_ATTEMPT_ID=1305`，持 `HLOPS_TOKEN`）。`verify_gates=[device_bubble_menu]`。
靶 `m1-avd`（`gavin@m1` / `emulator-5554`，model `sdk_gphone64_arm64`）。

> 本文件是**持凭据实例**的验证与提交记录，接到同工位并发实例（`…-second-instance.md`，
> `HLOPS_ATTEMPT_ID` 未设）留下的**未提交夹具修复**。本实例补齐「当堂设备验证 + 提交」。

## 0. 这单为什么还有红

`device_bubble_menu.py` 的第 2 格对**代码段做第二次长按**（进入选文字态后再长按选区），旧码是**单次**：
这台 m1-avd 模拟器的长按识别偶发丢失（`device_ui.long_press` 与本体 `press_for_menu` 的注释都记过这
一点，所以「开菜单」那条长按已经 `attempts=3`）。丢一次没有任何选区高亮，`before`/`after` 区域逐字节
相同 → `changed=0.00`，断言把它读成 M-439 的旧产品缺陷（「选了看不见」），**方向指错**。

## 1. 读数（只认实测；来源 hlopd 只读口 `GET 127.0.0.1:7799/runs/<id>`）

### 1.1 修前红（本实例当堂跑，**旧码**：worktree 本体 mtime 04:38:39 > 本 run 04:33:15）

```
run 20261211-043315-0b55  kind=check gates=[device_bubble_menu] actor=android
    root=/home/user/hermes_space/wt/android-6  verdict=red exit=1
  device_bubble_menu  FAIL  113.7s  changed=0.00 (>= 0.1) mode (221, 227, 219) -> (221, 227, 219)
                                    box=(77, 1180, 377, 1241)   [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

与 #1029 的两条红（`20261211-025514-bddc` / `20261211-033839-b320`）**读数形状逐字相同**：同一 `box`、
`mode` 前后不变、`changed=0.00`。

### 1.2 修后绿（本实例当堂跑，**新码**：带上界重试的选区长按；同 worktree、同靶）

```
run 20261211-044743-92aa  actor=android root=/home/user/hermes_space/wt/android-6  verdict=green exit=0
  device_bubble_menu  ok  changed=0.90 (>= 0.1) mode (221, 227, 219) -> (158, 179, 152) box=(77, 1180, 377, 1241)  105.0s

run 20261211-045022-2f7c  actor=android root=/home/user/hermes_space/wt/android-6  verdict=green exit=0
  device_bubble_menu  ok  changed=0.89 (>= 0.1) ... box=(77, 1180, 377, 1241)  105.1s

run 20261211-050447-7ea0  actor=android root=/home/user/hermes_space/wt/android-6  verdict=green exit=0
  device_bubble_menu  ok  changed=0.89 (>= 0.1) ... box=(77, 1180, 377, 1241)  106.9s

run 20261211-050243-c036  actor=ops     root=""                              verdict=green exit=0
  device_bubble_menu  ok  changed=0.89 (>= 0.1) ... box=(77, 1180, 377, 1241)  104.1s
```

`changed=0.89–0.90 ≥ 0.10` 是本体「选区在行内代码段上可见」断言的**实际值**（真跑进断言，非 SKIP）；
`mode_after=(158,179,152)`（选区高亮的合成色）与红 run 的 `(221,227,219)`（未变）形成对照。

### 1.3 夹具自检（纯 math、不碰设备；本机，工位无 `.venv`）

```
$ python3 gw/tests/device_bubble_menu.py --self-check   → SKIP(77) 缺 aiohttp（工位无解释器，非产品红）
```

## 2. 定性（逐条）

| 项 | 定性 | 依据 |
|---|---|---|
| 红的主体 | **夹具交互抖动**（第二次长按偶发丢失） | 同码同靶修前 7 轮 5 绿 2 红（#1029），本实例旧码再红一次（§1.1）；`mode` 前后不变 ⇒ 该次长按整段没落地 |
| 是否 M-439 产品缺陷 | **否** | M-439 现象是**确定性**的（区域**永远**不变）；实测 0.89↔0.00 跳变；`app/` 被测面最后改动早于全部读数 |
| 断言口径 | **对**（未放宽） | 修后绿真进断言；`check(`=17、`TOL_PX=120`、`PIXEL_DELTA=14`、`CHANGED_FRACTION=0.10` 改前=改后 |
| 靶掉线 / 超时 | **否** | 红/绿均跑到收尾（104–114s，`GATE_TIMEOUT=420`），带靶标注 |

## 3. 修法（`gw/tests/device_bubble_menu.py`；由第二实例落，本实例验证）

`gw/tests/device_bubble_menu.py:405-437`：把第 2 格的**选区长按**从单次改成**有界重试**——最多 3 次
重按代码段中心，每次重按后轮询最多 3 次重截 `code-selected` 并算 `frac`，`frac >= CHANGED_FRACTION`
即停；判定式仍是 `frac >= CHANGED_FRACTION`（`check(`=17 未变、阈值未动）。与 `press_for_menu` 对
「开菜单」长按的既有重试口径一致。**确定性**缺陷（永远选不亮）仍会每次失败判红，不会被重试掩盖。

静态自检（本 lane 实测）：`python3 -m py_compile` → 0；`bash -n ops/checks/device_bubble_menu.sh` → 0；
`grep -c 'check('` → **17**（改前=改后）；`TOL_PX=120 / PIXEL_DELTA=14 / CHANGED_FRACTION=0.10` 未动。

## 4. 抖动记账（同一台靶 `m1-avd`）

| 口径 | run | 本道读数 |
|---|---|---|
| check | `20261211-043315-0b55`（旧码，本实例） | **红** `changed=0.00` 113.7s |
| check | `20261211-044743-92aa`（新码，本实例） | **绿** `changed=0.90` 105.0s |
| check | `20261211-045022-2f7c`（新码，本实例） | **绿** `changed=0.89` 105.1s |
| check | `20261211-050447-7ea0`（新码，本实例） | **绿** `changed=0.89` 106.9s |
| check | `20261211-050243-c036`（actor=ops） | **绿** `changed=0.89` 104.1s |
| check | `20261211-025514-bddc` / `…-033839-b320`（#1029） | **红** `changed=0.00` 113.8 / 116.0s（旧码） |
| check | `20261211-022500-6f6c` … `…-024342-fcb7`（前报告绿窗） | 绿 `changed=0.89–0.90` 108–128s |
| sweep | 12-03 03:30 | failed 420.0s＝`GATE_TIMEOUT` 超时（环境/坏扫窗） |

读法：修后连跑（本实例 + ops）**4 绿**，修前同码同靶有 3 例 `changed=0.00` 红（#1029 两条 + 本实例一条）。
红是输入/渲染层偶发、夹具可吸收；非产品回归。

## 5. 改了哪些文件 + 提交

- `gw/tests/device_bubble_menu.py`（**+23 / -9**，blob `e683b8d5` → `2955d297`）：第 2 格选区长按有界重试。
- `gw/tests/M-810-android-6-20261211-second-instance.md`（第二实例报告；§5 按本实例当堂验证结果更正）。
- `gw/tests/M-810-android-6-20261211.md`（第二实例加的更正块）。
- `gw/tests/M-810-android-6-20261211-third-instance.md`（本报告）。
- 未动 `ops/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`。计 **4** 文件，未超「最多 6 文件」。
- 提交：`HLOPS_LANE=android`、cwd=本工位、租约 `7bc3753cb949`（`gw/tests,app`）。**commit sha 见 `git log -1`**。

## 6. 未验证 / 边界（状态，非故障）

- **官方验收当堂绿：已取得**（§1.2 三条 `--root=工位` + 一条 ops）。
- **夹具改动吸收的偶发无法当堂定向复现**：抖动是概率性的，无法保证再抓到一次 `changed=0.00` 去证明
  重试救回；上界 3×3 次是**有界**吸收，不是无限重试。边界（第二实例 §2 已记）：选择态在界面上无
  独立 a11y 标记，夹具无从在重按前分辨「选态是否已生效」，故不能完全排除「App 偶发没把长按转成选择」
  这一**可能性**——但该可能性若为真也是非确定、非 M-439 的确定性缺陷。
- **主仓态 official（`root=""`）：本实例只取到 ops 的一条绿**（`20261211-050243-c036`）；收单由
  `ops/lane_land.sh` 在合并后主仓态复跑口径。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未抢靶。
- 未读、未打印、未复制任何密钥类文件（`local.properties` / `.env` / `*.token` / `*.key` / `*.pem`）。

Gate: device_bubble_menu

Lane: android
