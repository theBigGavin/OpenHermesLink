# M-813 · 第二实例独立复核（并发重复派单）· device_composer_typing / device_contacts_subscribe · 2026-12-03

角色：android lane **第二实例**（story M-813，`verify_gates=device_composer_typing device_contacts_subscribe`）。
本工位 `wt/android-4` 在**同一时段**被另一个 M-813 实例驱动（同 M-805/M-808 记录的「并发重复实例 /
工位误带文件」现象）。本实例**未改任何代码 / 判据 / 断言 / 阈值**，只做独立复核与对账。

## 0. 结论先行

- 另一实例已在**本工位**提交 `1ce85ff`：`fix(gates): device_composer_typing Store 改走被测树；M-813
  链 hold 两红定性环境 + 抖动记账`，含两个文件：`gw/tests/device_composer_typing.py`（夹具修复）+
  `gw/tests/M-813-20261203.md`（首实例报告）。commit 带 `Gate: device_composer_typing` / `Lane: android`（R5/R7 留痕）。
- 本实例独立复核：补丁 `py_compile` 通过；路径语义正确（描述被测树）、主仓态与原字面量等价；
  绿红档 gate blob 逐字节相同；抖动读数与只读治理仓 sweep 状态逐条对得上。⇒ **无需再改代码**，按重复实例处置。
- 一处**对不上**：首实例 §1.1 / §6 / commit message 称「本沙箱无 `HLOPS_TOKEN`，`hlops run` 返回
  `write requires a valid X-HLOPS-Token`（401）」。本实例当堂**实测 `HLOPS_TOKEN` 已注入（len=40）、
  `HLOPS_ATTEMPT_ID=883` 也已注入，`hlops run` 返回的是 **409 `device_run_serialized`**（鉴权已过、
  卡在设备单消费者）**（§1.3）。按铁律如实分列，以本实例实测的 409 为准。

## 1. 独立复核（只认实测）

### 1.1 交付补丁（本工位 `git show` 实测）

`1ce85ff` 对 `gw/tests/device_composer_typing.py` 改 1 处（+5/-1，其中 4 行注释）：

```diff
@@ -93,7 +93,11 @@ async def main():
     node_tok = devhost.node_credential(NODE)
-    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
+    # 被测树（门禁壳用 HL_RUN_ROOT/WT 指过来），不是写死的主仓 ~/hermes_space/hermeslink/gw：
+    # 写死会在非主仓树（lane 工位 / 沙箱）里 import 到主仓代码，读数描述的不是被测树
+    # （与硬编码主机/串号/adb 路径同族）。口径同 device_gw_restart / device_catchup_poll /
+    # device_ui.gw_dir()。
+    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
     from hermeslink_gateway.store import Store
```

复核（本实例执行）：

- `py_compile`：`python3 -m py_compile gw/tests/device_composer_typing.py` → **rc=0**；
  `gw/tests/device_contacts_subscribe.py` 同样 **rc=0**。
- 旧语义（`sys.path.insert(0,"/home/user/hermes_space/hermeslink/gw"); import hermeslink_gateway.store`）→
  `ModuleNotFoundError: No module named 'hermeslink_gateway'`（本沙箱里主仓工作树只有 `.git`，是死路径）。
- 新语义（`Path('gw/tests/device_composer_typing.py').resolve().parent.parent`）→ 包已解析
  （进到 `import aiohttp` 才报 `ModuleNotFoundError: No module named 'aiohttp'` = 本沙箱无 aiohttp，环境）。
- 主仓态等价：`str(Path('/home/user/hermes_space/hermeslink/gw/tests/device_composer_typing.py').resolve().parent.parent)
  == '/home/user/hermes_space/hermeslink/gw'` → **True**。即主仓态行为不变，工位/沙箱态才纠正成「描述被测树」。
- 两格本体残留主仓可执行字面量：`grep -nE '"/home/user/hermes_space/hermeslink' device_composer_typing.py
  device_contacts_subscribe.py` → **无**（`exit=1`）。
- `device_contacts_subscribe.py:52` = `GW = Path(__file__).resolve().parent.parent`（已是被测树口径），
  本单未改、无需改；其 HEAD blob `8b136f03736cb12a94ff064a533d85a6307a8727`。

### 1.2 绿红档 gate blob 逐字节相同（同码绿红）

```bash
$ git rev-parse <sha>:gw/tests/device_composer_typing.py
```

| 档位 | sha | blob |
|---|---|---|
| 12-02 绿 | `979ee3799e` | `d77e059dd8c545b86d8ee9c7b84eb9bd1a65b482` |
| 12-03 红 | `f9e6c12b76` | `d77e059dd8c545b86d8ee9c7b84eb9bd1a65b482` |
| 修复后 | `1ce85ff` | `f20d747dfb754eb74a631697c824bd7ad1ec59dd` |

12-02 绿档与 12-03 红档跑的是**同一份** `device_composer_typing.py`（`d77e059d…`）⇒ 同码从绿翻红的是
扫窗口 / 设备层，不是本体回归。首实例 §1.3 的结论**属实**。

### 1.3 窄判据当堂读数：**409 `device_run_serialized`**（鉴权已过，卡设备单消费者）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android \
    timeout 60 ops/hlops run --kind check --gates device_composer_typing device_contacts_subscribe --wait
{"error": "device_run_serialized", "kind": "check",
 "gates": ["device_composer_typing", "device_contacts_subscribe"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）",
 "hint": "…等发版链 / 在跑的扫结束再提交…"}
```

- 顺序核对（源码）：`ops/hlopd.py:3280` 的 `do_POST` 顶先 `resolve_actor(...)`，无效即 **401**；
  设备单消费者守卫在 `:3484` 的 `/runs` 分支（`run_drives_device` → **409**）。本实例拿到 **409** ⇒
  **鉴权已通过**，卡的是设备锁。
- 令牌实测：`env` 里 `HLOPS_TOKEN` 长度 40；`/proc/2/environ` 里 `HLOPS_TOKEN` / `HLOPS_ATTEMPT_ID=883`
  都在（`grep -iE 'HLOPS_TOKEN|HLOPS_ATTEMPT' | sed 's/=.*/=<set>/'`）。⇒ 首实例 §1.1「本沙箱无
  HLOPS_TOKEN」在本实例环境**不复现**；400 与 409 **不是同源**，本实例以 409 为准。
- 占位者（只读）`ops/state/device_single_consumer.lock` =
  `sweep:nightly-20261203-033003 role=nightly pid=4018644 at=2026-12-03T03:30:04+08:00`。
- 定性：无写令牌（401）/ 设备被占（409）都是**状态**，不是门禁红、也不是产品故障。窄判据当堂绿读数记
  **未测**，不空转复跑、不抢靶、不绕单消费者锁。

### 1.4 红读数与抖动（只读治理仓 `ops/state/sweep-nightly-*.json`，逐条复算）

| 扫档 | main_sha | target | `device_composer_typing.py` | `device_contacts_subscribe.py` | `device_app_not_prod_selftest.py`（tsv=`needs_device=no`） | 全轮分布 |
|---|---|---|---|---|---|---|
| `nightly-20261201-111913` | `4d1fe25190` | gavin@m1/emulator-5554 | **passed** 169s | **passed** 77s | passed 52s | 115：81 P / 31 F / 3 wedged |
| `nightly-20261202-033000` | `979ee3799e` | gavin@m1/emulator-5554 | **failed** 224s | **failed** 640s | passed 42s | 28：14 P / 11 F / 3 wedged |
| `nightly-20261203-033003` | `f9e6c12b76` | gavin@m1/emulator-5554 | **failed** 517s | **failed** 342s | **failed** 413s | 06:13 时 28：7 P / 21 F（仍在推进） |

与首实例 §1.2/§4 数字**逐条一致**。旁证：`device_app_not_prod_selftest` 在 `ops/device_gates.tsv:20` 标
`needs_device=no`（「机制自检：静态 + 纯函数，不碰设备」），12-03 同轮也红 413s ⇒ 红的主体在设备/执行层，
不是这两格单独回归。两格在坏扫里都排在**后段**（12-02：04:40/04:43，其后 3 道秒级 wedge 判整轮 wedge；
12-03：05:19/05:28），是长跑模拟器后段退化的已知窗口。

## 2. 逐条定性（产品 / 夹具 / 环境）——与首实例一致

| gate | 定性 | 区分证据 | 可改路径里有缺陷？ |
|---|---|---|---|
| `device_composer_typing` | **环境**（主体）+ **夹具**（同类，已清） | 同靶 12-01 绿、12-02/12-03 坏窗口红；12-03 同轮 `needs_device=no` 自检也红；绿红档 gate blob 同码（§1.2） | 是（`gw/tests/`，`1ce85ff` 已改 `:96`→`:100`） |
| `device_contacts_subscribe` | **环境**（唯一） | 同上；`:52` 已是被测树，全文件无主仓可执行字面量 | 否 |

- **不是产品缺陷**：两格 12-01 同靶绿；12-03 同轮连不碰设备的合成自检也红。
- **不是断言口径错**：本单（含首实例）未动任何断言 / 阈值 / 观察窗。
- **夹具缺陷只在 `device_composer_typing.py`**：写死主仓 `gw` 路径（已修）。此修复**不解释**夜间红
  （夜间扫的被测树 `PRODUCT_REPO=~/hermes_space/hermeslink` 时，改前字面量与改后表达式指向同一 `gw/`，
  行为等价）；它清的是「非主仓树里读数不描述被测树」这一同类缺陷（与 M-800/M-805/M-808/M-811/M-812 同族）。

## 3. 并发实例证据（本工位实测）

- 本实例开工时 `gw/tests/device_composer_typing.py` 已被另一实例改过（我读到 `:96` 为注释、`:100` 为
  `Path(__file__)`）；`gw/tests/M-813-20261203.md` 已存在（untracked），此后两者被 `git add`（`A`/`M`
  暂存态），最终落成 `1ce85ff`（`git show --name-only` = 这两个文件）。
- `~/.local/share/opencode/` 下多会话并存（`ses_*` 数十条），与 M-805/M-808 记录的「同工位并发实例」同现象。
- 本实例不与其争相提交；仅落本复核报告（**未 `git add -A`**，防误带首实例文件与同工位他人文件
  `M-805/808/809/810-second-instance-20261203.md`）。

## 4. 改了哪些文件

- **新增** `gw/tests/M-813-second-instance-20261203.md`（本复核）。
- **未改任何代码 / 判据 / 断言 / 阈值**；未动 `ops/`（禁改）、`macos/`（禁改）、`app/`；
  未动首实例的 `gw/tests/M-813-20261203.md` / `gw/tests/device_composer_typing.py`。

## 5. 未验证 / 边界（状态，非故障）

- 窄判据当堂**绿读数：未测**（鉴权已过、卡设备单消费者 409；设备被 `nightly-20261203-033003` 占用）。
  不空转复跑、不抢靶、不绕锁。
- 修复的端到端设备数字：**未测**（同上）；静态证据 = `py_compile rc=0` + 新旧路径 import 语义 +
  主仓态等价 + 绿红档 blob 同码 + 历史扫档 + 残留字面量清点。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未读或打印任何密钥类文件、未打印网关 env 值。

BLOCKED: 本单交付已由**并发的另一个 M-813 实例**在本工位完成（`1ce85ff` 修夹具 + 首实例报告）；
本实例独立复核通过、无需新增改动。窄判据当堂绿读数**未取得** —— 本实例实测 `HLOPS_TOKEN`/`HLOPS_ATTEMPT_ID=883`
已注入、`hlops run` 返回 **409 `device_run_serialized`**（鉴权已过、卡设备单消费者），
与首实例 §1.1 记的 **401**（无写令牌）**不同源**；以本实例的 409 为准。设备占用与鉴权都是状态、非故障。
