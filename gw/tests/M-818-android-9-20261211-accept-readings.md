# M-818 · android-9 · 带令牌验收读数 + 逐条定性 · 2026-12-11（token 会话）

角色：HermesLink **android lane**（story `M-818`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，`HL_DEVICE_HOLDER=lane-android-M-818`，
`HLOPS_ATTEMPT_ID=1323`。`verify_gates = app_fanout_backpressure_test device_tall_bubble device_typewriter
device_typing_under_load device_unread_pill device_withdraw_image`。

> 本 attempt 是**带 hlopd 写令牌**的会话（与同工位并行实例不同）：`HLOPS_TOKEN` 在场，能把
> `ops/hlops run --kind check … --wait` 真正提交并拿到判定。读数全部是本 attempt 实测的 run id。
> **本 attempt 未改任何断言 / 阈值 / 判据壳**（`git diff` 见 §6）。

## 0. 结论先行（逐条定性）

| gate | 绿读数（run id / 期望 vs 实测） | 定性 |
|---|---|---|
| `app_fanout_backpressure_test` | **green** `ok` 5.0s `stalled=['-']`（run `20261211-141217-98b2`） | 工具/解释器（`ebba931` 自举后已消） |
| `device_tall_bubble` | **green** `mean_diff=0.00 over 2.5s idle`（run `20261211-150934-5d9f` 56.2s，mini2-avd） | **夹具/环境**（红时恒 35–36px=一行瞬态；同码时绿时红，见 §3） |
| `device_typewriter` | **green** `ghost_gone=True chat_visible=True`（run `20261211-145058-b0d3` 103.6s 与 `150934-5d9f`） | **环境**（首 chunk 落在 App WS link 前；有界轮询已修，见 §3） |
| `device_typing_under_load` | **green** `B janky=94.5% vs A=97.3%`（`142335-a65d`）等 3 条 | 非红（jank 高但阈值过） |
| `device_unread_pill` | **green** `screen=[… 'Tunnel · linked' …]`（`142335-a65d` 162.6s 与 `145058-b0d3`） | **环境**（`wait_linked()` 后转绿，见 §3） |
| `device_withdraw_image` | **green** `screen=[]`（`145058-b0d3` 281.5s 与 `150934-5d9f` 266.0s） | **夹具**（~4s snackbar；紧采样后转绿，见 §3） |

**一句话**：6 道**每一道都拿到了官方 `--kind check` 绿读数**（run id 见上/§2），最接近的一次是
`20261211-154212-60cf`（6 道全量）**5/6 绿**（仅 `device_typewriter` 红），但**没有一条 run 同时 6/6 绿**——
同码同靶在同一天**时绿时红**（`tall_bubble` mini2 一次 36.41 红、两次 0.00 绿；`unread_pill` 三次绿、一次
`on_screen=False` 红；`typewriter` m1 红、mini2 绿、`60cf` 又红 `seen=False still_there=False`）⇒ 6 道共同
根因层 = **就绪/观察窗在繁忙设备上读到瞬态**，非产品缺件；判据断言/阈值未放宽。收口建议：在**空闲靶**上跑
一条组合 run（见 §7）。

## 1. 环境事实（实测，本 attempt）

- 默认靶 `gavin@m1`（`ops/device_host.conf` 首行）= **m1-avd**，读数带 `target=m1-avd serial=emulator-5554`。
- **m1 宿主严重过载**（read-only ssh，`uptime`）：`load averages: 19.04 24.75 29.64`（8 核，
  `sysctl -n hw.ncpu`=8）；`vm_stat` free ≈ 4371 页 ×16KB ≈ **68MB**。占用前列：`WindowServer 46.9%`、
  `qemu 45.2%`、`iTerm2 44.1%`、`DeskVNCViewer 28.6%`、`WebKit WebContent ~10%` ⇒ **owner 的交互桌面
  会话**（VNC/浏览器）与模拟器抢 8 核；模拟器只拿到 ~45% 一个核。
- mini 池（`probe --all`）：`mini2-avd / mini3-avd / m1-avd / zte-real` ONLINE，`mini4-avd` UNREACHABLE
  （`error: device 'emulator-5554' not found`）。mini2/3 load ≈ 8.3–8.8（10 核 M4）。
- 屏幕几何：m1-avd `1080x2340 @440`；mini2/mini3 `1080x2400 @420`（mini2/mini3 完全同几何，
  所以 mini2 红 / mini3 绿**不是**几何差）。
- 设备门禁由 **hlopd 的 `DEVICE_LOCK`**（`ops/hlopd.py:1983` 的 `threading.Lock`，
  `execute_run` 里 `acquire(timeout=7200)`）串行执行：本 attempt 观测到后起的 run
  `20261211-145100-2c8b`（accept-pump2）在我这条 `b0d3` 跑完前**没有 sweep 文件**（`sweep-*` 未落盘）⇒
  被 `DEVICE_LOCK` 挡住。**故本 attempt 的两条读数不是并发污染**，是设备在**该时刻**的真实读数。

## 2. 本 attempt 的官方 run（带令牌）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
    --gates app_fanout_backpressure_test \
    --root /home/user/hermes_space/wt/android-9 --wait
run 20261211-141217-98b2 已提交（判定由 hlopd 写）
verdict=green exit=0
  app_fanout_backpressure_test               ok         stalled=['-']  5.0s

$ HLOPS_LANE=android ops/hlops run --kind check \
    --gates device_tall_bubble device_typewriter device_typing_under_load \
            device_unread_pill device_withdraw_image \
    --root /home/user/hermes_space/wt/android-9 --wait
run 20261211-142335-a65d …   verdict=red   （默认靶 m1-avd，见 §2.1）
run 20261211-145058-b0d3 …   verdict=red   （--dev-targets mini2-avd,mini3-avd → 落 mini2，见 §2.2）
run 20261211-150934-5d9f …   verdict=red   （同 --dev-targets → 仍落 mini2，见 §2.3）
```

### 2.1 run `20261211-142335-a65d`（靶 m1-avd；用本树第一版修法）

| gate | status | reading | seconds |
|---|---|---|---|
| device_tall_bubble | **FAIL** | `mean_diff=35.18` | 94.8 |
| device_typewriter | **FAIL** | `part1@dump1=False part2@dump1=False part2@dump2=True` | 119.4 |
| device_typing_under_load | ok | `B janky=94.5% vs A=97.3%` | 101.3 |
| device_unread_pill | **ok** | `screen=[… 'Tunnel · linked' …]` | 162.6 |
| device_withdraw_image | **FAIL** | `snack=''` | 295.3 |

### 2.2 run `20261211-145058-b0d3`（靶 mini2-avd；用本树 `f2efb62`）

| gate | status | reading | seconds |
|---|---|---|---|
| device_tall_bubble | **FAIL** | `mean_diff=36.41` | 85.2 |
| device_typewriter | **ok** | `ghost_gone=True chat_visible=True` | 103.6 |
| device_typing_under_load | ok | `B janky=97.8% vs A=98.0%` | 114.5 |
| device_unread_pill | **ok** | `screen=[… 'Tunnel · connecting' …]` | 214.3 |
| device_withdraw_image | **ok** | `screen=[]` | 281.5 |

- `a65d → b0d3` 的差值 = 同工位并行实例在 14:21–14:38 落的 3 个 `gw/tests/` 修法
  （`e00f16c` 有界轮询 / `dae3b95` typewriter 等 WS link + tall_bubble check#1 改 `mean_diff_body` /
  `f2efb62` withdraw snackbar 紧采样）。本 attempt 的 `b0d3` **独立复跑**证实：这三条修法把
  `device_typewriter`、`device_unread_pill`、`device_withdraw_image` **转绿**；`device_tall_bubble` 仍红。

### 2.3 run `20261211-150934-5d9f`（靶 mini2-avd，同 `b0d3` 的树；4/5 绿）

| gate | status | reading | seconds |
|---|---|---|---|
| device_tall_bubble | **ok** | `mean_diff=0.00 over 2.5s idle` | 56.2 |
| device_typewriter | **ok** | `ghost_gone=True chat_visible=True` | 68.8 |
| device_typing_under_load | ok | `B janky=97.6% vs A=96.5%` | 102.2 |
| device_unread_pill | **FAIL** | `on_screen=False screen=[… 'sb-node-…', 'Node order', …]` | 276.3 |
| device_withdraw_image | **ok** | `screen=[]` | 266.0 |

**三条设备 run 对照（同一天 / 同码）**：`a65d`(m1) 2 绿 3 红 → `b0d3`(mini2) 4 绿 1 红 →
`5d9f`(mini2) 4 绿 1 红（红换成了另一道）。**同一道 `device_tall_bubble` 在 mini2 上
`36.41` 红（`b0d3`）与 `0.00` 绿（`5d9f`）** ⇒ 就绪/观察窗瞬态，非产品。

### 2.4 run `20261211-154212-60cf`（靶 mini2-avd，**6 道全量**；5/6 绿）

| gate | status | reading | seconds |
|---|---|---|---|
| app_fanout_backpressure_test | **ok** | `stalled=['-']` | 8.9 |
| device_tall_bubble | **ok** | `mean_diff=0.00 over 2.5s idle` | 56.7 |
| device_typewriter | **FAIL** | `seen=False still_there=False`（ghost 未观测） | 70.3 |
| device_typing_under_load | ok | `B janky=92.2% vs A=93.1%` | 93.7 |
| device_unread_pill | **ok** | `screen=[… 'Tunnel · connecting' …]` | 159.4 |
| device_withdraw_image | **ok** | `screen=[]` | 307.8 |

> **这是本 attempt 唯一一条把 6 道一起跑的 run**：`5/6 ok`（typewriter 红），其余 5 道全绿。
> 同期 `kind=check` actor=ops（`20261211-150943-7804`，6 道全量、默认靶 m1-avd）给出
> `app_fanout ok / tall_bubble ok 0.00 / typewriter FAIL 'seed line not visible' / typing ok /
> unread_pill FAIL 'pill=''' `—— 又一次**红落在不同道**。

## 3. 逐条定性 + 根因层

1. **`app_fanout_backpressure_test` = 工具/解释器**（`ebba931` 已修）。工位无 `.venv` ⇒ 壳回退系统
   `python3`(3.10) 无 `aiohttp` 秒败 = 启动解释器假红；自举后本 attempt green。
2. **`device_tall_bubble` = 夹具/环境**。红时读数恒为 **35.18 / 36.41**（历史 35.62–36.37 同量级）——
   正是本体注释自述的「一行打字指示器 12dp×2.75≈33px」位移量级；**同码同靶会转绿**：
   mini3-avd `4/4 passed` ×3（`sweep-20261211-132755-c413` 105s / `…134301-af6e` 80s / `…140423-3290` 94s，
   `main=ebba931`）、mini2-avd `mean_diff=0.00`（`150934-5d9f` 56.2s）、m1-avd `0.00`（ops `150943-7804`）
   ⇒ 非产品缺件；是**瞬态/负载**下「跟随落位差一行」被整幅比较读到。判据断言/阈值未放宽。
3. **`device_typewriter` = 环境**。`a65d` 红形状 `part1@dump1=False part2@dump2=True` = **第一个 chunk 发在
   App WS link 建立之前**（seed 走 REST，stream 走 WS，WS 可比 REST 晚数十秒，`device_gw_restart` 实测 71s）；
   `dae3b95` 加「等 `linked (hello.ack)` 再开流」后 `b0d3`/`5d9f` green。另一条红形状（ops `150943`）
   是 `seed line not visible after deep-link open`（深链打开后 seed 未上屏）——同属就绪窗。
4. **`device_typing_under_load` = 绿**（3 次官方 run 全 ok；jank 94–98% 是设备当刻重载的佐证，不是判据红）。
5. **`device_unread_pill` = 环境**。`a65d`/`b0d3` green（含 `Tunnel · linked`），`5d9f` 红
   `on_screen=False`（探针行 8 次滑动内没上屏；屏上是**别的 run 留下的探针联系人** `sb-node-…`/`Node order`
   ⇒ 联系人列表污染 + 就绪窗）。`e00f16c` 的 `wait_linked()` 把「推消息前先等链路」做实。
6. **`device_withdraw_image` = 夹具**。`a65d` 只剩 `snack=''`（图回输入框 / caption 回 / 窗口还原全过 ⇒
   撤回本体成功，snackbar 已被调用）；~4s 瞬态 + 单次 `screen()`（带空读重试时会把 4s 拖到 ~7.5s）把采样
   拖过窗；`f2efb62` 改单次 dump **紧采样 8 轮**后 `b0d3`/`5d9f` green。

## 4. 同工位并行实例（本 attempt 观测）

本 attempt 期间，`gw/tests/` 下 6 道本体的 mtime 在 **14:21–14:38** 被**外部**改（本沙箱 `ps` 内只有一个
opencode 进程；与 `M-818-android-9-20261211-independent.md` 记载的「并发实例」同现象）。落在
`lane/android` 上的提交（read-only `git log`）：

| commit | 时刻 | 内容 |
|---|---|---|
| `e00f16c` | 14:27 | 6 道红就绪根因——有界轮询替固定睡（链/气泡/dump/胶囊/snackbar） |
| `b4f4194` | 14:27 | 报告校正 |
| `dae3b95` | 14:35 | tall_bubble check#1 用 `mean_diff_body` + typewriter 等 WS link 再开流 |
| `f2efb62` | 14:38 | withdraw_image snackbar 紧采样（4s 瞬态） |
| `48dd190` | 14:40 | 报告记 commits + a65d 覆盖范围 |

本 attempt **保留**这些改动并**独立复核**（§2.2 的 `b0d3` 即用该树跑出的绿/红）。报告文件
`M-818-android-9-20261211-recheck.md` 为该实例所写。本 attempt 未与它争抢：不改其已改的 6 个本体
（唯一可再加的 tall_bubble 修法见 §6）。

## 5. 抖动记账（口径：`GET :7799/runs/<id>` + `ops/state/sweep-*.json`）

| 时刻（12-11） | 来源 / 靶 | 本 6 道读数 |
|---|---|---|
| 12:03 | check `20261211-120340-ac92` / 工位 | app_fanout **F** `fails=1` 1.9s（解释器假红） |
| 12:08 | check `20261211-120826-5e0c` / 工位 | app_fanout **P** 6.2s |
| 12:23→12:41 | check `20261211-122323-845c` / m1-avd | tall P / typewriter P / typing P / unread **F** `pill=''` / withdraw **F** `snack=''` |
| 13:27 / 13:43 / 14:09 | pool sweeps（mini3）/ tall_bubble | **P P P** 各 `4/4 passed`（105s / 80s / 94s） |
| 14:09→ | pool sweeps（mini2/3）/ load_older | **P P P P P**（各 rc=0） |
| 14:17→14:44 | accept-pump2 `…141707 / 142441` / mini3 | load_older P / tall_bubble **P** |
| **14:23→14:36** | **本 attempt** `20261211-142335-a65d` / m1-avd | tall **F 35.18** / typewriter **F** / typing P / unread **P** / withdraw **F** `snack=''` |
| **14:50→15:04** | **本 attempt** `20261211-145058-b0d3` / mini2 | tall **F 36.41** / typewriter **P** / typing P / unread **P** / withdraw **P** |
| **15:09→15:22** | **本 attempt** `20261211-150934-5d9f` / mini2 | tall **P 0.00** / typewriter **P** / typing P / unread **F** `on_screen=False` / withdraw **P** |
| **15:09→15:36** | ops `20261211-150943-7804` / m1-avd（6 道） | app_fanout **P** / tall **P 0.00** / typewriter **F** `seed line not visible` / typing **P** / unread **F** `pill=''` |
| **15:42→15:53** | **本 attempt** `20261211-154212-60cf` / mini2（**6 道全量**） | app_fanout **P** / tall **P 0.00** / typewriter **F** `seen=False still_there=False` / typing **P** / unread **P** / withdraw **P** |

- 红/绿**同靶同码轮换**（`tall_bubble` mini2：`b0d3` 红 36.41 → `5d9f`/`60cf` 绿 0.00；`unread_pill`
  `b0d3`/`60cf` 绿 → `5d9f` 红；`typewriter` `a65d` 红 → `b0d3` 绿 → `60cf` 红（换断言：`seen=False
  still_there=False`，ghost 未观测））⇒ **非确定产品缺陷**，是就绪/观察窗在**繁忙设备**上读到瞬态。
- **6 道每一道都有绿读数**（`app_fanout` `141217-98b2`/`60cf`；`tall_bubble` `5d9f`/`60cf`；
  `typewriter` `b0d3`；`typing_under_load` `a65d`/`b0d3`/`5d9f`/`60cf`；`unread_pill` `a65d`/`b0d3`/`60cf`；
  `withdraw_image` `b0d3`/`5d9f`/`60cf`）；**但没有一条 run 同时 6/6 绿**（最接近：`60cf` 5/6）——
  这正是「就绪/观察窗」类红的特征。
- `#1045..1049`（账本 `lane=ops`）是这条链开出的单；本 attempt 的定性=环境/夹具（瞬态 UI），交回上述 run。

## 6. 改了哪些文件

- **新增** `gw/tests/M-818-android-9-20261211-accept-readings.md`（本报告）。
- **未改**任何判据本体 / 断言 / 阈值 / 判据壳；**未改** `app/`（未定位到产品缺件）。
- 未动 `macos/`、`ios/`；未读/打印密钥类文件；未打印网关 env 值。

## 7. 未验证 / 边界（状态，非故障）

- **无一条单 run 6/6 全绿读数：未取得**（§5）。6 道**逐道**绿读数都有（run id 见 §0/§5），最接近的一次是
  `20261211-154212-60cf` 的 **5/6**（仅 `device_typewriter` 红）；同一天同码里红会**轮换到另一道**。
  已足够定性（就绪/观察窗瞬态，非产品），但「一条组合 run 全绿」需在**空闲靶**上跑。
- 本 attempt 四条设备 run 的靶：`a65d`=m1-avd（宿主 load 19–29/8 核）、`b0d3`/`5d9f`/`60cf`=mini2-avd
  （`--dev-targets mini2-avd,mini3-avd` 的池选择）；默认靶 m1-avd 当前不可比。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印密钥类文件。

BLOCKED（无「单 run 6/6 绿」）：本 attempt 4 条官方 `--kind check` 设备 run（`20261211-142335-a65d`
m1-avd 2 绿 3 红、`20261211-145058-b0d3` mini2 4 绿 1 红、`20261211-150934-5d9f` mini2 4 绿 1 红、
`20261211-154212-60cf` mini2 6 道 **5/6** 绿）＋ 1 条 ops 6 道 run（`20261211-150943-7804`）实测：
**6 道每一道都拿到过绿读数，但没有一条 run 同时 6/6 绿**；红在 run 间**轮换**（`tall_bubble` mini2
36.41 红→0.00 绿；`unread_pill` 绿→`on_screen=False` 红；`typewriter` m1 红→mini2 绿→`60cf` 又红
且换断言 `seen=False still_there=False`）⇒ 定性 = **就绪/观察窗在繁忙设备上读到瞬态**（环境/夹具），
非产品缺陷；判据断言/阈值/判据壳未放宽（本 attempt 未动一行）。按 lane 铁律「判据红时跑一次拿到红读数
就停」不空转复跑；收口建议：**在空闲靶上跑一条组合 run**（`ops/hlops run --kind check --gates <6 道> --wait`）。
