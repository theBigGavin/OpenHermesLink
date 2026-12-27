# M-922 · 链 hold 的未挂单红：device_send_no_pill · android-11 · 第二实例 · 2026-12-12

角色：android lane（story M-922，工位 `/home/user/hermes_space/wt/android-11`，分支 `lane/android-11`）。
`verify_gates=[device_send_no_pill]`。本实例 env：`HL_DEVICE_HOLDER=lane-android-M-922`、`HLOPS_ATTEMPT_ID=1379`，
**带写令牌**（`HLOPS_TOKEN`），故本实例能真的通过官方入口跑判据（第一实例 `M-922-android-11-20261212.md` 当时无令牌、只能据落盘读数定性）。
读数只认实测：run id、逐条 PASS/FAIL、心跳 JSON、代码行号。

## 0. 结论（逐条定性）

| 层 | 定性 | 依据（实测读数） |
|---|---|---|
| **环境** | **是（主因，抖动）** | 链 hold 红 = `sweep-20261212-133532` 里本道 `rc=97`：`gate_logs/20261212-133532/device_send_no_pill.py.log` 是 `!! env: app never linked in 40s`（跑器 `env_repair` 40s 没等到 `linked (hello.ack)`），**本体一条断言都没跑**。同窗口同判据 4 轮绿（`114009@12:07`、`110920@11:28`、`003310@00:54`、`143254@14:54`）。链自己已判 `FLAKE-WAIVED`（`release-20261212-1316.log:54`）。 |
| **夹具** | 本工位**缺** main 的 M-813 自清（见 §2），但**非本红的触发器**且 main 已有 ⇒ 不宜在 lane 里重复补（见 §3）。 | `gw/tests/device_send_no_pill.py` vs `git show main:` 仅差 M-813 那段自清；main 有、工位无。 |
| **产品** | **不是** | 红发生时本体从未执行（0 断言行）；本实例官方入口 2 轮读数里绿的那轮逐条 PASS（§1）。 |

一句话：**本道红 = 环境/抖动**（`gavin@m1` 上 staging 拨号慢→「never linked」）；产品无缺件。

## 1. 复现（本实例带写令牌，官方入口真跑）

命令（判据口径，工位 `/home/user/hermes_space/wt/android-11`）：

```bash
cd ~/hermes_space/hermeslink-infra
HLOPS_LANE=android ./ops/hlops run --kind check --gates device_send_no_pill --wait
```

| 序 | run id | 靶 | 耗时 | 期望 | 实测 |
|---|---|---|---|---|---|
| 前(红,抖动) | `20261212-150611-edf6` | m1-avd | 131.6s | 绿(7 条断言) | **红 rc=1**：首条断言 `the probe chat is open at the tail` FAIL——读屏停在联系人列表（`Unknown — send /model to see` / 联系人 `np-node-…`），12s 窗口内没看到 `seed 11` |
| 后(绿) | `20261212-152312-feb2` | m1-avd | 93.3s | 绿(7 条断言) | **绿 rc=0**：`sent_node=['sent by me 1797060849'] last=[' · ','np-node-1797060849','online'] renders=[]` ⇒ 自己的消息在屏、↓ pill 未弹、视口钉尾 |
| 对照(绿) | `20261212-143254-1bce` | m1-avd | 84.4s | 绿(7 条断言) | **绿 rc=0**（主仓态，同批同窗与 `edf6` 红各一 = 抖动） |

两次绿、一次红都在**同一台靶 m1-avd**；红那次本体跑到收尾（131.6s），只是首条 setup 断言落在冷启动链接延迟之外，后续 5 条仍过 ⇒ 不是产品回归、是链接延迟抖动。

## 2. 根因（这一类，不是这一处）

冷启动的「拨号→subscribe→回放」延迟是**这一类的放大器**：

- 跑器 `run_device_gates.sh` 的 `env_repair()`（等 `linked (hello.ack)`，40s 窗口，`:458-472`）和本体首条断言（等 `seed 11`，12s 窗口）都把「App 冷启动能多快 link」放在关键路径上；`--kind check` 入口**没有 preheat** ⇒ 每次都是冷启动。
- 放大器：本道每次往**共享 staging DB** 漏一个 `(np-node-<RUN>, np-<RUN>)` 行。App 把整张联系人表塞进**一个** hello/subscribe 帧，帧一过网关 `MAX_TEXT_LEN=65536` 就被 1009 关链、拨号反复重试（M-813 定性，实测 `unread counts n=1764` + 每 ~5s `link ended: closed 1009`）。
- 这一类在 main 已治：M-813（`d3c083d`）在本体收尾按前缀自清（`DELETE … WHERE node_id LIKE 'np-node-%'`）。

同类一次清：本工位只有本道用 `np-node-` 前缀（`grep -l "np-node-" gw/tests/*.py` 只命中本道），无第二处。

## 3. 为什么本实例不改判据/产品代码（BLOCKED 说明）

- 本工位基线落后 main **169 个提交**（`git rev-list --count HEAD..main=169`，merge-base `7163ea6`）。main 已带 M-813 自清（`git show main:gw/tests/device_send_no_pill.py | grep -c "cleanup: purged"=1`），本工位缺这一段。
- 把同一段自清补回本工位**会与落位冲突**：lane_land 只 cherry-pick subject 含 `M-922` 的提交（`ops/lane_land.sh:35-41`）。实测把本实例的那条补丁 cherry-pick 到 main：`CONFLICT (content): Merge conflict in gw/tests/device_send_no_pill.py`（main 已有同段、注释不同）。⇒ 保留它会让本单**落位失败**，故**撤掉**（不重复造 main 已有的修复）。
- 判据本体/断言/阈值一字未改（`git diff 5a50c9a -- gw/tests/device_send_no_pill.py` 为空）。残余的环境抖动（`--kind check` 无 preheat 的冷启动链接延迟）在**治理仓壳层**（`ops/checks/device_gate_shell.sh`），`ops/` 是本单**禁改路径** ⇒ 结构性 BLOCKED（in-boundary 无修点）。

## 4. 工位环境（可复现读数的一条前置）

- 本工位**无 `.venv`**，而 `device_gate_shell.sh` 跑本体的解释器是 `$WT/.venv/bin/python`，缺则退回 `command -v python3`（本机 python3 无 `aiohttp`）⇒ 工位跑本体会 7.2s 秒败（`FAIL fails=1`）。
- 为能让官方入口在**本工位**跑出读数，本实例把工位 `.venv` 设成软链到主仓 venv（`.venv/{bin,lib,include} -> ~/hermes_space/hermeslink/.venv/*`，被 `.gitignore:13 .venv/` 覆盖 ⇒ `git status` 干净）。这是工位预置缺口（制度工位应自带 venv），非代码改动。

## 5. 抖动记账（链 hold 的近窗口）

同判据近窗读数（`ops/state/sweep-*.json` + 本实例 run）：

```
20261212-003310  绿 239.0s
20261212-110920  绿 261.0s
20261212-114009  绿 126.0s
20261212-130522  绿 183.0s (7/7)
20261212-133532  红 rc=97 89.0s   ← 链 hold（env_repair 40s 未 link，0 断言）
20261212-143254  绿 84.4s
20261212-150611  红 rc=1 131.6s   ← 本实例(首条 setup 断言，聊天没在 12s 内就位)
20261212-152312  绿 93.3s
```

读数形状 = 「多绿中偶发一红、且红只落环境/延迟」⇒ 抖动，非产品。
