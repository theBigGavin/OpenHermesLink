# M-817 · android-9 · `device_stop_button` · 逐条定性（产品/夹具/环境）+ 一次清干净的边界 + 抖动记账 · 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。
租约 `ae7c4a37f9b3`（`GET /lease/check?paths=gw/tests&cwd=…/wt/android-9` 当堂 `covered=true`，
`expires_at=2026-12-12T01:18:41+08:00`）。
story `paths=["gw/tests/device_stop_button.py"]`（本单唯一可改路径）。
`verify_gates=[device_stop_button]`，`verify_cmd=ops/hlops run --kind check --gates device_stop_button --wait`。

> 本 attempt **未改产品代码 / 未改判据本体 / 未改断言 / 未改阈值**：接手时工作树除本报告外干净，
> `device_stop_button.py` blob = **`9b06a01`**（HEAD / main / lane/android 三处同 blob）。
> 判据断言 **一字未改**：`grep -c 'check('` = **5**（1 处 `def check(` + 4 处断言）。
> 本 attempt 只做三件可实测的事：① 当堂跑 story 原文的官方 verify；② 用 git 对象 / 账本读数把
> 修复在不在主仓、红属于哪一类钉死；③ 把活账本与最新冒烟档的读数回读记账。

## 0. 结论先行（全部实测读数）

| 项 | 命令 / run | 读数 | 定性 |
|---|---|---|---|
| **官方 verify（story 原文命令）** | `HLOPS_LANE=android ops/hlops run --kind check --gates device_stop_button --wait` | `{"error":"write requires a valid X-HLOPS-Token"}` `exit=1`（**未建 run**） | **环境**（lane 沙箱未注入写令牌）· 状态，非故障 |
| 判据本体（三树同 blob） | `git rev-parse HEAD:… main:… lane/android:…` | `9b06a01` `9b06a01` `9b06a01` | 夹具红**已并入主仓** |
| 三树关系 | `git rev-parse HEAD main lane/android` | 三处同为 `f62538c`；`git diff --stat main...lane/android` 空 | lane = main = HEAD |
| 开单现场红（历史） | nightly `20261203-094354`（`sweep` main=`b76d7fdf2`） | `device_stop_button.py FAIL 2/4 passed` `FAIL the stop control is tappable — missing` | **夹具**（读屏窗 < 控件重绘，红②） |
| story 近期红（账本 #1053） | run `20261211-221352-3e09`（root=`wt/android-9`, actor=`android`） | `FAIL fails=1` **13.8s**，**无 PASS/FAIL 断言行** | **环境**（首条设备命令处进程结束） |
| 工位态对照（同一 blob） | run `20261211-174738-5e29`（root=`wt/android-9`） | **green** `device_stop_button ok` 65.4s | 本体正确 |
| 当前最新完整冒烟档 | `ops/state/sweep-20261211-230544.json`（main=`7759d8f…`） | 5 道，**`device_stop_button` 不在集内**；唯一 failed = `device_cold_start_long_chat.py` | 链当前 hold 者**不是**本 gate |
| 靶可达 | `ops/dev.sh probe --all` | `m1-avd/zte-real/mini2-avd/mini3-avd` ONLINE；`mini4-avd` UNREACHABLE | 环境就绪 |

## 1. 逐条定性

### 1.1 产品：**不是**
Stop 控件与 stop 链路逐环一致（当堂 `grep`，行号即现值）：

| 环 | 证据（file:line） |
|---|---|
| 仅在工作时显示 Stop | `app/app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt:1691` `overlayWorking = Link.isTyping(node, profile)`；`:1762` `if (overlayWorking)` |
| 控件语义标签 | `ChatScreen.kt:1763` `stopLabel = stringResource(R.string.stop_turn)`；`:1790` `.semantics { contentDescription = stopLabel }` |
| 点击 → 网关 | `ChatScreen.kt:1767` `Link.stopTurn(node, profile)` → `GatewayApi.kt:1297` |
| 无任务时文案 | `ChatScreen.kt:1771/:1772` `stop_requested` / `stop_nothing_running`；`strings.xml:355` `stop_turn=Stop`、`:357` `stop_nothing_running=Nothing is running in this chat` |
| 网关路由/转帧 | `gw/hermeslink_gateway/app.py:1208` `add_post("/api/v1/stop", …)`；`:2349` `handle_stop_turn`；`:2393` `handle_node_stop_ack` |
| 节点回 stop.ack | `plugin/hermeslink/adapter.py:2195` `_on_stop`；`:2222` `"op":"stop.ack", …, "stopped": stopped` |

工位态绿 run `5e29` 也走完 4 条断言（控件出现 → 可点 → 提示 Nothing is running → 帧结束后消失）。

### 1.2 夹具：**曾是（已修、已并入主仓）**
两处红都是夹具层，均已在 `gw/tests/device_stop_button.py`（blob `9b06a01`）：

| 红 | 根因 | 修点（file:line） | commit |
|---|---|---|---|
| 红①（主仓态 4s `fails=1`） | `_bootstrap` 旧码 `if _deps_ok(sys.executable): return`：`_deps_ok` 走**子进程**且带 `PYTHONPATH` 判 True，而本机 `.venv` 是**符号链接 venv**（解释器=共享 tool python），其 site-packages 不自动进**父进程** `sys.path` ⇒ 紧随的顶层 `import aiohttp` 炸 | `:86-98` `_deps_ok_inproc()`；`:121-127` 先 `sys.path.append(VENV_SP)` 再判当前进程 | `b7cdee1`/`3aa57b5` |
| 红②（读屏窗 < 控件重绘，`tapped=missing`） | `uiautomator` dump 只要含 chat 就被接受，而 Stop 控件在 `typing` 帧后再晚一拍才画出来 ⇒ 首帧读成 `missing`（开单现场 `20261203-094354` 逐字 `FAIL the stop control is tappable — missing`） | `:189-214` `xml(must_contain, any_of)` 有界等控件本体；`:232` `tap_desc(any_of=labels)` | `c65c3ef` |
| 红③（cell3 假节点事件循环饥饿） | 同步读屏卡死同一事件循环 ⇒ 网关 3s `stop.ack` 超时 → 504 "Could not stop" | `:172-182` `ssh = to_thread(devhost.shell)` | `0115508` |

**判据未放宽**：4 条断言标签逐字未变（`:295/:311/:327/:334`）；新增 `any_of` 是**更严**的接受条件
（还要含待点标签）；`tap_desc` 同认 `content-desc`∨`text` 是**定位健壮性**（控件缺失仍 `missing` → 红）。

### 1.3 环境：**是（本 attempt 的直接挡路者）**
1. **lane 沙箱无写令牌**：`env | grep -i hlops` 只有 `HL_DEVICE_HOLDER=lane-android-M-817`；
   `~/.hermes/hlops.token` 与 `~/.hermes/hlops-tokens/` 均**不在**（`ls ~/.hermes/` 实测）。
   故 `ops/hlops run` 的 POST 一律 **401**（story verify 当堂读数），**未进入判据**。
   属**状态（未配置）**，非故障；lane 无权限补令牌（`ops/lane_supervise.sh:47-71` 由宿主 supervisor
   从受控文件读成 `HLOPS_TOKEN` 注入沙箱，本 session 未经 supervisor 起）。
2. **设备单消费者争用**：`ops/state/device_single_consumer.lock` 当堂为
   `sweep:20261211-230544 role=manual runid=20261211-230544 pid=2658635`（起于 23:05:44），
   发版链 `release-20261211-230030`（`ops/state/release-20261211-2300.log`）在跑 1/5–3/5 ⇒ 设备被占。
3. **命中窗口时判据进程在首条设备命令处结束**：run `3e09` 13.8s 且 reading 恒为 `fails=1` ——
   按唯一口径 `check_run_reading`（`ops/hlopd.py:1399-1417`），红且**无 FAIL 行** ⇒ `fails=` 兜底，
   即**一条断言都没跑到**。产品/夹具断言红一定带一条 `FAIL <label> — <detail>`；此处没有
   ⇒ 失败点在**断言之外的设备/进程生命周期**（`devhost.shell` 远端 ssh 到 m1 的传输层），不在
   `gw/tests/`、`app/`。

## 2. 抖动记账（口径：账本 run / gate_rows / 冒烟档）

| 时刻 | run / 档 | root | 来源 | 读数 | 定性 |
|---|---|---|---|---|---|
| 12-03 13:22 | nightly `20261203-094354`（main=`b76d7fdf2`） | 主仓 | sweep | `FAIL 2/4 passed` `FAIL … tappable — missing` | **开单现场**：夹具红②（读屏窗） |
| 12-11 14:04 | `20261211-140420-7b73` | wt | 前实例 | green 58.6s | 修后绿 |
| 12-11 14:24 | `20261211-142441-5038` | 主仓 | ops | `fails=1` 4.2s | 红①（#1050） |
| 12-11 16:21 | `20261211-162153-313a` | wt | 前实例 | FAIL cell2 64.6s | 红② |
| 12-11 16:56 | `20261211-165654-d4d8` | 主仓 | hermes | `fails=1` 4.2s | 红①（旧 blob） |
| **12-11 17:47** | **`20261211-174738-5e29`** | wt | android | **green 65.4s** | 修复后绿 |
| 12-11 22:13 | `20261211-221352-3e09` | wt | android | `fails=1` **13.8s** | **环境**（首条设备命令处结束，无断言行） |
| 12-11 23:05 | `sweep-20261211-230544`（main=`7759d8f…`） | 主仓 | release 3/5 | 5 道；**本 gate 不在集内**；failed=`device_cold_start_long_chat` | 链当前 hold = 另一 gate |
| 全程 | 大量 | — | android | `device_run_serialized` 409 | 设备被链/accept-pump 连续占 |

- **同一 blob、同一 root，`5e29` 绿 65.4s vs `3e09` 红 13.8s** ⇒ 本 gate 对设备/传输**抖动敏感**，
  `3e09` 的红不是可复现的代码红。
- **当前链的 hold 与 M-817 无关**：最新完整冒烟档（`sweep-20261211-230544.json`，主仓 `7759d8f…`）
  里 `device_stop_button` 根本**不在 12 道冒烟集**（`ops/docs/smoke-set.tsv` 逐行核对无此道），
  唯一 failed = `device_cold_start_long_chat.py`（真断言 `the page lands inside the cold-start
  budget — seededAtMs=15037 budget=2500`），属**别的单**。

## 3. 改了哪些文件（file:line）

**未改产品代码 / 未改判据本体 / 未改断言 / 未改阈值。** 本 attempt 只新增本报告：

| 文件 | 说明 |
|---|---|
| `gw/tests/M-817-android-9-20261211-cleanup.md` | 本报告（新增；不在任何判据的断言路径上） |

已并入主仓的修复本体（前几次实例提交，本 attempt **复核未动**）：
`device_stop_button.py:86-98` `_deps_ok_inproc()`；`:121-127` `_bootstrap` 先 `append(VENV_SP)` 再判当前进程；
`:189-214` `xml(must_contain, any_of)`；`:232` `tap_desc(any_of=labels)`；`:172-182` `ssh=to_thread`。

## 4. 验证命令与读数（命令 → 原文）

```
$ cd ~/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
EXIT=1            # 401；未建 run（环境：沙箱无写令牌）

$ git rev-parse HEAD main lane/android
f62538c841ca54caba78f20988a3054ea78ab21f   (HEAD)
f62538c841ca54caba78f20988a3054ea78ab21f   (main)
f62538c841ca54caba78f20988a3054ea78ab21f   (lane/android)
$ git rev-parse HEAD:gw/tests/device_stop_button.py main:… lane/android:…
9b06a01f1316d155686815701027022d6beca073   (三处同 blob)
$ git diff --stat main...lane/android          # → 空（0 文件）
$ grep -c 'check(' gw/tests/device_stop_button.py    # → 5（1 def + 4 断言）

$ curl -s …/runs/20261211-221352-3e09    # 账本回读（只读）
verdict=red exit=1 root=/home/user/hermes_space/wt/android-9 actor=android
device_stop_button FAIL fails=1 13.8s   # 无 FAIL detail ⇒ 零断言行

$ curl -s …/runs/20261211-174738-5e29    # 工位态对照
verdict=green exit=0 device_stop_button ok 65.4s

$ bash ops/dev.sh probe --all
ONLINE target=mini2-avd/zte-real/m1-avd/mini3-avd ; UNREACHABLE target=mini4-avd
```

## 5. 未验证 / 边界（状态，非故障）

- **官方 verify 当堂绿读数：未取得** —— 沙箱 `env` 无 `HLOPS_TOKEN`、`~/.hermes/hlops.token` 不在
  ⇒ POST 401，判据进程未启动。lane 无权限补令牌（session 未经 `lane_supervise` 起）。
- **本 attempt 未在沙箱内直跑本体**：沙箱无 `aiohttp`（`/usr/bin/python3` 3.10 实测 `ModuleNotFoundError`；
  全 `$HOME` 无 aiohttp site-packages），工位无 `.venv` ⇒ 本体自举无处落。
- **run 日志读不到**：沙箱不挂 `~/hermes_space/hlopstate/runs/` ⇒ 只能靠账本 `fails=1` 无断言行 + 同 blob
  的绿对照来区分「断言红」与「环境红」。
- 未跑全量扫（红线）；未 `git push`、未并主仓、未重启服务、未发版、未往真实会话发消息；
  未读/打印任何 `*.token` / `*.key` / `*.pem` / `local.properties` / `.env`，未打印网关 env 值。

## 6. 收口建议（须协调者/宿主执行，lane 无权限）

1. **本 gate 的代码红已闭环**：开单现场红（读屏窗，红②）已随 `main` blob `9b06a01` 修掉；当前无残留夹具红。
2. **本 gate 当前不在链上**：`device_stop_button` 不在发版冒烟集 `ops/docs/smoke-set.tsv`，最新完整扫也不含它
   ⇒ M-817 的「链 hold」现在与它无关（当前 hold = `device_cold_start_long_chat`，另单）。建议按此
   对账/关 issue #1053，或把它**记账成抖动**而非继续重派。
3. **要取权威绿**：请在**空闲靶窗口**于宿主机跑
   `ops/hlops run --kind check --gates device_stop_button --wait`（有写令牌、设备无并发的口径），
   一次即得（同 blob 工位态 `5e29` 已绿 65.4s）。
4. 同类 `if _deps_ok(sys.executable)` 惯用式在 `gw/tests/*.py` 仍 ~21 处（本单路径只允许
   `gw/tests/device_stop_button.py`，超出本单可改面；根治应是共用自举模块或设备壳统一设 `PYTHONPATH`）——
   请另立单。

**BLOCKED**（官方 verify 绿）：沙箱无写令牌 ⇒ story 原文 verify 命令在 lane 内不可满足（401）。
已交付：逐条定性（产品/夹具/环境）+ 当堂 verify 读数（401）+ 三树同 blob 证据 + 开单现场红原文 +
账本/冒烟档抖动记账 + 环境红（`fails=1` 无断言行）区分证据。
