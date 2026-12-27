# M-813 · android-4 工位 · 解释器自举修复 + `device_contacts_subscribe` 网关 BLOCKED · 2026-12-11

角色：HermesLink **android lane**（story M-813，迭代 `IT-2026-11-15-FIX-3`，工位
`/home/user/hermes_space/wt/android-4`，分支 `lane/android`，`HL_DEVICE_HOLDER=lane-android-M-813`，
`HLOPS_ATTEMPT_ID=1296`，**持写令牌**）。`verify_gates=[device_composer_typing, device_contacts_subscribe]`。
靶 `m1-avd`（`gavin@m1` / `emulator-5554`）。

> 本工位同一时段另有一个并发 M-813 复核实例（它写了 `gw/tests/M-813-android-4-20261211.md`，
> 结论与本报告一致）。本报告是**提交 `.py` 改动的那个实例**的记录；两张 `ipynb` 式报告并存是本项目
> 「并发重复实例」的既有现象。**判据断言 / 阈值 / 观察窗一字未改**。

## 0. 结论

| gate | 改前（工位态，实测） | 定性 | 改后 |
|---|---|---|---|
| `device_composer_typing` | `FAIL fails=1` **0.2s** | **夹具/工具**：工位无 `.venv` → 手写壳回退系统 `python3` 缺 `aiohttp` → 本体 import 期秒败 | **稳定绿**：`ok clean` 126.1s（`e85d`）/ 120.2s（`fd61`） |
| `device_contacts_subscribe` | `FAIL fails=1` **9.4s** | **两段**：①同一解释器根因（标准壳回退 `python3` 缺 `aiohttp` import 秒败）→ 已修；②**产品（网关侧）**：`hello`/`subscribe` 对 `client.subscriptions` **整集替换** vs App 订阅**切块** ⇒ 只有末块存活，新 pair 落首块即丢（同 M-812 `device_client_at_order`/#1017） | 夹具修后可跑真断言；产品格**修点越界** ⇒ BLOCKED（§3） |

## 1. 复现（改前，窄判据先红 ✓）

```
$ cd /home/user/hermes_space/wt/android-4 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_composer_typing device_contacts_subscribe \
      --root /home/user/hermes_space/wt/android-4 --wait
run 20261211-005227-b95b   actor=android   root=<工位>   verdict=red exit=1
  device_composer_typing     FAIL   fails=1   0.2s
  device_contacts_subscribe  FAIL   fails=1   9.4s
```

区分证据（工位里用壳会选的同一个回退解释器直跑本体，**不碰设备**；工位无 `.venv`，
`ls .venv/bin/python` → No such file）：

```
$ cd /home/user/hermes_space/wt/android-4 && python3 gw/tests/device_composer_typing.py
  File "…/device_composer_typing.py", line 30, in <module>
    import aiohttp
ModuleNotFoundError: No module named 'aiohttp'
$ python3 gw/tests/device_contacts_subscribe.py
  File "…/device_contacts_subscribe.py", line 52, in <module>
    import aiohttp
ModuleNotFoundError: No module named 'aiohttp'
```

## 2. 夹具/工具根因（一类，一次清干净）

设备门禁壳按「被测树 `.venv` → `command -v python3`」选解释器；lane 工位（被测树）无 `.venv` ⇒ 回退
系统 `python3`（缺 `aiohttp`/`asyncpg`）⇒ 本体 **import 期** `ModuleNotFoundError` 秒败、壳按 `rc≠0`
兜底 `fails=1`（形如产品红）。**同类已在 `device_chat_dates`（M-812）/`device_catchup_poll`（M-811）/
`device_bubble_menu`（M-810）修过，本单两道漏网**。

| 文件 | 改点 |
|---|---|
| `gw/tests/device_composer_typing.py:30-74` | 新增 `_deps_ok()`/`_bootstrap()`（re-exec 到有 `aiohttp,asyncpg` 的解释器：被测树 `.venv` → `~/hermes_space/hermeslink/.venv`，`HERMESLINK_SRC_REPO` 可覆盖；已 re-exec 过不循环） |
| `gw/tests/device_composer_typing.py:98-107` | 新增 `summary()`（打 `fails=N`；**手写壳** `ops/checks/device_composer_typing.sh` 不吃 `exit 77=SKIP` 约定，SKIP 也要打 `fails=0`，否则被兜底成红） |
| `gw/tests/device_composer_typing.py:175-194`, `:239/:251/:260/:290` | 新增前置 `device_present()`（SKIP77）/`require_app_installed()`/`require_gateway_env()`；各 `return` 前补 `summary()`（同 `device_chat_dates`/`device_catchup_poll` 口径） |
| `gw/tests/device_contacts_subscribe.py:49-96` | 新增 `_deps_ok()`/`_bootstrap()`；`import aiohttp` 缺依赖时打 `SKIP` + `exit 77`（标准壳 `device_gate_shell.sh` 认 SKIP 为 skip） |

断言/阈值未动：composer `check(`=2、contacts `check(`=3，与 HEAD 同。

## 3. `device_contacts_subscribe` 产品红 = 网关契约缺陷（BLOCKED）

改后能跑真断言，但单道红（`test` 未订阅，`warm-up` 时绿时红）。**决定性区分证据**（门禁内当堂从
`/api/v1/diagnostics` 取该设备 `clients[].profiles`）：

| run | 结果 | 网关该设备订阅集 | warm pair | test pair |
|---|---|---|---|---|
| `20261211-010920-3db1` | **`ok` 40.6s** | `gw_profile_count=751` | **在** | **在** |
| `20261211-012905-0849` | **`FAIL` 101.4s** | `gw_profile_count=266` | **不在** | **不在** |

⇒ 红 run 里网关只持有 **266 对**（一个**末块**），本节点两对**都不在**；绿 run 里持有完整集（751，不切块）。
即：**网关对每帧 `hello`/`subscribe` 整集替换 `client.subscriptions`**（`gw/hermeslink_gateway/app.py:3869-3876`），
而 App 因单帧 64 KiB（`app.py:226`）把订阅集**切块**（`Link.kt:1272-1281`、`LinkProfile.kt:53`）
⇒ 只有**末块**存活，最新会话（`store.contacts()` 按 `seq DESC` 排**首块**，`store.py:1408`）被顶掉；
扇出 `wants()` 按该集过滤丢帧（`app.py:117-131`）。**只在订阅集 > 48 KiB 时触发**，被 staging 残留贴边放大。

**修点归属**：`gw/hermeslink_gateway/`（`subscribe` 改并入 `|=`，或放大 `/app` `max_msg_size`），
**不在租约**（`gw/tests, app`）⇒ BLOCKED。App 侧无正确解（单帧整集必 1009；切块则末块顶首块；
把探针挪末块只救当前会话、其余会话全丢订阅 = 局部补丁）。与 M-812 `device_client_at_order`/#1017 同解。

## 4. 抖动记账

| run | actor / root | composer | contacts |
|---|---|---|---|
| `20261211-005227-b95b`（改前） | android / 工位 | FAIL `fails=1` 0.2s | FAIL `fails=1` 9.4s |
| `20261211-005719-e85d` | android / 工位 | **ok** `clean` 126.1s | FAIL 1 条 102.9s |
| `20261211-010220-8582` | android / 工位 | — | FAIL 1 条 101.5s |
| `20261211-010920-3db1` | android / 工位 | — | **ok** 40.6s（`751`，两对都在） |
| `20261211-011434-fd61`（组合验收） | android / 工位 | **ok** `clean` 120.2s | FAIL 2 条 162.3s |
| `20261211-012351-836f` | ops / 主仓 | **ok** `clean` 134.1s | FAIL 1 条（warm-up）104.8s |
| `20261211-012905-0849` | android / 工位 | — | FAIL 1 条 101.4s（`266`，两对都不在） |

判定：composer 改后**稳定绿**（工位 + 主仓共 4 run）。contacts 的绿/红**随订阅集是否 > 48 KiB
（是否切块）翻转** = 网关契约缺陷，不是独立抖动；残留清理由 ops lane（`prune_test_nodes.py`）。
本 lane 未对 staging 库做任何写。

## 5. 改了哪些文件 / 未验证

- 改：`gw/tests/device_composer_typing.py`、`gw/tests/device_contacts_subscribe.py`（本报告同上，在租约 `gw/tests` 内）。
- **`device_contacts_subscribe` 稳定绿本 lane 取不到**：修点在 `gw/hermeslink_gateway/`（`covered=false`）⇒ BLOCKED。
- 未跑全量设备扫；未 `git push` / 未重启服务 / 未发版 / 未往真实会话发消息；设备侧只读（`ops/dev.sh probe`、
  `dumpsys package`、门禁内 `logcat -d`）；未读或打印任何密钥类文件 / 网关 env 值。

## 6. 环境事实出处

`ops/docs/env-facts.md`（staging `:9890`；靶别名 `m1`）、`ops/device_host.conf`、
`ops/checks/target_registry.tsv`（`m1-avd`=`gavin@m1`/`emulator-5554`）；设备操作只走 `ops/dev.sh`。
安装包：`dumpsys package` → `versionName=0.7.102 versionCode=419`。

Gate: device_composer_typing device_contacts_subscribe

Lane: android
