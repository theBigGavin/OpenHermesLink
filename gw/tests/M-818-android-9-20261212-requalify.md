# M-818 · android-9 · 6 道链 hold 红 · 复跑定性 + 抖动记账 · 2026-12-12

角色：HermesLink **android lane**（story `M-818`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`（分支 `lane/android`，HEAD `7dafbb6`），
`HL_DEVICE_HOLDER=lane-android-M-818`。
`verify_gates = app_fanout_backpressure_test device_tall_bubble device_typewriter
device_typing_under_load device_unread_pill device_withdraw_image`；
`verify_cmd = ops/hlops run --kind check --gates <上列 6 道> --wait`。

> 本 attempt 的读数只认实测：命令输出、`x/y passed`、`run/<id>` gate_rows、logcat 行。
> **未改任何断言 / 阈值 / 判据本体 / 产品代码**（`git diff` 只新增本报告，§6）。本工位 `.venv`
> 补装了 `Pillow`（`device_tall_bubble` 依赖，`.gitignore` 掉，不入提交）；沙箱按 A-503 复建
> `~/.hermes/hermeslink-gw-staging.env`（环境恢复，§2.3）。

## 0. 结论先行（逐条定性）

| gate | 本 attempt 实测读数 | 定性 |
|---|---|---|
| `app_fanout_backpressure_test` | **green** `5/5 passed` `stalled=['-']`（工位 `.venv`，见 §3.1） | 工具/解释器（`ebba931` 自举后已消）——**非红** |
| `device_tall_bubble` | **green** `4/4 passed` 四项 `mean_diff=0.00`（隔离已链接靶 `mini2-avd`，§3.2） | 夹具/产品**绿**；账本红（默认靶 m1）= 环境（§4.1） |
| `device_typewriter` | 默认靶 **红** `seed line not visible after deep-link open`（§3.3）；钉到 mini2 仍红 `part1@dump1=False part2@dump2=False`（§3.4） | **环境**（默认靶 App 未配对，§4.1）+ 忙靶瞬态观察窗（§4.4） |
| `device_typing_under_load` | **green** `3/3 passed` `B p90=93.0ms vs limit 175.5ms (A=109.0ms)`（§3.5） | **非红**（jank 高但阈值过） |
| `device_unread_pill` | 默认靶 **红** `screen=['Sat, Dec 12','Home','Gmail',…]`（Launcher，§3.6）；钉 mini2 仍红，屏在 Launcher/Google app/联系人列表间跳（§3.7） | **环境**（默认靶 App 未配对；mini2 靶争用） |
| `device_withdraw_image` | 默认靶 **红** `screen=[]`+`Retrying (attempt 6)…`（§3.8）；钉 mini2 仍红，屏出现**另一道门禁的诊断浮层** `【diagnostics 1797005699】`（§3.9） | **环境**（默认靶 App 未配对；mini2 靶争用） |

**一句话**：账本这条链的红是**环境类**——官方 `--kind check` 落在 `ops/device_host.conf` 默认靶
`gavin@m1` = **m1-avd**，而该靶 App **未配对**（`versionCode=1/versionName=0.1.0` 的 gradle 默认构建，
logcat **零条** `endpoint chosen|cached` / `linked (hello.ack)` ⇒ `Link.api==null`，一切发送/上屏都不可能）；
在**隔离已链接**的 `mini2-avd` 上，`device_tall_bubble`（4/4）与 `device_typing_under_load`（3/3）当堂绿，而
`typewriter/unread/withdraw` 仍红但红形状是**靶争用/瞬态观察窗**（屏跳到 Launcher/Google app、出现别的
门禁的诊断浮层、outbox `Retrying`）。**未定位出任何产品/夹具的确定性缺陷**（受控复现见 §4.4：
App 能开、seed 能上屏、stream 能落屏 3 秒）。判据断言/阈值/判据壳一字未改。

## 1. 官方 verify 入口（本 attempt = BLOCKED，状态非故障）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check \
    --gates app_fanout_backpressure_test device_tall_bubble device_typewriter \
            device_typing_under_load device_unread_pill device_withdraw_image \
    --root /home/user/hermes_space/wt/android-9 --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

- 实测：本沙箱 `env | grep -i HLOPS` 只有 `HL_DEVICE_HOLDER=lane-android-M-818`；
  `ls ~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/` 均 `No such file or directory`。
  读接口正常：`GET :7799/health` → `{"ok": true}`。
- 读法：**提交不了 = 状态类，非故障**；按 lane 铁律不空转复跑、不抢靶。故本 attempt 用**直跑门禁壳**
  （与 hlopd `--kind check` 调同一把壳）取读数（§3）。

## 2. 环境事实（本 attempt 实测）

### 2.1 靶存活（只读，`ops/dev.sh probe --all`）

```
ONLINE target=mini2-avd host=mini2 serial=emulator-5554 get-state=device
ONLINE target=mini3-avd host=mini3 serial=emulator-5554 get-state=device
UNREACHABLE target=mini4-avd host=mini4 serial=emulator-5554 get-state=error: device 'emulator-5554' not found
ONLINE target=m1-avd host=gavin@m1 serial=emulator-5554 get-state=device
ONLINE target=zte-real host=gavin@m1 serial=320525051836 get-state=device
```

### 2.2 默认 verify 靶（`gavin@m1` = m1-avd）的 App 状态 —— **环境红根因**

```bash
$ HL_TARGET=m1-avd bash ops/dev.sh shell -- 'dumpsys package cd.hermes.hermeslink' | grep version
    versionCode=1 minSdk=26 targetSdk=37
    versionName=0.1.0
$ HL_TARGET=m1-avd bash ops/dev.sh shell -- 'logcat -d -s HermesLink' | grep -cE \
    'endpoint (chosen|cached)|linked \(hello.ack\)'
0        # 整个 logcat 里 0 条链路行 ⇒ App 从未建链（未配对）
```

- `versionName=0.1.0/versionCode=1` 是 gradle **未带 `-PversionCode/-PversionName`** 的默认版本（`env-facts.md`
  §4 明写「缺省会打成假版本 0.1.0/1」）⇒ 默认靶上装的是**非发布包**、且**未配对**（`Link.start()` 首行
  `if (!store.isConfigured) … UNCONFIGURED` / `Link.kt:739`，`LinkGateway.kt:14` 的 `api==null`）。
  在该靶上跑任何设备门禁都必红（`link not configured` ⇒ 发送失败/上不了屏），与产品无关。

### 2.3 健康靶对照（`mini2-avd`，已链接到 staging）

```bash
$ HL_TARGET=mini2-avd bash ops/dev.sh shell -- 'dumpsys package cd.hermes.hermeslink' | grep version
    versionCode=419 minSdk=26 targetSdk=37
    versionName=0.7.102
$ … logcat -d -s HermesLink | grep -E 'endpoint cached|linked \(hello.ack\)' | tail -3
12-12 02:51:00 endpoint cached: https://staging.example.com (direct=false)
12-12 02:51:01 linked (hello.ack)
12-12 02:51:01 linked (hello.ack)
```

- 工位 `.venv` 无 `PIL` ⇒ `device_tall_bubble` 本体 `from PIL import …` `ModuleNotFoundError`（工具类假红）；
  本 attempt 补装：`pip install Pillow` → `Pillow-13.0.0`（§6）。
- 沙箱无 `~/.hermes/hermeslink-gw-staging.env` ⇒ 夹具读不到 `HERMESLINK_DB_URL`/`HERMESLINK_APP_TOKEN`；
  按 `docs/DEVICE-GATES.md`「沙箱里跑设备夹具（A-503）」复建（只改库名→`hermeslink_staging`、公开地址→
  `https://staging.example.com`、`DIRECT_PORT=0`/`DIRECT_URLS=`、媒体目录）。复核：
  `node_credential()` 对 staging 成功（`gw_base=http://127.0.0.1:9890 db_name=hermeslink_staging`）。

### 2.4 并发消费者（靶争用读数）

- `GET :7799/status` 本 attempt 观测到的并发：
  `20261212-025305-3cc5 lane hermes [M-818]`（02:53:05 起，**同 story 的并发 lane**，03:22:04 `aborted`）；
  `20261212-025606-1b81 gates accept-pump2 [device_list]`（02:56:06 起，`dev_env={"HL_DEVICE_SHARD":"1","HL_DEVICE_POOL":"1"}`）；
  `20261212-025609-6104 check android green`（02:56:09，非本 attempt 提交）。
- `ssh mini1 cat ~/.hermes-device-busy-emulator-5554` = `lane-android-M-813|1796949627|90722`（mini1 被另一 lane 持）。
- `device_busy.sh check mini2/mini3 emulator-5554` = `FREE`（busy 文件不在），但**实际屏态被改**（§3.7/§3.9）
  ⇒ 有些消费者不走 `device_busy.sh` 这条锁（与 M-909 §1 记的 mini3 争用同现象）。

## 3. 本 attempt 直跑门禁壳的读数（与 hlopd `--kind check` 同一把壳）

**靶选择上的一个关键事实**：`device_tall_bubble.sh` 走**完整设备壳**（`device_gate_shell.sh` 的
`device_gate_main`，会注入 `HERMESLINK_DEV_HOST/SERIAL`）；而
`device_typewriter.sh / device_typing_under_load.sh / device_unread_pill.sh / device_withdraw_image.sh`
是**旧式直转发壳**（`WT/gw/tests/<name>.py`），**不注入靶** —— 本体 `devhost.HOST` 回落到默认
`gavin@m1`（`devhost._default_device_host()`；实测 `devhost.HOST='gavin@m1'`）。故：
- 用**默认靶**（不设 `HERMESLINK_DEV_HOST`）= 驱动 **m1-avd**（未配对）；
- 设 `HERMESLINK_DEV_HOST=mini2` = 驱动 **mini2-avd**（已链接）。

### 3.1 `app_fanout_backpressure_test`（green）

```bash
$ HL_RUN_ROOT=…/wt/android-9 bash ops/checks/app_fanout_backpressure_test.sh
PASS [2] node ingest stayed fast with a stalled subscriber — 200/200 rows acked … elapsed=1.75s budget=30.0s
PASS [4] /api/v1/diagnostics exposes per-link queue + dropped, queue stays bounded — queue=['-',164,0 …]
PASS [5] the stalled link is visible (pending>0 while it refuses to read) — stalled=['-']
5/5 passed
fails=0
```

### 3.2 `device_tall_bubble`（隔离已链接靶 mini2 = green 4/4）

```bash
$ HL_RUN_ROOT=… HL_DEVICE_POOL=1 HL_DEVICE_SHARD_TARGETS=mini2-avd HL_DEVICE_HOLDER=lane-android-M-818 \
    bash ops/checks/device_tall_bubble.sh
== device target: target=mini2-avd serial=emulator-5554 model=sdk_gphone64_arm64 host=mini2 …
PASS open lands at the true bottom of a taller-than-viewport bubble — mean_diff=0.00 (limit 6.0)
PASS stream growth stays pinned to the bottom — mean_diff=0.00
PASS jump-to-bottom returns to the same bottom — fab=True left_tail=True mean_diff=0.00
PASS no self-inflicted jump after reaching the bottom by hand — mean_diff=0.00 over 2.5s idle
4/4 passed
fails=0
```

### 3.3 `device_typewriter`（默认靶 m1-avd = 红，环境）

```bash
$ HL_RUN_ROOT=… bash ops/checks/device_typewriter.sh          # devhost.HOST=gavin@m1（未配对）
[gw/tests] fixture gateway = http://127.0.0.1:9890
FAIL  probe chat opened — seed line not visible after deep-link open
fails=1
```

### 3.4 `device_typewriter`（钉 mini2 = 仍红，瞬态/争用）

```bash
$ HERMESLINK_DEV_HOST=mini2 HERMESLINK_DEV_SERIAL=emulator-5554 HL_RUN_ROOT=… bash ops/checks/device_typewriter.sh
FAIL  bubble text grows between dumps 2s apart — part1@dump1=False part2@dump1=False part2@dump2=False
FAIL  final text rendered
FAIL  no double render (draft gone, one bubble) — count(part3)=0 count(final)=0
FAIL  final bubble renders the quote live — seed-excerpt count=0
PASS  gateway stored only seed+final, zero stream rows — kinds=['message','message']
FAIL  mid-stream ghost appears then self-destructs <=11s — seen=False still_there=False
FAIL  cold start shows no half-typed draft — ghost_gone=True chat_visible=False
1/7 passed
fails=1
```

### 3.5 `device_typing_under_load`（默认靶！但 = green 3/3）

```bash
$ HL_RUN_ROOT=… bash ops/checks/device_typing_under_load.sh
PASS  arriving messages do not slow typing down (p90 vs no-load baseline) — B p90=93.0ms vs limit 175.5ms (A=109.0ms)
PASS  arriving messages do not add jank (vs no-load baseline) — B janky=87.7% vs A=92.3%
3/3 passed
fails=0
```

> 注：本道本体用 `device_ui.ensure_contact_known` 等共享助手，**不依赖 App 处于 probe 会话**，
> 故即便默认靶 m1 未配对（§2.2），它仍取到帧时读数并过阈值 ⇒ 与 §0 的「非红」一致。

### 3.6–3.9 `device_unread_pill` / `device_withdraw_image`（红，环境）

`device_unread_pill` 默认靶：

```
FAIL  chat list reachable — screen=['Sat, Dec 12','Home','Gmail','Photos','YouTube','Phone','Messages','Chrome']
FAIL  ↓ N pill appears while reading history — screen=['3:16','T-Mobile','3G','Phone two bars.','Battery charging, 100 percent.',…,'Edit order of settings.','Signed in as Owner']
```

（屏是 **Launcher / 展开的快捷设置面板**，本体根本没在前台。）

`device_unread_pill` 钉 mini2：`chat list reachable`/`row shows the unread count 3 (Tunnel · linked)` 过，
但 `chat opens` 后屏又跳成 `['Google app','Search','Voice search','Google Lens',…]`、再跳回联系人列表
（`['HermesLink','Tunnel · linked','…','收藏夹','01:15']`）⇒ 前台被外部消费者抢走。

`device_withdraw_image` 钉 mini2：

```
PASS  chat opens / attach offers Photos / Files
FAIL  picked image lands in the composer staging area — screen=['Google app','Search','Voice search','Google Lens',…]
FAIL  long-press right after send offers Withdraw — screen=['Sat, Dec 12','Home','Gmail','Photos','YouTube',…,'Google app']
FAIL  undo window restored to 10 s — screen=['【diagnostics 1797005699】 -- window -- window=[0,0][1080,2400] …']
```

（末条的屏上是**另一道门禁留下的诊断浮层** `【diagnostics …】` ⇒ 同一时刻有并发门禁在驱这台靶。）

## 4. 逐条定性 + 区分证据

### 4.1 为什么账本这条链红 = 环境（默认靶 App 未配对）

官方 `--kind check` 不带 `--dev-pool/--dev-host`，设备壳回落到 `ops/device_host.conf` 第一条
`gavin@m1` = **m1-avd**；m1-avd 的 App `versionCode=1/0.1.0`、logcat 零条链路行（§2.2）⇒ `Link.api==null`
⇒ 一切 seed/stream/发送不可能成功。**判据本身没有「能红能绿」的入口可用**（先决条件不满足），
这与 `device-favorites` 的 M-909 §8 是同一根因面（`link not configured` 六连）。

### 4.2 `app_fanout` / `typing_under_load` **不是红**

- `app_fanout`：`5/5`、`stalled=['-']`（与 12-11 的 `ebba931` 自举修后一致）。
- `typing_under_load`：`3/3`、`B p90=93.0ms vs limit 175.5ms`。12-11 账本 `#1051` 的那次红读数
  `B p90=400.0ms vs limit 312.0ms` 是**忙靶**当刻的 p90（对照阈值随设备负载缩放，附 `A=200.0ms`）；
  本 attempt 同码同靶过阈值 ⇒ 那一次是靶态抖动，不是判据/产品缺陷。

### 4.3 `device_tall_bubble` 绿在隔离靶上 —— **非产品/夹具缺陷**

完整设备壳（会注入靶）在 `mini2-avd`（已链接、`--dev-pool`）上 `4/4`、四项 `mean_diff=0.00`。
账本红（`mean_diff≈35` 与 `exit=4`）都出现在默认靶 m1-avd 的坏靶窗口里 ⇒ 环境。

### 4.4 `device_typewriter` 的红形状 = **瞬态观察窗**（受控复现：stream 真能落屏）

用一个受控脚本（seed→deep-link open→等 `linked`→`op=stream`→逐秒读屏，**只读、不入提交**）在 mini2 上：

```
SEED visible= True
[t+1s] part1_visible=True   [t+2s] True   [t+3s] True   [t+4s] False  …
```

⇒ App **确实**打开了 probe 会话、seed 上屏、`op=stream` 的草稿**确实落屏约 3 秒**；`device_typewriter`
本体的 `part1@dump1=False …` 是**满靶当刻的读屏窗口**没踩到那 3 秒（同靶同码在 12-11 `b0d3`/`5d9f` 是
`ghost_gone=True chat_visible=True` 绿）。**所以这不是判据缺件、也不是产品缺陷**；是忙靶 + 并发消费者
（§2.4）下的观察窗/争用。断言一字未改（本体早有的「有界轮询 + 等 `linked (hello.ack)` 再开流」仍在）。

### 4.5 `device_unread_pill` / `device_withdraw_image` 的红形状 = **前台被抢 / 空 dump / 别的门禁浮层**

屏文案在 Launcher、Google app、联系人列表、快捷设置面板、`【diagnostics…】` 之间跳；`screen=[]` 空 dump；
outbox `Retrying (attempt 6)…`。这些都是**环境/争用**的签名（M-909 §1 已把同类判为环境类；`DEVICE-GATES.md`
§6.2「投递类夹具要等订阅成立」的失败长相）。同码在 12-11 `b0d3`（unread `Tunnel · linked`）、
`145058-b0d3`/`150934-5d9f`（withdraw `screen=[]` 经紧采样后绿）都拿到过绿 ⇒ 非确定产品红。

## 5. 抖动记账（口径：`GET :7799/runs/<id>` gate_rows + 本 attempt 直跑）

| 时刻（12-11→12） | 来源 / 靶 | app_fanout | tall_bubble | typewriter | typing | unread | withdraw |
|---|---|---|---|---|---|---|---|
| 12-11 18:32 | check `183242-1f2c` / m1 | ok | **F** 36.18 | ok | ok | **F** `pill=''` | **F** `snack=''` |
| 12-11 19:51 | check `195119-bc66` / m1 | ok | ok 0.00 | ok | ok | ok（`Tunnel · connecting`） | **F** `snack=''` |
| 12-11 22:14 | check `221441-6d57` / m1 | ok | **F** `chat not laid out` 2645.9s | **F** `seed line not visible` | ok | **F** Launcher | **F** `screen=[]` |
| 12-12 00:31 | check `003112-dba4` / m1 | ok | **F** `exit=4` | **F** `seed line not visible` | ok | **F** Launcher | **F** `screen=[]` |
| **12-12 03:0x** | 本 attempt 直跑 / **mini2(隔离)** | **ok 5/5** | **ok 4/4 0.00** | **F** `part1@dump1=False`（stream 受控可见 3s） | **ok 3/3** | **F** 屏跳 | **F** 屏跳+浮层 |
| **12-12 03:0x** | 本 attempt 直跑 / m1（默认） | — | — | **F** `seed line not visible` | **ok 3/3** | **F** Launcher | **F** `Retrying`/`screen=[]` |

- 红/绿在**同靶同码间轮换**（`tall_bubble` m1 36→`exit=4`；`unread`/`withdraw` 时绿时红）⇒ 非确定产品缺陷。
- 每道都有绿读数：`app_fanout`（`5/5`）、`tall_bubble`（mini2 `4/4`）、`typing`（`3/3`）；
  `typewriter`（12-11 `b0d3`）、`unread`（12-11 `b0d3`）、`withdraw`（12-11 `5d9f`）。
- 并发消费者：`lane hermes [M-818]`（§2.4，03:22 aborted）+ accept-pump/发版冒烟扫；mini1 被
  `lane-android-M-813` 持。设备是单消费者资源（M-615/M-498）。

## 6. 改了哪些文件

- **新增** `gw/tests/M-818-android-9-20261212-requalify.md`（本报告）。**产品代码 / 判据本体 / 断言 / 阈值
  / 判据壳一字未改**（`git diff --stat` = 1 file changed，仅本报告）。
- 工位 `.venv` 补装 `Pillow-13.0.0`（`.gitignore` 掉，不入提交）；沙箱复建
  `~/.hermes/hermeslink-gw-staging.env`（A-503 环境恢复，不入提交）。

## 7. 未验证 / 边界（状态，非故障）

- **官方 `--kind check` 绿 run：未取得** —— 本 attempt 无 hlopd 写令牌（§1），按铁律不空转复跑。
  绿 run 应由**有写令牌的入口**在**健康靶**上产出（会自动关 `check:` 形态单）。
- **单条 6/6 绿组合 run：未取得** —— 默认靶 m1 未配对（§2.2），mini2 被并发消费者抢前台（§2.4/§3.7/§3.9）。
- 未动 `macos/`、`ios/`；未读/打印密钥类文件；未发版 / 未整轮扫 / 未 `git push` / 未重启服务 /
  未往真实会话发消息。

### 收口（hand back）

红是**环境类**，修点不在本 lane（`gw/tests,app`）能碰的面：
1. **主修**：默认 verify 靶 `m1-avd` 的 App 未配对、且装的是 gradle 默认包（`0.1.0/1`）——
   先 `ops/checks/prepare_device.sh /home/user/hermeslink-release-<ver>.apk --serial emulator-5554`
   （`HERMESLINK_DEV_HOST=gavin@m1`）重装 + 配对到 staging，再用官方 verify 取绿 run；或
2. 用**健康靶池**跑 verify（把 `--dev-pool`/`--dev-targets mini2-avd,mini3-avd` 透传进 `--kind check`，
   目前这条 check 路径默认走 conf 默认靶）；或
3. 设备壳的靶选择**换代**：把 `device_typewriter/typing_under_load/unread_pill/withdraw_image.sh`
   这四个**旧式直转发壳**改成与 `device_tall_bubble.sh` 同款的 `device_gate_main`（这样官方 check
   也能按池/按 `ef_pick_target` 取到**可达**靶）——属 `ops/`（治理仓）改动，本 lane 无写权。

**BLOCKED：** 官方 verify 绿 run 未取得（无写令牌，§1）；且实测默认 verify 靶 `m1-avd` **App 未配对**
（§2.2）⇒ 在该靶上这是一条**判据无法转红的先决条件**（环境类）。本 attempt 交付：6 道逐条定性（§0/§4）
+ 隔离靶绿读数（`tall_bubble 4/4`、`typing_under_load 3/3`、`app_fanout 5/5`）+ 抖动记账（§5）
+ 受控复现区分证据（§4.4：App 能开 / seed 能上屏 / stream 能落屏），**未改产品与判据一字**。
