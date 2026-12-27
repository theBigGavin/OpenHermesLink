package cd.hermes.hermeslink

/** 到达的性质。判据是**行的身份**，不是行数：本地行→确认行交接时行数会先减后增或 +1（#135）。 */
enum class Arrival { NewContent, Confirmed, Other }

/** 一行的 key 与全部稳定身份（client_msg_id / msg_id / seq，任一对上即同一条消息）。 */
data class ArrivalRow(val key: String, val ids: Set<String>)

/**
 * [seen] 是**累计见过**的行（不只上一帧），这样本地行先消失、确认行下一帧才出现也认得出。
 * 新增行都能在 [seen] 里找到同一身份 → [Arrival.Confirmed]；有全新身份 → [Arrival.NewContent]。
 */
fun classifyArrival(seen: List<ArrivalRow>, next: List<ArrivalRow>, newestSeq: Long): Arrival {
    if (next.isEmpty()) return Arrival.Other
    if (seen.isEmpty()) return Arrival.NewContent
    val seenKeys = seen.mapTo(HashSet()) { it.key }
    val added = next.filter { it.key !in seenKeys }
    if (added.isEmpty()) return if (newestSeq > 0L) Arrival.Confirmed else Arrival.Other
    val knownIds = seen.flatMapTo(HashSet()) { it.ids }
    return if (added.all { row -> row.ids.any { it in knownIds } }) Arrival.Confirmed else Arrival.NewContent
}

/**
 * 聊天视口的唯一所有者 —— 规则表见 `docs/CHAT-SCROLL.md`，这里只是它的实现。
 *
 * 为什么要有这个类：这块地方过去有 7 个互相打架的标志位（`userScrolledAway` /
 * `programmaticScroll` / `following` / `followArmed` / `followedSeq` / `tailSeq` /
 * `initialJump`）和 6 个各自 `animateScrollToItem` 的 effect。每修一个症状就给其中一个加一条
 * 例外，下一条症状从别的组合里长出来（owner 2026-11-02：「这个问题反复出现，理顺设计」）。
 *
 * 现在只有两个状态、一个执行点：
 *  * `TAIL`  —— 跟着尾巴走，新行与草稿增长都把最后一行底边贴到视口底；
 *  * `FREE`  —— 用户在读历史，**任何**自动滚动都不许动视口。
 * 状态只由三个事件改变：拖拽结束、显式跳转、打开时的定位。程序化滚动不改变状态。
 *
 * 纯 Kotlin、无 Compose 依赖：不变量在 JVM 单测里覆盖（`ChatScrollModelTest`），
 * 设备门禁只负责验证真实手势与像素。
 */
class ChatScrollModel {

    enum class Mode { TAIL, FREE }

    /** 视口真的到达过的最新 seq —— 「↓ N」的 N 由它算，不用另一个计数器。 */
    var mode: Mode = Mode.FREE
        private set

    var lastSeenSeq: Long = 0L
        private set

    /** 最近一次决策的可读痕迹（诊断快照里能看到是哪条规则在动视口）。 */
    var lastDecision: String = "-"
        private set

    /** 离底多少像素算「在尾部」。几像素的取整不该让用户离开跟随态。 */
    var tolerancePx: Int = 8

    /** 最近一次测量的视口高度（px）。布局变化只更新它，不参与状态迁移。 */
    var lastViewportHeightPx: Int = 0
        private set

    private var pendingViewportDeltaPx: Int = 0   // 自上次判定以来的视口高度净变化（#135）

    /** 本次手势里出现过真实拖拽（`DragInteraction.Start`）；程序化落底动画不算（#135）。 */
    private var realDragSeen: Boolean = false

    /** 状态迁移的唯一入口，避免散落的 `mode = ` 赋值绕过日志。 */
    private fun setMode(next: Mode, why: String) {
        if (mode != next) lastDecision = "mode $mode -> $next ($why)"
        mode = next
    }

    /**
     * 打开会话：按锚点一次性定位，然后进 [Mode.TAIL] 或 [Mode.FREE]。
     *
     * [anchorSeq] 为空表示「没有记住的位置，也没有未读」→ 落到尾部。[anchorAtTail] 表示上次
     * 离开时就在尾部 —— 那必须回到**真底**（超高气泡要底边贴视口底，见不变量 2）。
     */
    fun onOpened(newestSeq: Long, anchorSeq: Long?, anchorAtTail: Boolean): ScrollIntent {
        realDragSeen = false
        pendingViewportDeltaPx = 0
        // 打开时"已经看到的"= 这次加载回来的最新一行：早于它到达的行都在视口里，不该算进「↓ N」。
        // 不清零 —— 清零会让一进会话就显示「↓ 99」（真实行数），那不是未读，是历史。
        // 「加载回来」是有条件的：首屏数据还没到的那一刻 newestSeq 就是 0（owner 2026-11-03
        // 的诊断 `mode=FREE / seenSeq=0 / newerBelow=123` 正是这一行被 0 覆盖）。0 不是"最新"，
        // 是"还没有"，不许拿它当基线。
        if (newestSeq > 0L) lastSeenSeq = newestSeq
        if (anchorAtTail || anchorSeq == null) {
            setMode(Mode.TAIL, "open at tail")
            return ScrollIntent.ToTail("open").also { lastDecision = "open -> tail" }
        }
        setMode(Mode.FREE, "open at anchor $anchorSeq")
        return ScrollIntent.ToIndex(anchorSeq, offsetPx = 0).also {
            lastDecision = "open -> anchor seq=$anchorSeq"
        }
    }

    /** 视口尺寸变化（IME 收起/展开、resize）：只更新基线，不改模式（#135）。 */
    fun onViewportHeightChanged(heightPx: Int): ScrollIntent {
        if (heightPx <= 0) return none("viewport height unknown")
        if (lastViewportHeightPx > 0 && heightPx != lastViewportHeightPx) {
            pendingViewportDeltaPx += heightPx - lastViewportHeightPx
            lastDecision = "viewport ${lastViewportHeightPx} -> ${heightPx}px (mode kept $mode)"
        }
        lastViewportHeightPx = heightPx
        return ScrollIntent.None
    }

    fun onUserDragStart() {
        realDragSeen = true
    }

    /** 扣掉「同一位置被重新测量」的视口高度变化，剩余部分才是用户真正的位移。 */
    private fun userAwayPx(tailDistancePx: Int): Int {
        if (tailDistancePx == Int.MAX_VALUE) return tailDistancePx
        return (tailDistancePx - kotlin.math.abs(pendingViewportDeltaPx)).coerceAtLeast(0)
    }

    /**
     * 拖拽结束：这是**唯一**能把用户从尾部拿走、或把他放回尾部的用户动作。
     *
     * [tailDistancePx] 是最后一项底边到视口底的距离（`>= 0`，见 `tailDistancePx`）。
     * 不在尾部就不动视口 —— 用户松手的地方就是他要停的地方。
     */
    fun onUserDragEnd(newestSeq: Long, tailDistancePx: Int): ScrollIntent {
        val away = userAwayPx(tailDistancePx)
        pendingViewportDeltaPx = 0
        return if (away <= tolerancePx) {
            setMode(Mode.TAIL, "drag ended at tail (${tailDistancePx}px)")
            lastSeenSeq = newestSeq
            ScrollIntent.None
        } else {
            setMode(Mode.FREE, "drag ended away (${tailDistancePx}px)")
            realDragSeen = false
            ScrollIntent.None
        }
    }

    /** 「滚动结束」不是用户动作：本次手势没有真实拖拽时不许把 TAIL 翻成 FREE（#135）。 */
    fun onScrollSettled(newestSeq: Long, tailDistancePx: Int): ScrollIntent {
        val away = userAwayPx(tailDistancePx)
        val dragged = realDragSeen
        pendingViewportDeltaPx = 0
        realDragSeen = false
        if (!dragged) return none("scroll settled without a user drag (mode kept $mode)")
        return if (away <= tolerancePx) {
            setMode(Mode.TAIL, "drag settled at tail (${tailDistancePx}px)")
            lastSeenSeq = newestSeq
            ScrollIntent.None
        } else {
            setMode(Mode.FREE, "drag settled away (${tailDistancePx}px)")
            ScrollIntent.None
        }
    }

    /** 新行到达（message / replay / 对账合并）。`FREE` 下必须一动不动。 */
    fun onRowsArrived(newestSeq: Long, totalItems: Int): ScrollIntent {
        // 基线**先**建立，再谈要不要滚。`totalItems` 来自 `listState.layoutInfo`，首帧常常还是 0；
        // 上一版把它放在基线之前，于是首帧直接 return，基线永远是 0，而 newestSeq 之后不再变化
        // （effect 不会再跑），「↓ N」就把整段历史算成未读 —— owner 2026-11-03 的诊断里
        // `mode=TAIL / seenSeq=0 / newerBelow=448` 就是这一条。
        if (lastSeenSeq == 0L && newestSeq > 0L) lastSeenSeq = newestSeq
        if (totalItems <= 0) return none("rows arrived on an empty list")
        if (mode == Mode.FREE) return none("rows arrived while reading history")
        lastSeenSeq = newestSeq
        return ScrollIntent.ToTail("new row")
    }

    /**
     * 本地待发行被服务端回执确认：`newestSeq` 前进、但行数没变（本地行原地换成确认行，同 key）。
     *
     * 与 [onRowsArrived] 的区别只在一件事：确认**不是新内容**。`onRowsArrived` 在 `TAIL` 下会
     * 滚到尾，而确认若也滚，就是发送后的**第二次跳动** —— 本地插入那次滚动之后，seq 一回来
     * 又滚一下，把刚发的那条气泡滚出屏幕（`device_send_follow` 的 `no second jump` 断言）。
     * 所以这里只推进基线、返回 [ScrollIntent.None]，视口一根像素都不动。
     */
    fun onRowConfirmed(newestSeq: Long): ScrollIntent {
        if (lastSeenSeq == 0L && newestSeq > 0L) lastSeenSeq = newestSeq
        if (mode == Mode.TAIL) lastSeenSeq = newestSeq
        return none("row confirmed (seq advanced, no new row)")
    }

    /** 草稿增长（流式回答的累计文本）。与 [onRowsArrived] 同一套规则。 */
    fun onDraftGrowth(newestSeq: Long, totalItems: Int): ScrollIntent {
        // 同上：基线在前，布局计数在后。
        if (lastSeenSeq == 0L && newestSeq > 0L) lastSeenSeq = newestSeq
        if (totalItems <= 0) return none("draft on an empty list")
        if (mode == Mode.FREE) return none("draft grew while reading history")
        lastSeenSeq = newestSeq
        return ScrollIntent.ToTail("draft grew")
    }

    /** 显式跳转：点「↓ N」、发送消息、或搜索命中之后回到尾部。 */
    fun onJumpToTail(newestSeq: Long, reason: String): ScrollIntent {
        // 粘性：跳转之后的落底动画结束时没有真实拖拽，不许被「滚动结束」翻成 FREE（#135）。
        realDragSeen = false
        pendingViewportDeltaPx = 0
        setMode(Mode.TAIL, "explicit jump ($reason)")
        lastSeenSeq = newestSeq
        return ScrollIntent.ToTail(reason)
    }

    /**
     * 视口尺寸变化：IME 弹出会把底部盖住，把已看到的内容按被盖住的高度下移。
     * 两种状态下都做 —— 用户正在读的那一行不能被键盘吞掉；键盘收起不动。
     */
    fun onViewportResize(imeDeltaPx: Int): ScrollIntent {
        if (imeDeltaPx <= 0) return none("viewport shrank back")
        // 键盘弹起 = 视口从**底部**变矮。Compose 只保证最上面那条可见项不动（按 index 锚），
        // 底部那条于是被裁掉 —— owner 报的"键盘挡住刚才看到的最底部气泡"。
        // 业界做法（Telegram/Slack）：保留**最后一条可见消息**，即把内容按 IME 高度往"更新"方向推。
        // 反序布局里"更新"是负方向（index 变小），所以补偿是 -imeDeltaPx；正序时代那个 + 号在这里
        // 正好推反，把历史推上来、把当前气泡推走。
        if (mode == Mode.TAIL) {
            // 已经在尾部：重新贴底最省事，也不必关心符号。
            lastDecision = "ime kept tail (+${imeDeltaPx}px)"
            return ScrollIntent.ToTail("ime opened")
        }
        lastDecision = "ime kept view (-${imeDeltaPx}px)"
        return ScrollIntent.ByPx(-imeDeltaPx)
    }

    /** 用户自己滚到了底部（拖拽之外的落地）：清掉「↓ N」的计数依据。 */
    fun noteReachedTail(newestSeq: Long) {
        if (mode == Mode.TAIL) lastSeenSeq = newestSeq
    }

    /**
     * 「加载更多」：用户显式走进历史，从这一刻起视口归他控制（与点「↓」同一家族，方向相反）。
     *
     * 不锚定的话接不住这条：分页把 200 条插在列表头部，而 LazyColumn 记的是**下标**，
     * 插进来 200 条后同一个下标指向别的行，视口于是被推到新加载那页的顶部（owner 2026-11-03）。
     * 锚定动作由 ChatScreen 执行（按 seq + 像素偏移），模型只负责把状态切到 FREE ——
     * 否则加载完那一刻正好有流式新行到达，TAIL 会立刻把用户拽回底部。
     */
    fun onLoadOlder(): ScrollIntent {
        realDragSeen = false
        pendingViewportDeltaPx = 0
        setMode(Mode.FREE, "loading older")
        return ScrollIntent.None
    }

    /**
     * 「↓ N」的 N：**只数别人发来的**、且早于"已读到"基线的那几条。
     *
     * 自己发的消息永远不算。业界的浮动按钮是"你还没看到的别人的消息"入口（Telegram/WhatsApp/
     * Slack 一致）；发送这个动作本身就把你留在最新位置，如果自己也计数，发完立刻弹出一个
     * 「↓ 1」—— owner 2026-11-03 报的正是这个：`messages.count { seq > seenSeq }` 不分方向，
     * 服务端回执那条（seq 更大）就被算成了"没看到的新消息"。
     */
    fun unseenIncoming(seqs: List<Pair<Long, String>>, seenSeq: Long): Int =
        seqs.count { (seq, direction) -> seq > seenSeq && direction != "app" }

    /** 「↓ N」里的 N 用不用画：离开尾部之后确有没看到的行时才画数字。 */
    fun hasUnseen(newestSeq: Long): Boolean =
        mode == Mode.FREE && newestSeq > lastSeenSeq

    private fun none(why: String): ScrollIntent {
        lastDecision = "none ($why)"
        return ScrollIntent.None
    }
}

/**
 * 「要做什么」。**故意不携带下标**：目标下标必须由执行方在动手那一刻从 `listState` 取，
 * 组合期算出来的 `size - 1` 在列表瞬时为空时会塌成 0，也就是"滚到顶部"
 * （2026-11-02 owner 报的自动从底跳顶就是这么来的）。
 */
sealed interface ScrollIntent {
    data class ToTail(val reason: String) : ScrollIntent
    data class ByPx(val px: Int) : ScrollIntent
    data class ToIndex(val seq: Long, val offsetPx: Int) : ScrollIntent
    data object None : ScrollIntent
}
