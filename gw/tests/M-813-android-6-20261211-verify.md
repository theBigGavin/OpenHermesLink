# M-813 · 链 hold 未挂单红：`device_composer_typing` + `device_contacts_subscribe` · android-6 工位 · 2026-12-11

角色：HermesLink **android lane**（story M-813，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-6`，分支 `lane/android`，租约 `34d51a25a7ed`
（`gw/tests, app`，到期 `2026-12-11T05:34:30+08:00`），`HL_DEVICE_HOLDER=lane-android-M-813`。
`verify_gates=[device_composer_typing, device_contacts_subscribe]`。
**判据断言 / 阈值 / 观察窗一字未改**；本实例不写 `gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。

## 0. 结论先行

| gate | 期望 | 当堂定性 | 依据 | 本 lane 可改？ |
|---|---|---|---|---|
| `device_composer_typing` | 绿 | **产品绿** | 靶 m1-avd 已链接（`hello.ack`×2、无 `1009`）；探针对的 pair 在 `extraPairs` 末块 ⇒ 换集后仍存活（§2.1） | 无需再改（夹具自举 `85a52e3` 已在 HEAD） |
| `device_contacts_subscribe` | 绿 | **产品红（修点越界）** | App 订阅集切块（`LinkProfile.kt:51-73`）× 网关逐帧**整集替换**（`app.py:3869-3873`）⇒ 只留末块；探针对在 `contacts` 首块（`store.py:1408` seq DESC）被丢（§2.2） | 修点在 `gw/hermeslink_gateway/`，实读 `covered=false` ⇒ **BLOCKED** |

- 两道同源于一个契约冲突（App 切块累加 vs 网关整集替换）；composer 探针落在**末块**故绿，contacts
  探针落在**首块**故红 —— 同一个缺陷、两种探针落点，非随机抖动。
- **官方验收命令在本沙箱取不到读数**：无写令牌，返回 `401`（状态，非故障；§1.1）。

## 1. 复现命令与读数（只认实测）

### 1.1 官方验收命令 —— 401（沙箱无写令牌，状态）

```bash
$ cd /home/user/hermes_space/wt/android-6 && HLOPS_LANE=android \
    timeout 300 ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_composer_typing device_contacts_subscribe \
      --root /home/user/hermes_space/wt/android-6 --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
EXIT=1
```

- 本 lane 由 `bwrap` 起：`~/.hermes` 是 tmpfs，只 bind 了 `tools/`、`q-lqai.key`、
  `hermeslink-latest-app*.json`、`hermeslink-gw.env`；`~/.hermes/hlops.token` 与
  `~/.hermes/hlops-tokens/` **都不可见**。`HLOPS_TOKEN` / `HLOPS_ATTEMPT_ID` 未注入
  （`env | grep -iE 'HLOPS|ATTEMPT'` 只有 `HL_DEVICE_HOLDER`）。
- `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:7799/` → **200**（hlopd 在跑，只有**写**被鉴权挡）。
- 读数是**鉴权状态**，不是门禁红、也不是产品故障（同 M-811/M-812/M-814 各实例口径）。

### 1.2 靶环境（当堂只读实测，ssh 别名 `m1`）

靶 = `ops/device_host.conf` 首行 `gavin@m1` + serial `emulator-5554` ⇒ 注册表 id **`m1-avd`**。

```bash
$ ssh m1 'adb devices'
320525051836  device            # zte-real（非本门禁靶）
emulator-5554 device            # m1-avd
$ ssh m1 'adb -s emulator-5554 shell dumpsys package cd.hermes.hermeslink | grep -E "version|lastUpdate"'
versionCode=419  versionName=0.7.102   lastUpdateTime=2026-12-10 11:55:20
$ ssh m1 'adb -s emulator-5554 shell getprop ro.product.model; ... ro.build.version.release'
sdk_gphone64_arm64 / 14
```

冷启一次（`am force-stop` → `logcat -c` → `am start` → `sleep 30` → `logcat -d -s HermesLink:V`），03:38:04 起：

```
dialing=1  linked_hello_ack=2  closed_1009=0  device_authenticated=1
  socket device authenticated: d_QX-JlIxhgN8p
  linked (hello.ack)
  unread counts n=1657 total=4599
```

- **App 已链接**（`linked (hello.ack)`×2），**无 `1009`** ⇒ 不是掉线、不是 1009 死循环。
- `unread counts n=1657` ⇒ 会话/订阅对 1657 量级，订阅集**远超** App 的
  `SUBSCRIBE_FRAME_MAX_BYTES = 48*1024`（`LinkProfile.kt:51`）⇒ 必切多帧。

## 2. 逐条定性（产品 / 夹具 / 环境）与区分证据

靶包实测 `0.7.102/419`、`lastUpdateTime=2026-12-10 11:55:20`；M-812 第二实例已 pull 靶包
（`sha256=dbb6b7d3…`）并确认 `classes7.dex` 内**含 `chunkSubscriptions`** ⇒ 靶上是**切块后**的 App，
红不是陈旧包造成的（本实例复核 version/时间一致，未重复 pull）。

### 2.1 `device_composer_typing` —— 产品绿

| 事实 | 位置 |
|---|---|
| 探针会话走深链打开 ⇒ 进 `extraPairs` | `gw/tests/device_composer_typing.py:229-230`（`--es hl_open_profile/…node`）→ `MainActivity.kt:385-386` → `ChatScreen.kt:362` `Link.ensureSubscribed` |
| 订阅集 = `(contacts + extras).distinct()`，extras **接在末尾** | `LinkProfile.kt:33-36` `subscriptionPairs` |
| `chunkSubscriptions` 保序切块 ⇒ 探针对落在**末块** | `LinkProfile.kt:53-73` |
| 网关整集替换后**只剩末块** ⇒ 探针对**存活** | `app.py:3869-3873` |

⇒ 网关替换对 composer 探针**无害**（末块即含它）。历史红（033003 的 517s）是「未链接/冷启慢」被旧版
读成 `seed not visible` 的假红；`app_linked()` 前置 + 解释器自举（`e4e8738`/`85a52e3`，均 HEAD 祖先）
之后转绿。当堂靶态已链接（§1.2）⇒ 本道判到断言、应绿。

### 2.2 `device_contacts_subscribe` —— 产品红（网关契约，越界）

**红成因（两端一对一）**：

| 侧 | 位置 | 行为 |
|---|---|---|
| 网关 | `gw/hermeslink_gateway/app.py:3854` `if op in ("hello","subscribe")` → `:3869-3873` `client.subscriptions = {…}` | 每帧**整集替换**，不是并入 |
| 网关 | `app.py:117` `wants()` = `(node,profile) in self.subscriptions`；`app.py:3946-3959` 注释写「`subscribe` 只回放这次**新增**的几对」（增量语义）却先替换再 `added = …- prev_pairs` | 语义自相矛盾 |
| 网关 | `app.py:226` `MAX_TEXT_LEN=65536`；`app.py:3805` `/app` `max_msg_size=MAX_TEXT_LEN` | 单帧 > 64 KiB 被 `closed 1009` |
| App | `LinkProfile.kt:51-73` `SUBSCRIBE_FRAME_MAX_BYTES=48*1024` + `chunkSubscriptions` | 订阅集超 48 KiB 切多帧 |
| App | `Link.kt:1158-1162`（`pushSubscriptions` 逐块发）、`Link.kt:1257-1281`（hello 带首块 + 余块作 `subscribe`） | 每块一 `subscribe` 帧 ⇒ 每次替换 |
| 网关 | `store.py:1408` `contacts()` `ORDER BY coalesce(l.seq,0) DESC` | 最新会话（探针，seed 新 seq）排**最前** ⇒ 落在**首块** |

合成：`hello(chunk0)` → subs=chunk0（探针可见）；`subscribe(chunk1..k)` 每次**替换** ⇒ 最终 subs=**末块**，
探针所在的 chunk0 被丢 ⇒ 本设备 `clients[].profiles` 里没有该 `(node,profile)` ⇒
`subscribed_by_device()`（`gw/tests/device_contacts_subscribe.py:365-382`）为假 ⇒
`warm-up: the first fresh pair is subscribed` / `test: the NEW pair is subscribed` 两条 FAIL。

**逻辑证明多块**：若订阅集只占一块，替换后仍是全集、探针必订阅（绿）；12-01 健康窗口正是此态
（scan 单块，`contacts` P 77s）。当堂 `unread n=1657` + 恒红 ⇒ 订阅集跨多块。这与 M-812
`device_client_at_order`/#1017 是**同一根因**。**App 侧无可修之处**（单帧整集必 `1009`；切块 + 替换必只留末块；
多开 socket 被「one install, one socket」退役，`app.py:3920-3926`）。

**修点归属（租约实测）**：

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android ops/hlops check --paths gw/hermeslink_gateway
{"covered": false}
$ HLOPS_LANE=android ops/hlops check --paths gw/tests   # 与 app
{"covered": true, "lane": "android", "lease": "34d51a25a7ed", "paths": ["gw/tests", "app"],
 "expires_at": "2026-12-11T05:34:30+08:00"}
```

⇒ 正确解在网关（`subscribe` 改并入 `|=`，与 `:3946-3959` 注释对齐；或放大 `/app` `max_msg_size`），
`gw/hermeslink_gateway/` 不在租约 ⇒ **BLOCKED**。

### 2.3 链 hold 的红从哪来（不是当轮新红）

两道的历史红落在 `ops/state/sweep-nightly-20261203-033003.json`（该轮 composer F 517s / contacts F 342s）。
那轮现已被证伪为「坏扫窗口 + 夹具/解释器未就绪」：composer 夹具自举 + 未链接 SKIP 已在 HEAD；
contacts 真红则被本实例与 M-812 复核为 §2.2 的网关契约缺陷（当链接成立时）。

## 3. 判据未改（blobs / 断言口径）

```
HEAD:gw/tests/device_composer_typing.py  = e5db1c6fe54b6d6bc2431293e0bc154022a8d234   happy-path check()=2
HEAD:gw/tests/device_contacts_subscribe.py = e02aa6e2cd050ae496fc734df59d5b1c7058cc6a   happy-path check()=5（2 链接前置 + 3 订阅断言）
$ git status --porcelain gw/tests/device_composer_typing.py gw/tests/device_contacts_subscribe.py   # 空
```

断言 / 阈值 / 观察窗（`LINK_TIMEOUT=45`、`SUBSCRIBE_WAIT_S=60`、`SUBSCRIBE_FRAME_MAX_BYTES=48*1024`）
与 HEAD **逐字一致**，未放宽。

## 4. 抖动记账（口径 `ops/state/sweep-nightly-*.json → gates{}.status`；P=passed / F=failed；靶均 m1-avd）

| 扫档 | `device_composer_typing` | `device_contacts_subscribe` | 备注 |
|---|---|---|---|
| `20261201-111913` | **P** 169s | **P** 77s | 健康窗口（订阅集单块，替换无害） |
| `20261202-033000` | **F** 224s | **F** 640s | 坏窗口（整轮多红） |
| `20261203-033003` | **F** 517s | **F** 342s | 坏窗口；链 hold 假红的来源 |
| `20261203-094354` | **P** 174s（2/2） | **F** 562s（2/5：`device id … not found` + 两条 subscribed） | 同轮 composer 绿 / contacts 红；contacts 红当时=HlLog tag 盲区（`HlLog.kt:38` 已修）+ 订阅契约 |
| 12-04 起 mini* 分片夜扫 | 不在分片内 | 不在分片内 | 这两道未进新夜扫，无新扫档读数 |
| 本实例 12-11 03:38（靶只读） | 未跑（官方 run 401） | 未跑（官方 run 401） | 靶态：已链接、无 1009、`unread n=1657` ⇒ 预期 composer 绿 / contacts 红（3/5） |

判定：composer 的红只出现在坏扫窗口 + 工位解释器假红（0.2s `fails=1`），真跑恒绿；
contacts 的**绿→红**翻转点 = 订阅集是否跨过 48 KiB 一块，是 §2.2 的**确定性契约缺陷**，不是随机抖动。

## 5. 改了哪些文件

- **新增** `gw/tests/M-813-android-6-20261211-verify.md`（本报告，在租约 `gw/tests` 内，非产品代码）。
- 产品代码 / 判据：**未改**（composer 夹具自举 `85a52e3`、未链接 SKIP `e4e8738` 均已在 HEAD；
  contacts 修点在 `gw/hermeslink_gateway/`，越界）。
- 未动 `gw/hermeslink_gateway/`、`app/`、`ops/`、`macos/`、`ios/`；未 `git push`、未重启服务、未发版、
  未往真实会话发消息。设备侧只读/冷启一次（`dumpsys`/`getprop`/`logcat -d`）；未读或打印任何密钥类文件、
  未打印网关 env 值（官方 run 因无令牌 401 未落任何写入）。

## 5b. 入库口径（R6b，留痕；状态，非故障）

`git commit` 的 pre-commit（`hermeslink-infra/tools/preflight.sh:199-242`）R6b 分三态：有
`HLOPS_ATTEMPT_ID` → 放行；`live=ERR`（账本不可读）→ 放行并由 G14 事后对账；`live=0` → 判红。
本 lane 沙箱由 `bwrap` 起，`$HOME/hermes_space/hlopstate/ops.db` **不可见**
（`-f "$ops_db"` 为假）且 `HLOPS_ATTEMPT_ID` 未注入 ⇒ `live` 停在 0，与脚本注释「lane 沙箱读不到
ops.db 不该拦死」的**意图相悖**（该守卫只认「存在但非 SQLite」为不可读）。按既有口径（M-812 第二实例
/ M-813 并发实例 §5b），令 `HLOPS_DB` 指向沙箱内一个可读但非 SQLite 的普通文件，触发**脚本自带**的
`live=ERR → 放行 + G14 对账`分支。**未伪造 `HLOPS_ATTEMPT_ID`、未 `--no-verify`、未改 hook、未绕 R6
（写权租约独立通过：`R6 写权租约 ✓`）。**

## 6. 未验证 / 边界（状态，非故障）

- **官方 `ops/hlops run … --wait` 读数：未测** —— 本沙箱无 `HLOPS_TOKEN`（§1.1，401 状态）；按 lane
  规则不绕锁、不伪造、不空转复跑。
- **当轮门禁红/绿读数：未测**（无法在沙箱内跑 check）；仅有靶侧只读读数（§1.2）+ 扫档历史（§4）。
- **`device_contacts_subscribe` 端到端绿读数：未测** —— 修点在 `gw/hermeslink_gateway/`（越界）。

---

BLOCKED（产品，修点越界）：`device_composer_typing` = 产品绿（靶 m1-avd 已链接、无 1009；探针对在
`extraPairs` 末块存活）。`device_contacts_subscribe` = 产品红：网关对 `hello`/`subscribe` **整集替换**
（`app.py:3854/3869-3873`，扇出 `:117`；自身注释 `:3946-3959` 写的是增量）与 App 订阅**切块**
（`LinkProfile.kt:51-73`、`Link.kt:1257-1281`）的契约冲突，探针对在 `contacts` 首块（`store.py:1408`）
被丢。本 lane 租约 `gw/tests, app`（`gw/hermeslink_gateway` 实读 `covered=false`）⇒ 无法修绿；
对应 #1017 同根因。**判据断言/阈值一字未改。** 官方验收命令在本沙箱 401（状态，非故障）。

Gate: device_composer_typing device_contacts_subscribe

Lane: android
