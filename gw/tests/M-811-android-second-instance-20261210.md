# M-811 · 第二实例复核（并发重复派单）· 2026-12-10

角色：android lane **第二实例**（story M-811，本实例 env 有 `HLOPS_TOKEN` 与 `HLOPS_ATTEMPT_ID=1255`，
`HL_DEVICE_HOLDER=lane-android-M-811`；工位 `/home/user/hermes_space/wt/android`，分支 `lane/android`）。
`verify_gates=device_catchup_poll`。前序（本工位并发实例，`e9e65b0`，2026-12-10 15:54:38）已把
`gw/tests/device_catchup_poll.py` 的修复（深链打开 + 有界轮询）与报告 `M-811-android-20261210.md` 提交。

本实例**未改任何代码 / 判据 / 断言 / 阈值**，只做独立复核：① 当堂复现前置红；② **补出前序实例
BLOCKED 的官方验收绿读数**（前序沙箱无 hlopd 写令牌，其报告 §8 记「当堂验收绿读数未取得」）；
③ 并发 / 环境记账。

## 0. 结论先行

| 项 | 定性 | 依据（实测 run id / 断言实际值） |
|---|---|---|
| 前置红（本实例当堂复现） | **夹具**（固定窗口单次 dump + 点列表行，非产品） | run `20261210-153910-84e6` `FAIL` `chat opens` 130.9s，screen=会话头无 `seed line` |
| 修复后官方验收（本实例补出） | **绿** | run `20261210-155349-fd63` `green exit=0` 64.8s，screen 含 `seed line` + `silent probe 0/1` |
| 前序 `e9e65b0` 的修复 | 采纳（与兄弟门禁同口径，断言一字未改） | `git show e9e65b0 --stat` = `device_catchup_poll.py`(+33/−17) + 报告 |
| 残余环境红 | 记账（不在 `gw/tests`+`app` 边界） | staging 残留上千会话 + 并发 device gate 争同一台 m1-avd |

**关键补口**：前序实例的修复因沙箱**无写令牌**没能跑官方 `--kind check`（其 §8 记 BLOCKED「由协调者
`lane_land.sh` 复跑给出」）。本实例有令牌，**当场跑出 `device_catchup_poll` 的验收绿**（run `…fd63`），
把这条 BLOCKED 解掉。

## 1. 前置红（本实例当堂复现）

```
$ cd ~/hermes_space/wt/android && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_catchup_poll \
    --root /home/user/hermes_space/wt/android --wait
run 20261210-153910-84e6  verdict=red exit=1  130.9s
  device_catchup_poll  FAIL
    screen=['poll-1796885654', ' · ', 'poll-node-1796885654', 'Back', 'Share', 'unknown']
```

读法：`chat opens` 断言（`"seed line" in screen()`）读到会话头（profile / · / node / Back / Share），
**无** `seed line` ⇒ 会话已开但消息未在固定窗口渲染。与账本 `#1005` 的 4 次红（`143401-5dec` 列表页 /
`145103-07a5` `connecting…` / `151914-482e` 列表页无 poll 会话 / `153452-bd4d` 列表页）同属
「打开 + 等就绪」这一层，非产品断言。

## 2. 官方验收绿（本实例补出，前序 BLOCKED 的解）

修复本体在工位树（`e9e65b0` 已提交），`--kind check` 直接跑它：

```
$ cd ~/hermes_space/wt/android && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_catchup_poll \
    --root /home/user/hermes_space/wt/android --wait --timeout 560
run 20261210-155349-fd63  verdict=green exit=0  64.8s
  device_catchup_poll  ok
    screen=['poll-1796889367', ' · ', 'poll-node-1796889367', 'Back', 'Share', 'connecting…',
            'Unknown — send /model to see', 'Load earlier messages', 'Today',
            'seed line', 'silent probe 0', 'silent probe 1']
```

读法：`chat opens`（`seed line` 在屏）与 catch-up（`silent probe 0` / `silent probe 1` 都在屏）
两条断言都 PASS；`fails=0`。对照前置红 `…84e6`（同命令、同靶、`FAIL` 130.9s）⇒ 修复有效。

## 3. 独立复核（前序 `e9e65b0`）

```
$ git show e9e65b0 --stat
 gw/tests/device_catchup_poll.py       | 50 +++++++++...
 gw/tests/M-811-android-20261210.md    | ... (新增报告)
$ grep -cE 'check\(' gw/tests/device_catchup_poll.py       # 4（含 def check，= 3 条断言）
$ git show HEAD:gw/tests/device_catchup_poll.py | grep -n 'check('
   206/237  与工位逐字一致（chat opens / rows stored / catch-up）
$ .venv/bin/python -m py_compile gw/tests/device_catchup_poll.py   # rc=0
```

- 修复点（`open_chat()` `:140`；两处开场 `:228`/`:251` 改走它）与前序报告 §7 逐条对得上。
- 3 条断言（`chat opens` / `rows stored without a broadcast` / `catch-up on entry`）的谓词、文案、
  样例**一字未改**；改的只是「怎么打开会话（深链 extra `hl_open_profile`/`hl_open_node`）+ 等就绪
  （有界轮询 45s）」，同 `device_chat_dates.open_chat()` / M-812 口径。
- 本实例未再改代码（采纳前序修复），只补官方绿读数与复核。

## 4. 并发 / 环境记账

- **并发重复派单（本工位）**：前序实例（无 `HLOPS_ATTEMPT_ID` 的沙箱）于 15:54:38 提交 `e9e65b0`；
  本实例（attempt `1255`，有令牌）15:53:49 跑到官方绿 `…fd63`。两条 M-811 实例在同一工位并发。
  证据：本实例 session 起始（15:36）`git status` 无未提交改动，15:46 起 `device_catchup_poll.py` 出现
  本实例未做的改动（`git diff HEAD` +33/−17），15:54:38 变为提交 `e9e65b0`。
- **ops 侧同期 check**：`20261210-153452-bd4d`（`device_catchup_poll`，`root=""`，actor=ops）、
  `20261210-153642-b25f`（M-812 三道，`root=""`）——同靶 m1-avd，属该窗口设备执行层抖动（同 M-812 §4.3）。
- **环境（非 lane）**：staging 残留上千会话（logcat 逐条 `unread chat=…` 连刷 / contacts ~842KB）；
  清库 / 修 `prune_test_nodes.py` 前缀 / 停并发实例不在 `gw/tests`+`app` 边界内。

## 5. 改了哪些文件（file:line）

| 文件 | 改点 |
|---|---|
| `gw/tests/M-811-android-second-instance-20261210.md` | 本复核报告（新增，仅本文件） |

- 本实例**未改**任何代码 / 断言 / 阈值 / 样例，未与前序实例的提交冲突（新增独立文件名）。
- 未动 `app/`、`ops/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`；未 git push、未重启服务、未发版、
  未整轮扫、未往真实会话发消息；未读/打印任何密钥类文件与网关 env 值。

## 6. 未验证 / 边界（状态，非故障）

- **主仓态（`root=""`）的绿读数：未测** —— 需 `lane_land` 把 `lane/android` 并进主仓后由协调者复跑；
  本实例绿读数是 `--root` 固定树（§2）。
- **清 staging 残留后的稳定绿：未测** —— 清库 / 修前缀不在 `gw/tests`+`app` 边界内，交回环境处置。

Gate: device_catchup_poll

Lane: android
