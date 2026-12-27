package cd.hermes.hermeslink

import cd.hermes.hermeslink.protocol.Proto
import android.content.Context
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.snapshots.SnapshotStateList
import cd.hermes.hermeslink.data.HermesDatabase
import cd.hermes.hermeslink.data.MessageMapper
import cd.hermes.hermeslink.data.OutboxManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.withContext
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import android.util.Log
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import org.json.JSONObject

/**
 * Client-side state for the whole app, fed by **one** WebSocket.
 *
 * The gateway pushes `hello.ack` / `message` / `stream` / `audit` / `presence`; REST is only
 * used where it is the better tool: sending (idempotent writes) and the initial history seed
 * of a chat. There is no polling loop — replies appear when the gateway pushes them.
 *
 * Every mutation of Compose state happens on the main dispatcher. Writing a `MutableState`
 * from a background coroutine throws `IllegalStateException: Reading a state that was created
 * after the snapshot was taken`, which kills the process (measured, not theoretical) — so the
 * link logic runs on IO and hands each mutation to `onMain`.
 */
private const val TAG = "HermesLink"
// Measured through the Cloudflare tunnel: a fresh TLS+WS handshake regularly takes 4-8s and
// occasionally >12s, which was dropping healthy sockets and showing a reconnect loop.
private const val HANDSHAKE_TIMEOUT_MS = 25_000L
/** Ping cadence on the app socket. */
private const val KEEPALIVE_INTERVAL_MS = 20_000L
/**
 * How long the socket may stay completely silent before the app forces a reconnect. Generous on
 * purpose: a quiet chat sends nothing, so the ping/pong round trip is what proves liveness.
 */
private const val KEEPALIVE_TIMEOUT_MS = 50_000L

/** How long a fetched endpoint table is trusted before asking the gateway again. */
private const val ENDPOINTS_TTL_MS = 10 * 60_000L
/** How long a REST contacts reconciliation stays fresh enough to skip (§8-④). */
private const val CONTACTS_TTL_MS = 30_000L

/**
 * #258 — 前台 presence 兜底拉取的周期（[presenceFallbackLoop]）。
 *
 * presence 推送只作加速：帧会丢（半开隧道、重连窗口、广播时 App 恰好不在线），丢一条不该让某个
 * 节点的灯永久失真。60s 的依据：它是"用户盯着灯时能察觉的更正延迟上限"（最多绿错一分钟）与
 * "不给网关白添 REST 噪音"的折中 —— 比 [CONTACTS_TTL_MS]（30s）慢，才不会退化成每 30s 两条重复请求。
 * 拉取用 force=true 顶开 TTL，确保 presence=false 真的能落下来。
 */
private const val PRESENCE_FALLBACK_INTERVAL_MS = 60_000L

/**
 * How long a "typing" entry survives without a refresh. Hermes pushes one every ~2s while a turn
 * runs, so this is two missed beats plus slack — long enough not to flicker, short enough that a
 * dropped frame never strands the indicator.
 */
private const val TYPING_TTL_MS = 5_000L
/**
 * How long a typewriter draft survives without a chunk (§13-④). The node flushes cumulative
 * stream text every ~0.8 s while a turn runs, so this is many missed flushes plus slack —
 * long enough never to flicker mid-answer, short enough that a dead stream cannot strand a
 * half-typed bubble.
 */
private const val STREAM_SILENCE_MS = 10_000L

/** Link state as data, so the UI (not the model) decides the wording and the language. */
enum class LinkState { UNCONFIGURED, CONNECTING, LINKED, OFFLINE }

/** The node's answer to "what model is this chat using" (`op=runtime`, issue #21). */
data class RuntimeModel(val model: String, val provider: String, val baseUrl: String)

/**
 * Decide whether the current pair set is worth a `subscribe` frame (T-8).
 *
 * Pure, so the ordering/short-circuit rules are unit-testable without a socket or adb:
 *  * an empty set is never pushed — a bare subscribe means "nothing", never "everything";
 *  * `force` bypasses the change check (an open chat, a resync);
 *  * a new pair makes the set differ from the last pushed set, so it must invalidate the
 *    short-circuit and push.
 */
internal fun shouldPushSubscriptions(
    pairs: Set<Pair<String, String>>,
    pushed: Set<Pair<String, String>>,
    force: Boolean,
): Boolean {
    if (pairs.isEmpty()) return false
    if (force) return true
    return pairs != pushed
}

// A-364: presence state (two-state merge + four-state derivation + dot/text mapping) lives in
// Presence.kt. It moved out of this file to keep Link.kt inside the file-size ratchet
// (tools/file-size-baseline.json) while the light gained its fourth state.

/**
 * #174 — 配对兑换成功后链路该做什么：UNCONFIGURED 别拨；DIAL_NOW 凭据换了或没有活链路（必须立刻
 * 建链）；ALREADY_UP 同凭据且已在跑，**不得**再开第二条（#173 重连风暴）。
 */
internal enum class PairingLink { UNCONFIGURED, DIAL_NOW, ALREADY_UP }

internal fun pairingLink(
    configured: Boolean,
    credentialChanged: Boolean,
    linkActive: Boolean,
): PairingLink = when {
    !configured -> PairingLink.UNCONFIGURED
    credentialChanged -> PairingLink.DIAL_NOW
    linkActive -> PairingLink.ALREADY_UP
    else -> PairingLink.DIAL_NOW
}

/** #174 — 握手失败后下次重拨的退避（秒），1→60s 封顶：不狂打，也不无限增长到永不重试。 */
internal val RECONNECT_BACKOFF_S = listOf(1L, 2L, 5L, 10L, 30L, 60L)

internal fun reconnectDelayS(attempt: Int): Long =
    RECONNECT_BACKOFF_S[minOf(attempt.coerceAtLeast(0), RECONNECT_BACKOFF_S.lastIndex)]

object Link {

    val contacts = mutableStateListOf<Contact>()
    val miniApps = mutableStateListOf<MiniApp>()
    val audits = mutableStateListOf<AuditEntry>()

    /**
     * Per-chat current model, fed by the node's `runtime` frames (issue #21). Keyed by the PAIR,
     * not the profile: two nodes publish a `default`, and a bare-profile key is the crosstalk bug
     * in its model form. The node answers `runtime.get` on demand, and pushes `runtime` after a
     * `/model` switch, so the badge follows both a cold open and a cross-device change.
     */
    val runtimeModels = mutableStateMapOf<String, RuntimeModel>()

    /**
     * Bumped every time the socket's subscription SET changes (hello sent, or a `subscribe` frame
     * actually went out). A chat that is open watches this and re-asks for its `runtime` model:
     * the first `runtime.get` can be answered by the node and still be dropped by the gateway's
     * `(node, profile)` fan-out if the app had not yet subscribed (A-285). Re-pulling on the
     * subscription change makes the badge self-heal without waiting for the next reconnect.
     */
    val subscriptionRevision = mutableStateOf(0L)

    /**
     * Profiles where the agent is working right now ("typing"), fed by the gateway's `typing`
     * frames. Ephemeral by design: nothing is stored, and an entry expires on its own so a lost
     * frame or a dead link can never leave a chat claiming the agent is still busy.
     */
    /** Per-chat unread counts (agent messages newer than the read cursor), report P0-4. */
    val unreadCounts = androidx.compose.runtime.mutableStateMapOf<String, Int>()

    /** Total across chats — drives the tab badge. */
    val unreadTotal: Int get() = unreadCounts.values.sum()

    /**
     * R1: every card waiting for a decision, across chats.
     *
     * Kept as state, not fetched per screen: the badge in the top bar and the queue page have to agree,
     * and a second fetch would let them disagree for as long as the slower one takes.
     */
    val pendingCards = androidx.compose.runtime.mutableStateOf<List<GatewayApi.PendingItem>>(emptyList())

    /**
     * A-368: the server decisions the handle badge counts and the panel lists, per profile.
     *
     * Kept here rather than inside the panel: the handle badge and the 待决策 list must never
     * disagree on "how many decisions are waiting" (the story's own acceptance rule). Both read this
     * one list and fold it with the same merge ([decisionPanelRows] + [overrideResolvedRows]); a
     * per-screen copy would let the badge say 2 while the list shows 1. All statuses are stored
     * (`decisions(profile, null)`), so the 全部 tab needs no second round-trip.
     */
    val serverDecisions =
        androidx.compose.runtime.mutableStateMapOf<String, List<GatewayApi.DecisionItem>>()

    /**
     * The badge total comes from the contacts payload, not from the queue fetch.
     *
     * Both are the same server predicate, but only the contacts payload arrives with the chat list, so
     * deriving the badge from it means the chip can never say "7 pending" while a failed queue fetch
     * leaves the page looking empty. The page reads its rows from [pendingCards].
     */
    val pendingTotal: Int get() = contacts.sumOf { it.pending }

    /**
     * True once a `/api/v1/pending` fetch has actually answered THIS process (even with an empty
     * list). The queue page uses it to decide whether to keep retrying: the badge being 0 is not
     * proof the queue is empty, and on a cold start the badge can lag the page — so "no rows yet,
     * no successful fetch yet" is the retry signal, never the badge alone (A-279c).
     */
    @Volatile
    var pendingLoaded: Boolean = false
        private set

    /**
     * A `/api/v1/pending` fetch that actually answered this process marks the queue loaded (A-279c).
     * The setter stays private to [Link]; the fetch itself now lives in LinkPendingQueue.kt.
     */
    internal fun markPendingLoaded() { pendingLoaded = true }

    val typing = mutableStateMapOf<String, Boolean>()
    private val typingExpiry = mutableMapOf<String, Job>()

    fun isTyping(node: String, profile: String): Boolean = typing["$node/$profile"] == true

    private suspend fun markTyping(node: String, profile: String, active: Boolean) = onMain {
        val key = "$node/$profile"
        typingExpiry.remove(key)?.cancel()
        if (!active) {
            typing.remove(key)
            return@onMain
        }
        // Every map in this family is keyed by the PAIR (convKey). Writing `typing[profile]`
        // while `isTyping` reads `typing["node/profile"]` kept the indicator permanently false:
        // the bubble said nothing while the agent was clearly working (owner, 2026-10-27).
        typing[key] = true
        // The core refreshes every ~2s while a turn runs, so silence for longer than the TTL
        // means the turn ended (or the frame was lost). A stale "typing" is worse than none.
        typingExpiry[key] = scope.launch {
            delay(TYPING_TTL_MS)
            onMain { typing.remove(key) }
        }
    }

    private suspend fun clearTyping() = onMain {
        typingExpiry.values.forEach { it.cancel() }
        typingExpiry.clear()
        typing.clear()
    }

    // 草稿行的类型在 StreamDraft.kt（纯数据、可单测；Link.kt 有行数棘轮 tools/file-size-baseline.json，只许变小）。
    val streamDrafts = mutableStateMapOf<String, StreamDraft>()
    private val streamExpiry = mutableMapOf<String, Job>()

    private suspend fun applyStreamFrame(
        node: String, profile: String, anchor: String?, text: String, msgId: String? = null,
    ) = onMain {
        // Keyed by the PAIR: with a bare profile the draft of m1/default painted inside
        // node-1/default's chat — the crosstalk bug, in its typewriter form.
        val key = convKey(node, profile)
        streamExpiry.remove(key)?.cancel()
        if (text.isBlank()) {
            streamDrafts.remove(key)
            return@onMain
        }
        streamDrafts[key] = StreamDraft(anchor, text, System.currentTimeMillis(), msgId)
        // Self-destruct discipline of the typing family: the node flushes at most every ~0.8 s,
        // so silence past this ceiling means the turn died or the link dropped mid-stream. A
        // ghost bubble that never completes is worse than no bubble at all.
        streamExpiry[key] = scope.launch {
            delay(STREAM_SILENCE_MS)
            onMain {
                streamDrafts.remove(key)
                streamExpiry.remove(key)
            }
        }
    }

    /** The live draft replaced by its final row: same slot, zero movement — the real bubble takes over. */
    private suspend fun clearStreamDraft(node: String, profile: String) = onMain {
        val key = convKey(node, profile)
        streamExpiry.remove(key)?.cancel()
        streamDrafts.remove(key)
    }

    private suspend fun clearStreamDrafts() = onMain {
        streamExpiry.values.forEach { it.cancel() }
        streamExpiry.clear()
        streamDrafts.clear()
    }
    val state = mutableStateOf(LinkState.UNCONFIGURED)

    /**
     * 最近一次收到任何帧的时刻（毫秒）。给聊天页的兜底轮询判断"真的需要轮询吗"：
     * socket 还在稳定收帧时，10 秒一次的 catchUp 只是替网关白添一条查询。
     */
    @Volatile
    private var lastFrameAtMs: Long = 0L

    /** 距离上一次收到帧过了多久；0 表示还没收到过。 */
    fun socketSilentForMs(): Long =
        if (lastFrameAtMs == 0L) Long.MAX_VALUE else System.currentTimeMillis() - lastFrameAtMs
    /** The base URL in use right now — direct or tunnel. Shown in the UI so the path is visible. */
    val activeEndpoint = mutableStateOf("")
    /** True when the direct endpoint answered the probe and is the one in use. */
    val usingDirect = mutableStateOf(false)

    /** Wall clock of the last successful endpoint-list refresh (0 = never, in this process). */
    @Volatile private var endpointsReshAt = 0L

    /** Certificate pins in force for [activeEndpoint]; empty means the platform trust store. */
    private var activePin: List<String> = emptyList()
    /** Last transport-level failure text (English diagnostic; shown as-is). */
    val reason = mutableStateOf<String?>(null)

    /**
     * Highest seq seen per profile. Kept in Compose state (backed by [SecureStore]) so a contact
     * row can show/hide its unread badge the moment the chat is opened, without a reload.
     */
    val readMarks = androidx.compose.runtime.mutableStateMapOf<String, Long>()

    /**
     * One lock for every unread recomputation.
     *
     * `refreshUnreadCounts()` replaces the whole map (clear + putAll) while `refreshUnreadFor()`
     * writes one key. Running them concurrently made the slower, older snapshot win: three
     * arrivals painted no badge and a fourth painted a stale 1 (measured 2026-11-03).
     */
    private val unreadLock = Mutex()

    fun readSeqOf(node: String, profile: String, store: SecureStore): Long {
        val key = "$node/$profile"
        readMarks[key]?.let { return it }
        val stored = store.readSeq(key)
        readMarks[key] = stored
        return stored
    }

    /**
     * Delete a conversation for real (report P1-4: 删除会话).
     *
     * Server first: only when the gateway confirms the rows are gone does the local copy go too —
     * clearing locally on a failed request would look like a delete while the history stayed.
     */
    suspend fun deleteConversation(node: String, profile: String): Boolean {
        val client = api ?: return false
        val ok = runCatching { client.deleteConversation(node, profile) }.getOrDefault(false)
        if (ok) forgetConversation(node, profile)
        return ok
    }

    /**
     * Soft-delete one of my own messages (§13-① C).
     *
     * Server first: the gateway stamps `meta.deleted` and broadcasts it, so every device (and a
     * cold start) shows the same placeholder. The local row is stamped immediately so the bubble
     * does not wait for the round trip.
     */
    suspend fun deleteMessage(node: String, profile: String, msgId: String?, seq: Long): Boolean {
        if (msgId.isNullOrBlank()) return false
        val client = api ?: return false
        val ok = runCatching { client.deleteMessage(node, profile, msgId) }.getOrDefault(false)
        if (ok) markDeleted(node, profile, seq, msgId)
        return ok
    }

    /** Stamp `meta.deleted` onto one row in memory and in the cache. Idempotent. */
    suspend fun markDeleted(node: String, profile: String, seq: Long, msgId: String?) {
        var updated: Message? = null
        onMain {
            // histories is keyed by (node, profile) now; `histories[profile]` was always null, so
            // a withdraw never reached the row on screen (it only looked fixed after a refetch).
            val list = histories[convKey(node, profile)] ?: return@onMain
            val index = list.indexOfFirst { it.seq == seq || (msgId != null && it.msgId == msgId) }
            if (index < 0) return@onMain
            val row = list[index]
            if (row.deleted) return@onMain
            val meta = row.meta?.let { org.json.JSONObject(it.toString()) } ?: org.json.JSONObject()
            meta.put("deleted", true)
            val next = row.copy(meta = meta, text = "")
            list[index] = next
            updated = next
        }
        val row = updated ?: return
        appContext?.let { ctx ->
            withContext(Dispatchers.IO) {
                runCatching {
                    HermesDatabase.get(ctx).messageDao()
                        .upsertAll(listOf(cd.hermes.hermeslink.data.MessageMapper.toEntity(row)))
                }
            }
        }
    }

    /** Drop every local trace of one conversation: messages, cache, draft, unread, read cursor. */
    fun forgetConversation(node: String, profile: String) {
        scope.launch {
            appContext?.let { ctx ->
                withContext(Dispatchers.IO) {
                    runCatching { HermesDatabase.get(ctx).messageDao().clearConversation(node, profile) }
                    runCatching { HermesDatabase.get(ctx).draftDao().clear(node, profile) }
                }
            }
            onMain {
                // All three maps are keyed by the (node, profile) pair, never the profile alone
                // (#112): a bare-name remove deleted nothing, so a deleted chat's in-memory list,
                // unread badge and read cursor stayed in the process and came back on re-open.
                val key = chatKey(node, profile)
                histories.remove(key)?.clear()
                contacts.removeAll { it.profile == profile && (node.isBlank() || it.node == node) }
                unreadCounts.remove(key)
                readMarks.remove(key)
            }
        }
    }

    /**
     * v0.4 UI-1.3: tell the gateway "this device has these node messages". Fire-and-forget on
     * purpose — a failed ack must not block the chat; the next open re-acks the same range.
     */
    fun markDelivered(profile: String, node: String?, upToSeq: Long) {
        if (upToSeq <= 0L) return
        scope.launch { api?.reportDelivered(profile, node, upToSeq) }
    }

    fun markRead(node: String, profile: String, seq: Long, store: SecureStore) {
        val key = "$node/$profile"
        if (seq <= readSeqOf(node, profile, store)) return
        store.setReadSeq(key, seq)
        readMarks[key] = seq
        // Tell the server so the user's other devices clear the same badge. Fire-and-forget:
        // the local mark already did the UI work, and a failed report is re-sent with the next
        // read anyway (max-wins on the server).
        scope.launch { api?.reportRead(node, profile, seq) }
        // Reading the chat clears ITS counter now, not on the next list refresh (P0-4): recount
        // this one chat first (cheap, exact), then reconcile the rest. The global pass alone was
        // not enough — the row kept its badge until the list was rebuilt a second time.
        scope.launch { refreshUnreadFor(node, profile) }
        scope.launch { refreshUnreadCounts() }
    }

    /**
     * A read cursor from elsewhere: another device, or the contacts payload. Max-wins locally
     * just like on the server, so an out-of-order event cannot un-read a chat.
     */
    fun applyRemoteRead(node: String, profile: String, seq: Long, store: SecureStore) {
        val key = if (node.isBlank()) profile else "$node/$profile"
        if (seq <= readSeqOf(node, profile, store)) return
        store.setReadSeq(key, seq)
        readMarks[key] = seq
    }

    /**
     * One message list per CHAT, and a chat is (node, profile) — not profile alone. Keying by
     * profile made every node's `default` share a single list, so opening any conversation showed
     * whichever one had been seeded last (owner, 2026-10-27: "打开都是 node-3.default … 现在打开都是
     * node-1.default"). The key keeps the raw node id so a profile name can never alias another
     * node's chat.
     */
    // 拆分后跨文件访问（LinkHistory.kt 的历史装载/重同步要按 (node, profile) 删条目）。
    internal val histories = mutableMapOf<String, SnapshotStateList<Message>>()

    private fun convKey(node: String, profile: String): String = chatKey(node, profile)

    /** Every list belonging to [profile], for the few callers that only know the profile. */
    private fun listsFor(profile: String): List<SnapshotStateList<Message>> =
        histories.entries.filter { it.key.endsWith("/$profile") }.map { it.value }

    /** Raw TCP pipes multiplexed on this one socket (SSH terminals). Keyed by relay id. */
    private val relays = java.util.concurrent.ConcurrentHashMap<Int, MuxRelay>()
    private val nextRelayId = java.util.concurrent.atomic.AtomicInteger(1)

    /**
     * Open a relay pipe to an allow-listed `host:port` on the gateway.
     *
     * Returns null when the link is down — the caller surfaces that instead of opening a second
     * WebSocket (a second concurrent socket through the tunnel proved unreliable on device).
     */
    fun openRelay(target: String): MuxRelay? {
        val sock = socket ?: return null
        val id = nextRelayId.getAndIncrement()
        val relay = MuxRelay(id) { frame -> sock.send(frame) }
        relays[id] = relay
        val sent = sock.send("{\"op\":\"relay.open\",\"id\":$id,\"target\":\"$target\"}")
        if (!sent) {
            relays.remove(id)
            return null
        }
        Log.i(TAG, "relay open requested #$id -> $target")
        return relay
    }

    private fun closeAllRelays(reason: String) {
        if (relays.isEmpty()) return
        Log.i(TAG, "closing ${relays.size} relay pipe(s): $reason")
        relays.values.forEach { it.markClosed() }
        relays.clear()
    }
    internal val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null
    private var socket: GatewaySocket? = null
    // 拆分后跨文件访问（LinkMiniApps.kt 等第一刀切出去的块要读它）。
    internal var api: GatewayApi? = null
    /** The user-configured gateway base (== store.server), unchanged by the direct probe. */
    private var configuredServer: String = ""
    private var configuredToken: String = ""
    /** The endpoint actually in use — tunnel base, or the direct address once the probe wins. */
    internal var server: String = ""
    private var token: String = ""
    /** This install's device identity, captured with the rest of the config in [start]. */
    private var deviceId: String = ""
    private var deviceSecret: String = ""
    /** Lazily built on first UI access; the App holds Context through [initOutbox]. */
    private var outbox: OutboxManager? = null

    /** 应用上下文（[holdAppContext]/[initOutbox] 之后可用）——诊断发送在 LinkDiagnostics.kt。 */
    internal fun appCtxOrNull(): Context? = appContext

    /** 网关注明的维护 agent（空串 = 未声明）——诊断发送在 LinkDiagnostics.kt。 */
    internal fun maintenanceNodeOrBlank(): String =
        appContext?.let { secureStore(it).maintenanceNode }.orEmpty()

    /** 记住网关注明的维护 agent（诊断只发给它，见 LinkRules.diagnosticsTarget）。 */
    internal fun rememberMaintenanceNode(node: String) {
        if (node.isBlank()) return
        appContext?.let { secureStore(it).maintenanceNode = node }
    }

    /**
     * 记住网关注明的收藏夹会话坐标（`/api/v1/manifest` 的 `favorites`）。落盘一次，之后冷启动
     * 第一帧即可判身份，不必等 `/api/v1/contacts` 的异步到达（A-502）。
     */
    internal fun rememberFavoritesSession(node: String, profile: String, title: String) {
        if (node.isBlank() || profile.isBlank()) return
        appContext?.let { safeStore ->
            val s = secureStore(safeStore)
            if (s.favoritesNode == node && s.favoritesProfile == profile && s.favoritesTitle == title) return
            s.favoritesNode = node
            s.favoritesProfile = profile
            s.favoritesTitle = title
        }
    }

    /**
     * 这条 (node, profile) 是不是网关注明的收藏夹会话？读**存档**（同步），所以冷启动第一帧就能答。
     *
     * A-502 的根因：收藏夹身份原本只由 `Link.contacts`（异步 REST）给，界面先渲染 → 约 1.5s 内把
     * 收藏夹当普通会话画上模型浮层 + 合成 node id。存档补上这个空窗。
     */
    internal fun isFavoritesSession(node: String, profile: String): Boolean {
        if (node.isBlank() || profile.isBlank()) return false
        val s = appContext?.let { secureStore(it) } ?: return false
        return s.favoritesNode == node && s.favoritesProfile == profile
    }

    /** 收藏夹的标题（网关声明，如「收藏夹」）；未知返回空串，调用方自己兜底。 */
    internal fun favoritesTitleOrBlank(node: String, profile: String): String =
        if (isFavoritesSession(node, profile)) {
            appContext?.let { secureStore(it).favoritesTitle }.orEmpty()
        } else ""

    /** [initOutbox] 之后可读；「发送队列」页直接用它。 */
    internal fun outboxOrNull(): OutboxManager? = outbox
    /** Saved when [initOutbox] runs, so draft reads can locate the DB without a Compose Context. */
    @Volatile private var appContext: Context? = null

    /**
     * Hold the application context from process start.
     *
     * [appContext] used to be set by initOutbox, i.e. only once a login had happened. Anything that
     * touched media earlier — Coil restoring a chat at cold start is the real case — found it null
     * and fell back to a stored, expired media URL (measured: four 403s in a row, no re-sign).
     */
    internal fun holdAppContext(ctx: Context) {
        if (appContext == null) appContext = ctx.applicationContext
    }

    internal suspend fun onMain(block: () -> Unit) = withContext(Dispatchers.Main) { block() }

    /** The message list for a chat; created on the main thread so its snapshot is valid. */
    /**
     * 用户主动丢弃一条待决（不是超时，也不是答复节点）。
     *
     * 与 [resolveChoice] 的区别：那条是要把用户的答复送回节点；这条只是"这张卡我不要了"，
     * 节点那边早已不在了（几小时前的选模型卡），所以不尝试送达。
     */
    suspend fun dismissPending(seq: Long) {
        try {
            apiOrThrow().dismissPending(seq)
            OpFailures.clear(OpFailures.QUEUE_DISMISS)
        } catch (e: Exception) {
            // 非链路失败：内联在队列页，不进 reason（A-272）。
            OpFailures.note(OpFailures.QUEUE_DISMISS, e.message ?: "dismiss failed")
        }
        refreshPending()
    }

    suspend fun messagesFor(node: String, profile: String): SnapshotStateList<Message> =
        withContext(Dispatchers.Main) {
            histories.getOrPut(convKey(node, profile)) { mutableStateListOf() }
        }

    /**
     * Start (or restart) the link. Safe to call on every activity create.
     *
     * `@Synchronized` because the callers span threads: `ContactsScreen` calls it on the main
     * dispatcher while `ChatLinkService` calls it from its own IO coroutine. The guard below is
     * "read `job`, then assign `job`" — not atomic — so two concurrent calls both saw `job == null`
     * and both launched `runLink`, leaving ONE orphan socket that `stop()` never cancels and that
     * keeps re-dialling. Measured in the 2026-11-16 `device_queue_nav` reproduction: one cold start
     * logged `dialing … (attempt 1)` twice from two threads and then a run of
     * `closed 4409 superseded by a newer connection`. One install, one socket is invariant 1
     * (see [ChatLinkService]); this makes it hold across threads.
     */
    @Synchronized
    fun start(store: SecureStore, force: Boolean = false) {
        if (!store.isConfigured) {
            state.value = LinkState.UNCONFIGURED
            return
        }
        // Guard on the CONFIGURED server/token, not the live endpoint. `server` drifts to the
        // direct address once the probe wins, so comparing it against store.server (the tunnel
        // base) mismatches on every re-navigation and restarts the link — a one-frame OFFLINE
        // ("已断开——正在重试") flash on returning from a chat. The configured pair is stable.
        if (job != null && !force && configuredServer == store.server && configuredToken == store.authToken) return
        stop()
        configuredServer = store.server
        // The credential, not the raw shared token: with device credentials present every REST
        // call and the socket identify *this* device. A restart triggered by pairing therefore
        // compares the new device credential, not the unchanged shared token.
        configuredToken = store.authToken
        server = store.server
        token = store.authToken
        deviceId = store.deviceId
        deviceSecret = store.deviceSecret
        // Direct endpoint wins when it answers: the tunnel may egress overseas (measured 3-20 s
        // per request) while the direct address answers in ~20 ms. The probe is short so a dead
        // direct address costs one round trip, not a stall.
        activeEndpoint.value = server
        job = scope.launch {
            // List from the cache before the first dial: if the network is down this is the only
            // way into a conversation whose messages are already on disk.
            seedContactsFromCache()
            // Cold start must not wait for a network probe. The last known good address from the
            // previous run is dialled immediately; re-probing four candidates before the first dial
            // cost 1–2 s (measured: 3519 ms against the 2500 ms budget in
            // `device_cold_start_long_chat`). The pick happens in the background and applies to the
            // NEXT start — a live socket is never moved under the user.
            val cached = store.lastEndpoint.trim().trimEnd('/')
            if (cached.isNotBlank()) {
                server = cached
                usingDirect.value = cached != store.server.trimEnd('/')
                activePin = if (usingDirect.value) directPinsOr(store) else emptyList()
                Log.i(TAG, "endpoint cached: $cached (direct=${usingDirect.value})")
            } else {
                // First run on this install: there is nothing to reuse, so the probe is the only way
                // to know where to dial.
                chooseEndpointNow(store)
            }
            activeEndpoint.value = server
            api = GatewayApi(server, token, pins = activePin)
            // Re-pick in the background for the next start — but only after the first screen has had
            // a chance to paint. Doing it immediately put a refresh plus four parallel probes on the
            // same CPU and network the cold start needed (measured: 2508 ms against a 2500 ms budget
            // even with the dial itself cached).
            launch {
                delay(8_000)
                runCatching { repickForNextStart(store) }
            }
            // #258: presence 推送只作加速；前台周期拉 contacts 与缓存对齐，丢帧不会让灯永久失真。
            launch { presenceFallbackLoop() }
            runLink()
        }
    }

    /**
     * #258 — 前台 presence 兜底：每 [PRESENCE_FALLBACK_INTERVAL_MS] 强制拉一次 `/api/v1/contacts`。
     *
     * presence 帧丢了不该让某个节点的灯永久失真（半开隧道、重连窗口、广播时 App 恰好不在线），
     * 所以拉取才是真源、推送只是加速。失败必须能继续下一轮：一次 REST 失败若直接退出循环，状态就
     * 又只剩 presence 一条路 —— 用 runCatching 吞掉异常后 continue（循环条件恒为真）。
     * 只在 [appVisible]（前台）时拉，后台不白耗电：由 MainActivity 的 onStart/onStop 维护。
     */
    private suspend fun presenceFallbackLoop() {
        while (true) {
            delay(PRESENCE_FALLBACK_INTERVAL_MS)
            if (!appVisible) continue
            // force=true 顶开 30s 的 TTL 门，确保 presence=false 真能落下来（#258 的核心）。
            runCatching { refreshContacts(force = true) }
                .onFailure { Log.w(TAG, "presence fallback pull failed: ${it.message}") }
        }
    }

    /**
     * #174 — 配对屏在凭据落盘后调用：纯函数 [pairingLink] 决定重拨还是「已在跑、别开第二条」。
     * `linkActive` 用 `job?.isActive`（不是 `job != null`）——runLink 自行 return 时 job 引用仍在，
     * 只看非空会把已结束的链路当成还在跑而漏掉重拨。
     */
    fun connectAfterPairing(store: SecureStore) {
        val changed = configuredServer != store.server || configuredToken != store.authToken
        when (pairingLink(store.isConfigured, changed, job?.isActive == true)) {
            PairingLink.UNCONFIGURED -> state.value = LinkState.UNCONFIGURED
            PairingLink.ALREADY_UP ->
                Log.i(TAG, "pairing: link already active; not opening a second socket")
            PairingLink.DIAL_NOW -> start(store, force = changed)
        }
    }

    /** Counterpart of [start]'s lock: `start()` calls this, so the pair must be mutually exclusive. */
    @Synchronized
    fun stop() {
        generation++
        job?.cancel()
        job = null
        socket?.close()
        socket = null
        scope.launch { clearTyping() }
        scope.launch { clearStreamDrafts() }
        scope.launch { onMain { state.value = LinkState.OFFLINE } }
    }

    /**
     * Bumped when a device is signed out anywhere (gateway `device.revoked`). Settings -> 设备
     * re-reads on change instead of waiting for the user to leave and come back.
     */
    val devicesRevision = mutableStateOf(0)

    /** Settings -> 设备. Reuses the live client so endpoint and pin match the socket. */
    suspend fun devices(): Result<Pair<Int, List<DeviceRow>>> = withContext(Dispatchers.IO) {
        runCatching {
            val client = api ?: GatewayApi(server, token, pins = activePin).also { api = it }
            client.devices()
        }
    }

    suspend fun revokeDevice(deviceId: String): Result<Boolean> = withContext(Dispatchers.IO) {
        runCatching {
            val client = api ?: throw GatewayException("link not configured")
            client.revokeDevice(deviceId)
        }
    }

    private var retryAttempt = 0
    /** Handshake timeouts in a row; reset by a successful hello.ack (thresholds in EndpointPolicy). */
    private var consecutiveHandshakeTimeouts = 0
    /** Wall clocks of recent link ends, newest last (pruned by [EndpointPolicy.linkEndsInWindow]). */
    private val recentLinkEnds = mutableListOf<Long>()
    /**
     * 每次 `stop()` 自增。`runLink` 的每一轮在发 hello 前比对它 —— 被取消的旧协程可能正卡在
     * TLS 握手里，取消要等到下一个挂起点才生效，于是它会照样把 hello 发出去：网关日志里
     * 同一 `client_id` 0.5 秒内两条 hello（一条 `since_seq=58235`、一条 `since_seq=0`），
     * 后者整段重放 50 条 × 65 个会话 —— 用户看到的就是「聊天窗在狂刷」。
     */
    @Volatile private var generation: Int = 0

    /**
     * Highest message seq this process already holds, sent as `since_seq` on every (re)connect.
     *
     * It used to be a hard-coded 0, so every reconnect asked for "the newest 200" and nothing
     * older could ever come back — a gap wider than one page was permanently invisible.
     *
     * Derived from the per-(node, profile) Room cursors at hello time (see [runLink]): `seq` is
     * one gateway-wide sequence and the wire carries a single `since_seq`, so the mark is the
     * highest per-chat cursor across the subscribed pairs — NOT a per-profile map that the
     * protocol has no field for. Advanced on every merge, so it always covers what we hold.
     */
    @Volatile internal var lastSeenSeq: Long = 0
    /**
     * The chat currently on screen. A reply to the chat the user is reading needs no
     * notification — the bubble is already there (report P0-1).
     */
    @Volatile var openProfile: String? = null

    /** The node of the chat on screen. `openProfile` alone suppressed notifications for every
     *  node's same-named chat (owner, 2026-10-27). */
    @Volatile var openNode: String? = null

    /**
     * Is the App on screen at all (either screen, not just that chat)?
     *
     * A message for a chat the user is NOT reading still got a HIGH-importance heads-up, and a
     * heads-up is a window of its own: it covered the chat list and swallowed a tap meant for a row
     * (measured on the emulator 2026-10-26 — the tap landed in the banner's inline Reply, the shade
     * and its IME took focus, and every later screen dump was SystemUI's). The list already updates
     * live over the same socket, so a notification about a screen the user is looking at adds nothing;
     * backgrounded behaviour (banner, shade entry, direct reply) is unchanged.
     */
    @Volatile var appVisible: Boolean = false

    /**
     * The last chat the user had open, kept after they navigate away.
     *
     * `openProfile` is cleared on leaving a chat (the notification suppressor needs it to mean "right
     * now"), but a diagnostics message is sent from Settings — so keying delivery on `openProfile`
     * always fell through to `default` and a bug report about one chat arrived in another (measured:
     * a report about a probe chat landed in the owner's default conversation).
     */
    @Volatile var lastChatProfile: String? = null

    /** 与 [lastChatProfile] 成对：只按 profile 找收件人会在多节点同名时串台（见 LinkRules.diagnosticsTarget）。 */
    @Volatile var lastChatNode: String? = null
    /**
     * Server clock minus device clock (ms), learned from `hello.ack.server_time`. Tap times are
     * converted with it so ordering is stable even when the phone's clock drifts (§9-2).
     */
    @Volatile var serverTimeOffsetMs: Long = 0
        private set

    /**
     * Re-learn the clock from any response that carries the server's time.
     *
     * Called from `hello.ack` and from every history page: a single reading at connect is not
     * enough, because a phone whose clock is corrected later (NTP, timezone change, manual fix)
     * keeps the stale offset — and then its own pending bubble sorts past the reply to it
     * (owner: `/restart` rendered above the "Restarting gateway" answer).
     */
    fun learnServerTime(serverNowMs: Long) {
        if (serverNowMs <= 0) return
        val offset = serverNowMs - System.currentTimeMillis()
        // A bogus reading (captive-portal page, clock set to 1970) must not poison ordering.
        if (kotlin.math.abs(offset) < 86_400_000L) serverTimeOffsetMs = offset
    }
    /** When the last successful contacts reconciliation landed (TTL gate, §8-④). */
    @Volatile private var contactsFetchedAtMs: Long = 0

    /**
     * #258 — 每个节点最近一次收到 presence 帧的时刻（毫秒）。
     *
     * 用来判断一份 REST 兜底快照是不是比"请求飞行途中收到的" presence 旧：presence 在有序
     * WebSocket 上按网关广播顺序到达，请求之后到的就是更新的，快照不许覆盖它（F5）。
     * 读写在 socket 读线程与刷新协程之间跨线程，用 ConcurrentHashMap。
     */
    private val presenceAtByNode = java.util.concurrent.ConcurrentHashMap<String, Long>()

    /** Parsed, not substring-matched: see the watchdog comment in [runLink]. */
    private fun isHelloAck(frame: String): Boolean =
        runCatching { JSONObject(frame).optString("op") == "hello.ack" }.getOrDefault(false)

    /** Is [base] answering /healthz right now? Cheap enough to run before every dial. */
    /** probeDirect, not probe: the two-String JVM signature is taken by the settings-screen
     *  probe(serverUrl, appToken) — same-name overloads clash on the JVM (compile-verified). */
    /**
     * The addresses worth probing, most preferred first: the address a human typed in Settings (a
     * deliberate choice, so it goes first), then the list the server handed over.
     */
    /** The pins to dial a direct endpoint with: the gateway's broadcast set, else the built-in default. */
    internal fun directPinsOr(store: SecureStore): List<String> =
        store.directPins.ifEmpty { listOf(PinnedTls.DEFAULT_PIN) }

    private fun candidateEndpoints(store: SecureStore): List<String> {
        val manual = store.directServer.trim().trimEnd('/')
        val list = buildList {
            if (manual.isNotBlank()) add(manual)
            addAll(store.directServers)
            add(store.server.trimEnd('/'))
        }
        return list.filter { it.isNotBlank() }.distinct()
    }

    /**
     * Probe every candidate now and adopt the winner — only for a first run, where nothing has been
     * dialled before. Blocking on purpose: without a cache there is no address to start from.
     */
    private suspend fun chooseEndpointNow(store: SecureStore) {
        refreshEndpoints(store)
        val chosen = pickEndpoint(store)
        if (chosen == null) {
            usingDirect.value = false
            server = store.server.trimEnd('/')
            activePin = emptyList()
            Log.i(TAG, "no endpoint answered, falling back to the tunnel")
        } else {
            server = chosen
            usingDirect.value = chosen != store.server.trimEnd('/')
            activePin = if (usingDirect.value) directPinsOr(store) else emptyList()
            store.lastEndpoint = chosen
            Log.i(TAG, "endpoint chosen: $chosen (direct=${usingDirect.value})")
        }
    }

    /**
     * The background half: refresh the list and re-pick, for the next start.
     *
     * Runs on its own coroutine so the first paint never waits for it. It does not touch `server`,
     * `api` or the socket — moving a live connection under the user is worse than a slightly worse
     * path for one session.
     */
    private suspend fun repickForNextStart(store: SecureStore) {
        runCatching { refreshEndpoints(store) }
        // Probing costs four TLS handshakes. Doing that every 8 s after every start was measurable in
        // the gates: a history fetch right after a deep-link open raced the probe burst and the first
        // row appeared too late (`device_client_at_order`: "seed line not visible after deep-link
        // open"). So only look for a better address when there is a reason to — the cached one is
        // gone from the server's list, or we never had one.
        val cached = store.lastEndpoint.trim().trimEnd('/')
        val tunnel = store.server.trimEnd('/')
        val listed = store.directServers + tunnel
        // A still-advertised direct address is worth keeping without a probe; a still-advertised
        // tunnel is not a decision while a direct address exists (2026-11-10: staging advertised a
        // direct endpoint and every start still logged `endpoint kept` on the tunnel).
        if (!EndpointPolicy.shouldProbeForNextStart(cached, listed, tunnel, store.directServers)) {
            Log.i(TAG, "endpoint kept: $cached (still advertised)")
            return
        }
        val chosen = runCatching { pickEndpoint(store, cached) }.getOrNull() ?: return
        if (chosen != cached) {
            store.lastEndpoint = chosen
            Log.i(TAG, "endpoint for next start: $chosen")
        }
    }

    /** Measure every candidate in parallel and take the fastest within the preference margin. */
    private suspend fun pickEndpoint(store: SecureStore, fallback: String = ""): String? {
        val pins = directPinsOr(store).toSet()
        val candidates = candidateEndpoints(store)
        val probes = coroutineScope {
            candidates.map { base ->
                async { base to probeDirectMs(base, if (base == store.server.trimEnd('/')) emptySet() else pins) }
            }.awaitAll()
        }
        probes.forEach { (base, ms) ->
            Log.i(TAG, "endpoint probe: $base ${ms?.let { "${it}ms" } ?: "unreachable"}")
        }
        return EndpointPolicy.chooseNext(fallback, probes)
    }

    /**
     * Ask the gateway what it can be reached on and persist the answer.
     *
     * Silent on failure by design: the addresses we already have still describe a reachable gateway,
     * and a failed refresh must never stop a reconnect. `EndpointPolicy.mergeDirectList` decides
     * whether anything actually moved, so an unchanged list costs no write.
     */
    private suspend fun refreshEndpoints(store: SecureStore) {
        val now = System.currentTimeMillis()
        if (now - endpointsReshAt < ENDPOINTS_TTL_MS) return
        endpointsReshAt = now
        val fresh = runCatching { GatewayApi(store.server, store.authToken).endpoints() }.getOrNull()
            ?: run { Log.i(TAG, "endpoint list refresh failed (keeping the stored one)"); return }
        EndpointPolicy.mergeDirectList(store.directServers, fresh.first, authoritative = true)?.let { merged ->
            store.directServers = merged
            Log.i(TAG, "endpoints refreshed: ${merged.joinToString(",")}")
        }
        val pins = fresh.second
        if (pins.isNotEmpty() && pins != store.directPins) {
            // A rotated certificate is a normal operation; without this the probe would keep using
            // the old pin and call a healthy direct endpoint unreachable forever. The gateway may
            // broadcast a SET (cert_pins: CA leaf + self-signed during rotation) — store all of it.
            store.directPins = pins
            Log.i(TAG, "cert pins updated from the gateway (${pins.size})")
        }
    }

    /** Probe with a measured round trip: null = unreachable, otherwise milliseconds. */
    private suspend fun probeDirectMs(base: String, pins: Collection<String> = listOf(PinnedTls.DEFAULT_PIN)): Long? =
        withContext(Dispatchers.IO) {
            val url = base.trimEnd('/') + "/healthz"
            val started = System.nanoTime()
            try {
                val client = PinnedTls.client(Http.rest(), pins).newBuilder()
                    .connectTimeout(1_500, java.util.concurrent.TimeUnit.MILLISECONDS)
                    .readTimeout(1_500, java.util.concurrent.TimeUnit.MILLISECONDS)
                    .build()
                val ok = client.newCall(okhttp3.Request.Builder().url(url).build()).execute().use { it.isSuccessful }
                if (ok) (System.nanoTime() - started) / 1_000_000 else null
            } catch (e: Exception) {
                Log.i(TAG, "probe failed for $url: ${e.message}")
                null
            }
        }

    private suspend fun probeDirect(base: String, pins: Collection<String> = listOf(PinnedTls.DEFAULT_PIN)): Boolean = withContext(Dispatchers.IO) {
        val url = base.trimEnd('/') + "/healthz"
        try {
            // The probe must use the SAME pins as the socket it is predicting: a rotated pin
            // stored in settings made the probe pass (default pin) while every dial failed
            // (stored pin) — the app then looped "direct unreachable" forever (measured).
            val client = PinnedTls.client(Http.rest(), pins).newBuilder()
                .connectTimeout(1_500, java.util.concurrent.TimeUnit.MILLISECONDS)
                .readTimeout(1_500, java.util.concurrent.TimeUnit.MILLISECONDS)
                .build()
            client.newCall(okhttp3.Request.Builder().url(url).build()).execute().use { it.isSuccessful }
        } catch (e: Exception) {
            Log.i(TAG, "probe failed for $url: ${e.message}")
            false
        }
    }

    /**
     * The socket's subscription set is fixed at hello time, so a chat that appears LATER (a node
     * comes online, a profile is published) stayed silent until the next reconnect: messages,
     * typing and receipts were all dropped by the gateway's pair filter. Push a new `subscribe`
     * frame whenever the contact pairs change — a probe chat's receipt frame was invisible for
     * exactly this reason (2026-10-27).
     */
    @Volatile private var subscribedPairs: Set<Pair<String, String>> = emptySet()

    /**
     * 打开着的会话额外订阅的 (node, profile)。
     *
     * 为什么需要：订阅表过去只由 `contacts` 派生，而联系人 15 秒才刷一次。从通知/深链直接进一个
     * **新节点的会话**时，这一对还不在 contacts 里 → 没订阅 → live 帧一条都不来，
     * 只有进会话时那次 REST 拉到的历史。表现是"打开着会话，对方发的消息不出现"
     * （2026-11-02 实测：探针在深链打开的会话里连发 10 条，界面 visible=[]，而库里 10/10）。
     * 会话在屏幕上就该订阅它自己那一对，不依赖联系人刷新。
     */
    private val extraPairs = java.util.Collections.synchronizedSet(mutableSetOf<Pair<String, String>>())

    /** 会话打开时调用：确保这一对在订阅里（幂等）。 */
    suspend fun ensureSubscribed(node: String, profile: String) {
        if (node.isBlank() || profile.isBlank()) return
        val pair = node to profile
        if (!extraPairs.add(pair)) return
        runCatching { pushSubscriptions(force = true) }
    }

    private suspend fun pairSnapshot(): Set<Pair<String, String>> =
        withContext(Dispatchers.Main) {
            subscriptionPairs(contacts.map { it.node to it.profile }, extraPairs.toList()).toSet()
        }

    /** One `subscribe` frame for a (bounded) list of pairs. See [chunkSubscriptions]. */
    private fun subscribeFrameJson(pairs: List<Pair<String, String>>): String =
        JSONObject().put("op", "subscribe").put("profiles", org.json.JSONArray().apply {
            pairs.forEach { (n, p) -> put(JSONObject().put("node", n).put("profile", p)) }
        }).toString()

    private suspend fun pushSubscriptions(force: Boolean = false) {
        val ws = socket ?: return
        val pairs = pairSnapshot()
        if (!shouldPushSubscriptions(pairs, subscribedPairs, force)) return
        // Chunk: one frame carrying every pair overflows the gateway's `/app` MAX_TEXT_LEN and the
        // socket is closed 1009 "message too big" — with 1752 contacts the app then loops
        // `closed 1009` and never delivers a message (device_client_at_order, M-812). Send the
        // bounded chunks in order; only record the push once every chunk is on its way.
        val chunks = chunkSubscriptions(pairs.toList())
        // Record the push only once the frame is actually on its way. `subscribedPairs` is the
        // short-circuit's memory: if a send fails but we still record it, the next refresh sees
        // `pairs == subscribedPairs` and skips — the new pair stays deaf forever (T-8).
        val sent = runCatching { chunks.all { ws.send(subscribeFrameJson(it)) } }.getOrDefault(false)
        if (sent) {
            subscribedPairs = pairs
            onMain { subscriptionRevision.value = subscriptionRevision.value + 1 }
            DebugLog.add("subscribe", "push n=${pairs.size}")
        } else {
            DebugLog.add("subscribe", "push FAILED n=${pairs.size}: ${ws.lastReason ?: "socket not ready"}")
            Log.w(TAG, "subscribe update failed (${pairs.size} pairs): ${ws.lastReason ?: "socket not ready"}")
        }
    }

    /**
     * Ask the node for the current model of one chat (`runtime.get` → `op=runtime`, issue #21).
     *
     * Fire-and-forget on purpose: the answer arrives asynchronously as a `runtime` frame and lands
     * in [runtimeModels]. A dropped request (socket not linked yet) is fine — the screen that needs
     * it re-asks on entry, and a model switch pushes the answer even without a request.
     */
    suspend fun requestRuntime(node: String, profile: String) {
        val ws = socket ?: return
        if (node.isBlank() || profile.isBlank()) return
        val frame = JSONObject().put("op", "runtime.get").put("node", node).put("profile", profile)
        runCatching { ws.send(frame.toString()) }
            .onFailure { Log.w(TAG, "runtime.get failed: ${it.message}") }
    }

    private suspend fun runLink() {
        while (true) {
            // 这一轮属于哪个代际：被 stop() 取消后即便还活到发 hello 的那一行，也必须闭嘴。
            val myGeneration = generation
            if (myGeneration != generation) return
            onMain { state.value = LinkState.CONNECTING }
            Log.i(TAG, "dialing $server (attempt ${retryAttempt + 1})")
            // The socket takes the same pin SET the probe just validated, flattened to the
            // comma-separated string form (PinnedTls splits it back into the set).
            val ws = GatewaySocket(server, token, activePin.joinToString(","), deviceId = deviceId, deviceSecret = deviceSecret)
            socket = ws
            var handshakeAcked = false
            try {
                ws.connect()
                // 这一轮已经被 stop() 取消了吗？（实测同一 client_id 一分钟内开了三条 socket：
                // a625b4 / e797b6 / f9bd24，帧发给了其中一条没人读的连接 → "消息不上屏"。）
                if (myGeneration != generation) {
                    Log.i(TAG, "link stopped while connecting; dropping this socket (gen=$myGeneration)")
                    return
                }
                // Remember what actually worked: this is what makes the next start a single dial
                // instead of a four-candidate probe.
                appContext?.let { ctx -> secureStore(ctx).lastEndpoint = server }
                // One link carries every contact, and since gateway PR-2 the subscription key is
                // the (node, profile) PAIR, not the profile name: every node publishes a `default`,
                // and a bare-name (or empty) subscribe means NOTHING, never "everything".
                // `contacts` is a SnapshotStateList — snapshot it on the main thread.
                //
                // The set MUST be `pairSnapshot()`'s set (contacts + the open chat's `extraPairs`),
                // not contacts alone: a chat opened by deep link / notification lives in
                // `extraPairs` until the 15s contact refresh catches up. Leaving it out of the
                // hello meant the socket was linked but NOT subscribed to that chat, so the node's
                // `runtime` model (and live messages) were filtered out by the (node, profile)
                // fan-out rule and the badge read Unknown until a later `subscribe` landed
                // (device_model_badge, A-285). Same set, one source.
                suspend fun snapshotSubscriptions(): List<Pair<String, String>> =
                    withContext(Dispatchers.Main) {
                        subscriptionPairs(contacts.map { it.node to it.profile }, extraPairs.toList())
                    }
                var subscriptions = snapshotSubscriptions()
                if (subscriptions.isEmpty()) {
                    // Fresh install (no Room cache yet): the first hello would otherwise carry
                    // zero pairs and the socket would stay deaf until the next reconnect. One
                    // REST reconciliation upfront makes the very first hello complete.
                    runCatching { refreshContacts(force = true) }
                    subscriptions = snapshotSubscriptions()
                }
                if (lastSeenSeq == 0L) {
                    lastSeenSeq = withContext(Dispatchers.IO) {
                        val dao = appContext?.let { HermesDatabase.get(it).messageDao() }
                            ?: return@withContext 0L
                        // Per-(node, profile) cursor (crosstalk PR-3): `seq` is gateway-global, so
                        // the highest per-chat cursor across the subscribed pairs IS the reconnect
                        // mark. The wire still carries ONE since_seq — the gateway replays each
                        // subscribed pair filtered by it — so a per-chat map cannot be sent; the
                        // Room max per pair is the honest source of it.
                        subscriptions.maxOfOrNull { (n, p) -> dao.maxSeqOf(n, p) } ?: 0L
                    }
                }
                subscribedPairs = subscriptions.toSet()
                onMain { subscriptionRevision.value = subscriptionRevision.value + 1 }
                // 出站帧走 protocol/ 的生成类型（契约在 protocol/protocol.json）。
                // 手拼 JSONObject 时漏一个字段不会报错，只会在某一端默默不生效 —— macOS 端就
                // 在 raw string 上栽过一次（since_seq 恒为 0，重连不回放历史）。
                // A hello carrying every pair overflows the gateway's `/app` MAX_TEXT_LEN and the
                // socket is closed 1009, then re-sent (same size) forever — a permanently deaf
                // link whenever the gateway has many chats (device_client_at_order, M-812). Put
                // the first bounded chunk in the hello and subscribe the rest as follow-up
                // chunks; both are queued pre-auth and flushed in order once `auth.ok` lands.
                val chunks = chunkSubscriptions(subscriptions)
                val hello = Proto.HelloApp(
                    op = Proto.OP_HELLO,
                    client_id = appContext?.let { secureStore(it).clientId } ?: "",
                    // Which build is running, so "did the update actually install?" becomes a
                    // server-side reading (`/healthz` clients[].version) instead of asking the
                    // owner to read the Settings footer.
                    app_version = BuildConfig.VERSION_NAME,
                    app_build = BuildConfig.VERSION_CODE,
                    // Display-only, for Settings -> 设备. The gateway never uses these to decide
                    // who this is; the credential does that.
                    platform = "android",
                    model = android.os.Build.MODEL ?: "",
                    device_name = android.os.Build.DEVICE ?: "",
                    os_version = "Android " + android.os.Build.VERSION.RELEASE,
                    profiles = (chunks.firstOrNull() ?: emptyList())
                        .map { (n, p) -> Proto.ProfileSubscription(n, p) },
                    since_seq = lastSeenSeq,
                )
                if (myGeneration != generation) {
                    Log.i(TAG, "link stopped while dialing; dropping hello (gen=$myGeneration)")
                    return
                }
                ws.send(JSONObject(hello.toWire()).toString())
                chunks.drop(1).forEach { ws.send(subscribeFrameJson(it)) }
                // Handshake watchdog: a socket can stall in the TLS/HTTP upgrade and neither
                // open nor fail, which used to leave the UI on "connecting" forever. If no
                // hello.ack arrives in time, close and retry.
                val gotAck = booleanArrayOf(false)
                // A tunnel can stop delivering without ever closing the socket (no FIN, no error):
                // the app then sits "online" forever and no message arrives — exactly the state the
                // owner hit. Nothing in the client noticed silence, so add an application-level
                // keepalive: ping every 20s and force a reconnect if nothing comes back for 50s.
                val lastInboundAt = longArrayOf(System.currentTimeMillis())
                coroutineScope {
                    val keepalive = launch {
                        while (isActive) {
                            delay(KEEPALIVE_INTERVAL_MS)
                            val silentFor = System.currentTimeMillis() - lastInboundAt[0]
                            if (silentFor > KEEPALIVE_TIMEOUT_MS) {
                                Log.w(TAG, "socket silent for ${silentFor}ms; forcing a reconnect")
                                Diagnostics.socketSilent(silentFor)
                                ws.noteReason("keepalive timeout: nothing received for ${silentFor}ms")
                                ws.close()
                                break
                            }
                            // 发出时刻由 Metrics 记：pong 回来算一次真实往返，喂维护页的连通性热力图。
                            // 只有真的发出去了才记时刻 —— 没发出去却记，会让"从没连上"看起来像"往返很长"。
                            runCatching { if (ws.send("""{"op":"ping"}""")) Metrics.pingSent() }
                        }
                    }
                    val watchdog = launch {
                        delay(HANDSHAKE_TIMEOUT_MS)
                        if (!gotAck[0]) {
                            Log.w(TAG, "no hello.ack within ${HANDSHAKE_TIMEOUT_MS}ms; dropping socket")
                            ws.noteReason("handshake timeout: no hello.ack in ${HANDSHAKE_TIMEOUT_MS}ms")
                            ws.close()
                        }
                    }
                    try {
                        // Ends as soon as the socket dies (inbound closed) — the watchdog is
                        // cancelled then, so a fast failure retries in ~1s, not after 12s.
                        for (frame in ws.inbound) {
                            if (myGeneration != generation) {
                                // coroutineScope 的 lambda 里不能非局部 return，用 close + break 收尾；
                                // 外层 while 顶部的代际检查会让这一轮直接退出。
                                Log.i(TAG, "link stopped; leaving the read loop (gen=$myGeneration)")
                                runCatching { ws.close() }
                                break
                            }
                            // Match the parsed op, not the raw text: an agent reply that merely
                            // mentions "hello.ack" (it is a plausible thing to ask about) used
                            // to satisfy the watchdog and leave a stalled socket looking fine.
                            lastInboundAt[0] = System.currentTimeMillis()
                            lastFrameAtMs = lastInboundAt[0]
                            runCatching {
                                val obj = org.json.JSONObject(frame)
                                val op = obj.optString("op")
                                if (op in setOf("message", "replay", "approval", "card")) {
                                    DebugLog.add("frame", "${frame.take(90)}")
                                }
                                // 「消息到了但界面不出行」这类报告，先要能回答"到没到"。只记
                                // 消息类帧，一行一个 op/profile/seq —— 出问题时 logcat 即可定性，
                                // 不必再让 owner 导出诊断（2026-11-03 就是这么卡住一轮的）。
                                if (op == "message" || op == "approval" || op == "card") {
                                    Log.i(TAG, "rx $op profile=${obj.optString("profile")} " +
                                        "node=${obj.optString("node")} seq=${obj.optLong("seq")}")
                                }
                            }
                            if (!gotAck[0] && isHelloAck(frame)) {
                                gotAck[0] = true
                                handshakeAcked = true
                            }
                            // One bad frame must never end the session. An exception here used to
                            // unwind the read loop, drop the socket and reconnect — and a replay
                            // that re-delivered the same row put the app in a tight loop where no
                            // new message ever landed (owner-report symptom: cached history only,
                            // nothing new, no timestamps).
                            runCatching { handle(frame) }
                                .onFailure {
                                    Diagnostics.frameFailed(it)
                                    Log.w(TAG, "frame failed (${frame.take(120)}): ${it.message}", it)
                                }
                        }
                    } finally {
                        watchdog.cancel()
                        keepalive.cancel()
                    }
                }
            } catch (e: Exception) {
                val message = e.message ?: e::class.java.simpleName
                onMain { reason.value = message } // LINK-REASON: 链路失败（拨号 / 读循环异常）
                // The cached endpoint is only a hint: if dialling it failed, drop it so the next
                // start probes instead of repeating the same failure.
                appContext?.let { ctx -> secureStore(ctx).lastEndpoint = "" }
            } finally {
                socket = null
                closeAllRelays("app socket closed")
                ws.close()
            }
            // A device credential the gateway no longer accepts will never work by retrying: the
            // row was revoked or deleted. Say so once instead of dialing forever.
            val closedReason = ws.lastReason
            val myDeviceId = deviceId.ifBlank { appContext?.let { secureStore(it).deviceId } ?: "" }
            if (myDeviceId.isNotBlank() && closedReason != null && closedReason.contains("HTTP 401")) {
                Log.w(TAG, "device credential rejected ($closedReason); stopping the link")
                onMain {
                    state.value = LinkState.OFFLINE
                    reason.value = "此设备已被移除，请重新配对" // LINK-REASON: 链路失败（设备凭据被拒 401）
                    retryIn.value = 0
                }
                return
            }
            // Count this failure and, when it stops being a one-off, stop re-dialling the same
            // address: clear the cache, probe now and let the next loop iteration use the winner.
            // Waiting for the next process start left the phone on a dead tunnel for a whole
            // session (measured 2026-11-10: `endpoint kept` after repeated `no hello.ack`).
            val handshakeTimedOut = closedReason?.contains("no hello.ack") == true
            consecutiveHandshakeTimeouts = when {
                handshakeAcked -> 0
                handshakeTimedOut -> consecutiveHandshakeTimeouts + 1
                else -> 0
            }
            val endedAt = System.currentTimeMillis()
            recentLinkEnds.add(endedAt)
            recentLinkEnds.removeAll { it < endedAt - EndpointPolicy.LINK_ENDED_WINDOW_MS }
            val endsInWindow = EndpointPolicy.linkEndsInWindow(recentLinkEnds, endedAt)
            if (EndpointPolicy.shouldRepick(consecutiveHandshakeTimeouts, endsInWindow)) {
                consecutiveHandshakeTimeouts = 0
                recentLinkEnds.clear()
                val store = appContext?.let { ctx -> secureStore(ctx) }
                if (store != null) {
                    store.lastEndpoint = ""
                    val picked = runCatching {
                        refreshEndpoints(store)
                        pickEndpoint(store, store.server.trimEnd('/'))
                    }.getOrNull()
                    if (picked != null) {
                        store.lastEndpoint = picked
                        server = picked
                        usingDirect.value = picked != store.server.trimEnd('/')
                        activePin = if (usingDirect.value) directPinsOr(store) else emptyList()
                        activeEndpoint.value = picked
                        api = GatewayApi(server, token, pins = activePin)
                        // The next dial must not wait out a 60 s backoff for an address that just
                        // failed; a fresh address deserves a fresh attempt budget.
                        retryAttempt = 0
                        Log.i(TAG, "endpoint chosen: $picked (direct=${usingDirect.value})")
                    } else {
                        server = store.server.trimEnd('/')
                        usingDirect.value = false
                        activePin = emptyList()
                        activeEndpoint.value = server
                        api = GatewayApi(server, token, pins = activePin)
                        Log.w(TAG, "no endpoint answered after repeated failures; keeping the tunnel")
                    }
                }
            }
            val wait = reconnectDelayS(retryAttempt)
            retryAttempt++
            val reason = ws.lastReason
            Log.i(TAG, "link ended: ${reason ?: "no reason"}; retry in ${reconnectDelayS(retryAttempt)}s")
            // Recorded for the diagnostics dump: the socket keeps re-helloing every ~10-30s on the
            // owner's phone and only the reason can tell a proxy drop from a client-side close.
            DebugLog.add("link", "closed reason=${reason ?: "none"} retry=${reconnectDelayS(retryAttempt)}s")
            // The agent cannot be "working" for a screen this process can no longer hear from;
            // the next typing frame after a reconnect re-arms it. A half-streamed bubble dies
            // by the same rule (§13-④) — the reconnect's replay delivers the final row.
            clearTyping()
            clearStreamDrafts()
            onMain {
                state.value = LinkState.OFFLINE
                if (reason != null) this@Link.reason.value = reason // LINK-REASON: 链路失败（传输关闭原因）
                retryIn.value = wait
            }
            delay(wait * 1000)
            onMain { retryIn.value = 0 }
        }
    }

    /** Countdown the UI can show, so a failing link never looks like a frozen "connecting". */
    val retryIn = mutableStateOf(0L)

    /**
     * N10: when the gateway announced its own restart (`server.restarting`). 0 = no fresh notice.
     * A timestamp, not a boolean — see [RestartNotice] for why it must be able to go stale.
     */
    val restartNoticeAtMs = mutableStateOf(0L)

    private suspend fun handle(frame: String) {
        val obj = try {
            JSONObject(frame)
        } catch (e: Exception) {
            return
        }
        when (obj.optString("op")) {
            // The gateway answers our keepalive; recording it is what makes "is the link actually
            // alive?" answerable from a screenshot.
            "pong" -> { Diagnostics.pong(); Metrics.pongReceived() }
            // The gateway warns before it goes down (systemd restart): the next seconds of
            // "offline" are expected and self-healing, and the UI says so (N10). The notice
            // expires on its own — a gateway that never returns must not be labelled
            // 「重启中」 forever, whatever screen is open.
            "server.restarting" -> {
                val noticedAt = System.currentTimeMillis()
                onMain { restartNoticeAtMs.value = noticedAt }
                scope.launch {
                    delay(RestartNotice.TTL_MS + 1_000)
                    onMain { if (restartNoticeAtMs.value == noticedAt) restartNoticeAtMs.value = 0 }
                }
            }
            "handoff.config" -> {
                // Another device changed the switch or a node's model: follow it here too.
                val models = obj.optJSONObject("models")
                val map = if (models == null) emptyMap() else models.keys().asSequence()
                    .associateWith { models.optString(it) }.filterValues { it.isNotBlank() }
                onMain {
                    handoffEnabled.value = obj.optBoolean("enabled")
                    handoffModels.clear()
                    handoffModels.putAll(map)
                }
            }
            "handoff.alert" -> {
                // The gateway saw the compression-blocked warning: this profile needs a handoff,
                // on every device. Mirror the authoritative state.
                val profile = obj.optString("profile")
                val node = obj.optString("node")
                // node 缺失时不能拼出 "/profile" 这种键：状态会落进一个谁也读不到的槽位，
                // 横幅和详情页都以为"没有待交接"，而网关那边明明已经 pending（2026-11-02 实测：
                // 网关的 handoff.alert 漏发 node，就是这个症状）。宁可记一条日志，也不写幽灵键。
                if (profile.isNotBlank() && node.isNotBlank()) {
                    onMain { handoffState["$node/$profile"] = "pending" }
                } else {
                    DebugLog.add("handoff", "alert frame without node: profile=$profile")
                }
            }
            "handoff.running" -> {
                // Another device claimed the handoff (the CAS on /start). This device must stop
                // showing 立即交接 and show "handled on another device" instead. The claiming
                // device runs its own local handoffStep and ignores this mirror.
                val profile = obj.optString("profile")
                val hkey = "${obj.optString("node")}/$profile"
                if (profile.isNotBlank()) onMain {
                    if (handoffStep[hkey] == null) handoffState[hkey] = "running"
                }
            }
            "handoff.progress" -> {
                // The GATEWAY drives the sequence now (a tap is the authorisation). Every step is
                // broadcast, so this device only has to mirror it — the phone can even be dead.
                val profile = obj.optString("profile")
                val hkey = "${obj.optString("node")}/$profile"
                val note = obj.optString("note")
                val step = obj.optString("step")
                if (profile.isNotBlank()) onMain {
                    // The gateway sends a step code; the App owns the wording, so the banner stays
                    // in the user's language (a fixed Chinese note would leak into an English UI).
                    val localised = when (step) {
                        "stopping" -> uiString(R.string.handoff_note_stopping)
                        "writing" -> uiString(R.string.handoff_note_writing)
                        "rotating" -> uiString(R.string.handoff_note_ready)
                        "resuming" -> uiString(R.string.handoff_note_resuming)
                        "done" -> uiString(R.string.handoff_note_done)
                        else -> note
                    }
                    handoffNote[hkey] = if (localised.isNotBlank()) localised else note
                    handoffStep[hkey] = when (step) {
                        "rotating" -> HandoffStep.ROTATING
                        "resuming" -> HandoffStep.RESUMING
                        "done", "aborted" -> HandoffStep.RESUMING
                        else -> HandoffStep.WRITING
                    }
                    if (step == "done" || step == "aborted") {
                        handoffState[hkey] = "resolved"
                        // The banner is visible while EITHER step or state says so; leaving the
                        // step behind is why 「交接进行中…」 survived a finished run (2026-10-28).
                        if (step == "done") handoffStep.remove(hkey)
                    }
                }
            }
            "handoff.resolved" -> {
                // Finished or dismissed on some device: clear the banner everywhere.
                val profile = obj.optString("profile")
                val hkey = "${obj.optString("node")}/$profile"
                if (profile.isNotBlank()) onMain {
                    handoffState[hkey] = "resolved"
                    handoffNote.remove(hkey)
                    // A resolved handoff has no local step: keeping it left 「交接进行中…」 on
                    // screen after the server had already finished (owner, 2026-10-28).
                    handoffStep.remove(hkey)
                }
            }
            "device.revoked" -> {
                // Another device signed this one out. Reconnecting with a dead credential would
                // read as "offline forever", so name the reason and stop dialing.
                val revoked = obj.optString("device_id")
                onMain { devicesRevision.value = devicesRevision.value + 1 }
                val mine = appContext?.let { secureStore(it).deviceId } ?: ""
                if (mine.isNotBlank() && revoked == mine) {
                    onMain {
                        state.value = LinkState.OFFLINE
                        reason.value = "此设备已被移除，请重新配对" // LINK-REASON: 链路失败（device.revoked 帧）
                        retryIn.value = 0
                    }
                    stop()
                }
            }
            "hello.ack" -> {
                // Server clock vs ours. Tap times travel to the gateway and come back on agent
                // replies, so both sides must agree on what "now" means or a message can sort
                // before the reply it prompted (§9-2). Absurd offsets are ignored: a phone with a
                // broken clock should degrade to arrival order, not scramble the transcript.
                learnServerTime(obj.optLong("server_time"))
                retryAttempt = 0
                Log.i(TAG, "linked (hello.ack)")
                onMain {
                    state.value = LinkState.LINKED
                    reason.value = null // LINK-REASON: 握手成功清空（白名单）
                    retryIn.value = 0
                    restartNoticeAtMs.value = 0
                }
                // `hello.ack` is followed on the wire by the backlog replay (the gateway sends the
                // ack first, then one `replay` batch per subscribed pair). This read loop is
                // serial: every frame behind this one waits for `handle` to return. Awaiting a REST
                // round-trip here therefore stalled the replay — including the `replay` row a
                // just-installed app needs for its first queue card — behind up to the 30 s read
                // timeout (A-279c 首跑卡 Loading). refreshContacts stays awaited (it is what paints
                // the chat list/chip, and it is warm + TTL-gated right after the dial); the other
                // two are pure refresh triggers whose result lands in state on its own.
                refreshContacts()
                scope.launch { refreshMiniApps() }
                scope.launch { refreshPending() }
            }
            // "approval" is a live approval card: same shape as a message frame plus meta,
            // so it rides the same upsert path and renders as a card without a REST refresh.
            "message", "approval", "card" -> {
                val profile = obj.optString("profile")
                if (profile.isNotBlank()) {
                    upsert(profile, obj)
                    // G-367 client side (#363): an agent message can carry the row the gateway just
                    // filed in `meta["decision"]` — fold it in so the badge/panel update live.
                    foldAnnouncedDecision(profile, obj.optJSONObject("meta"))
                    // Keep the chat list in sync with the socket: preview, time and the unread
                    // dot used to go stale until the next manual refresh or reconnect.
                    touchContact(
                        profile = profile,
                        seq = obj.optLong("seq"),
                        direction = obj.optString("direction"),
                        text = obj.optString("text"),
                        at = obj.optString("at").ifBlank { null },
                        node = obj.optString("node").ifBlank { null },
                        // Empty-text + attachment frames must still move the list: pass the
                        // attachment shape so the preview can read "[File] …" / "[Photo]".
                        attachments = GatewayApi.parseAttachments(obj.opt("attachments")),
                        media = Wire.nullable(obj.optString("media")),
                    )
                    // A live card is a queue row already delivered: fold it in without waiting for
                    // the next `/api/v1/pending` (A-279b). Only the two interactive kinds matter.
                    val kind = obj.optString("kind")
                    if (kind == "approval" || kind == "card") applyCardFrameToQueue(obj)
                }
            }
            "stream" -> {
                // §13-④ typewriter: cumulative in-progress text for the ephemeral bubble.
                // Deliberately NOT upserted — no Room row, no seq, no notification, no contact
                // preview (§11.12). The final `op=message` frame is what persists and notifies.
                val profile = obj.optString("profile")
                val sNode = obj.optString("node")
                if (profile.isNotBlank()) {
                    applyStreamFrame(
                        sNode,
                        profile,
                        Wire.id(obj.optString("reply_to")),
                        obj.optString("text"),
                        Wire.id(obj.optString("msg_id")),
                    )
                }
            }
            "typing" -> {
                // Not a message: no seq, no store row, nothing to replay. Just "it is working".
                val profile = obj.optString("profile")
                val tNode = obj.optString("node")
                if (profile.isNotBlank()) markTyping(tNode, profile, obj.optBoolean("active"))
            }
            "runtime" -> {
                // The node's current model for one chat (issue #21). Not a message: no seq, no
                // store row — a per-chat hint keyed by the (node, profile) pair, like `typing`.
                val profile = obj.optString("profile")
                val rNode = obj.optString("node")
                val model = obj.optString("model")
                // Readable from a screen dump / diagnostics: "the badge says Unknown" must answer
                // "did the frame even arrive", not require guessing (A-285).
                DebugLog.add("runtime", "node=${rNode.ifBlank { "-" }} profile=${profile.ifBlank { "-" }} " +
                    "model=${model.ifBlank { "-" }}")
                if (profile.isNotBlank() && rNode.isNotBlank() && model.isNotBlank()) {
                    onMain {
                        runtimeModels["$rNode/$profile"] = RuntimeModel(
                            model = model,
                            provider = obj.optString("provider"),
                            baseUrl = obj.optString("base_url"),
                        )
                    }
                }
            }
            // One profile's catch-up batch: applied as a single transaction and one merge, never
            // as N per-row updates (report §8-④).
            "replay" -> {
                val profile = obj.optString("profile")
                val arr = obj.optJSONArray("messages")
                if (profile.isBlank() || arr == null || arr.length() == 0) return
                val batch = ArrayList<Message>(arr.length())
                var unreadable = 0
                val frameNode = obj.optString("node").ifBlank { null }
                for (i in 0 until arr.length()) {
                    val row = arr.optJSONObject(i) ?: continue
                    // Per-row isolation. One malformed row used to abort the whole batch, and a
                    // device whose cursor sits below that row re-fetched the same batch on every
                    // reconnect and never advanced — the owner's "nothing new ever arrives" state
                    // (visible in the gateway log as a client re-helloing with the same since_seq).
                    try {
                        batch.add(parseMessage(profile, row, frameNode))
                    } catch (e: Exception) {
                        unreadable++
                        Diagnostics.frameFailed(e)
                        Log.w(TAG, "replay row seq=${row.optLong("seq")} skipped: ${e.message}")
                    }
                }
                if (unreadable > 0) {
                    Log.w(TAG, "replay batch: $unreadable/${arr.length()} rows unreadable")
                }
                if (batch.isEmpty()) return
                merge(profile, batch)
                // A replayed card still needs a decision, so it folds into the queue exactly like
                // a live frame. This is the ONLY path a just-installed app has for the card (the
                // seed predates the socket, so no live frame ever carries it); without this the
                // queue page depended on one `/api/v1/pending` round-trip that a cold link can
                // miss, leaving the badge counting while the page said "Loading the queue" (A-279c).
                for (row in batch) {
                    // G-367 client side (#363): a replayed ask still carries its announced decision.
                    foldAnnouncedDecision(profile, row.meta)
                    if (row.kind == "approval" || row.kind == "card") {
                        applyCardToQueue(row.seq, row.node.orEmpty(), profile, row.kind, row.text, row.meta)
                    }
                }
                val newest = batch.maxByOrNull { it.seq } ?: return
                touchContact(
                    profile, newest.seq, newest.direction, newest.text, newest.at, newest.node,
                    attachments = newest.attachments, media = newest.media,
                )
                // One notification for the whole catch-up, never one per row (report P0-1 item 4).
                val fromAgent = batch.count { it.direction == "node" && it.kind != "stream" }
                appContext?.let { ctx ->
                    Notify.replaySummary(ctx, newest.node ?: "", profile, fromAgent)
                }
            }
            "relay.data" -> {
                val id = obj.optInt("id")
                val relay = relays[id] ?: return
                val raw = try {
                    android.util.Base64.decode(obj.optString("data"), android.util.Base64.NO_WRAP)
                } catch (e: Exception) {
                    return
                }
                relay.push(raw)
            }
            "relay.closed" -> {
                val id = obj.optInt("id")
                relays.remove(id)?.markClosed()
                Log.i(TAG, "relay closed #$id")
            }
            "relay.error" -> {
                val id = obj.optInt("id")
                Log.w(TAG, "relay error #$id: ${obj.optString("error")}")
                relays.remove(id)?.markClosed()
            }
            "approval.resolved" -> {
                // A tap on any device resolves the card everywhere: stamp the choice onto the
                // stored row so buttons disable and the outcome shows, on every screen at once.
                val profile = obj.optString("profile")
                val seq = obj.optLong("seq")
                val node = obj.optString("node")
                val cardId = obj.optString("card_id")
                val choice = obj.optString("choice")
                val resultText = obj.optString("result_text")
                // M-1311 同类：这条也是按 seq 的旁路写盘帧（merge/stampCardMeta 都写 Room），
                // 重连重叠窗口内同样会被喂两遍 —— 与 receipt 同一把去重尺（键含帧类型与内容）。
                if (profile.isNotBlank() && seq > 0 &&
                    !seenSeqs.add("resolved/$node/$profile/$seq/$choice/$resultText")
                ) {
                    Log.i("HermesLink", "approval.resolved: duplicate dropped seq=$seq profile=$profile")
                    return
                }
                // `resolved` is absent on an older gateway's frame, and there its absence meant
                // "the tap landed". An explicit 0 with a real choice means the opposite: the node
                // had no pending prompt for this card. That must NOT write a terminal marker —
                // the card stays undecided (the node's deadline closes it), only the tap shows.
                val confirmed = !obj.has("resolved") || obj.optInt("resolved") != 0 ||
                    choice == "timeout"
                // A resolved card is no longer pending: drop it from the queue immediately, not on
                // the next fetch (a tap on any device must empty this one's queue too, A-279b).
                if (confirmed && seq > 0) {
                    onMain { pendingCards.value = pendingCards.value.filterNot { it.seq == seq } }
                }
                if (profile.isNotBlank() && seq > 0) {
                    val existing = listsFor(profile).firstNotNullOfOrNull { list ->
                        list.firstOrNull { it.seq == seq }
                    }
                    // Write THROUGH to Room, not just into the list: this handler used to leave
                    // the cached row unresolved, so re-entering the chat re-seeded the live card
                    // from disk and it came back (report P0-8). merge() is the single writer for
                    // both surfaces.
                    if (existing != null) {
                        val meta = (existing.meta ?: JSONObject()).apply {
                            if (confirmed) put("resolved_choice", choice) else put("submitted_choice", choice)
                            if (resultText.isNotBlank()) put("result_text", resultText)
                        }
                        merge(profile, listOf(existing.copy(meta = meta)))
                        DebugLog.add(
                            "approval.resolved",
                            "card=${cardId.ifBlank { "-" }} node=${node.ifBlank { "-" }} " +
                                "profile=$profile seq=$seq choice=$choice confirmed=$confirmed healed=memory",
                        )
                    } else if (confirmed) {
                        // The row is not in this device's memory (the chat was closed, or the card
                        // is outside the loaded page). Skipping the write used to mean the CACHED
                        // row kept its live buttons after another device answered: the resolved
                        // broadcast arrived and healed nobody (#114). Heal the cache by identity —
                        // (node, profile, seq) with the card id in the log.
                        scope.launch {
                            val ctx = appContext ?: return@launch
                            withContext(Dispatchers.IO) {
                                runCatching {
                                    val patch = JSONObject()
                                        .put("resolved_choice", choice)
                                        .apply {
                                            if (resultText.isNotBlank()) put("result_text", resultText)
                                        }
                                    HermesDatabase.get(ctx).messageDao()
                                        .stampCardMeta(node, profile, seq, patch.toString())
                                }.onSuccess { rows ->
                                    DebugLog.add(
                                        "approval.resolved",
                                        "card=${cardId.ifBlank { "-" }} node=${node.ifBlank { "-" }} " +
                                            "profile=$profile seq=$seq choice=$choice confirmed=true healed=cache rows=$rows",
                                    )
                                }.onFailure {
                                    DebugLog.add(
                                        "approval.resolved",
                                        "card=${cardId.ifBlank { "-" }} profile=$profile seq=$seq " +
                                            "cache heal FAILED: ${it.message}",
                                    )
                                    Log.w(TAG, "approval.resolved cache heal failed: ${it.message}")
                                }
                            }
                        }
                    } else {
                        DebugLog.add(
                            "approval.resolved",
                            "card=${cardId.ifBlank { "-" }} profile=$profile seq=$seq choice=$choice " +
                                "confirmed=false row-not-in-memory (left pending)",
                        )
                    }
                }
            }
            "read" -> {
                // Another of the user's devices read this chat: clear our badge too.
                val profile = obj.optString("profile")
                val seq = obj.optLong("seq")
                val ctx = appContext
                if (profile.isNotBlank() && ctx != null) {
                    val frameNode = obj.optString("node").ifBlank { "" }
                    onMain { applyRemoteRead(frameNode, profile, seq, secureStore(ctx)) }
                }
            }
            "receipt" -> {
                // v0.4 UI-1.3: the node reports delivered/read for ONE of our own rows. Patch the
                // row in place (the bubble recomposes to ✓ / ✓✓) instead of refetching the page.
                val profile = obj.optString("profile")
                val seq = obj.optLong("seq")
                val deliveredAt = Wire.nullable(obj.optString("delivered_at"))
                val agentReadAt = Wire.nullable(obj.optString("agent_read_at"))
                val rNode = obj.optString("node")
                if (profile.isNotBlank() && seq > 0) {
                    // M-1311 同类一次清：message 帧有 seenSeqs 去重（[upsert]，双读循环重叠窗口
                    // 实测存在），旁路写盘帧原先没有 —— owner 0.7.112 诊断 `receipt persist seq=142037`
                    // 同一 seq 1ms 内两条就是重连重叠把同一 receipt 帧喂了两遍，两条路径各写一次盘。
                    // 去重键带帧类型前缀（同 seq 的 message 帧与 receipt 帧不能互相顶掉），值参与
                    // 键（delivered 与 read 是两个不同状态，都必须过）。
                    if (!seenSeqs.add("receipt/$rNode/$profile/$seq/$deliveredAt/$agentReadAt")) {
                        Log.i("HermesLink", "receipt: duplicate dropped seq=$seq profile=$profile")
                        return
                    }
                    // M-1315 `send_to_deliver` 终点：deliver/receipt 回执帧到达（起点 = 点「立即
                    // 发送」，UiPerf.sendNowTapped；一次性配对，去重后的重复帧不会再配）。
                    UiPerf.serverReceiptArrived()
                    val patched = mutableListOf<Message>()
                    onMain {
                        // seq is globally unique, so patch whichever (node, profile) list holds the
                        // row — but remember what was patched: the memory patch alone died with the
                        // process, and the cached row came back as ⏱ after a cold start.
                        for (list in listsFor(profile)) {
                            val i = list.indexOfFirst { it.seq == seq }
                            if (i < 0) continue
                            list[i] = list[i].copy(
                                deliveredAt = deliveredAt ?: list[i].deliveredAt,
                                agentReadAt = agentReadAt ?: list[i].agentReadAt,
                            )
                            patched += list[i]
                        }
                    }
                    if (patched.isNotEmpty()) scope.launch { merge(profile, patched) }
                    // Also stamp the cached row outright: the receipt usually lands while the chat
                    // is closed, so nothing is in memory to patch and the cache kept null stamps —
                    // a cold start then re-rendered ⏱ for a message the agent had already read.
                    scope.launch {
                        val ctx = appContext ?: return@launch
                        withContext(Dispatchers.IO) {
                            runCatching {
                                HermesDatabase.get(ctx).messageDao()
                                    .stampReceipt(rNode, profile, seq, deliveredAt, agentReadAt)
                            }.onSuccess { rows ->
                                // The gate reads this line: "did the stamp reach the cache" is the
                                // question a cold start answers, and an in-process DB cannot be
                                // inspected from the outside while the app holds it.
                                DebugLog.add("receipt", "persist node=$rNode profile=$profile seq=$seq rows=$rows")
                            }.onFailure {
                                DebugLog.add("receipt", "persist FAILED node=$rNode seq=$seq: ${it.message}")
                                Log.w(TAG, "receipt cache stamp failed: ${it.message}")
                            }
                        }
                    }
                }
            }
            "manifest" -> {
                Log.i(TAG, "manifest changed on ${obj.optString("node")}; refreshing")
                refreshMiniApps()
            }
            "conversation.deleted" -> {
                // Another device (or this one, on a second install) deleted the conversation: the
                // rows are gone server-side, so dropping the local copy is not data loss.
                val node = obj.optString("node")
                val profile = obj.optString("profile")
                if (profile.isNotBlank()) {
                    Log.i(TAG, "conversation deleted elsewhere: $node/$profile")
                    forgetConversation(node, profile)
                }
            }
            "message.deleted" -> {
                // §13-① C: a row was soft-deleted (by this device or another one). Mark it in
                // place — the row itself stays, the bubble becomes a placeholder.
                val profile = obj.optString("profile")
                val node = obj.optString("node")
                val seq = obj.optLong("seq")
                val msgId = Wire.id(obj.optString("msg_id"))
                // M-1311 同类：旁路写盘帧，重叠窗口的重复投递只处理一次。
                if (profile.isNotBlank() && seq > 0 &&
                    seenSeqs.add("deleted/$node/$profile/$seq")
                ) {
                    scope.launch { markDeleted(node, profile, seq, msgId) }
                }
            }
            "presence" -> {
                val node = obj.optString("node")
                val online = obj.optBoolean("online")
                // A-364: the four-state light reads node_state, so a presence frame must update it
                // too — otherwise a false broadcast would update the legacy boolean but leave the
                // light green until the 60s /api/v1/contacts fallback (#258's whole point). Prefer
                // an explicit node_state (G-363); an old gateway only sends the boolean, in which
                // case false == not online == "offline" (the fallback refines stale vs offline).
                val state = Wire.nullable(obj.optString("node_state"))
                    ?: if (online) "online" else "offline"
                // #258: presence 帧按有序 WebSocket 到达即此刻最新值 —— 记下取信时刻，供 REST
                // 兜底快照判断"这份快照是不是比飞行途中的 presence 旧"（F5）。node 为空则无处可记。
                if (node.isNotBlank()) presenceAtByNode[node] = System.currentTimeMillis()
                val lastActive = Wire.nullable(obj.optString("last_active_at"))
                onMain {
                    // Every profile of that node — a node hosts several chats, and the old
                    // single-index update only ever flipped the first one's dot.
                    // #258: merge through mergeOnline as latest-wins — presence=false 必须能把缓存里
                    // 的 true 翻下来（#109 的单调 OR 让 false 永远赢不了，正是本单修的）。
                    for (i in contacts.indices) {
                        if (contacts[i].node == node) {
                            contacts[i] = contacts[i].copy(
                                online = mergeOnline(contacts[i].online, online),
                                nodeState = state,
                                lastActiveAt = lastActive ?: contacts[i].lastActiveAt,
                            )
                        }
                    }
                }
                // A node coming back is the first moment a queued-offline message can actually
                // be delivered — retry right then instead of waiting for the slow poll.
                if (online && node.isNotBlank()) {
                    scope.launch { outbox?.flushQueuedFor(node) }
                }
            }
            "audit" -> {
                val entry = AuditEntry(
                    seq = obj.optLong("seq"),
                    toolName = obj.optString("tool_name"),
                    resultSummary = obj.optString("result_summary"),
                )
                onMain {
                    if (audits.none { it.seq == entry.seq }) audits.add(entry)
                }
            }
        }
    }

    /** One wire row -> a [Message]. Shared by the live path and the batched replay path. */
    /** 契约类型到领域模型的中间形状：实时帧与回放行都先收窄到这里。 */
    private data class WireMsg(
        val seq: Long,
        val msgId: String?,
        val direction: String,
        val text: String,
        val replyTo: String?,
        val kind: String?,
        val at: String?,
        val node: String?,
        val deliveredAt: String?,
        val agentReadAt: String?,
        val clientAt: Long?,
    )

    private fun parseMessage(profile: String, obj: JSONObject, fallbackNode: String? = null): Message {
        // 走契约类型：实时帧是 `message` 帧，回放行是 `Message`（同一批字段，但没有 `op`）。
        // 两者都试，都失败才回退逐键读取 —— 回退必须留痕，否则"契约漂移"会表现为某些消息
        // 显示不全，而日志里什么都没有（这次就是靠这行日志发现回放行一直在走兜底）。
        val wireMap = obj.toProtocolMap()
        // 两条路都试：失败是**预期分支**（实时帧没有 `op` 之外的差异、回放行没有 `op`），
        // 用显式 try/catch，不用 runCatching 取空值的形式 —— 那个模式会被"静默吞异常"门禁计为漏日志。
        // 失败原因要留下来：只打键名时"字段齐全为什么还失败"无从回答（2026-11-03 现场就是
        // 这样：字段全在，真因是必填 text 为空串被 Proto.str 折成了 null）。
        var frameErr: String? = null
        var rowErr: String? = null
        val asFrame = try { Proto.MessageFrame.parse(wireMap) } catch (e: Exception) {
            frameErr = "${e::class.simpleName}: ${e.message}"
            null
        }
        val asRow = if (asFrame == null) {
            try { Proto.Message.parse(wireMap) } catch (e: Exception) {
                rowErr = "${e::class.simpleName}: ${e.message}"
                null
            }
        } else null
        val w: WireMsg? = when {
            asFrame != null -> WireMsg(asFrame.seq, asFrame.msg_id, asFrame.direction, asFrame.text,
                asFrame.reply_to, asFrame.kind, asFrame.at, asFrame.node,
                asFrame.delivered_at, asFrame.agent_read_at, asFrame.client_at)
            asRow != null -> WireMsg(asRow.seq, asRow.msg_id, asRow.direction, asRow.text,
                asRow.reply_to, asRow.kind, asRow.at, asRow.node,
                asRow.delivered_at, asRow.agent_read_at, asRow.client_at)
            else -> null
        }
        if (w != null) {
            return Message(
                seq = w.seq,
                msgId = Wire.id(w.msgId.orEmpty()),
                direction = w.direction,
                text = w.text,
                replyTo = Wire.id(w.replyTo.orEmpty()),
                kind = w.kind ?: "message",
                media = Wire.nullable(obj.optString("media")),
                at = w.at?.ifBlank { null },
                deliveredAt = Wire.nullable(w.deliveredAt.orEmpty()),
                agentReadAt = Wire.nullable(w.agentReadAt.orEmpty()),
                attachments = GatewayApi.parseAttachments(obj.opt("attachments")),
                meta = when (val m = obj.opt("meta")) {
                    is JSONObject -> m
                    is String -> runCatching { JSONObject(m) }.getOrNull()
                    else -> null
                },
                node = w.node?.ifBlank { null } ?: fallbackNode,
                profile = profile,
                createdAtMs = GatewayApi.isoToMillis(w.at.orEmpty()),
                clientAtMs = w.clientAt?.takeIf { it > 0 },
            )
        }
        // 两条路都不成立：说明这行既不是 `message` 帧也不是 `Message`（缺必填字段）。
        // 这不是正常路径，必须留痕，否则契约漂移会表现为"某些消息显示不全"且无从查起。
        Log.w(TAG, "parseMessage: 行不符合契约，回退逐键读取 op=${obj.optString("op")} " +
            "frame=[$frameErr] row=[$rowErr] keys=${obj.keys().asSequence().toList()}")
        val at = obj.optString("at").ifBlank { null }
        return Message(
            seq = obj.optLong("seq"),
            msgId = Wire.id(obj.optString("msg_id")),
            direction = obj.optString("direction"),
            text = obj.optString("text"),
            replyTo = Wire.id(obj.optString("reply_to")),
            kind = obj.optString("kind", "message"),
            media = Wire.nullable(obj.optString("media")),
            at = at,
            deliveredAt = Wire.nullable(obj.optString("delivered_at")),
            agentReadAt = Wire.nullable(obj.optString("agent_read_at")),
            attachments = GatewayApi.parseAttachments(obj.opt("attachments")),
            meta = when (val m = obj.opt("meta")) {
                is JSONObject -> m
                is String -> runCatching { JSONObject(m) }.getOrNull()
                else -> null
            },
            node = obj.optString("node").ifBlank { null } ?: fallbackNode,
            profile = profile,
            createdAtMs = GatewayApi.isoToMillis(at),
            clientAtMs = obj.optLong("client_at").takeIf { it > 0 },
        )
    }

    /**
     * 最近处理过的 seq（有界）。同一帧被处理两次是实测存在的：重启链路时 `stop()` 只是
     * cancel 协程，旧循环可能还在把手上那一帧走完，于是同一条消息 4ms 内进两次缓存、
     * 触发两次 merge —— 列表对象换了，40 个气泡就重新组合 40 次（owner diagnostics 里
     * `total=80 unchanged=40` 就是这么来的）。seq 是网关全局唯一的，按它去重最直接。
     */
    private val seenSeqs = java.util.Collections.synchronizedSet(
        object : java.util.LinkedHashSet<String>() {
            override fun add(element: String): Boolean {
                val ok = super.add(element)
                if (size > 4_000) { val it = iterator(); if (it.hasNext()) { it.next(); it.remove() } }
                return ok
            }
        },
    )

    private suspend fun upsert(profile: String, obj: JSONObject) {
        val incoming = parseMessage(profile, obj)
        if (incoming.seq > 0 && !seenSeqs.add("${incoming.node.orEmpty()}/$profile/${incoming.seq}")) {
            Log.i("HermesLink", "frame: duplicate dropped seq=${incoming.seq} profile=$profile")
            return
        }
        // 契约漂移的唯一可见证据：帧到这里时 op/kind/meta 的真实形状。
        // 2026-11-02：审批卡静默变成普通消息（通知没有 Approve once），而四种上游原因在
        // 外面都看不出来 —— 这一行把"到达时的样子"记下来。
        if (incoming.direction == "node") {
            Log.i(
                "HermesLink",
                "frame: op=${obj.optString("op")} kind=${incoming.kind} " +
                    "meta=${if (incoming.meta != null) "yes(" + incoming.meta.length() + ")" else "no"} " +
                    "seq=${incoming.seq} profile=$profile",
            )
        }
        // One place writes both the in-memory list and the Room cache (see [merge]).
        merge(profile, listOf(incoming))
        // The typewriter draft ends where its answer begins: the final row takes the bubble's
        // slot in place (§13-④). Only live frames — a history merge must not kill a draft whose
        // stream is still running.
        if (incoming.direction == "node" && incoming.kind == "message") clearStreamDraft(incoming.node.orEmpty(), profile)
        // Live agent replies notify; replays do not (a reconnect would ring 50 times — the batch
        // path collapses to one summary instead, see the "replay" branch).
        if (incoming.direction == "node" && incoming.kind != "stream") {
            appContext?.let { ctx ->
                // Muted chats (P1-4): the message still arrives, still counts as unread, and the
                // row still moves — it just does not make a sound. That is what "免打扰" means in
                // the chat apps this one is measured against.
                if (!secureStore(ctx).mutedProfiles().contains(profile)) {
                    // An attachment-only message has no text, and `previewOf("")` produced a
                    // blank notification — the same message rendered a picture in the chat.
                    val body = when {
                        incoming.text.isNotBlank() -> incoming.text
                        incoming.attachments.any { it.mime?.startsWith("image/") == true } ->
                            ctx.getString(R.string.notify_photo)
                        incoming.attachments.isNotEmpty() -> ctx.getString(R.string.notify_file)
                        else -> ctx.getString(R.string.notify_message)
                    }
                    if (incoming.kind == "approval" && incoming.meta != null) {
                        // §13-③: an approval gets its own notification so a read-only command can be
                        // answered without opening the app.
                        Notify.approval(ctx, incoming.node ?: "", profile, body, incoming.meta)
                    } else {
                        Notify.message(ctx, incoming.node ?: "", profile, body, incoming.seq)
                    }
                }
            }
        }
        if (incoming.direction == "node") {
            val from = incoming.node
            onMain {
                // (node, profile) when the frame says where it came from: a fixture node publishing
                // the same profile name used to overwrite the real chat's preview.
                val index = contacts.indexOfFirst {
                    it.profile == profile && (from.isNullOrBlank() || it.node == from)
                }
                if (index >= 0) {
                    contacts[index] = contacts[index].copy(preview = previewOf(incoming.text))
                }
            }
        }
    }

    /**
     * Write arriving rows to the in-memory list **and** the Room cache.
     *
     * Approval cards are the one mutable kind (a tap stamps `resolved_choice` into `meta`), and
     * they are written with REPLACE so a reload can heal a card that arrived live unresolved —
     * dedupe-by-skip is what made a resolved card flip back on the next history load.
     */
    internal suspend fun merge(profile: String, incoming: List<Message>) {
        if (incoming.isEmpty()) return
        // One page can carry rows from a single node, but the API is node-scoped while this
        // function only knows the profile — group so each row lands in its OWN (node, profile)
        // list instead of whichever list the profile happened to resolve to.
        for ((node, rows) in incoming.groupBy { it.node.orEmpty() }) {
            mergeInto(node, profile, rows)
        }
    }

    private suspend fun mergeInto(node: String, profile: String, incoming: List<Message>) {
        if (incoming.isEmpty()) return
        val list = messagesFor(node, profile)
        withContext(Dispatchers.IO) {
            val ctx = appContext ?: return@withContext
            val dao = HermesDatabase.get(ctx).messageDao()
            // Stream chunks are never rendered (the chat shows the final answer), so they are
            // not worth a row each — the gateway keeps them, we do not. One transaction for the
            // whole page instead of one insert per row.
            // Map row by row: upsertAll is one transaction, so a single throwing row would roll
            // back the entire catch-up (and, with a stuck cursor, repeat forever).
            val entities = ArrayList<cd.hermes.hermeslink.data.MessageEntity>(incoming.size)
            for (row in incoming) {
                if (row.kind == "stream") continue
                try {
                    entities.add(MessageMapper.toEntity(row.copy(profile = profile)))
                } catch (e: Exception) {
                    Diagnostics.frameFailed(e)
                    Log.w(TAG, "row seq=${row.seq} not cacheable: ${e.message}")
                }
            }
            // The cache write must never block the UI update below. It used to throw straight out
            // of merge(), which left the in-memory list (and therefore the catch-up cursor) frozen:
            // every poll re-fetched the same page forever and the user's own messages never
            // appeared. Measured on the owner's phone — the diagnostics log showed the identical
            // 200 rows being merged every 10s from seq 2663.
            // Carry receipt stamps across the write: a live frame (or a replay) has no receipt
            // columns, and the REPLACE would blank ✓✓ back to ⏱ (device_receipts: the stamp landed
            // with rows=1, then the row was rewritten null and a cold start showed ⏱).
            try {
                val stamps = dao.receiptsFor(node, profile, entities.map { it.seq })
                    .associateBy { it.seq }
                if (stamps.isNotEmpty()) {
                    for (i in entities.indices) {
                        val e = entities[i]
                        if (e.deliveredAt != null || e.agentReadAt != null) continue
                        val old = stamps[e.seq] ?: continue
                        if (old.deliveredAt != null || old.agentReadAt != null) {
                            entities[i] = e.copy(deliveredAt = old.deliveredAt, agentReadAt = old.agentReadAt)
                        }
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "receipt carry-over failed: ${e.message}")
            }
            try {
                // 写入必须跑完，哪怕调用方的 scope 已经被取消：merge() 有时跑在界面 composition
                // 的 scope 里，用户正好离开会话时写一半被取消 —— 快照里就是
                // "cache upsert failed (1 rows): The coroutine scope left the composition"
                // （owner 2026-11-02 的 354 快照）。后果是这条消息暂时不在本地缓存里，
                // 下次冷启动只能靠服务端重放补回来。数据库写是一小段同步工作，用 NonCancellable
                // 把它保护起来，比把整条链路搬到别的 scope 风险更小。
                kotlinx.coroutines.withContext(kotlinx.coroutines.NonCancellable) {
                    dao.upsertAll(entities)
                }
                DebugLog.add("cache", "write node=[$node] profile=$profile n=${entities.size}")
            } catch (e: Exception) {
                DebugLog.add("cache", "upsert failed (${entities.size} rows): ${e.message}")
                Diagnostics.frameFailed(e)
                Log.w(TAG, "cache write failed, keeping the rows in memory: ${e.message}", e)
            }
        }
        DebugLog.add(
            "merge",
            "profile=$profile n=${incoming.size} " +
                "range=${incoming.firstOrNull()?.seq ?: "-"}..${incoming.lastOrNull()?.seq ?: "-"}" +
                " first=${incoming.take(3).joinToString(",") { "${it.seq}/${it.direction.take(1)}" }}" +
                " last=${incoming.takeLast(3).joinToString(",") { "${it.seq}/${it.direction.take(1)}" }}",
        )
        // Handoff detection moved to the GATEWAY (mark_handoff_pending on the compression-blocked
        // warning) so the state is session-level and every device agrees. The App only mirrors it
        // via handoff.alert / handoff.running / handoff.resolved broadcasts and the contacts
        // payload — no per-device text scan here (which used to leave one phone's banner up after
        // another completed the handoff, and re-raised it on replay until the TTL expired).
        // The agent's completion signal for a handoff document — parsed, not guessed from prose.
        // Handled ONCE per row (`handoffReadyHandled`): merge() runs again for the same history on
        // every replay, and re-running this handler is what turned one HANDOFF_READY reply into a
        // correction storm (104 messages in 3 minutes).
        // No local handoff driver any more: the GATEWAY runs the sequence and reports progress.
        // Leaving this call in place made every step fire twice — once from here, once from the
        // gateway (measured 2026-10-28: two `/new` and two resume messages 243 ms apart).
        incoming.forEach { if (it.seq > lastSeenSeq) lastSeenSeq = it.seq }
        // 探针：一次合并"加了什么、有没有把已有行整段顶掉"。
        //
        // 为什么必须记这个：owner 报的"聊着聊着整段重载气泡刷屏"，在界面上只能看到结果，
        // 而代码里有五条路径都能合并进同一个列表（live frame / replay / catch-up / tail 对账 /
        // 缓存载入）。没有这条日志就只能猜是哪条。判定"可疑重载"的两个信号：
        //   * added 很大（>20）却几乎全是**旧**行（都小于列表里已有的最大 seq）——把历史又灌了一遍；
        //   * 合并前列表非空、合并后条目数变小——有东西被替换掉了。
        val beforeSize = list.size
        val beforeMaxSeq = list.maxOfOrNull { it.seq } ?: -1L
        var addedCount = 0
        var olderCount = 0
        var appendedAtTail = true   // 仅末尾追加时不排序（见 LinkListProbe.kt 的说明）
        onMain {
            val index = list.withIndex().associate { it.value.seq to it.index }
            for (row in incoming.sortedBy { it.seq }) {
                val i = index[row.seq]
                // Heal the reply identity FIRST, independently of the if-chain below: rows cached
                // before msgId was persisted (v7) have none, and an anchor is a msg_id — that is
                // why quotes of old messages kept rendering 「原文未加载」.
                if (i != null && row.msgId != null && list[i].msgId == null) {
                    list[i] = list[i].copy(msgId = row.msgId)
                }
                if (i == null) {
                    // 插在末尾之前 = 乱序（补历史/重放），只有这种才需要重排。
                    if (row.seq < (list.lastOrNull()?.seq ?: Long.MIN_VALUE)) appendedAtTail = false
                    list.add(row)
                    addedCount++
                    if (row.seq < beforeMaxSeq) olderCount++
                    // M-1315 兜底闭环：receipt 广播没进这个进程时（run 20261224-101419-137c：
                    // 库里已 stamp、App 却 socket 静默 54s 错过广播），持久行带着 deliveredAt
                    // 经 history/重放回来同样闭合 send_to_deliver（fireNow 未配对时是 no-op）。
                    if (row.direction == "app" && row.deliveredAt != null) UiPerf.serverReceiptArrived()
                } else if ((row.deliveredAt != null && list[i].deliveredAt == null) ||
                    (row.agentReadAt != null && list[i].agentReadAt == null)
                ) {
                    // Mutable receipt columns: the row on screen was merged before the server
                    // stamped it, and nothing else ever replaced it — the cache healed while the
                    // bubble kept showing ⏱ after a cold start (2026-10-27).
                    // 同上兜底：null→有值 这一笔就是回执到达的持久形态。
                    if (row.direction == "app" && row.deliveredAt != null && list[i].deliveredAt == null) {
                        UiPerf.serverReceiptArrived()
                    }
                    list[i] = list[i].copy(
                        deliveredAt = row.deliveredAt ?: list[i].deliveredAt,
                        agentReadAt = row.agentReadAt ?: list[i].agentReadAt,
                    )
                } else if ((list[i].createdAtMs ?: 0L) <= 0L && (row.createdAtMs ?: 0L) > 0L) {
                    // Heal rows cached before timestamps parsed (they were stored with 0 and sorted
                    // to the top of the chat). Any later fetch repairs them in place.
                    list[i] = list[i].copy(createdAtMs = row.createdAtMs, at = row.at ?: list[i].at)
                } else if (row.attachments.isNotEmpty() && row.attachments != list[i].attachments) {
                    // Attachments are immutable once sent, so a difference means the cached copy is
                    // poorer: older builds stored only uri+sha256, and a cold start then showed a
                    // PDF with the media id as its filename. Take the server's copy.
                    list[i] = list[i].copy(attachments = row.attachments, media = row.media ?: list[i].media)
                } else if (row.deleted && !list[i].deleted) {
                    // A delete is terminal (§13-① C): the cached copy must not resurrect the text.
                    list[i] = row
                } else if ((list[i].kind == "approval" || list[i].kind == "card") &&
                    row.meta != null && row.meta != list[i].meta
                ) {
                    // Interactive prompts are the mutable rows: a tap stamps resolved_* into
                    // meta and every device must pick that up in place — but only in that
                    // direction. A stale copy (Room cache, replay) must never un-resolve a card
                    // that this device already knows is answered (report P0-8).
                    if (!CardState.isResolvedDowngrade(list[i].meta, row.meta)) {
                        // A partial frame (older gateway, or a meta-only re-broadcast) must not
                        // wipe the card's body or timestamp — that erased them for good once
                        // (report F3). Blank incoming fields lose to what we already show.
                        val old = list[i]
                        list[i] = if (row.text.isBlank() && old.text.isNotBlank()) {
                            row.copy(
                                text = old.text,
                                at = row.at ?: old.at,
                                createdAtMs = row.createdAtMs ?: old.createdAtMs,
                            )
                        } else {
                            row
                        }
                    }
                }
            }
            if (list.size > 1 && !appendedAtTail) list.sortBy { it.seq }
            logListMerge(profile, beforeSize, list.size, addedCount, olderCount, incoming)
        }
    }

    /**
     * Apply one arriving message to the contact row it belongs to.
     *
     * Re-fetching the whole list per message would be a REST call per keystroke of the agent; a
     * local copy update is instant and needs no network. Rows are matched by profile (the node's
     * chat is what the App shows) and created on the fly if the node is new to the list.
     */
    internal suspend fun touchContact(
        profile: String,
        seq: Long,
        direction: String,
        text: String,
        at: String?,
        node: String?,
        /**
         * The frame's attachments/media. Only used to build a preview when [text] is blank — a
         * pure-attachment push has empty text and used to leave the chat-list row saying
         * "No messages yet" (the owner's "手册还没发给我"). See [previewOfMessage].
         */
        attachments: List<AttachmentRef> = emptyList(),
        media: String? = null,
    ) {
        if (seq <= 0) return
        val preview = appContext?.let { ctx ->
            previewOfMessage(
                text = text,
                attachments = attachments,
                media = media,
                photoLabel = ctx.getString(R.string.notify_photo),
                fileLabel = ctx.getString(R.string.notify_file),
            )
        } ?: previewOf(text)
        onMain {
            // Pair key when the frame carries a node — otherwise a second node publishing the same
            // profile name rewrites this row's preview and bumps the wrong chat.
            val index = contacts.indexOfFirst {
                it.profile == profile && (node.isNullOrBlank() || it.node == node)
            }
            if (index >= 0) {
                val row = contacts[index]
                if (seq >= row.lastSeq) {
                    contacts[index] = row.copy(
                        preview = preview.ifBlank { row.preview },
                        lastSeq = seq,
                        lastDirection = direction,
                        lastMessageAt = at ?: row.lastMessageAt,
                        // A-364: a message arriving over the live link IS presence evidence — set
                        // node_state too, or a row first created here would read "unknown" until
                        // the next /api/v1/contacts or presence frame.
                        online = true,
                        nodeState = "online",
                    )
                }
            } else if (node != null) {
                contacts.add(
                    Contact(
                        node = node,
                        profile = profile,
                        online = true,
                        nodeState = "online",
                        preview = preview,
                        lastSeq = seq,
                        lastMessageAt = at,
                        lastDirection = direction,
                    )
                )
            }
            // Telegram/WeChat muscle memory: a chat with a new message climbs to the top *now*.
            // The in-place copy above only refreshed the preview and time; the row itself stayed
            // put until the next REST fetch, because the ordering lives in the server's query
            // (`ORDER BY coalesce(l.seq,0) DESC`) and nothing re-sorted the local list.
            // Match the PAIR, never the profile alone: six chats are called `default`, and the
            // first match here is just the row that happens to sit at the top — re-sorting it
            // moves the wrong chat and makes one chat's message look like another's
            // (owner, 2026-10-27 「我在一个窗口发的话在其他窗口也出现了」).
            val self = contacts.firstOrNull {
                it.profile == profile && (node.isNullOrBlank() || it.node == node)
            } ?: return@onMain
            val current = contacts.indexOfFirst { it.node == self.node && it.profile == self.profile }
            // Insertion point = how many other rows are newer than this one.
            val target = contactInsertIndex(
                self.lastSeq,
                contacts.filter { !(it.node == self.node && it.profile == profile) }.map { it.lastSeq },
            )
            if (current != target) {
                contacts.removeAt(current)
                contacts.add(target.coerceIn(0, contacts.size), self)
            }
        }
        // The count follows the arrival, not the next manual refresh (P0-4). Recount ONLY the chat
        // that changed: a global pass reads every conversation (129 of them on the test device)
        // and replaces the whole map, so it both cost more than the arrival did and could land
        // after a fresher per-chat value and wipe it. Without a node we cannot key the row, so
        // that one case still falls back to the global pass.
        val owner = node ?: contacts.firstOrNull { it.profile == profile }?.node
        if (owner.isNullOrBlank()) refreshUnreadCounts() else refreshUnreadFor(owner, profile)
    }

    /**
     * Reconcile the visible list with a server snapshot **in place**: rows that vanished are
     * removed, changed rows replaced, new rows inserted at their sorted position. The previous
     * clear()+addAll() repainted the entire list on every fetch — the flash §8-④ names as the
     * second cause of the first screen churning.
     */
    private fun applyContactsDiff(fresh: List<Contact>, pullStartedAtMs: Long = 0L) {
        // A-502: 联系人里点出收藏夹行就落一次盘 —— 冷启动第一帧据此判身份，不必再等这次 REST。
        // （清单刷新也会写，这里覆盖清单失败或首启的情况；有变化才写，见 rememberFavoritesSession。）
        fresh.firstOrNull { it.favorites }?.let { fav ->
            rememberFavoritesSession(fav.node, fav.profile, fav.title.orEmpty())
        }
        // Keyed by (node, profile). Keying the list by profile name alone let a row seeded from the
        // cache under another node survive every reconcile: `removeAll { it.profile !in incoming }`
        // saw the name and kept it, then `indexOfFirst { it.profile == row.profile }` merged into
        // the first copy only, leaving the second on screen forever (owner: "两个 syslog 会话").
        val incoming = fresh.associateBy { it.node to it.profile }
        contacts.removeAll { (it.node to it.profile) !in incoming }
        fresh.forEachIndexed { target, row ->
            val current = contacts.indexOfFirst { it.node == row.node && it.profile == row.profile }
            if (current >= 0) {
                val local = contacts[current]
                // F5: a REST snapshot is taken when the request starts, so a socket frame that
                // landed while it was in flight is newer than the answer. Taking the snapshot
                // wholesale moved previews/time backwards. Newer lastSeq wins; the read cursor
                // stays max-wins.
                // #258: the snapshot is the fallback source of truth for `online` (including
                // false) — EXCEPT when a presence frame for this node landed after the pull
                // started, which is newer than the snapshot and must not be rolled back.
                val incomingOnlineIsNewer = (presenceAtByNode[row.node] ?: 0L) <= pullStartedAtMs
                val merged = mergeContactRow(local, row, incomingOnlineIsNewer)
                contacts[current] = merged
                if (current != target) {
                    val moved = contacts.removeAt(current)
                    contacts.add(target.coerceIn(0, contacts.size), moved)
                }
            } else {
                contacts.add(target.coerceIn(0, contacts.size), row)
            }
        }
    }

    /**
     * Recompute the per-chat unread counts from the local cache (report P0-4).
     *
     * Cheap enough to call on every arrival: one indexed COUNT per chat, and there are as many
     * chats as the user has conversations with agents. Deliberately reads the same rows the badge
     * beside the chat list used to look at, so the number and the list can never disagree.
     */
    /** Recompute one chat's unread count from the local cache (same query the list uses). */
    private suspend fun refreshUnreadFor(node: String, profile: String) {
        runCatching {
            val ctx = appContext ?: return
            unreadLock.withLock {
                val dao = HermesDatabase.get(ctx).messageDao()
                val readSeq = readSeqOf(node, profile, secureStore(ctx))
                val count = withContext(Dispatchers.IO) {
                    dao.countFromAgentAfterNode(node, profile, readSeq)
                }
                // One line per arrival is cheap and it is the only way to tell "the badge says 1
                // because the count is 1" from "the badge never got written" (2026-11-03: four
                // unread rows rendered as 1 with nothing in logcat to say why).
                Log.i(TAG, "unread chat=$node/$profile rows=$count cursor=$readSeq")
                onMain { unreadCounts["$node/$profile"] = count }
            }
        }.onFailure { Log.w(TAG, "unread refresh for $node/$profile failed: ${it.message}") }
    }

    suspend fun refreshUnreadCounts() {
        // Never let a counting hiccup travel up into the socket reader (it runs per arrival).
        runCatching {
            val ctx = appContext ?: return
            // Serialised with the per-chat recount: this one replaces the WHOLE map, so a slow
            // global pass landing after a fresher per-chat update used to wipe that update —
            // three arrivals showed no badge at all, one arrival showed a count of 1 forever
            // (measured 2026-11-03, unread pill + card regression).
            unreadLock.withLock {
                val store = secureStore(ctx)
                val dao = HermesDatabase.get(ctx).messageDao()
            // Snapshot the profile list on the MAIN thread: `contacts` is a SnapshotStateList and
            // iterating it from IO while a socket frame inserts a row threw
            // ConcurrentModificationException ("HermesLink keeps stopping", measured).
            val targets = withContext(Dispatchers.Main) {
                contacts.map {
                    // The template was once written with a quoted-dollar escape (commit dcf56cf):
                    // Kotlin then emits the literal text, every lookup returned 0, and the count
                    // became "all agent messages ever" — the badge never cleared on the first open.
                    Triple(it.node, it.profile, store.readSeq("${it.node}/${it.profile}"))
                }
            }
            val fresh = withContext(Dispatchers.IO) {
                targets.associate { (node, profile, readSeq) ->
                    "$node/$profile" to dao.countFromAgentAfterNode(node, profile, readSeq)
                }
            }
            onMain {
                unreadCounts.clear()
                unreadCounts.putAll(fresh)
            }
                Log.i(TAG, "unread counts n=${fresh.size} total=${fresh.values.sum()}")
            }
        }.onFailure { Log.w(TAG, "unread count refresh failed: ${it.message}") }
    }

    suspend fun refreshContacts(force: Boolean = false) {
        val client = api ?: return
        // Every rebuild of the first screen used to fire a REST round-trip (3-20s through the
        // tunnel) and repaint with clear()+addAll(), i.e. a full-list flash on each tab switch.
        // The socket is the source of truth; REST is only a reconciliation pass (§8-④).
        val now = System.currentTimeMillis()
        if (!force && contacts.isNotEmpty() && now - contactsFetchedAtMs < CONTACTS_TTL_MS) return
        // Paint from the cache while the REST call is in flight (and if it never lands at all —
        // a cold start with no network gets its chat list from disk instead of an empty screen).
        if (contacts.isEmpty()) seedContactsFromCache()
        try {
            // #258: the snapshot reflects gateway state at THIS moment; a presence frame that
            // arrives after it started is newer than the answer (F5). Capture before the call.
            val pullStartedAt = System.currentTimeMillis()
            val fresh = enrichBlankPreviews(client.contacts())
            contactsFetchedAtMs = System.currentTimeMillis()
            // The server is the truth about which chats exist. A chat it no longer lists is a
            // deleted conversation (or a test fixture); keeping its cached rows made the list
            // resurrect them on every cold start (owner-reported: "your test nodes are still there").
            //
            // Keyed by (node, profile), NOT by profile name: a probe node that registered itself as
            // `syslog` made the name-keyed prune keep both copies forever (owner-reported:
            // "两个 syslog 会话"). Same name on another node is a different conversation, and the
            // impostor's rows must not take the real chat's cache with them.
            val stale = staleConversations(contacts, fresh)
            if (stale.isNotEmpty()) {
                val appCtx = appContext
                if (appCtx != null) {
                    withContext(Dispatchers.IO) {
                        val db = HermesDatabase.get(appCtx)
                        for (gone in stale) {
                            runCatching { db.messageDao().clearConversation(gone.node, gone.profile) }
                            runCatching { db.outboxDao().clearConversation(gone.node, gone.profile) }
                        }
                    }
                }
                DebugLog.add(
                    "contacts",
                    "pruned cached chats: " + stale.joinToString(",") { "${it.node}/${it.profile}" },
                )
            }
            onMain {
                applyContactsDiff(fresh, pullStartedAt)
                // Fold the server-side read cursors in: a chat read on another device must not
                // keep its badge here. Local store stays the UI source of truth; this just keeps
                // it in sync (max-wins both ways).
                appContext?.let { ctx ->
                    val store = secureStore(ctx)
                    fresh.forEach {
                        if (it.readSeq > 0) applyRemoteRead(it.node, it.profile, it.readSeq, store)
                    }
                }
                // Mirror the authoritative handoff state: a handoff started or finished on another
                // device must reflect here too (this is what re-raises / clears the banner after a
                // cold start or reconnect, replacing the old per-device text scan).
                fresh.forEach { row ->
                    val s = row.handoffState
                    val k = "${row.node}/${row.profile}"
                    if (s != null && s != "resolved") handoffState[k] = s
                    else if (s == "resolved") {
                        // The server's `resolved` is the ONLY thing that may end the banner, and it
                        // has to end ALL of it. The banner shows while state OR step OR note exists;
                        // a step is set locally when this device claims a handoff (startHandoff),
                        // and its terminal event is a broadcast this process can miss — reconnect,
                        // doze, a phone asleep through the run. Nothing else ever removed it, so the
                        // red banner pinned itself to the chat until the app was killed
                        // (owner: 「为什么一直挂着交接进行中…」, 2026-10-28). Reconciling only
                        // handoffState left exactly that hole.
                        handoffState.remove(k)
                        handoffStep.remove(k)
                        handoffNote.remove(k)
                    }
                }
            }
            // A pair that appeared in this refresh must be subscribed NOW, not on the next dial.
            // This runs AFTER applyContactsDiff: pushSubscriptions snapshots `contacts`, so sending it
            // before the diff would subscribe the stale pairs that were just pruned and miss the new
            // ones that this refresh just discovered (T-8).
            runCatching { pushSubscriptions() }
            OpFailures.clear(OpFailures.CONTACTS_REFRESH)
        } catch (e: Exception) {
            val message = e.message ?: e::class.java.simpleName
            // 非链路失败：缓存兜底已上屏，原因只落诊断，不进 reason（A-272）。
            OpFailures.note(OpFailures.CONTACTS_REFRESH, message)
            seedContactsFromCache()
        }
    }

    /**
     * Fill blank chat-list previews from the newest cached message.
     *
     * `store.contacts()` ships only the newest message's TEXT, so a chat whose newest message is a
     * pure-attachment push (empty text) comes back with an empty preview and the list renders
     * 「还没有消息」/"No messages yet" for a chat that HAS the file (owner 2026-11-28: "手册还没发给
     * 我"). The cached row carries the attachments, so derive the preview here with the same rule the
     * live path uses ([previewOfMessage]).
     */
    private suspend fun enrichBlankPreviews(rows: List<Contact>): List<Contact> {
        if (rows.none { it.preview.isBlank() }) return rows
        val ctx = appContext ?: return rows
        val photoLabel = ctx.getString(R.string.notify_photo)
        val fileLabel = ctx.getString(R.string.notify_file)
        val lastByPair = withContext(Dispatchers.IO) {
            HermesDatabase.get(ctx).messageDao().lastRowPerChat().associateBy { it.node to it.profile }
        }
        return rows.map { row ->
            if (row.preview.isNotBlank()) return@map row
            val last = lastByPair[row.node to row.profile] ?: return@map row
            row.copy(
                preview = previewOfMessage(
                    text = last.text,
                    attachments = cd.hermes.hermeslink.data.MessageMapper
                        .decodeAttachments(last.attachmentsJson),
                    media = last.mediaUrl,
                    photoLabel = photoLabel,
                    fileLabel = fileLabel,
                ),
            )
        }
    }

    /**
     * Rebuild the contact list from the message cache.
     *
     * Rows already on screen are left alone (the live payload is newer). Everything else is
     * added as `online = false` with no `node_state`: this path only runs when the gateway has not
     * answered, so claiming "online" would be a lie — and A-364 means the missing `node_state`
     * reads as "unknown", not "offline" (a cache row is not evidence the node is down).
     */
    private suspend fun seedContactsFromCache() {
        val ctx = appContext ?: return
        val rows = withContext(Dispatchers.IO) {
            HermesDatabase.get(ctx).messageDao().lastRowPerChat()
        }
        if (rows.isEmpty()) return
        val photoLabel = ctx.getString(R.string.notify_photo)
        val fileLabel = ctx.getString(R.string.notify_file)
        onMain {
            for (row in rows) {
                if (contacts.any { it.node == row.node && it.profile == row.profile }) continue
                contacts.add(
                    Contact(
                        node = row.node,
                        profile = row.profile,
                        online = false,
                        // A cached attachment-only message (empty text) must not seed an empty
                        // preview — the list would read "No messages yet" for a chat whose file is
                        // on disk. Derive it from the cached attachments instead.
                        preview = previewOfMessage(
                            text = row.text,
                            attachments = cd.hermes.hermeslink.data.MessageMapper
                                .decodeAttachments(row.attachmentsJson),
                            media = row.mediaUrl,
                            photoLabel = photoLabel,
                            fileLabel = fileLabel,
                        ),
                        lastSeq = row.seq,
                        lastMessageAt = row.createdAtMs.takeIf { it > 0 }
                            ?.let { java.time.Instant.ofEpochMilli(it).toString() },
                        lastDirection = row.direction,
                    )
                )
            }
        }
    }

    /**
     * Fill a chat: paint from the Room cache, then ask the gateway only for what is newer.
     *
     * This used to be a single `since_seq=0` call — "the newest 200" — with no local copy. Two
     * consequences, both real: a reconnect after a gap wider than one page left a permanent
     * hole (the cursor never advanced), and opening a chat with no network showed nothing at
     * all even though the rows were already on disk.
     */
    /**
     * One catch-up fetch for an open chat: everything newer than what this device holds.
     *
     * The socket is the primary path, but an open chat must not depend on a single transport being
     * healthy. The owner hit a state where the header said "online" and no new message ever landed;
     * a 15s poll over REST makes that state self-healing instead of permanent.
     */
    /**
     * Session-level handoff state, mirrored from the gateway (the authoritative `handoff_state`
     * table). Values: "pending" | "running" | "resolved". Absent = no handoff in progress.
     *
     * Every device keeps this in sync via the handoff.alert / handoff.running / handoff.resolved
     * broadcasts and the contacts payload, so one phone starting a handoff flips the OTHER phone's
     * banner to "handled on another device" instead of leaving it clickable.
     */
    val handoffState = androidx.compose.runtime.mutableStateMapOf<String, String>()

    /** 最近一次"没抢到"的原因（null = 抢到了）：界面据此说清是"别处在跑"还是"没有待交接"。 */
    var lastHandoffRefusal: String? = null


    /** Where the app-driven handoff sequence currently is, per profile (null = not running). */
    enum class HandoffStep { WRITING, ROTATING, RESUMING }

    val handoffStep = androidx.compose.runtime.mutableStateMapOf<String, HandoffStep>()
    /** Last human-readable note from the sequence, shown in the banner. */
    val handoffNote = androidx.compose.runtime.mutableStateMapOf<String, String>()

    /** Smart-handoff settings, owned by the gateway (multi-device: every app sees the same state). */
    val handoffEnabled = mutableStateOf(false)
    val handoffModels = androidx.compose.runtime.mutableStateMapOf<String, String>()

    /**
     * Claim a pending handoff — then stop: the tap is the authorisation.
     *
     * `client.startHandoff` is the server-side CAS; exactly one device wins it. Sending the write
     * instruction, waiting for `HANDOFF_READY`, rotating the session and resuming is the GATEWAY's
     * sequence (铁律 12: one owner, one ceiling). The second driver lived here once and a killed
     * process left the claim running with nobody driving it (owner, 2026-10-28); the banner now
     * follows the gateway's `handoff.progress` broadcasts.
     */
    suspend fun startHandoff(node: String, profile: String, manual: Boolean = false): Boolean {
        val hkey = "$node/$profile"
        if (handoffStep.containsKey(hkey)) return false
        // Pull the server-side config first: the per-node model may have been set on another device.
        runCatching { refreshHandoff() }
        if (node.isBlank()) return false
        // Claim the handoff on the SERVER first. This is a CAS: only one device wins. A device that
        // loses must not fire the write-document//new sequence — its banner flips to "handled on
        // another device" via the handoff.running broadcast. Without this, two phones both show the
        // pending banner and both can start, double-firing the sequence.
        // Claim the banner locally BEFORE the round-trip. The gateway broadcasts handoff.running
        // to every device, this one included, and that handler reads a null step as "another
        // device is running it" — which is why the device that had just tapped 立即交接 showed
        // 交接已在其他端处理 (owner, 2026-10-27). The broadcast is then a no-op here.
        onMain {
            handoffStep[hkey] = Link.HandoffStep.WRITING
            handoffNote[hkey] = uiString(R.string.handoff_note_writing)
        }
        val client = api
        if (client != null) {
            // null = 抢到；否则是网关给的拒绝原因（no_pending / claimed_elsewhere / request_failed）。
            val refusal: String? = try {
                client.startHandoff(node, profile, manual)
            } catch (t: Throwable) {
                // 请求没到网关不是"被别人抢了"：不能落进 claimed_elsewhere 的文案。
                "request_failed"
            }
            lastHandoffRefusal = refusal
            if (refusal != null) {
                onMain {
                    handoffStep.remove(hkey)
                    handoffNote.remove(hkey)
                    // 只有真的"别处在跑"才是 running。根本没有待交接时把它设成 running，
                    // 等于在本地凭空挂一个"交接进行中"的横幅 —— 正是这次要清掉的假象。
                    when (refusal) {
                        "no_pending" -> handoffState.remove(hkey)
                        "claimed_elsewhere" -> handoffState[hkey] = "running"
                    }
                }
                DebugLog.add("handoff", "claim refused node=$node profile=$profile why=$refusal")
                return false
            }
        }
        onMain { handoffState[hkey] = "running" }
        // EXECUTION IS THE GATEWAY'S. The tap is the authorisation: from here the server stops the
        // turn, sends the write instruction, waits for HANDOFF_READY, rotates the session and
        // resumes — broadcasting `handoff.progress` at every step. Keeping a second driver in the
        // App is what made a killed process leave the claim running with nobody driving it
        // (owner, 2026-10-28). The banner now follows the gateway's notes.
        DebugLog.add("handoff", "claimed node=$node profile=$profile (gateway drives)")
        return true
    }


    /** R5: redeem a pairing code and hand back the credential bundle. Nothing is saved here. */
    suspend fun pairWithCode(serverUrl: String, code: String): Result<PairingResult> =
        runCatching { redeemPairing(serverUrl, code) }

    /**
     * One-shot init for the outbox. Call from a Compose `LocalContext.current` after the
     * App process owns a Context. Idempotent — running it twice returns the same manager.
     *
     * Outbox survives link state changes (online/offline/restart). On cold start the watcher
     * finds rows stuck in SENDING or past their grace and retries them.
     */
    suspend fun initOutbox(context: Context) {
        val ctx = context.applicationContext
        appContext = ctx
        if (outbox != null) return
        // A cache that cannot be opened must not make the app unusable — every row in it is
        // re-fetchable from the gateway, so the honest recovery is to drop it and start clean
        // rather than throwing on every screen that touches the database.
        var db = HermesDatabase.get(ctx)
        val probe = runCatching { db.messageDao().maxSeqAll() }
        if (probe.isFailure) {
            Log.w(TAG, "cache unreadable (${probe.exceptionOrNull()?.message}); rebuilding it")
            runCatching { ctx.deleteDatabase("hermeslink.db") }
            HermesDatabase.reset()
            db = HermesDatabase.get(ctx)
        }
        val manager = OutboxManager(
            outboxDao = db.outboxDao(),
            messageDao = db.messageDao(),
            scope = scope,
            // The send body lives in LinkBackground.kt (A-391): it always ran on this
            // application scope, and moving it keeps Link.kt inside the size ratchet.
            sendFn = { node, profile, text, msgId, media, attachments, replyTo, clientAt ->
                outboxSend(node, profile, text, msgId, media, attachments, replyTo, clientAt)
            },
            refreshHistoryFn = { node, profile -> seedHistory(node, profile) },
            // Read per send, not captured once — the Settings toggle takes effect on the
            // next message without a restart (recall spec item 3).
            graceMsProvider = { secureStore(ctx).sendGraceSeconds * 1000L },
        )
        outbox = manager
        manager.startWatcher()
        // A-391: cold-start recovery must also run on the application scope. `initOutbox` is
        // called from a page's `lifecycleScope`, so resuming a stranded row inline here would
        // hand the in-flight upload back to the page and cancel it on navigation.
        scope.launch { manager.resumeOnStart() }
        // Both the chat list and each chat now survive a cold start without a network.
        seedContactsFromCache()
    }

    /**
     * Submit a choice from an interactive card.
     *
     * Direct POST, deliberately outside the outbox: an approval is a live answer to an agent
     * that is blocking right now, so it must not sit in the 60s undo window (and must not be
     * withdrawable — there is nothing to withdraw once the agent has acted on it).
     */
    /**
     * Stamp a resolved marker onto the local row AND write it through to Room.
     *
     * Same single-writer path the `approval.resolved` broadcast uses: approval rows carry
     * `resolved_choice`, cards `resolved_value` (CardState.resolvedMarker accepts either). Without this
     * the device that tapped kept an unresolved cache row — the broadcast goes out to the other
     * devices, so nothing healed its own copy and the card came back on re-entry.
     */
    private suspend fun stampResolved(msg: Message, value: String) {
        val profile = msg.profile ?: return
        if (profile.isBlank() || msg.seq <= 0) return
        val existing = messagesFor(msg.node.orEmpty(), msg.profile.orEmpty())
            .firstOrNull { it.seq == msg.seq } ?: return
        val key = if (existing.kind == "approval") "resolved_choice" else "resolved_value"
        val meta = (existing.meta ?: JSONObject()).put(key, value)
        merge(profile, listOf(existing.copy(meta = meta)))
    }

    /**
     * Stamp "this device pressed [value]" onto the row WITHOUT resolving it.
     *
     * A POST that the gateway accepted is a hand-over, not an answer (#113): the card turns
     * decided only when the gateway confirms it through `approval.resolved`. Writing the terminal
     * `resolved_choice` here is what let a tap the node never saw read as "本地已审批" — the card
     * sat in the room answered while Hermes' window closed fail-closed around it. `submitted_choice`
     * keeps the state visible after a restart (the button that was pressed, pending confirmation)
     * without pretending the decision landed.
     */
    private suspend fun stampSubmitted(msg: Message, value: String) {
        val profile = msg.profile ?: return
        if (profile.isBlank() || msg.seq <= 0) return
        val existing = messagesFor(msg.node.orEmpty(), msg.profile.orEmpty())
            .firstOrNull { it.seq == msg.seq } ?: return
        val meta = (existing.meta ?: JSONObject()).put("submitted_choice", value)
        merge(profile, listOf(existing.copy(meta = meta)))
    }

    suspend fun resolveChoice(msg: Message, value: String): Result<Unit> = withContext(Dispatchers.IO) {
        val client = api ?: return@withContext Result.failure(GatewayException("link not configured"))
        try {
            if (msg.kind == "approval") {
                // The card names itself by id (its identity is (node, profile, card_id)); the
                // session key is the fallback for cards stored before ids existed. Sending only
                // the session key is how two live prompts of one chat used to resolve each other.
                val cardId = msg.meta?.optString("card_id").orEmpty()
                val sessionKey = msg.meta?.optString("session_key").orEmpty()
                if (cardId.isBlank() && sessionKey.isBlank()) {
                    return@withContext Result.failure(
                        GatewayException("this prompt has neither a card id nor a session key"),
                    )
                }
                val (ok, err) = client.resolveApproval(cardId, sessionKey, value)
                if (ok) {
                    // Remember the tap (submitted_choice) but do NOT write the terminal
                    // `resolved_choice` here: only the gateway's confirmation may do that, and it
                    // arrives as `approval.resolved` — to THIS device too, the broadcast does not
                    // exclude the tapping client.
                    stampSubmitted(msg, value)
                    DebugLog.add(
                        "approval.resolve",
                        "forwarded card=${cardId.ifBlank { "-" }} session=${sessionKey.ifBlank { "-" }} " +
                            "choice=$value awaiting-gateway-confirmation",
                    )
                    Result.success(Unit)
                } else {
                    DebugLog.add(
                        "approval.resolve",
                        "REFUSED card=${cardId.ifBlank { "-" }} session=${sessionKey.ifBlank { "-" }} " +
                            "choice=$value err=${err.ifBlank { "the gateway rejected the tap" }}",
                    )
                    Result.failure(GatewayException(err.ifBlank { "the agent refused that choice" }))
                }
            } else {
                val cardId = msg.meta?.optString("card_id").orEmpty()
                if (cardId.isBlank()) {
                    return@withContext Result.failure(GatewayException("this card has no id"))
                }
                val result = client.resolveCard(cardId, value)
                if (result.isSuccess) stampResolved(msg, value)
                result
            }
        } catch (e: Exception) {
            DebugLog.add(
                "approval.resolve",
                "FAILED kind=${msg.kind} seq=${msg.seq} node=${msg.node ?: "-"}: ${e.message ?: e::class.java.simpleName}",
            )
            Result.failure(e)
        }
    }

    /** The undo window as configured in Settings; `0` means off (recall spec item 3). */
    val sendGraceSeconds: Int
        get() = appContext?.let { secureStore(it).sendGraceSeconds } ?: SecureStore.DEFAULT_SEND_GRACE_SECONDS

    /**
     * Cached per-process [SecureStore]. EncryptedSharedPreferences is cheap to hand out but
     * not free to build, and both the outbox and the Settings row need the same live values —
     * two instances would still agree (same prefs file) but would miss each other's writes.
     */
    private var storeCache: SecureStore? = null

    internal fun secureStore(ctx: Context): SecureStore =
        storeCache ?: SecureStore(ctx.applicationContext).also { storeCache = it }

    /**
     * Insert a fresh message into the local undo window. Nothing hits the network until the
     * window expires; with the window off (0s) the POST fires immediately and the message is
     * not withdrawable. The UI shows a countdown on withdrawable bubbles only (#14).
     *
     * Returns the client_msg_id (UUID). The server eventually assigns `seq` after the actual
     * POST; that pairing lives in the outbox row, not in the return value.
     */
    /**
     * UI text from resources. The handoff banners are built in this class (not in a composable), so
     * they used to be Chinese literals on every locale — the app is bilingual, and a status line is
     * UI, not agent instruction.
     */
    internal fun uiString(id: Int, vararg args: Any): String =
        appContext?.getString(id, *args) ?: ""

    /** Ask the node to interrupt this chat's turn; true only when one was running (§15 A2). */
    suspend fun stopTurn(node: String, profile: String): Boolean =
        apiOrThrow().stopTurn(node, profile)

    suspend fun send(
        node: String,
        profile: String,
        text: String,
        media: String? = null,
        replyTo: String? = null,
        attachments: List<cd.hermes.hermeslink.data.StagedAttachment> = emptyList(),
    ): String {
        // 收件人必须明确。2026-10-30 的串台就是一条没有 node 的发送被网关"挑了个在线节点"顶上，
        // 结果发给 devbox 的话落到了另一个 agent 那里。这里直接拦住并留痕，让问题暴露在发送方，
        // 而不是变成"另一个 agent 莫名其妙收到一句话"。
        if (node.isBlank() || profile.isBlank()) {
            DebugLog.add("send", "REFUSED node='$node' profile='$profile'")
            throw GatewayException("send without node/profile: '$node/$profile'")
        }
        val manager = outbox ?: throw GatewayException("outbox not initialised")
        // /new is the user's own "start fresh". The compression alert describes the session that
        // was just left behind, so it must go with it — otherwise the banner survives a /new and
        // reappears on the next history merge ("why is it back? I already ran /new"). Resolve on
        // the server so the other device's banner drops too.
        if (text.trim().equals("/new", ignoreCase = true)) {
            onMain {
                // Keyed by the PAIR like every other handoff map: a bare profile cleared the
                // banner of whichever node happened to share that profile name.
                val hkey = "$node/$profile"
                handoffState[hkey] = "resolved"
                if (handoffStep[hkey] == null) handoffNote.remove(hkey)
            }
            runCatching { api?.resolveHandoff(node, profile) }
        }
        val row = manager.queueLocal(
            node, profile, text, mediaUrl = media, replyTo = replyTo, attachments = attachments,
        )
        DebugLog.add("send", "node=$node profile=$profile id=${row.clientMsgId.take(8)} state=${row.state}")
        return row.clientMsgId
    }


    /**
     * Draft save for composition teardown (`onDispose`), on the process-level scope.
     *
     * It used to be `rememberCoroutineScope().launch { setDraft(...) }`, and that scope is
     * cancelled the instant the screen leaves the composition — the Room write lost the race and
     * drafts disappeared intermittently, silently (report §8-① bug 6). This scope lives with the
     * process, so leaving the chat cannot cancel the save.
     */
    /**
     * 发送必须在**进程级** scope 里跑，不能挂在界面组合上。
     *
     * 2026-11-02 owner 实测：输入框里打完字点发送，随即离开会话 —— `rememberCoroutineScope()`
     * 随组合销毁而取消，outbox 行停在 `local_pending`，日志是
     * `dispatch-fail … rememberCoroutineScope left the composition`。消息**根本没发出去**，
     * 而界面上它看起来只是"还没送达"。草稿写盘早就是进程级（见 saveDraftAsync），发送同理。
     */
    fun sendInBackground(
        node: String,
        profile: String,
        text: String,
        attachments: List<cd.hermes.hermeslink.data.StagedAttachment> = emptyList(),
        replyTo: String? = null,
        onSent: () -> Unit = {},
        onFailed: (String) -> Unit = {},
    ) {
        scope.launch {
            runCatching { send(node, profile, text, replyTo = replyTo, attachments = attachments) }
                .onSuccess { withContext(Dispatchers.Main) { onSent() } }
                .onFailure { e ->
                    DebugLog.add("send", "background send failed: ${e.message}")
                    withContext(Dispatchers.Main) { onFailed(e.message ?: e::class.java.simpleName) }
                }
            runCatching { seedHistory(node, profile) }
        }
    }

}
