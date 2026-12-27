# M-808 · device_approval_shade · gw-plugin 工位 · 2026-12-12 重植复核

lane `gw-plugin` · 工位 `/home/user/hermes_space/wt/gw-plugin`（分支 `lane/gw-plugin`）。
本 run HEAD（复核时）：`2090934`（`git rev-parse HEAD`）。

## 0. 结论（一句话）

故事要求的**网关投递层修复在工位树**，且已**重植到与 main 同源的支**（#1059 的完成定义）：
`git merge-base main lane/gw-plugin` = `63a4c70` **rc=0**（原 rc=1），
`git diff --numstat main lane/gw-plugin` = **+552 / -13（纯新增，不回归 main 任何内容）**。
但**官方窄判据在本沙箱跑不起来**：`ops/hlops run` 回
`{"error": "write requires a valid X-HLOPS-Token", ...}`（无写令牌 = 凭据缺失，状态），
且判据本体读 `~/.hermes/hermeslink-gw-staging.env`（沙箱不存在）⇒ **交回 BLOCKED（红在环境边界）。**

## 1. 产品修复（工位 file:line，实测）

| 项 | file:line | 语义 |
|---|---|---|
| 并集投递 | `gw/hermeslink_gateway/app.py:134` `apply_subscription_frame`（`hello` 播种 `:159` / `subscribe` 并集 `:161`）；handler 调用点 `:3979` | `subscribe` 只增量合并，不再丢掉没重复的 pair |
| 帧上限 | `gw/hermeslink_gateway/app.py:267` `MAX_WS_MSG`（默认 8MB）；三处设备/中继/节点 WS `:3918 / :4587 / :4772` | 64KB 的 POST 上限不再被误当 WS 单帧上限（1009 现场） |
| G-367 依赖链 | `gw/hermeslink_gateway/app.py:61` `from . import prose_ask` + `gw/hermeslink_gateway/prose_ask.py` | 保住 import（main 之前无 prose_ask，缺则 import error） |

## 2. 重植读数（#1059 完成定义的两条）

```bash
$ git merge-base main lane/gw-plugin                 # 63a4c70fd137252c832bc7d3b33f094fd2e04ae5 ; rc=0
$ git diff --numstat main lane/gw-plugin \
    | awk '{d+=$2; a+=$1} END{print "added="a, "deleted="d}'
added=552 deleted=13
$ git -C /home/user/hermes_space/hermeslink merge-base lane/gw-plugin HEAD ; rc=0
   # = lane_land.sh:140-146 拓扑守卫的触发条件（merge-base rc≠0 → exit 3）；已不成立
```

重植提交：`2090934`（parent = `63a4c70` main）。`git show --stat 2090934` 触碰 6 个文件：
`gw/hermeslink_gateway/app.py(+141)`、`prose_ask.py(+67)`、`tests/decision_producer_selftest.py(+68)`、
`gw/tests/app_subscribe_union_test.py(+120)`、`gw/tests/app_ws_msg_size_test.py(+119)`、
`gw/tests/device_decision_panel.py(+50)`。**不带**重建快照的漂移（`grep main lane/gw-plugin` 的
`__init__.py`/`markdown_blocks.py` 等 old-tree 回归未进本支）。

## 3. in-process 读数（工位 venv，无设备/无 Postgres/无 aiohttp 服务）

```bash
$ .venv/bin/python gw/tests/app_subscribe_union_test.py   # 7 PASS / 0 FAIL，fails=0
$ .venv/bin/python gw/tests/app_ws_msg_size_test.py       # 7 PASS / 0 FAIL，fails=0
```
- union：hello 播种、subscribe 并集、前块 pair 仍过 `wants()`、广播/批准帧真达 socket、
  裸名单被拒、hello 重连仍替换。
- msg size：`MAX_WS_MSG=8388608` > `MAX_TEXT_LEN=65536`；旧 64KB 收 `close_code=1009` 且 `received=[]`；
  `MAX_WS_MSG` 收下 65537 字节整帧；三处站点全 `MAX_WS_MSG`（`MAX_TEXT_LEN` 站点 0）。

## 4. 官方窄判据读数（唯一验收口径）—— 本 run 一次，未复跑

```bash
$ cd /home/user/hermes_space/wt/gw-plugin
$ HLOPS_LANE=gw-plugin python3 <infra>/ops/hlops run --kind check --gates device_approval_shade --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```
= 本沙箱未注入 hlops 写令牌（`ls ~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/` 均 No such file）
= **凭据缺失（状态，非故障）**；这不是 `device_approval_shade` 的判定。按铁律只取一次、不复跑。

## 5. 边界（本 lane 权限外的红）

1. **判据不可执行**：`gw/tests/device_approval_shade.py:31` 读 `~/.hermes/hermeslink-gw-staging.env`
   （本沙箱不存在，`env()` 即 `FileNotFoundError`）。
2. **无设备靶**：判据 `BASE=http://127.0.0.1:9890`，动作半走 `devhost`/adb；本沙箱无靶、无配对。
3. **判据壳（gate body）仍是 main 版**：lane 的 `29908af/1b3f1de` 把设备 id 观测从 logcat 改读
   网关 `/api/v1/diagnostics`（release 包不产 `device authenticated` 的 logcat 行）——这是**动判据**，
   按禁令与重植提交的显式排除，本 lane **不落位**。夜间扫 `nightly-20261212-030204` 该判据 12/13，
   唯一 FAIL 即该观测通道（非 1009 建链）；需决策者放行判据改动。
4. **清 ops/ 残留（1656）**：1656 = staging **活库**订阅 pair 数（`<amp>residual 1656`），
   `gw/tools/purge_fixtures.py` 读 staging env，本沙箱不可达；工位 `ops/` 无残留
   （`git status --ignored --porcelain -- ops/` = 空）。

## 6. 未做 / 未测

- 未 push、未重启服务、未发版、未发消息、未抢/未杀设备。
- **未取得官方 `verdict=green`**：受 §4/§5 阻塞，非本 lane 内可解。
- 未改判据壳 / 断言 / 阈值。
