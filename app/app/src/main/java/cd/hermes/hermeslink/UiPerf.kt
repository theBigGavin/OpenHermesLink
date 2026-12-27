package cd.hermes.hermeslink

import android.os.SystemClock
import org.json.JSONObject

/**
 * M-1315：七个交互环节的耗时读数（owner 2026-12-24："你要有一个测试仪器知道卡在哪里，才知道怎么改"）。
 *
 * 这一族读数量的是**交互环**（点击/按键 → 界面兑现），不是连接层（Metrics 量 rtt/outbox），也不是
 * 离线压力（PerfProbe）。每个字段都是同一环节最近一次闭环的毫秒数；-1 = 本机还没跑到过这一环
 * （状态，不是故障）。全部用 [SystemClock.elapsedRealtime] 差值：单调、不受墙钟回拨影响，且取值
 * 只是两次 volatile 写 + 一次减法 —— 埋点自己不碰 I/O、不进热路径循环，仪器不能自己成为卡的来源。
 *
 * 七个字段（进诊断快照 `uiPerf`，字段名固定）：
 *
 *  | 字段 | 起点 | 终点 |
 *  |---|---|---|
 *  | `list_load` | 进入主页（Chats 列表页组合） | 列表首行绘出的那一帧 |
 *  | `open_chat` | 点击列表行 | ChatScreen 组合首帧 |
 *  | `chat_ready` | 进入会话 | lastSeq 追平（本地已确认行 ≥ 服务器已知最新） |
 *  | `keyboard_open` | 输入框获得焦点（点输入框） | 窗口 ime insets 首次 >0（键盘弹出） |
 *  | `input_to_box` | 输入文本更新到达输入框（IME 提交进 Compose 文本状态） | 该文本绘出的那一帧 |
 *  | `send_to_bubble` | 点击发送 | 本地 outbox 气泡绘出的那一帧 |
 *  | `send_to_deliver` | 点击「立即发送」（fireNow） | 之后第一条 deliver/receipt 回执帧到达 |
 *
 * 口径注记：
 *  * `input_to_box` 的起点是 IME 把文本提交进输入框状态的时刻 —— 软键盘的物理按键时刻在 App 侧
 *    不可观测（IME 事件到 App 的第一站就是文本更新回调），所以这一环量的是"文本更新 → 上屏"，
 *    与设备门禁 keystroke→frame p95（gfxinfo 口径）互补，不是重复。
 *  * `send_to_deliver` 按"最近一次立即发送 → 之后第一条回执帧"配对（fireAtMs 一次性消费）。
 *    会话里同时只有一条在途消息时读数无歧义；并发多条时读数属于最近一条。
 *  * 每个字段记录**最近一次**闭环值：同一操作重复跑，读数原地刷新、可复现，不累计不取平均。
 */
object UiPerf {

    /** 快照里的字段名（判据按这七个键取值，改名即破坏契约）。 */
    val FIELDS = listOf(
        "list_load", "open_chat", "chat_ready", "keyboard_open",
        "input_to_box", "send_to_bubble", "send_to_deliver",
    )

    // ------------------------------------------------------------------ 读数（-1 = 未跑到过）

    @Volatile var listLoadMs = -1L
        private set
    @Volatile var openChatMs = -1L
        private set
    @Volatile var chatReadyMs = -1L
        private set
    @Volatile var keyboardOpenMs = -1L
        private set
    @Volatile var inputToBoxMs = -1L
        private set
    @Volatile var sendToBubbleMs = -1L
        private set
    @Volatile var sendToDeliverMs = -1L
        private set

    // ------------------------------------------------------------------ 起点（一次性配对消费）

    @Volatile private var listPageAtMs = 0L
    @Volatile private var listTapAtMs = 0L
    @Volatile private var chatEnterAtMs = 0L
    @Volatile private var composerFocusAtMs = 0L
    @Volatile private var draftCommitAtMs = 0L
    @Volatile private var sendTapAtMs = 0L
    @Volatile private var bubblePending = false
    @Volatile private var fireNowAtMs = 0L

    // ------------------------------------------------------------------ 埋点入口（UI 线程调用）

    /** 进入主页：Chats 列表页开始组合（list_load 起点）。 */
    fun listPageOpened() {
        listPageAtMs = SystemClock.elapsedRealtime()
    }

    /** 列表首行绘出（list_load 终点）。 */
    fun listRowsPainted() {
        val t0 = listPageAtMs
        if (t0 > 0) listLoadMs = SystemClock.elapsedRealtime() - t0
    }

    /** 点击列表行进入会话（open_chat 起点）。 */
    fun chatRowTapped() {
        listTapAtMs = SystemClock.elapsedRealtime()
    }

    /** ChatScreen 组合首帧绘出（open_chat 终点）。 */
    fun chatFirstPainted() {
        val t0 = listTapAtMs
        if (t0 > 0) {
            openChatMs = SystemClock.elapsedRealtime() - t0
            listTapAtMs = 0
        }
    }

    /** 进入会话（chat_ready 起点；由 Diagnostics.chatEntered 同点触发）。 */
    fun chatEntered() {
        chatEnterAtMs = SystemClock.elapsedRealtime()
    }

    /** lastSeq 追平、行已稳定（chat_ready 终点）。 */
    fun chatCaughtUp() {
        val t0 = chatEnterAtMs
        if (t0 > 0) {
            chatReadyMs = SystemClock.elapsedRealtime() - t0
            chatEnterAtMs = 0
        }
    }

    /** 输入框获得焦点（keyboard_open 起点：点输入框）。 */
    fun composerFocused() {
        composerFocusAtMs = SystemClock.elapsedRealtime()
    }

    /** 窗口 ime insets 首次 >0（keyboard_open 终点：键盘弹出）。 */
    fun keyboardOpened() {
        val t0 = composerFocusAtMs
        if (t0 > 0) {
            keyboardOpenMs = SystemClock.elapsedRealtime() - t0
            composerFocusAtMs = 0
        }
    }

    /** IME 提交的文本更新到达输入框状态（input_to_box 起点）。 */
    fun draftCommitted() {
        draftCommitAtMs = SystemClock.elapsedRealtime()
    }

    /** 新文本绘出的那一帧（input_to_box 终点）。 */
    fun draftPainted() {
        val t0 = draftCommitAtMs
        if (t0 > 0) {
            inputToBoxMs = SystemClock.elapsedRealtime() - t0
            draftCommitAtMs = 0
        }
    }

    /** 点击发送（send_to_bubble 起点）。 */
    fun sendTapped() {
        sendTapAtMs = SystemClock.elapsedRealtime()
        bubblePending = true
    }

    /** 本地 outbox 气泡绘出的那一帧（send_to_bubble 终点）。 */
    fun outboxBubblePainted() {
        if (!bubblePending) return
        sendToBubbleMs = SystemClock.elapsedRealtime() - sendTapAtMs
        bubblePending = false
    }

    /** 点击「立即发送」/重试（send_to_deliver 起点）。 */
    fun sendNowTapped() {
        fireNowAtMs = SystemClock.elapsedRealtime()
    }

    /** 网关推来的 deliver/receipt 回执帧到达（send_to_deliver 终点）。 */
    fun serverReceiptArrived() {
        val t0 = fireNowAtMs
        if (t0 > 0) {
            sendToDeliverMs = SystemClock.elapsedRealtime() - t0
            fireNowAtMs = 0
        }
    }

    // ------------------------------------------------------------------ 快照

    /** 进诊断快照的 `uiPerf` 块：七个固定字段，数值毫秒，-1 = 未跑到过。 */
    fun snapshot(): JSONObject = JSONObject().apply {
        put("list_load", listLoadMs)
        put("open_chat", openChatMs)
        put("chat_ready", chatReadyMs)
        put("keyboard_open", keyboardOpenMs)
        put("input_to_box", inputToBoxMs)
        put("send_to_bubble", sendToBubbleMs)
        put("send_to_deliver", sendToDeliverMs)
    }
}
