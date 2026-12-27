# M-817 · android-9 · `device_stop_button` · 重派当堂（第三次）：修复本体已验证，官方 verify 卡在「主仓未并入」· 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `3779469b5987`
（`paths=gw/tests, app`，`worktree=wt/android-9`，到期 18:55）。`verify_gates=[device_stop_button]`。

> 本实例不是重造修复：修复本体（`any_of` 读屏窗 + `_deps_ok_inproc` 解释器自举）已由同工位前两次
> 实例提交在 lane HEAD。本次增量：① 当堂实测**官方 verify 命令在本沙箱不可用**（无令牌，状态非故障）；
> ② 补上前次报告唯一 `未验证` 的那条路径——**主仓态解释器自举**——的本地夹具读数（旧 blob 父进程 import
> 炸 / 新 blob OK）；③ 复核「断言未放宽」。

## 0. 结论先行（全部实测）

| 项 | 读数 | 性质 |
|---|---|---|
| 官方 verify（story 原命令，root 空=主仓） | `ops/hlops run --kind check --gates device_stop_button --wait` → `{"error":"write requires a valid X-HLOPS-Token"}` | **状态**：本沙箱未注入 hlops 令牌（非故障） |
| 主仓是否含修复 | `git merge-base --is-ancestor c65c3ef main` → **NO**；`git show main:gw/tests/device_stop_button.py \| grep -c any_of` = **0** | **状态**：修复只在 `lane/android`，未落主仓 |
| 断言未放宽 | `grep -c 'check(' gw/tests/device_stop_button.py` = **5**（与 `main` 同）；5 条 `check("<label>")` 标签**逐一相同** | 实测 |
| 工位口径绿（前两次实例当堂） | run `20261211-164358-f650` **green 65.7s**；另 `20261211-140420-7b73` / `20261211-135810-deea` 亦绿 | 实测（账本） |
| 解释器修复路径（本次新证，主仓态口径） | fake 符号链接 venv：**OLD**（`main` blob）父进程 `import aiohttp` **FAIL**；**NEW**（lane blob）**OK** | 实测（本地夹具） |
| 官方 verify 在途（他人提交，root 空） | run `20261211-165654-d4d8`（actor=hermes）17:09 仍在 `running`、0 行读数——排在设备锁后 | 状态 |

## 1. 逐条定性（产品 / 夹具 / 环境）

- **红① = 夹具（启动解释器自举）**：`_bootstrap()` 旧码 `if _deps_ok(sys.executable): return` ——
  `_deps_ok` 走**子进程**并给子进程设 `PYTHONPATH=VENV_SP`，故判 True 提前 return；而本机检出的
  `.venv` 是**符号链接 venv**（解释器=共享 tool python），那份 site-packages **不自动进父进程
  `sys.path`** ⇒ 紧随的顶层 `import aiohttp` 在父进程炸 ⇒ 主仓态每次 verify 4s `fails=1`（账本
  `20261211-142441-5038` / `20261211-160016-b4ca`）。**修**：新增 `_deps_ok_inproc()` 判**当前进程**，
  先把 `VENV_SP` `append` 进 `sys.path` 再判（`gw/tests/device_stop_button.py:86-98,121-128`）。
- **红② = 夹具（读屏窗 < 控件重绘）**：`tap_desc` 的 `uiautomator` dump 只要含 chat（`PROFILE`）就被接受，
  而 Stop 控件在 `typing` 帧后**再晚一拍**才画出来 ⇒ dump `hasStop=False` 读成 `tapped=missing`
  （账本 `20261211-162845-6369`：`nchars=16848 hasStop=False`，而下一帧 `screen_text` 已是 `Stop | Stop`）。
  **修**：`xml()` 增 `any_of`（须同时含 `PROFILE` 与待点标签之一，否则有界重试 4 次），`tap_desc` 传
  `any_of=["Stop","停止"]`（同文件 `:189-214,230-232`）。**非放宽**：控件始终不出现 → 4 次后仍 `missing` → 仍红。
- **剩余 hold = 集成态**：主仓（`628ca32`）仍是旧 blob ⇒ 链的冒烟扫（主仓态）读红。**非产品缺陷、
  非夹具、非靶掉线**——是「lane 已交货、主仓未并入」。收口须 `ops/lane_land.sh android M-817`（协调者）。

## 2. 改了哪些文件（均前两次实例已提交，本次未再改本体）

| 文件 | 改点 | commit |
|---|---|---|
| `gw/tests/device_stop_button.py:86-98` | 新增 `_deps_ok_inproc()`（判当前进程能否 import aiohttp/asyncpg） | `b7cdee1` |
| `gw/tests/device_stop_button.py:121-128` | `_bootstrap`：`append` `VENV_SP` 到 `sys.path` 后再判当前进程 | `3aa57b5` |
| `gw/tests/device_stop_button.py:189-214` | `xml(must_contain, any_of)`：接受条件加「含待点标签之一」，有界重试 | `c65c3ef` |
| `gw/tests/device_stop_button.py:230-232` | `tap_desc` 传 `any_of=["Stop","停止"]` | `c65c3ef` |

HEAD = `c65c3ef`（lane/android）。本体 `py_compile` 在 `/usr/bin/python3`(3.10) 与 tool python(3.14.9) 均 rc=0。

## 3. 本次当堂读数（命令 → 输出）

```
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android ./ops/hlops run --kind check --gates device_stop_button --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}

$ git -C ~/hermes_space/wt/android-9 merge-base --is-ancestor c65c3ef main; echo rc=$?
rc=1                      # 修复不在主仓
$ git show main:gw/tests/device_stop_button.py | grep -c any_of
0
$ git show lane/android:gw/tests/device_stop_button.py | grep -c any_of
5

# 主仓态解释器自举——本地夹具（fake 符号链接 venv：.venv/bin/python -> tool python 3.14.9，
#   .venv/lib/python3.14/site-packages/{aiohttp,asyncpg}.py 为纯 python 桩；exec 本体顶层到 import aiohttp 之前）
### OLD（main:628ca32）###   VENV_SP=…/.venv/lib/python3.14/site-packages  sys.executable=<tool py>
                            PARENT_IMPORT=FAIL: No module named 'aiohttp'
### NEW（lane:c65c3ef）###    VENV_SP=…/.venv/lib/python3.14/site-packages  sys.executable=<tool py>
                            PARENT_IMPORT=OK aiohttp=dummy-aiohttp asyncpg=dummy-asyncpg
```

## 4. 抖动记账（口径：账本 run / `GET :7799/runs/<id>`）

| 时刻 | run | root | 读数 | 定性 |
|---|---|---|---|---|
| 12-11 13:51 | `20261211-135126-e544` | wt | `tapped=missing` | 红②（tap 只认 content-desc） |
| 12-11 14:04 | `20261211-140420-7b73` | wt | **green 58.6s** | 修后绿（前实例） |
| 12-11 14:24 | `20261211-142441-5038` | 主仓 | FAIL `fails=1` 4.2s | 红①（#1050 开单） |
| 12-11 16:00 | `20261211-160016-b4ca` | 主仓 | FAIL `fails=1` 4.1s | 红① 复现 |
| 12-11 16:21 | `20261211-162153-313a` | wt | FAIL cell2 64.6s | 红② |
| 12-11 16:28 | `20261211-162845-6369` | wt | FAIL `hasStop=False` 95.9s | 红② 诊断 |
| 12-11 16:43 | `20261211-164358-f650` | wt | **green 65.7s** | 修后绿（前实例） |
| 12-11 16:56 | `20261211-165654-d4d8` | 主仓 | running（≠我提交） | 主仓态官方 verify 在途，排设备锁后 |

## 5. 未验证 / 边界（状态，非故障）

- **主仓态官方 verify 的当堂绿：未取得。** story verify 不带 `--root` ⇒ 主仓；主仓（`628ca32`）不含
  修复 ⇒ 必红①。收口须协调者 `ops/lane_land.sh android M-817`（并主仓→主仓态复跑）。**本 lane 未
  `git push`、未并主仓、未重启服务、未发版、未往真实会话发消息。**
- **本沙箱不能提交 run**：bwrap 挂载表里无 `~/.hermes/hlops.token`、环境无 `HLOPS_TOKEN`（`oc-lane`
  直起，非 `lane_supervise.sh`）⇒ 一切 `hlops run` 401。故本 lane 只能本地复现/取证，官方 run 由持令牌者出。
- **BLOCKED**: 官方 verify 的主仓态绿读数——需 `ops/lane_land.sh android M-817` 先把 `lane/android`
  （`c65c3ef`）并入主仓；本 lane 无并主仓权限。已交付：修复本体（lane HEAD）+ 其解释器路线的本地夹具读数。
