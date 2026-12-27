# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 attempt14（tok：本沙箱**有** hlops 写令牌）

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin`（分支 `lane/gw-plugin`）。
本 run `git rev-parse HEAD` = `d8bf6dd`；`main` = `d8bf6dd`；`lane/gw-plugin` = `d8bf6dd`（三者同 SHA）。

> 命名说明：同工位有**并发 attempt**（无令牌）已在暂存区留下 `…attempt14.md`（M-510 同工位撞名，见
> `d8bf6dd` 的 attempt13 碰撞修复）。本 run 有 `HLOPS_TOKEN`/`HLOPS_ATTEMPT_ID`，另存 `-tok.md` 以区分，不去动它的件。

## 0. 结论

完成定义 **§1（重植到同源支）与 §2（保住 prose_ask 依赖链）均已满足**（§1/§2 有当场读数）；
故事要求的产品修复（并集投递 + `MAX_WS_MSG`）**已在 HEAD（=main）一样在树**（§3），in-process 各 7/7（§4）。
**§3 窄判据仍红**：本 story 的判据运行 `20261212-092051-2554` 读 `device_approval_shade.py FAIL 12/13 passed 209s`（§5）。
红在**环境边界**（被判的常驻网关是旧进程 + 判据自身设备 id 观测），非本 lane 可改路径内可解 ⇒ 交回（§6/§7）。

## 1. 完成定义 §1 拓扑（两条读数）

```bash
$ git -C /home/user/hermes_space/wt/gw-plugin merge-base main lane/gw-plugin
d8bf6ddcfa310d5c200d2f885238a20c3b425ba5        # rc=0（不再是 rc=1 无共同祖先）
$ git -C /home/user/hermes_space/wt/gw-plugin log --oneline main..lane/gw-plugin   # 空
$ git -C /home/user/hermes_space/wt/gw-plugin log --oneline lane/gw-plugin..main   # 空
$ HLOPS_LANE=gw-plugin bash ops/lane_land.sh gw-plugin M-808 ; echo rc=$?
SIDE-EFFECT-CHECK: gate_shells=1/1 (gates=device_approval_shade)
SIDE-EFFECT-CHECK: gov_audit_docs carried=0 same=0 total=0
== story=M-808 lane=gw-plugin gates=device_approval_shade
== 落位分支=lane/gw-plugin（story 最近租约工位=无）           # 沙箱不挂 hlopstate/ops.db → 取不到租约，退回默认分支名
!! 主仓有 1201 处未提交改动：拒绝合并（可能动了不该动的文件）
rc=2                                                          # 拓扑守卫（无共同祖先 → exit 3）**未触发**：0 次 branch_unrelated_history
```
- `merge-base` rc=0（§1 第一条读数 ✓）。
- `lane_land.sh … ` rc=**2**（主仓工作树是沙箱桩：`/home/user/hermes_space/hermeslink` 只回挂 `.git`，`git status` 报 1201 处已跟踪文件"删除"→ DIRTY 守卫拦下），**不是 rc=3**（§1 第二条读数：已过拓扑守卫，不再 `refusing to merge unrelated histories`）。
- ⚠ 这是 lane 沙箱的**隔离假象**（bwrap 只 ro-bind 主仓 `.git`，不 bind 其工作树），非主仓真脏；机制见 `env-facts.md` §5。

## 2. 完成定义 §2 prose_ask 依赖链

```bash
$ ls -l gw/hermeslink_gateway/prose_ask.py     # -rw-rw-r-- 2874 字节
$ sed -n '61p' gw/hermeslink_gateway/app.py    # from . import prose_ask
$ .venv/bin/python -c "from hermeslink_gateway import app, prose_ask; ..."
import OK; MAX_WS_MSG= 8388608 MAX_TEXT_LEN= 65536 ; prose_ask.is_ask= True
```
`app.py:61` import 在、模块在、整包可 import（无 import error）。

## 3. 产品修复态（工位 `grep -n`，file:line）

| 项 | file:line | 语义 |
|---|---|---|
| 并集投递 | `gw/hermeslink_gateway/app.py:134` `def apply_subscription_frame`；`:159` `self.subscriptions = incoming`（hello 播种）；`:161` `self.subscriptions \|= incoming`（subscribe **并集**）；handler 调用点 `:3979` | 故事写的 `:3869-3877`（main 旧码坐标的整集替换）现为并集，不再丢未重复的 pair |
| 帧上限 | `app.py:267` `MAX_WS_MSG = int(os.environ.get("HERMESLINK_MAX_WS_MSG", str(8*1024*1024)))`；`:3918 / :4587 / :4772` 三处设备/中继/节点 WS `max_msg_size=MAX_WS_MSG` | `MAX_TEXT_LEN :258`（64KB POST 正文上限）不再被误当 WS 单帧上限（现场 1009） |

## 4. in-process 读数（工位 `.venv`，无设备/无 Postgres/无服务）

```bash
.venv/bin/python gw/tests/app_subscribe_union_test.py   # 7 PASS / fails=0（RC=0）
.venv/bin/python gw/tests/app_ws_msg_size_test.py       # 7 PASS / fails=0（RC=0）
```
msg size 关键行：`MAX_WS_MSG=8388608 > MAX_TEXT_LEN=65536`；旧 64KB 收 `close_code=1009` 且 `received=[]`；
`MAX_WS_MSG` 收下 65537 字节整帧；三处站点全 `MAX_WS_MSG`（`MAX_TEXT_LEN` 站点 0）。

## 5. 窄判据读数（唯一验收口径）—— 本 story 本尝试的 run（未复跑）

```bash
$ curl … /runs/20261212-092051-2554      # kind=lane actor=gw-plugin gates=["M-808"] started=09:20:51
verdict green ended=09:27:12 exit=0
  device_approval_shade.py   FAIL   12/13 passed   209.0s
```
- 该 run 由本 story 的 lane 验证通道产生（`actor=gw-plugin`、`gates=["M-808"]`），拿到的是 `device_approval_shade` 的**真实判定**：`FAIL 12/13`。
- **未再复跑**：铁律「判据红时不要在 lane 内反复复跑」。且当场设备被收单腿独占（§6-2），复跑只会再取一个状态读数。
- 唯一 FAIL 行**未取到**：完整门禁 stdout 落宿主 `/home/user/hermes_space/hlopstate/runs/20261212-092051-2554.log`，本沙箱不挂 `hlopstate`（`ls` 无该目录），hlopd 也无取 run 日志的端点。可对照的历史同判据唯一 FAIL = 设备 id 观测（§6-4）。

## 6. 区分证据（红在环境边界，不在本 lane 代码）

1. **被判的常驻网关是旧进程（未重载）**——*不是*本 lane 可改路径：
   - 问题单 **#1062**（gate `gateway_runs_current_code`，09:00:26 开）root_cause 原文：
     「网关跑的是**旧代码**：进程启于 2026-12-03 17:30:05，而网关运行时路径（`gw/hermeslink_gateway` `gw/run.py`）在 2026-12-12 08:53:14 之后还改过」。
   - 问题单 **#1064**（gate `service_freshness`，09:14:40 开）：「线上网关(8890) … 12-03 17:30 早于代码 12-12 09:00 … staging 网关 跑的是旧」。
   ⇒ `MAX_WS_MSG`/并集是**进程级**生效（模块常量 + handler），不重载 = 线上行为不变。重载是发版/ops 动作（`release_now.sh` 3b/5 的 `reload_resident_services.sh`），**lane 铁律禁止重启服务** ⇒ 本 lane 内不可解。
2. **单靶被收单腿独占（状态，非故障）**：`ops/state/single_entry.trace` 末两行 = `09:08:48 acquire name=device runid=20261212-090847-a106`、`09:26:32 acquire name=device runid=20261212-092622-7945`（均 `actor=accept-pump2, kind=gates, gates=[device_list]`）。此刻设备被占，新设备类 run 会被 `device_run_serialized` 拒（M-821：lane 不许杀占用进程/抢设备）。
3. **该判据长期红（recurs）**：问题单 **#1004**（gate `device_approval_shade`，2026-12-10 开）recur_count=63、root_cause「not found in logcat」。**#1004 仍开**。
4. **唯一 FAIL 的历史口径 = 判据自身设备 id 观测**（fixture，不是产品断言）：
   `ops/state/sweep-nightly-20261212-030204-mini2-avd.json` 的 `gate_evidence["device_approval_shade.py"]` =
   `FAIL 12/13 passed 209s` / `FAIL the emulator's own device id is known (so 'subscribed' means THIS device) — not found in logcat`；
   产品断言（只读卡带 approve、破坏性卡不带、网关归类 readonly、shade 审批被接受、approval 转达节点）全 PASS。
   对应的观测通道修复 `d0cf686`（`gw/tests/device_approval_shade.py:94-136` 改读网关 `/api/v1/diagnostics → clients[].device`，**断言标签/阈值/观察窗一字未改**）**已在 main**，但 `092051` 仍是 12/13 ⇒ 同一单条断言仍红。
5. **「清 ops/ 残留（1656）」**= staging（9890）**活库**行；`gw/tools/purge_fixtures.py` 读的是 **prod** env 文件，`ops/` 不在本单可改路径（可改仅 `gw/hermeslink_gateway/`、`gw/tests/`）⇒ 前几轮已定性的同一结论。

## 7. 交回

**BLOCKED: ① 完成定义 §1/§2 满足（merge-base rc=0；lane_land rc=2≠3；prose_ask 在树，整包可 import）；② 故事产品修复（并集投递 + MAX_WS_MSG）已在 HEAD(=main) 且 in-process 7/7+7/7；③ §3 窄判据 `20261212-092051-2554` 仍红 = `device_approval_shade.py FAIL 12/13`（209s），其完整 FAIL 行落宿主 `hlopstate/runs/*.log`（沙箱不可达）；④ 红在环境：被判网关是 12-03 旧进程（#1062/#1064，需重载=ops/发版动作，lane 禁重启），且唯一 FAIL 是判据自身设备 id 观测（#1004 同口径；观测修复 d0cf686 已在 main 仍 12/13）；⑤ 设备被 accept-pump2（090847→092622）单消费者独占（状态）；⑥ 「清 ops/ 残留」超出本单可改路径。本 lane 未改产品代码/未改判据断言。**

## 8. 根因（story 要求的三问）

- **这一类为什么会发生**：「绿在工位树、不绿在被判进程」——产品修复进了仓库，但**常驻消费方（网关进程）没重载**，判据测的是跑着的旧进程；叠加判据自身有**观测通道脆弱**（设备 id 读不到 → 单条断言红），两件事合成"判据恒红、单收不掉"。
- **同类还有哪些地方**：本单产品面只此一处（并集投递 + 帧上限，已一次改全，`:3918/:4587/:4772` 三站点齐）；网关重载的同类面由 `release_now.sh` 3b/5 `reload_resident_services.sh` 收口（已在治理仓，不在本 lane 写权）。
- **为什么只能局部/不治根因**：根因在**常驻服务重载**（ops/发版）与**判据观测通道**（判据文件，本 lane 按铁律不许改断言/阈值；观测通道 `d0cf686` 已由并发/协调者落 main），二者都在本 lane 的写权与许可之外 ⇒ 只能贴证据交回。

## 9. 未做 / 未测

- 未改产品代码、未改判据壳/断言/阈值（本 run 只新增本报告）；
- **未取得** `device_approval_shade` 的 `PASS/rc=0`：受 §6-1（网关未重载，lane 禁重启）与 §6-2（设备独占）阻塞；
- 未跑完整设备扫、未 push、未重启服务、未发版、未抢/未杀设备、未读/打印任何密钥与网关 env 值；
- 未取到 `092051` 的**逐条 FAIL 行**（宿主 run 日志沙箱不挂），§5/§6-4 给了可对照的历史唯一 FAIL 口径。
