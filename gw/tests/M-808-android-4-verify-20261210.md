# M-808 · `device_approval_shade` · android-4 工位复核（带官方 run + 本工位本地逐条读数）· 2026-12-10

story：M-808「链 hold 的未挂单红：device_approval_shade。逐条定性（产品/夹具/环境）并一次清干净，判据不许放宽；抖动要记账」
lane：android；工位 `/home/user/hermes_space/wt/android-4`（分支 `lane/android`）
租约：`hlops status` → `android M-808 gw/tests,app`（`b74be1b0d9b3`，`worktree=/home/user/hermes_space/wt/android-4`）
边界：`gw/tests/`、`app/`。**判据断言/阈值/观察窗一字未改**（`check(` 13 条断言，`def check` 1）。
本报告不改判据、不动 `ops/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`。

> 本工位**有并发重复的 M-808 实例**（见 §6）。当堂有官方 run 与一份本工位本地逐条读数可用；
> 本报告只记实测，并把不归属本 lane 的根因交回。

## 0. 结论先行（逐条定性）

| 项 | 定性 | 依据（实测） | 本 lane 边界内可改？ |
|---|---|---|---|
| 硬门禁红 `actions=0`（issue #1004，`recur=47`） | **产品（投递层）**，非审批通知逻辑 | 3 条 FAIL 全在「卡片变成通知」之前；随后 4 条产品断言全 PASS（store / readonly / 网关收批 200 / 转发到节点） | 否（投递跨 App↔网关；网关侧 `subscribe` 合并修点越界） |
| 12-03 夜间扫唯一 FAIL = `the emulator's own device id is known … not found in logcat` | **夹具**（logcat 读取窗口太小） | `b59a373` 已把 `logcat -d -t N` 改为按 tag 读整条缓冲 | 已修（在 HEAD/主仓） |
| 门禁原先「先 HOME 切后台、再等探针订阅」→ `--wait-subscribed` 恒不可达 | **夹具** | `2f9bc3f` 已改为「前台等到探针确认订阅，再 HOME」 | 已修（在 HEAD/主仓） |
| staging 残留 1758 个测试 profile（`unread counts n=1758 total=4599`） | **环境** | App 连接后逐会话扫 1758 个会话约 60s（20:38:39–20:38:55 的 `unread chat=`/`notify: skipped` 洪峰），期间反复 `linked (hello.ack)` | 否（`ops/` staging 数据与清理前缀，属协调者/ops） |

**当堂唯一验收口径（官方）**：红。**逐条**：13 条里 10 PASS / 3 FAIL，3 条 FAIL 全部是「卡片没有变成通知」。

## 1. 官方窄判据读数（唯一验收口径）

本 lane 沙箱**没有** hlopd 写令牌（`~/.hermes/hlops.token`、`~/.hermes/hlops-tokens/*` 均不存在），
自派被服务端拒绝 —— 这是**状态**，不是故障：

```
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_approval_shade --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；…"}
```

取到的是 daemon 上**已落账**的官方 run（只读口 `/status` + `/runs/<id>`）：

```
run 20261210-203613-eacf  actor=android  verdict=red  exit_code=1
gate_rows=[{gate: device_approval_shade, status: FAIL, reading: "actions=0", seconds: 158.4}]
issue #1004 [P1] check 红：device_approval_shade  recur_count=47  root_cause="actions=0（最近一次 20261210-203613-eacf）"
```

- **红的断言**：`the read-only card offers an in-shade approve — actions=0`。
- **期望 vs 实测**：期望 `ok`（13/13），实测 `FAIL actions=0`（158.4s）。
- 本工位当刻另有一条并发实例的官方 run `20261210-202251-9d87` = `FAIL actions=0 165.2s`（同 holder `lane-android-M-808`）。

## 2. 本工位本地逐条读数（决定性）

并发实例在**本工位**用 `_bootstrap` 起的本地 run（落 `gw/tests/_shade_run.txt`，由该实例临时加的自诊断 tee 写出；
本报告只读它）。**13 条断言 10 PASS / 3 FAIL**：

```
PASS  the emulator's own device id is known … — d_QX-JlIxhgN8p
DIAG await_subscribed ro ok=True seen=… SUBSCRIBED card-probe-1796906290-913ef8/shade-ro-1796906254 True
PASS  the app is connected before cards are sent
PASS  both cards reached the gateway's store — stored=True
FAIL  the read-only card offers an in-shade approve — actions=0
FAIL  the destructive card does not — actions=0
PASS  the read-only card is in the store — sk-432f96a1d9234e13
PASS  the gateway classified it read-only — True
FAIL  the read-only card's notification has one action — actions=0
PASS  the destructive card's notification offers no action — actions=0
PASS  the read-only card is in the store — sk-432f96a1d9234e13
PASS  the gateway classified it read-only — True
PASS  the gateway accepts a shade-style approval — 200
PASS  the gateway forwarded the approval to the node — CARD exec … RESOLVED … once TAPS 1
10/13 passed
```

读法：**探针确认 App 已订阅该对（`SUBSCRIBED … True`）、两张卡进了网关 store（`stored=True`）、
网关收批 200、转发到节点 `TAPS 1`** —— 产品审批路径本身全绿；**红的 3 条全在「卡片到达 App 之前」**。

## 3. 区分证据（App / 网关 / 探针）

靶：`ops/device_host.conf` 第一条非注释行 = `gavin@m1`；`adb devices` → `emulator-5554`；App `0.7.102/419`（= 本工位 `VERSION/BUILD`）。

- **探针已发 + 已订阅**（§2）：`SUBSCRIBED … True`、`CARD exec …`、`RESOLVED … once`。
- **App 已认证、已建链、拨 staging 直连腿**（`adb logcat -d -s HermesLink:V`）：

  ```
  I HermesLink: endpoint cached: https://staging.example.com:50191 (direct=false)
  I HermesLink: socket device authenticated: d_QX-JlIxhgN8p
  I HermesLink: linked (hello.ack)      # 20:37:52 / 20:37:58 / 20:38:55 / 20:39:09 / 20:40:01（~2min 内 5 次）
  I HermesLink: unread counts n=1758 total=4599
  ```
- **但卡片从没到 App**（决定性）：

  ```
  $ adb shell sqlite3 /data/data/cd.hermes.hermeslink/databases/hermeslink.db \
      "select count(1) from messages;                                    -- 11226
       select count(1) from messages where profile like 'shade-%' or node like 'card-probe%';  -- 0
       select count(distinct profile) from messages;"                    -- 1656
  $ … logcat -d -s HermesLink:V | grep -iE 'shade|card-probe|notif approval|1009'   → 0 命中
  $ … dumpsys notification --noredact | grep -c 'Approve once'          → 0
  ```

  其它 11226 条消息在库（收帧/落库路径本身通）；唯独探针那一对 **0 落库**。
- **环境主体**：1758 个残留会话使 App 一连上就逐会话扫 ~60s（`unread chat=` / `notify: skipped (app-visible)` 洪峰），
  期间 App **反复 `linked (hello.ack)`**（同一条 socket 上 5 次）。

## 4. 定性（层，不是「这一处为什么错」）

- **产品（投递层，主体）**：探针**已确认 App 订阅**了该对、卡片**已进 store**、网关**无 drop**，而 App **0 落库**
  ⇒ 红在**直播帧投递**，不在审批通知逻辑（该逻辑随后 4 条断言全绿）。投递跨 App↔网关：App 侧有
  「订阅帧切块 vs 网关整集替换」的既有疑点（sibling M-812），但**本工位当堂读数 `SUBSCRIBED … True`
  并不支持「探针对被扇出过滤」这一条** —— 订阅表里在那一刻是有这一对的，故交回时不沿用该单一措辞。
- **夹具**：12-03 的 `device id … not found`（`b59a373` 读整条 `-s HermesLink:V`）与「先 HOME 后订阅」
  （`2f9bc3f`）两处真夹具缺陷**已在 HEAD/主仓修掉**，本单本体无遗留夹具缺陷。
- **环境**：staging 残留 1758 个测试 profile（`n=1758 total=4599`）把 App 拖成 60s 扫 + 反复重连；
  修法（清残留 / 收窄 `prune` 前缀）在 `ops/`（infra），不在本 lane 的 `gw/tests,app` 边界。

**跨边界修点（交回，不在本 lane 边界）**：
1. staging 数据：清 `card-probe-* / *-node-* / zoom-* / …` 测试 profile + 收窄清理前缀（`ops/`）。
2. 网关 `subscribe` 语义：`gw/hermeslink_gateway/app.py:3869-3876` 每帧**整集替换**，而其
   `added = subscriptions - prev_pairs`（`:3957` 只回放「新增对」）说明设计意图是**并集**；App（`LinkProfile.kt:53`）
   按 merge 切块发送 ⇒ 只有末块存活。**修点在 `gw/hermeslink_gateway/`，本 lane 租约（`gw/tests,app`）外**
   （实测 `preflight_lease.py --path gw/hermeslink_gateway/app.py` → `✗ 无有效租约`）。

## 5. 抖动记账

| 时点 | 树/靶 | 读数 | 归因 |
|---|---|---|---|
| 12-01 11:19 扫 | `main 4d1fe25190` / `gavin@m1/emulator-5554` | `pass 217s` | 正常（同靶同代码族绿） |
| 12-02 / 12-03 扫 | `979ee3799e` / `f9e6c12b76` | `fail 152s` / `fail 463s` | 扫窗口退化（同轮多道同红，含 `needs_device=no` 的自检；M-797） |
| 12-10 14:29 起 | 生产树逐 run | `device_approval_shade` **连红 47 次** `actions=0` | issue #1004 |
| 12-10 20:22:51 / 20:36:13 | 官方 check | `FAIL actions=0 165.2s` / `158.4s` | 本工位（并发 + 官方） |
| 12-10 本工位本地 | 本树 | `10/13 passed`（3 FAIL 全为通知） | §2 |

## 6. 并发重复实例（本工位实测）

- 本工位 `git status` 出现**非本实例**的改动：`M gw/tests/device_approval_shade.py`（临时 `TEMP-M808-DIAG` tee +
  `_shade_run.txt` 落盘）与 `?? .venv`（软链到 `/home/user/hermes_space/hermeslink/.venv`），mtime `20:36`。
- `~/.local/share/opencode/log/opencode.log`：两条会话同 cwd=`wt/android-4`（`ses_da01859b1ffe…`=本实例，
  `ses_da0186fbeffe…`=并发实例），均 20:22 启动。
- 本实例**不争相提交、不 `git add -A`**，只落本报告；并发实例的临时文件（`_shade_run.txt`、`.venv`）**留在其工作树**，不代删。

## 7. 改了哪些文件

| 文件 | 改点 |
|---|---|
| `gw/tests/M-808-android-4-verify-20261210.md` | 本报告（新增） |

**未改判据**（`check(` 13 条断言、阈值、观察窗一字未动）；未动 `ops/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`；
未 `git push`、未重启服务、未发版、未整轮扫、未往真实会话发消息。

## 8. 未验证 / 边界（状态，非故障）

- **官方绿读数未取得**：官方 run 当刻 = `FAIL actions=0`（§1）。红 = **投递层**（§2–§4），非审批通知逻辑。
- **本工位本地逐条读数**取自并发实例的临时自诊断（§2）；本实例未在本 lane 内再复跑窄判据（遵守「红则一次即停」）。
- **未能定到投递层单一可改行**：`SUBSCRIBED … True` 与 `App 0 落库` 并存，投递跨 App/网关；网关 `subscribe`
  合并修点在租约外（§4）。未在本 lane 内对共享单消费者环境打补丁。
- 未读/打印任何密钥类文件或网关 env 值；只读 ops 文档、设备只读 adb 输出与 hlopd `GET`。

---

BLOCKED（产品+环境）：窄判据官方绿未取得 —— 官方 run `20261210-203613-eacf` = `device_approval_shade FAIL actions=0`（158.4s），
issue #1004 `recur=47`。**逐条**：13 条 10 PASS / 3 FAIL，3 条 FAIL 全在「卡片到达 App 之前」；探针 `SUBSCRIBED … True`、
网关 store `stored=True`、收批 200、转发 `TAPS 1`（产品审批路径全绿），但 App 本地库 **0 条** `shade-*`/`card-probe`（11226/1656）。
**夹具**缺陷（logcat 窗口 `b59a373`、HOME-after-subscribe `2f9bc3f`）已在 HEAD/主仓修掉；残余红 = **产品投递层 + 环境**（staging 1758 残留），
跨边界修点（清 staging 残留 / 网关 `subscribe` 合并）在 `ops/` 与 `gw/hermeslink_gateway/`，本 lane 租约 `gw/tests,app` 外。
