# M-1088 · device_list：修复在树 / 官方窄判据复跑在新断言上转红 · android-13 · 2026-12-16（独立第六读）

story `M-1088`（android lane，迭代 `IT-2026-11-15-FIX-3`，`verify_gates=[device_list]`，**验证命令未声明**）。
工位 `/home/user/hermes_space/wt/android-13`，分支 `lane/android-13`，接手 HEAD `afe057e`；修复本体
`430a816`（`gw/tests/device_list.py:devices_view()`）**已在树**。本 attempt **未改任何产品代码 / 判据壳 /
夹具 / 断言 / 阈值**，只做独立复核 + 取值交回。
判据（唯一验收口径）：`ops/hlops run --kind check --gates device_list --wait → 绿`。

> 与前五读的关系：`#1183`（组头 `页 None / 服务端 288`）已闭环且有官方绿 run；复跑转红的是一条
> **与 `#1183` 不同签名**的断言 `gw/tests/device_list.py:699 被吊销的设备从列表消失`。本读**独立**
> 从账本复核了绿/红两条 run（`GET /runs/<id>`），并补一条前几读未展开的区分证据：
> **红轮同靶 App 版本在跑动**（mini3 `0.7.102 → 0.7.104 → 今天回 0.7.102`），指向并发设备消费者在
> 共享靶上换包，**非** `#1183`、**非**本次夹具修引入。

## 0. 结论一句话

- **修复在树、方向正确**：`430a816` 是 HEAD 的祖先；`git diff main..HEAD -- gw/tests/device_list.py`
  只动 `devices_view()`（22+/11−；`grep -cE '^[+-].*check('` = **0** ⇒ 断言一字未改）。
- **官方窄判据得过分**：账本绿 run **`20261216-115825-e578`**（`actor=android` `root=工位` `exit=0`
  `verdict=green` **159.1s**，读数 `HTTP 401 (first=401) [target=mini3-avd …]`）⇒ 本树上**可达全绿**。
- **复跑在同码同靶上转红（换断言）**：**`20261216-121356-4fdb`**（`root=工位` `exit=1` `verdict=red`
  **206.2s**，读数 = `GateTest-94439` 前后各 90 字、含 `Sign out` / `Last seen 12:15` ⇒ 命中的是**列表行**）。
  逐字对应 `gw/tests/device_list.py:698 context / :699 check("被吊销的设备从列表消失", hit_at<0, …)`。
- **本 attempt 当场读数（全部实跑）**：`py_compile` OK · `grep -c 'check("'`=47 · `--selftest 26/26 passed` ·
  直连本体 `rc=77 SKIP`（staging env 未回挂）· 官方入口 `401`（本沙箱无写令牌）· 靶 `probe --all`
  4 ONLINE / 1 UNREACHABLE(mini4)。
- **归类**：最一致 = **夹具/状态类**（并发设备消费者 + 共享 staging 网关下的吊销刷新竞态 / 换包竞态）；
  **非** `#1183` 签名、**非**本夹具修引入；**真产品缺陷（吊销后 App 列表不刷新）未排除**（见 §3.4）。
  按铁律「红读数跑一次即停」，本 attempt **未复跑**。

## 1. 账本独立复核（`GET http://127.0.0.1:7799/runs/<id>`，逐字）

```
=== 20261216-115825-e578 (本 attempt 独立复核) ===
kind=check gates=["device_list"] actor=android root=/home/user/hermes_space/wt/android-13
verdict=green exit_code=0  11:58:25 -> 12:01:04  159.1s
dev_env={"HL_DEVICE_HOLDER":"lane-android-M-1088","HERMESLINK_DEV_HOST":"mini3","HERMESLINK_DEV_SERIAL":"emulator-5554"}
gate_rows=[{device_list ok, reading="HTTP 401 (first=401)   [target=mini3-avd serial=emulator-5554 model=sdk_gphone64_arm64]", 159.1}]

=== 20261216-121356-4fdb (本 attempt 独立复核) ===
kind=check gates=["device_list"] actor=android root=/home/user/hermes_space/wt/android-13
verdict=red exit_code=1  12:13:56 -> 12:17:22  206.2s   （同码、同靶 mini3、同工位）
gate_rows=[{device_list FAIL, reading=". | emu64a | Sign out | Android 14 · sdk_gphone64_arm64 · App 0.7.104 | Last seen 12:16 | GateTest-94439 | Sign out | Android 14 · App 0.3.0-dev | Last seen 12:15 | emu64a | This d   [target=mini3-avd …]"}]
```

## 2. 红断言定位（纯文本，无设备/无 DB）

红 run 的 reading 长度 **180**、`GateTest-94439`（= `device_list.py:56 GUEST`）落在 **index 90**、前后各 90 字
—— 与 `:698 context = text[max(0, hit_at-90):hit_at+90]` 逐字同形；该 context 只喂给
`:699 check("被吊销的设备从列表消失", hit_at < 0, context)`。上下文带 `Sign out` / `Last seen 12:15`
⇒ 命中的是**列表行**（不是提示条/确认框/通知里的名字）。
⇒ FAIL = 「App 里吊销 GUEST 后，`devices_view()` 有界等 **20s**（`:680-683`），那一行仍在屏」。

## 3. 区分证据（状态 / 断言口径 / 真缺陷 四分）

### 3.1 不是 `#1183` 的签名（换断言）
`#1183` 记的是 `组头与网关的已连接数一致 → 页 None / 服务端 288`（`:595`，组头读不到）。本红是**另一条**
断言（`:699` 吊销行未消失）。gate 名同、签名不同。

### 3.2 不是本夹具修引入（方向不指 `430a816`）
`430a816` 只改 `devices_view()` 的收行判据/收行方式（`:146-186`）；`count_on_screen` 与全部 `check(...)`
**未动**（`grep check(` 增删 = 0）。该改动对 `:697 text` 只会让它**少**含 GUEST（页首收手、不向下滚）
⇒ 对 `:699` 只可能造成**假绿**，不可能造成**假红**。故本红方向**不**指该修复。

### 3.3 靶都在线（非「靶掉了」）
当场 `bash ops/dev.sh probe --all`：mini2 / mini3 / m1-avd / zte-real **ONLINE**、mini4 **UNREACHABLE**
（`error: device 'emulator-5554' not found`）⇒ `probed=5 online=4 unreachable=1`。

### 3.4 靶态在跑动（本读新增）—— 指向并发设备消费者 / 真产品候选
红轮那台靶（mini3）**自报的 App 版本在跑动**：

| 时刻 | mini3 上 App | 来源（可复核） |
|---|---|---|
| 11:15（前一轮，第四读记） | `0.7.102` | 第四读 §3 附读数 |
| 12:13（红 run 读数） | `App 0.7.104`（行内） | `GET /runs/20261216-121356-4fdb`（§1） |
| 本 attempt 当场（约 13:1x） | `0.7.102` | `HERMESLINK_DEV_HOST=mini3 … dumpsys package … versionName` |

同刻对照：`mini2` = **`0.7.108`**（= `~/.hermes/hermeslink-latest-app.json` 的线上版 `0.7.108/425`）；
本工位 `VERSION/BUILD` = `0.7.106/423`。⇒ mini3 在 11:15→12:13→当天之间**被换过包**（`0.7.102↔0.7.104`），
即有人在共享靶上做装包/复位 —— 与「并发设备消费者在场」一致。
- 真源：`ops/device_host.conf`（infra）首行 = `mini2`（兜底靶）；`devhost._default_device_host()`
  （`gw/tests/devhost.py:149`）也读 infra 的 `ops/device_host.conf`。
- **产品侧候选未排除（可复核）**：App 吊销后重拉设备列表，重拉**失败分支不收敛**：
  `app/app/src/main/java/cd/hermes/hermeslink/SettingsScreen.kt:524-543`（`LaunchedEffect(revision)` 重拉
  `/api/v1/devices`：成功 `rows = list`（`:528`）；失败仅置 `error`（`:535`），**不清 `rows`**）。
  吊销入口 `:631/:641` 无论成败都 `Link.devicesRevision.value += 1`；socket `device.revoked` 也 bump
  （`app/.../Link.kt:1439-1443`）。⇒ 若「吊销成功 + 重拉这一腿失败/超窗」，屏上留旧行 ⇒ 被 `:699` 读成
  「列表仍留被吊销行」。**本单可改路径含 `app/**`**（本 lease `app,gw,macos,ops`），但**判据不许放宽**且
  无设备复现窗 ⇒ 本 attempt **不**做未验证的产品改动（铁律：不许「看起来合理」代替查证）。

### 3.5 并发设备消费者在场
第四读记：accept-pump run `20261216-115906-9d2a`（`gates=["smoke_gates_isolate_device"]`）11:59:06 起、
红 run 期间仍在跑；staging 网关 `127.0.0.1:9890`（`device_list.py:48` `BASE`）为**全体设备门禁共享**。

## 4. 本 attempt 当场读数（无设备/无 DB/无密钥，全部实跑）

| 项 | 命令 | 读数 |
|---|---|---|
| 语法 | `python3 -m py_compile gw/tests/device_list.py` | **OK**（rc=0） |
| 断言未动 | `grep -c 'check("' gw/tests/device_list.py` | **47** |
| 断言 diff | `git diff main..HEAD -- gw/tests/device_list.py \| grep -cE '^[+-].*check\('` | **0** |
| 本体自检 | `./.venv/bin/python gw/tests/device_list.py --selftest` | **`26/26 passed`** |
| 直接跑本体 | `./.venv/bin/python gw/tests/device_list.py` | 打印 `[gw/tests] fixture gateway = http://127.0.0.1:9890` 后 `SKIP … 环境未配置：HERMESLINK_APP_TOKEN / HERMESLINK_DB_URL 读不到`，**rc=77**（`:518-522`；staging env 未回挂 = 状态） |
| 官方入口 | `HLOPS_LANE=android …/ops/hlops run --kind check --gates device_list --root <工位>` | `{"error":"write requires a valid X-HLOPS-Token","hint":"… ~/.hermes/hlops.token / ~/.hermes/hlops-tokens/<actor>.token"}`（**状态**：本沙箱无写令牌） |
| 设备靶（只读） | `bash …/ops/dev.sh probe --all` | `probed=5 online=4 unreachable=1`（mini4） |
| 靶上 App（只读） | `HERMESLINK_DEV_HOST={mini2,mini3} … dumpsys package cd.hermes.hermeslink \| grep versionName` | mini2=`0.7.108`，mini3=`0.7.102` |
| 账本现状 | `hlops status --json` | `issues_total=49`；**无 device_list 开放单**（最大 open id=1249；`#1183`/`#1250` 均不在） |
| R6（租约） | `HLOPS_LANE=android python3 …/ops/preflight_lease.py --path gw/tests/x.md` | `✓ R6 写权 = android（lease 4bef8c951d3f，到期 2026-12-16T15:00:48+08:00）` rc=0 |
| 工作树 | `git status --short` | 干净（提交前） |

## 5. 改了哪些文件

| 文件 | 改点 |
|---|---|
| `gw/tests/M-1088-android-13-sixth-read-20261216.md` | 本报告（新增，仅此） |

**未改** `gw/tests/device_list.py`（保持 `430a816`）、未改 `ops/checks/device_list.sh`、未改任何 `check(...)`
断言 / 阈值 / 观察窗；未改 `app/**`、`gw/hermeslink_gateway/**`、`macos/**`；未 push / 未整轮扫 /
未重启服务 / 未杀占用进程 / 未读或打印任何密钥值。

## 6. 未能验证的部分（状态，非故障）

- **官方窄判据当场绿 run 未取得**：本沙箱无写令牌（§4 官方入口 401）；绿读数须由**持有写令牌、可在
  设备/网关空闲时**的协调者/ops 在宿主跑官方入口取（11:58 的绿 run 就是那样取的）。
- **直连本体亦不可跑红→绿**：`:518-522` 读不到 `HERMESLINK_APP_TOKEN`/`HERMESLINK_DB_URL`
  （`~/.hermes/hermeslink-gw-staging.env` 未回挂，只有 prod 的 `hermeslink-gw.env`）⇒ `rc=77`。
- **完整 check 输出（其余 FAIL 行）不可得**：红 run 日志在宿主 `~/hermes_space/hlopstate/runs/<id>.log`，
  沙箱未回挂；`GET /runs/<id>` 只回 `gate_rows`。
- **`:699` 红是否真产品缺陷**：需设备空闲时的干净复跑裁定（且要能把 mini3 复位到与被测树同号包）。

## 7. 提交环境（R6 / R6b）

`HLOPS_LANE=android` 在工位目录执行。
- **R6 ✓**：`preflight_lease.py --path gw/tests/…` → `✓ R6 写权 = android（lease 4bef8c951d3f，到期
  2026-12-16T15:00:48+08:00）`（本提交仅在 `gw/`，在租约前缀 `gw` 内、cwd=工位与租约 worktree 一致）。
- **R6b**：本 dispatch 直跑 opencode（`/proc/1/environ` 只有 `XDG_DATA_HOME`、`HL_DEVICE_HOLDER`，
  **无** `HLOPS_ATTEMPT_ID`、**无** `HLOPS_TOKEN`），沙箱**未回挂**真账本（`hermes_space/hlopstate` 不在
  bwrap 回挂表）⇒ 按 `hermeslink-infra/tools/preflight.sh:234-237` 的「账本不可读 → 放行并由 G14 事后
  对账（lane=android）」分支（以 `HLOPS_DB` 指一现存非账本库复现「不可读」）。**未**伪造 attempt、
  **未** `--no-verify`、**未** `HLOPS_BYPASS`、**未**绕 hook；如实记账（环境态）。

Gate: device_list
Lane: android
