# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 窄判据实跑 + 落位读数

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin`（分支 `lane/gw-plugin`）。
本 run 收工时 HEAD：`d0cf686`（同工位并发 attempt 刚落位判据观测通道，见 §3）；被核 main：`ab8ba79`。

## 0. 结论（一句话）

完成定义 §1/§2（重植到同源支 + 保住 `prose_ask`）**已满足**（§2 读数：merge-base rc=0）；
完成定义 §3（窄判据 `device_approval_shade` 转绿）**本 run 取不到**：**本 attempt 有 hlops 写令牌**，
`ops/hlops run` 实读 = **409 `device_run_serialized`**（整轮分片扫 `20261212-085909-5c70`／随后
`20261212-090847-a106` 连续持设备）——**设备单消费者被占（状态，非故障）**，不是判据判定。⇒ BLOCKED。

## 1. 本 run 相对前几 attempt 的独立读数（唯一增量）

前几 attempt 的 `hlops run` 回 **401**（无写令牌）。**本 attempt 的沙箱注入了令牌**
（`env | grep HLOPS`：`HLOPS_TOKEN` 存在、`HLOPS_TOKEN_FILE=/home/user/.hermes/hlops.token`、
`HLOPS_ATTEMPT_ID=1360`），故能真正提交 run、拿到服务器的**语义**回复：

```bash
$ cd /home/user/hermes_space/wt/gw-plugin
$ HLOPS_LANE=gw-plugin python3 <infra>/ops/hlops run --kind check --gates device_approval_shade --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_approval_shade"],
 "reason": "已有整轮扫 run 在跑（20261212-085909-5c70） —— 设备是单消费者资源，拒绝再起 kind=check（设备类）",
 "hint": "等发版链 / 在跑的扫结束再提交…"}
```

**设备占用证据（连续、无空档）**：`ops/state/single_entry.trace` 末段
```
2026-12-12 08:59:10  acquire name=shard_sweep … runid=20261212-085909-5c70
2026-12-12 08:59:10  acquire name=device      … runid=20261212-085909-5c70
2026-12-12 09:08:48  acquire name=shard_sweep … runid=20261212-090847-a106
2026-12-12 09:08:48  acquire name=device      … runid=20261212-090847-a106
```
`ops/state/sweep-20261212-085909-5c70-mini2-avd.json` mtime `09:08:41`（该轮 ~9.5min 结束），
**7 秒后** `090847-a106` 又占设备 ⇒ 收单/落位腿的分片扫**背靠背**占着唯一可用靶（mini2-avd）。
按铁律只取一次读数、不复跑。

## 2. 完成定义 §1/§2 读数（重植 + 依赖链）

```bash
$ git merge-base main lane/gw-plugin     # ab8ba799aec540d81578c21bb8c4000682b75733 ; rc=0
$ git log --oneline main..lane/gw-plugin # 1 条（d0cf686，见 §3；同源支上的增量）
$ git log --oneline lane/gw-plugin..main # 0 条
$ git cat-file -e main:gw/hermeslink_gateway/prose_ask.py && echo present   # present
$ git grep -n "from . import prose_ask" main -- gw/hermeslink_gateway/app.py
main:gw/hermeslink_gateway/app.py:61:from . import prose_ask
```
⇒ 拓扑守卫（`ops/lane_land.sh:140-146`：仅 `merge-base rc≠0` 时 exit 3）**不再触发**；`prose_ask` 依赖链在 main。

**`lane_land.sh` 直接读数（工位沙箱内跑，一次）**：
```bash
$ bash <infra>/ops/lane_land.sh gw-plugin M-808
== 落位分支=lane/gw-plugin（story 最近租约工位=无）
!! 主仓有 1197 处未提交改动：拒绝合并（可能动了不该动的文件）
…
rc=2
```
- `rc=2`（**不再是 §1 目标要排除的 `rc=3`**）：说明脚本已**越过拓扑守卫**（打印出的落位分支 `lane/gw-plugin` 与 main 有共同祖先）。
- `1197 处`是**沙箱可见性假象**：lane 沙箱只把 `.../hermeslink/.git` 只读挂进来（bwrap 行
  `--ro-bind /home/user/hermes_space/hermeslink/.git …`），主仓工作树文件不在沙箱 → 对沙箱而言全部「deleted」。
  主仓真实态须在**宿主**跑 `lane_land.sh` 才作数（本 lane 不碰主仓、不在宿主执行）。

## 3. 产品修复与判据（本轮工位树 file:line）

产品修复（在 **main** 内，提交 `2090934`）：
| 项 | file:line |
|---|---|
| 并集投递 | `gw/hermeslink_gateway/app.py:134 apply_subscription_frame`；hello 播种 `:159`；subscribe 并集 `:161`；handler 调用 `:3979` |
| 帧上限 | `:267 MAX_WS_MSG`（默认 8MB）；三处 WS `max_msg_size=MAX_WS_MSG` `:3918 / :4587 / :4772` |
| 依赖链 | `:61 from . import prose_ask` + `gw/hermeslink_gateway/prose_ask.py` |

同类扫描（main 树）：
```bash
$ git grep -n "max_msg_size=MAX_TEXT_LEN" main -- gw/hermeslink_gateway/   # 无（rc=1）
$ git grep -n "subscriptions = \|subscriptions |=" main -- gw/hermeslink_gateway/
main:gw/hermeslink_gateway/app.py:159:            self.subscriptions = incoming   # hello 播种（正确）
main:gw/hermeslink_gateway/app.py:161:            self.subscriptions |= incoming  # subscribe 并集（修复）
$ git grep -n "WebSocketResponse(" main -- gw/hermeslink_gateway/
:1997 max_msg_size=0（relay 出站，故意无界）/ :3918 :4587 :4772 = MAX_WS_MSG
```
⇒ 「64KB POST 上限被误当 WS 帧上限」与「subscribe 整集替换」两类**各只此一处**，已清干净。

判据观测通道（**同工位并发 attempt 提交** `d0cf686`）：`gw/tests/device_approval_shade.py`
把设备 id 观测由 logcat `device authenticated:` 改读网关 `GET /api/v1/diagnostics → clients[].device`
（`connected_device_ids()` / `app_device_id(baseline)`；13 条 `check(` 断言标签/阈值/观察窗未改）。
**本 run 独立复核了它的前提**（release 包确无该 logcat 行）：
- `app/.../HlLog.kt`：logcat 走**编译期**开关 `BuildConfig.HL_LOG`，release 折掉 `android.util.Log`；
- `app/app/build.gradle.kts:103`：release `buildConfigField("boolean","HL_LOG","false")`；
- `app/.../GatewaySocket.kt:112`：`HlLog.i("socket","device authenticated: $deviceId")`（release 不产）；
- `app/.../Link.kt:1590`：`linked (hello.ack)` 走**裸** `android.util.Log`（release 仍在）⇒ `wait_linked` 能过、该 id 断言读空。

## 4. 交回（BLOCKED）

**BLOCKED: 完成定义 §3 的窄判据本 run 取不到绿——本 attempt 有写令牌，`hlops run` 实读 409
`device_run_serialized`（整轮分片扫 `20261212-085909-5c70` / `20261212-090847-a106` 背靠背占设备，
`single_entry.trace` 08:59:10→09:08:48 无空档）；设备单消费者被占=状态，非判据判定，非本 lane 内可解。
完成定义 §1/§2 已满足（merge-base rc=0；`prose_ask` 在 main；工位树产品修复齐备 + 判据观测通道 d0cf686）。
工位沙箱内 `lane_land.sh` = rc=2（已越过拓扑守卫、不再 rc=3；「主仓脏 1197」是沙箱只挂 `.git` 的假象，
真读数须宿主）。**

## 5. 未做 / 未测

- 未改产品逻辑、未改判据断言/阈值（`device_approval_shade.py` 的观测通道改动由并发 attempt `d0cf686` 落位，本 run 只独立复核其前提，未再动刀）；
- 未复跑窄判据（一次读数足矣）、未跑完整设备扫、未 push、未重启服务、未发版、未抢/杀设备；
- 未取得官方 `== check end device_approval_shade rc=0 ==`：受 §1/§4 的设备占用阻塞。
