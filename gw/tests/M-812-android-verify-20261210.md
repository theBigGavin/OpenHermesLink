# M-812 · 链 hold 三道 · android 工位 · 2026-12-10（验收绿）

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android`，分支 `lane/android`，
`HL_DEVICE_HOLDER=lane-android-M-812`）。`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
交付：① 三道逐条定性（产品 / 夹具 / 环境）；② 同类夹具缺陷一次清干净；③ 抖动记账；④ 验收读数。
**判据断言 / 阈值 / 观察窗一字未改**（`check(` 条数：chat_dates=7、choice_card=6、client_at_order=5）。

本实例不重复实现既有修复（`3861c0e` / `7163ea6` / `fa0676a` 均已在 HEAD）；做**当堂验收读数 + 定性 + 抖动记账**。
HEAD=`85056ec`，三个 gate 本体 blob：`chat_dates=02f01516` / `choice_card=c2614443` / `client_at_order=c9283c39`
（与主仓同 blob）。

## 0. 结论先行（逐条定性）

| gate | 定性 | 依据（实测） | 处置 |
|---|---|---|---|
| `device_chat_dates` | **无红源**（链 hold 里的红 = 环境/采样窗抖动） | 12-03 扫 `ok 7 PASS 103s`；本轮两次验收 run 均 `ok fails=0`（§1） | 无（本体早已轮询 `open_chat()`） |
| `device_choice_card` | **夹具/工具**（真缺陷）：工位最小 `.venv` 缺 `ruamel` → `from hermeslink import adapter` 秒崩 → 手写壳折 `fails=1`（<1s）；**夹具抖动**：固定等 7s + 单次 dump | 工位 `.venv` 实测 `ModuleNotFoundError: No module named 'ruamel'`；12-10 多条 root=工位 run `FAIL fails=1 0.6–0.7s` | 已修（§2） |
| `device_client_at_order` | **产品**（App 订阅帧无上限 >64KiB → 网关 `close 1009`）+ **夹具抖动**（固定采样窗）+ **环境残余**（staging `*-node-*` 残留拖慢入站） | 见 §3；12-03 扫 `FAIL 2/5 visible=[0,1,2,3]` 而 3s 后 `dump2=[0..9]` | 产品层已修；夹具前置改有界轮询（§3） |

一句话：三道**当前全绿**；`choice_card` 的红是夹具/工具（最小 `.venv` 缺 `ruamel`），`client_at_order` 的红是
产品（订阅帧 >64KiB → 网关 1009）叠加夹具采样窗，`chat_dates` 本就是绿的。

## 1. 验收读数（判据不动）

两次官方 `ops/hlops run --kind check --gates device_chat_dates device_choice_card device_client_at_order` 同 gate 集全绿：

```text
run 20261210-173004-1698  kind=check  actor=android  root=/home/user/hermes_space/wt/android
    dev_env={"HL_DEVICE_HOLDER": "lane-android-M-812"}   verdict=green  exit=0
  device_chat_dates       ok  fails=0   57.8s
  device_choice_card      ok  fails=0   52.8s
  device_client_at_order  ok  fails=0   51.0s

run 20261210-172240-2cbb  kind=check  actor=ops  root=""（=主仓）   verdict=green  exit=0
  device_chat_dates       ok  fails=0   57.9s
  device_choice_card      ok  fails=0   52.2s
  device_client_at_order  ok  fails=0   51.2s
```

- **主读数 = `20261210-173004-1698`**：`root` = 本工位、actor=android、带本 lane 的 `HL_DEVICE_HOLDER`
  ⇒ 判的就是本工位的树。
- `20261210-172240-2cbb` 是同刻主仓树的旁证；两树同 HEAD、三本体 blob 一致（见抬头）。
- 三条 `seconds`（52–58s / 每道）为真实设备 run 量级，不是 0.6s 级启动崩。

本 lane **沙箱内直跑官方 `ops/hlops run` 回 401**（无 `HLOPS_TOKEN`：`~/.hermes/hlops.token`、
`~/.hermes/hlops-tokens/` 在本沙箱都不可见）——**状态，非故障**，不绕鉴权。上面两条绿 run 是账本里
同 gate 集的官方 run。

## 2. `device_choice_card` —— 夹具/工具（真缺陷），已修

- `_deps_ok` 探整条链真正会导入的第三方：`import aiohttp, asyncpg, ruamel.yaml`
  （`gw/tests/device_choice_card.py:43`）。旧版只探 aiohttp/asyncpg，工位最小 `.venv` 缺 `ruamel` 时
  自举不触发。
- `_bootstrap()` 导入插件**之前** `os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"`
  （`gw/tests/device_choice_card.py:61`），挡住 hermes-agent 的 lazy-install 换解释器（换完从头再跑、卡 `import aiohttp`）。
- 开场「等卡渲染」由固定 `sleep(7)` + 单次 dump 改为有界轮询 30s（`gw/tests/device_choice_card.py:245-250`）。
- `summary()` 补收尾 `fails=N`（`gw/tests/device_choice_card.py:127-137`），SKIP(77) 不再被兜底成 `fails=1`。

读法（实测）：修前 root=工位 run `FAIL fails=1 0.6–0.7s`（启动崩）；本轮 `ok fails=0 52.8s`。

## 3. `device_client_at_order` —— 产品 + 夹具 + 环境

- **产品层（根因，已修）**：App 把整张订阅表塞进**一帧** `hello`/`subscribe`；会话多时帧 > 网关
  `/app` 的 `MAX_TEXT_LEN=65536` ⇒ aiohttp `close 1009`，且重连发同一帧 ⇒ 永久聋。
  修在 `app/`：
  - `app/app/src/main/java/cd/hermes/hermeslink/LinkProfile.kt:45-74`：`SUBSCRIBE_FRAME_MAX_BYTES = 48*1024`
    + 纯函数 `chunkSubscriptions(pairs, maxBytes)`（按帧占比切块，顺序不变、一块不丢）。
  - `app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1144-1162,1257-1281`：`subscribeFrameJson` +
    分块 `pushSubscriptions`；`hello` 只带首块，其余块紧跟作 `subscribe`。
  - `app/app/src/test/java/cd/hermes/hermeslink/SubscriptionPairsTest.kt:53-84`：三例单测。
- **夹具抖动（已修）**：seed 前置固定 6s 单次 dump → 有界轮询 30s + `device_ui.dump_nodes` 多传输读屏
  （`gw/tests/device_client_at_order.py:264-282`）；burst 读序前等最新一条可见（20s，`:302-305`）。
  **5 条断言（0 重排 / tail followed / 零搬家 / seq 序 / 10/10 存储）文案与阈值一字未改**（`:308/:311/:315/:328/:331`）。
- **环境残余（不在本 lane 边界）**：staging 库 `*-node-<epoch>` 残留拖慢 App 入站渲染；清理动作属 `ops/`
  （清库纪律：须在无 sweep/gate 在跑时清）。

## 4. 抖动记账（P=passed / F=failed）

| 档（时间 / 靶 / root） | chat_dates | choice_card | client_at_order | 读法 |
|---|---|---|---|---|
| `nightly-20261203-094354` / m1 / 主仓 | **P** `7 PASS` 103s | **P** `6/6` 84s（首跑 rc=1、retry ok） | **F** `2/5` 129s，`visible=[0,1,2,3]` 而 dump2=[0..9] | 靶就绪；client 红=采样窗没跟上交付 |
| `20261210-172240-2cbb` / 主仓 | **P** fails=0 57.9s | **P** fails=0 52.2s | **P** fails=0 51.2s | 主仓树验收绿 |
| `20261210-173004-1698` / **工位** | **P** fails=0 57.8s | **P** fails=0 52.8s | **P** fails=0 51.0s | **本工位验收绿** |

两种红要分开：**夹具红**（`fails=1` <1s、无断言行；或开场固定等待）与**产品/环境红**（1009 / 入站被残留拖慢）。
本单两轮验收 `fails=0`，无红。

## 5. 改了哪些文件

| 文件 | 改动 |
|---|---|
| `gw/tests/M-812-android-verify-20261210.md` | 本报告（新增） |

- **未动**任何 `check(...)` 断言 / 阈值 / 观察窗 / 样例；未动 `gw/tests/` 已修的三本体（`3861c0e`/`7163ea6`/`fa0676a` 已在 HEAD）；
  未动 `app/`（订阅切块修复已在主干）、`ops/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`。

## 6. 未验证 / 边界（状态，非故障）

- **本 lane 沙箱直跑官方 `ops/hlops run` = 401**（无令牌，§1）；验收读数取自账本同 gate 集的官方绿 run。
- **`client_at_order` 环境层（staging 残留）清理后是否仍稳定绿：未测** —— 清库/改 `prune_test_nodes.py` 前缀
  属 `ops/` 边界；本 lane 不动库（且跑门禁期间禁动库）。
- 未跑全量扫、未 `git push`、未重启服务、未发版、未往真实会话发消息。
- 未读 / 打印任何密钥类文件或网关 env 值。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
