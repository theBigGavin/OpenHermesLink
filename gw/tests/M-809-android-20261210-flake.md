# M-809 · 链 hold 的未挂单红：`device_attachment_provider` + `device_attachment_save` · 2026-12-10 工位独立复核

角色：HermesLink **android lane**（story M-809，迭代 `IT-2026-11-15-FIX-3`）。
工位 `/home/user/hermes_space/wt/android`（分支 `lane/android`，HEAD `28e786c` = 主仓 HEAD）。
租约 `android/M-809`：`paths=gw/tests,app`。`verify_gates=[device_attachment_provider, device_attachment_save]`。

本文件是**独立复跑**：先复现窄判据（当堂取到 1 次红），再连跑取抖动分布，最后按 story 口径跑
「两道合一」官方验收。**判据断言 / 阈值 / 观察窗一字未改**（`check(` 计数：save 8、provider 17，
与 HEAD `a16a3fa`/`cd899a2` 一致）；**未改任何产品码**（见 §4 定性，未定论处不硬修）。

## 0. 结论先行

| 判据 | 当堂复现 | 定性 | 依据 |
|---|---|---|---|
| `device_attachment_provider` | **ok** 82.9s / 64.5s / 61.0s / 69.0s / 68.2s / 70.2s | **环境**（12-03 坏扫窗口），当前**稳定绿** | 唯一红见于 `nightly-20261203-033003`（同轮 17/20 红，含 `needs_device=no` 机制自检，两道落在 `GATE_TIMEOUT`）；此后 12-03-094354 与今日全部绿（§3） |
| `device_attachment_save` | 首跑 **FAIL**（`size=0`）；其后 **13/13 绿** | 决定因（工具/夹具）**已在 HEAD 修好**（`cd899a2`）；残留为**罕见抖动（1/14，未定论）**，非稳定产品回归 | §1 首红读数 + §3 连跑分布 |

**官方验收绿（story 原口径，主仓态无 `--root`）**：run `20261210-183755-c4a9`，两道齐 `ok`（§2）。

## 1. 当堂复现（窄判据先红）

### 1.1 首跑「两道合一」官方 run —— save 红（`size=0`）

```
run 20261210-175336-95a5   actor=android  root=/home/user/hermes_space/wt/android
  started 2026-12-10T17:53:36  ended 17:57:28  verdict=red exit=1
  device_attachment_provider  ok    82.9s
  device_attachment_save      FAIL  102.5s
    got=e3b0c44298fc1c14… want=7fe9d74c4c9a8f19… size=0 after 20s
    [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

读法：`got=e3b0c44298fc1c14…` 是**空内容**的 sha256，`want=7fe9d74c…` 是种子 zip（548 B）。
即：种子消息已上屏、`⤓` 已点、系统选择器已开、落点文件**已被 DocumentsUI 建出**（否则
`sha256sum` 无输出、`got` 为空串，而非空文件哈希），但 App 的拷贝**写了 0 字节**，20s 轮询内一直如此。
这道 save 的红**不在**「能不能判」层（前置 `linked (hello.ack)` 成立、断言真跑到产物比对），
而在「拷贝产物」这一步。

### 1.2 红的前置与环境（只读实测）

- 靶可达：`ops/dev.sh probe --all` = 6/6 ONLINE（`mini1..4-avd / m1-avd / zte-real`）。
- staging `http://127.0.0.1:9890/healthz` = 200；靶上 App 版本 `0.7.102`（`dumpsys package`）。
- **同一时刻有另一条设备 run 压在同一个默认靶 m1-avd 上**：run `20261210-175424-7dc7`
  （actor=ops、`root=""`、无 `dev_env` ⇒ 默认靶 `gavin@m1`/`emulator-5554` = m1-avd）在
  17:54:24–17:59:52 跑 `device_chat_dates/device_choice_card/device_client_at_order`，
  与本次 save 红（17:53:36–17:57:28）**重叠**。快照读写实测：两个 device check run **同时真跑**
  （未被串行化，§3.3）。

## 2. 官方验收（唯一口径）

story 原命令（**无 `--root`**，即主仓态）：

```bash
$ cd ~/hermes_space/hermeslink-infra/ops && HLOPS_LANE=android \
    ./hlops run --kind check --gates device_attachment_provider device_attachment_save --wait
run 20261210-183755-c4a9  verdict=green exit=0
  device_attachment_provider  ok   70.2s  screen=['Show roots','HermesLink attachments',…,'prov-1796899202.zip','3.08 kB']
                                          [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
  device_attachment_save      ok   71.3s  got=b47c2a7b5de0f545… want=b47c2a7b5de0f545… size=550 after 0s
                                          [target=m1-avd serial=emulator-5554 model=sdk_gphone64_arm64]
```

save 真走到产物断言（落盘 sha256 == 种子字节，`got==want`，`size=550`），非 SKIP。
读数为**账本 `GET :7799/runs/<id>`**（与官方 `--wait` 同一真源）。

## 3. 抖动记账（口径：账本 `/runs/<id>` + `ops/state/sweep-nightly-*.json`）

### 3.1 今日工位连跑（同一棵树、同一靶 m1-avd、同一 holder `lane-android-M-809`）

| # | run | 门禁 | 结果 | 读数 |
|---|---|---|---|---|
| 0 | `20261210-175336-95a5` | provider+save | **red** | save FAIL `size=0 after 20s`（§1.1） |
| 1 | `20261210-175942-c6c1` | save | green | `got=2e9d0d12… size=548 after 0s` |
| 2 | `20261210-180206-d823` | save | green | `got=d59ef0bb… size=550` |
| 3 | `20261210-180430-c37b` | save | green | `got=9523790d… size=550` |
| 4 | `20261210-180743-c219` | save | green | `got=80d10454… size=550` |
| 5 | `20261210-181022-45e4` | save | green | `got=c3502f90… size=550` |
| 6 | `20261210-181235-5cc9` | save | green | `got=65d9670e… size=550` |
| 7 | `20261210-181655-d876` | provider+save | green | provider ok 64.5s / save `got=ef9fbab2… size=550` |
| 8 | `20261210-182106-c12d` | provider+save | green | provider ok 61.0s / save `got=2500cfeb… size=550` |
| 9 | `20261210-182540-8896` | provider+save | green | provider ok 69.0s / save `got=0cbd0edb… size=550` |
| 10 | `20261210-182934-c78f` | provider+save | green | provider ok 68.2s / save `got=35cdc228… size=550` |
| 11 | `20261210-183425-0cd6` | save（并发×2 之一） | green | `got=6deb086a… size=550` |
| 12 | `20261210-183433-30df` | save（并发×2 之一） | green | `got=46da267d… size=550` |
| 13 | `20261210-183755-c4a9` | provider+save（官方，主仓态） | **green** | §2 |

**分布：1 红 / 13 绿**（红率 ≈ 7%；13 绿里 6 条含 provider，均 ok）。provider 今日 **6/6 绿**。

### 3.2 历史（引用前序报告，口径见 `M-809-20261203.md` / `M-809-20261209.md`）

| 扫档 | 靶 | provider | save | 备注 |
|---|---|---|---|---|
| `nightly-20261201-111913` | m1-avd | P 94s | P 161s | 正常窗口 |
| `nightly-20261202-033000` | m1-avd | P 264s | P 95s | 正常窗口 |
| `nightly-20261203-033003` | m1-avd | **F 420s** | **F 411s** | **坏扫窗口**（同轮 17/20 红，含 no-device 自检） |
| `nightly-20261203-094354` | m1-avd | P 176s | P 113s | 同靶同码转绿 |
| `check 20261209-233743-c6f3` | m1-avd | ok 58.9s | F 88.6s（种子未上屏） | 夹具：App 未建链 |
| `check 20261209-234244-57c6` | m1-avd | — | F `fails=1` 13.9s | 工具：工位树无 `.venv`，`import aiohttp` 秒败 |

### 3.3 争用实验（检验「同靶并发 → 0 字节」假设）

按 §1.2 的观察，当堂做了**受控并发**：两个 `device_attachment_save` 官方 run 相隔 8s 同时发到
默认靶 m1-avd（`20261210-183425-0cd6` / `20261210-183433-30df`），两条**几乎全程重叠**（各 ~72s）
却**都绿**。⇒ 两个 device check run 确实**同时真跑**（hlopd 未把它们串行化；见 §5 的机制缺口），
但**单纯并发不足以复现**这道红 —— 争用是**必要不充分**的候选，不是已证根因。

## 4. 定性（逐条）

### 4.1 `device_attachment_provider` —— 环境（坏扫窗口），无需改

- 产品：`app/.../AttachmentsProvider.kt` / `LinkMedia*` 最后改动 = `a16a3fa`（12-01），12-01→今无附件
  路径 app 改动 ⇒ 无回归面。
- 夹具/工具：本体只 `import devhost` + 标准库（不碰 aiohttp/asyncpg），走 `adb root` 的 `content` CLI，
  **不依赖 App 建链** ⇒ 不受 §3.2 的夹具红影响。
- 环境：唯一红在 `nightly-20261203-033003` 整轮退化窗口（同轮含 `needs_device=no` 的
  `device_app_not_prod_selftest` 也红），非该道单点。
- **结论**：红 = 抖动/坏窗口；今日 6/6 绿；**不改**。

### 4.2 `device_attachment_save` —— 决定因已修；残留为**未定论的罕见抖动**

- **已修的（在 HEAD，`cd899a2`，`gw/tests/`，断言一字未改）**：
  - 工具类：`_deps_ok()/_bootstrap()`（`device_attachment_save.py:48-84`）—— 工位/沙箱壳回退的系统
    python3 缺 `aiohttp/asyncpg` 时按需 re-exec（12-09 的 13.9s `fails=1` 即此）。
  - 夹具类：`app_linked()` + 未链接 SKIP(77)（`:145-163, 242-246`）—— 靶 App 未与 staging 握手时
    种子消息同步不进屏，旧版读成产品红；现按 runner 约定 SKIP（同 device_composer_typing M-813）。
  - 夹具类：`tokens()` 走 `devhost.env_value`（`:107-116`）。
- **残留红（今日 1 次，`size=0`）**：本质是「拷贝产物 0 字节」。区分证据：
  - **不是稳定产品回归**：同树同靶连续 13 绿（含 6 条含 provider、1 条主仓态官方），失败不可复现。
  - **不是「能不能判」层**：前置 `linked (hello.ack)` 成立、断言真跑到 sha256 比对。
  - **候选机制（均未坐实，故不硬改）**：
    (a) 系统 DocumentsUI / `ACTION_CREATE_DOCUMENT` 在**同靶并发驱动**下交互被打扰（§3.3 受控并发
        未能复现 ⇒ 证据不足）；
    (b) App 侧 `FileAttachmentRow`（`ChatScreen.kt:2939`）把待拷文件放在 `remember` 的 `pending`
        （非 `rememberSaveable`，`:2936-2938`），Activity 重建/进程被杀时丢失 → 回调 `file==null` 直接
        return、落点留空文件。**反证**：`AndroidManifest.xml:36` 已 `configChanges=…`（旋转不重建）、
        靶上 `always_finish_activities=null`（「不保留活动」关），故常规路径不触发；仅内存压力下进程
        被杀才可能 —— 未取到红样本的 logcat，无法确认。
- **结论**：save 的决定因是**工具/夹具**（已修）；残留是**罕见抖动**，机制**未定论**。按 lane 铁律
  「定位不出根因就停下来贴证据」，本 lane **不**改产品码、**不**加替代性重试（那会把抖动盖住，属放宽）。

## 5. 根因层（一类，不在本 lane 边界）

- **这一类为什么会发生**：默认靶 `m1-avd` 上，**pinned 设备门禁只 `device_busy.sh check`、不
  `acquire`**（`ops/checks/device_gate_shell.sh` 的 pinned 分支），且 hlopd 对两个 device **check**
  run 未强制串行（§3.3 实测两条真并发）。于是任何时刻都可能有多个设备门禁/Sweep 驱动**同一台**
  emulator 的 DocumentsUI/前台 App ⇒ 交互被打扰的窗口真实存在。
- **同类还有哪些地方**：其余走系统 DocumentsUI 的设备门禁（`device_favorites_attachment_send`、
  `device_attachment_save` 等）都共享这台靶与这个窗口。
- **为什么本 lane 只能记账、不能治根**：串行化（acquire/Sweep 锁）唯一实现落在 `ops/`（infra 仓），
  在 `gw/tests`/`app` 边界之外，本 lane **禁改**。且 §3.3 受控并发 2/2 绿，证明单纯并发不足以复现
  该红 ⇒ 即便能改 ops 也不保证消除。故按 story「抖动要记账」登记，不越界打补丁。

## 6. 交付与未验证

- **改了哪些文件**：仅新增本报告 `gw/tests/M-809-android-20261210-flake.md`。**未改**判据本体/断言/
  阈值/观察窗（`check(` 8/17 与 HEAD 同），**未改** `app/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`、
  `ops/`。
- **验证命令与读数**：§1.1（红）、§2（官方绿 `20261210-183755-c4a9`）、§3（13 绿）。
- **commit sha**：见提交（`HLOPS_LANE=android`，工位内）。
- **未测/未定论**：
  - save 残留红的**确切机制未定论**（无红样本的 logcat，无法区分 (a)/(b)，见 §4.2）；受控并发
    未能复现（2/2 绿）。
  - provider 本实例红样本未取到（今日 6/6 绿），红仅见于 12-03 坏窗口（引用 §3.2）。
  - 未发版、未整轮扫、未 `git push`、未重启服务、未动容器/网关/节点；未读、未打印任何密钥类文件
    与网关 env 值。

## 7. 环境事实出处

- ssh/别名：`~/.ssh/config`（只用别名 `m1`，未手拼 host/端口）。
- 设备靶 host/serial/SDK/AVD：`ops/device_host.conf`（`gavin@m1`）、`ops/docs/device-targets.md`
  （`m1-avd = gavin@m1 / emulator-5554`）、`ops/checks/target_registry.tsv`。
- 端口/网关/构建口径：`ops/docs/env-facts.md`（staging `:9890`、prod `:8890`）。
- 本单未硬编码任何主机/串号/adb 路径。

Gate: device_attachment_provider device_attachment_save
Lane: android
