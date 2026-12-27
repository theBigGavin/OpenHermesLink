# 聊天流畅度基线

**这份文件支撑什么决策**：以后任何"聊天是不是变卡了"的判断，以这里为准，不靠回忆。
基线是被 owner 实测认可的那个版本；低于它就是回归，不接受"读数没变"当理由。

| 项 | 值 |
|---|---|
| 基线版本 | **Android 0.7.20 / 316**（2026-10-31） |
| 基线来源 | owner 真机实测："聊天窗口的流畅度是几版以来最满意的了，可以作为基线" |
| 覆盖面 | Android（他已实测）。macOS 同一轮也换了会话历史存储，但**手感尚未由他确认**，暂不列为基线 |
| 判定方式 | 手感（主）+ 下表门禁（辅，只能证明"没退回旧结构"，证明不了"顺"） |

## 这一版为什么顺（三个机制，都在代码里）

1. **会话历史换 SQLite**：`MessageStore.swift` / Android 侧同构实现，主键 `(node, profile, seq)`、
   索引 `(profile, seq)`、WAL。旧方案是单文件 JSON：596,696 B / 10 会话 / 689 条，
   每次全量重编码 + 全量解码 + 无索引 —— 那才是"历史越多越卡"的根。
2. **打开会话改成 L1 → 渲染 → 后台对账**：先把本地缓存渲染出来，网络回包再覆盖。
   Android 在 `seedHistory` 里拆出 `loadCachedHistory()`，`initialJump` 不再等 REST；
   mac 的 `AppState.open()` 不再 await 网络。
3. **首屏不等网络**：冷启动直接用缓存出内容，避免"白屏 1–2 秒再一次性出现"。

## 保护它的门禁（可复跑，改到相关路径就必须跑）

```bash
cd ~/hermes_space/hermeslink
.venv/bin/python tools/check_history_contract.py     # 8/8
cd app && ./gradlew :app:testDebugUnitTest --no-daemon -Dorg.gradle.jvmargs=-Xmx1200m  # HistoryStoreTest 含断网首屏
ssh m1 'cd ~/hermes_space/hermeslink/macos && swift test'   # 87/87（含 HistoryStoreTest）
```

## 回归规则

- 改动触及**打开会话 / 历史读取 / 首屏渲染 / 消息列表布局**任一路径，必须：
  1. 上面三条门禁全绿；
  2. 在真机上打开一个长会话滑到底再滑回来一次，和 0.7.20 对比手感。
- 手感回退即视为回归 —— 即使门禁全绿、单测全过，也不合入。
- 反过来，"手感没变但结构退回去了"（例如把 L1 渲染改回等网络）也视为回归：门禁会抓到。

## 还没量化的（别假装有）

- **Android 没有滚动帧统计门禁**（mac 有 `--bench-scroll` 与 `scroll_suite`）。
  补法已经明确：用 `adb shell dumpsys gfxinfo cd.hermes.hermeslink framestats` 在真机上采
  p50 / p90 / janky%，先建立与手感一致的阈值，再进门禁。在此之前，Android 侧只能靠上面两条
  （结构门禁 + 手测）。

## M-4 引用查找读数（`ff04699`，m1 `--perf`）

**判据口径**：本项以 m1 上 `./.build/debug/HermesLink --perf` 输出的「引用查找」段为判据。
`--bench-scroll --synthetic` 的合成行不带 `replyTo`，量不到本单改的那条路径，**不用于本项判定**。

同口径：m1 上 `./.build/debug/HermesLink --perf` 的「引用查找」段，400 行全表。

| 树 | 读数（三次） |
|---|---|
| 对照树（`4da1db0` 上 revert `ff04699`，现编现跑） | 3.9ms（命中 78）/ 9.2ms（命中 136）/ 4.4ms（命中 76） |
| 现状树（`4da1db0`） | 0.2ms（命中 0）/ 0.4ms（命中 90）/ 0.4ms（命中 4） |

补充读数（同一批 m1 实测，`--bench-scroll m1/default --synthetic 2000 --rounds 5`）：

| 树 | warmup | 顶→底 | 底→顶 |
|---|---|---|---|
| 对照树 | 345.8ms | 206.5ms | 179.7ms |
| 现状树 | 352.0ms | 204.9ms | 175.7ms |

`--bench-scroll` 三列差异都在噪声内：合成行不带 `replyTo`，量不到本单改的路径，
**不要**把「停稳 -30%」写成本单已达成的读数。

**复跑命令**：

```bash
ssh m1 'cd ~/hermes_space/hermeslink/macos && ./.build/debug/HermesLink --perf'
```

**残留**：本节的对照树读数是手工现编的（`git worktree` + `revert ff04699`），
不是落账 run 的读数。
