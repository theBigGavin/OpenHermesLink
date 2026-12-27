# M-793 · 同名并发复核（第二实例）· 2026-12-03

角色：android lane（story M-793，gate `device_notification`）。本文件只交两件事：
① 同一 story 被并发派进同一工位的当场读数；② 对并行实例已提交的 `c62f591` 做**独立复核 +
宿主正式复跑**。本实例**未改任何断言/阈值**（避免与并行实例叠加，见 §1）。

## 0. 结论先行

- `device_notification` **绿**：
  `HLOPS_LANE=android ops/hlops run --kind check --gates device_notification --root <本工位> --wait`
  → run **`20261203-001008-2a39`**，`verdict=green exit=0`，`fails=0`，**82.9s**，
  `target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64`。
- 本工位本时段有**两条** M-793 会话（同 story / 同工位 / 同账本）。并行实例先落库
  `c62f591 test(gates): device_notification 前置只认真握手+订阅，环境抖动不再读成产品红（M-793）`
  （2026-12-03 00:02:54）；本实例起跑（23:49）后工位文件在会话进行中被改写（M-510 同族，
  与 M-789/M-790 记的「并发写者注入」同一现象）。本实例**未重复提交**该修法。

## 1. 前后读数（同一 narrow 判据）

| | run | 代码 | verdict | 读数 |
|---|---|---|---|---|
| 修前 | `20261202-235124-16a7` | M-790（`28542ae`） | red exit=1 | 第三条断言 FAIL，`screen=[3G, Phone two bars., …, Battery charging…]`（通知栏还在，没进聊天） |
| 修后 | `20261203-001008-2a39` | `c62f591` | **green exit=0** | `fails=0`，82.9s |

## 2. 根因层（只读靶读数，已复核）

修前红是**环境**，不是产品缺陷；`c62f591` 的修法（只动夹具）正确：

- run `20261202-235124-16a7` 全窗口（23:51:24–23:53:09）App logcat **无 `linked (hello.ack)`**，
  反复 `no hello.ack within 25000ms; dropping socket` / `endpoint probe: … unreachable`，
  直到 **23:54:58**（gate 结束后）才 `linked (hello.ack)` ⇒ gate 期间 App 根本没连上网关，
  探针消息不会扇出 → 后两条断言的前提不成立。
- 同一时刻从设备宿主 m1 实测（只读）：Cloudflare 隧道 `https://staging.example.com/healthz`
  连测 3 次 **000 / 000 / 200**（不稳）；直连腿 `https://staging.example.com:50191/healthz`
  **200 / 200 / 200**（0.14–5.1s）⇒ App 被配对到抖的 CF 腿（`direct=false`）是环境根因。
- 旧夹具把拨号期就打印的 `endpoint …` 行当成「已连接」，于是「已配对但没连上」照跑通知断言，
  把**环境**读成产品红（M-471 禁止）——这正是 `c62f591` 改掉的：前置只认 `linked (hello.ack)`
  （与 `prepare_device.sh` 的 `ui_linked()` / `device_notification_quiet` 的 `wait_hook_and_link()`
  同一信号），并补 `ensure_subscribed`（订阅表为准）。

## 3. 抖动记账（同代码，target=m1-avd）

12-01 13:06 绿 / 19:02 绿 / 12-02 09:32 绿 / 15:01 红 / 20:23 红（sweep `20261202-202343`，
链 hold 的那条）/ 21:12 绿 / 22:17 红（播种握手吊死，M-790）/ 23:51 红（`20261202-235124-16a7`）/
**12-03 00:10 绿（本实例，`20261203-001008-2a39`）**。

## 4. 未验证 / 未做

- 本实例未在**隧道抖动窗口**复跑 `c62f591`（无法按需制造 CF 掉线）——`c62f591` 的价值是
  「抖动时把红改判为 SKIP(77)」，该分支本实例未直接触发，只有代码复核。
- 未改 `ops/`（本 lane 禁改）：`prepare_device.sh` 对远端宿主固定走 CF 隧道（W-297），
  与 `tools/pair_device.py` docstring（`--server` 应为直连腿）相左，是 m1 反复被拖红的环境根因；
  治本需 ops lane 让远端设备也能用设备侧可达的直连腿。
