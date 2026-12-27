# M-831 · 第二实例（有 hlopd 写令牌）：补 story 唯一验收口径的绿读数 + 独立复核 · 2026-12-03

角色：android lane（story M-831，工位 `/home/user/hermes_space/wt/android-4`，分支 `lane/android`，
HEAD `a7c209b`）。本实例与**并发首实例**同工位同 story：首实例已把 `gw/tests/M-831-20261203.md`（213 行，
下文「首报告」）写并 `git add`（未提交），其结论 = 两道链 hold 红是**环境级联**、无产品/夹具缺陷可改。

首报告 §1.2/§5 记「`ops/hlops run` 的验收路径**本沙箱不可用**（无 `~/.hermes/hlops.token`）」——
**那是首实例沙箱的缺项，不是判据故障**。本实例沙箱**有** hlopd 写令牌（`HLOPS_TOKEN` 在进程 env 里，
`ops/hlops run` 当堂建得成 run），故补上首实例拿不到的那条读数：**story 的唯一验收口径**（`verify_cmd`）当堂绿。
本报告同时独立复核了首报告的载荷读数。**未改判据本体 / 壳 / 断言 / 阈值。**

## 0. 结论先行

| 项 | 结论 |
|---|---|
| 首报告定性（环境级联） | **独立复核成立**（§2） |
| story 唯一验收口径 `ops/hlops run --kind check --gates pairing_intent_coverage_test plugin_ack_delayed_store_test --wait` | **当堂绿**（run `20261203-150955-8164`，§1） |
| 判据是否放宽 | **否**（§3） |
| 产品/夹具缺陷可改 | **无**（与首报告一致；根因层在编排，§4） |

## 1. 补首实例缺的读数：`verify_cmd` 当堂绿

本沙箱有 hlopd 写令牌，直接跑 story 的 `verify_cmd`（主仓口径，无 `--root`）：

```
$ export HLOPS_LANE=android
$ /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check \
    --gates pairing_intent_coverage_test plugin_ack_delayed_store_test --wait
run 20261203-150955-8164 已提交（判定由 hlopd 写）
  target_env: HL_DEVICE_HOLDER=lane-android-M-831
verdict=green exit=0
  pairing_intent_coverage_test     ok   rc=0                15.3s
  plugin_ack_delayed_store_test    ok   success=True error=None 0.7s
```

分口径复跑（工位 `--root` ↔ 主仓默认，证工位口径与主仓口径都绿）：

| run id | gate | root | verdict | 秒 |
|---|---|---|---|---|
| `20261203-150310-c17d` | pairing_intent_coverage_test | 工位 | green | 15.2 |
| `20261203-150344-0036` | plugin_ack_delayed_store_test | 工位 | green | 0.5 |
| `20261203-150450-c1dc` | pairing_intent_coverage_test | 主仓 | green | 15.3 |
| `20261203-150513-43e2` | plugin_ack_delayed_store_test | 主仓 | green | 0.7 |

判据壳直跑（hlopd 执行 `--kind check` 时调的就是同一个壳；工位树口径，沙箱内**无设备、无 aiohttp**）：

```
$ WT=/home/user/hermes_space/wt/android-4 bash ops/checks/pairing_intent_coverage_test.sh
… 13 PASS / 0 FAIL
fails=0 ; rc=0

$ WT=/home/user/hermes_space/wt/android-4 bash ops/checks/plugin_ack_delayed_store_test.sh
… 20/20 passed (本体) + 9/9 passed (P-379 回归)
fails=0 ; rc=0
```

⇒ 首报告 §1.2 的窄判据绿与本实例一致；差异只在**本实例多跑了 story 的 `verify_cmd` 本身**（首实例沙箱无令牌）。

## 2. 独立复核首报告的载荷（逐条本人实测）

| 首报告断言 | 本实例复核 | 读数 |
|---|---|---|
| 两道本体 blob 自 `a16a3fa` 未动 | ✓ | `git rev-parse a16a3fa:gw/tests/pairing_intent_coverage_test.py` = `HEAD:` = `e3d8f7aa8893…`；`plugin_ack_delayed_store_test.py` = `8344b1355202…`（两两相同） |
| 与主仓 `main@2837023` 逐字节一致 | ✓ | `main:` 两道 = `e3d8f7aa8893…` / `8344b1355202…`，与 HEAD 相同；`run_device_gates.sh` = `6a63dda6…` |
| `adapter.py` 的 `import aiohttp` 在 `try/except` 里 | ✓ | `plugin/hermeslink/adapter.py:58` `import aiohttp`（`:62` `aiohttp = None`）—— 无 aiohttp 也能 import |
| 同档 rc=97 被**通过的判据间隔**（断链间歇） | ✓ | sweep `nightly-20261203-094354`：`14:16 devhost_test passed` → `14:17 e2e failed97` → `14:19 favorites passed` → … → `14:53 pairing_intent failed97` → `14:55 pairing_test passed` → `14:57 plugin_ack_delayed failed97` → `14:59 plugin_ack_reconcile passed`（逐行时间戳实测） |
| `nightly-20261201-111913` 整轮 `whole_run_wedge=true` | ✓ | json 字段 `whole_run_wedge=True` |
| 产品仓 `ops/checks/` 缺 `pairing_intent_coverage_test.sh` | ✓ | `git ls-files ops/checks/` 只有 `plugin_ack_delayed_store_test.sh`，无 pairing 壳（治理仓有） |

同档 rc=97 实为 **8 道**（首报告列了 7）：`e2e_test` / `handoff_signal_test` / `markdown_blocks_test` /
`message_format_test` / `multinode_isolation_test` / `pairing_intent_coverage_test` /
`plugin_ack_delayed_store_test` / **`replay_batch_test`**（15:07:22 rc=97 89s a=0）—— 本实例补第 8 道，
不改结论（同为环境级联）。**本单两道都在其中。**

## 3. 判据未放宽（blob 未动）

本实例未改任何本体 / 壳 / 断言 / 阈值 / 观察窗；两道本体 blob 与 `a16a3fa`、`main` 均逐字节相同（§2）。
首报告已把 blob 哈希摊开，本实例复算一致。

## 4. 根因层补充（编排）：M-797 声称的「主机/设备分类」未落地

首报告 §1.3 已指出机制：`run_device_gates.sh:66` `for f in device_*.py *_test.py` 把**所有 `*_test.py`**
（含不碰设备的两道）收进设备扫，于是每道前都要过 `env_repair()`（`:420-474`，40s 等 `hello.ack`），
设备那一环间歇断链 → `:525 exit 97`。

本实例补一层证据（**根因层**）：M-797 的提交 `146f382` **信息**声称
「`RUN_DEVICE` 分类——纯主机 `*_test.py` 不再被绑上设备链路（preflight / APK 来源 / app_not_prod /
preheat / env_repair）」，但该提交对 `run_device_gates.sh` 的**实际 diff 只有 `GATE_ISOLATE`**：

```
$ git show 146f382 -- gw/tests/run_device_gates.sh   # 只有 isolate_device_state / GATE_ISOLATE 分支
$ grep -n RUN_DEVICE gw/tests/run_device_gates.sh     # 无匹配（HEAD a7c209b 实测）
```

即「主机 / 设备分类」**从未落地**。要真治根因须给约 70 道 `*_test.py` 做**可靠分类**（按名字不可靠：
`pairing_test.py`/`app_ws_test.py` 不是 `device_` 命名却**确实调 `devhost.shell(...)` 驱动设备**、同档 passed），
并配反向自检 —— 属 M-797 本应完成的编排改造，**超出本 2 道单边界**，且本 lane **不许跑完整设备扫**（红线），
无法在 lane 内验证整轮扫不被改坏。故本单与首报告一致：**不改产品/夹具，根因与同类一次写清**，交协调者按
M-797 立项补齐。

## 5. 改了哪些文件

- **新增** `gw/tests/M-831-second-instance-20261203.md`（本报告）。
- **未动** 首报告 `gw/tests/M-831-20261203.md`（并发首实例的产出，原样保留并入本次提交）、判据本体 /
  判据壳 / `ops/`（禁改）/ `app/` / `macos/`（禁改）。

## 6. 未验证 / 边界（状态，非故障）

- **整轮设备扫 / sweep 侧复现**：**未测**（本单红线禁止跑完整设备扫）；sweep 红取证来自既有
  `ops/state/sweep-nightly-20261203-094354.json` + `ops/state/gate_logs/`（只读回读）。
- **靶侧取证**（当时 m1 上 emulator 日志 / staging 网关是否与发版链争用）：**未测**（不登录靶、不重启服务）。
- **首实例自己的 sandbox 是否确无令牌**：**未复核**（只读其报告 §1.2/§5 的自述）；本实例沙箱**有**令牌，
  `verify_cmd` 当堂绿（§1）。
- 未 `git push` / 未重启服务 / 未发版 / 未发真实会话消息 / 未读或打印任何密钥类文件。

BLOCKED: 无。两道窄判据本工位/主仓同 blob 当堂双绿，且 story 的**唯一验收口径** `ops/hlops run --kind check
--gates pairing_intent_coverage_test plugin_ack_delayed_store_test --wait` 当堂 **green**（run
`20261203-150955-8164`，§1）。链 hold 红已独立复核为**环境级联**（rc=97、0 断言、间歇断链、被通过判据间隔），
不转产品单、不放宽判据；根因层（跑器未做主机/设备分类，M-797 称已做而实无）超出本单边界，§4 登记。
