# M-811 · 第四实例复核（并发重复派单）· 2026-12-10

角色：android lane **第四实例**（story M-811，工位 `/home/user/hermes_space/wt/android`，分支 `lane/android`，
租约 `android/M-811 paths=gw/tests, app`，`expires_at=2026-12-10T18:00:50+08:00`）。
`verify_gates=device_catchup_poll`。本实例 env **有** `HLOPS_TOKEN`（第 3 实例无，故它只取到 401；本实例能当场跑官方验收），
另有 `HL_DEVICE_HOLDER=lane-android-M-811`。**未改任何代码 / 判据 / 断言 / 阈值**，只新增本报告。

## 0. 结论先行（逐条定性）

| 项 | 定性 | 依据（本实例实测） |
|---|---|---|
| 判据现状 | **绿（本实例当堂跑出官方绿）** | run `20261210-160531-6fb6` `--root 工位`、actor=android、`exit_code=0`、79.2s，gate_row `ok`，screen 含 `seed line` + `silent probe 0/1` |
| 前置红 `84e6`（15:39:10，`--root 工位`） | **夹具（旧码，已修）** | 早于修复提交 `e9e65b0`（15:54:38）：该 run 跑的是**修复前**本体（`e9e65b0~1` 的 md5 `df10b8…`）；screen=会话头无 `seed line` ⇒ 旧版「固定 sleep 等就绪不足」 |
| 前置红 `826b`（15:58:54，`root=""`=主仓） | **旧码（过程/状态，非并发）** | 该时刻主仓在 `3749016`（本体 md5 `df10b8…`=修复前）；主仓 **15:59:48 才 Fast-forward 到含修复的 `4246e5a`**（比 `826b` 起跑晚 54s）⇒ `826b` 跑的是**修复前主仓码**，screen=列表/搜索态 ⇒ 旧版精确 tap 打不开 |
| 本单 issue `#1005` | **不在未闭环内** | `/status` 未闭环 120 条里 `#1004` 在、`#1005` 不在（同 `check:device_catchup_poll` 未闭环=0） |
| 修复态 | **在主仓（=第二实例提交时已 FF）** | `git rev-parse main` 曾 = `4246e5a`（含 `e9e65b0`）；工位本体 md5 `fb5047…` 与 `main:…` 逐字一致 |
| 同类残留 | **他单边界** | `dev("tap", PROFILE)` 仍存于 `device_gw_restart`(M-805)/`device_unread_pill`(M-818)/`device_keyboard_scroll`(M-901)/`device_receipts`（无 story），第 4 节 |

## 1. 官方验收绿（本实例当堂跑出，§3 第 3 实例未取得的读数）

```
$ cd /home/user/hermes_space/wt/android && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_catchup_poll \
    --root /home/user/hermes_space/wt/android --wait --timeout 900
run 20261210-160531-6fb6 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-811
verdict=green exit=0  79.2s
  device_catchup_poll  ok
    screen=['poll-1796890024', ' · ', 'poll-node-1796890024', 'Back', 'Share', 'connecting…',
            'Unknown — send /model to see', 'Load earlier messages', 'Today',
            'seed line', 'silent probe 0', 'silent probe 1']
```

期望 vs 实测：`chat opens`（`seed line` 在屏）与 catch-up（`silent probe 0/1` 都在屏）两条断言皆 PASS，`fails=0`。

> 注：工位 `ops/` 无 `hlops`（只有 42 个转发壳 + `release-version.txt`）；hlops 真身在治理仓
> `~/hermes_space/hermeslink-infra/ops/hlops`（ro 挂载）。story 提示词的相对路径 `ops/hlops` 在 lane 沙箱里解析不到。

## 2. 红的逐条定性（带 md5 / 时间戳证据，不打补丁）

| run | 时（12-10） | `root` | 本体的 md5（该 run 实际读的树） | 与修复关系 | 红形状 | 定性 |
|---|---|---|---|---|---|---|
| `20261210-153910-84e6` | 15:39:10 | 工位 | `df10b8…`（`e9e65b0~1`，修复前） | **早于修复提交 15:54:38** | 会话头 `…'Back','Share','unknown'`，无 `seed line` | **夹具旧码**：固定 sleep 等就绪不足 |
| `20261210-155854-826b` | 15:58:54 | `""`=主仓 | `df10b8…`（`3749016:…`=修复前） | 主仓 **15:59:48** 才 FF→修复 | `['New conversation','poll-…','poll-node-… · offline','cc-…','Cancel']` 列表/搜索态 | **旧码（状态）**：跑在尚未并修复的主仓 |

关键时间线（`git reflog show --date=iso main`）：

```
e9e65b0  fix(gates): M-811 device_catchup_poll 开场改深链打开 + 有界轮询   2026-12-10 15:54:38 +0800  (lane/android)
4246e5a  main@{…}: merge lane/android: Fast-forward                        2026-12-10 15:59:48 +0800  (主仓）
20261210-155854-826b  起跑 15:58:54  <  15:59:48  ⇒ 读到的 main 仍是修复前 3749016
```

### 订正第 3 实例 §1.2

第 3 实例把 `826b` 判为「**同一棵树**（`root=""`）54 秒后即转绿 ⇒ 靶上执行层抖动的环境红」。
**`root=""` 那棵树在这 54 秒里变了**：主仓 15:59:48 由 `3749016`（md5 `df10b8…`，修复前）Fast-forward
到 `4246e5a`（md5 `fb5047…`，修复后）。所以 `826b` 红 = 跑在**尚未并修复的主仓旧码**上，不是「同码并发争靶」；
`223e` 绿则恰好落在主仓 FF 之后（15:59:48）。并发争靶只是叠加噪声，非该红的充分/主因。

## 3. 根因（这一类为什么会发生 / 同类还有哪些）

- **为什么会发生**：设备夹具用 `dev("tap", PROFILE)` 走 `emu_ui.py` 的**精确等值**匹配（`value == needle`），
  而会话列表行标题是 `displayTitle = "node · profile"`（`app/…/GatewayApi.kt` + `ContactsScreen.kt`），
  profile 从不是独立文本节点 ⇒ tap 恒 `NOT-FOUND`、会话打不开；再叠一个**固定 sleep**等就绪，
  冷启/入站渲染慢时即被判红。**修法**：改用 App 自己的深链 extra（`hl_open_profile`/`hl_open_node`，
  `MainActivity.kt:413-414 handleOpenIntent`）+ **有界轮询**到目标文案出现，修在 `e9e65b0`（本单自身文件）。
- **同类还有哪些**（一次清干净的对象）：同模式的 `dev("tap", PROFILE)` 仍在其它门禁里（第 4 节）。
  它们各有各的 story（M-805/M-818/M-901）或无 story（`device_receipts`），属**他单边界**，本单不改（见 §5）。
- **只能局部修？** 否——本单在**自身文件**里根治（不是打补丁）。其它门禁的同类模式留给各自 story，避免跨单改判据。

## 4. 同类残留（仅记账，未改）

`grep -rln 'dev("tap", PROFILE)' gw/tests/*.py`（排除报告/注释/`__pycache__`）：

| 文件:行 | 归属 | 本单处置 |
|---|---|---|
| `gw/tests/device_gw_restart.py:233` | M-805 | 他单边界，不改 |
| `gw/tests/device_unread_pill.py:76,85` | M-818 | 他单边界，不改 |
| `gw/tests/device_keyboard_scroll.py:102,105` | M-901 | 他单边界，不改 |
| `gw/tests/device_receipts.py:113` | （无 story） | 记录，交协调者 |
| `gw/tests/device_handoff_stop_first.py:226` | M-523(done) | 已有 `tap-contains` 兜底，非同类 |

本单本体 `device_catchup_poll.py` 已无 `dev("tap", PROFILE)`（`grep` 命中仅在注释 §:145）。

## 5. 抖动记账（口径：`/runs/<id>`；`root`=工位或主仓；P=ok / F=FAIL）

| 时（12-10） | run | actor | root | 秒 | 形状 | 读法 |
|---|---|---|---|---|---|---|
| 15:39:10 | `20261210-153910-84e6` | android | 工位 | 130.9 | **F** 会话头无 `seed line` | 夹具旧码（修复前本体） |
| 15:53:49 | `20261210-155349-fd63` | android | 工位 | 64.8 | **P** `seed line`+`silent probe 0/1` | 判据绿（第 2 实例） |
| 15:58:54 | `20261210-155854-826b` | ops | 主仓 | 111.3 | **F** 列表/搜索态 | 旧码（主仓 FF 前） |
| 15:59:48 | `20261210-155948-223e` | hermes | 主仓 | 84.5 | **P** `seed line`+`silent probe 0/1` | 判据绿（主仓 FF 后） |
| 16:05:31 | `20261210-160531-6fb6` | android | 工位 | 79.2 | **P** `seed line`+`silent probe 0/1` | **本实例官方绿** |

两次 F 全部可归到**修复前本体**（`df10b8…`）；修复后（`fb5047…`）三次全绿（`fd63`/`223e`/`6fb6`）。
历史 `#1005` 的 4 次红（`143401-5dec`/`145103-07a5`/`151914-482e`/`153452-bd4d`，见前序报告 §1.1）同属「打开/等就绪」层，
即同一夹具类。**不是产品红**：无任何产品断言回归形态，修复后绿。

## 6. 改了哪些文件（file:line / commit）

| 文件 | 改点 |
|---|---|
| `gw/tests/M-811-android-fourth-instance-20261210.md` | 本复核报告（新增，**仅此一个文件**） |

- 本实例**未改**任何代码 / 断言 / 阈值 / 样例；`git diff` 对 `gw/tests/device_catchup_poll.py` 为空（修复已提交）。
- 未动 `app/`、`ops/`（无写权）、`macos/`、`ios/`、`gw/hermeslink_gateway/`；未 git push、未重启服务、未发版、
  未整轮扫、未往真实会话发消息；未读/打印任何密钥类文件与网关 env 值。

## 7. 未验证 / 边界（状态，非故障）

- **清 staging 残留后的稳定绿：未测** —— 清库 / 修 `prune_test_nodes.py` 前缀 / 重配靶 / 停并发实例
  均不在 `gw/tests`+`app` 边界内，交回环境处置。
- **他单边界同类残留（§4）：未改** —— 属 M-805 / M-818 / M-901 与无 story 的 `device_receipts`。
- **主仓态（`root=""`）本实例未复跑** —— 绿读数取自 `--root 工位`（§1）；主仓态另有 `223e`（15:59:48，FF 后）为绿。
- **并发重复派单**：本实例运行期间第 3 实例于 16:07:27 提交 `84013cf`（同一工位）。两实例均未改代码，互不冲突
  （本报告为独立文件名）。工位另有 7 个**非本单**未跟踪文件（`M-798-*`、`M-803-*`×3、`M-804-*`、`M-805-*`、
  `decisions_scoped_test.py`），非本单产物，未动，交协调者处置。

BLOCKED: 无（本单夹具类已在 `e9e65b0` 自身文件根治，本实例当堂跑出官方绿 `20261210-160531-6fb6`）。
残余红全部归因于**修复前本体**（`84e6`=修复前工位、`826b`=主仓 FF 前旧码）+ 环境噪声（staging 残留 / 并发争靶），
非产品、非当前夹具。

Gate: device_catchup_poll

Lane: android
