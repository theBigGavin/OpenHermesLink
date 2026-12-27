# M-813 · android-6 工位（第四实例）· 两道设备门禁逐条定性 · 2026-12-11

角色：HermesLink **android lane**（story M-813），工位 `/home/user/hermes_space/wt/android-6`，
分支 `lane/android`。靶默认 `m1-avd`（`gavin@m1` / `emulator-5554`，`ops/device_host.conf` 首行
`gavin@m1`）。`verify_gates=[device_composer_typing, device_contacts_subscribe]`。
`ops/dev.sh probe --all` 实测 6/6 ONLINE；staging `127.0.0.1:9890/healthz` = 200。

## 0. 结论（期望 vs 实测）

| gate | 期望 | 本轮实测 | 定性 | 处置 |
|---|---|---|---|---|
| `device_composer_typing` | 绿（2/2） | `ok clean` **120.6s**（run `20261211-033613-ba6c`） | **产品绿**（历史红=夹具解释器，已修 85a52e3） | 无需改 |
| `device_contacts_subscribe` | 绿（3/3） | 绿 `seeded=True subscribed=True` **40.0s**（run `20261211-033957-f1b2`）／红 2 断言 **164.6s**（run `20261211-034748-e309`） | **环境（靶陈旧包）× 产品（网关越界）** | **BLOCKED**（§3） |

判据断言 / 阈值 / 判据壳一字未改（`check(`：composer=2 / contacts=3，与 HEAD 同）。
本实例**未改任何产品代码**：两道红/绿的根因都不落在 `gw/tests/` 或 `app/` 的源码里（见 §3）。

## 1. composer = 产品绿（贴读数）

```
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_composer_typing \
      --root /home/user/hermes_space/wt/android-6 --wait
run 20261211-033613-ba6c  verdict=green exit=0
  device_composer_typing   ok   clean   120.6s   [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

断言实测值（本体 `gw/tests/device_composer_typing.py:268,277`）：
`a 60-char string with spaces lands exactly` = PASS（`type=typed`、`LONG in body`）、
`the composer can be emptied again` = PASS（`clean`）。历史链 hold 红（坏扫 `sweep-nightly-20261203-033003`）
是**夹具/环境**：工位无 `.venv` → 壳回退系统 `python3`（缺 aiohttp）→ 本体 import 期秒败 → 壳兜底 `fails=1`；
`85a52e3` 给本体加 `_bootstrap()`（`device_composer_typing.py:47-74`）+ `summary()`/`device_present()` 后转绿。

## 2. 复现（contacts 先红）

```
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_contacts_subscribe \
      --root /home/user/hermes_space/wt/android-6 --wait
run 20261211-033957-f1b2  verdict=green exit=0   40.0s   seeded=True subscribed=True device=d_QX-JlIxhgN8p
run 20261211-034748-e309  verdict=red   exit=1  164.6s
  FAIL  warm-up: the first fresh pair is subscribed after cold start
  FAIL  test: the NEW pair is subscribed with no manual refresh (pushSubscriptions ran after applyContactsDiff)
```

前置（`ensure_linked`：`linked (hello.ack)`、本设备 id）**都在红 run 里 PASS 过**，
红落在「新 pair 没被本设备订阅」= 订阅没到网关（读数取自 `/api/v1/diagnostics` 的
`clients[].profiles`，本体 `device_contacts_subscribe.py:365-382`）。

## 3. 根因层（贴证据，两层，均越本单租约）

**决定性现场证据（当堂、本工位 adb 只读）** —— 靶上 App 此刻**在 `closed 1009` 死循环**、订阅集巨大：

```
$ ops/dev.sh shell logcat -d -t 60 -s HermesLink
12-11 04:01:23.094  HermesLink: link ended: closed 1009; retry in 5s
12-11 04:01:23.137  HermesLink: unread counts n=1760 total=0
12-11 04:01:25.101  HermesLink: dialing https://staging.example.com (attempt 3)
（末 2000 行里 `closed 1009` 出现 68 次；`unread counts n=1759/1760`）
```

`closed 1009` = 网关 `/app` 对 > `MAX_TEXT_LEN`（65536，`gw/hermeslink_gateway/app.py:226/3805`）的
文本帧回 `message too big` 并关链。App 侧**已修**（`7163ea6`，2026-12-10 12:03）：把订阅集切块、
首块进 hello、其余作 `subscribe` 帧（`app/.../LinkProfile.kt:51-73` `chunkSubscriptions`、
`Link.kt:1257-1281`）。**但靶上装的包没有这个修复**：

- 靶上包 `sha256=63ce515fb32b94c35e85b814b8514b6ebbdf3ed1c82d61b3c4d1a238cf85d55c`
  （设备端 `sha256sum` 实测），与 `~/.hermes/hermeslink-latest-app.json` 的 0.7.102/419 **逐字节一致**
  （`bytes=10387991` = 设备 `base.apk` 大小）。
- 该 manifest 的 **`published_at = 2026-12-04 13:22:03`**，**早于**切块修复 `7163ea6`（2026-12-10 12:03）
  六天 ⇒ 这个二进制**不可能**含切块修复（`git log -S chunkSubscriptions` 全仓只有 `7163ea6` 一次）。
- 直证：靶上 dex 是单 `classes.dex`（R8 `isMinifyEnabled=true`，release），函数名混淆，故静态不可辨；
  但**行为**可辨 —— 若含切块，则无论 1760 pair 都不会 1009；而现在**恒** 1009 ⇒ 靶包无切块。
- 版本没错位（HEAD 与靶同为 0.7.102/419），但**代码错位**：修复没发版。这就是前几实例判「非陈旧包」
  的由来 —— 它们查的是多 dex 的 **debug** 包（含未混淆的 `chunkSubscriptions`），不是靶上这个 release 包。

**第二层（即便换新包仍在，latent 产品缺陷）**：网关对**每一帧** `hello`/`subscribe` **整集替换**
`client.subscriptions`（`gw/hermeslink_gateway/app.py:3869-3873`），而 App 按 48KiB **切块**发
（`LinkProfile.kt:53-73`）⇒ 只有**末块**存活。新 pair 冷启时在 `extraPairs` 末位（`Link.kt:1139-1142`
`subscriptionPairs` 把 extras 追加在 contacts 之后）能侥幸活；但随后 `refreshContacts` →
`pushSubscriptions`（`Link.kt:2558-2595`）把新 pair 折进 contacts（`store.contacts()` 按 seq 序），
它可能落首块被顶掉 ⇒ 时绿时红。与 M-812 `device_client_at_order`/#1017 **同根因**（两端契约不一致）。

**为何本 lane 修不了**（边界 `gw/tests/`、`app/`）：
- 第①层修法是**重建并从 HEAD 重装靶包**（发版/靶准备，非 `app/` 源码改动；且 `不要发版`）。
- 第②层修法在**网关** `gw/hermeslink_gateway/app.py:3869`（`subscribe` 改并入 `|=`，或放大 `/app` `max_msg_size`），
  **不在** `gw/tests/`。
- App 侧无正确解：整集单帧 > 64KiB 恒 1009；只把探针 pair 挪末块 = 局部补丁（其余会话全丢订阅）；
  多开 socket 被「one install, one socket」退役（`app.py:3920-3926`）。

## 4. 抖动记账（本工位本轮，含并发实例）

| run | actor / root | composer | contacts |
|---|---|---|---|
| `20261211-033613-ba6c` | android / 工位 | **ok** `clean` 120.6s | — |
| `20261211-033957-f1b2` | android / 工位 | — | **ok** `subscribed=True` 40.0s |
| `20261211-034748-e309` | android / 工位 | — | FAIL 2 断言 164.6s |
| 04:01 logcat 现场 | — | — | 恒 `closed 1009`（n=1760）⇒ 此刻连 `enter_linked` 前置都过不了 |

composer 稳定绿；contacts 的红/绿由「订阅集是否大到触发 1009 / 新 pair 落哪块」决定，**非独立抖动**。

## 5. 改了哪些文件 / 未验证

- 改：`gw/tests/M-813-android-6-20261211-fourth-instance.md`（本报告，租约内）。
- **未改产品代码**（两道根因都不在 `gw/tests/`/`app/` 源码：contact 的第①层=靶陈旧包，第②层=网关）。
- **BLOCKED: `device_contacts_subscribe` 稳定绿取不到** —— 第①层需从 HEAD 重建+重装靶包（发版/靶准备，
  越本单「不要发版」），第②层需改 `gw/hermeslink_gateway/`（越本单租约 `gw/tests,app`）。
- 未跑全量设备扫；未 `git push`、未重启服务、未发版、未往真实会话发消息；设备侧只读
  （`ops/dev.sh probe|shell|raw`：logcat/sha256sum/复制包到 `/data/local/tmp` 后**已删**）。
- 未读/打印任何密钥类文件或网关 env 值。

## 6. 环境事实出处

`ops/docs/env-facts.md`（staging `:9890`、靶别名 `m1`）、`ops/docs/device-targets.md`、
`ops/device_host.conf`（首行 `gavin@m1`）、`ops/checks/target_registry.tsv`（`m1-avd=gavin@m1/emulator-5554`）。
`~/.hermes/hermeslink-latest-app.json`（0.7.102/419，`published_at` 2026-12-04 13:22:03）。
设备操作只走 `ops/dev.sh`。

Gate: device_composer_typing device_contacts_subscribe
