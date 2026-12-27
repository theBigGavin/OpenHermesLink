# M-809 · 当堂复现 + 逐条定性 · `device_attachment_provider` / `device_attachment_save` · android-4 · 2026-12-11

角色：HermesLink **android lane**（story M-809，`verify_gates=[device_attachment_provider, device_attachment_save]`）。
工位 `/home/user/hermes_space/wt/android-4`（分支 `lane/android`，HEAD `76a2eba` = 主仓 `main` HEAD）。
租约 `android/M-809`：`paths=gw/tests,app`，`HL_DEVICE_HOLDER=lane-android-M-809`。
本实例持 `HLOPS_TOKEN` + `HLOPS_ATTEMPT_ID=1293`，story 原命令**真发得出去**。

本文件是**新增的一次当堂复现**（不是复核旧结论）。按本 lane 铁律：**红读数只取一次**、不复跑求绿。
判据本体 / 断言 / 阈值 / 观察窗**一字未改**（`check(` 计数 §1.1）。

## 0. 结论先行

| 判据 | 本次读数（run `20261210-235648-a43b`） | 定性 | 根因层 | 本 lane 可改？ |
|---|---|---|---|---|
| `device_attachment_provider` | **FAIL** 180.2s — detail `screen=[… 'bmenu-node-1796918134' …]`（读到 **App 会话屏**，非 picker 文件列表） | **环境/夹具**（跨消费者设备态污染：另一条 `device_bubble_menu` 的探针/前台态压进了 picker 步骤） | `ops/`（设备单消费者 + 跨道隔离） | **否 → BLOCKED** |
| `device_attachment_save` | **ok** 72.9s — `got=900a5049a0a2faa2… want=900a5049a0a2faa2… size=550 after 0s` | 绿 | — | — |

两条**不是产品回归**、也**不是本单两道本体的夹具缺陷**（逐条证据 §2）。同 run 内 `save` 真跑到落盘
sha256 比对（`size=550`，非 SKIP 假绿）⇒ 靶/APK/网关侧健康，`provider` 的红只在它那条 UI 断言。

## 1. 当堂复现（一边读数，不空转）

```bash
$ cd ~/hermes_space/hermeslink-infra/ops && HLOPS_LANE=android \
    ./hlops run --kind check --gates device_attachment_provider device_attachment_save --wait
run 20261210-235648-a43b 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-809
verdict=red exit=1
  device_attachment_provider  FAIL  180.2s
      screen=['bmenu-1796918134', ' · ', 'bmenu-node-1796918134', 'Back', 'Share', 'unknown',
              'Unknown — send /model to see', 'Load earlier messages', 'Today',
              'M439 bubble menu probe 1796918134 filler words to make this a tall bubble …']
      [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
  device_attachment_save      ok     72.9s
      got=900a5049a0a2faa2… want=900a5049a0a2faa2… size=550 after 0s
      [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

靶解析（配 §5）：`m1-avd = gavin@m1 / emulator-5554`（`ops/device_host.conf` + `ops/checks/target_registry.tsv`；
`HL_DEVICE_HOLDER` 由 hlopd 透传，未手拼 host/端口）。

### 1.1 断言未增删/放宽（`check(` 计数与 HEAD 同）

```bash
$ git show HEAD:gw/tests/device_attachment_provider.py | grep -c 'check('   → 17
$ git show HEAD:gw/tests/device_attachment_save.py     | grep -c 'check('   → 8
$ git rev-parse HEAD:gw/tests/device_attachment_provider.py
  5ca41e7099a156714d53d5d381b01ff9d3302137   （= main:… 同 blob）
$ git rev-parse HEAD:gw/tests/device_attachment_save.py
  50e6ac4d7a557d9cca8dfb5599654c8059e59eff   （= main:… 同 blob）
```

## 2. 红断言 + 区分证据（靶掉 / 口径错 / 真缺陷）

### 2.1 红的是哪一条断言

`provider` 本体里产出 `screen=…`（**不带 `row=`**）detail 的只有一处：

```
gw/tests/device_attachment_provider.py:289
  check("opening the root lists the attachment", NAME in joined, f"screen={rows[:10]}")
```

（`:279` 的同类 detail 带 `row={row}` 前缀，与本次读数不符；故 FAIL = `:289`「开了侧栏根之后，
列表里应出现附件」）。即：**picker 侧栏行已找到并已 tap**（前面的侧栏断言过了），但 tap 之后
`screen()` 读到的是 **App 会话屏**而不是 picker 的文件列表。

### 2.2 区分证据：屏上出现的是**另一条门禁的夹具**

读数里的 `bmenu-node-1796918134` / `bmenu-1796918134` 是 `device_bubble_menu` 的探针（另一条 story 的门禁）：

```
gw/tests/device_bubble_menu.py:91   RUN  = str(int(time.time()))
gw/tests/device_bubble_menu.py:92   NODE = f"bmenu-node-{RUN}"
gw/tests/device_bubble_menu.py:93   PROFILE = f"bmenu-{RUN}"
```

`RUN=1796918134` → `date -d @1796918134` = **2026-12-10 23:55:34 CST**，比我这条 run 的
`started_at=23:56:48` 早 **74s**。本单两道本体**不产生也不消费** `bmenu-*` 夹具（`grep` 无命中）⇒
m1-avd 上存在**属于别的消费者的设备态**，被 `provider` 的 UI 步骤读到。当前同靶确有该消费者在跑：
run `20261211-000511-8f5e`（`gates=['device_bubble_menu']`，`00:05:11` 起 running）。

### 2.3 不是产品（同 run `save` 绿 + 断言分层）

- `save` **同一 run 同一靶**绿（`got==want`、`size=550`）⇒ 靶/APK/网关/落盘链路健康。
- `provider` 的**内容类**断言（`content query` 出根/子项、`content read` sha256、写拒绝、越界
  拒绝）走 root ContentResolver，**与 App 前台态无关**；唯一红的是**系统 picker 的 UI 步骤**
  （`documentsui` 前台 + 抽屉侧栏）。这与"靶/设备态"层同源，非 provider 产品缺陷。
- 对照 3 条当日官方绿 run（本实例回读，`GET :7799/runs/<id>`）：`provider` 的 `screen` 首项均为
  picker 列表（`['Show roots','HermesLink attachments','Files from HermesLink attachments','List view',…]`），
  本次为 App 会话屏 —— 差异就在"picker 是否真在前台"。

## 3. 根因（一类，不是一处）

- **设备是单消费者，但守卫只覆盖 hlopd 提交的 run**：`ops/checks/device_gate_shell.sh:206-214` 的
  `device_busy.sh check` 只**查**占用、不 `acquire`；`ops/hlopd.py:1983` 的 `DEVICE_LOCK`（`threading.Lock`）
  只在 `ops/hlopd.py:2129` 对 **hlopd 提交的** device run 串行。**绕开 hlopd 的消费者**（lane 直跑本体 /
  sweep / 另一进程）不占这把锁（hlopd.py:1988 注释明写）⇒ 两条设备门禁可真并发压同一台 `m1-avd`
  （M-812 报告 §5 已实测 328/322s 的并发档）。
- **跨道隔离默认关**：M-797 的 `GATE_ISOLATE`（`gw/tests/run_device_gates.sh:353-394`）默认 `0`、
  未接线到 hlopd 的 `--kind check` 路径 ⇒ 单条 check 之间**没有**设备态复位，前一条门禁的
  探针/前台态会留给后一条。
- 两条都在 **`ops/` / 启动器**里，**本 lane 禁改**（边界 = `gw/tests`、`app`）。

## 4. 抖动记账（近档重算，含本次）

| 时/档 | 靶 | provider | save | 备注 |
|---|---|---|---|---|
| `nightly-20261201-111913` | m1-avd | P 94s | P 161s | 正常窗口 |
| `nightly-20261202-033000` | m1-avd | P 264s | P 95s | 正常窗口 |
| `nightly-20261203-033003` | m1-avd | **F 420s** | **F 411s** | 坏扫窗口（同轮 17/20 红，含 no-device 自检） |
| `nightly-20261203-094354` | zte-real | P 176s | P 113s | 同码换靶转绿 |
| check `20261210-175336-95a5` | m1-avd | ok 82.9s | **F** `size=0` 102.5s | 残留罕见抖动（save） |
| check `20261210-183755-c4a9` | m1-avd | ok 70.2s | ok 71.3s `size=550` | 官方绿 |
| check `20261210-221411-4b53` | m1-avd | ok 328.5s | ok 322.0s `size=550` | 并发档（偏慢） |
| check `20261210-223931-73a2` | m1-avd | ok 89.8s | ok 93.3s `size=550` | 官方绿 |
| **check `20261210-235648-a43b`** | m1-avd | **F 180.2s**（bmenu 污染） | **ok** 72.9s `size=550` | **本实例（当堂）** |

分布（近档）：`save` 除 12-03 坏窗口 + 一次 `size=0` 外全绿；`provider` 除 12-03 坏窗口 + 本次
**跨消费者污染**外全绿。**本次红可解释为设备态污染**（区分证据 §2.2），机制度量已留账。

## 5. 同类（同族，但都在本 lane 边界外）

- **壳漂移（壳补齐未落治理仓）**：产品仓 `ops/checks/device_attachment_save.sh`
  （含 `device_gate_app_foreground` 前置自证）与治理仓同名壳 **不是同一份**
  （md5 产品 `903b0cf2…` vs 治理 `e3ded08c…`）；治理仓跑的是普通转发壳。
  产品仓 `ops/checks/` 里也**没有** `device_attachment_provider.sh`。
  ⇒ 属"壳补齐"（协调者 / `ops/lane_land.sh` 的活），路径 `ops/checks`，**不在本 lane 边界**。
- 全树"硬编码主仓路径/解释器" religios 类债（32 个 `gw` 路径文件 + 主仓 venv 解释器默认值）
  本单两道**不在其中**（`grep` 只命中 docstring），同 M-808 记录，留作同类债。

## 6. 判据（唯一验收口径）

`ops/hlops run --kind check --gates <gate> --wait → 绿`。

- 本实例当堂跑一次即为**红**（run `20261210-235648-a43b`，hlopd 已开问题单 **#1022**
  `[P1] check 红：device_attachment_provider`）。按本 lane 铁律「跑一次拿到红读数就停」**未复跑**；
  未放宽判据、未加替代重试。
- 该红**不是本 lane 可转绿的缺陷**（根因 §3 在 `ops/`）。转绿需先由 ops 收口设备单消费者/隔离
  （或等一次无跨消费者污染的窗口），再取一条官方绿 run 复跑。

## 7. 停止条件 / BLOCKED

```
BLOCKED: M-809 device_attachment_provider 本次红(run 20261210-235648-a43b, FAIL 180.2s)定性=
环境/夹具——靶 m1-avd 上残留/并行的 device_bubble_menu 探针夹具(bmenu-node-1796918134, RUN=1796918134
=2026-12-10 23:55:34)污染了 provider 的 DocumentsUI UI 步骤(读到 App 会话屏而非 picker 列表, FAIL 于
gw/tests/device_attachment_provider.py:289)。根因层=ops(设备单消费者守卫 ops/checks/device_gate_shell.sh
:206-214 只 check 不 acquire + hlopd DEVICE_LOCK 只覆盖 hlopd 提交的 run + GATE_ISOLATE 默认 0 未接线)，
路径 ops/ 在 android lane 边界(gw/tests,app)之外;本 lane 不能改判据/不越界打补丁。device_attachment_save
同 run 绿(got==want size=550)。需 ops 侧收口后取官方绿 run 复跑。
```

## 8. 改了哪些文件 / 验证 / 未验证

- **改了哪些文件**：仅新增本报告 `gw/tests/M-809-android-4-20261211-repro.md`。**未改任何**判据本体 /
  断言 / 阈值 / 观察窗（`check(` 17/8 与 HEAD 同，本体 blob 与 `main` 同）；未动 `app/`、`ops/`、
  `macos/`、`ios/`、`gw/hermeslink_gateway/`。
- **验证命令与读数**：§1（`hlops run … --wait` → run `20261210-235648-a43b` red，逐 gate 读数）；
  §1.1（`check(` 17/8 + blob）；§2.2（`bmenu` 夹具定义 `device_bubble_menu.py:91-93` + `date -d @1796918134`）；
  §2.3 / §4（`GET :7799/runs/<id>` 回读 `c4a9`/`4b53`/`73a2`/`95a5` 与 sweep json）。
- **commit sha**：见本文件最后一次提交（`HLOPS_LANE=android`，工位内）。
- **未验证 / 未定论**（状态，非故障）：
  - `provider` 本次红的**完整逐条 PASS/FAIL** 未取得：hlopd run 日志在 `~/hermes_space/hlopstate/runs/`
    （本沙箱不可见；`:7799/runs/<id>` 只回 `gate_rows` 的最后一条 reading）。本实例**不**为取证而复跑。
  - `provider` 红的确切机制（"tap 落点因抽屉自动关闭而失配" vs "跨消费者抢前台"）**未坐实**；
    区分证据只到"屏上出现另一门禁夹具 + 同 run save 绿"。按铁律不硬改、不加替代重试。
  - `save` 残留 `size=0` 抖动（`20261210-175336-95a5`）机制仍**未定论**（承前序 §4.2）。
  - 未发版、未整轮扫、未 `git push`、未重启服务、未动容器/网关/节点；未读、未打印、未复制任何
    密钥类文件（`local.properties`/`.env`/`*.token`/`*.key`/`*.pem`）与网关 env 值。

## 9. 环境事实出处

- ssh 别名：本实例未直连设备（未手拼 host/端口）；靶解析走 `ops/device_host.conf` +
  `ops/checks/target_registry.tsv`（`m1-avd = gavin@m1 / emulator-5554`），`HL_DEVICE_HOLDER` 由 hlopd 透传。
- 端口/网关/构建口径：`ops/docs/env-facts.md`（staging `:9890`、prod `:8890`）。本单未硬编码任何
  主机/串号/adb 路径。

Gate: device_attachment_provider device_attachment_save
Lane: android
</content>
</write