# M-812 · 链 hold 未挂单红 · android-6 工位（第二实例）· 2026-12-11

角色：HermesLink **android lane**（story M-812，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-6`，分支 `lane/android`，租约 `e9cf9fee9642`
（`["gw/tests","app"]`，到期 `2026-12-11T04:56:40+08:00`），`HL_DEVICE_HOLDER=lane-android-M-812`。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
**判据断言 / 阈值 / 观察窗一字未改**；本实例不写 `gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`。

与同工位并发实例的报告 `M-812-android-6-20261211.md`（已由它提交为 `ec4e00c`）**结论一致**；
本实例补两点它当时没有的实测：① 带写令牌跑通了故事的**官方组合验收命令**；② 拉下靶上实际安装的
APK，纠正「靶陈旧包」这一环境归因（实测靶包**已含切块修复**）。

## 0. 结论先行

| gate | 当堂读数（权威 run，`GET 127.0.0.1:7799/runs/<id>`） | 定性 |
|---|---|---|
| `device_chat_dates` | **ok** 48.3s（组合 run `20261211-032354-04a7`，root=本工位） | **绿**；链 hold 那条红是 0.2s 环境/夹具假红 |
| `device_choice_card` | **ok** 46.0s（同上） | **绿**；同上假红同族 |
| `device_client_at_order` | **FAIL** 77.9s `last visible=None`（同上） | **产品红**（网关订阅整集替换），触发条件是环境（staging 残留会话把订阅表撑过一块）；修点在 `gw/hermeslink_gateway/`，**越出租约** ⇒ BLOCKED |

- 链 hold 的「未挂单红」当场=**三道一起 0.2s `fails=1`**：run `20261211-013906-1b64`，
  `root=/home/user/hermes_space/wt/android-5`，逐道 `FAIL fails=1 0.2s`，无靶标注 ——
  「本体没跑起来」的秒败（工位无可用解释器 / 无 gateway env），**不是产品红**。
- 当前 **未闭环问题单只有 #1017 [P1] `device_client_at_order`**（since `2026-12-10T17:42:49`，
  已并入 46+ 条 run，含本实例的 `20261211-031604-86c6`、`20261211-032354-04a7`）；
  `device_chat_dates` / `device_choice_card` 名下**无未闭环单**（链 hold 的假红已被证伪）。

## 1. 实测读数（只认命令输出）

### 1.1 官方组合验收命令（带写令牌，本实例与并发实例不同 —— 它当时 401）

```bash
$ cd /home/user/hermes_space/wt/android-6 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android-6 --wait
run 20261211-032354-04a7 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-812
verdict=red exit=1 log=/home/user/hermes_space/hlopstate/runs/20261211-032354-04a7.log
  device_chat_dates     ok    after_divider=['Today', 'today line A', 'today line B']  48.3s
  device_choice_card    ok    widths=[860, 860, 860]  46.0s
  device_client_at_order FAIL last visible=None  77.9s
```

单道复核（同工位 root）：
- `device_chat_dates` → `20261211-025815-50f9` **ok** 50.3s（`after_divider=['Today','today line A','today line B']`）
- `device_choice_card` → `20261211-031250-2ea0` **ok** 33.5s（`widths=[860,860,860]`）
- `device_client_at_order` → `20261211-031604-86c6` **FAIL** 74.7s `last visible=None`

### 1.2 链 hold 假红（`20261211-013906-1b64`）

```
verdict=red exit=1 actor=android root=/home/user/hermes_space/wt/android-5
  device_chat_dates      FAIL fails=1  0.2s
  device_choice_card     FAIL fails=1  0.2s
  device_client_at_order FAIL fails=1  0.2s
```
三条同一 0.2s、同一 `fails=1`、无靶标注 ⇒ 本体未进入断言（解释器/env 层），非任一断言红。

## 2. 逐条定性

### 2.1 `device_chat_dates` —— 绿
组合 run 与单道 run 均 **ok**（真跑进断言，非 SKIP）。夹具既有修复（M-471 前置、`devhost.env_value`、
`summary()`、`open_chat()` 轮询）已在 HEAD。链 hold 的红是 §1.2 的 0.2s 作业环境假红。

### 2.2 `device_choice_card` —— 绿
组合 run 与单道 run 均 **ok**（`widths=[860,860,860]`，三按钮并排成立）。旧红（换解释器后缺
`ruamel.yaml`）与开场轮询已在 HEAD。

### 2.3 `device_client_at_order` —— 产品红（网关契约），环境放大
代码事实（HEAD `ec4e00c`，只读）：

| 侧 | 位置 | 行为 |
|---|---|---|
| 网关 | `gw/hermeslink_gateway/app.py:3869-3877` | `hello` 与 `subscribe` **都整集替换** `client.subscriptions = {…}` |
| 网关 | `app.py:131` `wants()` | `return (node, profile) in self.subscriptions` —— 不在集合里的 (node,profile) 帧被丢弃 |
| 网关 | `app.py:3946-3959` | 注释写「`subscribe` 只回放这次**新增**的那几对」，实现却先替换再 `added = client.subscriptions - prev_pairs` ⇒ 语义自相矛盾 |
| 网关 | `app.py:226 / :3805` | `MAX_TEXT_LEN=65536` 且 `/app` `max_msg_size=MAX_TEXT_LEN` |
| App | `LinkProfile.kt:45-73` `chunkSubscriptions`（`SUBSCRIBE_FRAME_MAX_BYTES=48*1024`） | 订阅集超 48 KiB 切多帧 |
| App | `Link.kt:1158-1162`（`pushSubscriptions` 分块）、`Link.kt:1257-1281`（hello 带首块 + 余块作 `subscribe`） | 每块一帧 |
| App | `store.py:1408` `ORDER BY coalesce(l.seq,0) DESC, …` | 最新会话（探针，seed 新 seq）排**最前** ⇒ 落在**首块** |

合成：`hello(chunk0)` → subs=chunk0（探针可见=seed 可见）；`subscribe(chunk1..k)` 每次**替换** →
最终 subs=**末块**，探针所在的 chunk0 被丢 → burst 的 live 帧按 `(node,profile)` 扇出丢弃 → 屏幕
不可见（`order1=[]` ⇒ `last visible=None`）。

**逻辑证明多块**：若订阅集只占一块，替换后仍是全集，探针必订阅、burst 必可见（绿）；实测恒红
⇒ 订阅集跨多块（staging 残留会话多）。**App 侧无可修之处**（单帧整集必 1009；切块 + 替换必只留末块）
⇒ 正确解在网关（`subscribe` 改并入 `|=`，与 `:3946-3959` 注释对齐；或放大 `/app` `max_msg_size`）。

#### 区分证据（不是靶掉线、不是靶陈旧包）
- **连接成立**：靶 m1-avd（`device_host.conf` 首行 `gavin@m1` + `DEV_SERIAL=emulator-5554`）。
  只读 `logcat -d -s HermesLink:V`：`socket device authenticated: …`、`linked (hello.ack)`，
  且 **`1009` 出现 0 次** ⇒ 链接稳定，非 1009 死循环、非掉线。
- **靶包已含切块修复**（纠正并发实例的「靶陈旧包」归因）：`pm path cd.hermes.hermeslink` 后 pull 下
  实际安装的 APK，`lastUpdateTime=2026-12-10 11:55:20`，`sha256=dbb6b7d3fc435c38a2105f35d0acabf21c349099e4411edb3aa440af6cce946a`；
  `classes7.dex` 内**含 `chunkSubscriptions`**（`grep -c` 命中）⇒ 靶上是**切块后的** App，
  红不是陈旧包造成的。

#### 修点归属（租约实测）
```bash
$ HLOPS_LANE=android ops/hlops check --paths gw/hermeslink_gateway
{"covered": false}
$ HLOPS_LANE=android ops/hlops check --paths gw/tests   # 与 app
{"covered": true, "lease":"e9cf9fee9642", "paths":["gw/tests","app"]}
```
本 lane 可写只有 `gw/tests`、`app`；网关不覆盖，`pool_autofeed.sh:116` 对 android lane 显式 deny
`gw/hermeslink_gateway/` ⇒ **BLOCKED**（交回：需开网关 story，租约含 `gw/hermeslink_gateway/`，
并把 `hello`/`subscribe` 的整集替换改为并入；同时请 ops 清 staging 残留会话、更新靶包）。

## 3. 抖动记账（P=passed / F=failed）

| 档 | chat_dates | choice_card | client_at_order | 备注 |
|---|---|---|---|---|
| 12-01 `4d1fe25190`（扫） | P | P | P | 健康窗口（<48K 单块，替换无害） |
| 12-02 `979ee3799e`（扫） | F | P | P | 坏窗口，同轮 11 红 |
| 12-03 `f9e6c12b76`（扫） | F | F | F | 扫窗口退化撞 420s 超时 |
| 12-10 17:30 `wt/android` | P | P | P | `20261210-173004-1698` |
| 12-11 00:25–`20261211-031604` 多档 | P 45–58s | P 33–46s | F `last visible=None` | 恒红（非抖动） |
| 12-11 01:39 `wt/android-5` | F 0.2s | F 0.2s | F 0.2s | 假红（工位解释器/env） |
| 12-11 03:16/03:23（本实例） | P 48–50s | P 33–46s | F 74–78s | 恒红 |

读数：`chat_dates`/`choice_card` 的红只出现在坏扫窗口 + 工位解释器假红；`client_at_order`
**同一代码两态**（订阅集是否跨多块翻转 12-10 17:30 绿 / 之后恒红），**不是随机抖动，是 §2.3 的确定性契约缺陷**。

## 4. 改了哪些文件

- **新增** `gw/tests/M-812-android-6-second-20261211.md`（本报告，在租约 `gw/tests` 内）。
- **未改任何代码 / 判据 / 断言 / 阈值 / 观察窗 / 样例**：三道本体 blob 与 HEAD 一致 ——
  `device_chat_dates=02f01516`、`device_choice_card=c2614443`、`device_client_at_order=c9283c39`；
  `check(` 计数 `9 / 5 / 6` 未变。
- 未动 `gw/hermeslink_gateway/`、`app/`、`ops/`、`macos/`、`ios/`；未 `git push`、未重启服务、
  未发版、未往真实会话发消息。设备侧只读（`dev.sh version` / `dumpsys package` / `pm path` / pull APK /
  `logcat -d`）；未读或打印任何密钥类文件、未打印网关 env 值。

## 5. 未验证 / 边界（状态，非故障）

- `device_client_at_order` **端到端绿读数：未测** —— 修点在 `gw/hermeslink_gateway/`，
  `/lease/check` 实读 `covered=false` ⇒ 越界。
- 触发的确切会话数（是否 1742/1752）**未当堂称量**：`/api/v1/diagnostics` 需鉴权，未绕。
  以「组合 run 恒红 + 无 1009 + 靶包已切块」三条反推订阅集跨多块。
- 未跑全量设备扫（红线：仅发版前跑一次）。

---

BLOCKED（产品，修点越界）：`device_chat_dates` / `device_choice_card` 当堂 **绿**（链 hold 的红=环境/夹具
假红，`20261211-013906-1b64` 三道 0.2s `fails=1`）。`device_client_at_order` 红 = 网关对 `hello`/`subscribe`
**整集替换**（`app.py:3869-3877`，扇出 `:131`；自身注释 `:3946-3959` 写的是增量）与 App 订阅**切块**
（`LinkProfile.kt:45-73`、`Link.kt:1257-1281`）的契约冲突，被 staging 残留会话（订阅集>1 块）放大。
靶包实测**已含切块修复**（`classes7.dex` 有 `chunkSubscriptions`），故非陈旧包。本 lane 租约 `gw/tests, app`
（`gw/hermeslink_gateway` 实读 `covered=false`）⇒ 无法修绿；对应 #1017。**判据断言/阈值一字未改。**

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
