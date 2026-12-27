# M-811 · 第五实例复核（链 hold 的未挂单红 device_catchup_poll）· 2026-12-10

角色：android lane 第五实例（story M-811，工位 `/home/user/hermes_space/wt/android-4`，分支 `lane/android`，
租约 `c9935f4a3fed android/M-811 paths=gw/tests, app`，worktree `/home/user/hermes_space/wt/android-4`）。
`verify_gates=device_catchup_poll`，迭代 `IT-2026-11-15-FIX-3`。本实例 env 有 `HLOPS_TOKEN` +
`HLOPS_ATTEMPT_ID` + `HL_DEVICE_HOLDER=lane-android-M-811`，故**当堂跑了官方验收**。
**未改任何代码 / 判据 / 断言 / 阈值**，只新增本报告。

## 0. 结论先行（逐条定性）

| 项 | 定性 | 依据（本实例实测） |
|---|---|---|
| 判据现状 | **绿** | run `20261210-213451-422a`（`--root` 工位）、actor=android、`exit_code=0`、111.4s，gate_row `ok`，screen 含 `seed line` + `silent probe 0` + `silent probe 1` |
| 前置红（`#1005`） | **夹具（已修，不可复现）** | 旧版用 `dev("tap", PROFILE)` 精确文本打开会话（列表行标题 `node · profile`，profile 从不是独立文本节点 ⇒ `NOT-FOUND`）+ 固定 sleep 等就绪；修复 `e9e65b0` 已在 HEAD ⇒ 当前 HEAD 无法复现红 |
| 当前 HEAD / main | **含修复，且两者同树** | `git rev-parse HEAD` = `git rev-parse main` = `172967b`；`e9e65b0` 是 HEAD 祖先；本体 md5 `fb5047…` 与 `main:…` 逐字一致 |
| 同类残留 | **他单边界，未改** | `dev("tap", PROFILE)` 仍在 `device_gw_restart`(M-805)/`device_unread_pill`(M-818)/`device_keyboard_scroll`(M-901)/`device_receipts`（无 story） |
| 本单 issue | **不在未闭环窗口** | `hlops status --json` 按 `opened_at DESC` 返回的 50 条未闭环里，`signature` / 正文含 `catchup` 的 **0 条** |

判据 3 条断言（`chat opens` / `rows stored without a broadcast` / `catch-up on entry`）逐字未动（§3）。

## 1. 官方验收绿（本实例当堂跑出）

```
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_catchup_poll \
    --root /home/user/hermes_space/wt/android-4 --wait --timeout 900
run 20261210-213451-422a 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-811
verdict=green exit=0 log=/home/user/hermes_space/hlopstate/runs/20261210-213451-422a.log
  device_catchup_poll  ok  screen=['poll-1796910413',' · ','poll-node-1796910413','Back','Share',
        'unknown','Unknown — send /model to see','Load earlier messages','Today',
        'seed line','silent probe 0','silent probe 1']  111.4s
EXIT=0
```

期望 vs 实测：`chat opens`（`seed line` 在屏）与 catch-up（`silent probe 0` / `silent probe 1` 都在屏）
两条断言皆 PASS，`fails=0`。

> 说明：工位 `ops/` 无 `hlops`（只有 42 个转发壳 + `release-version.txt`）；hlops 真身在治理仓
> `~/hermes_space/hermeslink-infra/ops/hlops`（ro 挂载）。`--root` 用工位树；因工位与主仓同 commit
> （`172967b`）且本体 md5 一致，该读数对主仓态同样成立。

## 2. 前序红读数（继承，未独立复核）

`#1005` 的 4 次红（取自前序报告 §1.1 的账本读数；本实例的 run log 目录 `hlopstate/` 未挂进沙箱，
**无法独立复核**）：

```
20261210-143401-5dec  FAIL  86.6s   会话列表页（含 poll 会话但没打开）
20261210-145103-07a5  FAIL 103.0s   会话已开、connecting…、行未渲
20261210-151914-482e  FAIL  79.9s   会话列表页（无 poll 会话）
20261210-153452-bd4d  FAIL  97.6s   会话列表页（"chat opens" 断言）
```

4 次全部停在「会话打开 / 行就绪」层 —— **夹具**（旧版精确文本 tap + 固定 sleep），非产品断言回归。

## 3. 修复态（未改，已在 HEAD）

```
$ md5sum gw/tests/device_catchup_poll.py                    # fb5047393584b8a79f9cfa3d49ac2670
$ git show main:gw/tests/device_catchup_poll.py | md5sum    # fb5047393584b8a79f9cfa3d49ac2670（同）
$ grep -cE '^\s*check\(' gw/tests/device_catchup_poll.py    # 3
$ git merge-base --is-ancestor e9e65b0 HEAD                 # rc=0（修复是 HEAD 祖先）
$ git diff HEAD --stat                                       # 空（无未提交改动）
```

修复内容（`e9e65b0`）：`open_chat()` 用 App 深链 extra（`hl_open_profile`/`hl_open_node`，
`MainActivity.handleOpenIntent` 契约）+ 有界轮询到目标文案，替换旧版「精确文本 tap + 固定 sleep」。
**断言 / 阈值 / 样例一字未改**。

## 4. 抖动记账（口径：`/runs/<id>`；P=ok / F=FAIL）

| 时（12-10） | run | actor | root | 秒 | 形状 | 读法 |
|---|---|---|---|---|---|---|
| 14:34 | `20261210-143401-5dec` | ops | 主仓 | 86.6 | **F** 列表页 | 夹具旧码 |
| 14:51 | `20261210-145103-07a5` | ops | 主仓 | 103.0 | **F** 会话开、行未渲 | 夹具旧码 |
| 15:19 | `20261210-151914-482e` | ops | 主仓 | 79.9 | **F** 列表页 | 夹具旧码 |
| 15:34 | `20261210-153452-bd4d` | ops | 主仓 | 97.6 | **F** 列表页 | 夹具旧码 |
| 15:53 | `20261210-155349-fd63` | android | 工位 | 64.8 | **P** | 修复后绿 |
| 15:59 | `20261210-155948-223e` | hermes | 主仓 | 84.5 | **P** | 主仓 FF 后绿 |
| 16:05 | `20261210-160531-6fb6` | android | 工位 | 79.2 | **P** | 修复后绿 |
| **21:34** | **`20261210-213451-422a`** | **android** | **工位** | **111.4** | **P** | **本实例官方绿** |

前 4 次 F 均可归到修复前的本体（`e9e65b0~1`）；修复后 4 次全绿。红→绿翻转由修复提交解释，
**非产品红**。残余环境噪声（staging 残留拖慢 App 入站渲染 / 并发 device gate 争同一台 m1-avd）
叠加在上，但不改变定性（本实例与并发 `device_approval_shade` run 同窗口仍绿）。

## 5. 改了哪些文件（file:line / commit）

| 文件 | 改点 |
|---|---|
| `gw/tests/M-811-android-fifth-instance-20261210.md` | 本复核报告（新增，**仅此一个文件**） |

- 本实例**未改**任何代码 / 断言 / 阈值 / 样例；`git diff HEAD` 对 `gw/tests/device_catchup_poll.py` 为空。
- 未动 `app/`、`ops/`（禁改）、`macos/`、`ios/`、`gw/hermeslink_gateway/`；未 git push、未重启服务、
  未发版、未整轮扫、未往真实会话发消息；未读/打印任何密钥类文件与网关 env 值。

## 6. 未验证 / 边界（状态，非故障）

- **前序 4 次红读数未独立复核**：run log 目录（`~/hermes_space/hlopstate/`）未挂进本沙箱，
  `hlops status` 只返回最近 12 条 run（无 catchup）；`#1005` 的 run id 取自前序报告，属**继承读数**。
- **主仓态（`root=""`）本实例未单独复跑**：因工位与主仓同 commit（`172967b`）、本体 md5 一致，
  工位绿读数对主仓成立（§1 说明）。
- **清 staging 残留后的稳定绿：未测** —— 清库 / 修 `prune_test_nodes.py` 前缀 / 重配靶 / 停并发实例
  均不在 `gw/tests`+`app` 边界内，交回环境处置。
- **他单边界同类残留（§0）：未改** —— 属 M-805 / M-818 / M-901 与无 story 的 `device_receipts`。

BLOCKED: 无（本单夹具类已在 `e9e65b0` 自身文件根治；本实例当堂跑出官方绿 `20261210-213451-422a`）。
当前 HEAD 无红可复现，`#1005` 未闭环条数 0。

Gate: device_catchup_poll

Lane: android
