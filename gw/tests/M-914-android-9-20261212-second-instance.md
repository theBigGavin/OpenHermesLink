# M-914 · android-9 · 第二实例（独立复核 + 官方读数）· 2026-12-12

角色：android lane（story `M-914`，工位 `/home/user/hermes_space/wt/android-9`，分支 `lane/android`，
租约 `android M-914 gw/tests,app,gw/hermeslink_gateway`，到期 `2026-12-12T13:40:28+08:00`）。
本文件与 `gw/tests/M-914-android-9-20261212.md`（`182ddb3`）**同工位并发**：本实例独立复核了同五道、
并取到**带写令牌**的官方读数（前文那份的沙箱无令牌，只能引用并发 run）。

## 0. 复核结论（与 `182ddb3` 一致）

五道夜间扫红（`nightly-20261212-030204-mini2-avd`）逐条定性：**产品缺陷 0 条 / 夹具 3 条 / 环境·抖动 2 条**。
判据断言 / 阈值 / 观察窗一字未放宽。逐条见前文 §0 表，结论不变。

## 1. 本实例做的改动（出现在共享工位、由 `182ddb3` 落盘）

本实例在 `2026-12-12 11:47-11:48` 把**同族观测修**落进共享工位（`182ddb3` 已含）：
`device_contacts_subscribe.py:294/319/430/515/518/534/537`、`device_card_regression.py:171/198/428/435`
（把「按 logcat 读 `device authenticated:`」改成读网关 `/api/v1/diagnostics → clients[].device` 的冷启差集；
release 包不产那行 logcat —— `build.gradle.kts:103` `HL_LOG=false`、`GatewaySocket.kt:112` 经 `HlLog.i`）。
`pairing_intent_coverage_test.py:104-110` 的壳继承修由并发实例落盘，本实例**独立复核**通过（§2）。

## 2. 官方读数（本实例实得，带写令牌）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    python3 ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates pairing_intent_coverage_test --root /home/user/hermes_space/wt/android-9 --wait
run 20261212-114839-3093   verdict=green exit=0
  pairing_intent_coverage_test               ok         rc=0  15.5s

$ .venv/bin/python gw/tests/pairing_intent_coverage_test.py          # 本地，含壳继承修
… 13× PASS …   fails=0   elapsed=15.52 s

# 4 道设备类：设备单消费者锁挡下（状态，非故障）
$ HLOPS_LANE=android python3 …/hlops run --kind check \
    --gates device_approval_shade device_contacts_subscribe --root /home/user/hermes_space/wt/android-9 --wait
{"error":"device_run_serialized","kind":"check","reason":"已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates）…"}
```

## 3. 工位同步 + 未验证

- 工位原 HEAD `b3d3856` 是 `main`(`ad87885`) 的**祖先**：`git merge --ff-only main` clean ff
  （`git rev-list --count main..HEAD`=0；`git rev-list --count HEAD..main`=13）。ff 后工位带入
  `d0cf686`（approval_shade 观测修）与 M-808 的网关并集 / `MAX_WS_MSG`（contacts 订阅断言的产品侧前置）。
- **未验证**：4 道设备门禁的官方绿读数 —— 设备被在跑的 sweep 独占（`device_run_serialized`）；
  本工位沙箱不挂 `~/.hermes/hermeslink-gw-staging.env`（密钥类禁读）⇒ 也起不了夹具直跑。
  证据止于源码 file:line + 夜间扫现场 + 同族已绿先例（approval_shade 的 `d0cf686`）。
- 未 `git push` / 未重启服务 / 未发版 / 未读或打印密钥值。

Gate: device_approval_shade device_card_regression device_chat_dates device_contacts_subscribe pairing_intent_coverage_test

Lane: android
