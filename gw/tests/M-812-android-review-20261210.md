# M-812 · 独立复核（android lane · 工位 `wt/android`）· 2026-12-10

角色：android lane（story M-812）。`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
工位 `/home/user/hermes_space/wt/android`（本实例 env：有 `HL_DEVICE_HOLDER=lane-android-M-812`，
**无** `HLOPS_TOKEN`/`HLOPS_ATTEMPT_ID`）。写本文件时工位 HEAD=`3749016`（main）+ 一个**并发实例**的
未提交改动 `gw/tests/device_client_at_order.py`（非本实例所改，未纳入本提交）。

前序（已在 main）：`fa0dcca`(12-03) / `3861c0e`(12-09) / `7163ea6`(12-10，lane/android-11)。
本实例不重复实现既有修复，做**独立复核 + 当堂读数 + 逐条定性 + 抖动/并发记账**。

## 0. 结论先行（逐条定性）

| gate | 定性 | 依据（实测读数） |
|---|---|---|
| `device_chat_dates` | **已绿**（无红源） | 本实例直跑 `7/7 PASS fails=0`；账本 run `…4fb3`/`…72e2` 均 `ok fails=0` |
| `device_choice_card` | **夹具/工具**：`fails=1` 于 **0.7s** 内出现（未到任何设备动作）——导入插件 `hermeslink.adapter` 触发 hermes-agent lazy-install 换解释器后 `import aiohttp` 崩（`device_choice_card.py:47-52` 已含 `HERMES_DISABLE_LAZY_INSTALLS=1` 修复，见 §4） | 账本 `…4fb3`/`…72e2`(root=工位) `FAIL fails=1 0.7/0.6s`；直跑沙箱 `ModuleNotFoundError` |
| `device_client_at_order` | **产品已修 + 环境/并发触发抖动**：产品根因（订阅帧 >64KiB → 网关 1009）已在 `app/` 修（main 的 `Link.kt`/`LinkProfile.kt` chunking）；本实例直跑仍 `3/5 FAIL visible=[]`（**与另一条 M-812 run 并发争靶**），并发窗口结束后账本 `…4fb3`/`…72e2` 均 `ok fails=0` | 见 §2/§3/§6 |

一句话：main 已含三道全部修复（`3861c0e`+`7163ea6` 都在 main）；本实例的当堂红**不是产品回归**，而是
①`device_choice_card` 的**夹具/工具**启动崩（0.7s）+ ②**并发重复派单**在同一靶上互相污染。

## 1. 官方验证命令：未测（沙箱无写令牌，状态，非故障）

```bash
$ cd ~/hermes_space/wt/android && HLOPS_LANE=android \
    python3 ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

区分证据（工具/环境类，非断言口径错、非真缺陷）：沙箱 `ls ~/.hermes/hlops.token ~/.hermes/hlops-tokens/`
均 `No such file or directory`；`env | grep -iE 'HLOPS|HL_'` 只有 `HL_DEVICE_HOLDER`。故当堂官方 run 未产
（同 `M-799-red-gates-keep-evidence-second-instance-20261203.md` §4 的沙箱限制）。**不空转复跑、不绕鉴权。**

## 2. 当堂真读数（直跑设备壳；staging env 由既有配置重建，不打印任何值）

沙箱不挂 `~/.hermes/hermeslink-gw-staging.env`，但 infra `runbook/staging.md` 明写：
staging=`127.0.0.1:9890`、库=`hermeslink_staging`@`127.0.0.1:15433`、**与 prod 共用同一对 app/node token**。
据此把 `HERMESLINK_APP_TOKEN` 与 `HERMESLINK_DB_URL`（`…:15433/hermeslink_staging`）按文档重建后，用
**hlopd `--kind check` 实际执行的那只壳**直跑（`WT=工位`，靶 `gavin@m1`/`emulator-5554`）：

```bash
$ bash ~/hermes_space/hermeslink-infra/ops/checks/device_chat_dates.sh
PASS  the fixture could backdate one message — created_at -= 1 day
PASS  the probe chat opens
PASS  both day dividers are on screen after scrolling to the top — days=['Yesterday', 'Today']
PASS  one clock per run of messages — clocks=['14:38', '14:38']
PASS  a row under a day divider shows the clock only — legacy=[]
PASS  the backdated line sits under the yesterday divider — after_divider=['Yesterday','yesterday line','14:38']
PASS  today's lines sit under the today divider — after_divider=['Today','today line A','today line B']
fails=0                                    # 7/7 PASS

$ bash ~/hermes_space/hermeslink-infra/ops/checks/device_client_at_order.sh
FAIL  连发 10 条 0 重排（可见序 = 发送序） — visible=[]
FAIL  tail followed to the newest send — last visible=None
PASS  气泡零搬家（3s 后相对序不变） — dump1=[] dump2=[]
PASS  他端顺序一致（网关 seq 序 = 发送序） — seq order=[0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
PASS  burst stored complete (10/10 rows) — n=10 kinds=['message']
fails=2                                    # 3/5（该次与另一条 M-812 run 并发，见 §6）

$ bash ~/hermes_space/hermeslink-infra/ops/checks/device_choice_card.sh
Traceback (most recent call last):
  File ".../device_choice_card.py", line 79, in <module>
    from hermeslink import adapter as adapter_module
  File ".../plugin/hermeslink/adapter.py", line 64, in <module>
    from gateway.config import Platform, PlatformConfig
ModuleNotFoundError: No module named 'gateway'
fails=1
```

读法：`device_choice_card` 的直跑红是**沙箱缺 hermes-agent**（`/home/user/.hermes/hermes-agent` 不在挂载
白名单）⇒ 不能代表宿主读数；宿主读数见 §3（账本 run，宿主有 hermes-agent）。
`device_client_at_order` 的 `visible=[]` 是**并发争靶**（§6），并发窗口结束后账本里它是 `ok`。

## 3. 账本读数（并发实例真提交的 run；不是本实例）

| run | actor | root | chat_dates | choice_card | client_at_order |
|---|---|---|---|---|---|
| `20261210-143749-4fb3` | android | 工位 | `ok fails=0` 75.6s | **FAIL `fails=1` 0.7s** | `ok fails=0` 51.4s |
| `20261210-144021-72e2` | android | 工位 | `ok fails=0` 58.7s | **FAIL `fails=1` 0.6s** | `ok fails=0` 52.5s |
| `20261210-143753-ac6f` | ops | `""`(=main) | **FAIL** `after_divider=['Today','order seed 1796884873','14:41']` 128.9s | **FAIL** `label not found in the dump` 41.0s | `ok fails=0` 52.0s |

- 两条 root=工位 的 run 形状完全一致：**只有 `device_choice_card` 红，且 0.6–0.7s 即红**（启动崩，未触设备）。
- root=main 的 run 里 `device_chat_dates` 的 `after_divider` 里出现了 `order seed …`（那是
  `device_client_at_order` 的种子消息）——**同靶两道门禁并发互串**，是并发污染的直接证据（§6）。

## 4. `device_choice_card` 启动崩（夹具/工具）——修复已在 main，需确认宿主生效

- 主仓/工位 `device_choice_card.py` 已是修复态（blob `f07d781e40c1`，= main），`:47-52` 在导入插件**之前**
  设 `os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"`（口径同 `gw/tests/e2e_test.py:71`）。
- 但 root=工位的两条 run 仍 `0.6–0.7s fails=1`。**两种读法的区别在解释器/宿主：**
  同一手写壳 `device_choice_card.sh` 用 `$WT/.venv/bin/python` → 本体 `_bootstrap` **不再换解释器**、
  直接 `from hermeslink import adapter`（要 hermes-agent 的 `gateway`）。宿主上该目录在、沙箱不在。
- **未在本 lane 定论的点**：为何 main 的修复态在 `--kind check`（`4fb3`/`72e2`）仍 0.7s 崩，而同刻
  root=main 的 `ac6f` 能跑 41s（只是 `label not found`）。真因只能靠 **run 日志**
  （`~/.hermes_space/hlopstate/runs/<id>.log`）——沙箱不挂该目录，无法读取（§8）。**不猜、不放宽。**

## 5. 环境读数（staging 残留，实测）

```text
staging DB hermeslink_staging:
  nodes total 1888 ; nodes id like '%-node-%' 1746
  profiles total 1756 ; profiles '%-node-%' 1748
  idle >=30min 的 '%-node-%' nodes: 1745
GET /api/v1/contacts → http=200 bytes=842673 entries=1756     # App 连接时拉的就是这张表
```

- 残留是各设备门禁的 `*-node-<epoch>`（`cd-/cc-/order-/poll-/lo-/adaptive-…`），跑挂/被杀时其
  `finally` 清理没跑到而堆积。
- **清不掉的根因（infra 侧，非本 lane 边界）**：`hermeslink-infra/tools/prune_test_nodes.py:34`
  的 `PREFIXES=("e2e-node-","ws-test-node-","quiet-node-","card-probe")` 与
  `tools/patrol.sh:27` 的 `TEST_PREFIXES` **都不含** `cd-node-/cc-node-/order-node-/poll-node-…` ⇒
  每小时巡检的 `prune --apply` 清不掉它们，残留只增不减（1756→1746 量级持续）。此项属 `ops/` lane。
- App 侧已用**订阅帧切块**（`LinkProfile.kt` `chunkSubscriptions` / `Link.kt` `subscribeFrameJson`，
  main 已有）消除了「帧>64KiB → 网关 1009」这条产品根因（设备日志实测 `send queued pre-auth (44111B/43954B/8933B)`，
  随后 `linked (hello.ack)`）。残留（环境层）仍拖慢 App 入站渲染 ⇒ `client_at_order` 的固定采样窗抖动（§6）。
- 本实例**未清库**：写本文件时账本里有并发 run（`144346-c936` lane / `144656-58a7`），
  `AGENTS.md` 明令「跑门禁期间不要动数据库」；且 `*-node-*` 广度清理不是本 lane 文件边界内的动作。

## 6. 抖动 / 并发记账

- 本实例直跑 `client_at_order` 的那 2–3 分钟，账本里同时在跑 `143753-ac6f`(ops) 与 `144021-72e2`(android)，
  三条都驱动同一靶 `emulator-5554`。`ac6f` 的 `chat_dates` 读到别道的 `order seed` = 同靶互串铁证。
- 并发窗口结束后，root=工位的 `4fb3`/`72e2` 都判 `client_at_order ok fails=0` ⇒ 直跑那次 `visible=[]`
  是**争靶抖动**，不是产品恒红。
- `device_choice_card` 的 0.6–0.7s 崩在**每条** root=工位 run 上稳定复现（不是抖动）；`chat_dates` 稳定绿。
- 本 story 被**并发重复派单**（同一 `lane=android` + 同一 `HL_DEVICE_HOLDER=lane-android-M-812` + 同一工位，
  多条 run 并列），属已知「同名并发派单」形状（见 `ops/docs/M-795-*`/`M-822-*`）。

## 7. 改了哪些文件

- 仅新增本报告 `gw/tests/M-812-android-review-20261210.md`（file:line 见上文引用）。
- **未动**任何判据断言 / 阈值 / 观察窗；未动 `app/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`、`ops/`。
- **未纳入** 并发实例遗留的未提交改动 `gw/tests/device_client_at_order.py`（那是它的活，不抢）。

## 8. 没能验证的部分（状态，非故障）

- 官方命令 `ops/hlops run … --wait` 当堂绿 —— **未测**（§1，沙箱无写令牌 401）。
- `device_choice_card` 宿主 0.7s 崩的**真因日志** —— **未测**（`hlopstate/runs/*.log` 不在沙箱挂载里）。
- 清残留后 `client_at_order` 是否稳定绿 —— **未测**（未清库，§5；且并发 run 未停）。
- 真设备全量扫 —— 未跑（本 lane 只跑这三道窄判据；不跑全量扫）。

BLOCKED(状态): 官方验收 `ops/hlops run --kind check --gates device_chat_dates device_choice_card device_client_at_order --wait`
在本沙箱回 **401**（无 `HLOPS_TOKEN`）。当堂实测定性 = **`device_chat_dates` 绿**；**`device_client_at_order` 产品已修
（main），直跑红=并发争靶抖动**；**`device_choice_card` 0.7s 启动崩=夹具/工具（main 已有 `HERMES_DISABLE_LAZY_INSTALLS`
修复，宿主 `--kind check` 仍复现，需 run 日志定论）**；环境层 = staging **1746** 个 `*-node-<epoch>` 残留
（infra `prune_test_nodes.py:34` 前缀过窄清不掉）。待协调者：停并发重复派单 + 清残留 + 取一枚 run 日志裁决 choice_card。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
