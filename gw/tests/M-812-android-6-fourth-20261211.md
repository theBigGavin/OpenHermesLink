# M-812 · 链 hold 的三道 · android-6 工位（第四实例，与 `6b5fe88` 并发）· 2026-12-11

角色：HermesLink **android lane**（story M-812，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-6`，分支 `lane/android`，租约 `4f4d862bdf4f`
（`paths=["gw/tests","app"]`，到期 `2026-12-11T06:02:27+08:00`），`HL_DEVICE_HOLDER=lane-android-M-812`。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
**判据断言 / 阈值 / 观察窗一字未改**（三道本体 blob `02f01516` / `c2614443` / `c9283c39`；`check(` 调用点 `9/5/6`）。

> 同工位已有并发实例报告 **`6b5fe88` = `M-812-android-6-third-20261211.md`**（会话期间 HEAD 由 `753d2b9`
> 移到 `6b5fe88`），其结论与本实例**一致**（methodology 见该报告 §3 逐行 blame）。本实例**不重复**那份分析，
> 只补本实例的**当堂权威 run** 与一条**新增环境读数**（默认 `dev.sh` 靶 mini1-avd 是陈旧包）。

## 0. 结论先行

| gate | 当堂读数（run `20261211-040431-c463`，`GET /runs/<id>`） | 定性 | 本 lane 可改？ |
|---|---|---|---|
| `device_chat_dates` | **ok** 42.5s `after_divider=['Today', 'today line A', 'today line B']` | **绿** | — |
| `device_choice_card` | **ok** 35.5s `widths=[860, 860, 860]` | **绿** | — |
| `device_client_at_order` | **FAIL** 74.1s `last visible=None` | **产品红**（网关 `hello`/`subscribe` 整集替换 × App 切块） | 修点 `gw/hermeslink_gateway/app.py`，租约实读 `covered=false` ⇒ **BLOCKED** |

## 1. 本实例复现（只认实测）

```bash
$ cd /home/user/hermes_space/wt/android-6 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-6 --wait
run 20261211-040431-c463 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-812
verdict=red exit=1
  device_chat_dates     ok     after_divider=['Today', 'today line A', 'today line B']  42.5s
  device_choice_card    ok     widths=[860, 860, 860]  35.5s
  device_client_at_order FAIL  last visible=None  74.1s
```

`GET 127.0.0.1:7799/runs/20261211-040431-c463`：`actor=android`、`root=/home/user/hermes_space/wt/android-6`、
`dev_env={"HL_DEVICE_HOLDER": "lane-android-M-812"}`。与并发实例 `20261211-035935-cf03`、上两实例同形。

## 2. 独立验证靶与靶包（本实例新增读数）

门禁靶 = **m1-avd**（`gw/tests/devhost.py:33-67` 读 `~/hermes_space/hermeslink-infra/ops/device_host.conf`
第一条非注释行 `gavin@m1` + `REMOTE_SERIAL=emulator-5554`；`ops/dev.sh probe m1-avd` → `ONLINE … get-state=device`）。

| 读数（`HL_TARGET=m1-avd ops/dev.sh …`，只读） | 值 |
|---|---|
| 已装包 | `versionName=0.7.102 versionCode=419 lastUpdateTime=2026-12-10 11:55:20` |
| `sha256sum base.apk` | `dbb6b7d3fc435c38a2105f35d0acabf21c349099e4411edb3aa440af6cce946a` |
| 拉包 + 宿主 m1 `unzip -p … classes7.dex \| grep -a -c chunkSubscriptions` | **`classes7.dex: 1`** ⇒ 靶包含 12-10 切块修复 |
| `logcat -d -s HermesLink:V \| grep -c "linked (hello.ack)"` | **2** |
| `… \| grep -c 1009` | **0** |

⇒ 本单靶 **含切块修复、无 1009、握手成立** ⇒ 本单红**不是陈旧包、不是掉线**（同并发实例 §1.3）。

**新增（同类环境，非本单靶）**：`ops/dev.sh` 默认靶（按 `target_registry.tsv` priority）现为 **mini1-avd**
（`dev.sh where --json` → `host=mini1`），其安装包为**陈旧包**：`sha256sum` = `63ce515f…`，
`logcat … | grep -c 1009` = **1628**（持续 `closed 1009` 循环）。这是 M-813 报告记的同一环境类
（靶包早于 `7163ea6` ⇒ 无界 `hello` ⇒ 1009），与 M-812 门禁靶（m1-avd）无关，清靶属 ops。

## 3. 定性（与 `6b5fe88` 一致）

- `device_chat_dates` / `device_choice_card`：当堂**绿**；链 hold 的那条「未挂单红」= `wt/android-5` 工位
  0.2s `fails=1` 的**环境/夹具假红**（run `20261211-013906-1b64`，即 #1027/#1028 来源）。
- `device_client_at_order`：**产品红** —— 网关 `hello`/`subscribe` **整集替换**
  （`gw/hermeslink_gateway/app.py:3869-3877`；扇出 `:117-131`；自身注释 `:3946-3959` 写的是增量）
  与 App 订阅**切块**（`app/.../LinkProfile.kt:53-73`、`Link.kt:1257-1281`）的契约冲突，
  被 staging 残留会话（订阅集跨块）放大。**App 侧无正确解**（单帧整集必 `1009`；切块 + 替换必只留末块）
  ⇒ 正确解在网关（`subscribe` 改并入 `client.subscriptions |= incoming`，或放大 `/app` `max_msg_size`）。
- 租约实测 `gw/hermeslink_gateway` `covered=false`；`pool_autofeed.sh:116` 对 android lane 显式 deny。
- 同类（同根因）：`device_contacts_subscribe`（M-813）、及依赖非末块 `(node,profile)` live 帧的门禁
  ⇒ 同卡网关，交网关 story 一次修。对应未闭环单 **#1017 [P1]**。

## 4. 改了哪些文件（file:line）

- **新增** `gw/tests/M-812-android-6-fourth-20261211.md`（本报告，在租约 `gw/tests` 内）。
- **未改任何代码 / 判据 / 断言 / 阈值 / 观察窗 / 样例**：三道本体 blob 与 HEAD 逐字节相同
  （`02f01516` / `c2614443` / `c9283c39`；`check(` 调用点 9/5/6）。
- 未动 `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`；未 `git push`、未重启服务、未发版、未往真实会话发消息。
- 设备侧只读（`dev.sh probe/where/version/shell` → `dumpsys package`/`pm path`/`sha256sum`/`logcat -d`）
  + `dev.sh raw pull` 后宿主 m1 `unzip -p | grep -a`；未读/打印任何密钥类文件、未打印网关 env 值。

## 5. 未验证 / 边界（状态，非故障）

- `device_client_at_order` **端到端绿读数：未测** —— 修点在 `gw/hermeslink_gateway/`，租约实读 `covered=false` ⇒ 越界。
- 触发订阅集跨块的确切会话数：本实例未当堂称量（沿用前序 `contacts=1752 bytes=840845`／并发实例 distinct ≥1130）。
- 未跑全量设备扫（红线：仅发版前跑一次）。

---

BLOCKED（产品，修点越界）：`device_chat_dates` / `device_choice_card` 当堂 **绿**（run `20261211-040431-c463`
42.5s/35.5s；链 hold 红 = `20261211-013906-1b64` 环境假红）。`device_client_at_order` 红 =
**网关 `hello`/`subscribe` 整集替换**（`gw/hermeslink_gateway/app.py:3869-3877`／扇出 `:117-131`）× **App 订阅切块**
（`app/.../LinkProfile.kt:53-73`、`Link.kt:1257-1281`）的契约冲突；靶 m1-avd 包 `sha dbb6b7d3` 的 `classes7.dex`
**含 `chunkSubscriptions`**（且 1009=0）⇒ 非陈旧包/非掉线。本 lane 租约 `gw/tests, app`
（`gw/hermeslink_gateway/` 实读 `covered=false`）⇒ 无法修绿；对应 **#1017**。建议开**网关 story**
（`subscribe` 并入 `|=`，或放大 `/app` `max_msg_size`），并请 ops 清 staging 残留 / 更新 mini1 等陈旧靶包
（mini1-avd `sha 63ce515f`、1009=1628）。**判据断言/阈值一字未改。**

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
