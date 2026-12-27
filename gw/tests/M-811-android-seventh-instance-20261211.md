# M-811 · android-4 第七实例复核 · device_catchup_poll · 2026-12-11

角色：HermesLink **android lane**（story M-811，迭代 `IT-2026-11-15-FIX-3`）。
工位 `/home/user/hermes_space/wt/android-4`（分支 `lane/android`）。
租约 `ab640bc9e418`：`lane=android / story=M-811 / paths=gw/tests, app / worktree=<工位>`，
`GET :7799/lease/check?paths=gw/tests&cwd=<工位>` 实测 `covered=true`，`expires_at=2026-12-11T02:09:45`。

本实例**未改任何产品码 / 夹具 / 判据 / 断言 / 阈值 / 观察窗 / 样例**，只新增本报告。
`grep -cE '^\s*check\(' gw/tests/device_catchup_poll.py` = **3**，**判据一字未改（未放宽）**。

> 环境差异（与第六实例报告不同）：本沙箱**有** `HLOPS_TOKEN` 且设备靶 `gavin@m1 / emulator-5554` 在线
> ⇒ 本实例**当堂跑通了 story 的验收命令**（§1），不是只引账本。

## 0. 结论先行（逐条定性）

| 项 | 定性 | 依据（本实例当堂实测） |
|---|---|---|
| 判据现状 | **绿** | 验收命令 `ops/hlops run --kind check --gates device_catchup_poll --wait` → `run 20261211-002003-8e69`，`verdict=green exit=0`（§1）；另工位态 `--root <工位>` → `run 20261211-001101-a98e`，`verdict=green exit=0` |
| 历史「链 hold 未挂单红」 | **环境（坏扫窗口），非本道缺陷** | `sweep-nightly-20261203-033003.json`：65 道 **31 道 failed**（`device_catchup_poll.py` 510s 在列）——整轮 wedge，非本道特有（§3） |
| 修复态 | **在 HEAD 且主仓**（不可复现） | 本体 blob `4bf124cd…` `HEAD` 与 `main` 逐字一致；`e9e65b0`（深链 + 有界轮询）/`9018ef0`（Store 走被测树）均为 HEAD 祖先（§4） |
| 本单问题单 | **无未闭环** | `/status` 未闭环 50 条中 `catchup` 命中 0 |
| 抖动 | **真实存在，全部可解释** | sweep 4 次 3P/1F（唯一 F = 坏扫窗口）；本实例两次 run 的**门体**耗时 57.9s / 57.4s，但 run 墙钟含**设备锁排队**（§5） |

## 1. 验收命令当堂读数（唯一验收口径）—— **绿**

```
$ cd /home/user/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_catchup_poll --wait
run 20261211-002003-8e69 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-811
verdict=green exit=0  log=/home/user/hermes_space/hlopstate/runs/20261211-002003-8e69.log
  device_catchup_poll   ok  57.4s
  screen=['poll-1796919702',' · ','poll-node-1796919702','Back','Share','unknown',
          'Unknown — send /model to see','Load earlier messages','Today',
          'seed line','silent probe 0','silent probe 1']
```

工位态（被测树 = 本工位，`--root` 指本工位）同样绿：

```
$ ops/hlops run --kind check --gates device_catchup_poll --root /home/user/hermes_space/wt/android-4 --wait
run 20261211-001101-a98e  exit=0  green  门体 57.9s
  screen=[…,'seed line','silent probe 0','silent probe 1']
```

`GET :7799/runs/<id>` 对账（本实例当堂读）：

| run | root | verdict | exit | started → ended |
|---|---|---|---|---|
| `20261211-002003-8e69` | `""`（主仓） | green | 0 | 00:20:03 → 00:22:38 |
| `20261211-001101-a98e` | `/home/user/hermes_space/wt/android-4` | green | 0 | 00:11:01 → 00:18:42 |

期望 vs 实测（判据 3 条断言）：`chat opens`（`seed line` 在屏）✓、
`rows stored without a broadcast`（本体写库后返回）✓、`without a broadcast, a cold start still
surfaces the rows (catch-up on entry)`（`silent probe 0`/`silent probe 1` 在屏）✓ —— `fails=0`。

## 2. 判据现状（未改）

本体 `gw/tests/device_catchup_poll.py`：`open_chat()` 用 App 深链 extra
`hl_open_profile`/`hl_open_node` 打开会话 + **有界轮询**等到目标文案（:156-165），不再用旧版
`dev("tap", PROFILE)` 精确文本匹配 + 固定 sleep。断言 3 条保持原样。

## 3. 历史红逐条定性

**账本 / sweep 窗口内的 `device_catchup_poll`**（`ops/state/sweep-*.json`，目标均 `gavin@m1 / emulator-5554`）：

| 扫档 | main_sha | 读数 | 定性 |
|---|---|---|---|
| `nightly-20261201-111913` | `4d1fe251` | P 124.0s | 绿 |
| `nightly-20261202-033000` | `979ee379` | P 317.0s | 绿（慢，但过） |
| `nightly-20261203-033003` | `f9e6c12b` | **F 510.0s** | **环境（坏扫窗口）**：同轮 65 道 **31 道 failed**（`device_pairing_intent` 109s、`device_notif_denied` 644s、`device_storage_cleanup` 401s …）⇒ 整轮 wedge，非本道特有 |
| `nightly-20261203-094354` | `b76d7fdf` | P 136.0s | 绿；gate log `PASS count: 3` / `failed gates: 0` |
| `nightly-20261204..09`（mini 分片） | — | **未测** | 分片文件 `gates` 为空，**不含** device_catchup_poll 行 |

`nightly-20261203-033003` 计数（本实例复算）：`total 65 / passed 34 / failed 31`。

**前序报告已定性的红**（继承读数，本沙箱看不到 `hlopstate/runs/`）：12-10 的 4–6 次红均为**夹具旧码**
（修复前本体 `dev("tap", PROFILE)` 精确等值匹配，而列表行标题是 `displayTitle="node · profile"` ⇒ tap 恒
`NOT-FOUND`，会话打不开，再叠固定 sleep）。修复提交见 §4，均在 HEAD 祖先。

## 4. 修复态（未改，已在 HEAD 且主仓）

```
$ git rev-parse --short HEAD                 # 388b121（= 本工位）
$ git rev-parse --short main                 # 3194a5d
$ git rev-parse HEAD:gw/tests/device_catchup_poll.py   # 4bf124cd886d2f8ad302c2299b5e9b954ca1d398
$ git rev-parse main:gw/tests/device_catchup_poll.py   # 4bf124cd…（同）
$ git diff --stat main -- gw/tests/device_catchup_poll.py gw/tests/devhost.py   # 空（两端一致）
$ grep -cE '^\s*check\(' gw/tests/device_catchup_poll.py   # 3
$ git merge-base --is-ancestor e9e65b0 HEAD && echo yes    # yes
$ git merge-base --is-ancestor 9018ef0 HEAD && echo yes    # yes
```

| 提交 | 改点（file:line） |
|---|---|
| `e9e65b0` | `gw/tests/device_catchup_poll.py:140-165` `open_chat()` 改深链 extra（:156-157）+ 有界轮询（:158-165） |
| `9018ef0` | 本体 `:236-238` `Store` 从被测树 `GW_DIR` 导入，不写死主仓路径 |

> 备注：本实例期间 HEAD 由 `3194a5d` 前进到 `388b121`（第六实例的 docs 提交，`2026-12-11T00:18:42`）
> —— 账本 `actor=android`，未改本体（`388b121` 仅新增 md）；本体 blob 前后一致。

## 5. 抖动记账

- **门体 vs 墙钟**：两次 run 的门体耗时 57.9s / 57.4s，但 run 墙钟分别 461s / 155s —— 差额是
  **设备锁排队**（设备是单消费者；期间另有 lane/run 占用 `m1:emulator-5554`，由 `HL_DEVICE_HOLDER` /
  `DEVICE_LOCK` 串行）。判据本身无慢化。
- **sweep**：4 次 3P/1F，唯一 F = 坏扫窗口（同期 31 道同红）；修复后 check run 连续绿。
- 全部抖动由「修复前旧本体」「环境（坏窗口 / 并发设备争用）」解释，**无证据指向产品断言回归**；未放宽判据。

## 6. 同类残留（他单边界，未动）

「精确文本 tap + 固定 sleep」旧写法仍在 `device_gw_restart`（M-805）、`device_unread_pill`（M-818）、
`device_keyboard_scroll`（M-901）等；属**他单边界**，本实例不改（避免跨单改判据 / 撞他人租约），仅登记。

## 7. 改了哪些文件

| 文件 | 改点 |
|---|---|
| `gw/tests/M-811-android-seventh-instance-20261211.md` | 本报告（新增，**仅此一个文件**） |

对 `gw/tests/device_catchup_poll.py` / `devhost.py` 的 `git diff HEAD` 为空（修复已在 HEAD）。
未动 `app/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`、`ops/`；未 git push、未重启服务、未发版、
未跑全量扫、未往真实会话发消息；未读/打印任何密钥类文件与网关 env 值。

## 8. 未验证 / 边界（状态，非故障）

- **`nightly-20261204..09` 分片**不含本道（`gates=[]`）⇒ 该窗口本道读数**未测**。
- **前序红 run log 未独立复核**：`hlopstate/runs/` 未挂进本沙箱，§3 下半表标「继承读数」。
- 「链 hold」当前不活跃：`release_chain.trace` 末次 `end` = 2026-12-04。

BLOCKED: 无（本单夹具类已在 `e9e65b0`/`9018ef0` 自身文件根治并进 HEAD/主仓；本实例当堂跑通验收命令
`20261211-002003-8e69` = green，`check(` 计数 3 未放宽，未闭环 catchup 单 0）。

Gate: device_catchup_poll

Lane: android
