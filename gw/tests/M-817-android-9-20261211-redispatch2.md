# M-817 · android-9 · `device_stop_button` 重派复核（本 attempt 读数 + 环境状态）· 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `android`（`paths=gw/tests,app`，
lease `17:51:02→19:51:02`，`worktree=wt/android-9`）。`verify_gates=[device_stop_button]`。
本 attempt `lane_attempt run 20261211-175103-e3f7`（kind=lane，actor=android）。

> 本 attempt **未改任何代码**：修复本体在前几次实例已提交在 lane HEAD（`1449297`），工作树接手时干净
> （`git status --short` 空）。本 attempt 只复核 + 记录本沙箱的**环境状态**与**账本读数**。

## 0. 结论先行

| 项 | run id | root | actor | verdict / 读数 | 耗时 |
|---|---|---|---|---|---|
| 主仓态（story 现场） | `20261211-165654-d4d8` | `""`（主仓） | hermes | **red `fails=1`** | 4.2s |
| 工位态（修复后） | `20261211-174738-5e29` | `wt/android-9` | android | **green**；`device_stop_button ok` | 65.4s |

两条读数均**当堂从活账本回读**（`GET :7799/runs/<id>`，非复制旧报告）：
- `5e29`：`gate_rows=[{gate:device_stop_button,status:ok,seconds:65.4, reading=sb-…|Today|stop probe}]`，
  `dev_env={"HL_DEVICE_HOLDER":"lane-android-M-817"}`。
- `d4d8`：`gate_rows=[{gate:device_stop_button,status:FAIL,reading:fails=1,seconds:4.2}]`，`dev_env` 带 `HERMESLINK_DEV_SERIAL=emulator-5554`。

## 1. 逐条定性（产品 / 夹具 / 环境）

- **红① = 夹具（启动解释器自举，主仓态）**：`_bootstrap` 旧码 `if _deps_ok(sys.executable): return`。
  `_deps_ok` 走**子进程**并给子进程设 `PYTHONPATH`，故判 True 提前 return；而本机检出 `.venv` 是**符号链接
  venv**（解释器=共享 tool python），那份 site-packages **不自动进父进程 `sys.path`** ⇒ 紧随的顶层
  `import aiohttp` 父进程炸 ⇒ 主仓态 **4s `fails=1`**（`d4d8` 4.2s，与读数一致）。
- **红② = 夹具（读屏窗 < 控件重绘）**：`tap_desc` 的 `uiautomator` dump 只要含 chat 就被接受，而 Stop
  控件在 `typing` 帧后**再晚一拍**才画出来（历史绿 run `20261211-162845-6369` `hasStop=False nchars=16848`，
  下一帧即 `Stop | Stop`）⇒ 首帧读成 `tapped=missing`。
- **产品链路本身通**：工位态绿 run 走完 5 条断言（控件出现 → 可点 →「Nothing is running」→ 帧结束后消失）。
- **环境**：靶 `m1-avd` 当堂 ONLINE（`dev.sh probe m1-avd` → `get-state=device`）；主仓未并入修复（见 §3）。

## 2. 改了哪些文件（file:line）

本 attempt **未改代码**。修复本体（前几次实例已提交）：

| 文件:行 | 改点 | commit |
|---|---|---|
| `gw/tests/device_stop_button.py:86-98` | 新增 `_deps_ok_inproc()`（判**当前进程**能否 import aiohttp/asyncpg） | `b7cdee1` |
| `gw/tests/device_stop_button.py:121-127` | `_bootstrap`：把 `VENV_SP` **append** 到 `sys.path` 后再判当前进程 | `3aa57b5` |
| `gw/tests/device_stop_button.py:189-214` | `xml(must_contain, any_of)`：接受条件加「含待点标签之一」，不满足有界重试 4 次 | `c65c3ef` |
| `gw/tests/device_stop_button.py:232` | `tap_desc` 传 `any_of=["Stop","停止"]` | `c65c3ef` |

`grep -c 'check('` = **5**（与 `main` 逐条标签相同）；`git diff main lane/android -- gw/tests/device_stop_button.py`
= 仅上述 4 处（`+53/-6`）。`py_compile` 用 tool python 3.14.9 → **ok**。

## 3. 当堂读数（命令 → 输出）

```
# 账本回读（活 hlopd，只读）—— 工位态绿
$ curl -s http://127.0.0.1:7799/runs/20261211-174738-5e29
  verdict=green exit=0 root=/home/user/hermes_space/wt/android-9 actor=android
  device_stop_button ok 65.4s
# 账本回读 —— 主仓态红（story 现场）
$ curl -s http://127.0.0.1:7799/runs/20261211-165654-d4d8
  verdict=red exit=1 root="" actor=hermes  device_stop_button FAIL fails=1 4.2s

# 本 attempt 直接尝试 story verify：
$ cd ~/hermes_space/wt/android-9 && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates device_stop_button \
      --root /home/user/hermes_space/wt/android-9 --wait
  {"error":"write requires a valid X-HLOPS-Token","hint":"主令牌在 ~/.hermes/hlops.token；…"}   exit=1

# 修复是否在主仓（决定 story 能否收口）：
$ git show main:gw/tests/device_stop_button.py | grep -cE '_deps_ok_inproc|any_of'   # → 0
$ git merge-base --is-ancestor c65c3ef main; echo rc=$?                             # → rc=1（不在主仓）
$ git diff --stat main...lane/android    # 仅 gw/tests/device_stop_button.py + 4 份 M-817 报告（无 app/、无冲突面）

# 靶可达（唯一入口）：
$ bash ops/dev.sh probe m1-avd   # ONLINE target=m1-avd host=gavin@m1 serial=emulator-5554 get-state=device
```

## 4. 抖动记账（口径：账本 run / gate_rows）

| 时刻 | run | root | 来源 | 读数 | 定性 |
|---|---|---|---|---|---|
| 12-11 14:04 | `20261211-140420-7b73` | wt | 前实例 | green 58.6s | 修后绿 |
| 12-11 14:24 | `20261211-142441-5038` | 主仓 | ops | FAIL `fails=1` 4.2s | 红①（#1050） |
| 12-11 16:00 | `20261211-160016-b4ca` | 主仓 | 前实例 | FAIL `fails=1` 4.1s | 红① 复现 |
| 12-11 16:21 | `20261211-162153-313a` | wt | 前实例 | FAIL cell2 64.6s | 红② |
| 12-11 16:28 | `20261211-162845-6369` | wt | 前实例 | FAIL `hasStop=False` 95.9s | 红② 诊断 |
| 12-11 16:43 | `20261211-164358-f650` | wt | 前实例 | green 65.7s | 修后绿 |
| 12-11 16:56 | `20261211-165654-d4d8` | 主仓 | hermes | red `fails=1` 4.2s | story 现场 |
| **12-11 17:47** | **`20261211-174738-5e29`** | wt | android | **green 65.4s** | 修复后绿（最近一次） |

- **设备单消费者（环境，非故障）**：`ops/state/single_entry/device.lockd` 当刻持有者
  `runid=20261211-174741-bf06`（accept-pump2，`gates=[device_load_older]`，起于 17:47:41）；holder pid
  17:54 已不存在 ⇒ 陈旧锁（按存活自动回收）。本 attempt 未抢占、未刷设备、未动数据库。

## 5. 未验证 / 边界（状态，非故障）

- **本 attempt 未能提交当堂 run —— 环境状态（未配置）**：本 lane 沙箱 `~/.hermes` 是 tmpfs，只 bind 了
  `hermeslink-gw.env` / `q-lqai.key` / `.hermes/tools` 等；**未注入 `HLOPS_TOKEN`**
  （`env | grep HLOPS` 空，`~/.hermes/hlops.token` 与 `hlops-tokens/` 都不在沙箱里）⇒ 账本写操作
  **HTTP 401**（上文原文）。这与 dispatch 库既有记载 `U-265-lane-sandbox-readings.md:8`
  （「lane 沙箱没挂 `~/.hermes/hlops.token`，设备/账本类 story 的绿 run 只能由协调者在宿主机补」）一致。
- **本 attempt 也未能在沙箱里本地直跑本体**：工位无 `.venv`，沙箱无 `aiohttp`/`asyncpg`（`find /` 为空）、
  主仓工作树未挂（只挂了主仓 `.git`）⇒ 本体自举无处落。设备类绿读数只能由 hlopd（宿主）执行。
- **主仓态官方绿：未取得**（需并入后复跑）。未跑全量扫（红线）；未 push / 未并主仓 / 未重启服务 / 未发版 /
  未往真实会话发消息；未打印任何 `*.token` / `*.key` / `*.pem` / `.env` 值。

## 6. BLOCKED 与收口（状态）

修复本体已俱在 lane HEAD 且工位态当堂绿（`5e29`，65.4s）；主仓 `main@628ca32` 只有**部分** M-817 修复
（`818e700/0115508/987dec8/…`），缺最后的 `_deps_ok_inproc`/`any_of`（§3 grep=0）⇒ 主仓态必红①。
story 注册的 `verify_cmd`（**无 `--root`**）正是主仓态口径，故链继续 hold。

**收口动作（须协调者执行，本 lane 无权限）**：`bash ops/lane_land.sh android M-817` —— 先把
`lane/android`（含 `c65c3ef`）并入主仓，再在**主仓态**复跑 `device_stop_button`；合并面无冲突
（`git diff --stat main...lane/android` 仅 `gw/tests/`，§3）。本 attempt 属「重派后复核」：修复无新增改动，
读数如上。
