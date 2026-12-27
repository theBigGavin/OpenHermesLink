# M-817 · android-9 · `device_stop_button` · 重跑逐条定性（产品/夹具/环境）+ 抖动记账 · 2026-12-12

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。
租约：`android` `paths=gw/tests,app` `expires_at=2026-12-12T01:18:41+08:00`（`GET /status.leases` 当堂）。
`verify_gates=[device_stop_button]`，`HL_DEVICE_HOLDER=lane-android-M-817`，`HLOPS_ATTEMPT_ID=1336`。

> 本 attempt **未改判据本体 / 未改断言 / 未改阈值**：接手时工作树只有上一实例未提交的报告；
> 收工时 `device_stop_button.py` blob 仍是 **`9b06a01`**（`git status --short` 只见本报告）。
> `grep -c 'check(' gw/tests/device_stop_button.py` = **5**（1 处 `def check(` + 4 条断言）。
> 本次用「临时自写文件钩子」定位后**已 `git checkout --` 还原**（见 §3、§5）。

---

## 0. 结论先行（全部实测读数）

| 项 | run id | root | 逐条读数 | 耗时 |
|---|---|---|---|---|
| **story 官方 verify（root 空=主仓）** | `20261211-233542-5880` | `""`（主仓） | **red** `device_stop_button FAIL reading=fails=1`（**无任何断言行**） | **5.0s** |
| **story 官方 verify（复现）** | `20261212-002916-1c4b` | `""`（主仓） | **red** `FAIL reading=fails=1`（**无任何断言行**） | **4.7s** |
| 工位态（临时钩子定位） | `20261212-003044-3268` | `wt/android-9` | **red**，跑到 cell2/3：`tapped=missing nchars=13563 hasStop=False`（屏上**无 Stop**） | 147.3s |

- **主仓态官方 verify 连红 2 次，都是 ~5s、`fails=1`、零断言行** ⇒ 判据进程在**第一条断言之前**就结束
  （不是产品断言失败，也不是靶掉线：`ssh m1 'adb devices'` 当堂列出 `emulator-5554 device`，见 §2.3）。
- **工位态同 blob 能跑到设备**（147.3s）并**红在断言 cell2/3**：Stop 控件没出现在屏上
  （`hasStop=False`，屏文里是**空会话** + 模型 `Unknown`，没有 seed 消息 "stop probe"）。
- 即：**两个 root 都红，但红的层不同** —— 主仓态=启动/首条设备操作层；工位态=设备上 Stop 控件不出现。

## 1. 前置（已并入 main，三处同 blob）

```
$ git rev-parse HEAD main lane/android
f62538c841ca54caba78f20988a3054ea78ab21f   (HEAD)
f62538c841ca54caba78f20988a3054ea78ab21f   (main)
f62538c841ca54caba78f20988a3054ea78ab21f   (lane/android)
$ git rev-parse HEAD:gw/tests/device_stop_button.py main:… lane/android:…
9b06a01f1316d155686815701027022d6beca073   (三处一致)
$ git merge-base --is-ancestor lane/android main ; git merge-base --is-ancestor main lane/android   # rc=0 / rc=0
```
前几次实例的「主仓缺 `_deps_ok_inproc`/`any_of`、主仓态必红①」**已不成立**：`lane==main==HEAD`，修后 blob。

## 2. 逐条定性

### 2.1 产品：**不是**（当堂核对，行号即现值）
Stop 控件与 stop 链路各环一致（沿用并复核 prior 记录）：`ChatScreen.kt` 仅 `overlayWorking` 时显示
Stop / 语义标签 / 点击→`Link.stopTurn`→`GatewayApi` / 无任务文案
`stop_nothing_running`=「Nothing is running in this chat」/ 网关 `POST /api/v1/stop` /
节点回 `stop.ack`。工位态 run `3268` 也**走完了设备全流程**（`ADB force-stop ok` 之后 140s 的设备交互），
未发现产品缺件。**真因不在产品断言层**。

### 2.2 夹具/环境：**是**（两个层）
- **主仓态（~5s `fails=1`，零断言行）**：判据进程在**第一条断言之前**结束。工位态同 blob 能跑到设备
  并进入断言，故差异只在 **root（主仓 vs 工位）**。见 §3 的定位钩子：工位态 4 条 import
  （aiohttp/adapter/devhost）全部 OK、`CONNECT ok / SEND ok / ADB force-stop ok`；主仓态在设备之前结束
  （历史同类：入口在**第一条设备命令**处被结束、无 Python 异常）。**位置 = 设备壳/传输层启动路径**，
  非 `gw/tests` 的断言。
- **工位态（147.3s，断言行红在 cell2/3）**：Stop 控件**不出现**。`tap_desc` 读到的屏是
  **空会话**：`texts=[… 'Message sb-1797006646', 'Unknown — send /model to see', 'sb-node-…', 'unknown']`，
  `descs=['Attach image','Back','Send','Share','打开决策面板']` —— 与历史绿 run `20261211-174738-5e29`
  的屏（`online | deepseek-flash-cloudai | … | Load earlier messages | … | stop probe 1796982461`）
  **明显不同**：绿屏有 seed 消息 + 模型已知，红屏**无 seed 消息 + 模型 Unknown**。
  即：App 没把本门禁 seed 的假节点会话同步出来 ⇒ `Link.isTyping(node,profile)` 不成立 ⇒ Stop 不画。
  这是**夹具/设备态同步**红（gate 的 cell1 只轮询 Stop 控件、不等 seed 消息落地）。

### 2.3 不是「靶掉线」也不是「APK 旧」
```
$ ssh -o BatchMode=yes m1 '…adb devices'
List of devices attached
320525051836	device
emulator-5554	device
$ ops/dev.sh probe m1-avd
ONLINE target=m1-avd host=gavin@m1 serial=emulator-5554 get-state=device
# 同期 release 链冒烟日志（另一消费者）：
#   APK_MATCH [emulator-5554] sha256=d7fb04f7… main=f62538c   ⇒ 靶上包 == main，非 APK_OLD_FOR_MAIN
```
设备在线、adb 认 `emulator-5554`、靶上包对得上 `main`。故 §0 的红**不是**靶不可达、也不是包过期。

## 3. 定位实验（工位态，跑后已还原）
为在**读不到 run 日志**（lane 沙箱不挂 `hlopstate/runs/`，见 §6）时定位，临时在
`gw/tests/device_stop_button.py` 加了几处 `_m817dbg()`（把关键步骤写进工作树内 `_m817_dbg.txt`），
跑 `20261212-003044-3268` 后 `git checkout --` 还原（blob 回 `9b06a01`；`_m817_dbg.txt` 已删）。读数：

```
1797006644.81 exec=/home/user/hermes_space/hermeslink/.venv/bin/python cwd=/data/…/wt/android-9
             POST_BOOT deps_inproc=True VENV_SP='…/hermeslink/.venv/lib/python3.14/site-packages' DEVHOST=None
             IMPORT aiohttp OK / IMPORT adapter OK / IMPORT devhost OK HOST='gavin@m1'
             CONNECT ok / SEND ok / ABOUT_TO_FIRST_ADB / ADB force-stop ok
1797006790.91 MAIN return rc=1        # 无异常，正常跑到 main() 返回 1
```
- 工位态解释器 = `main/.venv/bin/python`（`deps_inproc=True`）⇒ 自举正常；`HOST='gavin@m1'`（`device_host.conf` 兜底值）。
- 进程**没有被外部终止**（对比 prior cleanup 报告的推断）：它跑满 147s、`main()` 正常返回 rc=1。
- **无 Python 异常** ⇒ 红是**断言判定**（cell2 `tapped==tapped` 为假、cell3 无提示），不是崩溃。

## 4. 抖动 / 设备单消费者记账
本节全为**只读**计数（每次都是 `hlops run` 提交被 `device_run_serialized` 拒；不占设备）：

| 时段 | 现象 | 计数 |
|---|---|---|
| 23:22–00:29 | 官方 verify 提交被 `device_run_serialized`（`accept-pump2` 的 `gates` run `20261211-233614-4272` + release 链冒烟扫 `20261211-230544` 连续占设备） | ~111 次拒（poll 25/14/40/32） |
| 23:35:42 | 抓到窗口 → 官方 verify `233542-5880`（排队 21min 后执行，5.0s red） | 1 |
| 00:29:21 | 抓到窗口 → 官方 verify `002916-1c4b`（4.7s red） | 1 |
| 00:30:44 | 抓到窗口 → 工位态 `003044-3268`（147.3s red） | 1 |

- 设备被 **`accept-pump2`（`ops/tools/accept_pump2.py`，2026-12-11 版起把**设备类判据**当收单证据跑）
  与 **release 链冒烟扫** 连续占用；`device_single_consumer.lock` 当堂为
  `sweep:20261211-230544 role=manual`、`single_entry/device.lockd/holder` 为
  `runid=release-20261211-230030` 及后续 accept-pump run。**均属 ops 层**（不在 `gw/tests`、`app`）。

## 5. 改了哪些文件
**未改任何产品代码 / 判据断言 / 阈值。** 本次仅新增本报告：

| 文件 | 说明 |
|---|---|
| `gw/tests/M-817-android-9-20261212-cleanup.md` | 本报告（新增；不在任何判据的断言路径上） |

临时钩子（`_m817dbg`，加在 `device_stop_button.py`）已 `git checkout --` 还原：
`git rev-parse HEAD:gw/tests/device_stop_button.py` = `9b06a01`；`_m817_dbg.txt` 已删；`git status --short` 只见本报告。

## 6. 未验证 / 边界（状态，非故障）
- **主仓态官方绿：未取得。** 官方 verify（story 原文，无 `--root`）连红 2 次（§0），都是 ~5s、
  `fails=1`、零断言行 —— 判据进程在第一条断言前结束。
- **主仓态 5s 红的精确异常读不到**：lane 沙箱只挂 `hermeslink/.git` 与 `hermeslink-infra`，**不挂**
  `/home/user/hermes_space/hlopstate/runs/`；hlopd 也没有取 run 日志正文的端点
  （`GET /runs/<id>` 只回元数据 + `gate_rows`）。故只能用工位态自写文件法定到「工位态能跑到设备、
  红在 Stop 不出现」；主仓态为何在设备前结束，本 attempt 无法给出正文级证据。
- **工位态红（Stop 不出现）的复现次数 = 1**：抓到设备窗口仅 1 次（§4）；未做多次统计。
- 未跑全量扫（红线）；未 `git push`、未并主仓、未重启服务、未发版、未往真实会话发消息；
  未读/打印任何 `*.token` / `*.key` / `*.pem` / `local.properties` / `.env`，未打印网关 env 值。

**BLOCKED：官方 verify 绿本 attempt 未产出。** 分层证据 ——
① **主仓态**：`device_stop_button` 连红 2 次 `fails=1` ~5s、**零断言行**（`233542-5880`/`002916-1c4b`）=
   设备壳/传输层启动层，非产品断言；靶在线、包对得上 main（排除靶掉线/APK 旧）。
② **工位态**：同 blob 能跑满 147s，红在断言 `tapped=missing hasStop=False`（Stop 不出现；屏是**空会话**、
   模型 `Unknown`、无 seed 消息）= **夹具/设备态同步**层。
③ **设备单消费者争用**：~111 次 `device_run_serialized`（accept-pump2 + release 链连续占设备），
   窗口稀少 —— 属 ops 层，不在本单可改路径（`gw/tests`、`app`）。
④ 判据断言/阈值**一字未改**（story 禁改）；未发现可在 `gw/tests`/`app` 内落地的、非放宽式的确定性修点。
已交付：2 条主仓态实测红 + 1 条工位态实测红 + 工位态自写文件定位读数（§3）+ 设备/包在线证据 + 争用记账（§4）。
