# M-1088 · device_list 窄判据复跑仍红（**新签名、换了断言**）· android-13 · 2026-12-16（第四读）

story `M-1088`（android lane，`verify_gates=[device_list]`）。工位 `/home/user/hermes_space/wt/android-13`，
分支 `lane/android-13`，接手 HEAD `a95c762`（修复本体 `430a816` 已在树）。判据（唯一验收口径）：
`ops/hlops run --kind check --gates device_list --wait → 绿`。
本 attempt **未改任何产品代码 / 判据壳 / 断言 / 阈值**，只取值并交回；未改 `gw/tests/device_list.py`。

## 0. 结论一句话

同一工位、同一靶型，官方窄判据在 **11:58 是绿**（`20261216-115825-e578`），到 **12:13 复跑转红**
（`20261216-121356-4fdb`，exit=1）。**红在一条与 #1183 原始签名不同的断言**：
`gw/tests/device_list.py:699 被吊销的设备从列表消失`（本轮自动开了新单 **#1250**，signature `check:device_list`）。
#1183（组头 `页 None`）已闭环；本红是「吊销后列表未在 20s 有界窗口内刷掉」的**竞态型**断言，
且与本 attempt 并发的长设备扫共用了 staging 网关（`127.0.0.1:9890`）。

## 1. 前后读数（run id / 耗时 / 期望 vs 实测）

| 项 | run | 期望 | 实测 |
|---|---|---|---|
| 前（官方绿） | `20261216-115825-e578` | green | **green** exit=0 159.1s `ok  HTTP 401 (first=401) [target=mini3-avd serial=emulator-5554 model=sdk_gphone64_arm64]` |
| 中（未给靶，被准入拒） | （无 run） | —— | `{"error":"device_run_serialized","kind":"check","gates":["device_list"],"reason":"已有 sweep 进程在跑（pid=1309642，靶=?:emulator-5554）"}`（**状态**：调用方未给靶 ⇒ hlopd 保守判冲突，`ops/hlopd.py:2105-2110/2147`） |
| 后（本 attempt，显式靶 mini3） | `20261216-121356-4fdb` | green | **red** exit=1 206.2s `device_list FAIL … [target=mini3-avd serial=emulator-5554 model=sdk_gphone64_arm64]` |

后读数的 gate_row（账本原样）：
```
device_list  FAIL  . | emu64a | Sign out | Android 14 · sdk_gphone64_arm64 · App 0.7.104 | Last seen 12:16 |
GateTest-94439 | Sign out | Android 14 · App 0.3.0-dev | Last seen 12:15 | emu64a | This d   [target=mini3-avd …]
```
复跑命令（当场，显式靶——同先前绿轮的口径，也是为了绕开上面的保守冲突）：
```
HLOPS_LANE=android ops/hlops run --kind check --gates device_list \
  --root /home/user/hermes_space/wt/android-13 --dev-host mini3 --dev-serial emulator-5554 --wait
```

## 2. 红的断言定位（可复核）

账本对红 run 取**最后一条 FAIL** 的 detail（`ops/hlopd.py:1432-1447 check_run_reading`）。该 reading：

* 长度 **180**、`GateTest-94439`（= `device_list.py:56 GUEST`）落在 **index 90**、前后各 90 字 ——
  与 `gw/tests/device_list.py:698 context = text[max(0, hit_at-90):hit_at+90]` **逐字同形**（实测 `len=180, idx=90, before=90, after=90`）。
* 该 context 只喂给 `:699 check("被吊销的设备从列表消失", hit_at < 0, context)`，且上下文里带
  `Sign out` / `Last seen 12:15` ⇒ 是**列表行仍在屏**（不是提示条/确认框/通知里的名字）。

⇒ FAIL = 「App 里吊销 GUEST 后，`devices_view()` 有界等 20s（`:680-683`），那一行仍在屏」。

## 3. 区分证据（状态 / 断言口径 / 真缺陷）

- **不是 #1183 的签名**：#1183 记的是 `组头与网关的已连接数一致 → 页 None / 服务端 288`（组头读不到）。
  本红是**另一条**断言（吊销行未消失），gate 名同、签名不同 → 新单 #1250（recur_count=1）。
- **不是本夹具修引入的**：`430a816` 只改 `devices_view()` 的收行判据；该改动只会让 `:697 text` **少**含
  GUEST（页首收手）⇒ 对 `:699` 只会造成**假绿**，不会造成假红。故本红方向不指该修复。
- **同码同靶 16 分钟前是绿的**：`20261216-115825-e578`（同工位 HEAD、同 `mini3-avd`）verdict=green ⇒
  门禁与修复本身可达全绿；`ops/state/sweep-nightly-20261216-010652-mini2-avd.json` 亦记
  `device_list.py ok 19/19 passed`。⇒ 不像确定性产品缺陷。
- **并发设备消费者在场**：accept-pump run `20261216-115906-9d2a`（`gates=["smoke_gates_isolate_device"]`）
  **11:59:06 起、本 attempt（12:13:56–12:17:22）期间仍在跑**（`GET /runs/…` `ended_at=None`）；
  该判据经 `sweep_guarded.sh` / `run_device_gates.sh` 驱动设备门禁。门禁 BASE = staging
  `127.0.0.1:9890`（`device_list.py:48`）为**全体共享** ⇒ 吊销落库→本组重拉（`devicesRevision`）的
  刷新腿与并发扫抢同一网关/设备。
- 该断言**自带竞态说明**：`device_list.py:675-679`「一次读早于刷新落地就是竞态 —— run
  `20261212-232143-7a70`」；本轮已带 20s 有界等仍超窗。
- **靶读数**：红 running 期间 `bash ops/dev.sh probe --all` → mini2/mini3/m1-avd/zte-real **ONLINE**、
  mini4 UNREACHABLE ⇒ 非「靶掉了」。同一读数里目标 App 由 0.7.102（11:15，前一轮）变为 **0.7.104** ⇒ 靶态有变动。

**归类（按现有证据）**：最一致的是**夹具/状态类**（并发设备扫 + 共享网关下的刷新竞态 / 靶态变动），
**非** #1183 原始签名、**非**由本次修复引入；但「真产品缺陷（吊销后 App 列表不刷新）」不能仅凭
单次读数排除。按 lane 铁律「红读数跑一次即停」，本 attempt **不再复跑**，交回由设备+网关空闲时的
干净复跑裁定（这正是 11:58 取绿的方式）。

## 4. 账本现状

- `#1183`：已**不在**开放单列表（`issues_total` 现 50）⇒ 原始红闭环。
- `#1250`（新）：`lane=android sev=P1 gate=["device_list"] signature=check:device_list recur_count=1`
  `runs=20261216-121356-4fdb`，`opened_at=2026-12-16T12:17:22`，`closed_at=null` ⇒ 由本 attempt 自动开出。

## 5. 改了哪些文件

| 文件 | 改点 |
|---|---|
| `gw/tests/M-1088-android-13-fourth-read-20261216.md` | 本报告（新增，仅此） |

**未改** `gw/tests/device_list.py`（保持 `430a816`）、未改 `ops/checks/device_list.sh`、未改任何断言/阈值；
未 push / 未整轮扫 / 未重启服务 / 未杀占用进程 / 未读或打印任何密钥值。

## 6. 未能验证的部分（状态，非故障）

- **本 attempt 未取到绿 run**：§1–§3，复跑转红在另一条断言上；未复跑第二次（红线不许空转）。
- **完整 check 输出（其余 FAIL 行）不可得**：红 run 日志在宿主 `~/hermes_space/hlopstate/runs/…`，沙箱未回挂
  （`hlopd` 也没有取日志的 HTTP 端点，`/runs/<id>` 只回 gate_rows）⇒ 只能读账本那一行 FAIL detail。
- 直连本体（`bash gw/tests/device_list.py`）在沙箱不可跑：`:518-522` 读不到
  `HERMESLINK_APP_TOKEN`/`HERMESLINK_DB_URL`（staging env 不在回挂）⇒ `SKIP(77)`。

## 7. 提交环境（R6 / R6b）

`HLOPS_LANE=android` 在工位目录执行；`HLOPS_ATTEMPT_ID=1549`、`HLOPS_TOKEN` 在场 ⇒ **R6b 走 lane attempt 分支**。
R6 由 `ops/preflight_lease.py` 按 staged 路径核，本提交仅在 `gw/`（租约前缀内）。

## 附：非设备复核读数（本 attempt 当场实跑）

| 项 | 命令 | 读数 |
|---|---|---|
| 语法 | `python3 -m py_compile gw/tests/device_list.py` | OK（rc=0） |
| 断言未动 | `grep -c 'check("' gw/tests/device_list.py` | **47** |
| 本体自检 | `python3 gw/tests/device_list.py --selftest` | **26/26 passed** |
| 设备靶 | `bash ops/dev.sh probe --all` | ONLINE=4 UNREACHABLE=1（mini4 not found） |
| 工作树 | `git status --short` | 干净（提交前） |

Gate: device_list
Lane: android
