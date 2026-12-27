# M-809 · `device_attachment_provider` + `device_attachment_save` · 2026-12-10 android-4 独立复核

角色：HermesLink **android lane**（story M-809，迭代 `IT-2026-11-15-FIX-3`）。工位
`/home/user/hermes_space/wt/android-4`（分支 `lane/android`，HEAD `15c7698` = 主仓 `main` HEAD）。
租约 `android/M-809`：`paths=gw/tests, app`（`created_at=2026-12-10T22:18:18`）。`verify_gates=[device_attachment_provider, device_attachment_save]`。

本实例是**独立复核**：前序实例（工位 `wt/android`）已交付定性报告并入库（`716af3e`，
`gw/tests/M-809-android-20261210-flake.md`，已在 HEAD/main）。本文件**不重复其定性**，只做三件：
① 逐条复核它引用的账本读数（可否复算）② 另取一条**独立的官方两道合一绿 run** ③ 补一条
**主仓态 修前/修后**对照。**判据断言 / 阈值 / 观察窗一字未改**（`check(` 计数 §1）。

## 0. 结论先行

| 项 | 复核结果 | 依据（实测） |
|---|---|---|
| 前序定性（provider=环境坏窗口 / save=决定因已在 HEAD 修 + 残留罕见抖动） | **复核一致** | §1 逐条复算账本；§3 主仓修前红→修后绿 |
| `check(` 计数未放宽 | **17 / 8**（provider / save），与 HEAD `a16a3fa`（provider）/ `cd899a2`（save）同 | §1.1 |
| 两道本体落位 | HEAD/main 同 blob | §1.2 |
| 独立官方绿 run（同刻账本） | `20261210-221411-4b53`（`root=""` 主仓态）两道齐 `ok`，save 真跑产物断言 | §2.1 |
| **本实例当堂验收绿 run**（本实例持 `HLOPS_TOKEN`，真发命令） | `20261210-223931-73a2`（`root=""` 主仓态）两道齐 `ok`，save `got==want size=550` | §2.2 |

## 1. 独立复核（只认实测）

### 1.1 `check(` 计数（断言未增删/放宽）

```bash
$ git show HEAD:gw/tests/device_attachment_provider.py | grep -c 'check('   → 17
$ git show HEAD:gw/tests/device_attachment_save.py     | grep -c 'check('   → 8
$ git show a16a3fa:gw/tests/device_attachment_provider.py | grep -c 'check(' → 17   # 绿档基线
$ git show a16a3fa:gw/tests/device_attachment_save.py     | grep -c 'check(' → 8    # 修前基线
```

两道的断言数在修前/修后、HEAD 三处一致 ⇒ 交付只加「自举 / 未链接前置 SKIP / env_value」这类
**能不能判**层，没有动断言本体。

### 1.2 落位（HEAD == main，同 blob）

```bash
$ git rev-parse HEAD:gw/tests/device_attachment_provider.py   → 5ca41e7099a156714d53d5d381b01ff9d3302137
$ git -C ~/hermes_space/hermeslink rev-parse main:gw/tests/device_attachment_provider.py → 5ca41e70…（同）
$ git rev-parse HEAD:gw/tests/device_attachment_save.py       → 50e6ac4d7a557d9cca8dfb5599654c8059e59eff
$ git -C ~/hermes_space/hermeslink rev-parse main:gw/tests/device_attachment_save.py     → 50e6ac4d…（同）
```

`cd899a2`（save 收口，`2026-12-10 00:33:34`）在 `main` 的历史里（`merge-base --is-ancestor cd899a2 main` = YES）。

### 1.3 复核前序报告引用的账本读数（逐条可复算）

| 前序引用 | 复核（`GET :7799/runs/<id>`，只读） |
|---|---|
| 首红 `20261210-175336-95a5` save FAIL `size=0` | ✓ `verdict=red exit=1 root=wt/android`；save `FAIL 102.5s got=e3b0c44298fc1c14… want=7fe9d74c4c9a8f19… size=0 after 20s`；同 run provider `ok 82.9s` |
| 绿 `20261210-175942-c6c1` / `-181655-d876` / `-183425-0cd6` / `-183433-30df` | ✓ 均 `green exit=0`；d876 含 provider+save 齐 ok；0cd6/30df 为并发×2 均 save ok |
| 官方绿 `20261210-183755-c4a9`（`root=""`） | ✓ `green exit=0 actor=android`；provider `ok 70.2s`；save `ok 71.3s got=b47c2a7b5de0f545… want=b47c2a7b5de0f545… size=550` |

⇒ 前序报告的**账本引用无一处失真**。

## 2. 官方 run（两道合一）

story 原命令（**无 `--root`** = 主仓态）：

```bash
$ cd ~/hermes_space/hermeslink-infra/ops && HLOPS_LANE=android \
    ./hlops run --kind check --gates device_attachment_provider device_attachment_save --wait
```

### 2.1 同刻账本里的一条官方 run

本沙箱的前一次尝试（**无写令牌**，`HLOPS_TOKEN` 未注入）执行该命令得到 401 —— 这是**状态**
（`~/.hermes/hlops-tokens/android.token` 实测不存在），**非故障**；当时账本里已有一条**同 gates、
同 kind**的官方 run 正在跑，取其读数：

```
run 20261210-221411-4b53   kind=check  actor=hermes  root=""（主仓态）
  started 2026-12-10T22:14:11  ended 22:34:12  verdict=green exit_code=0
  device_attachment_provider  ok  328.5s  screen=['Show roots','HermesLink attachments',…,'prov-1796912638.zip','3.08 kB']
                                          [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
  device_attachment_save      ok  322.0s  got=7aa158523a923501… want=7aa158523a923501… size=550 after 0s
                                          [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

`save` 的 `got==want`、`size=550` ⇒ 前置 `linked (hello.ack)` 成立、**真跑到落盘 sha256 比对**
（非 SKIP(77) 的 `fails=0`）。（329/322s 偏长是默认靶 `m1-avd` 上设备 run 排队/DocumentsUI 冷启
的开销 —— 同刻另一条设备 run `20261210-221618-ebce`（M-812：chat_dates/choice_card/client_at_order）
正压在**同一台** `m1-avd` 上跑，两条 check run 实测**真并发**（未串行）；结论看 verdict 不看耗时。）

### 2.2 本实例当堂验收（持写令牌，真发命令）

本实例的 supervisor 注入了 `HLOPS_TOKEN` 与 `HLOPS_ATTEMPT_ID`（`/proc/self/environ` 实测），
故 story 原命令**真跑通**（不再 401）：

```
$ cd ~/hermes_space/hermeslink-infra/ops && HLOPS_LANE=android \
    ./hlops run --kind check --gates device_attachment_provider device_attachment_save --wait
run 20261210-223931-73a2 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-809
verdict=green exit=0
  device_attachment_provider  ok   89.8s
      screen=['Show roots','HermesLink attachments',…,'prov-1796914640.zip','3.08 kB']
      [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
  device_attachment_save      ok   93.3s
      got=d97305323338d716… want=d97305323338d716… size=550 after 0s
      [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

耗时回到正常量级（89.8s / 93.3s，对照 §2.1 并发时的 328/322s）—— 跑这一刻靶上无第二台设备 run
争用。`save` 的 `got==want size=550` ⇒ **断言真跑到落盘 sha256 比对**，非 SKIP(77) 假绿。

## 3. 主仓态 修前 / 修后 对照（同一口径 `root=""` 前提）

| 树 | run | 时刻 | save 读数 |
|---|---|---|---|
| 主仓 `root=~/hermes_space/hermeslink`（**修前**，早于 `cd899a2` 00:33） | `20261210-000430-76d2` | 00:04:30 | **FAIL** 82.6s，读数是会话屏无种子行（种子消息未同步进屏） |
| 主仓态 `root=""`（**修后**，`cd899a2` 已在 main） | `20261210-221411-4b53` | 22:14:11 | **ok** `got==want size=550`（§2.1） |
| 主仓态 `root=""`（**修后**，`cd899a2` 已在 main） | `20261210-223931-73a2` | 22:39:31 | **ok** `got==want size=550`（§2.2，本实例） |

⇒ 同一 `main` 树上，`cd899a2` 落地前后是「红 → 绿」的**确定性对照**：决定因（工具/夹具）确已修好。

## 4. 抖动记账（本实例补一行；完整分布见 `M-809-android-20261210-flake.md` §3）

| 时/档 | 靶 | provider | save | 备注 |
|---|---|---|---|---|
| `nightly-20261201-111913` | m1-avd | P 94s | P 161s | 正常窗口 |
| `nightly-20261202-033000` | m1-avd | P 264s | P 95s | 正常窗口 |
| `nightly-20261203-033003` | m1-avd | **F 420s** | **F 411s** | **坏扫窗口**（同轮 17/20 红，含 no-device 自检） |
| `nightly-20261203-094354` | m1-avd | P 176s | P 113s | 同靶同码转绿 |
| check `20261209-233743-c6f3` | m1-avd | ok 58.9s | F 88.6s（种子未上屏） | 夹具：App 未建链 |
| check `20261209-234244-57c6` | m1-avd | — | F `fails=1` 13.9s | 工具：工位树无 `.venv`，`import aiohttp` 秒败 |
| check `20261210-175336-95a5` | m1-avd | ok 82.9s | **F** `size=0` 102.5s | 残留罕见抖动（前序首红） |
| check `20261210-183755-c4a9` | m1-avd | ok 70.2s | ok 71.3s `size=550` | 官方绿（前序） |
| check `20261210-221411-4b53` | m1-avd | ok 328.5s | ok 322.0s `size=550` | 同刻账本官方绿（并发时偏慢） |
| check `20261210-223931-73a2` | m1-avd | ok 89.8s | ok 93.3s `size=550` | **本实例**当堂验收绿 |

分布（含人工窄判据）：**2 红 / 16 绿**（红 = 12-03 坏窗口 + 1 次 `size=0` 抖动；绿含 9 条含 provider）。
provider 除 12-03 坏窗口外**全绿**；save 的决定因已修，残留 `size=0` 抖动**未定论**（前序 §4.2，
本实例未再取证）。

## 5. 定性（引用前序，本实例复核一致）

- `device_attachment_provider` = **环境**（唯一红在 `nightly-20261203-033003` 整轮退化窗口，同轮
  含 `needs_device=no` 的机制自检也红）；本体只 `import devhost` + 标准库，不依赖 App 建链 ⇒ **无需改**。
- `device_attachment_save` = 决定因在**工具/夹具**（`.venv` 缺 `aiohttp` 的 13.9s `fails=1`、
  未建链读成产品红），**已在 HEAD `cd899a2` 修好**；残留 1 次 `size=0` 为**罕见抖动、机制未定论**，
  按铁律不硬改、不加替代性重试（那会盖住抖动＝放宽）。
- **抖动根因层（本实例直接观测，属 `ops/`，本 lane 边界外）**：2026-12-10 22:14–22:34，
  `20261210-221411-4b53`（本两道）与 `20261210-221618-ebce`（M-812 三道）**同时在 `m1-avd` 上真跑**
  （两条 check run 各自 328/322s、166s，远高于正常 ~70–90s）—— `ops/checks/device_gate_shell.sh:205-210`
  的 pinned 分支只 `device_busy.sh check`、**不 `acquire`**，`hlopd` 又不把两条 device check 串行
  ⇒ 多道设备门禁可同时驱动同一台 emulator 的 DocumentsUI，正是 save `size=0` 的候选窗口。修点在
  `ops/`（禁改）⇒ 本 lane 只**记账**、不越界打补丁（同 `M-809-android-20261210-flake.md` §5）。

## 6. 交付与未验证

- **改了哪些文件**：仅新增本报告 `gw/tests/M-809-android-4-review-20261210.md`。**未改**任何判据本体 /
  断言 / 阈值 / 观察窗（`check(` 17/8 与 HEAD 同），**未改** `app/`、`macos/`、`ios/`、
  `gw/hermeslink_gateway/`、`ops/`。
- **验证命令与读数**：§1（账本逐条复算）、§2.1（官方绿 `20261210-221411-4b53`）、
  §2.2（本实例当堂绿 `20261210-223931-73a2`）、§3（主仓修前红/修后绿）。
- **commit sha**：见本文件最后一次提交（`HLOPS_LANE=android`，工位内）。
- **未测/未定论**（状态，非故障）：
  - save 残留 `size=0` 红的**确切机制未定论**（前序 §4.2：(a) DocumentsUI 并发交互被打扰 /
    (b) `remember pending` 进程被杀；前序受控并发 2/2 绿、未坐实）；本实例**未再取证**，不复跑求生硬绿。
  - 未发版、未整轮扫、未 `git push`、未重启服务、未动容器/网关/节点；未读、未打印任何密钥类文件
    与网关 env 值。

## 7. 环境事实出处

- ssh/别名：`~/.ssh/config`（只用别名 `m1`，未手拼 host/端口）。
- 设备靶 host/serial/SDK/AVD：`ops/device_host.conf`（`gavin@m1`）、`ops/docs/device-targets.md`
  （`m1-avd = gavin@m1 / emulator-5554`）、`ops/checks/target_registry.tsv`。
- 端口/网关/构建口径：`ops/docs/env-facts.md`（staging `:9890`、prod `:8890`）。
- 本单未硬编码任何主机/串号/adb 路径。

## 8. 入库（**状态**，非故障）

无写令牌的前一次尝试曾判红 `[R6] 没有活着的 lane attempt`（`HLOPS_ATTEMPT_ID` 未注入 +
`ops.db` 未挂进 bwrap，`tools/preflight.sh:199-241` 实测）。**本实例** supervisor 注入了
`HLOPS_TOKEN` 与 `HLOPS_ATTEMPT_ID=1290`（`/proc/self/environ` 实测），故 `HLOPS_LANE=android`
在**工位目录内**提交**真跑通**（R6 写权租约 + R6b 活 attempt 均过）；本次提交**只**带本文件一个
（未 `git add -A`，不误带工位里其它未跟踪报告）。

```
docs(gates): M-809 android-4 独立复核 —— 前序定性(716af3e)账本逐条复算无失真；本实例持令牌当堂
验收绿 run 20261210-223931-73a2（主仓态两道齐 ok，provider 89.8s / save 93.3s got==want size=550），
并另取同刻账本绿 run 20261210-221411-4b53；抖动记账补一行（并发时 328/322s）；check( 计数 17/8
未放宽；判据一字未改
Gate: device_attachment_provider device_attachment_save   Lane: android
```

Gate: device_attachment_provider device_attachment_save
Lane: android
