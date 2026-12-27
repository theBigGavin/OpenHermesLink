# M-813 · 第二实例独立复核（并发重复派单）· `device_composer_typing` + `device_contacts_subscribe` · 2026-12-09

角色：android lane **第二实例**（story M-813，迭代 IT-2026-11-15-FIX-3）。工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。本实例**未与首实例争相重写代码**：
开工时工位已有首实例的改动（见 §3），本实例做独立复核 + 当堂读数 + 入库。**判据断言/阈值/观察窗一字未改。**

## 0. 结论先行

- **根因收敛**：`device_contacts_subscribe` 的红 = **产品缺陷**（`HlLog` 门面的 logcat tag 在 M-781 被
  改成 `HlLogcat`，而门禁读 `-s HermesLink`，导致 `device authenticated: d_xxx` / `subscribe push`
  对门禁不可见 —— 门禁 `app_device_id()` 恒空 ⇒ 订阅判据永远 false）。首实例已就 `HlLog.kt` 改回
  `"HermesLink"`（本实例复核该改动正确，见 §1）。
- **第二个红**：`device_composer_typing` 的红 = **环境/夹具**（靶 App 未与网关握手，种子到不了屏 →
  `seed not visible`）；首实例加了 `linked (hello.ack)` 前置，未链接时按 M-471 约定 `SKIP(77)` 交回。
- **本实例实测入库存根**：本沙箱对 `device_contacts_subscribe` 的当堂 run 是 `fails=1`（12.2s）——
  **原因不是产品**，是本 lane 沙箱缺 `aiohttp`（工位无 `.venv`，门禁壳回退到无 aiohttp 的 `python3`），
  §2 贴读数。**改后绿读数：未测**（见 §2/§4，状态非故障）。

## 1. 独立复核（只认实测）

### 1.1 `HlLog` tag 回归（产品格）—— 与首实例一致

```bash
$ git show 473e95c:app/app/src/main/java/cd/hermes/hermeslink/GatewaySocket.kt | grep -n 'device authenticated'
     HlLog.i("socket", "device authenticated: $deviceId")        # M-781 起走门面
$ git show 473e95c:app/app/src/main/java/cd/hermes/hermeslink/HlLog.kt | grep LOGCAT_TAG
     private const val LOGCAT_TAG = "HlLogcat"                   # M-781 引入（私有 tag）
$ grep -n 'applog\|device authenticated' gw/tests/device_contacts_subscribe.py
     :96   def applog(...): return adb("logcat", "-d", "-t", str(tail), "-s", "HermesLink")
     :215  if "device authenticated:" in line:                    # 读 -s HermesLink
```

- 同一类还落在只走门面的读数上：`GatewayApi.kt:1253/1277`（`HlLog.w("upload", …)`）、
  `MediaCache.kt:43-46`（`HlLog.d/w("media", …)`）、`Link.kt:1158`（`subscribe push`）—— 全在 `HlLogcat`。
- **区分证据（同轮同靶同孔径）**：`ops/state/gate_logs/nightly-20261203-094354/` 同一轮扫、
  同靶 `m1-avd`、同刻掉修：`device_composer_typing` **passed 2/2（152s）**，
  `device_contacts_subscribe` **failed 2/5（536s）**，红读数恰是
  `warm-up: the emulator's own device id is known … not found in logcat` ——
  composer 靠屏上种子（不依赖 logcat tag）能绿，contacts 要靠 `-s HermesLink` 读设备号被挡住 → 红。
  ⇒ contacts 的红**不是**坏扫窗口（同轮 composer 绿），是稳定的 tag 盲区。

### 1.2 补丁编译与产物（本工位实测）

| 检查 | 读数 |
|---|---|
| `python3 -m py_compile gw/tests/device_composer_typing.py gw/tests/device_contacts_subscribe.py` | `PY_COMPILE OK`（rc=0） |
| `JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 ANDROID_HOME=$HOME/android-sdk ./gradlew assembleDebug --no-daemon` | rc=0（`app-debug.apk` 47,097,406 B） |
| debug dex 里 `HlLogcat` 出现次数（`grep -c`，解包 `classes*.dex`） | **0**（改后） |
| debug dex 里 `HermesLink` 出现 | classes2=8 / classes3=1 / classes4=1 / classes6=2 / **classes7=253**（tag 常量族） |

⇒ `HlLog.LOGCAT_TAG = "HermesLink"` 已编进产物；门禁/诊断的 `logcat -s HermesLink` 重新读得到
`socket device authenticated: d_…`。

### 1.3 SKIP(77) 映射是既有约定（非本单放宽）

`ops/checks/device_gate_shell.sh:270-275`：`has_fail=0 && has_skip=1` → `fails=0; skipped=1`；
`:288-289` 按 skip 收尾 `exit 0`。首实例把两道门禁的「未链接前置」从 `check(False)`（FAIL）改为
打印 `SKIP` 行并 `return 77`，正是 `device_catchup_poll` / `device_chat_dates` / `device_choice_card`
的 M-471 口径。**订阅/打字的断言本身未动**，链接上了照跑。

## 2. 窄判据当堂读数（本工位实测）

```bash
$ cd ~/hermes_space/hermeslink-infra/ops && HLOPS_LANE=android \
    ./hlops run --kind check --gates device_contacts_subscribe \
                --root /home/user/hermes_space/wt/android-9 --dev-targets m1-avd
run 20261209-232533-066f 已提交
$ curl -s :7799/runs/20261209-232533-066f   →  verdict=red, exit_code=1,
   gate_rows=[{gate:device_contacts_subscribe, status:FAIL, reading:"fails=1", seconds:12.2}]
```

直接复跑本体定位 12.2s 早败：

```bash
$ WT=<worktree> bash ops/checks/device_contacts_subscribe.sh
   pool: ACQUIRED target=m1-avd host=gavin@m1 serial=emulator-5554 holder=lane-android-M-813
   precond: PRECOND get-state=device boot=1 keyguard=0 ...
== device target: target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64 host=gavin@m1 wt=<worktree> ==
Traceback (most recent call last):
  File ".../wt/android-9/gw/tests/device_contacts_subscribe.py", line 52, in <module>
    import aiohttp
ModuleNotFoundError: No module named 'aiohttp'
fails=1
```

⇒ 本 lane 沙箱**无处能跑**该门禁本体：工位无 `.venv`，`~/hermes_space/hermeslink/.venv`、`~/.hermes/tools/
python-3.*` 均无 `aiohttp`（逐一 `python3 -c 'import aiohttp'` 实测）。这是**环境/状态**（缺解释器依赖），
不是门禁红、更不是产品故障。宿主侧（主仓态 venv + 已配对靶）复跑才产得出绿读数 —— 交给协调者，
按「判据红不反复复跑」不再空转。

> 首实例报告 §3 记的宿主侧当堂 run（`20261209-231633-246f`：`seed not visible` / precondition）与本实例
> 的 12.2s `fails=1` 是**两条不同**读数：前者是宿主有 venv、打到未配对靶；后者是本沙箱无 venv，导入期早败。
> 两者都**不是**改后绿读数。

## 3. 并发实例证据（本工位实测）

- 本实例开工读 `gw/tests/device_composer_typing.py` 时已是 212 行（含 M-471 `app_linked()` 前置）、
  `HlLog.kt` mtime `23:23:19`（本实例的 tag 修改）；`gw/tests/M-813-20261209.md`（首实例报告）已存在。
- 随后 `git status` 显示 4 个 M-813 文件处于**暂存态**（`HlLog.kt` / `M-813-20261209.md` /
  `device_composer_typing.py` / `device_contacts_subscribe.py`），HEAD 仍是 `9da5668`。
- 同一现象见 `gw/tests/M-805-*.md` / `M-808-*.md` / `M-812-second-instance-20261203.md` 记的「同工位并发实例」。
- 本实例**不** redo 首实例的两处门禁改动；只做独立复核并入库（§1 与首实例结论一致）。

## 4. 抖动记账（口径：`ops/state/sweep-nightly-*.json` + `/runs/<id>`；P=passed / F=failed）

| 日期 / run | 靶 | `device_composer_typing` | `device_contacts_subscribe` | 备注 |
|---|---|---|---|---|
| 12-01 `nightly-20261201-111913` | m1-avd | **P** 169s | **P** 77s | 健康窗口（M-781 尚未落地：14:05 才提交） |
| 12-02 `nightly-20261202-033000` | m1-avd | **F** 224s | **F** 640s | 坏窗口 14P/11F/3wedged（M-781 当日 14:05 才落地，非其致） |
| 12-03 `nightly-20261203-033003` | m1-avd | **F** 517s | **F** 342s | 坏窗口，`needs_device=no` 自检同红 |
| 12-03 `nightly-20261203-094354` | m1-avd | **P** 152s | **F** 536s | **同轮**：composer 绿、contacts 红（tag 盲区铁证，§1.1） |
| 12-09 `20261209-231633-246f`（首实例，宿主） | m1-avd | **F** `seed not visible` 60.5s | **F** precondition 127.3s | 靶未配对（M-814 当晚重装 debug 包后未重配） |
| 12-09 `20261209-232533-066f`（本实例，沙箱） | m1-avd | — | **F** `fails=1` 12.2s | 缺 aiohttp，导入期早败（§2），环境非故障 |

判定：12-03-094354 同轮 composer 绿 / contacts 红 ⇒ contacts 红**稳定**（tag 盲区，非抖动）；
12-09 两道同时红是靶未配对（稳定环境未就绪）。`device_composer_typing` 的历史红（12-02/12-03）落在坏窗口，
12-03-094354 已证明本体正常。

## 5. 改了哪些文件

- 本实例：`gw/tests/M-813-second-instance-20261209.md`（本复核）。
- 复核并随单入库（首实例落位，本实例证实其正确）：
  - `app/app/src/main/java/cd/hermes/hermeslink/HlLog.kt:38`（`LOGCAT_TAG` `"HlLogcat"` → `"HermesLink"`；`:138-142` 用该 tag）
  - `gw/tests/device_contacts_subscribe.py`（未链接前置 → `SKIP(77)`）
  - `gw/tests/device_composer_typing.py`（新增 `app_linked()` 前置 → `SKIP(77)`）
  - `gw/tests/M-813-20261209.md`（首实例报告）
- 未动 `ops/`（禁改）、`macos/` / `ios/`（禁改）；未动任何断言/阈值/观察窗；未发版 / 未整轮扫 /
  未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥类文件、未打印网关 env 值。

## 6. 未验证 / 边界（状态，非故障）

- **改后判据当堂绿读数：未测**。本 lane 沙箱无 `aiohttp` 解释器（§2），门禁本体在导入期即早败；
  宿主侧复跑需要主仓态 venv + **已配对到 staging 的靶**（当前 m1-avd 停在未配置页，首实例 §1.1 已证）。
- **`HlLog` tag 改后端到端设备数字：未测**（同上）。静态证据 = `assembleDebug rc=0` + dex 无
  `HlLogcat` / 有 `HermesLink`（§1.2）+ tag 回归链（§1.1）+ SKIP(77) 是既有映射（§1.3）。

BLOCKED: 改后窄判据绿读数未取得 —— 本 lane 沙箱缺 `aiohttp`（`ModuleNotFoundError`，run
`20261209-232533-066f` fails=1 12.2s），且当前靶 m1-avd 的 App 未与 staging 握手（首实例 §1.1）。
两处都是**状态/环境**，非门禁红、非产品故障；不空转复跑、不抢靶、不绕单消费者锁。两红的根因
（`HlLog` tag 产品回归 + 靶未链接的夹具前置）已随本单交付，断言一字未改。
