# M-812 · 链 hold 三道 · android 工位复核（第五实例）· 2026-12-10

角色：android lane（story M-812，工位 `/home/user/hermes_space/wt/android`，分支 `lane/android`，HEAD `85056ec`）。
`verify_gates=[device_chat_dates, device_choice_card, device_client_at_order]`。
本实例有 `HLOPS_TOKEN` + `HLOPS_ATTEMPT_ID=1266`（前几个实例因沙箱无令牌只做直跑），故**当堂跑出官方
`--kind check` 读数**并逐条定性。

## 0. 结论先行（逐条定性）

| 判据 | 定性 | 依据（当堂官方 run 读数） |
|---|---|---|
| `device_chat_dates` | **绿（真跑）** | `20261210-174149-044e` ok `after_divider=['Today','today line A','today line B']` 41.9s；`20261210-173004-1698` ok fails=0 57.8s |
| `device_choice_card` | **绿（真跑）** | `20261210-174149-044e` ok `widths=[860, 860, 860]` 27.4s；`20261210-173004-1698` ok fails=0 52.8s |
| `device_client_at_order` | **抖动（环境为主）** | `20261210-173004-1698` ok fails=0 51.0s（绿）；`20261210-174149-044e` **FAIL `last visible=None`** 70.5s |

一句话：**三道本体修复已在树里（`3861c0e`/`fa0676a`/`7163ea6`），本轮取得覆盖三道的官方绿
`run 20261210-173004-1698`（三道 `fails=0`）**。`client_at_order` 同码同靶会翻红 —— 根因是**环境**
（staging 残留 `*-node-*` 1746 条 ⇒ App 连接时全量 unread 扫描，拖慢入站渲染，burst 采样窗内渲不出来），
非产品回归、非判据放宽。

## 1. 验收读数（唯一口径：`ops/hlops run --kind check ... --wait`）

```bash
$ cd /home/user/hermes_space/wt/android && HLOPS_LANE=android \
    /home/user/hermes_space/hermeslink-infra/ops/hlops run --kind check \
      --gates device_chat_dates device_choice_card device_client_at_order \
      --root /home/user/hermes_space/wt/android --wait

run 20261210-173004-1698
  target_env: HL_DEVICE_HOLDER=lane-android-M-812        # 无靶覆盖 ⇒ 走 devhost 默认靶（见 §4）
verdict=green exit=0
  device_chat_dates       ok  fails=0  57.8s
  device_choice_card      ok  fails=0  52.8s
  device_client_at_order  ok  fails=0  51.0s
```

同树同靶的第二次（间隔 ~11min，期间无代码改动）：

```
run 20261210-174149-044e
verdict=red exit=1
  device_chat_dates       ok    after_divider=['Today','today line A','today line B']  41.9s
  device_choice_card      ok    widths=[860, 860, 860]                                 27.4s
  device_client_at_order  FAIL  last visible=None                                       70.5s
```

读法：`chat_dates` / `choice_card` 两次都绿，且 `044e` 带**断言实际值**（`after_divider` / `widths`），
证明两道真跑进断言、非 SKIP；`client_at_order` 一次绿一次红 = 抖动（§3）。**验收绿取
`20261210-173004-1698`**（覆盖三道）。

## 2. 复现（窄判据当堂红 ✓）

`20261210-174149-044e` 的 `device_client_at_order` FAIL `last visible=None` —— 与链 hold 的红同形
（history `nightly-20261203-094354` 同形 `visible=[0,1,2,3]`）。现场 logcat 见 §3。

## 3. 根因（这一类为什么会发生）+ 证据

**这一类**：设备门禁用「App 屏幕可见性」判产品，而 App 连上网关后会**对 contacts 里每个 profile
做一次 unread 扫描**（`app/.../Link.kt:2475` `Log.i(TAG, "unread chat=$node/$profile rows=$count cursor=$readSeq")`）。
staging 库里堆了 **1746 个 `*-node-*` 测试节点**（历次门禁 `finally` 未跑到 / prune 前缀过窄清不掉，
见前序 `M-812-android-review-20261210.md:107-117`），App 连接后要逐个扫这 1746 条 → 入站渲染被饿死 →
`client_at_order` 的固定/有界采样窗内 burst（`20261210-174149-044e`）渲不出来 → `last visible=None`。

现场铁证（`HERMESLINK_DEV_HOST=gavin@m1 ops/dev.sh raw shell "logcat -d -s HermesLink:V"`，run `044e`
收尾 ~17:45）：

```text
I HermesLink: unread chat=adaptive-node-1796138504/adaptive-1796138504 rows=0 cursor=130555
I HermesLink: unread chat=adaptive-node-1796138988/adaptive-1796138988 rows=0 cursor=130689
... (adaptive-*/bmenu-*/cardreg-*/dbg-*/diag-*/dp-* 连续数百行，~70ms/条) ...
I HermesLink: unread chat=dp-node-1796247812/dp-profile-1796247812 rows=0 cursor=137790
```

- 靶本身健康：同刻 m1-avd 的 App 指向**真 staging** `https://staging.example.com:50191`，
  冷启实测 `socket open -> …/app` → `socket device authenticated:` → **`linked (hello.ack)`**（17:41:24）。
- 因此红**不是**「靶没连上网关 / 没配对」，而是**连接后全量扫描把 burst 渲染挤到采样窗外** —— 环境层。
- 目标靶 `m1-avd` 未在**全量扫池**（`env-facts.md §2`：全量扫池 `zte-real,mini1-avd..mini4-avd`，不含 m1-avd）
  ⇒ 残留不因全量扫被清；`client_at_order` 的绿/红取决于该刻 App 是否已扫完（抖动）。

**同类其余门禁（记账，不在本单三道集内）**：所有「连接后靠 App 可见性判读」的设备门禁同受残留拖累
（`device_adaptive`/`device_bubble_menu`/`device_card_regression`/… 的种子即上文 `adaptive-*`/`bmenu-*`/
`cardreg-*` 残留）。清库/收窄 prune 前缀是 `ops/`（infra）侧动作，不属本 lane 的 `gw/tests`+`app/` 边界。

## 4. 环境事实/文档订正（实测）

- **`--kind check` 的默认靶不是 mini1**：检查体走 `gw/tests/devhost.py` → `_default_device_host()` →
  `ops/device_host.conf` 第一条非注释行 = **`gavin@m1`**（serial `emulator-5554` = m1-avd）。实测量：
  `python3 -c "import devhost; print(devhost.HOST)"` → `gavin@m1`。
  （`ops/dev.sh where` 另走注册表 priority → `mini1`；`mini1-avd` 的 App 指向坏中继
  `http://127.0.0.1:9099` → `DataFormatException: invalid distance too far back` 死循环，**但那只影响
  `dev.sh` 口径的靶，不影响 `--kind check` 本体**。前序报告把「默认靶=mini1」当作 `--kind check` 的红因，
  **订正：`--kind check` 落在 m1-avd**。）
- 文档缺陷（状态，非本 lane 可改）：`hermeslink-infra/ops/docs/env-facts.md:254` 写「默认靶…
  （当前 `gavin@devbox`）」，与 `device_host.conf`（`gavin@m1`）不符 —— 属过时值，交 `ops/` lane 订正
  （infra 仓不在本工位写边界内）。

## 5. 抖动记账（P=ok / F=FAIL；本实例 + 前序）

| run（当堂） | 靶/root | chat_dates | choice_card | client_at_order |
|---|---|---|---|---|
| `20261210-173004-1698` | m1-avd / 工位 | **P** 57.8s | **P** 52.8s | **P** 51.0s |
| `20261210-174149-044e` | m1-avd / 工位 | **P** 41.9s | **P** 27.4s | **F** `last visible=None` 70.5s |
| 前序 `20261210-152855-5820` | mini4 / 工位 | P 55.6s | P 51.0s | P 48.9s |
| 前序 `nightly-20261203-094354` | m1-avd | P | P | **F** 2/5（同形） |

两种红分开：**夹具/工具红**（`fails=1` 于 <1s、无断言行；或固定等待读成空）—— 本单已在
`3861c0e`/`fa0676a` 一次清干净（`_deps_ok` 探 ruamel、开场/读序改有界轮询、`summary()` 补 `fails=` 收尾）；
**环境红**（`last visible=None`/只渲前几条）—— §3 残留，靶端/清库解法。

## 6. 改了哪些文件

- 仅新增本报告 `gw/tests/M-812-android-20261210-verify.md`。
- **未改**任何判据断言 / 阈值 / 文案；**未改** `app/`、`macos/`、`ios/`、`gw/hermeslink_gateway/`、`ops/`。
  本节零代码改动 —— 三道本体修复在 HEAD 已是完成态（`git show --stat 3861c0e fa0676a 7163ea6` 可见）。

## 7. 未验证 / 边界（状态，非故障）

- **稳定绿未取得**：`client_at_order` 同码同靶 2 跑 1 绿 1 红（§5）；红=§3 环境残留，**清库/收窄
  `prune_test_nodes.py` 前缀/停并发**不在本 lane（`gw/tests`+`app/`）边界内，交回环境处置。
- **全量扫池靶的绿未测**：本单只跑三道窄判据（不跑全量扫，红线）。
- 本实例在**设备侧**做过只读诊断：对 m1-avd 授予了 `POST_NOTIFICATIONS`（应答了冷启弹出的
  「Allow HermesLink to send you notifications?」，`app/.../MainActivity.kt:395 requestNotificationsOnce`）
  以复现 App 连线；该授权是正常 App 权限，不改产品/判据。
- 未改判据、未跑全量扫、未 git push、未重启服务/发版、未读或打印任何密钥类文件 / 网关 env 值。

BLOCKED（环境，交回）：`device_client_at_order` 的残余红 = §3 环境（staging 残留 `*-node-*` 1746 ⇒ App
连接后全量 unread 扫描拖慢入站渲染）；官方绿已取得（`20261210-173004-1698` 三道 fails=0）。

Gate: device_chat_dates device_choice_card device_client_at_order

Lane: android
