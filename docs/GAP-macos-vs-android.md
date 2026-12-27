# macOS 与 Android 的功能差距 / 性能口径对齐（0.6.2 批次输入）

**这份文件回答**：两端现在到底差什么、下一版要补什么、性能读数怎么才能横比。
事实基线：`0.6.1 (284)`（2026-10-30 发布，两端同号）。

判定方法：逐项在代码里核对（文件与符号），不凭印象。标「待核」的是还需要上手确认的项。

---

## 一、Android 有、macOS 没有（功能性差距）

| # | 能力 | Android 位置 | macOS 现状 | 影响 |
|---|---|---|---|---|
| 1 | **智能交接**（压缩预警 → 交接 → 进度 → 完成） | `Link.kt` 的 `handoffState/handoffStep`、`ChatScreen.kt` 横幅、`SettingsScreen.kt` 开关 | **0.6.2 已补**：`Handoff.swift` 镜像 + `ChatView` 横幅 + 设置页；`--selftest --handoff` 5/5 | — |
| 2 | **PIN 锁**（进入 App 需解锁） | `SettingsScreen.kt` 的 PIN 锁 / `SecureStore` | 无（代码里的 "PIN" 全是证书指纹 `CertPin`，不是锁） | 隐私场景缺一道门 |
| 3 | **免打扰时段**（QuietHours） | `shared/` 的 `QuietHours.kt` + `Notify.kt` | 无 | 夜间通知不可控 |
| 4 | **通知快捷回复**（通知栏直接回） | `ReplyReceiver.kt`（走 outbox，支持撤回窗口） | `Notifier.swift` 只投递，不提供回复动作 | 桌面上必须回到窗口才能回 |
| 5 | **记住滚动位置** | `ScrollMemory.kt`（`shared_prefs/chat-scroll`，按 `node/profile` + `.tail` 记录尾部） | **0.6.2 已做**：`ScrollMemory.swift` + `ChatView.restoreSpot`（见下方「滚动/输入逐条对照」） | — |
| 6 | **小程序编辑态** | `MiniApps.kt`：长按抖动、删除角标、拖拽排序、添加格子、隐藏/恢复 | `MiniAppsView.swift` 只有网格 + 打开 | 桌面上不能整理桌面 |
| 7 | **文本附件在 App 内预览**（md 格式化 / 源码高亮 / 行号） | 0.6.2 已做：`TextPreview.kt`（分类 + 高亮 + 表格 + 源码切换） | 0.6.2 已做：`TextPreview.swift`（同一张分类表；md 走 `MarkdownText`） | 两端同一批断言（Android 11 条 / mac 10 条） |
| 8 | **调试 HUD / 审计视图** | `DebugHud.kt`（存储占用、缓存清理、帧统计） | 只有「诊断」文本页 | 现场取证弱一些（性能测试已补） |

## 二、macOS 有、Android 没有（不必强行对齐）

| 能力 | 说明 |
|---|---|
| ⌘V 直接粘贴截图 | 桌面习惯；Android 走系统分享 |
| 多窗口 / 三栏 | 桌面形态差异 |
| `--render-shot` / `--render-thread` / `--render-devices` | 离屏渲染核对，桌面专有（无屏幕录制权限时的取证手段） |

## 三、两端都有，但实现细节不一致（要对齐的）

| 项 | 差异 | 处理 |
|---|---|---|
| 设备管理 | 0.6.1 已对齐（字段 + 退出设备） | 完成 |
| 界面文案 | 0.6.1 引入 `i18n/glossary.tsv` + 门禁，19 条一致 | 完成，后续新词入表 |
| 关于页 | **0.6.2 已补**：mac 新增「开源许可」弹层（SwiftTerm MIT + Apple 系统框架），词表缺口归零 | 完成 |
| 时间戳格式 | 两端都按「组末才显示；今天 HH:mm / 昨天 / MM-dd」 | 已一致（`ChatGrouping`） |

---

## 三·补、更新气泡没有下载反馈（owner 2026-10-30 追加，0.6.2 必修）

现象：点「新版本」气泡后没有任何进度反馈，像是没反应。

现在的实现（两端都只做了"半套"）：

| 端 | 已有 | 缺什么 |
|---|---|---|
| Android | `AppUpdate.Status{DOWNLOADING,READY,FAILED}` + 百分比；气泡在 `versionCode` 匹配且 `DOWNLOADING` 时显示 `${progress}%` | ① 直连失败改走隧道时进度会重置/长时间 0%；② 没有"已下载/总字节"；③ 用户看不出是在下载还是卡住；④ 失败后只有一个小徽标，没有原因 |
| macOS | `Updater.progress`（0…1）；有缓存时显示「已下载，可安装」 | ① 点击后先跑 `install()`（下载+替换一体），进度只在 `progress != nil` 时显示，期间按钮直接消失；② 没有字节数；③ 失败无提示 |

要求（0.6.2 起验收）：
1. 气泡/行必须四态可见：**可更新 → 下载中（x% + 已下载/总字节 + 来源：直连/隧道）→ 已下载可安装 → 失败（原因 + 重试）**。
2. 进度刷新不低于 2Hz；切页面/切 tab 不中断（这条两端都已满足，验收时一并复测）。
3. 同一版本重复下载必须先校验本地已存在包的 sha256（已有逻辑，验收时证明它真的被用到）。
4. 失败必须能一键重试，且重试要显示"正在重试 2/3"这类状态，而不是静默回到初始态。

---

## 四、性能指标拉齐（这一项是 0.6.2 批次的硬要求）

现在两端的「性能测试」各测各的，总量不可横比（0.6.1 已在报告里加了「口径」两行，但没有统一指标集）。
0.6.2 要求两端都输出下表**同样六项**，字段名与单位一致，可直接并排看：

| 指标 | 定义 | Android 现状 | macOS 现状 |
|---|---|---|---|
| `scale` | 会话数 / 消息总数 / 缓存或库文件字节 | ✅ | ✅ |
| `grouping_ms` | 最大会话的 `stamps+dayBreaks`（或 `decorate`）单次耗时 | ✅ | ✅ |
| `timeparse_ms` | 2000 次时间解析 | ✅ | ✅ |
| `store_ms` | 读最大会话一屏（Android: DB 200 条；mac: 缓存解码 200 条） | ✅ `recentByConversation(200)` | ✅ |
| `net_ms` | `/api/v1/contacts` 一次往返 | ✅ | ✅（CLI 也量，只建 REST 客户端） |
| `firstpaint_ms` | 打开最大会话 → 首屏模型就绪（200 行取数+装饰，不含绘制） | ✅ | ✅ |
| `rss_mb` | 进程常驻内存（Android totalPss / mac task_info resident） | ✅ | ✅ |

**2026-10-30 已拉齐**：两端报告开头是同一块机器可读字段，`tools/check_perf_fields.py`
实测两份真实报告 `perf_fields=9/9`。⚠️ firstpaint_ms 的**定义**是"首屏模型就绪"，
不含 GPU 绘制 —— 两端一致，但不要把它当成"用户看到第一帧"的时间。

规则：
1. **只允许平台特有项额外列出**（如 mac 的离屏渲染、Android 的 DB 读整段），并且必须标「平台特有」，
   不参与跨端比较。
2. 每项都要带样本量（行数/次数），否则不同规模的数字不可比。
3. 结果写进同一个文件名格式：`perf-<ISO8601>.log`，首行是 `platform=<android|macos> version=<ver>(<build>)`。

---

## 五、0.6.2 起这一批的范围（按投入产出排序）

1. **智能交接**（两端行为一致）：状态机、横幅、进度、落库字段 —— 以 Android 现有实现为蓝本移植。
2. **性能指标拉齐**：两端补齐上表六项 + 统一报告格式（含 `platform`/`version` 首行）。
3. **PIN 锁**：mac 桌面先做「解锁后才能看到会话」，Android 已有的 PIN 作为参照。
4. **免打扰时段**：复用 `shared/QuietHours.kt` 的规则，mac 端接 `Notifier` 的投递判断。
5. **通知快捷回复**（mac）：`UNUserNotificationCenter` 的 action + 走同一条 outbox。
6. **记住滚动位置**（mac）：按 `node/profile` 记尾部 seq。
7. **小程序编辑态**（mac）：长按/删除/排序，与 Android 的 `MiniApps.kt` 对齐。
8. **关于页开源许可**（mac）：把 `i18n/glossary.tsv` 里已登记的条目补上。
9. **更新气泡的下载反馈**（两端）：见上一节，四态可见 + 字节数 + 来源 + 失败重试。

验收：每项都要有可复跑读数或截图；两端同一功能的行为差异写进本文件的「差异」列，不允许只写"已实现"。

---

## 六、聊天列表滚动 / 贴底 / 输入条：逐条对照（owner 2026-10-30 追问后补）

这一节是「照 Android 移植」的落地表：每一行都能落到**两端的文件行号**，不再是"mac 上按感觉写"。

| # | 行为 | Android（`ChatScreen.kt` / `ScrollMemory.kt`） | macOS（`ChatView.swift` / `ScrollMemory.swift`） | 状态 |
|---|---|---|---|---|
| 1 | 位置存什么 | `ScrollMemory.kt` L33 `save(seq, atTail)`，只存 seq（下标会漂） | `ScrollMemory.swift` 同名同语义 | ✅ 一致 |
| 2 | 何时存 | L670 `snapshotFlow{firstVisibleItemIndex, canScrollForward}.debounce(400)` | L60 `saveSpot()`，由 `onChange(visibleRowID)` 400ms 防抖触发 | ✅ 一致 |
| 3 | 「最上面那一行」从哪来 | `listState.firstVisibleItemIndex`（LazyListState 自带，永远准） | L299 `.scrollTargetLayout()` + `.scrollPosition(id:)`；**缺 `scrollTargetLayout` 时该绑定恒为 nil**，存下来就是 `seq=0`（实测日志），位置等于没记 | ✅ 已修（0.6.2） |
| 4 | 恢复 | L629-661 按 seq 找到行 → `scrollToItem(index, 0)`（顶对齐）；贴尾 → `scrollToItem(last, Int.MAX_VALUE)`（底对齐） | L70 `restoreSpot` → `scrollTo(id)`；L104 `startRestoreMonitor` 再用 0 高探针（L858 `AnchorProbe`）量偏移、按**点**校正（L910 `nudge`），最多 3 轮 | ✅ 偏移 0.0–0.1pt |
| 5 | 程序化滚动不能当成"用户滚走" | L486 `programmaticScroll` + 只认 `DragInteraction.Stop/Cancel` 判 `userScrolledAway` | `restoreRowID != nil` 期间 `saveSpot()` 直接返回（L60 guard） | ✅ 同义 |
| 6 | 贴底判据 | L503 「最后一行在视口内」= `lastVisibleIndex == total-1`（位置判据，**不是** `canScrollForward`：底部 padding 会让它一直为 true） | L152 `refreshPinned()` 读 `NSScrollView` 实时几何 `gap = docHeight-(clipY+clipH)`，`gap < 8` 才算贴底 | ✅ 已改成位置判据 |
| 7 | 精确到底 | `animateScrollToItem(last, Int.MAX_VALUE)`（注释里记了"气泡比视口高时必须底对齐"） | L900 `scrollToBottom()` 把 clip 原点设到文档最大偏移；`scrollTo("bottom")` 只按估算高度，会差几十到几百点 | ✅ 实测 `gap=0.0` |
| 8 | 新消息跟随 | L682 `if (!userScrolledAway && !selecting) scrollToTail("new-message")` | `onChange(rows.last?.id)`：`last.isMine || pinnedToBottom` 才跟 | ✅ 一致 |
| 9 | 流式期间贴底状态 | 每次 `newestSeq` 变化都重算 | 打字/流式期间每 0.5s `refreshPinned()` 一次（`typingTimer`） | ✅ 已补 |
| 10 | 输入条自动增高 | L1426 `OutlinedTextField(maxLines = 4)` | L543 `TextField(axis: .vertical).lineLimit(1...4)`；实测 空 16pt → 3 行 48pt → 10 行封顶 66pt | ✅ 已对齐（原为 1…8） |

**可复跑门禁**：`python3 tools/mac/scroll_roundtrip.py --target <node>/<profile> --away <node>/<profile>`
三项判据：① 切走前锚点行在屏；② 恢复落位偏移 ≤2pt（App 内几何读数）；③ 切回后锚点行贴顶。
注意：目标行文本必须**唯一**（syslog 会话每条都以「💾 Internal run log」开头，按文本对行会命中别条），
所以 App 侧的 `scroll save … 行="…"` 记 60 字。

**踩坑（会再咬人）**
- SwiftUI 的 `GeometryReader` preference 在**纯滚动 / 程序化滚动**时不会重报：拿它判"是否贴底"会一直用旧值
  （现象：明明在底部，右上角一直挂「回到最新」，新消息也不再跟随）。判据要么用 `scrollPosition` 回写（仅用户手势），
  要么直接读 `NSScrollView` 的 `documentView.frame.height` 与 `contentView.bounds`。
- `scrollTo(id:)` 在 LazyVStack 上按**估算高度**定位，实测偏 290 / 1133 / 1599pt，且反复调用不收敛；
  必须在按点校正后才准。探针自己也会"过期"，每轮要卸载再挂回强制新读数。
