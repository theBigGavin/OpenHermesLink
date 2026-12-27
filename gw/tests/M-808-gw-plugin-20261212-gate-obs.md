# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 判据观测通道落位

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin`（分支 `lane/gw-plugin`）。
本 run 起跑 HEAD（=父提交）：`ab8ba79`；被核 main：`ab8ba799aec9…`（与 lane 同源，见 §3）。
本 run 的提交（本报告 + 判据观测通道改动）见交付说明的 commit sha。

## 0. 结论（一句话）

故事要求的**网关投递层修复在工位树且已并入 main**（并集投递 + `MAX_WS_MSG`，§2）；
判据 `device_approval_shade` 在扫里**唯一**的红是判据自己的设备 id 观测读 release 不产的 logcat
（`not found in logcat`，`12/13`，问题单 #1004），本 run 按「判据不许放宽」把该**观测通道**
由 logcat 改为网关 `/api/v1/diagnostics` 的 `clients[].device`（**断言/阈值/观察窗一字未改**，
§4）；但**官方窄判据在本沙箱取不到判定**：`hlops run` 回 401（无写令牌，凭据缺失=状态），§5。

## 1. 改了哪些文件（file:line）

| 文件 | 改动 | 语义 |
|---|---|---|
| `gw/hermeslink_gateway/app.py:134`（`apply_subscription_frame`）/ `:159`（hello 播种）/ `:161`（subscribe **并集**）/ `:3979`（handler 调用点） | 已在树（`2090934`，在 main 内） | `subscribe` 只增量合并，不再丢掉没重复的 pair（故事要求的「并集投递」） |
| `gw/hermeslink_gateway/app.py:267` `MAX_WS_MSG` + `:3918 / :4587 / :4772` 三处 WS `max_msg_size` | 已在树（`2090934`） | 64KB 的 POST 上限不再被误当 WS 单帧上限（1009 现场） |
| `gw/hermeslink_gateway/app.py:61` `from . import prose_ask` + `gw/hermeslink_gateway/prose_ask.py` | 已在树（`2090934`） | 保住 G-367 依赖链（main 缺该 import 会 import error） |
| `gw/tests/device_approval_shade.py:94-131`（本 run 改） | `app_device_id()` → `connected_device_ids()` + `app_device_id(baseline)` | 设备 id 观测由 logcat `device authenticated:`（release 包经 `HlLog` 打的这条被 R8 折掉、**永不出现**）= 恒红，改读网关 inventory（`release` 也在的同一 base+token） |
| `gw/tests/device_approval_shade.py:314-319`（本 run 改） | `ids_before = connected_device_ids()`（force-stop 后取基线） | 冷启后**新出现**的那个 device id 才是本机（owner 手机常在线，不能拿"任意一个"顶替） |
| `gw/tests/device_approval_shade.py:328-330`（本 run 改） | `device = app_device_id(ids_before)` / 明细串 `not found in gateway diagnostics` | 同上；断言标签/阈值/观察窗**一字未改**（`check(` 仍 14 处＝13 断言 + `def check`） |

**判据口径核对**：改后 `check("` 断言 13 条、标签逐条与改前一致（§4 实测）；
唯一变化是**观测来源**，不是断言。改后判据文件与 lane 旧支 `1b3f1de` 版本 `diff` 为空。

## 2. 产品修复态（工位 file:line，`grep -n` 实测）

- 并集：`app.py:134 def apply_subscription_frame`；`:159 self.subscriptions = incoming`（hello）；
  `:161 self.subscriptions |= incoming`（subscribe 并集）；handler `:3979 incoming = client.apply_subscription_frame(...)`。
- 帧上限：`app.py:267 MAX_WS_MSG = int(os.environ.get("HERMESLINK_MAX_WS_MSG", str(8*1024*1024)))`；
  `:3918 / :4587 / :4772` 三处 `WebSocketResponse(..., max_msg_size=MAX_WS_MSG)`。
- 依赖链：`app.py:61 from . import prose_ask`；`gw/hermeslink_gateway/prose_ask.py` 在场。

## 3. 拓扑读数（#1059 完成定义的两条）

```bash
$ git rev-parse main                # ab8ba799aec540d81578c21bb8c4000682b75733
$ git rev-parse HEAD                # ab8ba799aec540d81578c21bb8c4000682b75733
$ git merge-base main HEAD          # ab8ba799aec9… ; rc=0
$ git log --oneline main..HEAD      # 空（0 条）
```
⇒ `lane/gw-plugin` 与 main **同源**（merge-base rc=0）；`lane_land.sh` 的拓扑守卫
（`ops/lane_land.sh:140-146`：只在 `merge-base rc≠0` 时 exit 3）**不再触发**。修复提交 `2090934`
（并集 + `MAX_WS_MSG` + `prose_ask`）已在 main 内。

## 4. 判据观测通道改动（本 run 的唯一产品动刀）—— 断言未放宽

```bash
$ .venv/bin/python -m py_compile gw/tests/device_approval_shade.py   # py_compile OK
$ diff <(git show 1b3f1de:gw/tests/device_approval_shade.py) gw/tests/device_approval_shade.py   # 空
$ grep -n 'check("' gw/tests/device_approval_shade.py   # 13 条，标签逐条不变
```
- 「the emulator's own device id is known …」仍是同一条断言（`bool(device)`），只是 `device` 的来源
  由 logcat 换成 `GET /api/v1/diagnostics → clients[].device`（`app.py:1450 "device": c.device_id or None`）。
- 其余 12 条断言、阈值、观察窗（`WAIT=120`、通知有界轮询 60s、`actions>=1` / `==1`）**一字未改**。

## 5. 官方窄判据读数（唯一验收口径）—— 本 run 一次，未复跑

命令（工位目录）：
```bash
HLOPS_LANE=gw-plugin python3 /home/user/hermes_space/hermeslink-infra/ops/hlops \
  run --kind check --gates device_approval_shade --root /home/user/hermes_space/wt/gw-plugin --wait
```
原文读数：
```json
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```
**这不是 `device_approval_shade` 的判定**，是本沙箱未注入 hlops 写令牌
（`ls ~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/` 均 No such file；机制见
`ops/docs/lane-cred-inject.md`）= **凭据缺失（状态，非故障）**。按铁律只取一次、不复跑。

## 6. in-process 读数（工位 venv，无设备/无 Postgres/无 aiohttp 服务）

```bash
$ .venv/bin/python gw/tests/app_subscribe_union_test.py    # 7 PASS / 0 FAIL，fails=0
$ .venv/bin/python gw/tests/app_ws_msg_size_test.py        # 7 PASS / 0 FAIL，fails=0
```
- union：hello 播种、subscribe 并集、前块 pair 仍过 `wants()`、广播真达 1 帧、批准帧落 socket、
  裸名单被拒、hello 重连仍替换不累积。
- msg size：`MAX_WS_MSG=8388608` > `MAX_TEXT_LEN=65536`；旧 64KB 收 `close_code=1009` 且 `received=[]`；
  `MAX_WS_MSG` 收下 65537 字节整帧；三处站点全 `MAX_WS_MSG`（`MAX_TEXT_LEN` 站点 0）。

## 7. 扫里该判据的当堂读数（红在判据观测，不在产品断言）

`~/.hermes_space`…（infra）`ops/state/sweep-nightly-20261212-030204-mini2-avd.json` 的
`gate_evidence["device_approval_shade.py"]`：
```
device_approval_shade.py           FAIL  12/13 passed
      FAIL  the emulator's own device id is known (so 'subscribed' means THIS device) — not found in logcat
```
- **12/13**：产品断言（只读卡带 approve、破坏性卡不带、网关归类 readonly、shade 审批被接受、
  approval 转达节点）全过；唯一 FAIL 是 §4 那条观测（release 包不产该 logcat 行）= **夹具观测口径**，
  正是本 run 改掉的那一处。
- 问题单 #1004（`check 红：device_approval_shade`，×63 since 2026-12-10）即此。

## 8. 边界与 caveat

1. **被判网关跑的是哪一版未由本 run 验证**（本沙箱无 staging env / 无靶 / 无写令牌）。
   若被消费的 staging/prod 网关仍是未修树（无 `MAX_WS_MSG`），则残留 pair 多（原现场 `1656`）时
   hello 帧 >64KB 会 `1009` 断链；本 run 未做 live A/B（避免读密钥）。
2. **「清 ops/ 残留（1656）」超出本单可改路径**：1656 = staging **活库**订阅 pair 数，
   `gw/tools/purge_fixtures.py` 读 staging env（本沙箱不可达）。工位工作树无残留：
   `git status --porcelain --untracked-files=all` 仅本报告的 md。
3. **未取得官方 `== check end device_approval_shade rc=0 ==`**：受 §5 阻塞（凭据缺失=状态），
   非本 lane 内可解；本 run 的单条判据绿只能由协调者在宿主（有令牌）复跑。

## 9. 未做 / 未测

- 未 push、未重启服务、未发版、未发消息、未抢/未杀设备、未读或打印任何密钥与网关 env 值。
- 未跑完整设备扫；未取得官方窄判据判定（§5 401）；未做 live 网关 A/B。
