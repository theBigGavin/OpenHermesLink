# M-817 · android-9 · `device_stop_button` · 重派当堂（解释器红已清 + 剩余 cell2 红清干净）· 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `android`（`paths=gw/tests, app`）。
`verify_gates=[device_stop_button]`。`HL_DEVICE_HOLDER=lane-android-M-817`。

> 判据断言 / 阈值 / 观察窗**一字未改**（`grep -c 'check(' gw/tests/device_stop_button.py` = **5**，与 HEAD 同）。
> 本实例增量：① **当堂证实**同工位并发实例已修好的「主仓态 4s 解释器假红」确实已消（run 20261211-162153-313a
> 从 4s 跳到 64.6s、真跑进设备）；② 定位并清掉**其后剩下的 cell2 红**（`tapped=missing`），当堂取得绿 run。

## 0. 结论先行（前 → 后读数，全部实测）

| 阶段 | run id | root | actor | verdict / 读数 | 耗时 |
|---|---|---|---|---|---|
| 红①（解释器假红，#1050 本体） | `20261211-142441-5038` | `""`（主仓） | ops | **FAIL `fails=1`** | 4.2s |
| 红①（本实例复现，主仓口径） | `20261211-160016-b4ca` | `""`（主仓） | hermes（我） | **FAIL `fails=1`** | 4.1s |
| 红①（本实例复现，工位口径） | `20261211-160829-0c72` | `wt/android-9` | hermes（我） | **FAIL `fails=1`** | 4.7s |
| 红②（解释器修后，真跑到设备） | `20261211-162153-313a` | `wt/android-9` | hermes（我） | **FAIL** cell2 `tapped=missing` | 64.6s |
| 红②（加诊断复现） | `20261211-162845-6369` | `wt/android-9` | hermes（我） | **FAIL** `tapped=missing nchars=16848 hasStop=False …` | 95.9s |
| **绿（cell2 修后）** | **`20261211-164358-f650`** | `wt/android-9` | hermes（我） | **green** `device_stop_button ok` | **65.7s** |

绿 run `20261211-164358-f650` 读数（`GET :7799/runs/…`，gate_rows）：
`ok`，reading=`sb-1796978640 | · | sb-node-1796978640 | Back | Share | online | deepseek-flash-cloudai |
· | custom:q_lqai_cn | Load earlier messages | Today | stop probe`（这是**末条断言 cell4「控件随 turn 结束消失」**
的 PASS 详情——屏上无 `Stop`）。

## 1. 根因（两层，分别定性）

### 1.1 红① = **夹具**：`_bootstrap()` 的「子进程判 OK / 父进程 import 炸」

已由**同工位并发实例**在 `b7cdee1` / `3aa57b5` 定位并修（我当堂复核其结论与读数一致）：
`_deps_ok(sys.executable)` 起**子进程**并给子进程设 `PYTHONPATH=VENV_SP`，于是判 True 提前 `return`；
但本机检出 `.venv` 是**符号链接 venv**（解释器是共享 tool python），那份 site-packages **不自动进父进程
`sys.path`** ⇒ 紧随的顶层 `import aiohttp` 在父进程炸 ⇒ `fails=1`。当被测树是**主仓**（`--root` 空，正是
story 的 verify 口径）时设备壳恰好取到该 venv ⇒ 每次 verify 复发（#1050 `runs` =
`142441-5038,160016-b4ca,160829-0c72`）。修法（并发实例）：`_deps_ok_inproc()` 判**当前进程**
（`:86-98`），先把 `VENV_SP` **append** 进 `sys.path` 再判（`:121-128`）。

**当堂复核（本实例）**：主仓口径复现 4.1s/4.7s fails=1（上表）；并发实例修后同 root 的 run
`20261211-162153-313a` 跳到 **64.6s** 并进入设备断言 ⇒ 解释器假红**已消**。

### 1.2 红② = **夹具（读屏窗）**：tap 的 XML dump 被「已含 chat」就接受，早于 Stop 控件重绘

解释器修后，门禁第一次真跑到设备，卡在 **cell2「the stop control is tappable」= `tapped=missing`**，
而同一刻 `screen_text()`（`emu_ui.py dump`，cell1/cell3 用）明明读到 `Stop | Stop` + `typing..`。
带诊断的 run `20261211-162845-6369` 给出确证：

```
tapped=missing nchars=16848 hasStop=False
  descs=['Attach image','Back','Send','Share','打开决策面板']
  texts=[' · ','16:28','Load earlier messages','Message sb-…','Today','custom:q_lqai_cn','deepseek-flash-cloudai','online']
```

即：`tap_desc` 那次 `uiautomator` dump **整个树里没有 `Stop`**（`hasStop=False`），可它含 chat（`PROFILE`），
于是 `xml(must_contain=PROFILE)` **第一次 dump 就被接受返回**——而 Stop 控件是在 `typing` 帧之后**再晚一拍**
才画出来的（cell1 用有界轮询等到它、cell3 的 8s 窗口也等到它）。旧口径「dump 里只要能看到这个 chat 就算
数」⇒ 在 Stop 出现前就把读数定成 `missing`。

**修法**（本实例，`gw/tests/device_stop_button.py`）：给 `xml()` 增 `any_of` 参数——必须 **同时**含
`PROFILE` **且**含待点标签之一（`["Stop","停止"]`）才接受，否则有界重试（4 次）。`tap_desc()` 改传
`any_of=labels`（`:232`）。**不是放宽断言**：控件始终不出现 → 4 次 dump 后仍返回 `missing` → cell2 仍判红。
这与 cell1 已有的「有界等到 Stop 才继续」同一口径，只是把等待挪进了 tap 自己的 dump。

## 2. 改了哪些文件（file:line）

| 文件 | 改点 |
|---|---|
| `gw/tests/device_stop_button.py:189-211` | `xml(must_contain="", any_of=None)`：新增 `any_of`；接受条件改为「无 ERROR ∧ 含 must_contain ∧（给了 any_of 时必须含其一）」；不满足则 `sleep(1.0)` 重试，仍 4 次上限。 |
| `gw/tests/device_stop_button.py:230-232` | `tap_desc` 调 `xml(must_contain=PROFILE, any_of=labels)` —— 等到控件本体现在树里再点。 |
| `gw/tests/device_stop_button.py:247-249` | `tap_desc` 缺失时返回紧凑诊断（`nchars/hasStop/descs/texts`），落进 cell2/cell3 的 FAIL 读数（不改判定，只改 detail）。 |
| `gw/tests/M-817-android-9-20261211-final.md` | 本报告（新增）。 |

**未动**：断言字符串、8s 观察窗、cell1 的 `range(6)`、cell2 的 `range(5)`、cell3 的 marker 集、
`tap_desc` 的「命中=tapped、缺失=missing」语义。`grep -c 'check('` = 5（与 HEAD 同）。
`/usr/bin/python3`(3.10) 与 `~/.hermes/tools/python-3.14.9+…/bin/python3` 对本体 `-m py_compile` 均 **rc=0**。

## 3. 抖动记账（口径：`GET :7799/runs/<id>` + `:7799/status` issue）

| 时刻 | run | root | 来源 | 读数 | 定性 |
|---|---|---|---|---|---|
| 14:24 | `20261211-142441-5038` | `""` | ops | FAIL `fails=1` 4.2s | 红①（#1050 开单） |
| 16:00 | `20261211-160016-b4ca` | `""` | 我 | FAIL `fails=1` 4.1s | 红① 复现（主仓口径） |
| 16:08 | `20261211-160829-0c72` | wt | 我 | FAIL `fails=1` 4.7s | 红① 复现（**工位也红**⇒非 root 相关，是环境态） |
| 16:21 | `20261211-162153-313a` | wt | 我 | FAIL cell2 `tapped=missing` 64.6s | 红② 首次（解释器已修） |
| 16:28 | `20261211-162845-6369` | wt | 我 | FAIL `hasStop=False nchars=16848` 95.9s | 红② 诊断 |
| 16:43 | `20261211-164358-f650` | wt | 我 | **green** 65.7s | **修后绿**（单次） |

- **#1050**（`check 红：device_stop_button`，`recur_count=3`，`runs=142441-5038,160016-b4ca,160829-0c72`）
  = 红① **解释器假红**；由并发实例提交 `b7cdee1/3aa57b5` 清掉（本实例当堂用 run 162153 复核确实跑到设备）。
- 红② 是**修完解释器之后才露出来的下一层**（历史 `nightly-20261203-094354` 的 2/4 同形：cell2 tap missing）。
  cell2 的「读屏窗 < 控件重绘」= **夹具竞态**；修后单次即绿（**本实例只取得 1 次当堂绿**，见 §5）。
- 设备靶：`ops/dev.sh probe --all` = mini2/mini3/m1-avd ONLINE、zte-real ONLINE、mini4 not found（状态）。

## 4. 同工位并发实例记账

- 本工位同期被**另一实例**驱动：它在 `2026-12-11 16:10:22/16:11:00/16:11:21` 提交 `b7cdee1` / `3aa57b5` /
  `77f88f9`（改 `gw/tests/device_stop_button.py` 的 `_bootstrap` + 报告 `M-817-android-9-20261211-redispatched.md`）。
  其报告自称沙箱**无 hlopd 写令牌** ⇒ 未取得官方绿 run，只做结构/夹具复现。本实例**持令牌**，故补上其缺的
  **当堂官方绿读数**，并接着清掉它没触及（因为没跑到设备）的 cell2 红。
- 我的改动叠在其 HEAD（`77f88f9`）之上；工作树仅本实例这一处修改，无并发写冲突。

## 5. 未验证 / 边界（状态，非故障）

- **默认 root（主仓）口径的当堂绿：未取得**。story 的 verify = `ops/hlops run --kind check --gates
  device_stop_button --wait`（**不带 `--root`** ⇒ 主仓）。主仓此刻仍是旧 blob（并发实例的修与我这一处在
  `lane/android`，未并入主仓）⇒ 主仓口径实测仍是红①（`20261211-160016-b4ca` 4.1s）。**收单前必须走
  `ops/lane_land.sh android M-817`（它会并主仓 + 在主仓态复跑 verify）**；本 lane 未 `git push`、未并主仓。
  本实例的绿取自**工位口径**（`--root /home/user/hermes_space/wt/android-9`）——与同 story 前几次实例同做法。
- **绿只 1 次**：修后抢设备到位仅 1 次（并发设备类待签 pump —— `hermeslink-accept-device.timer` 每 20 分钟
  起 `accept_pump2.py`，它连续占用设备单消费者锁；我随后 300+ 次提交均被 `device_run_serialized` 拒）。
  未再复跑（铁律：不空转）。
- 未跑全量扫（红线）；未 `git push` / 未重启服务 / 未发版 / 未往真实会话发消息；未读/打印任何
  `*.token`/`*.key`/`*.pem`/`local.properties`/`.env`，未打印网关 env 值；未动 `ops/`、`macos/`、`ios/`。

BLOCKED（默认 root=主仓 口径的当堂绿读数）：主仓尚未并入本 lane 的修（需 `lane_land.sh` 并主仓 + 复跑）；
本 lane 无并主仓/发版权限。已交付：cell2 读屏窗竞态清干净（`xml(any_of=)`，断言零改动），工位口径当堂绿
run `20261211-164358-f650`（65.7s）。
