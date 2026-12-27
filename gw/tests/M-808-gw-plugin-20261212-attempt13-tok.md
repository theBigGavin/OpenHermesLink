# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 attempt13（token-present 兄弟读数）

> 落位说明：本文件与同工位并发 attempt 的 `M-808-gw-plugin-20261212-attempt13.md`
> （提交 `b6084fd`，其 run 沙箱**无**写令牌→`hlops run` 回 **401**）是**同一次 attempt13 的两份读数**。
> 本 run 沙箱**有**写令牌（`HLOPS_TOKEN` 存在、`HLOPS_ATTEMPT_ID=1361`）⇒ `hlops run` 越过凭据、
> 实读 **409 `device_run_serialized`**。两份互补（401=凭据缺失；409=设备被占），均在状态层、非判据判定。
> 本文件不重复 `attempt13.md` 已有的 `gateway_runs_current_code` 红等读数，只记本 run 离线复认 + 409 原文。

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin`（分支 `lane/gw-plugin`）。
本 run 收工时 HEAD：`9cf14f3`（父 `b6084fd`）；被核 main：`65e34a2`。

## 0. 结论（一句话）

完成定义 §1/§2 **本 run 独立复认成立**（merge-base **rc=0**；`lane_land.sh gw-plugin M-808` **rc=2 ≠ 3**；
`prose_ask` 依赖链在 main）。完成定义 §3（窄判据转绿）**本 run 取不到**：**有**写令牌时 `ops/hlops run`
实读 = **409 `device_run_serialized`**（整轮分片扫 `20261212-090847-a106` 持唯一可用靶）= **状态、非故障**。
叠加 `attempt13.md` 同工位读数 ③（`gateway_runs_current_code` 红：被判网关进程启于 2026-12-03，早于修复）
⇒ §3 双重环境边界（设备被占 + 网关未重载），均在 lane 权限外。⇒ BLOCKED。

## 1. 完成定义 §1/§2 读数（本 run 独立跑，非转述）

```bash
$ git merge-base main lane/gw-plugin
65e34a286a084f1eedf7ddaac2990a1fc503a495        # ; rc=0
$ git log --oneline main..lane/gw-plugin          # 仅本 lane 增量（见 §3 基线）
$ git show 65e34a2:gw/hermeslink_gateway/app.py | grep -n 'from . import prose_ask'
61:from . import prose_ask                          # §2 依赖链在 main
$ git ls-tree -r --name-only 65e34a2 | grep prose_ask
gw/hermeslink_gateway/prose_ask.py               # §2 依赖链文件在 main
```

`lane_land.sh` 直接读数（工位沙箱内跑，一次）：

```bash
$ bash <infra>/ops/lane_land.sh gw-plugin M-808
SIDE-EFFECT-CHECK: gate_shells=1/1 (gates=device_approval_shade)
== 落位分支=lane/gw-plugin（story 最近租约工位=无）
!! 主仓有 1199 处未提交改动：拒绝合并（可能动了不该动的文件）
…
rc=2
```

- **rc=2（不再是 §1 要排除的 rc=3）**：脚本已**越过拓扑守卫**（`lane_land.sh:140-146` 仅在
  `merge-base rc≠0` 时 exit 3）——落位分支 `lane/gw-plugin` 与 main 有共同祖先。
- `1199 处`是**沙箱可见性假象**（`lane_land.sh:158-162`）：lane 沙箱只挂主仓 `.git`、不挂主仓工作树
  文件 ⇒ 对沙箱而言全部「deleted」。主仓真实洁净度须在宿主复跑（本 lane 不碰主仓、不在宿主执行）。

## 2. 完成定义 §3 读数（窄判据实跑，一次；未复跑）

```bash
$ cd /home/user/hermes_space/wt/gw-plugin
$ HLOPS_LANE=gw-plugin python3 <infra>/ops/hlops run --kind check --gates device_approval_shade --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_approval_shade"],
 "reason": "已有整轮扫 run 在跑（20261212-090847-a106）",
 "hint": "等发版链 / 在跑的扫结束再提交（设备单消费者，并发起会互相顶掉）…"}
# hlops rc=1
```

设备占用证据（`ops/state/single_entry.trace` 末段 + holder，本 run 时刻 09:14–09:16）：

```
2026-12-12 08:59:10  acquire name=device … runid=20261212-085909-5c70
2026-12-12 09:08:48  acquire name=device … runid=20261212-090847-a106
# ops/state/single_entry/device.lockd/holder:
#   pid=1069527 runid=20261212-090847-a106 started=2026-12-12 09:08:48 epoch=1797037728 host=node-1
# holder 09:08:48 起至今无 release ⇒ 设备被占=状态（#1060 口径，M-821 禁抢）。
```

被判网关：`hermeslink-gw-staging.service:16-20` 的 `WorkingDirectory=/home/user/hermes_space/hermeslink`
+ `ExecStart .../hermeslink/gw/run.py` ⇒ 消费 main；`attempt13.md` §4 的 `gateway_runs_current_code`
（run `20261212-090024-505c`）已实测 **红**（进程启于 2026-12-03，早于修复）⇒ 点位 `BASE=9890` 跑的是
08:53 之前的代码；修复落 main 后**未经重载**（本 lane 不重启服务）。

## 3. 产品修复（已在 main 内，提交 `2090934`；本 run 未改，仅复认）

| 项 | file:line（main @ 65e34a2） |
|---|---|
| 并集投递 | `gw/hermeslink_gateway/app.py:134 apply_subscription_frame`；hello 播种 `:159`（`= incoming`）；subscribe 并集 `:161`（`\|= incoming`）；handler 调用 `:3979` |
| 帧上限 | `:267 MAX_WS_MSG`（默认 8MB）；三处设备/中继/节点 WS `max_msg_size=MAX_WS_MSG` `:3918 / :4587 / :4772` |
| 同类清零 | `git show 65e34a2:.../app.py` 中 `max_msg_size=MAX_TEXT_LEN` **0 处**（`MAX_TEXT_LEN` 仅 `:258/:3679` POST 正文口径，正确） |
| 依赖链 | `:61 from . import prose_ask` + `gw/hermeslink_gateway/prose_ask.py`（§2） |

判据观测通道（并发 attempt `d0cf686` 落位，已在 main）：设备 id 观测由 logcat
`device authenticated:` 改读网关 `GET /api/v1/diagnostics → clients[].device`（13 条 `check(` 断言
标签/阈值/观察窗**未改**）。本 run 未再动判据壳/断言/阈值。

## 4. 交回（BLOCKED）

**BLOCKED: 完成定义 §3 的窄判据本 run 取不到绿——有写令牌时 `hlops run` 实读 409
`device_run_serialized`（整轮分片扫 `20261212-090847-a106` 持唯一可用靶 mini2-avd，holder 09:08:48
起未 release）；叠加同工位 `attempt13.md` 的 `gateway_runs_current_code` 红（被判网关 2026-12-03 启动、
早于修复）。三重均在状态层（设备单消费者 #1060 / 网关未重载），非判据判定、非本 lane 内可解。
完成定义 §1/§2 已满足（本 run 独立复认：merge-base rc=0；`lane_land` rc=2≠3；`prose_ask` 在 main；
产品修复 `app.py:134/159/161+3979`、`MAX_WS_MSG :267→3918/4587/4772` 在 main）。**

## 5. 未做 / 未测

- 未改产品逻辑、未改判据壳/断言/阈值；未复跑窄判据（一次读数足矣）、未跑完整设备扫、未跑其它判据；
- 未 push、未重启服务、未发版、未抢/杀设备、未读或打印任何密钥/网关 env 值；
- 未取得官方 `== check end device_approval_shade rc=0 ==`：受 §2 设备占用 + 网关未重载阻塞。
