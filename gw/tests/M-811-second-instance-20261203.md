# M-811 · 第二实例复核（并发重复派单）· device_catchup_poll · 2026-12-03

角色：android lane **第二实例**（story M-811，`verify_gates=device_catchup_poll`）。
本工位 `wt/android-4` 在**同一时段**被另一个 M-811 实例驱动（同 M-803 / M-804 / M-805 / M-808 /
M-809 / M-810 记录的「并发重复实例」现象）。本实例独立复核该交付，并**代为入库**——首实例
（`M-811-20261203.md` §6b）当堂实测其沙箱 R6b 无活着的 lane attempt、提交被 pre-commit 拒；本实例
`HLOPS_ATTEMPT_ID=881` 在，R6b 可过。

## 0. 结论先行

- 首实例已在本工位落**暂存**交付（未提交，2 文件）：`gw/tests/device_catchup_poll.py`（硬编码主仓
  `gw` 路径 → 被测树）+ `gw/tests/M-811-20261203.md`（定性/抖动报告）。
- 本实例独立复核：修复语义正确（§1.1），环境诊断证据逐条对得上（§1.2）。⇒ **无需再改代码**。
- 两处按铁律如实分列，不沿用首实例措辞：
  - **不同源的窄判据阻塞读数**：首实例记 **401**（沙箱缺 hlopd 写令牌）；本实例当堂实测是
    **409 `device_run_serialized`**（`HLOPS_TOKEN` 在，设备单消费者被夜间扫占）。`hlopd.py` 里
    `POST /runs` **先**核令牌再判设备守卫，故有令牌才到得了 409（§1.3）。
  - **本实例可提交、首实例不可**：R6b 认 `HLOPS_ATTEMPT_ID`（本实例有）或无主的 `ops.db`。

## 1. 独立复核（只认实测）

### 1.1 交付补丁（本工位 `git diff --cached` 实测）

```
 gw/tests/M-811-20261203.md      | 189 ++++++++++++++++++++++++++++++++++++++++
 gw/tests/device_catchup_poll.py |   6 +-
 2 files changed, 194 insertions(+), 1 deletion(-)
```

`device_catchup_poll.py` 只改 1 处（+4 注释）：

```diff
-    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
+    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
```

复核（本实例执行）：

| 检查 | 读数 |
|---|---|
| `python3 -m py_compile gw/tests/device_catchup_poll.py` | `rc=0` |
| 旧语义：`sys.path.insert(0,"…/hermeslink/gw"); import hermeslink_gateway.store` | `ModuleNotFoundError: No module named 'hermeslink_gateway'` |
| 新语义：`sys.path.insert(0, str(Path('gw/tests/device_catchup_poll.py').resolve().parent.parent)); import hermeslink_gateway.store` | `ModuleNotFoundError: No module named 'aiohttp'`（**包已解析**，本沙箱无 aiohttp = 环境） |

- 语义：主仓态等价（`Path(__file__).parent.parent` 与字面量指向同一 `gw/`）；lane 工位 / 沙箱态才
  纠正成「描述**被测树**」。与 `device_gw_restart.py:112` / `device_notification.py:325` /
  `device_approval_shade.py`（M-808）/ `device_forward` / `device_handoff_stop_first` 同口径。
- **未改**任何断言 / 阈值 / 观察窗 / 样例。

### 1.2 首实例的环境诊断：逐条复算（只读 `ops/state/sweep-nightly-*.json`）

| 扫档 | main_sha | target | `device_catchup_poll.py` | `device_app_not_prod_selftest.py`（`device_gates.tsv:20` = `needs_device=no`） | 全轮分布 |
|---|---|---|---|---|---|
| `nightly-20261201-111913` | `4d1fe25190` | gavin@m1 | **passed** 124.0s | **passed** 52.0s | 115：81 P / 31 F / 3 wedged |
| `nightly-20261202-033000` | `979ee3799e` | gavin@m1 | **passed** 317.0s | **passed** 42.0s | 28：14 P / 11 F / 3 wedged |
| `nightly-20261203-033003` | `f9e6c12b76` | gavin@m1 | **failed** 510.0s | **failed** 413.0s | 22：3 P / 19 F |

读法：同一道在**同靶**下 12-01 / 12-02 绿、12-03 红；红只出现在 12-03 的坏扫窗口
（连 `needs_device=no` 的合成夹具自检也红 413s）。**不是**这条产品路径的稳定回归 ⇒ 环境（扫窗口
/ 设备执行层退化）。与首实例 §1.1/§1.2 一致。

### 1.3 本实例窄判据当堂读数：409（设备单消费者），**非** 401

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    ops/hlops run --kind check --gates device_catchup_poll \
    --root /home/user/hermes_space/wt/android-4 --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_catchup_poll"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，
  拒绝再起 kind=check（设备类）"}
```

- 本实例 05:46 / 05:48 / 05:51 三次提交，**三次均 409**；`sweep-nightly-20261203-033003.json`
  `updated_at` 停在 `2026-12-03T05:42:27`（22 道）、`device_single_consumer.lock` 仍写 `pid=4018644`。
- 与首实例 §1.3 的 **401** 不同源：本沙箱 `HLOPS_TOKEN` / `HLOPS_ATTEMPT_ID=881` 在，
  `POST /runs` 过了鉴权、到得了设备守卫（`ops/hlopd.py:3489-3497`）。⇒ 真正的阻塞是**夜间扫占用
  单消费者设备**，不是缺令牌。
- 按 lane 规则**不空转复跑**、不抢靶、不绕单消费者锁、不 `--no-verify` ⇒ 窄判据当堂绿读数如实记
  **未测**（BLOCKED）；红读数取自夜间扫档，未由本实例复跑。

## 2. 抖动记账（读数口径 `ops/state/sweep-nightly-*.json`，P=passed / F=failed）

| 日期 / 扫档 | main_sha | target | device_catchup_poll | 同轮 no-device 自检 | 备注 |
|---|---|---|---|---|---|
| 12-01 `nightly-20261201-111913` | `4d1fe25190` | m1-avd | P/124s | P/52s | 健康窗口 |
| 12-02 `nightly-20261202-033000` | `979ee3799e` | m1-avd | P/317s | P/42s | 健康窗口（末段有 wedge） |
| 12-03 `nightly-20261203-033003` | `f9e6c12b76` | m1-avd | **F/510s** | **F/413s** | 坏扫窗口（22 道 19 红） |
| 12-03 本实例 check | — | m1-avd | **未测**（409） | — | 设备被夜间扫单消费者占 |

## 3. 区分证据（状态 / 夹具 / 环境 / 真缺陷）

- **不是真缺陷**：12-01 / 12-02 同靶绿；12-03 同轮含不碰设备的自检也红。
- **不是靶掉了**：12-03 扫仍有 3 道 passed（first_run / pairing / adaptive），靶在线但执行层退化。
- **不是断言口径错**：断言 / 阈值一字未动；catch-up 口径在 0.7.x 契约变更里已由本体改对。
- **是夹具缺陷（已清）**：硬编码主仓 `gw` 路径（非主仓树里 import 失败，违反「环境事实不许写死」）。
- **是环境（主体）**：跨道污染 + 设备执行层退化，根因接线在 `ops/`（禁改）。

## 4. 改了哪些文件

- **新增** `gw/tests/M-811-second-instance-20261203.md`（本复核）。**未改任何代码 / 判据 / 断言 / 阈值**。
- **代首实例入库**（首实例 R6b 无 attempt，提不了）：`gw/tests/device_catchup_poll.py`（`:105`→`:109`）
  + `gw/tests/M-811-20261203.md`。
- 未动 `ops/`（禁改）、`macos/`（禁改）；未动首实例既有的报告/夹具内容。

## 5. 未验证 / 边界（状态，非故障）

- 窄判据当堂绿读数：**未测**（BLOCKED，设备被夜间扫 `nightly-20261203-033003` 单消费者占，409）。
- 修复的端到端设备数字：**未测**（同上）。静态证据 = `py_compile rc=0` + 旧/新路径 import 语义。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未读或打印任何密钥类文件、未打印网关 env 值。

BLOCKED: 窄判据绿读数未取得——设备是单消费者资源，`nightly-20261203-033003` 仍占用 m1-avd
（`hlops` 三试均 `409 device_run_serialized`）；据 sweep 档历史（同靶 12-01/12-02 绿、12-03 坏窗口红、
含 no-device 自检同红）定性为**环境**，本 gate 的硬编码主仓路径夹具缺陷已随单清除。
