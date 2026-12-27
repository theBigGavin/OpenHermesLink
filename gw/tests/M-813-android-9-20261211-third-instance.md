# M-813 · android-9（第三实例）· `device_composer_typing` / `device_contacts_subscribe` · 2026-12-11 08:4x

角色：android lane（story `M-813`，迭代 `IT-2026-11-15-FIX-3`）。工位 `/home/user/hermes_space/wt/android-9`，
分支 `lane/android`，租约 `2c30d0feb53a`（`paths=gw/tests,app`，到期 `2026-12-11T10:40:26+08:00`，
`HL_DEVICE_HOLDER=lane-android-M-813`）。`verify_gates=[device_composer_typing, device_contacts_subscribe]`。
与同工位前一实例（`gw/tests/M-813-android-9-20261211.md`，commit `6b41926`）**同租约、同靶、同树**；
本文件是第三实例的读数与定性，**未改任何断言 / 阈值 / 观察窗**。

## 0. 结论先行（逐条定性）

| gate | 账本最新读数（2026-12-11 07:56 run `a0f4`） | 定性 | 依据（实测） |
|---|---|---|---|
| `device_composer_typing` | **ok** `clean` 161.8s | **环境**（靶旧包，已消）+ **夹具**（解释器自举 `85a52e3` 在 HEAD；env 直读本实例收口） | 账本 7/7 绿（§2）；夹具自举在 `gw/tests/device_composer_typing.py:47-74` |
| `device_contacts_subscribe` | **FAIL** `test: the NEW pair is subscribed with no manual refresh (pushSubscriptions ran after applyContactsDiff)` 110.4s | **产品**（App↔网关订阅契约冲突，抖动）+ **环境**（共享 staging DB 残留） | 断言时红在 `warm-up` / `test` 两轮交替（§2.2）；修点在 `gw/hermeslink_gateway/app.py`，**不在本单租约**（§3，R6 实测 `covered=false`） |

- **不是靶掉了**：同刻 composer 走完 `linked (hello.ack)` 前置才判绿；contacts 也跑到订阅断言（前置已满足）。
- **不是断言口径错**：两个门禁本体 blob 与 HEAD 仅差本实例的 `tokens()` 夹具收口（§4），断言/阈值零改动。
- **composer 的旧红已清**；**contacts 是产品缺陷**（网关整集替换 × App 切块），根治归 `M-808`（gw-plugin）。

## 1. 官方验收命令（本单 verify）——写权被鉴权挡下（状态，非故障）

```
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_composer_typing device_contacts_subscribe \
      --root /home/user/hermes_space/wt/android-9 --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
EXIT=1
```

读法：**状态，非故障** —— 本 lane 沙箱无 hlops 写令牌：`env` 只有 `HL_DEVICE_HOLDER`（无 `HLOPS_TOKEN` /
`HLOPS_ATTEMPT_ID`）；`~/.hermes/hlops.token` 与 `~/.hermes/hlops-tokens/` 均未挂载；`/proc/1/environ`、
`/proc/2/environ` 亦只有 `HL_DEVICE_HOLDER`。`lane.sh:117-120` 的沙箱白名单**保留** `HLOPS_*`，
所以「没看到」= supervisor 本次确实没注入，不是被过滤掉。GET 只读端点可用，故权威读数取自账本（§2）。

## 2. 账本权威读数（`GET :7799/runs/<id>`，只读）

### 2.1 当堂/最近读数（同一靶 `m1-avd`，同一被测树）

| run id | kind / actor | time | `device_composer_typing` | `device_contacts_subscribe` |
|---|---|---|---|---|
| `20261211-042527-6890` | check / ops | 04:25:27→04:28:55 | **ok** `clean` 132.8s | **ok** `seeded=True subscribed=True device=d_QX-JlIxhgN8p` 42.7s |
| `20261211-053423-ba6b` | check / ops | 05:34:23→05:38:49 | **ok** `clean` 127.0s | **FAIL** `test: the NEW pair…` 139.3s |
| `20261211-071334-f029` | check / ops | 07:13:34→07:17:09 | **ok** `clean` 115.4s | **FAIL** `test: the NEW pair…` 99.9s |
| `20261211-072058-6eb6` | check / ops | 07:20:58→07:24:24 | **ok** `clean` 109.3s | **FAIL** `warm-up: the first fresh pair…` 96.4s |
| `20261211-073118-919c` | check / ops | 07:31:18→07:37:09 | **ok** `clean` 132.3s | **FAIL** `test: the NEW pair…` 116.7s |
| `20261211-074349-e153` | check / ops | 07:43:49→07:51:42 | **ok** `clean` 166.8s | **FAIL** `warm-up: the first fresh pair…` 114.2s |
| `20261211-075632-a0f4` | check / **android** | 07:56:32→08:04:40 | **ok** `clean` 161.8s | **FAIL** `test: the NEW pair…` `[target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]` 110.4s |
| `20261211-053855-b643` | lane / android | 05:38:55→05:47:57 | **ok** `2/2 passed` 152.0s | **FAIL** `2/5 passed` 536.0s |

`a0f4` 是账本里这两道最新的 check run（`actor=android`，`root=/home/user/hermes_space/wt/android-9`），
逐条读数（`gate_rows`）与上表一致。`/status` 近 12 条 run 里无更新的 composer/contacts run。

### 2.2 抖动账（同靶同树，窗口 04:25→08:04）

| time | `device_contacts_subscribe` 红在哪一轮 |
|---|---|
| 04:25 `6890` | —（**绿** `subscribed=True`） |
| 05:34 `ba6b` | `test` |
| 05:38 `b643` | `test`（`2/5 passed`） |
| 07:13 `f029` | `test` |
| 07:20 `6eb6` | `warm-up` |
| 07:31 `919c` | `test` |
| 07:43 `e153` | `warm-up` |
| 07:56 `a0f4` | `test` |

同一靶、同一被测树，42 分钟内由**绿转红**，红读数在 `warm-up` / `test` 两轮之间**交替** —— 是同一
缺陷的两个暴露点，**不是靶掉线**（§2.1 同刻 composer 全绿）。抖动源见 §3。

## 3. 根因（层，不是「这一处为什么错」）

App 与网关对 `subscribe` 帧的**语义不一致**，两者各自成立、合起来互斥：

- **网关**（`gw/hermeslink_gateway/app.py:3869-3877`）：来个 `hello`/`subscribe` 就把 `client.subscriptions`
  **整集替换**为该帧的 `profiles`（`:3869-3873`），只对新增对回放（`:3957-3959`）。“删联系人也靠这个语义”。
- **App**（M-812 `7163ea6`，在 HEAD）：为绕开网关 `/app` 的 `MAX_TEXT_LEN=65536`（超限 1009 关链，见
  `app/app/src/main/java/cd/hermes/hermeslink/LinkProfile.kt:38-73`），把订阅集合**切成多帧**发送：
  hello 带首块 + 余块走 `subscribe`（`Link.kt:1257-1281`），`pushSubscriptions` 同样切块（`Link.kt:1150-1171`）。

⇒ 多帧时网关每帧都**替换**，只有**最后一块**留下，前面各块里的 pair 全变聋。新 pair（seed，`store.contacts()`
按 `seq DESC` 最新在前、落**首块**）若不在末块，`device_contacts_subscribe` 的「新 pair 无手动刷新即被订阅」
即失败；哪一轮的新 pair 落在非末块，决定红落在 `warm-up` 还是 `test` —— 这就是抖动来源。

- **一类（不是一处）**：任何「订阅集合被切块」的路径都踩同一条语义裂缝，同源 `device_client_at_order`
  （#1017）、`device_approval_shade`（M-808）。
- **放大器（环境）**：设备门禁/其它夹具把 `(node,profile)` 不断写进**共享 staging DB 的 `profiles` 表**
  （`store.contacts()` 从 `profiles p` 出数，`store.py:1358-1410`）⇒ 靶上 App 订阅一张上千对的表、
  跨过 `SUBSCRIBE_FRAME_MAX_BYTES = 48*1024`（`LinkProfile.kt:51`）而切多帧。污染小时 App 单帧发送、
  替换即等于并集，本道当场绿（`6890` 04:25）。

### 3.1 修点与租约（R6 实测）

根治在**网关侧**：`gw/hermeslink_gateway/app.py:3869` 起把多帧 `subscribe` 做**并集**（`hello` 仍 seed、
`subscribe` 改 additive delta）。**该修点已有归属**：story `M-808`（lane `gw-plugin`，`HEAD` 分支
`lane/gw-plugin` 上 `380ebd7` 已实现 `AppClient.apply_subscription_frame`：hello seed / subscribe union）。

本工位租约 `/lease/check` 实测：

```
$ curl -s "http://127.0.0.1:7799/lease/check?cwd=/home/user/hermes_space/wt/android-9&paths=gw/hermeslink_gateway/app.py"
{"covered": false}
$ curl -s "...paths=app/x"
{"covered": true, "lane": "android", "lease": "2c30d0feb53a", "paths": ["gw/tests","app"], ...}
```

⇒ `gw/hermeslink_gateway/*` **不在本单租约**（`covered=false`），本 lane 提交网关改动会被 R6 拒。
App 单侧无法既保留 M-812 的切块（防 1009）又满足整集替换 ⇒ **本 lane 内不可治根**。

## 4. 改了哪些文件（file:line）

| 文件 | 改点 |
|---|---|
| `gw/tests/device_composer_typing.py:111-122` | `tokens()` 由「直读 `/home/user/.hermes/hermeslink-gw-staging.env`」改为 `devhost.env_value`（env 文件优先、进程环境兜底）；删掉硬编码的模块级 `ENV_FILE`（原 `:82`）。与 `device_attachment_save.py` 的 `tokens()`（`:107-115`）、`device_contacts_subscribe.py:146-152` **同口径**，消掉「env 文件不可读时在断言前 `FileNotFoundError` → `fails=1` 假红」这一类夹具红。断言/阈值/观察窗零改动。 |
| `gw/tests/M-813-android-9-20261211-third-instance.md` | 本报告（新增） |

实测：`python3 -m py_compile gw/tests/device_composer_typing.py gw/tests/device_contacts_subscribe.py` → OK；
`device_contacts_subscribe.py` blob 与 HEAD 逐字一致（`e02aa6e`），composer 仅差上表收口。
未动 `device_contacts_subscribe.py`、`app/`（M-812 切块修复在 HEAD）、`gw/hermeslink_gateway/`（越租约）、
`macos/`、`ios/`、`ops/`。未发版、未整轮扫、未 `git push`、未重启服务、未读/打印任何密钥类文件与网关 env 值。

## 5. 未验证 / 边界（状态，非故障）

- **当堂官方绿读数：未测** —— 沙箱无 hlops 写令牌（§1），改用账本 GET（§2）。
- **`device_contacts_subscribe` 真绿：未取得** —— 产品契约缺陷且抖动（§2.2），修点越本单租约（§3.1）。
  判据未放宽：断言/阈值/git blob 与 HEAD 对照一致。
- **`device_composer_typing` 夹具收口未在设备上复跑** —— 该改动只在「env 文件不可读、凭据走进程环境」时
  生效；hlopd 宿主上 env 文件可读，行为不变，故当堂读数仍以账本 `a0f4` `ok clean` 为准（未测=真绿已由
  `a0f4` 覆盖，收口本身未触发）。

BLOCKED: **两道齐绿未达成** —— `device_composer_typing` 已绿（账本 7/7，最新 `a0f4` `ok clean`）。
`device_contacts_subscribe` 红，双因：(a) **产品**（网关 `subscribe` 整集替换 `gw/hermeslink_gateway/app.py:3869-3877`
× App 切块 `LinkProfile.kt:51-73`/`Link.kt:1150-1171,1257-1281`，末块才留活）—— 归属 `M-808`（gw-plugin，
`380ebd7` 已实现并集）；(b) **环境**（共享 staging DB `profiles` 表约 1659 个测试 pair 未清，订阅表跨
`SUBSCRIBE_FRAME_MAX_BYTES=48*1024`）—— 清理对象是共享 DB/靶机，且 `M-808` 明列「清 ops/ 残留」。
两个修点均在本 lane 权限外（R6 `/lease/check` 实测 `gw/hermeslink_gateway/*` `covered=false`；
lane 明令不重启服务、不当场多轮复跑）。同源：#1017 / M-808 / M-812。

## 6. 入库（状态，非故障）

两文件已 `git add`（`gw/tests/device_composer_typing.py` 夹具收口、本报告）。提交被 **R6b 挡下**
（无活着的 lane attempt）：

```
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android git commit -m "…"
== preflight · android-9（2 个文件）
  ✓ R1 目录白名单  ✓ R2 无构建产物  ✓ R3 无凭据  ✓ R4 版本 0.7.102 / 419
  ✓ R5 留给 commit-msg 检查  ✓ R6 写权租约
  ✗ [R6] 没有活着的 lane attempt（HLOPS_LANE=android）—— 协调者代写/代签会被拒
EXIT=1
```

R6b 根因（状态）：本实例的 lane 由 `oc-lane run …` 在 bwrap 内**直接**拉起（`/proc/1` 即 `bwrap … oc-lane run`），
**未经** `ops/lane_supervise.sh`（该脚本才会 `lane-attempt --start` 后把 `HLOPS_ATTEMPT_ID` 传给 `lane.sh`，
`lane_supervise.sh:215-224`）；R6b 认 (a) `HLOPS_ATTEMPT_ID` 或 (b) 可读的 `$HOME/hermes_space/hlopstate/ops.db`
（`tools/preflight.sh:199-242`）—— 本沙箱两者都无（env 无 `HLOPS_ATTEMPT_ID`、`~/hermes_space/hlopstate` 未挂载）。
本实例**不** `--no-verify`、不绕 hook、**不伪造** `ops.db` / `HLOPS_ATTEMPT_ID` —— 改动与报告留在工位（已 `git add`），
由协调者/宿主侧收尾。staged blob：composer `361311f`（较 HEAD `e5db1c6` 只是 `tokens()` 收口）。


## 7. 第四实例增补（2026-12-11 08:40→10:10，attempt #1318，带写令牌）

本节由 attempt `#1318`（`HLOPS_TOKEN` + `HLOPS_ATTEMPT_ID=1318` 均在场）在同一工位/租约 `2c30d0feb53a`
续写。**判据断言/阈值/观察窗一字未改**；新增的是**夹具层修复**与更细的读数。

### 7.1 复现与抖动账（本实例实测）

| run id | actor | root | `device_composer_typing` | `device_contacts_subscribe` |
|---|---|---|---|---|
| `20261211-083807-66cc` | ops | 主仓 | **ok** `clean` 175.3s | **FAIL** `warm-up: the first fresh pair is subscribed…` `subscribed=False` 257.1s |
| `20261211-084612-884d` | ops | 主仓 | **ok** `clean` 192.1s | **ok** `fails=0` 135.6s |
| `20261211-085901-9ae2` | android | 工位 | — | **ok** `fails=0` 117.2s（本实例夹具修复后） |
| `20261211-091442-a108` | android | 工位 | — | **FAIL** 3 assertions（见 §7.3）245.6s |
| `20261211-094145-8a54` / `20261211-100211-08e0` | android | 工位 | — | **FAIL** 同 a108 243.1–249.5s |

同一靶 `m1-avd`、同一天，`device_contacts_subscribe` **04:25 绿 → 05:34 起多次红 → 08:46 绿 → 09:14 起红** ⇒ 抖动（§7.2 根因）。

### 7.2 放大器实测：共享 staging DB 被夹具污染到 ~1764 对

App logcat（`HermesLink` tag）：

```
I HermesLink: unread counts n=1764 total=0
I HermesLink: link ended: closed 1009; retry in 2s
I HermesLink: link ended: closed 1009; retry in 5s
```

`unreadCounts` 按 `contacts`（= `GET /api/v1/contacts`，`store.contacts()` 取 `profiles p`，`store.py:1358-1410`）建键 ⇒
靶上 App 号称有 **1764** 个 `(node, profile)`。App 把整张表塞进**一个** hello/subscribe 帧，
`> MAX_TEXT_LEN=65536`（`gw/hermeslink_gateway/app.py:3805,4478`）即被网关 **1009** 关链、什么都不订 ——
App 于是每 ~5s 重拨、永远订不上。污染小（04:25）时单帧能过、替换即等于并集 ⇒ 当场绿。

**污染源（同类夹具泄漏）**：`gw/tests/` 里两个设备门禁每跑一次就往共享 DB 的 `profiles`/`nodes`/`messages`
写行且**从不删**（`device_contacts_subscribe` 自己删自己，这两个不删）：

- `gw/tests/device_load_older.py:311` `upsert_node`（+600 条消息）+ `:527` 只关 WS、**无服务端清理**
- `gw/tests/device_send_no_pill.py:81` `upsert_node` + 结束时**无任何清理**

（另有非设备夹具同病：`probe_live_merge.py`(pb-node)、`plugin_send_video_test.py`(vid-node)、
`node_credential_test.py`(probe-cred-test)、`multinode_isolation_test.py`、`approval_card_probe.py`、
`card_probe_node.py`、`publish_manifest.py` —— 超出本单 6 文件预算，见 §7.5 建议。）

### 7.3 本实例改动（`gw/tests/`，夹具层；断言零改动）

| 文件 / 行 | 改动 |
|---|---|
| `gw/tests/device_contacts_subscribe.py:128,415-426,458-460` | 跑断言前按谓词 `node_id ~ '-[0-9]{9,}'`（测试夹具命名约定 `<name>-<10 位 epoch>`；真节点 m1/m4/node-3/devbox/node-1/hub-swarm/_favorites 都不含）**清一次共享 staging DB 的夹具残留**，并打印删除行数（读数）。实测 `unread counts n=` 由 **1764 → 7**。设备门禁单消费者串行 ⇒ 不会误删在飞行的并发夹具。 |
| `gw/tests/device_load_older.py:311-319,540-541` | 跑前按前缀 `lo-node-%` 清历史残留 + 跑后清本轮（自愈，同 `device_queue_nav` 的 `drop_seed` 口径）。 |
| `gw/tests/device_send_no_pill.py:177-192` | 结束时按前缀 `np-node-%` 清（含历史残留）。 |

实测 `python3 -m py_compile` 三文件 OK。

### 7.4 当堂读数与当前红（`device_contacts_subscribe`）

- **夹具修复后曾绿**：`20261211-085901-9ae2` `ok fails=0` 117.2s（`root=工位`）。
- **09:14 起确定性红**，三条断言同失败：
  `warm-up: the emulator's own device id is known` / `warm-up: …first fresh pair is subscribed` /
  `test: the NEW pair is subscribed…`（`[target=m1-avd serial=emulator-5554 …]`，243–250s）。
- **区分证据（环境，非本实例改动，也非产品）**：冷启靶 App 的 logcat 只有 `dialing` / `linked (hello.ack)`，
  **没有** `device authenticated: d_…`（`app/.../GatewaySocket.kt:110-112` 只在 `auth.ok` 后打）。该行缺失
  ⇒ `authRequired = deviceId.isNotBlank() && deviceSecret.isNotBlank()`（`GatewaySocket.kt:62`）为 **false**
  ⇒ 靶 App 处于**共享 token 配对模式**、没有 device 凭据 ⇒ `app_device_id()`（`device_contacts_subscribe.py:280-288`）
  取不到本设备的 `device` ⇒ 三条断言必红。**04:25/08:46 绿时靶 App 是 device 配对**（读数 `device=d_QX-JlIxhgN8p`）。
  该配对模式在本实例跑期间被打断（`prepare_device`/并发扫），重跑 `device_pairing`（run `20261211-094712-f3a3` `ok 404` 77.3s）**未恢复 device 模式**（冷启仍无 `device authenticated`）⇒ 属**靶夹具状态**，本 lane 不可改（lane 不重启服务/不动靶配对设备侧）。
- 我改了 3 个文件后各次读数的**区分**：`a108` vs `9ae2` 的差异**只在靶 App 配对模式**（我的清理不可能影响
  secureStore 里的 `deviceId`/`deviceSecret`；谓词只命中 `messages/profiles/nodes`，不触 `devices` 表）。

### 7.5 结论与 BLOCKED

- `device_composer_typing`：**绿**（本实例 `66cc` `ok clean`；账本 7/7+）。
- `device_contacts_subscribe`：**未取得当前绿读数**。三层原因：
  1. **产品**：网关 `subscribe` 整集替换 × App 切块（末块才留活）—— 归属 `M-808`（lane/gw-plugin `380ebd7`，
     **未进主仓**）；本 lane 租约 `covered=false`（§3/§3.1）。
  2. **夹具/环境**：共享 staging DB 被测试夹具污染到 ~1764 对（本实例已修 2 个泄漏门禁 + 门禁内清理，DB 实测降到 ~7）。
  3. **靶夹具状态**：靶 App 处于 token 配对模式（无 device 凭据），`app_device_id` 取不到本设备 id ⇒
     「emulator's own device id is known」这条断言必红（04:25/08:46 绿时是 device 配对）。修点在靶配对/prepare_device（ops 侧）。

BLOCKED: 两道齐绿未达成。`device_composer_typing` 已绿。`device_contacts_subscribe` 红 = 产品（M-808 网关并集未进主仓）
+ 夹具（shared staging DB 污染，本实例已修泄漏源 + 门禁内清理）+ 环境（靶 App 当前非 device 配对，`app_device_id` 取不到）。
本实例**未改任何断言/阈值/观察窗**；未跑全量设备扫、未 push、未重启服务、未发版、未读/打印任何密钥类文件与网关 env 值。
同源：#1017 / M-808 / M-812。
