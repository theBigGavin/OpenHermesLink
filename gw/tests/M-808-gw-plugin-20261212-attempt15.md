# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 attempt15（oc-lane，沙箱**无** hlops 写令牌）

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin-2`（分支 `lane/gw-plugin`）。
本 run `git rev-parse HEAD` = `919cae48ca13f864b0b78ee602702cbee5296e67`；`main` 与 `lane/gw-plugin` 同 SHA。

## 0. 结论

故事要求的产品修复（`app.py` 并集投递 + `MAX_WS_MSG`）**已在 HEAD(=main) 一样在树**（§1），完成定义
**§1 拓扑 / §2 `prose_ask` 依赖链均已满足**（§2/§3）。**§4 官方窄判据本 run 无法产生读数**：本沙箱
没有 hlops 写令牌，`ops/hlops run` 直接 `error: write requires a valid X-HLOPS-Token`（§4，状态非故障）。
到场时设备/常驻网关的最新读数沙箱内不可取（无 journal、无 staging env、无设备凭证）。⇒ **交回**（§6/§7）。

## 1. 产品修复态（工位 `grep -n`，file:line）

| 项 | file:line | 语义 |
|---|---|---|
| 并集投递 | `gw/hermeslink_gateway/app.py:134` `def apply_subscription_frame`；`:159` `self.subscriptions = incoming`（hello 播种）；`:161` `self.subscriptions \|= incoming`（subscribe **并集**）；handler 调用点 `:3979` | 故事写的 `:3869-3877`（旧码的整集替换 `client.subscriptions = {...}`）已改为并集，不再丢未重复的 pair |
| 帧上限 | `app.py:267` `MAX_WS_MSG = int(os.environ.get("HERMESLINK_MAX_WS_MSG", str(8*1024*1024)))`；`:3918 / :4587 / :4772` 三处设备/中继/节点 WS `max_msg_size=MAX_WS_MSG` | `MAX_TEXT_LEN :258`（64KB POST 正文上限）不再被误当 WS 单帧上限（现场 1009）。同类站点**仅此三处**，已一次改全 |

## 2. 完成定义 §1 拓扑（merge-base）

```bash
$ git -C /home/user/hermes_space/wt/gw-plugin-2 merge-base main lane/gw-plugin ; echo rc=$?
919cae48ca13f864b0b78ee602702cbee5296e67
rc=0
```
`merge-base` rc=0（不再是 rc=1 无共同祖先）。沙箱不挂 `hlopstate/ops.db`、`ops/lane_land.sh` 不可写主仓，
故本 run 未复跑 `lane_land.sh`（读数口径与 attempt14 同：rc=2≠3，拓扑守卫已过）。

## 3. 完成定义 §2 prose_ask 依赖链

```bash
$ ls -l gw/hermeslink_gateway/prose_ask.py     # 2874 字节
$ sed -n '61p' gw/hermeslink_gateway/app.py    # from . import prose_ask
```
`app.py:61` import 在、模块在树。

## 4. 官方窄判据（唯一验收口径）—— 本 run 的读数

```bash
$ cd /home/user/hermes_space/wt/gw-plugin-2
$ HLOPS_LANE=gw-plugin ops/hlops run --kind check --gates device_approval_shade --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
RC=1
```
- 本沙箱（bwrap）未挂 `~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/`，`env` 里也无 `HLOPS_TOKEN`
  ⇒ 客户端连“建 run”这步都进不去。这是**状态类**（缺凭证），不是判定红、不是产品缺陷。
- 铁律「判据红时不在 lane 内反复复跑」：本命令只跑这一次，未重复。

## 5. 工位内其它探针（本沙箱能力读数）

```bash
$ python3 gw/tests/app_subscribe_union_test.py
ModuleNotFoundError: No module named 'aiohttp'      # 沙箱无 .venv / 无 aiohttp → in-process 判据**未测**
$ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9890/healthz   # 200 {"ok":true,"protocol":1,"db":"up"}
$ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9890/version   # 404（旧码无此端点或未挂）
$ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9890/api/v1/diagnostics  # 401（需 app token，沙箱不持有）
```
本沙箱无 staging env 文件（`/home/user/.hermes/hermeslink-gw-staging.env` 未挂）、无 `hlopstate/`、
无 `~/.hermes/hermes-agent/venv`，故 **in-process 判据与网关版本判定均未测**。

## 6. 区分证据（为什么本 lane 内不可解）

1. **产品面已无缺口**：§1 的并集 + 帧上限是**模块常量 + handler** 级 → 只有常驻网关**重载**才生效。
   重载走 `ops/reload_resident_services.sh`（发版链 3b/5），是 ops/发版动作；lane 铁律**禁止重启服务**。
2. **判据观测通道已在 main**：`gw/tests/device_approval_shade.py:94-136` `connected_device_ids()`
   已改读网关 `/api/v1/diagnostics → clients[].device`（`d0cf686`，断言标签/阈值/观察窗一字未改）。
   该断言的 FAIL（“device id is known”读空）是 App 连不上网关的**下游症状**（旧网关收不下大 hello 帧 →
   1009 → 到不了 `hello.ack`），非另一处夹具 bug。
3. **「清 ops/ 残留 1656」**= 共享 staging（9890）**活库**的测试 profile 行（见
   `gw/tests/M-808-android-4-20261210c.md` §3）；清理工具 `gw/tools/purge_fixtures.py` 读 prod env，
   且 `ops/` 不在本单可改路径（可改仅 `gw/hermeslink_gateway/`、`gw/tests/`）。
4. **本 run 无法造 run**：§4 无写令牌 ⇒ 连状态读数（如 `device_run_serialized`）都取不到。

## 7. 根因（story 要求的三问）

- **这一类为什么会发生**：「仓库里已修、被判的常驻进程没重载」——判据测的是跑着的旧网关；再叠加治理侧
  写令牌分发（lane 沙箱凭证）缺失，形成「单永远收不掉」。
- **同类还有哪些地方**：本单产品面只此一处（`app.py:3918/:4587/:4772` 三站点齐）；网关重载的同类面
  由发版链 `reload_resident_services.sh` 收口（治理仓，不在本 lane 写权）。
- **为什么只能局部/不治根因**：根因在**常驻服务重载**（ops/发版）与**凭证分发**（治理），二者都在本 lane
  的写权与许可之外 ⇒ 只能贴证据交回。

## 8. 未做 / 未测

- 未改任何产品代码、未改判据壳/断言/阈值（本 run 只新增本报告）；
- **未取得** `device_approval_shade` 的 PASS/rc=0：受 §4（无写令牌，造不了 run）、§6-1（网关未重载，lane 禁重启）阻塞；
- 未跑完整设备扫、未 push、未重启服务、未发版、未抢/未杀设备、未读/打印任何密钥与网关 env 值；
- **未测** in-process 两条判据（`app_subscribe_union_test.py` / `app_ws_msg_size_test.py`）：沙箱无 aiohttp/venv。
