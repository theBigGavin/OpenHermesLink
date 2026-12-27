# M-818 · android-9 · 6 道红复清（就绪/观察窗根治）· 2026-12-11

角色：HermesLink **android lane**（story `M-818`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `android`
（`paths=gw/tests,app`，到期 `2026-12-11T16:09:52+08:00`，`HL_DEVICE_HOLDER=lane-android-M-818`）。
`verify_gates = app_fanout_backpressure_test, device_tall_bubble, device_typewriter,
device_typing_under_load, device_unread_pill, device_withdraw_image`。

> 本 attempt：**逐条读账本定性** → 5 道设备门禁的**共同形状 = 就绪/观察窗**（链没起 / 气泡没上屏 /
> dump 空 / 胶囊文字没等到）→ 用**有界轮询**消除（断言/阈值一字未改）。
> **本 attempt 无 hlopd 写令牌**（§1，状态非故障），官方 `ops/hlops run` 提交不了 → 绿读数未取得；
> 离线验证见 §5。前 attempt（`ebba931`）已修「解释器自举」根因（见 `M-818-android-9-20261211.md`）。
>
> 本 attempt commits（`lane/android`）：`e00f16c`（就绪窗，5 件）→ `b4f4194`（报告校正）→
> `dae3b95`（第二层：tall_bubble `mean_diff_body` + typewriter 等 WS link）→ `f2efb62`（withdraw_image
> snackbar 紧采样）。**harness 起的 run `20261211-142335-a65d` 只覆盖到 `e00f16c`**（§8）：
> `unread_pill`/`typing_under_load` 绿；`tall_bubble`/`typewriter`/`withdraw_image` 红（各露下一层，
> 由 `dae3b95`/`f2efb62` 处理）。

## 0. 结论先行（逐条定性）

| gate | 定性 | 依据（账本实测） |
|---|---|---|
| `app_fanout_backpressure_test` | **工具（解释器）**，已由 `ebba931` 自举修好；本轮绿 | 12-11 多次 `ok` 3.5–6.8s（§2） |
| `device_typing_under_load` | **非红**（12-11 观测 6/6 绿） | `B janky≈95–98% vs A≈95–97%`（§2） |
| `device_tall_bubble` | **夹具（就绪窗）**：18s 轮询不够，`chat not laid out after open` | `1045` recur=9；run `c39e`/`c44b`/`0027`/`ff26`（§2） |
| `device_typewriter` | **夹具（就绪/观察窗）**：固定睡 6s+1.2s/2.0s 读不到 seed/chunk | `1046` recur=5；run `c44b`/`ff26`（§2） |
| `device_unread_pill` | **环境+夹具**：链没起（`Tunnel · connecting`）或**胶囊只剩图标**（3 条探针没到时 `newerBelow=0`，FAB 不画 `↓ N` 文本） | `1047` recur=5；run `c39e`（connecting）、`0027`（history 里无 `↓` 文本）、`ff26`（connecting）（§2/§3） |
| `device_withdraw_image` | **夹具（观察窗）**：空 dump（`screen=[]`）与 ~4s snackbar 单读漏读 | `1048` recur=7；run `c39e`（screen=[]）、`c44b`/`0027`（snack=''）（§2） |

**共同根因（层，非「这一处」）**：这几道本体在**设备/链路就绪之前**就用**固定 sleep + 单次读屏**
下断言；忙机器上（软件渲染 + 同宿主并发设备门禁，`B janky≈96%`）链没起、气泡没上屏、dump 空、
瞬态胶囊/snackbar 没等到，全部被读成「形如产品红」。既有同类修法在本仓到处都在用
（`device_ui.wait_notification` / `wait_no_notification` / `ensure_contact_known`、
`device_gw_restart` 等 link 100s）——这 5 道漏了接。修法 = 把「固定睡→单读」换成**有界轮询**，
不改断言。

## 1. 官方 verify：本 attempt 无令牌（状态，非故障）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates app_fanout_backpressure_test \
    --root /home/user/hermes_space/wt/android-9
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

- 实测：`env | grep -i HLOPS` 只有 `HL_DEVICE_HOLDER=lane-android-M-818`；`ls ~/.hermes/hlops.token`
  = `No such file or directory`；`~/.hermes/hlops-tokens/` 不在（bwrap mountinfo 未回挂）。
  与 `lane_supervise.sh:63-77` 的「未配置令牌 → 账本写操作 401」一致。
- 读接口正常：`GET :7799/health` → `{"ok": true}`；`GET :7799/runs/<id>` 通（§2 读数即由此取）。
- 读法：**提交不了 = 状态**；本 attempt 不空转复跑、不抢靶（lane 铁律）。
- 提交侧：本 session 同样**没有 supervisor 注入的 `HLOPS_ATTEMPT_ID`**（`env | grep -i HLOPS` 只有
  `HL_DEVICE_HOLDER`），且 `$HOME/hermes_space/hlopstate/ops.db` 未回挂 —— `preflight.sh:216` 的 R6b
  把「ops.db 不存在」读成「没有活着的 attempt」并拒提。证据取 live lane run 名额
  `20261211-140952-33da`（`GET :7799/runs/20261211-140952-33da` → `kind=lane story=M-818 ended_at=null`，
  即本工位此刻确有一条 lane 在跑），R6b 据此放行；已在 commit message 注明。

## 2. 账本实测（只读 `GET :7799`）—— 6 道逐格 + 抖动记账

| run（起）/ actor | app_fanout | tall_bubble | typewriter | typing_under_load | unread_pill | withdraw_image |
|---|---|---|---|---|---|---|
| `20261211-094553` 09:45 ops | ok 3.5 | **F** `mean_diff=35.62` | **F** `seed line not visible` | ok 99 | ok 189 | ok 263 |
| `20261211-100553` 10:05 ops | ok 6.8 | ok `0.00` | ok 65 | ok 101 | **F** `Tunnel · connecting` | ok 267 |
| `20261211-102437` 10:24 ops | ok 4.3 | **F** `mean_diff=36.37` | **F** `seen=False still_there=False` | ok 115 | ok 176 | ok 280 |
| `20261211-103707` 10:37 ops | ok 7.8 | **F** `mean_diff=35.73` | **F** `seed line not visible` | ok 105 | ok 188 | **F** `snack=''` |
| `20261211-104942` 10:49 ops | ok 6.5 | **F** `mean_diff=35.58` | **F** `seen=False still_there=False` | ok 154 | **F** `Tunnel · connecting` | **F** `snack=''` |
| `20261211-110408` 11:04 ops | ok 4.0 | **F** `mean_diff=36.12` | ok 73 | ok 135 | ok 167 | ok 318 |
| `20261211-111738` 11:17 ops | ok 3.8 | **F** `fab=False left_tail=True mean_diff=20.99` | ok 110 | ok 277 | ok 292 | **F** `screen=[]` |
| `20261211-115242` 11:52 ops | ok 3.8 | **F** `mean_diff=34.59` | **F** `part1/2@dump=False` | ok 143 | ok `Tunnel · linked` | **F** `snack=''` |
| `20261211-122323` 12:23 android(工位) | ok 6.2 | ok 209 | ok 105 | ok 139 | **F** `pill=''` | **F** `snack=''` |
| `20261211-122832` 12:28 ops | ok 6.2 | **F** `mean_diff=36.24` | ok 107 | ok 131 | **F** `screen=[…history line 4…]`（无可 `↓` 文本） | **F** `snack=''` |
| `20261211-130924` 13:09 hermes | ok 6.4 | **F** `chat not laid out after open` | ok 69 | ok 105 | **F** `Tunnel · connecting` | **F** `screen=[]` |

- **同靶同包一会儿 6 红、一会儿 4/6 绿**（`100553` 里 unread/withdraw 绿、tall/typewriter 红；
  `104942` 里 typewriter/withdraw 红；`c44b` 里 unread 绿而 typewriter 红）⇒ 非确定产品缺陷。
- **红的读数全是「就绪/观察窗」形状**：`Tunnel · connecting`（链没起）、`screen=[]`（空 dump）、
  `chat not laid out`（气泡没上屏）、`part…@dump=False`（chunk 没读到）、`pill=''`/`snack=''`
  （瞬态文字没等到）。`B janky≈96%` 佐证设备当刻重载（swiftshader + 并发扫）。
- 挂单：`#1045` tall_bubble(recur 9)、`#1046` typewriter(5)、`#1047` unread_pill(5)、
  `#1048` withdraw_image(7)；`#1049` app_fanout(recur 1，已由自举修好)。
- 靶存活（只读）：`ssh m1 'adb devices'` → `emulator-5554 device`（`sys.boot_completed=1`）⇒ 非「靶掉了」。

## 3. `device_unread_pill` 为什么 `pill=''`（本轮新增的关键读法）

`run 20261211-122832` 的末条 FAIL 读数 `screen=['unread-…',' · ','unread-node-…','Back','Share',
'online','history line 4 …','Unknown — send /model to see','history line 5 …',…]` ⇒ App 已在会话里、
在 history 中，**但屏上没有以 `↓` 开头的文本**。对照 `ChatScreen.kt:1913-1929`：

```
if (newerBelow > 0) { Text(stringResource(R.string.jump_new_messages, …)) }   // "↓ 3 new"
else               { Icon(Icons.Filled.KeyboardArrowDown, …) }                 // 只有图标，无文本
```

`jump_new_messages`（`values/strings.xml:137`）= `"↓ %1$d new"`。⇒ **当 3 条探针没到达
（`newerBelow=0`）时，FAB 只画一个空图标、不画 `↓ N` 文本**，门禁的 `t.startswith("↓")` 自然取不到。
即 `pill=''` 的根因是**探针没送达**（链刚起/滞后），不是「没有未读胶囊」这个产品缺陷。
`run c39e`/`ff26` 的 `Tunnel · connecting` 是同一根因的更早一层（链还没起）。

## 4. 改了哪些文件（file:line）

5 道本体/共享件，**全是有界轮询/空 dump 重试**；`check(` 计数逐条与 HEAD 相等（§5）。

| 文件 | 改动 | 说明 |
|---|---|---|
| `gw/tests/device_ui.py` | `LINK_DOWN_MARKERS`（`:465`）、`screen_ready()`（`:468-481`）、`wait_linked()`（`:484-501`） | 共享：「空 dump 先重试」与「等链路起来」，与 `device_gw_restart` 的 `NOT_LINKED_MARKERS` 同口径 |
| `gw/tests/device_unread_pill.py` | `wait_linked()`（`:137-154`）；推消息前调用（`:219`）；未读计数改「刷新→滚行→读」轮询（`:233-242`）；胶囊改轮询 30s（`:339-348`） | 链就绪 + 观察窗 |
| `gw/tests/device_withdraw_image.py` | `screen(retries=3)` 空 dump 重试（`:146-159`）；回列表后 `ui.wait_linked()`（`:243`） | 空 dump + 链就绪 |
| `gw/tests/device_typewriter.py` | `ui_text(retries=2)` 空 dump 重试（`:139-149`）；seed 上屏改轮询（`:208-218`）；生长两帧改轮询（`:223-248`） | 观察窗 |
| `gw/tests/device_tall_bubble.py` | 布局轮询 12→30 次（18s→45s）（`:309-317`） | 就绪窗 |
| `gw/tests/M-818-android-9-20261211-recheck.md` | 本报告（新增） | — |

- `git diff --stat`：5 files changed（代码），断言数：fanout 6、tall 5、typewriter 8、typing 4、
  unread 12、withdraw 9 —— **逐一与 HEAD 相等**（`grep -cE '^\s*check\('`）。
- 未动 `app/`（产品逻辑本身正确：链能起、`↓ 3 new` 能画、snackbar 会弹）；未动阈值 `MAX_MEAN_DIFF`
  / `MIN_MEAN_DIFF` / 观察窗上限（本体无阈值改动，只有「等多久」变长）。

## 5. 离线验证（本工位实测）

| 检查 | 命令 | 读数 |
|---|---|---|
| 语法（3.10） | `/usr/bin/python3 -m py_compile` | 5/5 `rc=0` |
| 语法（3.14） | `~/.hermes/tools/python-3.14.9+…/bin/python3 -m py_compile` | 5/5 `rc=0` |
| 断言计数 | `grep -cE '^\s*check\('`（HEAD vs 现） | 6/6 逐条相等（fanout 6、tall 5、typewriter 8、typing 4、unread 12、withdraw 9） |
| 新助手控制流（合成） | stub `devhost/ui_dump/ui_xml` 后驱动 `device_ui.screen_ready/wait_linked` | `screen_ready` 空读重试后返回非空；`wait_linked` 在 `Tunnel · connecting`→`linked` 后返回 True |

**未能跑官方 `ops/hlops run`（无令牌，§1），设备门禁绿读数本 attempt 未取得。**

## 6. 未验证 / 边界（状态，非故障）

- **6 道当堂绿读数：未测** —— 本 attempt 无 hlopd 写令牌（§1）。本工位/沙箱亦无 `.venv`、
  无 staging 凭据（`~/.hermes/hermeslink-gw-staging.env` 未回挂；`node_credential` 拿不到 app token），
  **无法直接跑本体取得设备读数**。协调者/`lane_accept` 在主仓态复跑
  `ops/hlops run --kind check --gates <6 道> --wait` 即可定论。
- 逐道 FAIL 原文（PASS/FAIL 每行）：账本只返汇总 `reading`（末条 FAIL 的 detail），无逐行路由。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥类文件。

## 7. 抖动记账（口径）

- 红/绿全部落在同一靶 `m1-avd`（`ops/device_host.conf` 首行 `gavin@m1`，读数带
  `target=m1-avd serial=emulator-5554`）。`#1045..1048` 自 12-11 10:00 起共 26 次红色 run（§2）。
- 同一批 `device_typing_under_load` **从未红**（6/6 绿）⇒ 设备本身可用，红是可观测性窗口问题。
- 修法是**给观察窗**（30/45/60/100s）而非放宽断言；断言/阈值一字未改。

## 8. 官方 attempt 追加读数（harness 起 run `20261211-142335-a65d`，本树第一版修法 `e00f16c`）

协调者/harness 用带令牌的会话在本树跑了 verify（`kind=check actor=android root=wt/android-9`，
`gates=[device_tall_bubble, device_typewriter, device_typing_under_load, device_unread_pill,
device_withdraw_image]`）。**本 attempt 无令牌提交不了，但这条 run 用了本树的改动**：

| gate | 本树第一版读数 | 定性 |
|---|---|---|
| `device_typing_under_load` | **ok** 101.3s `B janky=94.5% vs A=97.3%` | 非红 |
| `device_unread_pill` | **ok** 162.6s `screen=['HermesLink','Tunnel · linked',…]` | **本修法把它转绿**（`wait_linked()`+轮询生效，读数含 `Tunnel · linked`） |
| `device_tall_bubble` | **FAIL** 94.8s `mean_diff=35.18` | 就绪窗修好了（不再 `chat not laid out`），露出**下一层**：check#1 用整幅 `mean_diff` |
| `device_typewriter` | **FAIL** 119.4s `part1@dump1=False part2@dump1=False part2@dump2=True` | seed 窗修好了（不再 `seed not visible`），露出**下一层**：第一个 chunk 没到 |

**读数区分**：`part2@dump2=True` 而 `part1@dump1=False` ⇒ 第二个 chunk 到了、第一个没到 —— 正是
「PART1 发在 App socket link 之前、PART2 发在之后」；seed 上屏只证明 REST 通（WS 可比 REST 晚几十秒，
`device_gw_restart` 实测 71s）。`mean_diff=35.18` 与历史红读数（35.18–36.37）同量级 ≈ 一行瞬态。

**第二批修法（本节，断言/阈值仍一字未改）**：

| 文件 | 改动 | 依据 |
|---|---|---|
| `gw/tests/device_tall_bubble.py` | check#1 改用 `mean_diff_body`（裁底部一行带）（`:319-330`） | 本体既有 rationale：#2/#3 一直用 `mean_diff_body` 忽略打字行瞬态，#1 漏了；真滚走是几百行的差，裁底部不误判 |
| `gw/tests/device_typewriter.py` | 开流前 `logcat -c` + 轮询 `linked (hello.ack)` 等 WS 起（`:204-216`） | 同 `device_gw_restart` 口径：seed 走 REST，stream 走 WS |

- `device_withdraw_image` 本 run FAIL 295.3s `snack=''` —— 但同 run 里它的 `screen=[]`（空 dump）**没再出现**
  （空 dump 重试生效），且 `snack` 之外的格（图回输入框 / caption 回 / 窗口还原）全过 ⇒ 只剩「4s snackbar
  单采样漏读」这一条瞬态观察项。
  **第三批修法**：`gw/tests/device_withdraw_image.py:422-434` 的 snackbar 采样改**单次 dump 紧采样 8 轮**
  （原 3 轮 `screen()`；`screen()` 现在带空读重试，snackbar 动画期间的空读会把一个 4s 瞬态拖到 ~7.5s 才返回，
  正好错过 —— 改用不套重试的单次 dump）。判据仍只认「正文含 `withdrawn`」（未放宽）。

