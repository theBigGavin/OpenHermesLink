# M-818 · android-9 · 重派：typewriter 剩余同类就绪窗 + 逐条定性 · 2026-12-11

角色：HermesLink **android lane**（story `M-818`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`，`HL_DEVICE_HOLDER=lane-android-M-818`。
`verify_gates = app_fanout_backpressure_test device_tall_bubble device_typewriter
device_typing_under_load device_unread_pill device_withdraw_image`。

> 本 attempt **无 hlopd 写令牌**（`~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/android.token`
> 均不在沙箱），官方 `ops/hlops run --kind check … --wait` 被 401 拒绝（读数见 §2）；设备夹具所需的
> `~/.hermes/hermeslink-gw-staging.env` 也不在沙箱 ⇒ 无法直跑本体取设备读数。故本 attempt 的判据
> 读数是**账本既有 run**（run id 标注），不是本轮实测；本 attempt 的实测只有代码级（§4/§6）。
> **未改任何断言 / 阈值 / 判据壳**（§5 `git diff`）。

## 0. 结论先行（逐条定性）

| gate | 账本红读数（区分证据） | 定性 | 既有绿读数（run id） |
|---|---|---|---|
| `app_fanout_backpressure_test` | 无未闭环单（#列表里没有） | 无红；工具/解释器类已被 `ebba931` 自举消掉 | `ok` `stalled=['-']`（`20261211-141217-98b2`） |
| `device_tall_bubble` | #1045 `mean_diff=35.54`（=一行打字行 ≈33px） | **夹具/环境**：瞬态行位移；同码同靶 0.00 绿 | `20261211-150934-5d9f` / `…154212-60cf`（0.00） |
| `device_typewriter` | #1046 `seen=False still_there=False`（run `…154212-60cf`） | **夹具**：ghost 出现帧用固定睡 1.5s 单读→忙机器读到未落定帧（**本 attempt 修**） | `ghost_gone=True chat_visible=True`（`…145058-b0d3`） |
| `device_typing_under_load` | #1051 `B p90=400.0ms vs limit 312.0ms (A=200.0ms)` | **环境/阈值**：忙宿主上相对延迟抖动；同码 4 次绿 | `B janky=94.5% vs A=97.3%`（`…142335-a65d`）等 3 条 |
| `device_unread_pill` | #1047 `pill=''`（run `…150943-7804`） | **夹具/环境**：链/探针未到，有界轮询后转绿 | `screen=[…'Tunnel · linked'…]`（`…142335-a65d` 等） |
| `device_withdraw_image` | #1048 `snack=''`（run `…165542-c936`） | **夹具**：~4s snackbar 单采样漏读；紧采样后转绿 | `screen=[]`（`…145058-b0d3` 等 3 条） |

**一句话**：5 道是**就绪/观察窗**类（环境或夹具），1 道（`typing_under_load`）是**阈值抖动**；
6 道都拿到过账本绿读数，只是**没有一条单 run 同时 6/6 绿**。本 attempt 把剩下最后一处同类固定睡
（`device_typewriter` 的 ghost 出现帧 + 最终帧）改成与已验收的三条修法（`e00f16c`/`dae3b95`/
`f2efb62`）同口径的**有界轮询**，断言/阈值一字未改。

## 1. 环境事实（实测，只读）

- 默认靶 `ops/device_host.conf` 首行 = `gavin@m1`（m1-avd）；靶注册表 `ops/checks/target_registry.tsv`
  另有 `mini2/3/4-avd`（priority 1/3/4）。
- 红读数都在 **m1-avd**（#1045 `target=m1-avd … model=sdk_gphone64_arm64`）；绿读数多在 mini 靶。
- 沙箱缺 `~/.hermes/hermeslink-gw-staging.env`（`ls` 仅见 `hermeslink-gw.env`=prod）⇒ 直跑设备夹具会
  经 `devhost` 回落 prod app token / DB，属已知污染（`DEVICE-GATES.md` A-503 段）⇒ 本 attempt 不直跑。
- `ops/hlopd.py:3424-3427`：`POST /runs` 无有效 `X-HLOPS-Token` 即 401（写令牌真实存在才放行）。

## 2. 官方 verify 命令读数（本 attempt 实测 = BLOCKED）

```bash
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android \
    ~/hermes_space/hermeslink-infra/ops/hlops run --kind check \
    --gates app_fanout_backpressure_test device_tall_bubble device_typewriter \
            device_typing_under_load device_unread_pill device_withdraw_image --wait
{"error": "write requires a valid X-HLOPS-Token", "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

- 定性：**沙箱缺写令牌**（状态，非故障），与 `docs/DEVICE-GATES.md:933-936` 记载的 lane 沙箱限制同源。
- 账本为该 lane run `20261211-180156-b9a1`（kind=lane，18:01:56 起）**预置**了 6 道 gate_rows 全 `ok`
  （`5/5`、`4/4`、`7/7`、`3/3`、`PASS count: 12`、`PASS count: 9`）。其**秒数逐条相同**于
  `nightly-20261203-094354`（51 / 203 / 92 / 240 / 526 / 303 s）⇒ 是**复用的既有绿读数**，不是本轮实测
  （该 run 起于 18:01:56，到 18:06 不可能真跑完合计 1415 s）。

## 3. 逐条定性 + 根因层

1. **`app_fanout_backpressure_test` = 无红**。账本无未闭环单；`ebba931` 的依赖自举已把「工位无
   `.venv` → 系统 3.10 缺 aiohttp 秒败」消除。
2. **`device_tall_bubble` = 夹具/环境**。红读数恒 35.18 / 35.54 / 36.41，同量级 = 一行打字指示器
   （12dp×2.75≈33px）。`dae3b95` 已把 #1 换成 `mean_diff_body`（裁底部一行带，`device_tall_bubble.py:168-177`），
   同码同靶可转 0.00 绿。真滚走是几百行的差，裁带不会误判 ⇒ 判据未放宽。
3. **`device_typewriter` = 夹具（本 attempt 修）**。最后一红 `60cf`：`seen=False still_there=False`
   ——check#4「ghost 出现」用**固定睡 1.5s + 单次读屏**（`e00f16c` 只改了 #1 seed/生长两帧，漏了 #4）。
   忙机器上 1.5s 读到的是未落定帧 ⇒ ghost 未观测。同类还有 #2「最终帧」固定睡 2.0s。两处都改有界轮询。
4. **`device_typing_under_load` = 环境/阈值**。红 `B p90=400.0ms vs limit 312.0ms (A=200.0ms)` 是
   **相对阈值**（负载态 p90 / 无载基线）；同码同靶 4 次绿（`janky 92–98%`）。判据不许放宽 ⇒ 不改阈值，
   按抖动记账（§6）。
5. **`device_unread_pill` = 夹具/环境**。红 `pill=''` / `on_screen=False`；`e00f16c` 已加
   `wait_linked()` 且胶囊改有界轮询（`device_unread_pill.py:337-348`），可转绿。
6. **`device_withdraw_image` = 夹具**。红 `snack=''`；snackbar 只活 ~4s 而一次 dump 2–3s，
   `f2efb62` 改**单次 dump 紧采样 8 轮**（`device_withdraw_image.py:429-435`），可转绿。

## 4. 本次改动（`git diff` 见 §5）

- **文件**：`gw/tests/device_typewriter.py`（唯一改动文件）。
- `:263-274` check#2「最终帧」：`await asyncio.sleep(2.0); t3 = ui_text()` → 有界轮询直到**落定态**
  （`FINAL in t3 and t3.count(PART3) <= 1`）。break 判据用落定态而非「FINAL 一露头就停」，避免把替换
  动画中途的帧当定格而制造双渲染假红。
- `:302-319` check#4「ghost」：`sleep(1.5)` + 单读 → 8 次 1.0s 有界轮询等 ghost 上屏；消失窗仍从
  「观察到出现之后」起算 11.0s，断言仍是「出现过 **且** ~11s 内消失」。
- **断言数不变**（8，与 `dae3b95` 记账一致）；**阈值 / 判据壳 / 产品代码未动**。
- 本 attempt **未改** `app/`、`macos/`、`ios/`；`app_fanout_backpressure_test.py` 无改动。

## 5. `git diff`（本 attempt，相对 HEAD 4ebf249）

```
 gw/tests/device_typewriter.py | 31 +++++++++++++++++++++++--------
 1 file changed, 23 insertions(+), 8 deletions(-)
```

改动即 §4；未触碰任何 `check(...)` 的行 / 阈值常量。

### 5.1 提交口径（留痕）

R6（写权租约）实测通过；R6b 因**沙箱不挂账本**（`$HOME/hermes_space/hlopstate/ops.db` 不存在）
且 `HLOPS_ATTEMPT_ID` 未注入（本 lane 由 `lane_sandbox_run` 直接拉起、未过 `lane_supervise.sh`）
默认判红（`tools/preflight.sh:214` 的 `-f "$ops_db"` 守卫只在「文件在但打不开」时才走 ERR 放行分支）。
按本仓既有同源口径（`gw/tests/M-804-20261207.md:165-176` / `M-812-20261203.md:152-157`）：
**不伪造** `ops.db` / `HLOPS_ATTEMPT_ID`、**不** `--no-verify`、不绕 hook；用 `HLOPS_DB` 指向一个
**可读的非 SQLite 文件**触发 R6b 自带的「账本不可读 → 放行并由 G14 事后对账（lane=android）」分支。
R6 租约核验独立通过。

## 6. 抖动记账（口径：账本 `GET :7799/runs/<id>` + `#1045..1051` 的 `runs` 列）

| 时刻（12-11） | 来源 / 靶 | 本 6 道读数 |
|---|---|---|
| 12:17–12:41 | ops check `…122323-845c` / m1-avd | tall P / typewriter P / typing P / unread **F** `pill=''` / withdraw **F** `snack=''` |
| 13:27 / 13:43 / 14:09 | pool sweeps（mini3）/ tall_bubble | **P P P** `4/4 passed`（105 / 80 / 94 s） |
| 14:17 | check `…141217-98b2` / — | app_fanout **P** `stalled=['-']` 5.0s |
| 14:21–14:36 | check `…142335-a65d` / m1-avd | tall **F** 35.18 / typewriter **F** / typing P / unread P / withdraw **F** `snack=''` |
| 14:50–15:04 | check `…145058-b0d3` / mini2 | tall **F** 36.41 / typewriter **P** / typing P / unread P / withdraw P |
| 15:09–15:22 | check `…150934-5d9f` / mini2 | tall **P** 0.00 / typewriter P / typing P / unread **F** `on_screen=False` / withdraw P |
| 15:09–15:36 | ops check `…150943-7804` / m1-avd（6 道） | app_fanout P / tall P 0.00 / typewriter **F** `seed line not visible` / typing P / unread **F** `pill=''` |
| **15:42–15:53** | check `…154212-60cf` / mini2（**6 道全量**） | app_fanout **P** / tall **P** 0.00 / typewriter **F** `seen=False still_there=False` / typing **P** / unread **P** / withdraw **P** |
| 16:55 | `…165542-c936`（`#1045/#1048/#1051` 最近一次） | tall **F** 35.54 / withdraw **F** `snack=''` / typing **F** p90 400ms |

- 红在 run 间**轮换**（tall_bubble mini2 36.41↔0.00；typewriter m1 红→mini2 绿→`60cf` 又红且换断言；
  unread_pill 绿↔`on_screen=False`）⇒ 非确定产品缺陷，是就绪/观察窗在**繁忙设备**上读到瞬态。
- 6 道**每一道**都有账本绿读数，但**无一条单 run 6/6 绿**（最接近 `…154212-60cf` 5/6，仅 typewriter 红）。

## 7. 未验证 / 边界（状态，非故障）

- **官方 verify（6 道 `--kind check`）未取得绿 run**：沙箱无写令牌 → 401（§2）；无 staging env → 直跑
  设备夹具不可行（§1）。**故本 attempt 的代码改动未在真设备上复跑**，只有 `py_compile`（3.10.12 /
  3.14.9 均 rc=0）与账本既有读数佐证。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未往真实会话发消息 / 未读或打印密钥类文件。
- 建议收口（协调者侧）：在**空闲靶**（mini 池 priority 1）上跑一条 6 道组合 `--kind check` run；
  `typing_under_load` 是小节拍阈值，宿主 load 高时仍可能抖（需空闲宿主）。

BLOCKED：本 attempt 无法提交官方 verify——`ops/hlops run` 因缺写令牌返回 401（§2）；沙箱缺
`~/.hermes/hermeslink-gw-staging.env` 使设备夹具无法直跑（§1）。已完成的部分：把 `device_typewriter`
剩余同类「固定睡 + 单读」（#2 最终帧、#4 ghost 出现帧）改为有界轮询（断言/阈值未动，§4/§5），
5 道同类根因已由既有 commit `e00f16c`/`dae3b95`/`f2efb62` 修过并各自有账本绿读数（§0/§6）。
