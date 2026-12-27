# M-817 · android-9 · `device_stop_button` · 当堂官方绿（worktree 口径）+ 主仓红定性 + 抖动记账 · 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `android`（`paths=gw/tests,app`）。
`verify_gates=[device_stop_button]`。`HL_DEVICE_HOLDER=lane-android-M-817`。

> 本 attempt 的增量：**取得当堂官方绿 run**（本沙箱有 `HLOPS_TOKEN`；前两次实例的沙箱无令牌、只拿到本地夹具读数）。
> 修复本体（`_bootstrap` 解释器自举 + `xml(any_of)` 读屏窗）已在前几次实例提交在 lane HEAD，本 attempt **未再改本体**。
> 判据断言 / 阈值 / 观察窗**一字未改**：`grep -c 'check(' gw/tests/device_stop_button.py` = **5**，5 条标签与 `main` **逐一相同**。

## 0. 结论先行（前 → 后，全部实测）

| 项 | run id | root | actor | verdict / 逐条读数 | 耗时 |
|---|---|---|---|---|---|
| **红（story 现场 = 主仓态）** | `20261211-165654-d4d8` | `""`（主仓） | hermes | **red `fails=1`** | 4.2s |
| **绿（本 attempt，工位态）** | **`20261211-174738-5e29`** | `wt/android-9` | android | **green**；`device_stop_button ok` | **65.4s** |

绿 run `20261211-174738-5e29`（`GET :7799/runs/…` gate_rows）：
`device_stop_button` = **ok**，reading=`sb-1796982461 | · | sb-node-1796982461 | Back | Share | online |
deepseek-flash-cloudai | · | custom:q_lqai_cn | Load earlier messages | Today | stop probe`
（这是末条断言 cell4「控件随 turn 结束消失」的 PASS 详情 —— 屏上无 `Stop`）。

红 run `20261211-165654-d4d8`（story 的 verify 原命令 `ops/hlops run --kind check --gates
device_stop_button --wait`，root 空 ⇒ 主仓）：gate_rows = `device_stop_button FAIL reading=fails=1 · 4.2s`。

## 1. 逐条定性（产品 / 夹具 / 环境）

- **红① = 夹具（启动解释器自举）**：`_bootstrap()` 旧码 `if _deps_ok(sys.executable): return` ——
  `_deps_ok` 走**子进程**并给子进程设 `PYTHONPATH=VENV_SP`，故判 True 提前 return；而本机检出的 `.venv`
  是**符号链接 venv**（解释器=共享 tool python），那份 site-packages **不自动进父进程 `sys.path`** ⇒
  紧随的顶层 `import aiohttp` 在父进程炸 ⇒ 主仓态每次 verify **4s `fails=1`**。
- **红② = 夹具（读屏窗 < 控件重绘）**：`tap_desc` 的 `uiautomator` dump 只要含 chat（`PROFILE`）就被接受，
  而 Stop 控件在 `typing` 帧后**再晚一拍**才画出来 ⇒ 首帧 `hasStop=False` 读成 `tapped=missing`。
- **产品链路本身通**：绿 run 走完 5 条断言（控件出现 → 可点 → 网关回「Nothing is running」→ 帧结束后控件消失）。
- **剩余 hold = 集成态（状态，非故障）**：主仓 `628ca32` 不含修复（`git merge-base --is-ancestor c65c3ef
  main` = rc 1；`git show main:… | grep -c any_of` = 0）；链的冒烟扫读主仓态 ⇒ 红。**收口须
  `ops/lane_land.sh android M-817`（协调者并主仓 → 主仓态复跑）**。本 lane 无并主仓权限。

## 2. `_bootstrap` 同类（一次清干净的边界）

同类**根因**：门禁壳取**被测树** `.venv/bin/python`（本地检出是符号链接 venv）；当被测树=主仓时，
该解释器就是 `_deps_ok(sys.executable)` 会误判的那个 ⇒ 同一 4s 假红会落在**每一个**抄了同一
`_bootstrap` 惯用式、且未改「判当前进程」的门禁上。

同类文件（`rg -n 'if _deps_ok\(sys\.executable\)' gw/tests/*.py` → **21 处**）：
`device_withdraw_image` / `device_unread_pill` / `device_typing_under_load` / `device_typewriter` /
`device_tall_bubble` / `device_gw_restart` / `device_contacts_subscribe` / `device_client_at_order` /
`device_composer_typing` / `device_choice_card` / `device_catchup_poll` / `device_chat_dates` /
`device_attachment_save` / `device_bubble_menu` / `app_fanout_backpressure_test` / `e2e_test` /
`stream_broadcast_test` / `plugin_send_video_test` / `plugin_send_document_test` / `pairing_test` /
`multinode_isolation_test`。

**为什么本单不改这 21 处**：① story 停止条件「最多改 6 个文件」；② 这 21 道各有自己的单/交付
（M-810..M-816 等），一次改会把别的单的读数打乱（本仓反复踩过「并发改设备门禁致假红」）；
③ 根治应是**共用自举模块**或在设备壳里设 `PYTHONPATH` —— 两处都在 `ops/` 或需新建共用文件，
超出本单可改路径（`gw/tests/`、`app/`）且 >6 文件。故本单只清 `device_stop_button.py` 这一处，
其余作为「同类清单」交回协调者另派。

## 3. 改了哪些文件（file:line）

本 attempt **未改任何代码**（工作树在接手时已干净，HEAD=`4a059b6`）。修复本体（前几次实例已提交）：

| 文件 | 改点 | commit |
|---|---|---|
| `gw/tests/device_stop_button.py:86-98` | 新增 `_deps_ok_inproc()`（判**当前进程**能否 import aiohttp/asyncpg） | `b7cdee1` |
| `gw/tests/device_stop_button.py:121-127` | `_bootstrap`：把 `VENV_SP` **append** 到 `sys.path` 后再判当前进程 | `3aa57b5` |
| `gw/tests/device_stop_button.py:189-214` | `xml(must_contain, any_of)`：接受条件加「含待点标签之一」，不满足有界重试 4 次 | `c65c3ef` |
| `gw/tests/device_stop_button.py:230-232` | `tap_desc` 传 `any_of=["Stop","停止"]`（等到控件本体现在树里再点） | `c65c3ef` |
| `gw/tests/M-817-android-9-20261211-official-green.md` | 本报告（新增） | 本 attempt |

`grep -c 'check('` = 5（与 `main` 同）；`diff`(main 标签, HEAD 标签) → **LABELS_IDENTICAL**。

## 4. 当堂读数（命令 → 输出）

```
# 判据（story verify 原命令，root 空=主仓）—— story 现场红
$ /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button --wait
  …{"id":"20261211-165654-d4d8",…"verdict":"red","exit_code":1,
     "gate_rows":[{"gate":"device_stop_button","status":"FAIL","reading":"fails=1","seconds":4.2}]}   # 由 hermes 提交

# 判据（本 attempt，工位态）—— 官方绿
$ cd ~/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button \
      --root /home/user/hermes_space/wt/android-9 --wait
  run 20261211-174738-5e29 已提交（判定由 hlopd 写）
    target_env: HL_DEVICE_HOLDER=lane-android-M-817
  verdict=green exit=0 log=…/20261211-174738-5e29.log
    device_stop_button   ok   sb-1796982461 | … | Today | stop probe   65.4s

$ git merge-base --is-ancestor c65c3ef main; echo rc=$?        # rc=1  修复不在主仓
$ git show main:gw/tests/device_stop_button.py | grep -c any_of # 0
$ git show lane/android:gw/tests/device_stop_button.py | grep -c any_of  # 5
```

## 5. 抖动记账（口径：账本 run / gate_rows）

| 时刻 | run | root | 来源 | 读数 | 定性 |
|---|---|---|---|---|---|
| 12-11 13:51 | `20261211-135126-e544` | wt | 前实例 | FAIL `tapped=missing` | 红② 定位（tap 只认 content-desc） |
| 12-11 14:04 | `20261211-140420-7b73` | wt | 前实例 | **green 58.6s** | 修后绿 |
| 12-11 14:24 | `20261211-142441-5038` | 主仓 | ops | FAIL `fails=1` 4.2s | 红①（#1050 开单） |
| 12-11 13:58 | `20261211-135810-deea` | wt | 前实例 | **green 54.2s** | 复现绿（不同 actor） |
| 12-11 16:00 | `20261211-160016-b4ca` | 主仓 | 前实例 | FAIL `fails=1` 4.1s | 红① 复现 |
| 12-11 16:21 | `20261211-162153-313a` | wt | 前实例 | FAIL cell2 64.6s | 红② |
| 12-11 16:28 | `20261211-162845-6369` | wt | 前实例 | FAIL `hasStop=False` 95.9s | 红② 诊断 |
| 12-11 16:43 | `20261211-164358-f650` | wt | 前实例 | **green 65.7s** | 修后绿 |
| 12-11 16:56 | `20261211-165654-d4d8` | 主仓 | hermes | **red `fails=1` 4.2s** | story 现场（主仓态） |
| **12-11 17:47** | **`20261211-174738-5e29`** | wt | **android（本 attempt）** | **green 65.4s** | **当堂官方绿** |

- **设备单消费者争用（环境，非故障）**：本 attempt 从 17:23 起连续 **266 次** `hlops run` 全被
  `device_run_serialized` 拒 —— 设备被 `accept-pump2`（`hermeslink-accept-device.timer`，每 20 分钟一轮、
  每轮 `accept_pump2.py 3`）连续占用（观测到的占用 run：`605e` 16:57→17:22、`7d74` 17:22→17:29、
  `529c` 17:29→17:36、`42da` 17:36→17:47，均 kind=gates 走 `sweep_guarded.sh`）。第 **267** 次（`42da` 结束的
  同一秒）拿到设备锁并通过。**未刷设备、未动数据库**；只是有界重试入口。
- 前实例亦有同因空转记录（其报告 §5：300+ 次被拒）。故本单绿只取 **1 次**，不空转复跑。

## 6. 未验证 / 边界（状态，非故障）

- **主仓态官方绿读数：未取得。** story verify 不带 `--root` ⇒ 主仓 `628ca32`，不含修复 ⇒ 必红①（`d4d8` 实测）。
  收口须协调者 `ops/lane_land.sh android M-817`（并主仓 → 主仓态复跑 verify）。本 lane **未 `git push`、未并主仓、
  未重启服务、未发版、未往真实会话发消息**。
- **绿只 1 次**（设备被 accept-pump 连续占用，见 §5）；红②「读屏窗竞态」的绿在本 attempt 单次即到，未做多次统计。
- 未跑全量扫（红线）；未读/打印任何 `*.token` / `*.key` / `*.pem` / `local.properties` / `.env`，未打印网关 env 值；
  未动 `ops/`、`macos/`、`ios/`；`gw/tests/` 外无改动。

**BLOCKED**（主仓态官方绿）：需 `ops/lane_land.sh android M-817` 先把 `lane/android`（含 `c65c3ef`）并入主仓；
本 lane 无并主仓权限。已交付：**当堂官方绿 run `20261211-174738-5e29`（工位口径，65.4s，gate=device_stop_button ok）**
+ 主仓红定性（`d4d8`，4.2s `fails=1` = 解释器自举假红）+ 设备争用抖动记账。
