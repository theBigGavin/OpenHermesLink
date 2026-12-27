# M-813 · `device_composer_typing` + `device_contacts_subscribe` 逐条定性 · android-6 工位（第五实例）· 2026-12-11

角色：HermesLink **android lane**（story M-813），工位 `/home/user/hermes_space/wt/android-6`，
分支 `lane/android`，租约 `gw/tests,app`（`hlops status`：`android M-813 gw/tests,app 到期 2026-12-11T06:17:23+08:00`），
`HL_DEVICE_HOLDER=lane-android-M-813`。`verify_gates=[device_composer_typing, device_contacts_subscribe]`。
本实例**持写令牌**（`HLOPS_TOKEN` 已注入，`HLOPS_ATTEMPT_ID=1304`）—— 与 12-11 前几实例「沙箱 401」不同，
故本实例能取到**当堂官方 run 读数**。**判据断言 / 阈值 / 判据壳一字未改。**

## 0. 结论（期望 vs 实测）

| gate | 期望 | 本轮实测（run id / 读数） | 定性 | 处置 |
|---|---|---|---|---|
| `device_composer_typing` | 绿（2/2） | `ok clean` **132.8s**（combined `20261211-042527-6890`）／工位态 `ok clean` **130.0s**（`20261211-041827-5a3b`） | **夹具**（工位无 `.venv` → 解释器自举），已修 `85a52e3`（在 HEAD） | 无需改 |
| `device_contacts_subscribe` | 绿（3/3） | `ok seeded=True subscribed=True device=d_QX-JlIxhgN8p` **42.7s**（`20261211-042527-6890`）／工位态 **37.0s**（`20261211-042242-0a42`） | **夹具**（logcat tag 盲区，已修）+ **环境**（坏扫窗口）;潜在**产品**契约（越界，同 #1017） | 无需改（见 §3） |

**两道判据当前都绿**；本单正文假设的「窄判据先红」在当堂**不可复现**（§1）。判据本体未改
（`device_composer_typing.py` `check(`=2、`device_contacts_subscribe.py` `check(`=3，与 HEAD 一致；
`git diff HEAD -- gw/tests/device_*.py` 空）。

## 1. 复现（只认实测）

### 1.1 官方唯一验收口径（story verify_cmd）—— 绿

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_composer_typing device_contacts_subscribe --wait
run 20261211-042527-6890  verdict=green exit=0
  device_composer_typing                     ok         clean  132.8s
  device_contacts_subscribe                  ok   seeded=True subscribed=True device=d_QX-JlIxhgN8p
                                             [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]  42.7s
```

### 1.2 工位态（`--root` 指本 lane 工位，验收被测树的代码）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_composer_typing \
      --root /home/user/hermes_space/wt/android-6 --wait
run 20261211-041827-5a3b  verdict=green exit=0   device_composer_typing  ok  clean  130.0s
$ HLOPS_LANE=android ops/hlops run --kind check --gates device_contacts_subscribe \
      --root /home/user/hermes_space/wt/android-6 --wait
run 20261211-042242-0a42  verdict=green exit=0   device_contacts_subscribe  ok  seeded=True subscribed=True  37.0s
```

> 说明：单道设备门禁由 hlopd 走**池**选靶（`HL_DEVICE_POOL`），本轮选中 `m1-avd`（并非 `ops/device_host.conf`
> 首行 `gavin@m1` 之外的默认 mini1）——读数已带 `target=m1-avd` 标注，靶身份明确。

## 2. 逐条定性（产品 / 夹具 / 环境）+ 区分证据

### 2.1 `device_composer_typing` = 夹具（已修，在 HEAD）

- 历史红 run：`20261211-005227-b95b`，本体 **0.2s** `fails=1` —— import 期秒败，不是产品断言。
- 根因：lane 工位 / 沙箱**无 `.venv`**；门禁壳回退系统 `python3`（缺 `aiohttp`）→ 本体 `import aiohttp` 抛
  `ModuleNotFoundError` → 手写壳 `ops/checks/device_composer_typing.sh` 兜底 `fails=1`。
- 修：`gw/tests/device_composer_typing.py:47-74` `_bootstrap()`（re-exec 到被测树/主仓 `.venv`）+
  `summary()`（`:98-109`，SKIP 也打 `fails=0`）+ `device_present()`（`:181-186`）。commit `85a52e3`，已在 HEAD。
- 复核：`python3 -m py_compile gw/tests/device_composer_typing.py` = OK；本体 blob 与 HEAD 一致（未再改）。

### 2.2 `device_contacts_subscribe` = 夹具 + 环境（当前绿）；潜在产品契约越界

- 12-03-094354（`sweep-nightly-20261203-094354.json`，`gates.device_contacts_subscribe.py`）唯一带证据的红：
  ```
  FAIL  warm-up: the emulator's own device id is known … — not found in logcat
  FAIL  warm-up: the first fresh pair is subscribed after cold start — subscribed=False · logcat: no subscribe/contacts line
  FAIL  test: the NEW pair is subscribed with no manual refresh — subscribed=False device=? · logcat: no subscribe/contacts line
  2/5 passed (536s)
  ```
  读数取自 logcat tag `HermesLink`；「not found in logcat」= tag 盲区（M-781 曾把标签私改成 `HlLogcat`）。
  现行 `app/.../HlLog.kt:38` `private const val LOGCAT_TAG = "HermesLink"`；链路日志
  `Link.kt:1590 Log.i(TAG, "linked (hello.ack)")`，`Link.kt:42 private const val TAG = "HermesLink"` ⇒ 盲区已清。
- 12-02-033000 / 12-03-033003 两道**同红**（`224s/640s`、`517s/342s`）= **坏扫窗口**（同轮另有多道设备门禁
  同红、无逐断言证据落盘），非本道特有。
- 潜在产品契约（当堂未触发，但会令本道**时绿时红**）：App 把订阅集按 `48KiB` **切块**
  （`app/.../LinkProfile.kt:51-73` `chunkSubscriptions`、`Link.kt:1257-1281` hello 首块 + `subscribe` 余块），
  而网关对**每一帧** `hello`/`subscribe` **整集替换** `client.subscriptions`
  （`gw/hermeslink_gateway/app.py:3854/3869-3873`）⇒ 只有**末块**存活；新 pair 若落前块即被顶掉 ⇒
  前实例同工位 8 分钟内实测翻转：绿 `20261211-033957-f1b2` 40.0s / 红 `20261211-034748-e309` 164.6s。

## 3. 根因（这一类，不是这一处）+ 同类 + 为何不能治根因

- **这一类为什么会发生**：`--kind check` 从 **lane 工位**跑设备门禁时，壳在被测树里取解释器
  （`ops/checks/device_gate_shell.sh:239-240` `py="$WT/.venv/bin/python"`；手写壳 `device_composer_typing.sh`
  同口径），工位无 `.venv` → 回退系统 `python3`（缺 `aiohttp/asyncpg`）→ 本体 **import 期**秒败 →
  壳兜底 `fails=1`。**形如产品红，实为启动解释器缺依赖**（0.2s 的「红」是判据）。
- **同类还有哪些地方（本次一遍清）**：同族已在 HEAD：`device_chat_dates`（M-812）、`device_catchup_poll`
  （M-811）、`device_bubble_menu`（M-810）+ 本单两道（M-813）。两道本体的 `_bootstrap()` 均在 HEAD
  （`git show 85a52e3:gw/tests/device_composer_typing.py | grep -c _bootstrap` = 2，
  `…device_contacts_subscribe.py` = 2）。
- **为什么不能治根因（只能在 lease 内逐门禁收口）**：唯一根因修点在
  `ops/checks/device_gate_shell.sh:239-240`（回退解释器不带依赖）与手写壳
  `ops/checks/device_composer_typing.sh`，均**不在**本单租约 `gw/tests,app`；把 `_bootstrap()` 做成
  `gw/tests/` 内共享模块需要再改 ~40 道门禁（超本单「最多改 6 个文件」），故本轮只保留已落地的逐门禁收口。
- **潜在产品根因（`device_contacts_subscribe` 翻红）**：修复面在 `gw/hermeslink_gateway/app.py:3869`（`subscribe`
  改并入 `|=` / 放大 `/app` `max_msg_size`），**不在** `gw/tests`；`/lease` 覆盖 `gw/tests,app` ⇒ **BLOCKED**。
  App 侧无正确解：整集单帧 > 64KiB 恒 1009（`app.py:3805` `MAX_TEXT_LEN`），只把探针 pair 挪末块 = 局部补丁
  （其余会话仍丢订阅）。与 open issue **#1017 `device_client_at_order`** 同根因。

## 4. 抖动记账（含前实例与并发；P=绿 / F=红）

| 时刻 | run / 档 | 靶 | composer | contacts | 备注 |
|---|---|---|---|---|---|
| 12-01 11:19 | `sweep-nightly-20261201-111913` | gavin@m1 | P 169s | P 77s | 健康窗口 |
| 12-02 03:30 | `sweep-nightly-20261202-033000` | gavin@m1 | F 224s | F 640s | 坏扫窗口 |
| 12-03 03:30 | `sweep-nightly-20261203-033003` | gavin@m1 | F 517s | F 342s | 坏扫窗口 |
| 12-03 09:43 | `sweep-nightly-20261203-094354` | gavin@m1 | P 174s | F 562s | contacts 红=logcat tag 盲区（已修） |
| 12-04~12-09 | mini1-4 分片夜扫 | mini* | 不在分片内（12-08/09 分片档 `gates` 甚至为 0，见 #896） | 不在分片内 | 无新扫档读数 |
| 12-11 01:34 | `85a52e3` 后本体自举 | — | 稳定绿（126.1s/120.2s，见该 commit） | 随订阅集翻转 | 夹具红清掉 |
| 12-11 03:39/03:47 | `f1b2` / `e309`（前实例） | — | — | P 40.0s / F 164.6s | 8 分钟内翻转=产品契约抖动 |
| 12-11 04:18 | `20261211-041827-5a3b` | m1-avd | **P** 130.0s | — | 本实例工位态 |
| 12-11 04:22 | `20261211-042242-0a42` | m1-avd | — | **P** 37.0s | 本实例工位态 |
| 12-11 04:25 | `20261211-042527-6890` | m1-avd | **P** 132.8s | **P** 42.7s | **官方组合验收（actor=ops）** |

判定：composer 的抖动根因是**夹具**（解释器自举，`85a52e3` 已清）；contacts 的抖动根因是
**logcat tag 盲区（夹具，已清）** + **坏扫窗口（环境）**；残余的时绿时红是**产品契约**（网关整集替换 × App 切块，
同 #1017），**非独立抖动**。

## 5. 改了哪些文件 / 未验证

- 改（本单，租约内）：`gw/tests/M-813-android-6-20261211-fifth-instance.md`（本报告）。
- **未改任何代码 / 判据 / 断言 / 阈值**：两道门禁本体与 `HlLog.kt` 的既有修复均在 HEAD，本实例复核通过
  （`py_compile` OK、`git diff HEAD` 空），无需新增改动。
- 未跑全量设备扫；未 `git push`、未重启服务、未发版、未往真实会话发消息；设备操作只走 `ops/dev.sh`。
- 未读/打印任何密钥类文件（`local.properties` / `.env` / `*.token` / `*.key` / `*.pem`）或网关 env 值。
- **BLOCKED（产品根因，越本单租约）**：`device_contacts_subscribe` 的残余时绿时红需改
  `gw/hermeslink_gateway/app.py:3869`（`subscribe` 并入而非整集替换），`gw/hermeslink_gateway/` 不在租约
  `gw/tests,app` ⇒ 本 lane 内无法清除，修法已按 open issue **#1017** 同根因上交。判据不许放宽，未改。

## 6. 环境事实出处

`ops/docs/env-facts.md`（staging `:9890`、靶别名 `m1` / `mini1..4`、池口径）、`ops/docs/device-targets.md`、
`ops/device_host.conf`（首行 `gavin@m1`）、`ops/checks/target_registry.tsv`；
`ops/dev.sh probe --all` 实测 6/6 ONLINE（mini1-4-avd / m1-avd / zte-real）；`bash ops/lib/env_facts.sh host`
= `mini1`。ssh 只走 `~/.ssh/config` 别名。设备操作只走 `ops/dev.sh`。

Gate: device_composer_typing device_contacts_subscribe
