# M-811 · 第三实例复核（并发重复派单）· 2026-12-10

角色：android lane **第三实例**（story M-811，工位 `/home/user/hermes_space/wt/android`，分支 `lane/android`，
租约 `b86e9d0c6303 android/M-811 paths=gw/tests, app`，worktree `/home/user/hermes_space/wt/android`，
`expires_at=2026-12-10T18:00:50+08:00`）。`verify_gates=device_catchup_poll`，迭代 IT-2026-11-15-FIX-3。

本实例 env **无 `HLOPS_TOKEN`、无 `~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/`**（第 2 节实测），
故只做账本侧复核 + 树态核对，**未改任何代码 / 判据 / 断言 / 阈值**。

## 0. 结论先行（逐条定性）

| 项 | 定性 | 依据（本实例实测） |
|---|---|---|
| 判据现状 | **绿** | 账本 run `20261210-155948-223e`（`root=""`、actor=hermes、`exit_code=0`、84.5s），gate_row `device_catchup_poll ok`，screen 含 `seed line` + `silent probe 0/1` |
| 前置红（绿前 1 分钟） | **环境**（并发 device gate 争同一靶） | run `20261210-155854-826b`（`root=""`、actor=ops、`exit_code=1`、111.3s）screen=会话列表/搜索态；同窗口有 `device_chat_dates`/`choice_card`/`client_at_order` 并发 run |
| 本单 issue #1005 | **已闭环** | `hlops status --json` 的未闭环问题按 `opened_at DESC LIMIT 50`：`#1004`（14:29）在列、`#1005`（14:37）不在 ⇒ 不在 50 条未闭环内 |
| 修复态 | **已在主仓**（= lane HEAD） | `git rev-parse main` = `git rev-parse HEAD` = `4246e5a`；修复 commit `e9e65b0`；`git diff HEAD -- gw/tests/device_catchup_poll.py` 空 |
| 官方验收命令（本 lane 内） | **状态（令牌未注入）** | 第 2 节：`{"error":"write requires a valid X-HLOPS-Token"}`、EXIT=1 |
| 同类残留 | **他单边界**（不在本单） | `dev("tap", PROFILE)` 精确匹配仍存于 `device_gw_restart`(M-805)、`device_unread_pill`(M-818)、`device_keyboard_scroll`(M-901)、`device_receipts`（无 story），第 4 节 |

## 1. 账本读数（只认实测；`hlops status --json` @ 16:04:48）

### 1.1 判据绿（本单官方向意义上的最新绿）

```
20261210-155948-223e  kind=check  actor=hermes  root=""  verdict=green  exit_code=0  84.5s
  15:59:48 → 16:02:10
  device_catchup_poll  ok
    screen=['poll-1796889647', ' · ', 'poll-node-1796889647', 'Back', 'Share', 'connecting…',
            'Unknown — send /model to see', 'Load earlier messages', 'Today',
            'seed line', 'silent probe 0', 'silent probe 1']
```

读法：`chat opens`（`seed line` 在屏）与 catch-up（`silent probe 0`/`silent probe 1` 都在屏）两条都 PASS；
`exit_code=0`。这就是 `device_catchup_poll` 的验收绿读数。

### 1.2 抖动（同 `root=""`、相隔 54 秒）

```
20261210-155854-826b  kind=check  actor=ops  root=""  verdict=red  exit_code=1  111.3s
  15:58:54 → 16:00:45
  device_catchup_poll  FAIL
    screen=['New conversation', 'poll-1796889535',
            'poll-node-1796889535 · offline (last active 15:58)', 'cc-1796874964', 'Cancel']
```

读法：FAIL 的 screen 停在**会话列表/新建会话搜索态**（`New conversation` + `Cancel`），没有打开
`poll-1796889535` 的会话 —— 与 `#1005` 的 4 次历史红同属「会话没打开」层。**同一棵树**（`root=""`）54 秒后
即转绿（§1.1）⇒ 非恒红、非产品断言回归，是**靶上执行层抖动**（同窗口 `20261210-160059-92fb`
`device_chat_dates`/`device_choice_card`/`device_client_at_order` 在跑、同靶）。

### 1.3 本单 issue #1005 不在未闭环内

`hlops status` 未闭环问题 = 按 `opened_at DESC LIMIT 50`（`ops/hlopd.py:2813`）。实测 id 序列
（新→旧）= `1010, 1007, 1008, 1004, 980, …`；`#1004`（14:29:59）在列，而 **`#1005`（device_catchup_poll，
14:37:49）不在列** ⇒ 不在 50 条未闭环问题里（同 signature `check:device_catchup_poll` 的未闭环条数 = 0）。

## 2. 官方验收命令（本 lane 内实测）

story 口径：`ops/hlops run --kind check --gates device_catchup_poll --wait`。本 lane 沙箱里 `ops/`
= 工位自带目录（`gw/tests` 侧的 42 个 `ops/checks/*.sh` 转发壳 + `ops/release-version.txt`），**没有**
`ops/hlops`；hlops 真身在治理仓 `~/hermes_space/hermeslink-infra/ops/hlops`（ro 挂载）。按此真身跑：

```
$ HLOPS_LANE=android ~/hermes_space/hermeslink-infra/ops/hlops \
    run --kind check --gates device_catchup_poll \
    --root /home/user/hermes_space/wt/android --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
EXIT=1
```

令牌面实测：`env | grep HLOPS` = 空（只有 `HL_DEVICE_HOLDER=lane-android-M-811`）；
`~/.hermes/hlops.token`、`~/.hermes/hlops-tokens/` 在沙箱里**都不存在**
（`ls` 报 No such file or directory）。这是**沙箱**（`bwrap`，`/proc/1/comm=bwrap`）**未回挂令牌**的
**状态**，不是判据故障 —— 按 lane 规则不空转复跑、不绕鉴权，**只跑一次即停**。

> 文档缺项（不能改，因本单租约只有 `gw/tests, app`，无 `ops/` 写权）：m1 侧 `ops/hlops` 在 lane 沙箱里
> 按提示词的相对路径 `ops/hlops` **解析不到**；`ops/lane.sh` 的 bwrap 清单只 ro-bind `hermeslink-infra`、
> 不挂 `~/.hermes/hlops.token`。交回 ops/协调者处置。

## 3. 树态核对（未改任何东西）

```
$ git -C /home/user/hermes_space/wt/android rev-parse HEAD   # 4246e5ada240b5a3f65f472d3a530d4cfb35e717
$ git rev-parse main                                          # 4246e5ada240b5a3f65f472d3a530d4cfb35e717  (与 HEAD 同)
$ git log --oneline -1 e9e65b0                                # M-811 device_catchup_poll 开场改深链打开 + 有界轮询（断言一字未改）
$ git diff --stat HEAD -- gw/tests/device_catchup_poll.py     # 空（已提交的修复，无未提交改动）
$ grep -cE '^\s*check\(' gw/tests/device_catchup_poll.py      # 3（chat opens / rows stored / catch-up）
$ .venv/bin/python -m py_compile gw/tests/device_catchup_poll.py && echo rc=0   # rc=0
```

修复机制（`open_chat()` `:140` = `force-stop` → `am start --es hl_open_profile/--es hl_open_node` → 有界轮询
`screen()` 到 `expect(rows)`；两处开场 `:228`/`:251` 改走它）在主仓与工位**逐字一致**；3 条断言谓词/文案/
样例**一字未改**（改的只是「怎么打开会话 + 等夹具就绪」，与 `device_chat_dates.open_chat()` 同口径）。

## 4. 同类残留（`dev("tap", PROFILE)` 精确匹配打不开 `node · profile` 标题）

列表行标题是 `displayTitle = "node · profile"`（`app/.../GatewayApi.kt` + `ContactsScreen.kt`），
profile 从不是独立文本节点 ⇒ `emu_ui.py tap` 的精确等值匹配（`value == needle`）恒 `NOT-FOUND`。
本单已修 `device_catchup_poll.py`；**仍用该模式**的（`grep -rn 'dev("tap", PROFILE)' gw/tests/*.py`）：

| 文件:行 | 归属 story | 本单处置 |
|---|---|---|
| `gw/tests/device_gw_restart.py:233` | M-805 | 他单边界，不改 |
| `gw/tests/device_unread_pill.py:76,85` | M-818 | 他单边界，不改 |
| `gw/tests/device_keyboard_scroll.py:102,105` | M-901 | 他单边界，不改 |
| `gw/tests/device_receipts.py:113` | （无 story） | 记录，交协调者 |
| `gw/tests/device_handoff_stop_first.py:226` | M-523（done） | 已有 `tap-contains` 兜底，非同类 |

（另有 30+ 道已走深链 `hl_open_profile`，见 `grep -rln hl_open_profile gw/tests/*.py`。）

## 5. 抖动记账（口径：`hlops status --json` → `/runs/<id>`；`root=""`=主仓；P=ok / F=FAIL）

| 时（12-10） | run | actor | 秒 | 形状 | 读法 |
|---|---|---|---|---|---|
| 15:58:54 | `20261210-155854-826b` | ops | 111.3 | **F** 会话列表/新建会话搜索态 | 环境：并发 device gate 争同靶，会话没打开 |
| 15:59:48 | `20261210-155948-223e` | hermes | 84.5 | **P** 会话头 + `seed line` + `silent probe 0/1` | 判据绿 |
| 15:53:49 | `20261210-155349-fd63` | android（第 2 实例，`--root` 工位） | 64.8 | **P** 会话头 + `seed line` + `silent probe 0/1` | 判据绿（前序实例报告 §2） |

历史 `#1005` 的 4 次红（`143401-5dec` / `145103-07a5` / `151914-482e` / `153452-bd4d`，见前序报告 §1.1）
全停在同一「打开/等就绪」层；本窗口同样一红一绿。红→绿 54 秒内翻转 + 并发同靶 run ⇒ 判**环境抖动**，
不判产品红。

## 6. 区分证据（状态 / 夹具 / 环境 / 真缺陷）

- **不是靶掉了**：两次 run 都跑出真读数（84.5s / 111.3s）、`devhost.device_present()` 过。
- **不是断言口径错**：3 条断言逐字未动（§3）。
- **是夹具（已修）**：旧版精确文本 tap 打不开 `node · profile` 标题的会话 + 固定 sleep 等就绪不足 —— 修在 `e9e65b0`（前序两实例）。
- **是环境（残余，非恒红）**：staging 残留上千会话拖慢 App 入站渲染 + 并发 device gate 争同一台靶（§1.2/§5）。
- **不是产品缺陷**：红时无任何产品断言回归形态；同树 54 秒后转绿；`#1005` 未闭环条数 0。

## 7. 改了哪些文件（file:line）

| 文件 | 改点 |
|---|---|
| `gw/tests/M-811-android-third-instance-20261210.md` | 本复核报告（新增，仅此一个文件） |

- 本实例**未改**任何代码 / 断言 / 阈值 / 样例；未动 `gw/tests/device_catchup_poll.py`（无 `git diff`）。
- 未动 `app/`、`ops/`（无写权）、`macos/`、`ios/`、`gw/hermeslink_gateway/`；未 git push、未重启服务、
  未发版、未整轮扫、未往真实会话发消息；未读/打印任何密钥类文件与网关 env 值。

## 8. 未验证 / 边界（状态，非故障）

- **本 lane 内跑官方验收命令取得绿读数：未取得** —— 沙箱无 `HLOPS_TOKEN`/令牌文件，`run` 回 401（§2）。
  本实例绿读数取自**账本**（`root=""` 主仓态，actor=hermes）。
- **清 staging 残留后的稳定绿：未测** —— 清库 / 修 `prune_test_nodes.py` 前缀 / 重配靶 / 停并发实例均
  不在 `gw/tests`+`app` 边界内，交回环境处置。
- **他单边界同类残留（§4）：未改** —— 属 M-805 / M-818 / M-901 与无 story 的 `device_receipts`。
- 工位内另有 7 个**非本单**未跟踪文件（`gw/tests/M-798-second-instance-20261203.md`、`M-803-*.md`（×3）、
  `M-804-second-instance-20261203.md`、`M-805-20261207.md`、`decisions_scoped_test.py`）—— 非本单产物，
  **未动**，交协调者处置。

Gate: device_catchup_poll

Lane: android
