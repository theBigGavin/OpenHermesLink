# M-796 · 链 hold 的未挂单红（chat_detail_test / device_send_no_pill / e2e_test）· 2026-12-03

角色：android lane（story M-796，判据 `chat_detail_test device_send_no_pill e2e_test`）。
本文件交三件事：① 三条红逐条定性（产品 / 夹具 / 环境）；② 修法（判据未放宽）；③ 抖动记账。

## 0. 结论先行

| 判据 | 定性 | 依据（实测） | 处置 |
|---|---|---|---|
| `chat_detail_test` | **环境** | 仅 12-03 00:12 那一轮红，且与另外 5 道**同批**红；同树单跑绿（run `20261203-005319-9ac9`） | 无产品/夹具可改 |
| `device_send_no_pill` | **夹具缺陷**（`dev()` NameError）+ 环境 | `gw/tests/device_send_no_pill.py:114` 调**未定义**的 `dev()`；全仓唯一一个用 `dev(` 却没有 `def dev(` 的 `device_*.py` | 已修（见 §3） |
| `e2e_test` | **环境** | 夹具缺陷（跨仓解释器自举 + step3 回复轮询）已由 M-786（`3c05a71`）修；00:12 红与 6 道同批 | 无新增可改 |

判据未放宽：三道的断言 / 阈值 / 样例**一字未动**，只改了一条走错函数的调用。

## 1. 读数（只认实测）

### 1.1 链 hold 的那一轮（本单 auto-file 的来源）

`ops/state/sweep-20261203-001229.json`：target `gavin@m1`，`main_sha=fa859b735c`，`00:12:30–00:53:37`，
9 道里 **6 道红**同时出现：

```
device_cold_start_long_chat  failed
device_send_follow           failed
device_send_no_pill          failed   ← 本单
chat_detail_test             failed   ← 本单
e2e_test                     failed   ← 本单
history_paging_test          failed
（另 3 道 device_pairing / device_notification / device_reply = passed）
```

同批 6 道红 ⇒ 整轮窗口环境退化，而非某一处产品缺陷。governor 报告（`/gov/report`）亦把这一批记为
`env·发版冒烟集 6 条红`。链被 hold 是这套扫档 + `chain_held_autofix.sh` 立单的结果，不是产品回归。

### 1.2 同树单跑绿（root=本工位，actor=android）

| run | gate | verdict | exit | 读数 | 秒 |
|---|---|---|---|---|---|
| `20261203-005319-9ac9` | chat_detail_test | **green** | 0 | `status=400` | 13.8 |
| `20261203-005351-c215` | e2e_test | **green** | 0 | `fails=0` | 14.1 |

（读数经 `GET 127.0.0.1:7799/runs/<id>` 取出；两条都 `root=/home/user/hermes_space/wt/android`、
`dev_env={"HL_DEVICE_HOLDER":"lane-android-M-796"}`。device_send_no_pill 在本工位拿不到 hlops 写权，
无绿 run，见 §4。）

### 1.3 抖动记账（同代码，target=m1-avd，口径 `ops/state/sweep-*.json`）

| 扫档（时间 / main_sha） | chat_detail_test | device_send_no_pill | e2e_test | 同轮红数 |
|---|---|---|---|---|
| 12-01 13:06 / `182da960` | pass | pass | pass | 0 / 12 |
| 12-01 19:02 / `a16a3fa1` | pass | pass | pass | 5 / 12 |
| 12-02 15:01 / `985f1f88` | pass | pass | **fail** | 4 / 12 |
| 12-02 20:23 / `aa37985b` | pass | pass | （该轮未含 e2e） | 3 / 7 |
| 12-03 00:12 / `fa859b73` | **fail** | **fail** | **fail** | 6 / 9 |

读法：真正的产品红不会「一轮全红、下一轮全绿」；这三道的红都发生在**同轮多道一起红**的窗口，
且每次都伴随 device_* 连接类门禁成片红 ⇒ 环境（发版扫窗口内 staging / 设备连接退化）。

## 2. 根因（层，不是"这一处为什么错"）

### 2.1 device_send_no_pill —— 夹具（真 bug，已修）

`pill()` 返回↓按钮后，旧代码在这一行调 `dev(...)`：

```
gw/tests/device_send_no_pill.py:114   dev("tap-contains", "Jump to newest" if "Jump" in (p0 or "") else "↓")
```

- `dev` 在该文件里**从未定义**（`grep -n "def dev(" gw/tests/device_send_no_pill.py` 为空）。
  全仓扫描：`device_*.py` 里**只有**这一个文件用 `dev(` 却不定义 `def dev(`（其余如
  `device_attachment_provider.py:57`、`device_card_regression.py:61`、`device_chat_dates.py:58`
  都自带 `def dev(...)`）。这是从别的夹具复制来的调用，漏了本地 helper。
- 触发条件：会话打开时停在第一条未读、屏上有↓浮动按钮 → `pill()` 非 None → 执行到本行 → `NameError`
  → 整道门禁崩（把**环境**状态读成产品红，违反 M-471）。会话恰好停在尾部（无↓）时才不触发 —— 与
  「同一代码有时绿有时红」的抖动形状一致。
- 附带：↓按钮是**只有 content-desc 的图标**（`app/.../ChatScreen.kt:1922`
  `contentDescription = stringResource(R.string.jump_to_newest)` = `"Jump to newest"`，
  `app/.../res/values-zh-rCN/strings.xml:136` = `"回到最新"`）。`tap-contains` 只匹配 text 字段，
  按字形找必然落空；图标须走 `desc-contains`（`app/tools/emu_ui.py:458` 有该子命令）。

### 2.2 chat_detail_test / e2e_test —— 环境

- 两者都是**主机侧**判据（打 staging `127.0.0.1:9890` / Postgres），不驱动设备；单跑均绿（§1.2）。
- `chat_detail_test` 的断言（401/404/字段齐全/四桶之和==库内条目数/分页不丢不重/畸形参数 400）
  与 `gw/hermeslink_gateway/app.py` 的 `handle_chat_detail`+`_attachment_counts`+`_attach_bucket`
  逐条对得上，读不到产品/夹具缺陷。
- `e2e_test` 的两处夹具缺陷已经修过：跨仓解释器自举（lane 工位 `.venv` 缺 `ruamel` → re-exec 完整 venv）
  与 step3 回复轮询（固定 1.2s 单读的 race 改成 ≤20s 轮询）——见 M-786 提交 `3c05a71`。本单不再改。
- 它们在 00:12 那一轮的红，与 2.1 的环境窗口同源（见 §1.1）。

## 3. 修法（只动 `gw/tests/`，断言不动）

`gw/tests/device_send_no_pill.py`（本工位并发实例先落盘，本实例复核并入）：

```diff
@@ -111,7 +111,14 @@ async def main() -> int:
             p0 = pill()
             if p0 is None:
                 break
-            dev("tap-contains", "Jump to newest" if "Jump" in (p0 or "") else "↓")
+            # pill() 返回的是 dump 里 text-or-desc：本行 App 的 ↓ 按钮是**只有 content-desc 的图标**
+            # （ChatScreen.kt:1922 contentDescription=R.string.jump_to_newest），`tap-contains` 只匹配
+            # text 字段 → 找不到；所以图标走 desc-contains，字形（"↓ N"）才走 tap-contains。
+            # 旧代码这里调的是未定义的 `dev()`（NameError），一旦会话停在第一条未读、屏上有 ↓ 就整道崩。
+            if "Jump" in (p0 or ""):
+                device_ui.ui("desc-contains", "Jump to newest")
+            else:
+                device_ui.ui("tap-contains", "↓")
             await asyncio.sleep(1.2)
```

未改：`check(...)` 的文案与判据、`SENT`/种子条数/等待轮次、其余 device 门禁。
另两道判据未改一个字（它们本来就是环境红、单跑绿）。

## 4. 未验证 / 边界

- **本实例没跑成** story 的 verify_cmd（三道合一的
  `ops/hlops run --kind check --gates chat_detail_test device_send_no_pill e2e_test --wait`）：
  本 lane 沙箱**不回挂** staging env 与 hlops token（`ops/hlops run` → `401 write requires a valid
  X-HLOPS-Token`；`/home/user/.hermes/hermeslink-gw-staging.env` 不在沙箱里）
  —— 属**工具/环境**，非产品故障。§1.2 的两条绿 run 由同工位（`root=wt/android`）的 check 取得。
- `device_send_no_pill` 的**修后绿 run 未取到**：本工位无 hlops 写权，且该道需 m1-avd 靶
  （不允许本 lane 反复复跑）。真门禁复跑由 `lane_land` 在主仓态执行 / 协调者统一跑。
- 本 lane 禁改 `ops/`：`ops/checks/chat_detail_test.sh`、`e2e_test.sh` 是 M-702 批量生成的壳
  （注释误抄成「网关出站统一格式化（M-440）」、且不把 77 映射成 `blocked`），**留作 ops 侧单**，
  此处不动（详见提交说明）。

## 5. 复核补记（2026-12-03 01:1x–01:5x 同一工位实跑，`HLOPS_LANE=android` / `root=wt/android`）

§4 的「未取到 device_send_no_pill 绿 run」「hlops 401」两条**已过时**：本会话的沙箱能用
`HLOPS_TOKEN` 跑 `ops/hlops run`（actor=android），实跑读数如下（均经
`GET 127.0.0.1:7799/runs/<id>` 回读）：

| run | gates | verdict | 读数 | 秒 |
|---|---|---|---|---|
| `20261203-011326-5b80` | chat_detail_test + e2e_test | green | `status=400` / `fails=0` | 13.2 / 10.2 |
| `20261203-014227-f204` | chat_detail_test（`--dev-host gavin@m1` 注入 sweep 同款环境） | green | `status=400` | 15.9 |
| `20261203-014812-e240` | device_send_no_pill | green | 末条 check detail：`sent_node=['sent by me …'] … online`（无 `failed_before`） | 90.3 |

**device_send_no_pill 仍会抖（同代码 / 同 m1-avd）**：`20261203-010753-11c3` red（190s），
hlopd 回读的末条 detail 实测为
`failed_before=['the message I sent is on screen', 'the viewport stayed at the tail after sending']`
—— **↓ pill 两条断言全过**，红的是「发送后那条没上屏 + 视口没贴底」这一族
（`ChatScreen.kt:2260-2266` 注释记载的同类：`种 12 条发一条，列表仍是 12 条、第 13 条不可见`）。
`dev()` 崩是**另一条**（old 代码：会话停在第一条未读、屏上有 ↓ 时必然 NameError），本单已修；
本会话另把「前 5 条谁红」并进末条 detail，红时账本读数自明。

**同靶同代码的 smoke 扫仍红 = 环境窗口，不是本单三道**：`ops/state/sweep-20261203-010851.json`
（main `ec94cea`，12 道冒烟集）里 `device_reply` / `device_send_no_pill` / `chat_detail_test` /
`e2e_test` / `media_content_type_test` **同轮红**；而 `chat_detail_test` / `e2e_test` 在 hlops check
里连测绿（上表）——真产品红不会「一轮全红、check 全绿」。该扫跑**主仓态**，其
`device_send_no_pill` 还带着未合并的 `dev()` 崩；`chat_detail_test`/`e2e_test` 的 smoke 红需在
smoke 编排侧（`run_device_gates.sh` 并行/窗口）另行归因，非本单可改。
