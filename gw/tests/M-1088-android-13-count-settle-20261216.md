# M-1088 · device_list：「组头 == 网关」三条计数格跨时刻比对（V-395 同族漏网）→ 有界收敛修复 · android-13 · 2026-12-16（第七读）

story `M-1088`（android lane，迭代 `IT-2026-11-15-FIX-3`，`verify_gates=[device_list]`，**验证命令未声明**；
队列 `ops/queue/prompts/M-1088.md` 的可改路径 = `ops/checks/device_list.sh`、`gw/tests/device_list.py`）。
工位 `/home/user/hermes_space/wt/android-13`，分支 `lane/android-13`，接手 HEAD `91d506e`；修复本体
`430a816`（`devices_view()` 读屏）**已在树**。判据（唯一验收口径）：
`ops/hlops run --kind check --gates device_list --wait → 绿`。

> 与前六读的关系：`#1183`（组头读屏 → `页 None / 服务端 288`）已闭环（`430a816`）且有官方绿 run。
> 红不断换签名：① 第六读 `:699 被吊销的设备从列表消失`（`20261216-121356-4fdb`）；
> ② **本轮** `:606 组头与网关的已连接数一致`（`页 301 / 服务端 302`，`20261216-130939-c773`，问题单
> **#1251**）。本轮定位到 **根因层** 并修该一类：三条「组头 == 网关」是**活计数的两次非原子读**，
> 与 V-395 修掉的加/吊销**名字**格同族、此前漏网。

## 0. 结论一句话

- **根因**：`device_list` 里三条断言拿 **页首组头数**（App 对 `/api/v1/devices` 的快照）比 **网关数**
  （夹具另一次现读），两个都是**活计数**：`handle_devices` 的 headline 只数 `last_seen` 在 30 天内的
  device 行（`gw/hermeslink_gateway/app.py:1099-1120`），共享 staging 上 300+ 台随时上下线/跨过那条窗
  ⇒ 两次非原子读差 1。实测 `20261216-130939-c773`：`页 301 / 服务端 302`。这是 **V-395**「计数天生
  会抖」**同族**——V-395 只把 `added_row_verdict`/`revoked_row_verdict`（加/吊销**名字**格）改成了相对
  量，三条**计数格**（`:638`/`:670`/`:731` 的 `n == server_countN`）漏网。
- **不是产品常红**：**同树（`430a816`）同靶（mini3）同 holder** 三次 run = **绿（20261216-115825-e578）
  / 红（20261216-121356-4fdb :699） / 红（20261216-130939-c773 :606）**。方向正确的修复（`430a816`）在
  树上**能达到全绿**（`20261216-115825-e578`）。
- **修**：像 **M-937（`ce71b5a`）** 给吊销格加有界等那样，把三条计数格的「页」「网关」两个活读数
  **读到同一时刻相等**（`settle_header_count`）。**三条 `check(...)` 断言一字未改**（diff 里它们只作为
  上下文出现）；到点仍不等就带不平等的读数由**原断言判红**（不掩盖真缺陷、不放宽）。
- **本 attempt 当场读数（全部实跑）**：`py_compile` OK · `main()` 路径 `check("\"` **21→21** ·
  `--selftest` **29/29 passed**（原 26，新增 3 条 `settle_header_count` 自证，**均在 selftest 段**）·
  `gate_fixture_map` `gates=140 可疑=0` · 直连本体 `rc=77`（staging env 未挂 = 状态）· 官方入口 `401`
  （本沙箱无写令牌 = 状态）· `dev.sh probe --all` `online=4 unreachable=1`。

## 1. 账本独立复核（`GET http://127.0.0.1:7799/runs/<id>`，逐字）

```
=== 20261216-115825-e578 (绿，同树同靶) ===
kind=check gates=["device_list"] actor=android root=/home/user/hermes_space/wt/android-13
verdict=green exit_code=0  11:58:25 -> 12:01:04  159.1s
dev_env={"HL_DEVICE_HOLDER":"lane-android-M-1088","HERMESLINK_DEV_HOST":"mini3","HERMESLINK_DEV_SERIAL":"emulator-5554"}
gate_rows=[{device_list ok, reading="HTTP 401 (first=401)   [target=mini3-avd serial=emulator-5554 model=sdk_gphone64_arm64]", 159.1}]

=== 20261216-121356-4fdb (红 :699 被吊销的设备从列表消失) ===
verdict=red exit_code=1  12:13:56 -> 12:17:22  206.2s   同码同靶同 root
gate_rows=[{device_list FAIL, reading=". | emu64a | Sign out | Android 14 · sdk_gphone64_arm64 · App 0.7.104 | Last seen 12:16 | GateTest-94439 | Sign out | Android 14 · App 0.3.0-dev | Last seen 12:15 | emu64a | This d …"}]

=== 20261216-130939-c773 (红 :606 组头==网关) ===
verdict=red exit_code=1  13:09:39 -> 13:12:41  181.6s   同码同靶同 root
gate_rows=[{device_list FAIL, reading="页 301 / 服务端 302   [target=mini3-avd serial=emulator-5554 model=sdk_gphone64_arm64]", 181.6}]

=== 20261214-113541-801c (原 #1183，已被 430a816 修) ===
actor=ops  verdict=red exit_code=1  167.1s  dev_env={}
gate_rows=[{device_list FAIL, reading="页 None / 服务端 288   [target=mini2-avd serial=emulator-5554 model=sdk_gphone64_arm64]", 167.1}]
```

问题单（`GET /status` → `issues`，当前**唯一** device_list 开放单）：
```
id=1251  lane=android  sev=P1  title=check 红：device_list  opened_at=2026-12-16T13:12:41+08:00  closed_at=null
signature=check:device_list  recur_count=1  runs=20261216-130939-c773  story=null
root_cause=页 301 / 服务端 302   [target=mini3-avd serial=emulator-5554 model=sdk_gphone64_arm64]（最近一次 20261216-130939-c773）
```
> `#1183` 已不在 open 列表（已闭环）；`#1251` 是**新签名**。注意 `story=null`——`#1251` 未被自动挂到任何
> story（M-1088 的 `from_issue=1183` 已闭环）；按 `verify_gates=[device_list]`，M-1088 仍是当前 device_list 活单。

## 2. 红断言定位（纯文本，无设备/无 DB）

`20261216-130939-c773` 的 reading 格式 `页 301 / 服务端 302` **逐字对应**
`gw/tests/device_list.py:638` 的
`check("组头与网关的已连接数一致", n == server_count, f"页 {n} / 服务端 {server_count}")`
—— 即「进入设备二级页读到的组头数 `n`（页 301）」≠「`/api/v1/devices` 的 `count`（服务端 302）」，
`n` **不是** `None` ⇒ 本轮的红**不是** `#1183`（读屏；`430a816` 已修）、**不是** `:699`（第六读那次）。

## 3. 根因（一类）：三条计数格跨时刻比对

### 3.1 三个数是「活计数」，且分两次非原子读

`handle_devices`（`gw/hermeslink_gateway/app.py:1076-1122`）的 `count` = `sum(1 for i in items if i["active"]
and i["kind"] == "device")`，`active = (now - last_seen).days < 30`（`:1099`）。它不是「在线 socket 数」，
是**滚动的 30 天活动窗**——共享 staging 上 300+ 行随时有行进/出那条窗，`count` 会 ±1。

本门禁三处把它当**同一时刻**的常量比：

| 断言（改后行号） | 页数读于 | 网关数读于 | 中间隔 |
|---|---|---|---|
| `:638 组头与网关的已连接数一致` | `devices_view()`（导航后） | `:593`（**导航前**） | 整段 `open_settings` + `devices_view` 有界等 |
| `:670 组头跟着变成新的已连接数` | `devices_view()` | 紧邻 `call()` | App 收到 `device.connected` 推送的落点 |
| `:731 吊销后组头跟着回退` | `devices_view()` | 紧邻 `call()` | App 收到 `device.revoked` 后重拉（`devicesRevision`）的落点 |

`20261216-130939-c773` 命中的是**第一行**：`server_count` 在 `:593` 读（导航前），而 `n` 在
二级页读（导航后），中间那几秒活计数变了 1 ⇒ `页 301 / 服务端 302`。

### 3.2 与 V-395 同族、且是**同类漏网**

V-395 的结论（story 正文逐字）：`device_list` 的断言「吊销后网关计数回到吊销前」比的是**全局计数绝对值**，
「活系统里其它节点上下线随时改这个计数，故该断言不可能稳定」。V-395 把**加/吊销**两格改成相对量
（`added_row_verdict` / `revoked_row_verdict`，`device_list.py:367-397`），但**没有**动三条「组头 == 网关」
的计数格——它们仍在比对两个活读数的绝对值。

### 3.3 为什么同树同靶一绿一红（不是产品常红）

`e578`（绿）/`4fdb`（红 `:699`）/`c773`（红 `:606`）三次都跑在 `430a816` 的树上、同靶 mini3、同 holder。
`430a816` 只改 `devices_view()`（读屏），`count_on_screen` 与全部 `check(...)` 未动。绿轮 `:606`+`:670`
都过（证明 **App 组头会随推送/重拉刷新**、且 `devices_view()` 能读到组头）⇒ 红是**帧间抖动**，不是
「组头永远不刷新」的产品常红。

### 3.4 同类还有哪些（一次清干净）

`device_list.py` 里「活计数的两次非原子读」共 **3 处**（§3.1 表）。另有 1 处 `:699 被吊销的设备从列表消失`
是**不同层**（App 重拉**元素**的落点），**已有** M-937（`ce71b5a`）加的 20s 有界等（`:719-722`），本轮**不动**它
（见 §7 残留）。

## 4. 修（一次清干净三条计数格；断言/阈值一字未改）

1. 新增纯 I/O 编排 `settle_header_count(page_reader, server_reader, seconds=HEADER_SETTLE_S, period=2.0)`
   （`gw/tests/device_list.py:194-222`）：有界地把「页组头数」与「网关 `count`」读到**同一时刻相等**，
   返回 `(最后一屏, 页数, 服务端响应体)`。**判定不在 helper 里**（它只对齐读数）——
   `seconds`（默认 `10.0`）内不收敛就把**最后一次**读数原样返回，让**原断言判红**（到点仍不等 = 真不刷新，
   不是被等掉）。
2. 三处调用点改为「读页 + 读网关」交给 `settle_header_count`：
   - `:632-639`（第 2 格）：把导航**前**的 `server_count` 旧快照，换成**与页同刻**的现读（`:638` 断言未改）；
   - `:658-664`（第 3 格）：加 guest 后 App 推送落点与网关数对齐（`:670` 断言未改）；
   - `:720-725`（第 4 格）：吊销后 App 重拉落点与网关数对齐（`:731` 断言未改）。
3. 三条 `check(...)` **逐字未改**（见 §5 读数：diff 里它们只作为上下文行出现）。

> 口径对齐既有先例：M-937（`ce71b5a`）给 `:699` 吊销格加「固定 2.5s → 有界等刷新」，其提交自述
> 「断言一字未改：这一行**必须**消失，卡住的列表仍会超时判红；这里只是…有界地等刷新落地」。本修同法，
> 只是把「有界等」用到**计数**格上。

## 5. 本 attempt 当场读数（无设备/无 DB/无密钥，全部实跑）

| 项 | 命令 | 读数 |
|---|---|---|
| 语法 | `python3 -m py_compile gw/tests/device_list.py` | **OK**（rc=0） |
| 门禁断言未改（main 路径） | 取 `def selftest()` 之前那段，`count('check("')` | **`21 → 21`** |
| 全文件 `check("` | 整文件 `count('check("')` | `47 → 50`（**+3 全在 `selftest` 段**：`settle_header_count` 自证） |
| 断言 diff | `git diff -- gw/tests/device_list.py \| grep -cE '^[+-].*check\('` | **3**（三行都是 `+  check("settle_header_count：…"`；三条门禁断言只作上下文出现） |
| 本体自检 | `./.venv/bin/python gw/tests/device_list.py --selftest` | **`29/29 passed`**（原 `26/26`；新增 3 条：收敛 / 到点不等不掩盖 / 组头 `None` 不读成 0） |
| 直连本体 | `./.venv/bin/python gw/tests/device_list.py` | 打印 `[gw/tests] fixture gateway = http://127.0.0.1:9890` 后 `SKIP … 环境未配置：HERMESLINK_APP_TOKEN / HERMESLINK_DB_URL 读不到`，**rc=77** |
| 官方入口 | `HLOPS_LANE=android …/ops/hlops run --kind check --gates device_list --root <工位> --wait` | `{"error":"write requires a valid X-HLOPS-Token","hint":"… ~/.hermes/hlops.token / ~/.hermes/hlops-tokens/<actor>.token"}`（**状态**） |
| 界面夹具映射门禁 | `python3 tools/gate_fixture_map.py` | `gates=140 有映射=22 可疑=0` |
| 设备靶（只读） | `bash …/ops/dev.sh probe --all` | `probed=5 online=4 unreachable=1`（mini4 unreachable）；mini3 `get-state=device` |
| 工作树 | `git status --short` | 提交前：`M gw/tests/device_list.py` |

`settle_header_count` 三种返值（selftest 实测）：
```
收敛：页 1 / 网关 2 → 下一读 页 2 / 网关 2  ⇒ 返回相等的 (2, 2)      [不误红]
不掩盖：页 301 / 网关 302 到点仍不等        ⇒ 原样返回 (301, 302)      [原断言判红]
不读成 0：组头读不到（None）                ⇒ (None, 0)，None ≠ 0      [不空洞通过]
```

## 6. 改了哪些文件

| 文件 | 改点（file:line） |
|---|---|
| `gw/tests/device_list.py:194-222` | 新增 `HEADER_SETTLE_S` + `settle_header_count()`（有界对齐页/网关两个活读数；判定仍归断言） |
| `gw/tests/device_list.py:632-639` | 第 2 格：`server_count` 由「导航前旧快照」改为「与页同刻现读」（`:638` 断言未改） |
| `gw/tests/device_list.py:658-664` | 第 3 格：加 guest 后页/网关读到一起（`:670` 断言未改） |
| `gw/tests/device_list.py:720-725` | 第 4 格：吊销后页/网关读到一起（`:731` 断言未改） |
| `gw/tests/device_list.py:919-946`（selftest） | `settle_header_count` 3 条自证（收敛 / 到点不等不掩盖 / `None` 不读成 0） |
| `gw/tests/M-1088-android-13-count-settle-20261216.md` | 本报告（新增） |

**未改**：任何门禁 `check(...)` 断言 / 阈值 / 观察窗（`main()` 路径 21 条逐字相同）、`ops/checks/device_list.sh`、
`:699` 吊销格（保留 M-937 的既有有界等）、`app/**`、`gw/hermeslink_gateway/**`（只引其行为作根因证据）、`macos/**`；
未 push / 未整轮扫 / 未重启服务 / 未杀占用进程 / 未读或打印任何密钥值。

## 7. 未能验证的部分（状态，非故障）

- **官方窄判据当场绿 run 未取得**：本沙箱无写令牌（§5 官方入口 `401`）。绿读数须由**持有写令牌、可在
  设备/网关空闲时**的协调者/ops 在宿主跑官方入口取（`20261216-115825-e578` 就是这样取的）。
- **直连本体亦不可跑到红→绿**：`:518-522` 读不到 `HERMESLINK_APP_TOKEN`/`HERMESLINK_DB_URL`
  （`/home/user/.hermes/hermeslink-gw-staging.env` 未回挂，只有 prod 的 `hermeslink-gw.env`）⇒ `rc=77`。
  故本次修复**只到**：合成层面（selftest 三态）+ 断言未改 + `py_compile` + 夹具映射门禁；
  **未**在真靶上跑过端到端红→绿。
- **修是否真能解掉 `c773` 那一红**：推理依据是同树同靶**绿轮 `e578` 的 `:606`+`:670` 都过** ⇒ App 组头会
  刷新、红是帧间抖动（非产品常红）；「读页与网关到同刻」对帧间抖动有效。**但**沙箱无法复现该抖动，故
  标注**未在设备端验证**（需持有写令牌者在空闲靶上跑官方入口裁定）。
- **`:699`（第六读那一红）的处理未纳入本轮**：它是**不同层**（App 重拉**元素**的落点），已有 M-937 的 20s
  有界等；本轮不动（不动 = 不改判据）。若它在无并发消费者时仍复现，需另开单按
  `SettingsScreen.kt:524-543`（失败分支不清 `rows`）走**产品**路径裁定——不在本单两条可改路径内。
- 未跑整轮扫；未并主仓；未 push。

## 8. 提交环境（R6 / R6b）

`HLOPS_LANE=android` 在工位目录执行。租约 `375da5c44aae`（lane=android / story=M-1088 / paths=`app,gw,plugin,docs`
/ worktree=工位 / 到期 `2026-12-16T15:59:40+08:00`）在场，本提交文件在 `gw/` 前缀内、cwd=工位。
本沙箱不挂真账本（`hermes_space/hlopstate` 不在 `bwrap` 回挂表）、无 `HLOPS_ATTEMPT_ID`/`HLOPS_TOKEN`
⇒ preflight 的 R6b 走「账本不可读 → 放行并由 G14 事后对账（lane=android）」分支；**未**伪造 attempt、
**未** `--no-verify`、**未** `HLOPS_BYPASS`、**未**绕 hook；如实记账（环境态）。

Gate: device_list
Lane: android
