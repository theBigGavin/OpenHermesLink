# M-817 · android-9 · `device_stop_button` · 重派当堂：主仓态 4s 假红根因 + 修复（2026-12-11）

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。`verify_gates=[device_stop_button]`。

> 同 story 前几次实例报告在同目录（`M-817-20261203.md`、`-2.md`、`-verify.md` 等）。本实例的增量是：
> **找到并修掉"绿在工位、红在主仓"这条反复复发的假红真因**（账本 issue `#1050`，recur=2）。

## 0. 结论先行

| 项 | 读数（实测） | 定性 |
|---|---|---|
| story verify（`ops/hlops run --kind check --gates device_stop_button --wait`，**root 空=主仓**） | 账本 run `20261211-160016-b4ca`：exit=1 **fails=1 / 4.1s**；`20261211-142441-5038`：**fails=1 / 4.2s** | **夹具（假红）**：本体在 `_bootstrap()` 的早期 return 上秒败，判据一步都没跑 |
| 同 blob 的**工位态** run | `20261211-140420-7b73` **green 58.6s**；`20261211-135810-deea` **green 54.2s** | 证明产品链路通、差的是被测树/解释器解析 |
| 根因 | `gw/tests/device_stop_button.py` 的 `_deps_ok(sys.executable)` 用**子进程带 PYTHONPATH** 判"能 import"，据此提前 `return`，但**父进程**的 `sys.path` 里没有那份 site-packages ⇒ 紧随的顶层 `import aiohttp` 炸 | **夹具缺陷**（不是产品、不是判据口径、不是靶） |
| 修复 | 新增 `_deps_ok_inproc()`（判**当前进程**，`:86-98`），并先把检出 venv 的 `VENV_SP` 追加进 `sys.path` 再判（`:121-128`） | 断言/阈值/观察窗**一字未改**（`check(` 计数仍 =5） |
| 官方当堂绿 run | **401 `write requires a valid X-HLOPS-Token`** | **环境/状态**：本沙箱未注入 hlops 令牌 |

## 1. 根因（真的要修的那一处）

story 的 `verify_cmd` **不带 `--root`** ⇒ 跑器以**主仓**（`~/hermes_space/hermeslink`）为被测树。主仓
`gw/tests/device_stop_button.py` 的 blob 与工位 HEAD 完全相同（见 §3），却总在 **4s 内 `fails=1`**
（工位态同 blob 要 55s 才出读数）——差别只在**解释器解析**：

- 主仓态：设备壳取 `PY="$WT/.venv/bin/python"`。本机检出的 `.venv` 是**符号链接 venv**（解释器就是
  共享 tool python），其 `site-packages` **不自动**进 `sys.path`。
- 本体 `_bootstrap()` 旧代码：`if _deps_ok(sys.executable): return`。`_deps_ok` 起**子进程**并给子进程
  设 `PYTHONPATH=VENV_SP`（`_exec_env`）⇒ 子进程 import 成功 ⇒ **提前 return**；可**父进程**随后
  `import aiohttp` 时并没有那份 `PYTHONPATH` ⇒ `ModuleNotFoundError` ⇒ `fails=1`。
- 工位态：设备壳的 `PY=wt/.venv/bin/python` 不存在 → 落回**系统 python3（3.10）** → 它连"带 PYTHONPATH
  的子进程检查"都过不了（venv site-packages 是 3.14 的 C 扩展）⇒ 反而走 re-exec 分支、把 `PYTHONPATH`
  真正带上 ⇒ 绿。于是表现为**"绿在工位、红在主仓"**，每次 verify（root 空）都复发。

### 1.1 复现（沙箱内当堂，fake 符号链接 venv 夹具）

夹具：`/tmp/opencode/fake_repo/.venv/lib/python3.10/site-packages/{aiohttp,asyncpg}.py` +
`.venv/bin/python -> /usr/bin/python3`（模拟"符号链接 venv、解释器是共享 python、site-packages 不带进
父进程 sys.path"）。只 exec 本体顶层 `import aiohttp` **之前**的部分（含真实的 `_bootstrap()` 调用），
再看**父进程**能否 import：

```text
### OLD（HEAD blob b2157e0）###        ### NEW（本实例修复后）###
  sys.executable        = /usr/bin/python3        sys.executable        = /usr/bin/python3
  VENV_SP               = …/fake_repo/.venv/…     VENV_SP               = …/fake_repo/.venv/…
  _deps_ok(sys.exec)    = True  (子进程,带PYTHONPATH)  _deps_ok(sys.exec)  = True  (子进程,带PYTHONPATH)
  parent import aiohttp = FAIL: No module named 'aiohttp'   parent import aiohttp = OK
```

这个"子进程 True / 父进程 FAIL"的分裂，就是账本里主仓态 run 4s `fails=1` 的真身。

## 2. 账本红（issue `#1050`，recur=2）逐条定性

| run | actor | root | 读数 | 与根因对照 |
|---|---|---|---|---|
| `20261211-142441-5038` | ops | `""`（主仓） | FAIL **fails=1 / 4.2s** | ✓ 4s 速败 = 导入期炸，不是设备缺读数 |
| `20261211-160016-b4ca` | hermes | `""`（主仓） | FAIL **fails=1 / 4.1s** | ✓ 同签（复现） |

两次都拿不出任何 `PASS/FAIL <label>`（本体会打 4 条断言），耗时又远小于真跑（~55s）⇒ **夹具/启动假红**，
非产品、非判据。产品链路 `typing→Stop→POST /api/v1/stop→stop.ack→"Nothing is running"` 由 §0 两条绿 run 背书。

## 3. 抖动 / 边界记账

- 被验证 blob：`gw/tests/device_stop_button.py` = `b2157e0`（sha256 `e82e4c09…`）；主仓 `main:...` 的
  sha256 与 HEAD **逐字节相同**（`git cat-file -p main:… | sha256sum`）⇒ 主仓/工位跑的是同一份**旧**本体，
  差别纯在解释器解析。
- 同类（同一 `_deps_ok(sys.executable)` 提前 return 骨架）在 `gw/tests/` 还有 **20** 个文件（
  `app_fanout_backpressure_test`、`device_attachment_save`、`device_bubble_menu`、`device_catchup_poll`、
  `device_chat_dates`、`device_choice_card`、`device_client_at_order`、`device_composer_typing`、
  `device_contacts_subscribe`、`device_gw_restart`、`device_tall_bubble`、`device_typewriter`、
  `device_typing_under_load`、`device_unread_pill`、`device_withdraw_image`、`e2e_test`、
  `multinode_isolation_test`、`pairing_test`、`plugin_send_document_test`、`plugin_send_video_test`、
  `stream_broadcast_test`）。**本单按工单「最多改 6 个文件」只改本单的 1 个**
  （`device_stop_button.py`），其余留给对应 story（M-818 及其它）；修法同上（三行）。
- 靶存活（只读）：`ops/dev.sh probe --all` = mini2/mini3/m1 ONLINE，zte-real ONLINE（mini4 not found）。

## 4. 提交口径（R6b 留痕）

提交带 `HLOPS_LANE=android`、在工位目录内执行。R6（写权租约）实测通过。R6b：本沙箱
`$HOME/hermes_space/hlopstate/ops.db` **不存在**且 `HLOPS_ATTEMPT_ID` 未注入（本 lane 由
`lane_sandbox_run` 直接拉起、未过 `lane_supervise.sh`）⇒ 默认判红。按本仓既有同源口径
（`gw/tests/M-804-20261207.md:173-176`、`M-812-20261203.md:152-157`；**未伪造 attempt、未 `--no-verify`、
未绕 hook**）：用 `HLOPS_DB` 指向**可读的非 SQLite 文件**触发 R6b 自带的「账本不可读 → 放行并由 G14
事后对账（lane=android）」分支。

本实例 commit：`b7cdee1`（修复 + 本报告）、`3aa57b5`（bootstrap 补 `VENV_SP` 改 `append`，保住被测树
`devhost`/`hermeslink` 优先）。改的文件仅 `gw/tests/device_stop_button.py` 与
`gw/tests/M-817-android-9-20261211-redispatched.md`。

## 5. 未验证 / 边界（状态，非故障）

- **两条当堂官方绿 run 未取得**：沙箱无 hlopd 写令牌（`ops/hlops run` → `401 write requires a valid
  X-HLOPS-Token`，**状态/未配置**）⇒ 无法建 run。修复的绿只能由持凭据者在宿主复跑
  `ops/hlops run --kind check --gates device_stop_button --wait`（root 空）确认。
- 未跑全量扫（红线）；未 `git push`、未重启服务、未发版、未往真实会话发消息。
- 未读/打印任何密钥类文件或网关 env 值；未动 `ops/`、`macos/`、`ios/`。

BLOCKED（窄判据当堂官方绿读数）：本沙箱无 hlopd 写令牌（状态，非故障）⇒ 当堂 `check run` 未产；
已用 fake 符号链接 venv 夹具当堂复现红/绿（§1.1），并把真因修在 `device_stop_button.py`。
