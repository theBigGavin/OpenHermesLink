# M-805 · device_gw_restart · android-8（2026-12-08）· 链 hold 未挂单红逐条定性 + 落位修复

角色：android lane（story M-805，工位 `/home/user/hermes_space/wt/android-8`）。
`verify_gates=[device_gw_restart]`，`verify_cmd=ops/hlops run --kind check --gates device_gw_restart --wait`。
本实例带写令牌（`HLOPS_TOKEN` + `HLOPS_ATTEMPT_ID=1097`），当堂真跑 / 真提交。
**判据断言/阈值/观察窗一字未改**（只补收尾行 + 环境读取守卫，见 §4）。

## 0. 结论先行（逐条定性）

| 层 | 现象 | 定性 | 依据（实测） |
|---|---|---|---|
| 环境/树态 | 裸 `verify_cmd`（`root=""`）判**主仓**，主仓本体是旧版（无 `fails=` 收尾） | **红源（出货错位）** | §1.1 run `20261208-060312-0ce8`；§2.3 main 本体 blob `71573056` |
| 夹具/机制 | 治理仓壳 `device_gw_restart.sh` 是 14 行**手写版**，只认 `fails=`，本体早退/`SKIP` 一律折红 | **红源（机制）** | §2.1 壳原文；§2.2-A `FileNotFoundError`→`fails=1` |
| 产品 | 本体已补 `summary()`（SKIP/失败都打 `fails=`）与 `tokens()` 兜底 | **绿（已在 lane 分支落盘）** | §2.2-B 旧手写壳 + 工位本体 = `fails=0 shell_rc=0` |
| 结构/落位 | 修复只在**溢出槽分支** `lane/android-8`，而自动落位只并 `lane/android` | **红源（结构性落位错配，本单已就地修复）** | §2.4 108 条搁浅提交；§3 已把修复落到 `lane/android` |
| 断言/阈值/观察窗 | 未改 | — | §4 |

**一句话根因**：这道门禁**设计上默认 SKIP**（opt-in 才真重启网关），而它的收尾绿/红由「被测树本体有没有 `fails=` 收尾行」
决定；`lane/android-8` 早有修复，但**自动落位只并 `lane/android`** ⇒ 主仓永远是旧本体 ⇒ 裸口径恒红、#887 反复开单。

## 1. 读数（只认实测）

### 1.1 story verify（当堂，actor=android，`root=""`）

```
$ cd ~/hermes/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ./ops/hlops run --kind check --gates device_gw_restart --wait --timeout 240
run 20261208-060312-0ce8 已提交（判定由 hlopd 写）
verdict=red exit=1
  device_gw_restart   FAIL   fails=1   0.3s
```

同刻 #887 的另 5 条同形红（`GET /runs/<id>` 逐条核过，**全 `root=''`**）：

```
20261208-054913-e4a6 hermes root='' red device_gw_restart FAIL fails=1 0.3s
20261208-055004-11ca hermes root='' red device_gw_restart FAIL fails=1 0.3s
20261208-055048-c32c ops    root='' red device_gw_restart FAIL fails=1 0.3s
20261208-060049-d8c7 ops    root='' red device_gw_restart FAIL fails=1 0.3s
20261208-060148-1cb5 hermes root='' red device_gw_restart FAIL fails=1 0.3s
```

### 1.2 窄口径（被测树=工位，`--root`）——产品绿

```
$ HLOPS_LANE=android ./ops/hlops run --kind check --gates device_gw_restart \
      --root /home/user/hermes_space/wt/android-8 --wait --timeout 240
run 20261208-060552-8b24 已提交（判定由 hlopd 写）
verdict=green exit=0
  device_gw_restart   ok   fails=0   1.3s
```

**⇒ 同一门禁、只换被测树：`root=""`(主仓) 红 `fails=1` / `--root <工位>` 绿 `fails=0`。** 差异不在断言，在被测树。

## 2. 逐条定性（产品 / 夹具 / 环境）

### 2.1 夹具/机制：治理壳是手写版（`hermeslink-infra/ops/checks/device_gw_restart.sh`，14 行）

```
 5: WT="${WT:-${HL_RUN_ROOT:-$HOME/hermes_space/hermeslink}}"
 7: BODY="$WT/gw/tests/device_gw_restart.py"
 9: out="$(cd "$WT" && "$PY" "$BODY" 2>&1)"; rc=$?
11: fails="$(printf '%s\n' "$out" | grep -oE '(fails|[0-9]+ (failures?|failed))=[0-9]+' | tail -1 ...)"
12: [ -z "$fails" ] && fails=$([ "$rc" -eq 0 ] && echo 0 || echo 1)
```

它只认 `fails=` 一类收尾；标准壳 `device_gate_shell.sh:270-292` 还会把「带理由的 SKIP(exit 77)」折 `fails=0`。
`root=""` 时 `WT=$HOME/hermes_space/hermeslink`（主仓）。hlopd 只跑治理壳：`ops/hlopd.py:1961`
`if [ -f "$HL_CHECK_DIR/$g.sh" ]; then bash "$HL_CHECK_DIR/$g.sh"`（`HL_CHECK_DIR=<infra>/ops/checks`）。

### 2.2 当堂复现（沙箱无 venv，用 `/tmp/opencode/stubs` 占位 `aiohttp/asyncpg`）

**A) 同一手写壳 + 主仓本体**（`git archive main` 复刻主仓树；主仓工作树在沙箱只挂 `.git`）：

```
$ WT=/tmp/opencode/main-tree PYTHONPATH=/tmp/opencode/stubs bash <infra>/ops/checks/device_gw_restart.sh
  File "/tmp/opencode/main-tree/gw/tests/device_gw_restart.py", line 127, in main   ← env = tokens()
  File ".../device_gw_restart.py", line 55, in tokens                                ← ENV_FILE.read_text()
FileNotFoundError: [Errno 2] No such file or directory: '/home/user/.hermes/hermeslink-gw-staging.env'
fails=1
shell_rc=1
```

主仓旧本体（无 `summary`/`_bootstrap`）在**任何断言之前**就早退、无 `fails=` 行 ⇒ 手写壳按 `rc!=0` 折 `fails=1`
（0.3s，与 §1.1 逐字一致）。

**B) 同一手写壳 + 工位本体（`lane/android-8`）**：

```
$ WT=/home/user/hermes_space/wt/android-8 PYTHONPATH=/tmp/opencode/stubs bash <infra>/ops/checks/device_gw_restart.sh
SKIP  device_gw_restart: 会真重启生产网关（所有经网关的会话中断）——设 HERMESLINK_GATE_ALLOW_GW_RESTART=1 才跑
fails=0
fails=0
shell_rc=0
```

**C) 同一手写壳 + `lane/android` 树 + 工位本体**（验证「只要那个文件对了，落位到 lane/android 即绿」）：

```
$ WT=/tmp/opencode/lane-android-tree PYTHONPATH=/tmp/opencode/stubs bash <infra>/ops/checks/device_gw_restart.sh
SKIP  device_gw_restart: ...
fails=0
fails=0
shell_rc=0
```

**⇒ 关键读数：同一手写壳，只换被测本体，`fails=1 → fails=0`。产品侧修复已足以让裸口径转绿；唯一前置 = 把它并进落位分支。**

### 2.3 环境/树态：出货错位（构树事实）

```
main:gw/tests/device_gw_restart.py            blob 71573056af32  （239 行；无 summary/_bootstrap）
lane/android:gw/tests/device_gw_restart.py    blob 71573056af32  （同上）
lane/android-8:gw/tests/device_gw_restart.py  blob 153833275dcb  （313 行；=`wt/android-8` 磁盘本体）
```

工位本体两条 SKIP 分支都先 `summary()` 再 `return 77`（`gw/tests/device_gw_restart.py:213-217` / `:218-222`）；
`summary()`（`:104-115`）打 `fails=N`；`tokens()`（`:127-137`）`except OSError` 兜底并回退 `devhost.env_value` —— 旧手写壳因此也认 `fails=0`。
`python3 -m py_compile gw/tests/device_gw_restart.py` → OK；`bash -n …/ops/checks/device_gw_restart.sh` → OK。

### 2.4 结构性落位错配（这一类为什么反复发生）

```
lane/android   = 41836be   （=`f0e109d` + 1 条 M-804 报告）
lane/android-8 = 362f27f   （=`f0e109d` + 108 条；本工位分支）
$ git rev-list --count lane/android..lane/android-8   → 108   （108 条提交搁浅在溢出槽）
```

自动落位器 `ops/autoland.sh:87` 用 `lane_attempts.lane` 调 `lane_land.sh <lane> <story>`，
`lane_land.sh:89,102` 只 `git merge lane/$LANE`。本单 lane=`android` ⇒ **只并 `lane/android`**，
而修复在 `lane/android-8`。今日 #887/#888/#852/#883/#870… 全部是这一条根因的机械残差：

```
gw/tests/device_gw_restart.py     : 3 条搁浅提交（f324c72/31088b6/b2b4d92）
gw/tests/device_app_not_prod.py   : 1
gw/tests/device_keyboard_scroll.py: 1
gw/tests/device_reply.py          : 3
gw/tests/device_approval_shade.py : 1
gw/tests/device_storage_cleanup.py: 1
```

## 3. 处置（判据不动）

1. **主线「验收口径 = 绿」不可能在 lane 内自证**：裸口径判**主仓**，lane 对主仓只读。
2. **本实例把 `device_gw_restart` 的修复就地落到落位分支 `lane/android`**（唯一被 `lane_land` 合并的分支）——
   内容 = 工位本体 `gw/tests/device_gw_restart.py`（blob 1538332，已 §2.2 实测经旧手写壳 `fails=0`）。
   这是「清干净根因」的动作：不是补一处壳，而是让**搁浅的修复进到会被合并的那条分支**。
3. 治理仓把 `device_gw_restart.sh` 换标准壳是**可选后续**（本 lane 无权动 `ops/`）：换壳后本体仍必须带 `fails=` 收尾，
   而 §2.2 已证「修好本体 + 旧壳」即可绿，故换壳不是本单的前置。

## 4. 改了哪些文件

- `gw/tests/device_gw_restart.py`（落到 `lane/android`）：工位既有修复本体，**0 行新的断言/阈值**（`summary()`=收尾行、
  `_bootstrap()`=解释器自举、`tokens()`=`except OSError` 兜底）；`git diff` 对 main 只含这三类机制收尾，断言一字未改。
- `gw/tests/M-805-android-8-20261208-verify.md`（本报告）。
- 未动 `app/`、`gw/hermeslink_gateway/`、`ops/`、`macos/`、`ios/`；未读/打印任何密钥类文件或网关 env 值。

## 5. 抖动记账（P=passed / F=failed）

| 扫档 | 目标 | device_gw_restart | 读法 |
|---|---|---|---|
| `nightly-20261201-111913` | gavin@m1 | **P** 50s | 健康窗口 |
| `nightly-20261202-033000` | gavin@m1 | **P** 43s | 健康窗口 |
| `nightly-20261203-033003` | gavin@m1 | **F** 363s | 坏扫窗口（同轮 11/14 红，含不碰设备的自检） |
| `nightly-20261203-094354` | gavin@m1 | **P** 70s（rc=77 skip） | 紧接一档、同靶回绿 |
| 12-08 当刻（`root=""`，主仓） | — | **F** `fails=1` 0.3s | 出货错位（§1.1） |
| 12-08 当刻（`--root <工位>`） | — | **P** `fails=0` 1.3s | 产品绿（§1.2） |

这道默认 SKIP（opt-in 才真跑），健康窗口 43–70s（跑器预热+立即 SKIP）即算过；`033003` 的 363s 是坏扫窗口，
**不是 6 条断言稳定红**。⇒ 无「同码单跑恒红」；红/绿只随**被测树**（主仓 vs 工位）变。

## 6. 未验证 / 边界（状态，非故障）

- **裸 `verify_cmd` 当堂绿**：需先把修复并进主仓，属于主仓动作（本 lane 对主仓只读）——本实例把修复放到了会被合并的
  `lane/android`，落位后即绿（§2.2-C 同口径已实测），但**在 lane 内无法产生该 run 的绿读数**。
- **真跑路径（opt-in + 真设备 + 真重启网关）未执行**：lane 铁律禁重启生产网关；沙箱无 `adb`/`psql`/`systemctl`/venv。
- 未跑完整设备扫（红线）；未重启服务、未发版、未推消息、未 `git push`。

**BLOCKED（验收绿在 lane 边界外）**：裸口径判**主仓**，lane 对主仓只读；本实例已把修复落到落位分支 `lane/android`，
但该 run 的绿只能由主仓动作（`lane_land`/autoland 合并）产生。产品缺陷层**无残留**（§2.2 同一手写壳换本体 `fails=1→0`），
未放宽任何判据/断言。
