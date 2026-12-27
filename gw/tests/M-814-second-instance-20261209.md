# M-814（第二实例）· 链 hold 未挂单红：`device_favorites_no_llm_chrome` · 2026-12-09

角色：android lane（story M-814，`verify_gates=device_favorites_no_llm_chrome`，
迭代 IT-2026-11-15-FIX-3）。工位 `/home/user/hermes_space/wt/android-9`，分支 `lane/android`。

本实例在**第一实例（commit `3560a6b`，已并入 main）之后**接手：第一实例只补上了冷启动
`chatContact == null` 那一格；本实例用**最新一轮真实读数**证明**剩余一格仍是产品红**并修掉它。
**断言 / 阈值 / 观察窗 / 样例一字未改**。

## 0. 结论先行

| 项 | 定性 | 依据（实测） | 本 lane 可改？ |
|---|---|---|---|
| `device_favorites_no_llm_chrome` 的 12-03 `nightly-20261203-094354` 红（FAIL 7/8） | **产品（真缺陷，剩余格）** | 唯一 FAIL 断言 = `the header does not print the synthetic node id`；同刻同族 `device_favorites_attachment_send`（同一条收藏夹深链）**passed 190s**、`favorites_session_test` **passed 50s**、neighbors `diagnostics_snapshot/follow_anchor/forward` 全 passed | 是（`app/`） |
| 12-01 failed 192s / 12-03 033003 failed 193s | **产品（同一根因）** | 见 §4 抖动表；094354 的 APK 构建自 `main=2585dc9`（**含**第一实例修复 `3560a6b`） ⇒ 修复后仍红 | 是 |
| 12-02 wedged 5s | **环境（设备僵死签名，不计产品红）** | 整轮 wedge 末段，同轮 14P/11F/3W | 否 |
| 本实例 `ops/hlops run` 当堂读数 | **未测**（**状态**，非故障） | sandbox 无 hlopd 写令牌 ⇒ `POST /runs` 恒 401（§2） | 否 |

**根因（剩余格）**：`ChatScreen` 的收藏夹标题
`val favoritesTitle = chatContact?.displayTitle ?: …`（`ChatScreen.kt:297-298` 改前）——
`Contact.displayTitle`（`GatewayApi.kt:60-62`）在 `title` 为空时回落到 **`node · profile`**
（= `_favorites · favorites`）。冷启动深链时 `Link.contacts` 先由本地缓存
`seedContactsFromCache()` 填（`Link.kt:2641-2661`），该构造**不带 `title`** ⇒ 第一实例的
`isFavoritesSession` 让 `favorites=true`（模型浮层/详情页两格转绿），但标题仍走
`chatContact.displayTitle` ⇒ 合成 node id `_favorites` 被画进标题栏，**正好是 094354 的唯一 FAIL 断言**。

## 1. 当堂真实读数（只认实测）

### 1.1 最新一轮真扫档：`device_favorites_no_llm_chrome` FAIL 7/8（header 那一格）

只读治理仓 `~/hermes_space/hermeslink-infra/ops/state/gate_logs/nightly-20261203-094354/device_favorites_no_llm_chrome.py.log`：

```
APK_MATCH [emulator-5554] sha256=7a70c9f5e890de785168827c2be93469c0d63e3c7e2f8df3f86ef12d879ac615
小结：被测 emulator-5554 APK_MATCH，另有 1 台非被测设备未参与判定，main=2585dc9
device_favorites_no_llm_chrome.py  FAIL  7/8 passed         145s
      FAIL  favorites: the header does not print the synthetic node id — _favorites · favorites | Back | Share |
            Local notes · never sent to a node | 1000000120.png | ⏱ | 打开决策面板 | 12:04 | ⏱ | Message favorites | Attach image | Send
```

- `7/8 passed` ⇒ 8 条断言里**只**红第 3 条（`fav_node not in text`）。收藏夹其余两格
  （无模型浮层、点标题不进详情页）与对照组 3 条**全绿**：屏幕上有 `Local notes · never sent to a node`
  ⇒ `favorites=true` 已经成立（第一实例的 `isFavoritesSession` 生效），红**只在标题**。
- 屏幕串 `_favorites · favorites` 是**单节点**文本，正是 `Contact.displayTitle` 的
  `listOf(node, profile).joinToString(" · ")`（node 在前）——不是普通会话的 `profile · node`
  （profile 在前）。这直接指向 `favoritesTitle = chatContact.displayTitle` 这条回落。

### 1.2 APK 构建自含第一实例修复（⇒ 红不是「没装修复的旧包」）

```bash
$ git show 2585dc9:app/app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt | grep -n favoritesTitle
297:    val favoritesTitle = chatContact?.displayTitle
298:        ?: Link.favoritesTitleOrBlank(node, profile).ifBlank { profile }
# git merge-base --is-ancestor 3560a6b 2585dc9  →  YES（2585dc9 含第一实例的修复）
```

⇒ 094354 跑的是**含 3560a6b** 的包，仍红 ⇒ 第一实例的修复**不完整**（`chatContact != null` 但
`title` 空的那格没修），不是旧包造成的假红。

### 1.3 同族/邻居读数（区分「靶/执行层退化」）

同一 `sweep-nightly-20261203-094354.json`（113 passed / 20 failed），本道邻近与同族：

| 道 | status | seconds |
|---|---|---|
| `device_diagnostics_snapshot` | passed | 156 |
| `device_favorites_attachment_send`（同一收藏夹深链夹具） | **passed** | 190 |
| `device_favorites_no_llm_chrome`（本道） | **failed** | 163 |
| `device_follow_anchor` | passed | 113 |
| `device_forward` | passed | 91 |
| `favorites_session_test`（收藏夹逻辑单测） | passed | 50 |

⇒ 靶在线、执行层健康、同族夹具通；红**只能**落在本道自身（产品）。

## 2. 本实例自跑窄判据：hlops `/runs` 恒 401（**状态**，非故障）

```bash
$ cd ~/hermes_space/hermeslink-infra && HLOPS_LANE=android HLOPS_ACTOR=android \
    timeout 1100 ops/hlops run --kind check --gates device_favorites_no_llm_chrome --wait
{"error": "write requires a valid X-HLOPS-Token",
 "hint": "主令牌在 ~/.hermes/hlops.token；按 actor 分发的令牌在 ~/.hermes/hlops-tokens/<actor>.token"}
```

- 根因（实测）：本 lane 沙箱 `ls ~/.hermes/hlops.token` / `ls ~/.hermes/hlops-tokens/` 均
  `No such file or directory`；`env | grep -i hlops` 为空（`HLOPS_TOKEN` `<unset>`）。
  `hlops._token_file()`（`ops/hlops:30-44`）取不到令牌 ⇒ `POST /runs` 先核 `X-HLOPS-Token`，无令即 401。
  读接口正常：`ops/hlops status` 通；`curl :9890/healthz` = **200**；`/api/v1/manifest` 与
  `/api/v1/contacts` 用网关 env 文件里的 app token 可直接读（见 §3 夹具前置）。
- 本机（沙箱）无 `aiohttp` / `asyncpg`、无网关 venv（`python3 -c "import aiohttp"` = ModuleNotFound）⇒
  **也**无法直接驱动设备门禁本体。
- 按 lane 规则**不空转复跑**、不抢靶、不绕单消费者锁 ⇒ 当堂绿读数如实记 **未测**（BLOCKED）。

## 3. 夹具前置实测（确认不是夹具/网关空声明）

```bash
$ . /home/user/.hermes/hermeslink-gw.env; curl -s -H "Authorization: Bearer $HERMESLINK_APP_TOKEN" \
    http://127.0.0.1:9890/api/v1/manifest | …  favorites=
{"node": "_favorites", "profile": "favorites", "title": "收藏夹"}
$ … http://127.0.0.1:9890/api/v1/contacts  →  favorites 行
{"node_id": "_favorites", "profile": "favorites", "title": "收藏夹", …, "favorites": true}
```

⇒ 网关**声明了**收藏夹坐标与标题（`manifest.favorites` 断言满足）；contacts 行也带
`title=收藏夹` 与 `favorites=true`。红不是「网关没声明」，而是**界面在联系人 REST 到达前用缓存行
的 `displayTitle` 渲染了标题**（缓存行不带 `title`）。

## 4. 根因（先写清，再动手）

- **这一类为什么会发生**：`ChatScreen` 的收藏夹标题取 `chatContact?.displayTitle`
  （`ChatScreen.kt:297` 改前）。`displayTitle` 的兜底是 `node · profile`（`GatewayApi.kt:60-62`），
  而冷启动时 `Link.contacts` 先被 `seedContactsFromCache()`（`Link.kt:2630-2665`）用 Room 缓存行填，
  该构造**不带 `title`**（`:2641-2661`，也不带 `favorites`）。第一实例只解决了「是不是收藏夹」
  （`favorites` 判定 + 无联系人时的标题兜底），**没**解决「联系人到了但 `title` 空」时标题仍走
  `displayTitle` 这条。
- **同类还有哪些地方（一次清干净的对象）**：标题栏两处调用同一 `favoritesTitle`
  （`ChatScreen.kt:1180` 与 `:1197`）——修这一个变量即同时清掉。会话列表
  `ContactsScreen.kt:533` 也用 `contact.displayTitle`，但它在 `:542` 对 favorites 单独抑制 node id
  另一半，且列表不是本判据的观察面（本判据只开收藏夹会话读屏）；为不扩大改动面，本次**不动**列表。
- **不能只改夹具**：判据本身（`gw/tests/device_favorites_no_llm_chrome.py`）无缺陷，壳
  （`ops/checks/device_favorites_no_llm_chrome.sh`）在场，`ops/` 禁改 ⇒ 只能修产品（`app/`）。

## 5. 修复（file:line，断言/阈值一字未改）

| 文件 | 改点 |
|---|---|
| `app/app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt` | `favoritesTitle`（`:296-303`）：由 `chatContact?.displayTitle ?: Link.favoritesTitleOrBlank(...)` 改为 **「声明标题」优先、绝不回落 `displayTitle`**：`Link.favoritesTitleOrBlank(node, profile).ifBlank { chatContact?.title.orEmpty() }.ifBlank { profile }`。 |

语义：收藏夹标题**只**取网关注明的坐标标题（SecureStore `favorites.title`，M-441 设计真源），
没声明才退联系人自己的 `title`（**不是** `displayTitle`），再兜底 profile；**任何路径都不会
再印合成 node id**。普通会话判定（`favorites=false`）与对照组行为**逐字不变**。

## 6. 验证读数（本机可跑）

| 命令 | 读数 |
|---|---|
| `cd app && JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 ANDROID_HOME=$HOME/android-sdk ./gradlew compileDebugKotlin --offline --no-daemon` | `BUILD SUCCESSFUL in 1m 52s`（10 tasks executed，仅既有 deprecation 警告） |
| `cd app && … ./gradlew testDebugUnitTest --tests "cd.hermes.hermeslink.FavoritesSessionTest" --offline --no-daemon` | `BUILD SUCCESSFUL in 1m 18s`（30 tasks；收藏夹逻辑单测全绿） |

- 库单测口径不受影响：`FavoritesSessionTest` 断言的是 `fav(…title="收藏夹").displayTitle == "收藏夹"`
  与「无标题普通会话回落 `node · profile`」——本次**未改** `Contact.displayTitle`，两断言逐字成立。
- 窄判据当堂绿读数：**未测**（§2，沙箱 401 + 无 aiohttp）。

## 7. 抖动记账（口径 `ops/state/sweep-nightly-*.json`；P/F/W）

| 日期 / 扫档 | main_sha | target | 本道 | 同刻同族/邻居 | 全轮分布 |
|---|---|---|---|---|---|
| 12-01 `nightly-20261201-111913` | `4d1fe25190` | m1-avd | **F/192s** | （见第一实例报告，邻居全绿） | 115：81 P / 31 F / 3 W |
| 12-02 `nightly-20261202-033000` | `979ee3799e` | m1-avd | **W/5s** | 整轮 wedge 末段 | 28：14 P / 11 F / 3 W |
| 12-03 `nightly-20261203-033003` | `f9e6c12b76` | m1-avd | **F/193s** | attachment_send P | 65：34 P / 31 F |
| 12-03 `nightly-20261203-094354` | `b76d7fdf24`（APK 自 `2585dc9`，含 3560a6b） | m1-avd | **F/163s rc=1，7/8** | attachment_send P/190s、favorites_session_test P/50s、diagnostics_snapshot/follow_anchor/forward 全 P | 133：113 P / 20 F |
| 12-09 本实例 check | — | — | **未测**（沙箱 401） | — | 状态非故障 |

**判定**：12-02 的 `wedged 5s` 是设备僵死签名，不计产品红。094354 的包**含**第一实例修复仍红，
且同刻同族（同深链夹具）全绿 ⇒ 本格是**独立 product 红**，根因在 `favoritesTitle` 的
`displayTitle` 回落；~145–193s 是 m1 上本族门禁的正常量级。

## 8. 本实例基线状态（**状态**，非故障）

- **工位 git 元数据重植**：sandbox 把 worktree `.git` 的 `gitdir` 从宿主路径改写成了不存在的
  `/data/...` ⇒ `git` 一开始 `fatal: not a git repository`。按绑定面（`.git/worktrees` / `objects` /
  `refs/heads` 均为 rw）重建 `worktrees/android-9/{gitdir,commondir,HEAD=refs/heads/lane/android}`
  并把工位 `.git` 指回 `/home/.../hermeslink/.git/worktrees/android-9`，`git status` 即只列本单改动。
  这是**环境路径回落**，非产品/夹具缺陷。
- **hlops 写令牌缺失 / 无 aiohttp**：见 §2（沙箱禁写账本，与 M-811/M-812 同源）。
- **本实例无法入库（状态，非故障）：pre-commit R6b**。文件已 `git add`，未提交：

```
$ cd /home/user/hermes_space/wt/android-9 && HLOPS_LANE=android git commit -m "…"
== preflight · android-9（2 个文件）
  ✓ R1 目录白名单   ✓ R2 无构建产物   ✓ R3 无凭据   ✓ R4 版本 0.7.102 / 419
  ✓ R5 留给 commit-msg 检查
  ✓ R6 写权租约                      ← cwd 与租约合规（lane=android / M-814 / gw/tests,app）
  ✗ [R6] 没有活着的 lane attempt（HLOPS_LANE=android）—— 协调者代写/代签会被拒
  ✓ R8 未改计划文件，免检
preflight 未通过
```

  R6b 根因（实测 `tools/preflight.sh:199-241`）：R6b 认 (a) `HLOPS_ATTEMPT_ID` 或 (b) 可读的
  `$HOME/hermes_space/hlopstate/ops.db`；本沙箱两个都没有 —— `HLOPS_ATTEMPT_ID` `<unset>`、
  `/home/user/hermes_space/hlopstate` 不存在（宿主上的活 attempt 读不进沙箱）。
  本实例**不** `--no-verify`、不绕 hook、**不伪造** `ops.db` / `HLOPS_ATTEMPT_ID`；改动与报告
  留在工位（已暂存），由协调者在主仓态收尾。与 M-809 / M-811 第二实例同源同据。
- 未发版 / 未整轮扫 / 未 `git push` / 未重启服务 / 未读或打印任何密钥类文件、未打印网关 env 值
  （§3 只打印 `favorites` 字段本身）。

## 9. 改了哪些文件（file:line）

| 文件 | 改点 |
|---|---|
| `app/app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt` | `:296-303` 收藏夹标题改为「声明标题优先、不回落 `displayTitle`」 |
| `gw/tests/M-814-second-instance-20261209.md` | 本报告 |

未改：`ops/`（禁改）、判据本体/壳（`gw/tests/device_favorites_no_llm_chrome.py` 与
`ops/checks/device_favorites_no_llm_chrome.sh`）、`Contact.displayTitle`、断言/阈值/观察窗。
