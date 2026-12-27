# M-818 · android-9 独立定性 + 抖动记账 · 2026-12-11

角色：HermesLink **android lane**（story `M-818`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，租约 `android`（`paths=gw/tests,app`，
到期 `2026-12-11T14:02:47+08:00`，`HL_DEVICE_HOLDER=lane-android-M-818`）。
`verify_gates = app_fanout_backpressure_test, device_tall_bubble, device_typewriter,
device_typing_under_load, device_unread_pill, device_withdraw_image`。

> 本 attempt 的沙箱**无 hlopd 写令牌**（§1）；本报告只认**实测**：账本只读读数（`GET :7799`）、
> `sweep-*.json`、命令输出、文件行号。取不到读数处写「未测」。
> **本 attempt 未改任何断言 / 阈值 / 观察窗**。工位内另有**并发实例**改的 6 个本体（解释器自举，§4），
> 本报告独立复核它并保留其改动。

## 0. 结论先行（逐条定性）

| gate | 定性 | 依据（实测） |
|---|---|---|
| `app_fanout_backpressure_test` | **工具/解释器（lane 工位无 `.venv`）** | 6 次 `actor=ops root=""`（主仓 `.venv`）**全绿**（3.5–7.8s，§2）；工位态 `actor=android root=…/wt/android-9` 秒红 `fails=1`（§1.1：壳回退系统 `python3` 缺 `aiohttp`）。**已在工位复绿**：run `20261211-120826-5e0c`（6.2s，`stalled=['-']`） |
| `device_tall_bubble` | **环境/靶态抖动**（m1-avd） | 12-11 6 次 ops 跑：5 红 `mean_diff≈35.6`、1 绿（`0.00`，10:05）；12-03 `nightly-20261203-094354` 同靶同包**绿 229s**（§2）。非确定红 |
| `device_typewriter` | **环境/夹具抖动** | 12-11 6 次：3 红（`seed line not visible after deep-link open` ×2、`seen=False still_there=False` ×1）、3 绿；12-03 `094354` 绿 117s |
| `device_typing_under_load` | **绿（非红）** | 12-11 6 次**全绿**（`B janky≈85% vs A≈85%`）；12-03 `094354` 绿 263s |
| `device_unread_pill` | **环境**（设备未建链） | 12-11 1/6 红，红那一次读数含 `Tunnel · connecting`（未链接）；其余绿时含 `Tunnel · linked` |
| `device_withdraw_image` | **夹具/环境抖动** | 12-11 2/6 红（`snack=''` 计时窗、`screen=[]` 空 dump）；其余 4 次 `ok` |

- **判据口径未错、断言未放宽**：本轮未动任何断言/阈值/观察窗（§4：6 体 `check(` 计数与 HEAD 逐一相等）。
- **消费方注意**：§2 的 12-11 单跑全部 `actor=ops root=""` ⇒ 默认靶 `ops/device_host.conf` 首行
  `gavin@m1` = **m1-avd**（读数带 `target=m1-avd … model=sdk_gphone64_arm64`）；红/绿都落在这一台。

## 1. 官方 verify 当堂读数：本 attempt 401（无写令牌）——状态，非故障

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check --gates app_fanout_backpressure_test --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

实测：本沙箱 `env | grep -i HLOPS` 只有 `HL_DEVICE_HOLDER=lane-android-M-818`；
`ls ~/.hermes/hlops.token` / `ls ~/.hermes/hlops-tokens/` 均 `No such file or directory`
（bwrap `mountinfo` 未回挂这两条路径）。读接口正常：`GET :7799/health` → `{"ok": true}`；
`GET :7799/status` 通，本 lane 租约在。按 lane 铁律：拿一次读数即停，**不空转复跑**、不抢靶、不绕锁。

### 1.1 为何 `app_fanout_backpressure_test` 在工位秒红

`ops/checks/app_fanout_backpressure_test.sh:16-17` 取被测树 `.venv`，缺了回退 `command -v python3`：

```bash
WT="${WT:-${HL_RUN_ROOT:-$HOME/hermes_space/hermeslink}}"
PY="$WT/.venv/bin/python"; [ -x "$PY" ] || PY="$(command -v python3)"
```

- 工位 `wt/android-9` **无 `.venv`**（实测 `ls .venv` = 无）⇒ `PY=$(command -v python3)` = `/usr/bin/python3`（3.10.12）。
- 实测 `/usr/bin/python3 -c "import aiohttp"` → `ModuleNotFoundError: No module named 'aiohttp'`
  ⇒ 本体在 `import aiohttp` 前秒败，壳把 `rc≠0` 兜底成 `fails=1`（无靶标注）。
- 账本对照：`actor=ops root=""` 的 6 次里 `app_fanout` 全绿（其 `WT` = 主仓 `.venv`）。

读法：工位态那条 `fails=1`（run `20261211-120340-ac92`，1.9s，`root=…/wt/android-9`）是**启动解释器**假红
（issue `#1049`），与产品/设备无关。

## 2. 账本权威读数 + 抖动记账（只读 `GET :7799`）

### 2.1 12-11 同一批（`actor=ops root=""`，默认靶 m1-avd）—— 6 道逐格

| run（起） | app_fanout | tall_bubble | typewriter | typing_under_load | unread_pill | withdraw_image |
|---|---|---|---|---|---|---|
| `20261211-094553` 09:45 | ok 3.5s | **FAIL** `mean_diff=35.62` 87s | **FAIL** `seed line not visible` 17s | ok 99s | ok 189s | ok 263s |
| `20261211-100553` 10:05 | ok 6.8s | ok `0.00` 82s | ok 65s | ok 101s | **FAIL** `Tunnel · connecting` 156s | ok 267s |
| `20261211-102437` 10:24 | ok 4.3s | **FAIL** `mean_diff=36.37` 104s | **FAIL** `seen=False still_there=False` 69s | ok 115s | ok 176s | ok 280s |
| `20261211-103707` 10:37 | ok 7.8s | **FAIL** `mean_diff=35.73` 118s | **FAIL** `seed line not visible` 18s | ok 105s | ok 188s | **FAIL** `snack=''` 314s |
| `20261211-110408` 11:04 | ok 4.0s | **FAIL** `mean_diff=36.12` 110s | ok 73s | ok 135s | ok 167s | ok 318s |
| `20261211-111738` 11:17 | ok 3.8s | **FAIL** `fab=False left_tail=True mean_diff=20.99` 251s | ok 110s | ok 277s | ok 292s | **FAIL** `screen=[]` 284s |

（12-11 工位态两条：`20261211-120340-ac92` app_fanout **FAIL** `fails=1` 1.9s[无令牌解释器]；
`20261211-120826-5e0c` app_fanout **ok** 6.2s[并发实例加自举后]。）

### 2.2 历史冒烟档（同靶 gavin@m1 / emulator-5554）

| sweep / main_sha | app_fanout | tall_bubble | typewriter | typing_under_load | unread_pill | withdraw_image | 整轮 |
|---|---|---|---|---|---|---|---|
| `nightly-20261201-111913` / `4d1fe25190` | **P** 66s | **F** 247s | **F** 198s | **P** 146s | **F** 414s | **F** 601s | 115 道 / 34 红（宽坏窗口） |
| `nightly-20261203-033003` / `f9e6c12b76` | **F** 9s | **F** 258s | **F** 126s | **F** 11s | **F** 8s | **F** 9s | 65 道 / 31 红（末段退化簇，末 4 道秒红） |
| `nightly-20261203-094354` / `b76d7fdf24` | **P** 108s | **P** 229s | **P** 117s | **P** 263s | **P** 545s | **P** 323s | 133 道 / 20 红 |

- **同靶同包一会儿六红、一会儿六绿**（`033003` 全红 vs 4 小时后 `094354` 全绿）⇒ 非确定产品缺陷。
- `033003` 的 `app_fanout/typing_under_load/unread_pill/withdraw_image` 是 **8–11s 秒红**（未及断言 = 网关/设备态），
  与 12-11 的秒级 `app_fanout`（工位解释器）**不同源**，不可混为一谈。

### 2.3 挂单（`GET :7799/status` → `issues`）

`#1045` tall_bubble（recur 6）、`#1046` typewriter（4）、`#1047` unread_pill（2）、
`#1048` withdraw_image（3）均 `lane=ops`、`since 12-11 10:00–10:49`；
`#1049` app_fanout（recur 1，since 12:03:42，`root_cause=fails=1（最近一次 20261211-120340-ac92）`）。

## 3. 逐条定性

1. **app_fanout_backpressure_test → 工具/解释器**（§1.1）。产品链路无缺件：6 次主仓态全绿。
2. **device_tall_bubble → 环境/靶态抖动**。12-11 五次红读数集中在 `mean_diff≈35.6`（`35.62/36.37/35.73/36.12`
   + `20.99`），一次绿 `0.00`；12-03 `094354` 绿 229s。35px 量级与本体注释里的「一行打字指示器」
   （`12dp×2.75≈33px`）同量级，但**同靶同包能过** ⇒ 只能定性为「靶态/时序抖动」，**不据此改断言**
   （改测法=放宽/改口径，本单不做；要的是逐道原文，见 §6 边界）。
3. **device_typewriter → 环境/夹具抖动**。红是 `seed line not visible after deep-link open`（打开态没就绪）
   或 `seen=False still_there=False`（ghost 未观测）；12-03 绿。
4. **device_typing_under_load → 绿**。12-11 6/6 绿 + 12-03 绿。
5. **device_unread_pill → 环境**。唯一红（10:05）读数含 `Tunnel · connecting`（设备**未链接**网关），
   绿时含 `Tunnel · linked` ⇒ 先决条件不满足，不是「未读胶囊」产品缺陷。
6. **device_withdraw_image → 夹具/环境抖动**。`snack=''`（snackbar ~4s vs 一次 dump 2–3s，计时竞态）
   / `screen=[]`（`dev("dump")` 返空 = 设备端 UI dump 本次没出来）；其余次 `ok`。

## 4. 并发实例 + 独立复核（保留其改动）

**同工位并发写**（与 M-803…817 记载的「并发重复实例」同现象）：本 attempt 期间观测到 6 个本体被
**外部**写入（`mtime 12:07:10–12:07:58`，本容器 `ps` 内无第二个写方）：

| 文件 | mtime | 改动 |
|---|---|---|
| `gw/tests/app_fanout_backpressure_test.py` | 12:07:10 | 解释器/依赖自举（`REPO`/`VENV_PY`/`SRC_REPO`/`VENV_SP`/`_deps_ok`/`_bootstrap`） |
| `gw/tests/device_tall_bubble.py` | 12:07:28 | 同上 |
| `gw/tests/device_typewriter.py` | 12:07:41 | 同上 |
| `gw/tests/device_typing_under_load.py` | 12:07:46 | 同上 |
| `gw/tests/device_unread_pill.py` | 12:07:52 | 同上 |
| `gw/tests/device_withdraw_image.py` | 12:07:58 | 同上 |

本 attempt **保留**该改动并逐条独立复核（只读/离线）：

| 检查 | 读数 |
|---|---|
| `git diff --stat` | 6 files changed, **461 insertions(+), 0 deletions(-)**（纯新增） |
| 断言计数 `grep -cE '^\s*check\('`（HEAD vs 现） | fanout 6=6、tall 5=5、typewriter 8=8、typing 4=4、unread 12=12、withdraw 9=9 |
| `python3 -m py_compile`（`/usr/bin/python3` 3.10.12）× 6 | **6/6 `rc=0`** |
| `~/.hermes/tools/python-3.14.9+20261021…/bin/python3 -m py_compile` × 6 | **6/6 `rc=0`** |
| re-exec 接缝（合成候选 `HERMESLINK_SRC_REPO=/tmp/opencode/fakevenv`）× 6 | 6/6 打印 `lacks aiohttp/asyncpg — re-exec under …` 且 `FAKE-REEXEC argv=-u <本体>` |
| 当堂账本反证 | 加自举后 run `20261211-120826-5e0c`（`actor=android root=…/wt/android-9`）`app_fanout` **ok 6.2s** |

读法：并发实例把「工位无 `.venv` ⇒ 秒红」这条**工具层**根因修掉（与 M-817 `device_stop_button`
同口径），断言一字未动；`app_fanout` 已用它复绿。设备 5 道仍按 §2/§3 是**抖动**，不因自举而变。

## 5. 改了哪些文件

- **新增** `gw/tests/M-818-android-9-20261211-independent.md`（本报告）。
- **保留（非本 attempt 写）**：§4 的 6 个本体解释器自举改动；本 attempt 未再编辑它们。
- 未动 `app/`、`gw/hermeslink_gateway/`、`macos/`、`ios/`、`ops/`（`ops/` 为治理仓，只读面）。

## 6. 未验证 / 边界（状态，非故障）

- **官方 6 道组合 verify 当堂绿：未测（本 attempt）** —— 沙箱无 hlopd 写令牌（§1），按铁律不空转复跑。
  协调者/`lane_accept` 在主仓态复跑 `ops/hlops run --kind check --gates <6 道> --wait` 即可定论。
  已知：加自举后单道 `app_fanout` 已在工位态复绿（`5e0c`）。
- **5 道设备的逐道 FAIL 原文：未测** —— 本 attempt 无令牌、无法起 `--kind check` 设备 run；
  账本 `reading` 只有汇总行（§2）。要区分 tall_bubble 的 `mean_diff≈35.6` 是「打字行时序」还是
  「stream 后未钉底」，需要 `ops/state/gate_logs/<run>/` 的逐道原文（M-799 落盘）——不在本 attempt 可读面。
- **真靶端到端数字（截图/字节/ms）：未测** —— 同上。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥类文件、
  未打印网关 env 值。

BLOCKED: 官方 6 道组合验收当堂绿读数**未取得**（沙箱无 hlopd 写令牌，`ops/hlops run …` 恒 401，
§1，状态非故障）。已交付：6 道逐条定性（`app_fanout`=工位解释器假红、其余=靶态/夹具抖动、`typing_under_load`=绿）
+ 12-11 六档 + 12-01/12-03 三档抖动记账 + 并发实例解释器自举的独立复核（`app_fanout` 已在工位态复绿 `5e0c`），
**断言/阈值/观察窗零改动**。
