# M-817 · 第二实例独立复核（并发重复派单）· device_stop_button · 2026-12-03

角色：android lane **第二实例**（story M-817，`verify_gates=device_stop_button`，工位 `wt/android-4`，
分支 `lane/android`）。本工位在同一时段被**另一个 M-817 实例**驱动（与 M-803 / M-804 / M-805 /
M-808 / M-809 / M-810 / M-813 / M-814 / M-815 / M-816 记录的「并发重复实例」同现象）。
本实例**未改任何代码 / 判据 / 断言 / 阈值 / 观察窗**，只做独立复核与对账。

## 0. 结论先行

- 首实例已在本工位产出（本实例观察时处于 `git status` 的 staged：
  `A gw/tests/M-817-20261203.md`、`M gw/tests/device_stop_button.py`）：
  * **修** `gw/tests/device_stop_button.py:24-31` —— 假节点 `import` 的 `hermeslink` 插件包从写死
    主仓字面量 `/home/user/hermes_space/hermeslink/plugin` 改为**被测树**
    （`PLUGIN_DIR = str(Path(__file__).resolve().parents[2] / "plugin")`）。断言 / 阈值 / 观察窗**一字未改**。
  * **新增** `gw/tests/M-817-20261203.md`（首实例报告）。
- 本实例逐条复核：**全部复算一致**（§1）。一处按**实测**细化（不沿用首实例措辞）：
  本沙箱**有** `HLOPS_TOKEN`；官方 verify 当堂读数是 **`device_run_serialized`**（设备被一轮
  `role=manual` 全量扫 `20261203-081104` 单消费者占用），**不是**首实例的 `401`。两者都是
  **状态**、非门禁红 / 非产品故障（§1.1）。
- 红定性（同意首实例）：**环境（主因）+ 夹具字面量（同类，已清，非本轮触发器）**；
  产品链路逐行核对无缺件（§1.3 / §2）。
- 官方窄判据**当堂绿读数未测**：设备单消费者被在跑的全量扫占用（§1.1）。按 lane 铁律不抢靶、
  不绕锁、不空转复跑。

## 1. 独立复核（只认实测）

### 1.1 当堂 verify 读数：`device_run_serialized`（本沙箱有令）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    timeout 420 ops/hlops run --kind check --gates device_stop_button \
    --root /home/user/hermes_space/wt/android-4 --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_stop_button"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，
            拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交（设备单消费者，并发起会互相顶掉）..."}
```

- 占用者（只读，本实例实测）`ops/state/device_single_consumer.lock` =
  `sweep:20261203-081104 role=manual runid=20261203-081104 pid=831170 at=2026-12-03T08:11:04+08:00`；
  对应 `ops/state/sweep-20261203-081104.json`：`target={host:gavin@m1, serial:emulator-5554}`、
  `started_at=2026-12-03T08:11:05`、开跑后持续推进（在读时 `gates` 已 3 道、`updated_at=08:18:27`），
  逐道原文落 `ops/state/gate_logs/20261203-081104/`（`device_pairing` / `device_reply` /
  `device_notification` / `device_cold_start_long_chat`）。
- `ops/checks/sweep_guarded.sh:199` 枚举 `gw/tests/device_*.py` + `*_test.py`（全量，~65 道，
  `device_stop_button.py` 在其中）⇒ 这是一轮**数小时**的全量扫，本 lane 生存期内设备不可用。
- 读接口正常（无 401）：`GET :7799/health` / `:7799/status` 均应答；本 lane 租约在
  `lane=android story=M-817 worktree=/home/user/hermes_space/wt/android-4`。
- **与首实例读数的差异（如实分列）**：首实例沙箱无 `HLOPS_TOKEN`（`/runs` 恒 401）；本沙箱
  `env | grep -c HLOPS_TOKEN` = 2。`hlopd.py` 的 `POST /runs` **先**核令牌（无令即 401），
  设备单消费者守卫在**其后** —— 本沙箱带令，故走到守卫并得到 `device_run_serialized`。
  两者都是**状态**，不是门禁红。

### 1.2 本体离线自检（本实例复跑）

```bash
$ cd ~/hermes_space/wt/android-4 && \
  /home/user/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3 \
  -m py_compile gw/tests/device_stop_button.py   # rc=0
$ python3 -c "from pathlib import Path; p=Path('gw/tests/device_stop_button.py').resolve(); \
  print(p.parents[2]); print((p.parents[2]/'plugin'/'hermeslink'/'adapter.py').exists())"
/home/user/hermes_space/wt/android-4      # parents[2] = 工位根
True                                        # <工位>/plugin/hermeslink/adapter.py 真在
```

⇒ 首实例的选路正确：改后 `PLUGIN_DIR` 指向**被测树**的 `plugin`（lane 在工位里跑本体时不再
落到主仓字面量）。

### 1.3 产品链路逐行核对（同意「无缺件」）

本实例独立读行复核（行号为当堂实测）：

| 环 | 证据（行号） | 判 |
|---|---|---|
| 假节点发 typing 帧 | `gw/tests/device_stop_button.py:137,147`（`_send_frame({op:typing, active:True})`） | 一致 |
| 网关中继 typing 带 node | `gw/hermeslink_gateway/app.py:5089-5099`（`broadcast({...,"node":link.node_id}, profile=…, node=…)`） | 一致 |
| App 记 typing（键=node/profile） | `app/.../Link.kt:346` `typing["$node/$profile"]`、`:1635-1639` `markTyping(tNode, profile, active)`、TTL=5000ms `:74` | 一致 |
| Stop 仅在工作时画 | `app/.../ChatScreen.kt:1686` `overlayWorking=Link.isTyping(node,profile)`；`:1757` `if (overlayWorking)`；`:1785` `contentDescription=stopLabel` | 一致 |
| 点击 → 网关 | `ChatScreen.kt:1762` `Link.stopTurn` → `GatewayApi.kt:1297-1301` POST `/api/v1/stop` 读 `stopped` | 一致 |
| 网关转发并等 ack | `app.py:2349-2391` `handle_stop_turn`（在线 node→`link.send({op:stop})`→等 `stop.ack`→`{ok:True,stopped:bool}`） | 一致 |
| 节点回 `stopped=false` | `plugin/hermeslink/adapter.py:2195-2225` `_on_stop`（无活动会话 → `stopped=False` → 发 `stop.ack`） | 一致 |
| App 文案 | `app/src/main/res/values/strings.xml:357` `stop_nothing_running="Nothing is running in this chat"` | 一致 |
| 断言期望 | `device_stop_button.py:163-164` 期望 `"Nothing is running"` / `"没有在跑的任务"` | 一致 |

⇒ 没有「文案 / 控件 / 协议」缺件；红不在断言口径，也不在协议链。
`ChatScreen.kt:1694` 的 `if (!favorites)` 只把**收藏夹实事**排除模型浮层；本夹具是随机
`(node, profile)`，`Link.isFavoritesSession`（A-502）不会命中 ⇒ 普通会话照旧画 Stop。

### 1.4 同族字面量**不是**本轮触发器（复算）

12-03 同轮、同样写死主仓 `gw` 字面量、且**全绿**的门禁：
`device_links.py` **P** 172s、`device_image_viewer.py` **P** 113s、`device_keyboard_scroll.py` **P** 158s。
⇒ 同靶同刻，字面量本身不会把本道判红。

## 2. 抖动记账（复算 `ops/state/sweep-nightly-*.json`）

| 扫档 / main_sha | target | `device_stop_button.py` | 紧邻邻居（按 `started_at`） | 整轮 | 判定 |
|---|---|---|---|---|---|
| `nightly-20261201-111913` / `4d1fe25190` | gavin@m1 / emulator-5554 | **failed 266s**（15:16:50） | send_no_pill P/164 · settings_ime **F/273** · storage_buckets **F/308** · tall_bubble **F/247** | 115 道 / 31 红 | 坏窗口（邻居同红）→ 环境 |
| `nightly-20261202-033000` / `979ee3799e` | gavin@m1 | —（本格未跑到；`whole_run_wedge=true`） | — | — | 无本道读数 |
| `nightly-20261203-033003` / `f9e6c12b76` | gavin@m1 | **failed 242s**（07:51:17） | settings_ime **P/277** · storage_buckets **P/200**；同窗红在**其后**：tall_bubble F/258、typewriter F/126 | 65 道 / 31 红 | 孤立红 / 晚段退化簇簇首 |
| 12-03 本实例 check | gavin@m1 | **未测**（`device_run_serialized`） | — | — | 状态非故障 |

- **本实例对照首实例的一处细化（不矛盾）**：12-03 本道的**紧邻**两道（settings_ime、storage_buckets）
  是绿的，最近的同窗红出现在它**之后**（tall_bubble 07:58、typewriter 08:03），再往后
  `typing_under_load` 08:05 **11s** / `unread_pill` 08:05 **8s** / `withdraw_image` 08:06 **9s** /
  `app_fanout_backpressure_test` 08:06 **9s**（末四道秒红 = 设备不再响应）。故：
  * **12-01**：属「邻居同红」的坏窗口（环境证据确凿）；
  * **12-03**：属**孤立红 / 退化簇簇首** —— 仅凭 `status` 分不清「晚段设备退化」与「本道自身时序抖动」，
    需 M-799 逐道 reason（哪条 FAIL / 是否超时）才能定性到底。
- **靶存活反证**：`ops/state/target_watchdog.trace` 本实例复算含 232 行 `ok: 靶在线（gavin@m1:emulator-5554）`，
  末条 `2026-12-03 08:15:45` ⇒ 红不是「宿主不可达」。
- **代码不变旁证**：`git diff f9e6c12 HEAD -- gw/tests/device_stop_button.py` = 空（本道本体自 12-03
  03:24 起未变），红不来自本道代码被改。

## 3. 改了哪些文件

- 本实例只新增 `gw/tests/M-817-second-instance-20261203.md`（本文件）。
- 首实例的 `gw/tests/device_stop_button.py:24-31`（+6/−1）与 `gw/tests/M-817-20261203.md` 由首实例提交；
  本实例不重复改、不覆盖。
- 未动 `ops/`（禁改）、`macos/`（禁改）；未 `git add -A`；未夹带其它 lane 的文件。

## 4. 未验证 / 边界（状态，非故障）

- **官方 verify 绿读数：未测** —— 设备被 `role=manual` 全量扫 `20261203-081104` 单消费者占用
  （`ops/state/device_single_consumer.lock` 在持；`hlops run` → `device_run_serialized`）。
- **哪一格断言红：未测** —— 12-03 夜间扫早于 M-799「逐道原文落盘」接线，`ops/state/gate_logs/`
  下无 `nightly-20261203-033003/`（当堂只有 `20261203-081104/`、`20261203-080458/`）；逐道
  `gate_results.jsonl` 在**主仓工作树**（本沙箱只挂主仓 `.git`，读不到）。不猜「是第几条」，只给形状。
- **真靶端到端（推送耗时 / install 回显 / 点击后 toast 原文）：未测** —— 同上。静态证据 = §1.2 自检 +
  §1.3 逐行 + §1.4 同族反证 + §2 两轮扫档。
- **修法残余边界**：本次只清字面量，不触碰时序窗口（判据不许放宽）。若同窗复现仍红，需要的是
  M-799 落盘后的**逐道 reason**，而不是再放宽观察窗。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥类文件、
  未打印网关 env 值。

BLOCKED: 窄判据当堂绿读数未取得 —— 设备被 `role=manual` 全量扫 `20261203-081104` 单消费者占用
（`ops/state/device_single_consumer.lock` 在持；`hlops run --kind check --gates device_stop_button
--root /home/user/hermes_space/wt/android-4 --wait` → `{"error":"device_run_serialized",...}`），
属**状态**而非门禁红 / 产品故障，按 lane 规则不抢靶、不绕锁、不空转复跑。本实例独立复核与首实例一致：
产品链路无缺件；夹具同类字面量缺陷已由首实例清除（`device_stop_button.py:24-31` 改走被测树，且
同轮同字面量的 `device_links`/`device_image_viewer`/`device_keyboard_scroll` 全绿 ⇒ 非触发器）；
红定性环境（12-01 坏窗口）+ 12-03 孤立红/退化簇簇首。
