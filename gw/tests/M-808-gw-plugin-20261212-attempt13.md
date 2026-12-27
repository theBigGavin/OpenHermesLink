# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 attempt13（本 run 独立读数）

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin`（分支 `lane/gw-plugin`）。
本 run 收工时 HEAD == `main` == `65e34a2`（工作树仅有本文件为未跟踪新增）。

## 0. 结论（一句话）

产品修复（并集投递 + `MAX_WS_MSG`）与判据观测通道修复（`d0cf686`）**均已落在 main**；
完成定义 §1/§2 满足（merge-base rc=0 / `main..lane`=0 / `prose_ask` 在 main）。
完成定义 §3（窄判据 `device_approval_shade` 转绿）**本 run 取不到**：本沙箱**无 hlops 写令牌**
→ `ops/hlops run` 实读 **401 `write requires a valid X-HLOPS-Token`**（**凭据缺失=状态，非判据判定**）。
⇒ 交回 BLOCKED（红在环境边界，不在本 lane 代码）。

---

## 1. 工位 / 主仓事实（`git` 实测）

```bash
$ git merge-base main lane/gw-plugin      # 65e34a286a084f1eedf7ddaac2990a1fc503a495 ; rc=0
$ git rev-list --count main..lane/gw-plugin   # 0
$ git rev-parse main HEAD                 # 65e34a2 == 65e34a2
$ git cat-file -e main:gw/hermeslink_gateway/prose_ask.py && echo present   # present
```
⇒ 拓扑守卫不再触发（`lane/gw-plugin` 与 `main` 同源、同指针）；`prose_ask` 依赖链在 main。

产品修复（在 **main** 内，提交 `2090934`，`grep -n` 实测）：

| 项 | 工位 file:line | 语义 |
|---|---|---|
| 并集投递 | `gw/hermeslink_gateway/app.py:134` `apply_subscription_frame`；`hello` 播种 `:159`；`subscribe` **并集** `:161`；handler 调用 `:3979` | `subscribe` 只增量合并，不再丢掉没重复的 pair |
| 帧上限 | `:267` `MAX_WS_MSG = int(os.environ.get("HERMESLINK_MAX_WS_MSG", str(8*1024*1024)))`；三处设备/中继/节点 WS `max_msg_size=MAX_WS_MSG`（`:3918` / `:4587` / `:4772`） | 64 KB 的 POST 正文上限不再被误当 WS 单帧上限 |

同类扫描（`grep -n`，工位树）：
`MAX_TEXT_LEN` 仅剩 `:258` 定义 + `:3679/3680`（POST 正文校验，正确用途）；
`max_msg_size=MAX_TEXT_LEN` 站点 = 0；`WebSocketResponse(` 四处 = `:1997 max_msg_size=0`（relay 出站，故意无界）+ 上述三处。

## 2. 判据观测通道修复（同工位并发提交 `d0cf686`，已在 main）

`gw/tests/device_approval_shade.py`：设备 id 观测由 **logcat** `device authenticated:`（release 包不产，
`HlLog` 的 logcat 镜像为编译期开关，M-781）改读被测网关 `GET /api/v1/diagnostics → clients[].device`
（`connected_device_ids()` `:94` / `app_device_id(baseline)` `:119`；13 条 `check(` 断言标签/阈值/观察窗未改）。
`handle_diagnostics` 确实返回 `clients[].device`（`app.py:1444-1450`，`"device": c.device_id or None`）
⇒ 新观测通道有真来源，且 release 也在。

## 3. 官方窄判据命令读数（唯一验收口径）—— 本 run 一次，未复跑

命令（工位目录，story 的 verify_cmd 原文）：
```bash
$ HLOPS_LANE=gw-plugin python3 <infra>/ops/hlops run --kind check --gates device_approval_shade --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
rc=1
```
**这不是 `device_approval_shade` 的判定**，是本沙箱未注入 hlops 写令牌（`~/.hermes` 为 tmpfs，回挂清单里
无 `hlops.token`/`hlops-tokens/`；机制见 `ops/docs/lane-cred-inject.md`）= **凭据缺失（状态，非故障）**。
按铁律只取一次读数、不复跑。

## 4. 台账旁证（本 run 经 hlopd 只读端点 `GET /status`、`GET /runs/<id>` 独立读取）

- **完成定义 §3 上一次真跑**：run `20261212-084039-9686`（kind=lane, actor=gw-plugin）闸行
  `device_approval_shade.py FAIL 12/13 passed 209.0s`。
  - 该 run 起于 **08:40:39**，早于判据观测修复 `d0cf686` 落 main 的时间 **09:07:08** ⇒ **尚无任何 run 跑过修好的判据**。
  - `d0cf686` 提交信息把 12/13 的唯一 FAIL 归为「自己的设备 id 观测读 release 不产的 logcat」（问题单 #1004）；
    与旧夹具「唯一依赖 logcat 的断言 = `:94 app_device_id`」一致（run 全文日志在 `hlopstate/`，本沙箱不可见，
    故此为**旁证 + 代码一致性**，非本 run 直读日志原文）。
- **网关新鲜度**：run `20261212-090024-505c` 闸行
  `gateway_runs_current_code FAIL — 网关跑的是旧代码：进程启于 2026-12-03 17:30:05，而 gw/hermeslink_gateway gw/run.py 在 2026-12-12 08:53:14 之后还改过`。
  staging 网关（判据的 `BASE=9890`）与 prod（8890）同属 `resident_units.tsv` 的 `gw/hermeslink_gateway` 消费方
  ⇒ 未重载前，**被判网关跑的是 08:53 之前的代码**。
- **设备独占**：`ops/state/single_entry.trace` 末段（accept-pump2 分片扫背靠背）
  ```
  2026-12-12 08:44:59  acquire name=device pid=970379  runid=20261212-084458-0362
  2026-12-12 08:59:10  acquire name=device pid=1018801 runid=20261212-085909-5c70
  2026-12-12 09:08:48  acquire name=device pid=1069527 runid=20261212-090847-a106
  ```
  本 run 时刻仍无 release ⇒ 即便有写令牌，`hlops run` 也会回 **409 `device_run_serialized`**（状态，非判据判定）。

## 5. in-process 读数（工位 venv，无设备 / 无 Postgres / 无 aiohttp 服务）

```bash
$ .venv/bin/python gw/tests/app_subscribe_union_test.py   # 7 PASS / 0 FAIL，fails=0
$ .venv/bin/python gw/tests/app_ws_msg_size_test.py       # 7 PASS / 0 FAIL，fails=0
```

## 6. 交回（BLOCKED）

**BLOCKED: 完成定义 §3 的窄判据本 run 取不到绿。三重环境边界（均在 lane 权限外）：
① 本沙箱无 hlops 写令牌 → `hlops run` 实读 401（凭据缺失=状态）；
② 设备被 accept-pump2 分片扫背靠背独占（`single_entry.trace` 08:44:59→08:59:10→09:08:48 无空档，M-821 禁抢）；
③ staging/prod 网关自 `08:53:14`（app.py 修复落 main）起未重载，`gateway_runs_current_code` 09:00 起红
⇒ 判据被测的 9890 跑的是 08:53 之前的代码。
完成定义 §1/§2 已满足（merge-base rc=0；`main..lane`=0；`prose_ask` 在 main）；产品修复在 main，
判据观测通道修复（`d0cf686`）也在 main；本 run 无任何在 lane 内可改但未改之处。**

## 7. 未做 / 未测

- 未改产品逻辑、未改判据壳/断言/阈值（观测通道改动由并发提交 `d0cf686` 落位，本 run 只复核其前提）；
- 未复跑窄判据（一次读数足矣）、未跑完整设备扫、未 push、未重启服务、未发版、未抢/杀设备、未读或打印任何密钥与网关 env 值；
- 未取得官方 `== check end device_approval_shade rc=0 ==`：受 §3/§4/§6 阻塞，非本 lane 内可解。
