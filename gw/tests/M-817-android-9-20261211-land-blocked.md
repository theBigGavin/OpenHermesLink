# M-817 · android-9 · `device_stop_button` · 重派（代码已在 lane HEAD；官方 verify 卡主仓并入 + 设备单消费者被占）· 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `android`（`paths=gw/tests, app`，
到期 2026-12-11T19:51:02+08:00）。`HLOPS_ATTEMPT_ID=1329`，`verify_gates=[device_stop_button]`。

> 本 attempt 增量：**没有改判据本体**（HEAD 的 `device_stop_button.py` blob = `9b06a01`，与上一次
> 当堂绿 run 用的**同一个 blob**；`git diff 4a059b6 HEAD -- gw/tests/device_stop_button.py` 为空）。
> 只做了三件事：① 当堂复现官方 verify（拿到 **8×409 device_run_serialized**，未消费一次设备）；
> ② 用 git 对象核对「主仓 blob vs 工位 blob」，把「主仓态红」钉到具体行；③ 把「为什么不闭环」的
> 机器链（autoland 落位半环）读出来记账。**未改任何代码**。判据断言/阈值/观察窗一字未动
> （`grep -c 'check(' gw/tests/device_stop_button.py` 仍 = 5）。

## 0. 结论先行（前 → 后，全部实测）

| 项 | run id / 命令 | root | 读数 | 定性 |
|---|---|---|---|---|
| 官方 verify（**story 原文**，无 `--root`） | 8 次提交 `20261211-175*` | `""`=主仓 | **8×409 `device_run_serialized`**（挡路 run `20261211-175519-8f24`，actor `accept-pump2`） | **环境/状态**（设备单消费者被占），**非故障** |
| 主仓态判据本体 | `git show main:gw/tests/device_stop_button.py` | 主仓 blob `b2157e0` | 第 97 行仍是旧码 `if _deps_ok(sys.executable):` | **夹具**（解释器自举假红，见 §2.1） |
| 工位态判据 | `20261211-174738-5e29`（前实例当堂） | `wt/android-9` | **green**，4 cell 全过，65.4s | 本体正确 |
| 工位 blob == 绿 run blob | `git rev-parse HEAD:…` = `9b06a01`；`4a059b6:…` = `9b06a01` | — | 相同 | 绿读数对本 HEAD 有效 |

## 1. 逐条定性（产品 / 夹具 / 环境）

### 1.1 产品：**不是**
Stop 控件与 stop 链路逐点核对（当堂 `grep`，行号即现值）：

| 环 | 证据（file:line） | 判 |
|---|---|---|
| 仅在工作时显示 Stop | `app/app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt:1691` `overlayWorking = Link.isTyping(node, profile)`；`:1762` `if (overlayWorking)` | 一致 |
| 控件语义标签 | `ChatScreen.kt:1790` `.semantics { contentDescription = stopLabel }`（`stopLabel = R.string.stop_turn`） | 一致 |
| 点击 → 网关 | `ChatScreen.kt:1766-1767` `Link.stopTurn(node, profile)` → `GatewayApi.kt:1297` | 一致 |
| 无任务时的文案 | `ChatScreen.kt:1772` `R.string.stop_nothing_running` = `res/values/strings.xml:357` `Nothing is running in this chat` | 一致 |
| 网关路由/转帧 | `gw/hermeslink_gateway/app.py:1208` `add_post("/api/v1/stop", self.handle_stop_turn)`；`:2349` `handle_stop_turn` | 一致 |
| 节点回 stop.ack | `plugin/hermeslink/adapter.py:2195` `_on_stop`；`:2222` `"op": "stop.ack" …, "stopped": stopped` | 一致 |

即：本红线**不是产品缺件**；绿 run `5e29` 也走完了「控件出现 → 可点 → 提示 Nothing is running → 帧结束后控件消失」四条。

### 1.2 夹具：**是（已修，且只在 lane）**
主仓 blob `b2157e0` 第 97 行是旧 `if _deps_ok(sys.executable):`（子进程带 `PYTHONPATH` 判 True ⇒ 父进程随后
`import aiohttp` 炸 ⇒ 主仓态 4s `fails=1`）。lane blob `9b06a01` 已改 `_deps_ok_inproc()`（`device_stop_button.py:86`）
+ `xml(any_of=…)` 等（`:189/:232`）。**同一个 blob 在工位态当堂绿（`5e29` 65.4s）** —— 即夹具层已经清干净，
差的只是「没并进主仓」（见 §2.2）。

### 1.3 环境：**是（本轮的直接挡路者）**
官方 verify 提交 8 次，**每一次**都被 hlopd 在准入层拒：

```
{"error":"device_run_serialized","kind":"check","gates":["device_stop_button"],
 "reason":"已有整轮扫 run 在跑（20261211-175519-8f24） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）"}
```

- 挡路者是 `accept-pump2` 的连续切片扫（`hlopd` 的设备单消费者锁对所有设备 run 串行）：当堂实测
  `bf06` 17:47:41→17:55:17（单格 `device_load_older` 99.0s 绿）→ **2 秒后** `8f24` 17:55:19 起、
  到 17:59:53 仍在 running。`ops/state/sweep-*.json` 显示它每 ~5–7 分钟重跑**同一格** `device_load_older`。
- 这类「跑一次就被 409 挡住」是**状态**（设备被另一消费者占），按 lane 铁律不抢靶、不绕锁、不空转重跑：
  **8 次全部立即 409，未消费任何一次设备时间**，到此停。

## 2. 根因层（不闭环的两个机器原因，均带读数）

### 2.1 主仓 red = 夹具（解释器自举），本体已修在 lane
`git show main:gw/tests/device_stop_button.py | grep -n '_deps_ok(sys'` → `97:    if _deps_ok(sys.executable):`
`git show lane/android:… | grep -n 'any_of\|_deps_ok_inproc'` → 5 处命中。主仓 blob=`b2157e0`，lane blob=`9b06a01`。

### 2.2 闭环卡在「落位半环」，不在本判据
机器链（读 `ops/autoland.sh` 头注 + `ops/docs/LOOP-AUDIT-20261211.md`）：autoland 对
「`lane_attempts.outcome=ok` 且 status∈{pending}」的单调 `lane_land.sh` **在主仓态复跑 verify**；
真红→标 blocked、**判不了/工具类（含 `device_run_serialized` 这类状态）→ 不改态、下轮重来**。
本轮实测：设备被 `accept-pump2` 连续占 ⇒ 主仓态复跑拿不到设备 ⇒ autoland 归为「判不了」⇒ 不 blocked、
不落位 ⇒ M-817 留在 pending ⇒ 派单器再派（`hlops status`：M-817 pending，judge「无独立判定者」）。
叠加 `LOOP-AUDIT §7` 的卡点 1「APK 比 main 旧 8561 分钟」（APK=12-04 编的 0.7.102/419），
设备类判据在主仓态本身也过不了 `APK_OLD_FOR_MAIN` 预检。

**⇒ 本单的代码层（`gw/tests/`）已无可修**：红的两层是「主仓没并 lane 的夹具修」+「设备被占 / APK 旧」，
都在 `gw/tests` 之外的协调层。

## 3. 同类（一次清干净的边界，未越界）
同一 `_deps_ok(sys.executable)` 旧惯用式在 `gw/tests` 里还有一批（`rg -n 'if _deps_ok\(sys\.executable\)'
gw/tests/*.py` 命中 ~21 处，与 `M-817-android-9-20261211-official-green.md §2` 同一清单）。
**本单未动**：① story 停止条件「最多改 6 个文件」；② 它们分属 M-810..M-816 等别的单，跨单同改会把别的
lane 的读数打乱（本仓已反复踩过并发改设备门禁致假红）。根治位（共用自举模块 / 设备壳设 `PYTHONPATH`）
在 `ops/`，**超出本单可改路径**（`gw/tests/`、`app/`）。故按原样记入清单交回协调者。

## 4. 改了哪些文件（file:line）
**未改任何代码。** 本 attempt 仅新增本报告：

| 文件 | 说明 |
|---|---|
| `gw/tests/M-817-android-9-20261211-land-blocked.md` | 本报告（新增，不在任何判据的断言路径上） |

已修的判据本体（前几次实例提交，本 attempt **复核未动**）：
`gw/tests/device_stop_button.py:86` `_deps_ok_inproc()`；`:108-127` `_bootstrap` 先 `sys.path.append(VENV_SP)`
再判当前进程；`:189-214` `xml(must_contain, any_of)` 有界等控件本体；`:232` `tap_desc` 传 `any_of=labels`。
`/home/user/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3 -m py_compile
gw/tests/device_stop_button.py` → **rc=0**。

## 5. 当堂读数（命令 → 输出）
```
$ cd ~/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run \
      --kind check --gates device_stop_button --wait
{"error":"device_run_serialized","kind":"check","gates":["device_stop_button"],
 "reason":"已有整轮扫 run 在跑（20261211-175519-8f24） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）"}
# 连续 8 次同结果（挡路 run 恒为 8f24）；未消费设备

$ curl -s :7799/runs/20261211-174738-5e29
verdict=green  root=/home/user/hermes_space/wt/android-9  actor=android
  device_stop_button ok  （4 cell 全过，65.4s）

$ git show main:gw/tests/device_stop_button.py | grep -n '_deps_ok(sys.executable)'
97:    if _deps_ok(sys.executable):
$ git rev-parse HEAD:gw/tests/device_stop_button.py 4a059b6:gw/tests/device_stop_button.py main:gw/tests/device_stop_button.py
9b06a01f1316d155686815701027022d6beca073   (HEAD)
9b06a01f1316d155686815701027022d6beca073   (4a059b6 = 绿 run 时的 HEAD)
b2157e0545a20a39ef0b0dedfee3ddfae74f0381   (main = 旧夹具)
```

## 6. 抖动 / 争用记账
| 时刻 | run | actor | 读数 | 定性 |
|---|---|---|---|---|
| 17:47:38 | `20261211-174738-5e29` | android | **green 65.4s**（工位态） | 修复本体有效 |
| 17:47:41→17:55:17 | `20261211-174741-bf06` | accept-pump2 | `device_load_older` ok 99.0s | 设备被占 |
| 17:55:19→(17:59:53 running) | `20261211-175519-8f24` | accept-pump2 | 同格重跑中 | 设备持续被占（挡本单 8 次提交） |

## 7. 未验证 / 边界（状态，非故障）
- **官方 verify 当堂绿读数：未取得**（8×409，设备被 `accept-pump2` 连续占用）；**当堂红读数：未取得**
  （同样被 409 挡在准入层，未进入判据）。主仓态红只由 **blob 比对**（`main=b2157e0` 第 97 行旧码）+
  历史实测 run（`20261211-165654-d4d8`，4.2s `fails=1`）**间接**证得，不是本 attempt 当场跑出来的。
- 未改判据断言/阈值/观察窗；未改任何代码；未跑全量扫（红线）；未 `git push`、未 `git -C 主仓` 写操作 /
  未并主仓、未重启服务、未发版、未往真实会话发消息；未读/打印任何 `*.token`/`*.key`/`*.pem`/
  `local.properties`/`.env`，未打印网关 env 值。

**BLOCKED**（官方 verify 当堂绿 + 本单闭环）：两层都在 `gw/tests` 之外——
① **主仓未并入** lane 的夹具修（`main=628ca32` 的 blob `b2157e0` 仍是旧 `_bootstrap`，lane `9b06a01` 才是修后；
需协调者 `ops/lane_land.sh android M-817` / autoland 落位）；
② **设备单消费者被 `accept-pump2` 连续占用**（当堂 `20261211-175519-8f24` 仍在跑），致主仓态复跑拿不到设备、
autoland 归为「判不了」不落位；叠加 `LOOP-AUDIT §7` 的「APK 比 main 旧 8561 分钟」预检卡点。
本 lane 无并主仓/发版/清设备权限。已交付：主仓↔工位 blob 比对读数 + 8×409 争用读数 + 本报告。
