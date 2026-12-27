package cd.hermes.hermeslink

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import cd.hermes.hermeslink.protocol.Proto
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit

data class Contact(
    val node: String,
    val profile: String,
    val online: Boolean,
    val preview: String,
    val lastSeq: Long,
    /**
     * A-364 / G-363: the gateway's single-point presence verdict, `"online" | "stale" | "offline"`.
     * The old [online] boolean is kept (`online == (node_state == "online")`), but the four-state
     * light reads THIS field, so `null` (the gateway has not shipped the field yet) degrades to
     * "unknown" instead of being mistaken for offline.
     */
    val nodeState: String? = null,
    /** A-364: ISO-8601 of the node's last frame of any kind. Shown beside a stale/offline light. */
    val lastActiveAt: String? = null,
    /** ISO timestamp of the newest message; the row shows it relative to now. */
    val lastMessageAt: String? = null,
    /** "node" means the newest message is the agent's — only then can it be unread. */
    val lastDirection: String? = null,
    /** Server-shared read cursor (max across the user's devices). 0 when nothing was read. */
    val readSeq: Long = 0,
    /** The newest message was soft-deleted: the row must not keep printing its old text. */
    val lastDeleted: Boolean = false,
    /** Session-level handoff state: null / "pending" / "running" / "resolved". */
    val handoffState: String? = null,
    /** R1: cards in this chat that still need a decision (same predicate as the queue page). */
    val pending: Int = 0,
    /** Owner-chosen display name from the profiles table; null/blank for almost every chat. */
    val title: String? = null,
    /**
     * M-441/M-442: the gateway's local favorites session (`/api/v1/contacts` → `favorites: true`).
     * It is a real `(node, profile)` row so every read/send path works unchanged, but its node is
     * synthetic — it is never a live machine, so the row shows no presence light and is pinned to
     * the top of the list. Never hardcode the reserved node id; read this flag.
     */
    val favorites: Boolean = false,
) {
    /**
     * What the row is called. An untitled chat falls back to "node · profile" so that two
     * nodes publishing the same profile name (every swarm node has a `default`) stay
     * distinguishable in the list and the chat title bar (crosstalk PR-3).
     */
    val displayTitle: String
        get() = title?.takeIf { it.isNotBlank() }
            ?: listOf(node, profile).filter { it.isNotBlank() }.joinToString(" · ")

    companion object {
        /** Same fallback for a chat whose contact row has not landed yet. */
        fun displayTitle(node: String, profile: String, title: String? = null): String =
            title?.takeIf { it.isNotBlank() }
                ?: listOf(node, profile).filter { it.isNotBlank() }.joinToString(" · ")
    }
}

/**
 * Compose 的稳定性契约：这一层的数据对象全部"只读 + 用 copy() 改"。
 *
 * 不加这个标注，`Message` 里的 `attachments: List<…>` 与 `meta: JSONObject?` 会让整个类型被判为
 * unstable，于是**每来一条消息，屏幕上每条气泡都跟着重组一次**（实测 0.7.26：85 s 内 650 次组合、
 * 598 次内容没变，见 BubbleRenderProbe）。标注之后未变化的行可以被跳过。
 *
 * 代价是纪律：任何就地修改（`msg.meta.put(...)`）都不会触发重组 —— 一律 `copy()`。
 */
@androidx.compose.runtime.Immutable
data class Message(
    val seq: Long,
    /** The sender's client_msg_id (our own sends carry the outbox row's clientMsgId). */
    val msgId: String? = null,
    val direction: String, // "app" (you) | "node" (the agent)
    val text: String,
    val replyTo: String?,
    val kind: String,
    val media: String? = null,
    /** Server-side creation time as an ISO-8601 string, e.g. `2026-10-21T08:56:30.171786+00:00`. */
    val at: String? = null,
    /** v0.4 UI-1.3: when the App acknowledged this node message (`messages.delivered_at`). */
    val deliveredAt: String? = null,
    /** v0.4 UI-1.3: when the node handed this message to the agent (`messages.agent_read_at`). */
    val agentReadAt: String? = null,
    /** Message v2: ordered attachments. Order is content — render them in array order. */
    val attachments: List<AttachmentRef> = emptyList(),
    /** kind="approval" cards: actions/session_key/resolution live here (raw JSON). */
    val meta: JSONObject? = null,
    /** Owning node. Present on frames (`node`) and REST history rows (`node_id`). */
    val node: String? = null,
    /** Owning profile, so a row can be written to the cache without a second lookup. */
    val profile: String? = null,
    /** `at` as epoch ms, for cache rows (Room stores a Long, not an ISO string). */
    val createdAtMs: Long? = null,
    /**
     * When this App's user pressed send (epoch ms). Own messages sort by this, because `seq` is
     * assigned after the undo window closes (report §9-2).
     */
    val clientAtMs: Long? = null,
) {
    /**
     * Display key: the moment the message happened, as the user experienced it. Own messages use
     * the tap time; everything from the agent uses server time. `seq` is only a tie-breaker.
     */
    val sortAtMs: Long get() = clientAtMs ?: createdAtMs ?: 0L

    /** Soft-deleted by its sender (§13-① C): the row stays, the bubble shows a placeholder. */
    val deleted: Boolean get() = meta?.optBoolean("deleted") == true
}

/** One row of Settings → 设备 (v0.3 §1). Display-only; never an authorization input. */
data class DeviceRow(
    val deviceId: String,
    val kind: String,
    val platform: String,
    val model: String,
    val name: String,
    val osVersion: String,
    val appVersion: String,
    val lastSeen: String?,
    val active: Boolean,
    val current: Boolean,
    val revocable: Boolean,
)

/** One page of history plus the server's current max seq (see [GatewayApi.messages]). */
data class MessagesPage(
    val rows: List<Message>,
    val maxSeq: Long,
)

/**
 * One chat's facts for the profile page (`GET /api/v1/chats/{node}/{profile}`).
 *
 * Deliberately one aggregate: three REST calls stitched in the UI would show a model from 09:00
 * next to attachment counts from 09:05 and read as one moment. `run` state is NOT here — it is a
 * live socket fact ([Link.isTyping]); a REST copy would be stale by the time it rendered.
 */
data class ChatDetail(
    val node: String,
    val profile: String,
    val online: Boolean,
    /** When this pair last had traffic (ISO string from the server), null for a brand-new pair. */
    val lastSeen: String?,
    val lastSeq: Long,
    val readSeq: Long,
    /** Node-reported catalogue: display label → model ids. Empty until the node reports. */
    val modelProviders: List<Pair<String, List<String>>>,
    /** Epoch seconds when the node last reported its catalogue; null = never reported. */
    val modelFetchedAt: Long?,
    /** Server-counted attachments by bucket: image / video / document / archive. */
    val attachments: Map<String, Int>,
    /** 节点跑的组件版本：Hermes 核心、HermesLink 插件，以及"仓库这一份插件"该报的版本。 */
    val versions: ComponentVersions = ComponentVersions(),
    /**
     * 这个会话此刻的权威交接状态（pending / running / resolved / null=从来没用过）。
     * 详情页据此决定「立即交接」能不能点 —— 不能靠"我有没有收到过那条广播"，
     * 广播可能早于本设备订阅这一对（owner 2026-11-02 实测的假"没有待交接"）。
     */
    val handoffState: String? = null,
)

/**
 * 组件版本。`pluginExpected` 来自网关的仓库副本：与 `plugin` 不同就说明这台节点的插件落后，
 * 页面直接给"可升级"提示——不靠人记"我上次同步到哪台了"。
 */
data class ComponentVersions(
    val hermes: String = "",
    val plugin: String = "",
    val pluginExpected: String = "",
) {
    /** 节点上报了插件版本，且与仓库那份不同（空值不算"落后"，那是"没上报"）。 */
    val pluginBehind: Boolean
        get() = plugin.isNotBlank() && pluginExpected.isNotBlank() && plugin != pluginExpected

    /** 核心版本带 `.dirty` = 那台机器上有未提交的本地补丁（升级前需要人来判断）。 */
    val hermesDirty: Boolean get() = hermes.contains(".dirty")
}

/** 一条附件（会话详情页的附件 tab；计数与这个列表用同一套分桶判据）。 */
data class AttachmentItem(
    val seq: Long,
    val index: Int,
    val at: String?,
    val name: String,
    val mime: String,
    val size: Long?,
    val sha256: String,
    val uri: String,
    val bucket: String,
)

/** 一页附件；`next` 为空表示到底了（游标是 `seq:index`，按 seq 分页会在一行多附件时漏/重）。 */
data class AttachmentPage(
    val items: List<AttachmentItem>,
    val next: String?,
)

/** One attachment as the server reports it (hash already verified at upload time). */
data class AttachmentRef(
    val uri: String,
    val sha256: String,
    /**
     * What the file actually is (report §9-3). Without these the client could only guess from the
     * URL and rendered a PDF as a broken picture.
     */
    val name: String? = null,
    val mime: String? = null,
    val size: Long? = null,
)

/** One search hit: what was said, and which conversation it is in (plus its seq, to jump). */
data class SearchHit(
    val node: String,
    val profile: String,
    val seq: Long,
    val text: String,
    val at: String,
    val fromMe: Boolean,
)

/**
 * 网关注明的收藏夹会话坐标（`/api/v1/manifest` 的 `favorites`，M-441）。
 *
 * 这条会话没有节点、不接 LLM，是全 App 唯一需要「是不是收藏夹」这个身份的入口。坐标只存网关
 * 声明，客户端不硬编码保留 node id（M-442 的设计）。冷启动第一帧要用它来判身份（见 SecureStore）。
 */
data class FavoritesSession(
    val node: String,
    val profile: String,
    val title: String,
)

data class MiniApp(
    val slug: String,
    val title: String,
    val url: String,
    /** Node that published it; the launcher groups and labels by this. */
    val node: String = "",
    /** Optional icon: an http(s) URL, or a short glyph/emoji. Empty = letter tile. */
    val icon: String = "",
    /**
     * 运行时标记。小程序只有一种运行时：网页装进 WebView（页面通过宿主注入的 `hermeslink`
     * 拿数据）。保留这个字段只是为了读网关下发的 manifest，不再有第二个引擎。
     */
    val runtime: String = "web",
    /**
     * 发布者声明的"浏览器该用哪个地址"（原域名，不带直连端口）。
     *
     * App 自己走的是 `*.d.example.com:50191` —— 那是给 App 的直连域名，证书是自签的，浏览器
     * 打开只会看到警告页。交给系统浏览器时必须换回原域名。
     */
    val publicUrl: String = "",
) {
    /** 交给系统浏览器的地址：优先发布者声明，其次把直连域名还原成原域名。 */
    val browserUrl: String
        get() {
            if (publicUrl.isNotBlank()) return publicUrl
            // 显式 catch 而不是 runCatching().getOrNull()：这里"解析失败就用原值"是明确的设计，
            // 不是吞错误；写着 runCatching 的门禁会把它当成静默吞异常（S3 silent-swallow）。
            val parsed = try {
                java.net.URI(url)
            } catch (_: Exception) {
                return url
            }
            val host = parsed.host.orEmpty()
            if (!host.contains(".d.example.com")) return url
            val realHost = host.replace(".d.example.com", ".example.com")
            return "https://$realHost" + (parsed.path.orEmpty().ifBlank { "/" })
        }
}

/**
 * Latest published release, from GET /api/v1/app-version. versionCode 0 = nothing published.
 *
 * [debug] is the second channel (a UI-debug build published by app/tools/publish_debug.sh). It is
 * only reachable behind the hidden engineering mode in Settings, and it is optional: a gateway that
 * has never had a debug publish simply omits the key.
 */
data class AppVersion(
    val versionCode: Int,
    val versionName: String,
    val url: String,
    val debug: AppVersion? = null,
    /** 发布清单里的 sha256（网关 /api/v1/app-version 原样下发）。空 = 老网关，跳过校验。 */
    val sha256: String = "",
    /** 增量补丁（上一版 → 这一版）。没有时就只能整包下载。 */
    val patch: DeltaPatch? = null,
)

/**
 * 远程桌面的一条直连入口（节点上报的手机公网 IPv6 + 中继端口）。
 *
 * [ws] 是画面那条流；[health] 是**同一条 TCP/TLS 路径**上的探针（中继按源前缀放行，
 * 前缀变了它会先接受连接再断开 —— 只连 TCP 探不出来，必须真发一个 HTTPS 请求）；
 * [pin] 是对端证书指纹，探针与 WebView 都用它，不用 CA。
 */
data class VncDirect(
    val device: String,
    val ws: String,
    val health: String,
    val pin: String,
    val ageS: Int,
)

/** `/api/v1/vnc/url` 的一次分配：网关链路 + 若干直连候选。 */
data class VncAllocation(
    val url: String,
    val direct: List<VncDirect>,
)


/**
 * 增量补丁：把本机已装的旧包还原成新包。
 *
 * [baseSha256] 是生成补丁时用的旧包指纹；客户端必须先用它核对本机 APK，逐字节一致才能用 ——
 * 否则补出来的东西装上就是"能打开但行为错乱"，而且签名过不了。
 */
data class DeltaPatch(
    val baseVersionCode: Int,
    val baseSha256: String,
    val url: String,
    val sha256: String,
    val bytes: Long,
)

data class AuditEntry(
    val seq: Long,
    val toolName: String,
    val resultSummary: String,
)

/**
 * A gateway call failed.
 *
 * [statusCode] is the HTTP status when the failure came from a response, `0` for transport
 * failures (no connection, TLS, timeout). Without it the outbox cannot tell "the node is
 * offline, retry" from "the token is wrong, retrying forever will never work" — the message
 * text alone forced string-sniffing, and `retryable = true` was hard-coded on every failure.
 */
class GatewayException(
    message: String,
    val statusCode: Int = 0,
    /**
     * 网关回执里的 `reason`（或客户端归类出的 kind）。上传失败时 diagnostics 直接照抄它，
     * 不再自编一句「连接反复中断」（M-465 / M-464 口径）。
     */
    val reason: String? = null,
) : Exception(message) {
    /**
     * True when another attempt can plausibly succeed: transport failures and 5xx, plus 408
     * (request timeout) and 429 (throttled). Everything else in 4xx is a permanent rejection —
     * bad token (401), unknown media_id (400), protocol misuse (409) — and must become a
     * terminal FAILED row the user has to act on, not an infinite retry loop.
     */
    val isTransient: Boolean
        get() = statusCode == 0 || statusCode == 408 || statusCode == 429 || statusCode >= 500
}

/**
 * REST client for the HermesLink gateway (`~/hermes_space/hermeslink/gw`).
 *
 * Deliberately plain OkHttp + org.json: the surface is five endpoints, and every extra
 * library is another thing that can phone home. The App→server WebSocket (one link, all
 * profiles, per PLAN.md) is not wired yet — the screens poll instead, which the gateway
 * supports natively through `since_seq`.
 */
class GatewayApi(
    private val baseUrl: String,
    private val token: String,
    /** Certificate pin for the self-signed direct listener; empty for the tunnel. */
    pin: String = "",
    /** The gateway's broadcast pin set; wins over [pin] when non-empty. */
    pins: List<String> = emptyList(),
) {

    private val client = PinnedTls.client(Http.rest(), if (pins.isNotEmpty()) pins else listOf(pin))

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    private fun request(path: String): Request.Builder =
        Request.Builder()
            .url(baseUrl.trimEnd('/') + path)
            .header("Authorization", "Bearer $token")

    /**
     * 小程序 Bridge 的通用请求：返回 (HTTP 状态码, 响应正文)。
     *
     * 页面拿不到 baseUrl 和凭据 —— 它只给相对 `/api/` 路径，凭据由这里加。
     * 这是"小程序不能变成数据外泄通道"的实现点。
     */
    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()

    fun rawRequest(path: String, method: String, body: String?): Pair<Int, String> {
        require(path.startsWith("/api/")) { "path must start with /api/" }
        val b = request(path)
        when (method) {
            "GET" -> b.get()
            "POST" -> b.post((body ?: "{}").toRequestBody(JSON_MEDIA))
            "PUT" -> b.put((body ?: "{}").toRequestBody(JSON_MEDIA))
            "DELETE" -> b.delete()
            else -> throw IllegalArgumentException("method not allowed")
        }
        client.newCall(b.build()).execute().use { resp ->
            return resp.code to resp.body?.string().orEmpty()
        }
    }

    private fun getSync(path: String): JSONObject {
        client.newCall(request(path).get().build()).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) throw GatewayException("HTTP ${resp.code}: ${body.take(200)}", resp.code)
            return JSONObject(body)
        }
    }

    /**
     * Fresh signed URL for a media id, obtained synchronously.
     *
     * Media links expire after 24h (a leaked link used to work forever). Cached message rows and
     * attachment uris therefore go stale; the media interceptor calls this to re-sign before a
     * fetch. Synchronous on purpose: OkHttp interceptors run on their own thread.
     */
    /**
     * Message search. Returns newest-first hits with the conversation each belongs to, so the caller
     * can jump there. The gateway refuses queries under two characters; that is a 400, not empty.
     */
    fun searchMessages(query: String, limit: Int = 50): List<SearchHit> {
        val q = java.net.URLEncoder.encode(query, "UTF-8")
        val arr: JSONArray = getSync("/api/v1/messages/search?q=$q&limit=$limit")
            .optJSONArray("results") ?: JSONArray()
        return (0 until arr.length()).mapNotNull { i ->
            val o = arr.optJSONObject(i) ?: return@mapNotNull null
            SearchHit(
                node = o.optString("node"),
                profile = o.optString("profile"),
                seq = o.optLong("seq"),
                text = o.optString("text"),
                at = o.optString("at"),
                fromMe = o.optString("direction") == "app",
            )
        }
    }

    fun mediaUrlSync(mediaId: String): Pair<String, Long>? = runCatching {
        val encoded = java.net.URLEncoder.encode(mediaId, "UTF-8")
        val o = getSync("/api/v1/media/url?media_id=$encoded")
        o.getString("url") to o.getLong("expires_at")
    }.getOrNull()

    /**
     * 客户端自采事件上报（见 [DiagnosticsReport]）。
     *
     * 返回体里的 `stored` / `deduped` / `dropped` 只进调试日志：服务端按 kind 白名单、大小上限、
     * 10 分钟去重和每日额度决定收不收，客户端不重试、不因失败改变任何 UI。
     */
    /** 从待决队列里丢弃一条（见 PendingQueueScreen 的 ✕）。 */
    fun dismissPending(seq: Long): JSONObject =
        postSync("/api/v1/pending/dismiss", JSONObject().put("seq", seq))

    fun reportDiagnostics(body: JSONObject): JSONObject =
        postSync("/api/v1/diagnostics/report", body)

    private fun postSync(path: String, payload: JSONObject): JSONObject {
        val t0 = System.nanoTime()
        HlLog.traceEnter("GatewayApi.postSync", mapOf("method" to "POST", "path" to path))
        try {
            // ② 拼装结果：发往网关的请求体**最终形态**（已序列化），先掩码 secrets、再超长截断；
            // 只落本机环形缓冲，不上传。记的是出网线上的那一串字节，不是中间碎片。
            val wire = payload.toString()
            HlLog.traceAssembled("POST $path", wire)
            client.newCall(request(path).post(wire.toRequestBody(jsonMedia)).build()).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) throw GatewayException("HTTP ${resp.code}: ${body.take(200)}", resp.code)
                return JSONObject(body)
            }
        } finally {
            HlLog.traceExit(
                "GatewayApi.postSync",
                mapOf("method" to "POST", "path" to path),
                ms = (System.nanoTime() - t0) / 1_000_000,
            )
        }
    }

    /**
     * Where the gateway says it can be reached without the tunnel, right now.
     *
     * The phone used to know exactly one address: whatever was typed in Settings (or handed over at
     * pairing), frozen there forever. Move the LAN address, add a public route, and the phone keeps
     * dialling the dead one until the tunnel takes over — which looks like "the phone is fine" while
     * every request is 3–20 s. Same endpoint the Mac refreshes from, so there is one source.
     */
    suspend fun endpoints(): Pair<List<String>, List<String>> = withContext(Dispatchers.IO) {
        val o = getSync("/api/v1/endpoints")
        val arr = o.optJSONArray("direct") ?: JSONArray()
        val list = (0 until arr.length()).mapNotNull { i ->
            arr.optString(i).trim().trimEnd('/').ifBlank { null }
        }
        val arrPins = o.optJSONArray("cert_pins") ?: JSONArray()
        val broadcast = (0 until arrPins.length()).mapNotNull { i ->
            arrPins.optString(i).trim().ifBlank { null }
        }
        list to EndpointPolicy.normalizePins(broadcast, Wire.nullable(o.optString("cert_pin")))
    }

    suspend fun contacts(): List<Contact> = withContext(Dispatchers.IO) {
        val arr: JSONArray = getSync("/api/v1/contacts").optJSONArray("contacts") ?: JSONArray()
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            Contact(
                node = o.optString("node_id"),
                profile = o.optString("profile"),
                online = o.optBoolean("online"),
                preview = o.optString("preview"),
                lastSeq = o.optLong("last_seq"),
                // A-364: absent while the gateway has not shipped G-363 → Wire.nullable keeps it
                // null, which the four-state derivation maps to "unknown" (never "offline").
                nodeState = Wire.nullable(o.optString("node_state")),
                // The gateway's contacts query has always aliased this as `last_active`
                // (store.py: `coalesce(n.last_seen, p.last_active) AS last_active`); accept the
                // `last_active_at` spelling too so a G-363 rename cannot silently blank it.
                lastActiveAt = Wire.nullable(o.optString("last_active_at"))
                    ?: Wire.nullable(o.optString("last_active")),
                lastMessageAt = Wire.nullable(o.optString("last_message_at")),
                lastDirection = Wire.nullable(o.optString("last_direction")),
                readSeq = o.optLong("read_seq"),
                lastDeleted = o.optBoolean("last_deleted"),
                // `optString` on a JSON null returns the literal "null", and `ifBlank` does not
                // catch it — that is how every row in the list printed "null" as its title
                // (profiles.title is NULL for every chat). Wire.nullable exists for exactly this
                // artefact; the same trap hit JsonNull.content and the media column before.
                handoffState = Wire.nullable(o.optString("handoff_state")),
                pending = o.optInt("pending_approvals", 0),
                title = Wire.nullable(o.optString("title")),
                // M-441 exposes the local favorites session with this flag; a normal chat is false.
                favorites = o.optBoolean("favorites", false),
            )
        }
    }

    /** One card waiting for a decision, across chats (R1 queue page). */
    data class PendingItem(
        val seq: Long,
        val node: String,
        val profile: String,
        val kind: String,
        val text: String,
        val labels: List<String>,
        val createdAt: String?,
        /**
         * A human line for the card (A-363): approvals carry their meaning in `meta.description`
         * (the command is the shell line), choosers in `meta.title`. The panel used to show only
         * the raw `text`, which is empty for an approval, so the row collapsed to its card id.
         */
        val title: String = "",
    )

    /** R1: the cross-chat queue. Same predicate as [Contact.pending] on the server side. */
    suspend fun pending(): List<PendingItem> = withContext(Dispatchers.IO) {
        val o = getSync("/api/v1/pending")
        val arr = o.optJSONArray("items") ?: return@withContext emptyList()
        (0 until arr.length()).mapNotNull { i ->
            val it = arr.optJSONObject(i) ?: return@mapNotNull null
            val meta = it.optJSONObject("meta")
            val opts = meta?.optJSONArray("options")
            val labels = buildList {
                if (opts != null) {
                    for (j in 0 until opts.length()) {
                        val b = opts.optJSONObject(j) ?: continue
                        val label = b.optString("label")
                        if (label.isNotBlank()) add(label)
                    }
                }
            }
            PendingItem(
                seq = it.optLong("seq"),
                node = it.optString("node_id"),
                profile = it.optString("profile"),
                kind = it.optString("kind"),
                text = it.optString("text"),
                labels = labels,
                createdAt = Wire.nullable(it.optString("created_at")),
                title = cardTitle(meta, it.optString("text")),
            )
        }
    }

    /** One decision from the cross-chat decisions list (P-2a). */
    data class DecisionItem(
        val id: String,
        val title: String,
        val status: String,
        val recommendation: String?,
        /** How long it has been waiting, computed from `created_at` against the device clock. */
        val waitingMs: Long,
        val decidedOption: String?,
        /** Candidate answers for the inline decide form (P-2b). Empty means "no fixed choices". */
        val options: List<String> = emptyList(),
        /** Which chat the decision belongs to; null when the server did not record one. */
        val sessionId: String? = null,
        /** The message this decision came from, so the panel can jump back to it (P-2b). */
        val messageSeq: Long? = null,
        /**
         * The card kind when this row is a live approval/choice card rather than a server decision
         * (A-363). `null` for a real decision. A card row is answered in its chat, so it carries no
         * 决策/延期 actions here — see [decisionRowTakesAction].
         */
        val cardKind: String? = null,
    )

    /**
     * P-2a: the decisions side panel's list.
     *
     * The server returns `{"decisions":[…]}` with `id/title/status/recommendation/decided_option/
     * created_at`. [status] is the server-side filter (`null` = every status, which the panel's
     * 全部 tab uses); [waitingMs] is derived here so no screen has to parse a timestamp.
     */
    suspend fun decisions(profile: String, status: String?): List<DecisionItem> =
        withContext(Dispatchers.IO) {
            val q = buildString {
                append("/api/v1/decisions?profile=")
                append(java.net.URLEncoder.encode(profile, "UTF-8"))
                if (!status.isNullOrBlank()) {
                    append("&status=").append(java.net.URLEncoder.encode(status, "UTF-8"))
                }
            }
            val arr = getSync(q).optJSONArray("decisions") ?: return@withContext emptyList()
            val now = System.currentTimeMillis()
            (0 until arr.length()).mapNotNull { i ->
                arr.optJSONObject(i)?.let { parseDecision(it, now) }
            }
        }

    /**
     * P-2b: record the choice for one decision. The server answers with the updated row, which the
     * panel writes back in place instead of reloading the whole list.
     */
    suspend fun decideDecision(id: String, option: String, note: String): DecisionItem? =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().put("option", option).put("note", note)
            val o = postSync("/api/v1/decisions/" + java.net.URLEncoder.encode(id, "UTF-8") + "/decide", payload)
            o.optJSONObject("decision")?.let { parseDecision(it, System.currentTimeMillis()) }
        }

    /**
     * P-2b: push a decision out. A null/blank [until] keeps the server's existing due date, which
     * is exactly the "延期" button's contract.
     */
    suspend fun deferDecision(id: String, until: String? = null): DecisionItem? =
        withContext(Dispatchers.IO) {
            val payload = JSONObject()
            if (!until.isNullOrBlank()) payload.put("until", until)
            val o = postSync("/api/v1/decisions/" + java.net.URLEncoder.encode(id, "UTF-8") + "/defer", payload)
            o.optJSONObject("decision")?.let { parseDecision(it, System.currentTimeMillis()) }
        }

    fun parseDecision(o: JSONObject, now: Long): DecisionItem {
        val created = isoToMillis(Wire.nullable(o.optString("created_at")))
        val opts = o.optJSONArray("options")
        val options = buildList {
            if (opts != null) {
                for (j in 0 until opts.length()) {
                    when (val v = opts.opt(j)) {
                        is String -> v.takeIf { it.isNotBlank() }?.let { add(it) }
                        is JSONObject -> Wire.nullable(v.optString("label"))?.let { add(it) }
                    }
                }
            }
        }
        return DecisionItem(
            id = o.optString("id"),
            title = o.optString("title"),
            status = o.optString("status"),
            recommendation = Wire.nullable(o.optString("recommendation")),
            waitingMs = created?.let { (now - it).coerceAtLeast(0L) } ?: 0L,
            decidedOption = Wire.nullable(o.optString("decided_option")),
            options = options,
            sessionId = Wire.nullable(o.optString("session_id")),
            messageSeq = if (o.isNull("message_seq")) null else o.optLong("message_seq"),
        )
    }

    /**
     * Delete one conversation on the server (report P1-4). True only when the gateway confirmed:
     * the caller drops its local copy on true, so a failed call must never look like success.
     */
    suspend fun deleteConversation(node: String, profile: String): Boolean = withContext(Dispatchers.IO) {
        // Encoding matters: a profile name is user data and can contain anything.
        val query = "node=" + java.net.URLEncoder.encode(node, "UTF-8") +
            "&profile=" + java.net.URLEncoder.encode(profile, "UTF-8")
        client.newCall(request("/api/v1/conversation?$query").delete().build()).execute().use { it.isSuccessful }
    }

    /**
     * Soft-delete one of the user's own messages (§13-① C). The gateway stamps `meta.deleted`
     * and broadcasts it; this returns true only when the server accepted the delete.
     */
    suspend fun deleteMessage(node: String, profile: String, msgId: String): Boolean = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("node", node).put("profile", profile).put("msg_id", msgId)
        val request = request("/api/v1/messages/delete")
            .post(payload.toString().toRequestBody(jsonMedia)).build()
        client.newCall(request).execute().use { it.isSuccessful }
    }

    /**
     * Tap on an approval card button; the gateway forwards it to the owning node.
     *
     * The card is named by `card_id` (its identity is (node, profile, card_id), same key the
     * gateway stores and broadcasts under); `session_key` rides along only so an older card that
     * was stored before ids existed can still be resolved. A 200 means the gateway accepted the
     * hand-over — NOT that the agent answered: the card turns decided only when the gateway's
     * `approval.resolved` broadcast arrives (#113).
     */
    suspend fun resolveApproval(
        cardId: String, sessionKey: String, choice: String,
    ): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val payload = JSONObject()
            .put("card_id", cardId)
            .put("session_key", sessionKey)
            .put("choice", choice)
        val request = request("/api/v1/approval")
            .post(payload.toString().toRequestBody(jsonMedia)).build()
        client.newCall(request).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            val err = runCatching { JSONObject(body).optString("error") }.getOrDefault("")
            (resp.isSuccessful) to err
        }
    }

    /**
     * Tap on a rich card (model / slash-confirm / choice). Returns failure so the card can put
     * its buttons back — a silent failure here means the user thinks they answered and the agent
     * keeps waiting.
     */
    suspend fun resolveCard(cardId: String, value: String): Result<Unit> = withContext(Dispatchers.IO) {
        try {
            postSync("/api/v1/card", JSONObject().put("card_id", cardId).put("value", value))
            Result.success(Unit)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /** Report "read up to seq" so the user's other devices clear their badge. Best-effort. */
    suspend fun reportRead(node: String, profile: String, seq: Long) = withContext(Dispatchers.IO) {
        try {
            postSync(
                "/api/v1/read",
                JSONObject().put("profile", profile).put("seq", seq)
                    .apply { if (node.isNotBlank()) put("node", node) },
            )
        } catch (e: Exception) {
            // Offline must not break opening a chat; the cursor catches up on the next report.
        }
    }

    /**
     * v0.4 UI-1.3: acknowledge node messages up to [upToSeq]. Same fire-and-forget contract as
     * [reportRead]: offline must not break the chat, and the next open re-acks the same range.
     */
    suspend fun reportDelivered(profile: String, node: String?, upToSeq: Long) =
        withContext(Dispatchers.IO) {
            try {
                postSync(
                    "/api/v1/messages/delivered",
                    JSONObject().put("profile", profile).put("up_to_seq", upToSeq)
                        .apply { if (!node.isNullOrBlank()) put("node", node) },
                )
            } catch (e: Exception) {
                // ignore: the ack is idempotent and re-sent when the chat is next opened
            }
        }

    /** Latest published release for the self-update badge; null when the check fails. */
    suspend fun latestAppVersion(): AppVersion? = withContext(Dispatchers.IO) {
        try {
            val o = getSync("/api/v1/app-version")
            // 解析走 protocol/ 生成的类型（契约在 protocol/protocol.json）。以前这里手写
            // optInt/optString：网关换个字段名，这边拿到 0 或空串，气泡就不出现 —— 不报错，
            // 只是"没有更新"，最难查的那类。生成代码缺必填字段会抛，下面 catch 住当没有更新。
            val v = Proto.HttpAppVersion.parse(o.toProtocolMap())
            if (v.version_code <= 0) null
            else AppVersion(
                v.version_code,
                v.version_name,
                v.url,
                sha256 = v.sha256 ?: "",
                patch = v.patch?.let { p ->
                    DeltaPatch(
                        baseVersionCode = p.base_version_code,
                        baseSha256 = p.base_sha256,
                        url = p.url,
                        sha256 = p.sha256,
                        bytes = p.bytes,
                    )
                },
                debug = v.debug?.let { d -> AppVersion(d.version_code, d.version_name, d.url, sha256 = d.sha256 ?: "") },
            )
        } catch (e: Exception) {
            // A phone with no connectivity must not turn the settings screen into an error
            // message — the badge simply does not appear.
            null
        }
    }

    /**
     * Current meta of specific interactive rows (report F4).
     *
     * An approval/card changes exactly once, by broadcast. A device that was offline for that
     * broadcast can never learn about it from history — its cursor already sits above the row,
     * which is why the resolution used to "come back" on every re-entry. This asks the server
     * directly about the rows still shown as unresolved.
     */
    /** Smart-handoff settings live on the gateway so every device agrees. */
    suspend fun handoffConfig(): Pair<Boolean, Map<String, String>> = withContext(Dispatchers.IO) {
        val o = getSync("/api/v1/handoff-config")
        val m = o.optJSONObject("models")
        val map = if (m == null) emptyMap() else m.keys().asSequence()
            .associateWith { m.optString(it) }.filterValues { it.isNotBlank() }
        o.optBoolean("enabled") to map
    }

    suspend fun setHandoffConfig(enabled: Boolean, models: Map<String, String>) {
        withContext(Dispatchers.IO) {
            val mo = JSONObject()
            models.forEach { (node, model) -> mo.put(node, model) }
            postSync(
                "/api/v1/handoff-config",
                JSONObject().put("enabled", enabled).put("models", mo),
            )
        }
    }

    /**
     * 认领待交接。**只有**抢到 CAS 的那台设备返回 null；其余返回网关给的拒绝原因：
     * `no_pending`（这个会话根本没有待交接）/ `claimed_elsewhere`（另一台正在跑）。
     * 这两种情况的界面文案必须不同 —— 混成一个"已在其他端处理"会让人以为自己点错了端。
     */
    suspend fun startHandoff(
        node: String,
        profile: String,
        /** true = 用户主动发起（会话详情页的「立即交接」）：不要求先有上下文告警。 */
        manual: Boolean = false,
    ): String? = withContext(Dispatchers.IO) {
        val body = JSONObject().put("profile", profile)
            .put("manual", manual)
            .apply { if (node.isNotBlank()) put("node", node) }
        val o = postSync("/api/v1/handoff/start", body)
        if (o.optBoolean("started")) null
        else o.optString("why").ifBlank { "claimed_elsewhere" }
    }

    /** Mark the handoff handled (finished or dismissed) for every device. */
    suspend fun resolveHandoff(node: String, profile: String) {
        withContext(Dispatchers.IO) {
            val body = JSONObject().put("profile", profile)
                .apply { if (node.isNotBlank()) put("node", node) }
            postSync("/api/v1/handoff/resolve", body)
        }
    }

    /**
     * Model catalogue a node reported for itself (for the per-node handoff config). Empty when the
     * node has not reported yet — the UI then falls back to free text.
     */
    suspend fun models(node: String): List<Pair<String, List<String>>> = withContext(Dispatchers.IO) {
        val rows = getSync("/api/v1/models?node=" + java.net.URLEncoder.encode(node, "UTF-8"))
            .optJSONArray("providers") ?: JSONArray()
        (0 until rows.length()).mapNotNull { i ->
            val p = rows.optJSONObject(i) ?: return@mapNotNull null
            val label = p.optString("label").ifBlank { p.optString("slug") }
            val arr = p.optJSONArray("models") ?: JSONArray()
            val models = (0 until arr.length()).mapNotNull { j -> arr.optString(j).ifBlank { null } }
            if (models.isEmpty()) null else label to models
        }
    }

    /**
     * The profile page's single read: identity, presence, model catalogue and attachment counts in
     * one response. Returns null when the pair is unknown (404) — a page that invented zeros for an
     * unknown chat would look like "this chat has nothing", which is a different fact.
     */
    suspend fun chatDetail(node: String, profile: String): Result<ChatDetail?> = withContext(Dispatchers.IO) {
        fun seg(s: String) = java.net.URLEncoder.encode(s, "UTF-8")
        val resp = try {
            getSync("/api/v1/chats/${seg(node)}/${seg(profile)}")
        } catch (e: GatewayException) {
            // 404 = 网关不认识这一对（会话行已经没了）。页面要能区分"没有这个会话"与"没网"。
            if (e.statusCode == 404) return@withContext Result.success(null)
            return@withContext Result.failure(e)
        }
        val model = resp.optJSONObject("model") ?: JSONObject()
        val providers = model.optJSONArray("providers") ?: JSONArray()
        val catalogue = (0 until providers.length()).mapNotNull { i ->
            val p = providers.optJSONObject(i) ?: return@mapNotNull null
            val label = p.optString("label").ifBlank { p.optString("slug") }
            val arr = p.optJSONArray("models") ?: JSONArray()
            val models = (0 until arr.length()).mapNotNull { j -> arr.optString(j).ifBlank { null } }
            if (models.isEmpty()) null else label to models
        }
        val atts = resp.optJSONObject("counts")?.optJSONObject("attachments") ?: JSONObject()
        val ver = resp.optJSONObject("versions") ?: JSONObject()
        Result.success(
            ChatDetail(
            node = resp.optString("node", node),
            profile = resp.optString("profile", profile),
            online = resp.optBoolean("online"),
            lastSeen = resp.optString("last_seen").ifBlank { null },
            lastSeq = resp.optLong("last_seq"),
            readSeq = resp.optLong("read_seq"),
            modelProviders = catalogue,
            modelFetchedAt = if (model.isNull("fetched_at")) null else model.optLong("fetched_at"),
            attachments = mapOf(
                "image" to atts.optInt("image"),
                "video" to atts.optInt("video"),
                "document" to atts.optInt("document"),
                "archive" to atts.optInt("archive"),
            ),
            versions = ComponentVersions(
                hermes = ver.optString("hermes"),
                plugin = ver.optString("plugin"),
                pluginExpected = ver.optString("plugin_expected"),
            ),
            handoffState = Wire.nullable(resp.optString("handoff_state")),
            )
        )
    }

    suspend fun chatAttachments(
        node: String,
        profile: String,
        bucket: String,
        cursor: String? = null,
        limit: Int = 60,
    ): Result<AttachmentPage> = withContext(Dispatchers.IO) {
        fun seg(s: String) = java.net.URLEncoder.encode(s, "UTF-8")
        val q = buildString {
            append("/api/v1/chats/").append(seg(node)).append('/').append(seg(profile))
            append("/attachments?bucket=").append(seg(bucket)).append("&limit=").append(limit)
            if (!cursor.isNullOrBlank()) append("&cursor=").append(seg(cursor))
        }
        try {
            val resp = getSync(q)
            val arr = resp.optJSONArray("items") ?: JSONArray()
            val items = (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                AttachmentItem(
                    seq = o.optLong("seq"),
                    index = o.optInt("index"),
                    at = o.optString("at").ifBlank { null },
                    name = o.optString("name"),
                    mime = o.optString("mime"),
                    size = if (o.isNull("size")) null else o.optLong("size"),
                    sha256 = o.optString("sha256"),
                    uri = o.optString("uri"),
                    bucket = o.optString("bucket"),
                )
            }
            Result.success(AttachmentPage(items, resp.optString("next").ifBlank { null }))
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun metaCheck(seqs: List<Long>): Map<Long, JSONObject> = withContext(Dispatchers.IO) {
        if (seqs.isEmpty()) return@withContext emptyMap()
        val arr = JSONArray().apply { seqs.forEach { put(it) } }
        val rows = postSync("/api/v1/messages/meta-check", JSONObject().put("seqs", arr))
            .optJSONArray("rows") ?: JSONArray()
        (0 until rows.length()).mapNotNull { i ->
            val o = rows.optJSONObject(i) ?: return@mapNotNull null
            val meta = when (val m = o.opt("meta")) {
                is JSONObject -> m
                is String -> runCatching { JSONObject(m) }.getOrNull()
                else -> null
            } ?: return@mapNotNull null
            o.optLong("seq") to meta
        }.toMap()
    }

    /**
     * One page of history.
     *
     * - `sinceSeq > 0`: everything newer than that cursor, oldest first (catch-up after a gap).
     * - `sinceSeq == 0`: the newest [limit] rows (cold start — "the first N" would freeze a
     *   fresh install at the oldest page).
     * - `beforeSeq > 0`: the [limit] rows just *older* than it, ascending — backward backfill,
     *   so a chat whose floor is above seq 0 can still reach its beginning.
     *
     * [MessagesPage.maxSeq] is the server's current highest seq for the (node, profile) pair,
     * returned with every page so the catch-up poll can tell "up to date" from "my cursor is
     * ahead" WITHOUT a second full-page fetch. Dropping it is what made every idle poll cost a
     * 200-row download (the §8-④ storm).
     *
     * `node` is mandatory since crosstalk PR-1: the gateway answers a node-less request with
     * 400, because profile names are not unique across nodes (every node has a `default`).
     */
    suspend fun messages(
        node: String,
        profile: String,
        sinceSeq: Long = 0,
        beforeSeq: Long? = null,
        limit: Int = 200,
    ): MessagesPage =
        withContext(Dispatchers.IO) {
            val q = buildString {
                append("/api/v1/messages?node=").append(node)
                append("&profile=").append(profile)
                append("&since_seq=").append(sinceSeq)
                append("&limit=").append(limit)
                if (beforeSeq != null && beforeSeq > 0) append("&before_seq=").append(beforeSeq)
            }
            val o = getSync(q)
            // Re-learn the clock on every page: the offset used to be taken once at connect, so a
            // drifted phone clock silently pushed its own bubbles past the replies to them.
            Link.learnServerTime(o.optLong("server_time"))
            val arr: JSONArray = o.optJSONArray("messages") ?: JSONArray()
            val rows = (0 until arr.length()).map { i ->
                val m = arr.getJSONObject(i)
                val at = Wire.nullable(m.optString("at"))
                    ?: Wire.nullable(m.optString("created_at"))
                Message(
                    seq = m.optLong("seq"),
                    msgId = Wire.id(m.optString("msg_id")),
                    direction = m.optString("direction"),
                    text = m.optString("text"),
                    replyTo = Wire.id(m.optString("reply_to")),
                    kind = m.optString("kind"),
                    media = Wire.nullable(m.optString("media")),
                    at = at,
                    deliveredAt = Wire.nullable(m.optString("delivered_at")),
                    agentReadAt = Wire.nullable(m.optString("agent_read_at")),
                    attachments = parseAttachments(m.opt("attachments")),
                    meta = when (val mm = m.opt("meta")) {
                        is JSONObject -> mm
                        is String -> runCatching { JSONObject(mm) }.getOrNull()
                        else -> null
                    },
                    node = m.optString("node_id").ifBlank { null },
                    profile = m.optString("profile").ifBlank { profile },
                    createdAtMs = isoToMillis(at),
                    clientAtMs = m.optLong("client_at_ms").takeIf { it > 0 },
                )
            }
            MessagesPage(rows = rows, maxSeq = o.optLong("max_seq"))
        }

    /** Returns (seq, delivered). `delivered=false` means the node is offline and the message
     *  is queued in the store — it will be drained when the node reconnects. */
    /** Upload one file to the gateway's media store; returns the public URL. */
    companion object {
        /**
         * ISO-8601 → epoch ms; null when absent or unparseable (cache falls back to seq order).
         *
         * The parsing itself lives in `shared/Wire.instant` — this client and the Mac's used to carry
         * their own copies, and the Mac's silently dropped every timestamp because `str(datetime)`
         * writes a space where the ISO `T` belongs. See `WireTimeTest`.
         */
        fun isoToMillis(iso: String?): Long? = cd.hermes.hermeslink.Wire.millis(iso)

        /** Shared by the REST history parser and the WS upsert (both carry the same array). */
        fun parseAttachments(raw: Any?): List<AttachmentRef> {
            val arr = when (raw) {
                is JSONArray -> raw
                // Room-free history rows arrive as a JSON string on some paths.
                is String -> runCatching { JSONArray(raw) }.getOrNull() ?: return emptyList()
                else -> return emptyList()
            }
            return (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val uri = o.optString("uri")
                if (uri.isBlank()) {
                    null
                } else {
                    AttachmentRef(
                        uri = uri,
                        sha256 = o.optString("sha256"),
                        name = o.optString("name").ifBlank { null },
                        mime = o.optString("mime").ifBlank { null },
                        size = o.optLong("size").takeIf { it > 0 },
                    )
                }
            }
        }
    }

    /** 秒传 pre-check: returns the existing media_id when the content is already stored. */
    suspend fun checkMedia(sha256: String): String? = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("sha256", sha256)
        try {
            val out = postSync("/api/v1/media/check", payload)
            // A-501 same class: org.json reads a JSON `null` as the four-character string "null",
            // so an exists=true response without a usable id used to hand "null" back as a real
            // media id — outboxSend then skipped the upload and POSTed `unknown media_id 'null'`
            // (HTTP 400 → terminal FAILED). Wire.id turns that artefact back into "absent", and the
            // caller falls through to a real upload.
            if (out.optBoolean("exists")) Wire.id(out.optString("media_id")) else null
        } catch (e: Exception) {
            // A failed check must not block sending — fall through to a real upload.
            null
        }
    }

    /** Upload bytes; the hash header makes the gateway verify content and dedup by it. */
    /**
     * Upload a file straight from disk (report P1-2).
     *
     * The byte-array overload below is fine for a picture the composer already has in memory;
     * a 50MB log is not. OkHttp streams the body from the file, so the heap holds one buffer,
     * not the whole attachment twice.
     */
    suspend fun uploadMediaFile(
        file: java.io.File,
        contentType: String,
        sha256: String,
        name: String,
    ): String = withContext(Dispatchers.IO) {
        // M-465: 老网关（无分片端点）走整包退化时也要有开始/结果埋点。
        val total = file.length()
        Diagnostics.mediaUpload(MediaResume.UploadEvent("start", 0, total, 0, 0, "in_progress"))
        val request = request("/api/v1/media")
            .header("X-SHA256", sha256)
            // HTTP 头只能放 ASCII：中文文件名（"hermeslink宣传.zip"）直接进头会被 OkHttp 拒掉
            // （"Unexpected char 0x5ba3 at 10 in X-Filename value"，2026-11-02 owner 实测），
            // 于是附件永远卡在 outbox。百分号编码传，网关侧 unquote 还原。
            .header("X-Filename", java.net.URLEncoder.encode(name, "UTF-8").replace("+", "%20"))
            .post(file.asRequestBody(contentType.toMediaTypeOrNull()))
            .build()
        try {
            client.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    throw GatewayException(
                        "HTTP ${resp.code}: ${body.take(200)}",
                        resp.code,
                        MediaResume.classify(resp.code, null).kind,
                    )
                }
                // A-501 same class: a JSON-null media_id would read as the literal "null" and later
                // fail as `unknown media_id 'null'`. A successful upload must name a real id.
                val mid = Wire.id(JSONObject(body).optString("media_id"))
                    ?: throw GatewayException("upload response carried no media_id", 410)
                Diagnostics.mediaUpload(MediaResume.UploadEvent("done", total, total, 1, 0, "ok", mid))
                mid
            }
        } catch (e: GatewayException) {
            Diagnostics.mediaUpload(
                MediaResume.UploadEvent("failed", 0, total, 0, 0, "failed", reason = e.reason),
            )
            throw e
        }
    }

    suspend fun uploadMedia(bytes: ByteArray, contentType: String, sha256: String): String =
        withContext(Dispatchers.IO) {
            val request = request("/api/v1/media")
                .header("X-SHA256", sha256)
                .post(bytes.toRequestBody(contentType.toMediaType()))
                .build()
            client.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) throw GatewayException("HTTP ${resp.code}: ${body.take(200)}", resp.code)
                // A-501 same class: never let a JSON-null media_id round-trip as the string "null".
                Wire.id(JSONObject(body).optString("media_id"))
                    ?: throw GatewayException("upload response carried no media_id", 410)
            }
        }

    private fun queryUploadOffset(uploadId: String): Long? = runCatching {
        getSync("/api/v1/media/session/$uploadId").optLong("offset", 0L)
    }.getOrNull()

    /**
     * 分片 + 断点续传上传（A-377）。
     *
     * 先把 (sha256,total) 交给网关开一个会话，拿回续传偏移；之后按 [MediaResume.CHUNK_BYTES]
     * 逐块 PUT，连接断掉时查一次服务端 offset 接着发——已进网关的字节不再重传，一条拥塞链路
     * 也能把 60 MB 附件推到 100%，而不是每次从 0 重来。失败抛 [GatewayException]，message 是
     * [MediaResume] 归好类的人话（限流/丢包/超时/离线）。
     *
     * 网关没有这个端点（旧版/降级）时退回整包 [uploadMediaFile] —— 兼容退化（H4）。
     */
    suspend fun uploadMediaResumable(
        file: java.io.File,
        contentType: String,
        sha256: String,
        name: String,
    ): String = withContext(Dispatchers.IO) {
        val total = file.length()
        val begin = JSONObject()
            .put("sha256", sha256)
            .put("total", total)
            .put("name", name)
            .put("content_type", contentType)
        val started = try {
            postSync("/api/v1/media/session", begin)
        } catch (e: GatewayException) {
            if (e.statusCode == 404 || e.statusCode == 405) {
                return@withContext uploadMediaFile(file, contentType, sha256, name)
            }
            Diagnostics.mediaUpload(MediaResume.UploadEvent("failed", 0, total, 0, 0, "failed", reason = e.reason))
            throw e
        }
        val uploadId = started.optString("upload_id")
        if (uploadId.isBlank()) return@withContext uploadMediaFile(file, contentType, sha256, name)
        // 服务端**已经**持有的字节数（`begin` 按 (sha256,total) 找回未完成会话并给出 offset）——
        // 这就是断点续传的持久化点：重启/取消后再 begin，服务端仍回这个 offset，客户端绝不回 0
        // (A-391 d)。控制流抽到 MediaResume.uploadLoop，单测钉住「续传不回 0、只成一次」。
        val startOffset = minOf(started.optLong("offset", 0L), total)
        val mediaType = contentType.toMediaTypeOrNull()
        // M-465: every upload event (start/chunk/retry/result/reason) goes to diagnostics, so a
        // failed picture upload can be self-diagnosed instead of showing one opaque line.
        var lastEvent = MediaResume.UploadEvent("start", startOffset, total, 0, 0, "in_progress")
        val emit: (MediaResume.UploadEvent) -> Unit = { e ->
            lastEvent = e
            Diagnostics.mediaUpload(e)
        }
        java.io.RandomAccessFile(file, "r").use { raf ->
            try {
                return@withContext MediaResume.uploadLoop(
                    startOffset = startOffset,
                    total = total,
                    readChunk = { off, len ->
                        ByteArray(len).also {
                            raf.seek(off)
                            raf.readFully(it)
                        }
                    },
                    send = { offset, buf ->
                        val req = request("/api/v1/media/session/$uploadId")
                            .header("X-Offset", offset.toString())
                            .put(buf.toRequestBody(mediaType))
                            .build()
                        try {
                            client.newCall(req).execute().use { resp ->
                                val bodyText = resp.body?.string().orEmpty()
                                val o = runCatching { JSONObject(bodyText) }
                                    .onFailure { HlLog.w("upload", "chunk response not JSON (HTTP ${resp.code}): ${it.message}") }
                                    .getOrNull()
                                when {
                                    resp.code == 409 -> MediaResume.ChunkOutcome.Conflict(
                                        o?.optLong("offset", offset) ?: offset,
                                    )
                                    !resp.isSuccessful -> {
                                        val f = MediaResume.classifyWithReason(resp.code, o?.optString("reason"), null)
                                        // 带上网关的 reason（f.kind 即回执里的 reason），供 diagnostics 照抄。
                                        throw GatewayException(f.message, resp.code, f.kind)
                                    }
                                    else -> {
                                        // A-501 same class: a JSON-null media_id must not read as the
                                        // string "null" (which would be "done" with a bogus id and then
                                        // 400 as `unknown media_id 'null'`). Absent ⇒ still in progress.
                                        val mid = Wire.id(o?.optString("media_id"))
                                        if (mid != null) MediaResume.ChunkOutcome.Done(mid)
                                        else MediaResume.ChunkOutcome.Progress(o?.optLong("offset", offset + buf.size) ?: (offset + buf.size))
                                    }
                                }
                            }
                        } catch (io: java.io.IOException) {
                            // 连接断了：查服务端已收到哪儿，从那儿接着发（查不到就原地重发这块）。
                            val f = MediaResume.classify(0, io)
                            HlLog.w("upload", "chunk failed (${f.kind}): ${io.message}; resuming")
                            MediaResume.ChunkOutcome.Interrupted(queryUploadOffset(uploadId), reason = f.kind)
                        }
                    },
                    onEvent = emit,
                )
            } catch (e: GatewayException) {
                Diagnostics.mediaUpload(
                    lastEvent.copy(phase = "failed", result = "failed", reason = e.reason ?: lastEvent.reason),
                )
                throw e
            }
        }
    }

    /**
     * Stop the turn running in this chat (§15 A2). Returns what the NODE said: true when a turn was
     * actually interrupted, false when nothing was running — a fake success teaches the user that
     * the button does nothing.
     */
    suspend fun stopTurn(node: String, profile: String): Boolean = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("profile", profile).put("node", node)
        val out = postSync("/api/v1/stop", payload)
        out.optBoolean("stopped", false)
    }

    suspend fun send(
        node: String,
        profile: String,
        text: String,
        msgId: String = UUID.randomUUID().toString(),
        media: String? = null,
        /** Server media_ids in the user's staged order (message v2); supersedes [media]. */
        attachmentIds: List<String> = emptyList(),
        /** This install's id, so the gateway skips it in the self-echo broadcast. */
        clientId: String = "",
        /** The message this one answers (§P1-3). Without it the quote header never renders. */
        replyTo: String? = null,
        /**
         * Tap time (epoch ms). The gateway stores it and echoes it in every frame, which is what
         * lets order survive the delayed-send window (report §9-2).
         */
        clientAt: Long? = null,
    ): Pair<Long, Boolean> = withContext(Dispatchers.IO) {
        val t0 = System.nanoTime()
        val traceParams = mapOf(
            "node" to node,
            "profile" to profile,
            "textChars" to text.length,
            "attachments" to attachmentIds.size,
            "replyTo" to (replyTo ?: "-"),
        )
        HlLog.traceEnter("GatewayApi.send", traceParams)
        try {
            // A client-side msg_id makes a retried send idempotent (the gateway dedupes on it) and
            // is what lets the gateway anchor the agent's reply onto this exact message.
            val payload = JSONObject()
                .put("node", node)
                .put("profile", profile)
                .put("text", text)
                .put("msg_id", msgId)
            if (clientId.isNotBlank()) payload.put("client_id", clientId)
            if (!replyTo.isNullOrBlank()) payload.put("reply_to", replyTo)
            if (clientAt != null && clientAt > 0) payload.put("client_at", clientAt)
            if (!media.isNullOrBlank()) payload.put("media", media)
            if (attachmentIds.isNotEmpty()) {
                val arr = JSONArray()
                attachmentIds.forEach { arr.put(JSONObject().put("media_id", it)) }
                payload.put("attachments", arr)
            }
            val out = postSync("/api/v1/send", payload)
            // A duplicate means the server already holds this msg_id: the send HAS succeeded from
            // the client's perspective, whatever `delivered` says about this particular attempt.
            val ok = out.optBoolean("delivered") || out.optBoolean("duplicate")
            out.optLong("seq") to ok
        } finally {
            HlLog.traceExit("GatewayApi.send", traceParams, ms = (System.nanoTime() - t0) / 1_000_000)
        }
    }

    /** Create a tokenless 48h share link for a slice of one conversation. */
    /** host:port targets the gateway will relay to (its allowlist). */
    /** One row of GET /api/v1/nodes — what the gateway knows about a node, not what it guesses. */
    data class NodeInfo(
        val id: String,
        val online: Boolean,
        val agentVersion: String,
        val lastSeen: String,
    )

    suspend fun nodes(): List<NodeInfo> = withContext(Dispatchers.IO) {
        val arr = getSync("/api/v1/nodes").optJSONArray("nodes") ?: JSONArray()
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            NodeInfo(
                id = o.optString("node_id"),
                online = o.optBoolean("online"),
                agentVersion = o.optString("agent_version"),
                lastSeen = o.optString("last_seen"),
            )
        }
    }

    suspend fun relayTargets(): List<String> = withContext(Dispatchers.IO) {
        val arr: JSONArray = getSync("/api/v1/relay/targets").optJSONArray("targets") ?: JSONArray()
        (0 until arr.length()).map { arr.getString(it) }
    }

    /** wss:// URL for the raw TCP relay, e.g. wss://host/relay?target=host:port */
    fun relayUrl(target: String): String {
        val base = baseUrl.trim().trimEnd('/')
        val ws = when {
            base.startsWith("https://") -> "wss://" + base.removePrefix("https://")
            base.startsWith("http://") -> "ws://" + base.removePrefix("http://")
            else -> "wss://$base"
        }
        return "$ws/relay?target=$target"
    }

    /**
     * 远程桌面（VNC）的短票：网关按请求方 origin 签好绝对地址，5 分钟有效。
     *
     * 页面本身是网关下发的 noVNC（和网页小程序同一个 WebView 宿主），客户端只负责换票与加载。
     */
    suspend fun vncUrl(): String = withContext(Dispatchers.IO) {
        getSync("/api/v1/vnc/url").optString("url")
    }

    /**
     * 远程桌面的一次分配：网关那条链路的 [url] + 可选的直连入口 [direct]。
     *
     * 直连入口是节点上报的（手机公网 IPv6 + 中继端口），画面走它就能绕开 VPS 与前置代理两跳。
     * 这里**只解析不选**：地址会随手机重新拨号变化，选哪个必须由调用方真的连一次再定
     * （见 `VncDirectProbe`），"有条目"不等于"连得上"。
     */
    suspend fun vncAllocation(target: String = "m1"): VncAllocation = withContext(Dispatchers.IO) {
        // target 走查询参数：网关按白名单路由到对应的 websockify（m1 直连/隧道、m4 走 tailnet 隧道）。
        // 默认那台不带参数，老版本客户端请求同一条 URL 时行为不变。
        val q = if (target.isBlank() || target == "m1") "" else "?target=" + java.net.URLEncoder.encode(target, "UTF-8")
        parseVncAllocation(getSync("/api/v1/vnc/url" + q))
    }

    /** 网关注明的维护 agent（空串 = 未声明）。与 [manifest] 共用一次请求的形状，但它是标量。 */
    suspend fun maintenanceNode(): String = withContext(Dispatchers.IO) {
        getSync("/api/v1/manifest").optString("maintenance_node", "").trim()
    }

    /**
     * 网关注明的收藏夹会话坐标（`/api/v1/manifest` 的 `favorites`）；未声明或缺字段返回 null。
     *
     * 与 [manifest]/[maintenanceNode] 走同一份清单：`favorites` 是「这条本地会话在哪」的设计真源，
     * 客户端据此在联系人 REST 到达前就知道它的身份（A-502）。
     */
    suspend fun favoritesSession(): FavoritesSession? = withContext(Dispatchers.IO) {
        val o = getSync("/api/v1/manifest").optJSONObject("favorites") ?: return@withContext null
        val node = o.optString("node").trim()
        val profile = o.optString("profile").trim()
        if (node.isBlank() || profile.isBlank()) null
        else FavoritesSession(node, profile, o.optString("title").trim())
    }

    suspend fun manifest(): List<MiniApp> = withContext(Dispatchers.IO) {
        val arr: JSONArray = getSync("/api/v1/manifest").optJSONArray("apps") ?: JSONArray()
        (0 until arr.length()).mapNotNull { i ->
            val o = arr.getJSONObject(i)
            val url = o.optString("url")
            val raw = o.optJSONObject("raw")
            // 没有 url 的条目不是网页小程序：跳过（以前这里放行 `runtime == "lynx"` 的条目，
            // 因为它们的地址是空的、内容走 bundle 接口）。
            if (url.isBlank()) return@mapNotNull null
            MiniApp(
                slug = o.optString("slug"),
                title = o.optString("title").ifBlank { o.optString("slug") },
                url = url,
                node = o.optString("node_id"),
                // A node may describe its own icon in the manifest row it publishes; nothing else
                // is guessed here.
                icon = raw?.optString("icon").orEmpty(),
                runtime = "web",
                publicUrl = raw?.optString("public_url").orEmpty(),
            )
        }
    }

    suspend fun createShare(
        node: String, profile: String, seqFrom: Long, seqTo: Long,
    ): String = withContext(Dispatchers.IO) {
        val payload = JSONObject()
            .put("node", node)
            .put("profile", profile)
            .put("seq_from", seqFrom)
            .put("seq_to", seqTo)
        postSync("/api/v1/shares", payload).optString("url")
    }

    /**
     * Share exactly these messages. The gateway snapshots them by seq, so a selection with gaps
     * does not drag in the messages between the ticks the way a plain range would.
     */
    suspend fun createShareSelected(
        node: String, profile: String, seqs: List<Long>,
    ): String = withContext(Dispatchers.IO) {
        val payload = JSONObject()
            .put("node", node)
            .put("profile", profile)
            .put("seqs", org.json.JSONArray(seqs))
        postSync("/api/v1/shares", payload).optString("url")
    }

    suspend fun audit(sinceSeq: Long = 0): List<AuditEntry> = withContext(Dispatchers.IO) {
        val arr: JSONArray = getSync("/api/v1/audit?since_seq=$sinceSeq&limit=200")
            .optJSONArray("entries") ?: JSONArray()
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            AuditEntry(
                seq = o.optLong("seq"),
                toolName = o.optString("tool_name"),
                resultSummary = o.optString("result_summary"),
            )
        }
    }

    /** Settings → 设备: the devices that may still connect, plus the 30-day active count. */
    suspend fun devices(): Pair<Int, List<DeviceRow>> = withContext(Dispatchers.IO) {
        val o = getSync("/api/v1/devices")
        val arr = o.optJSONArray("devices") ?: JSONArray()
        val rows = (0 until arr.length()).map { i ->
            val d = arr.getJSONObject(i)
            DeviceRow(
                deviceId = d.optString("device_id"),
                kind = d.optString("kind"),
                platform = d.optString("platform"),
                model = d.optString("model"),
                name = d.optString("name"),
                osVersion = d.optString("os_version"),
                appVersion = d.optString("app_version"),
                lastSeen = d.optString("last_seen").ifBlank { null },
                active = d.optBoolean("active"),
                current = d.optBoolean("current"),
                revocable = d.optBoolean("revocable"),
            )
        }
        o.optInt("count", rows.count { it.active }) to rows
    }

    /** Sign another device out. Returns true when the server accepted the revoke. */
    suspend fun revokeDevice(deviceId: String): Boolean = withContext(Dispatchers.IO) {
        postSync("/api/v1/devices/revoke", JSONObject().put("device_id", deviceId)).optBoolean("ok")
    }
}

/**
 * What a pairing code was exchanged for. `deviceId`/`deviceSecret` are blank when the gateway is
 * older than v0.3 (it only ever minted the shared token).
 */
data class PairingResult(
    val server: String,
    val token: String,
    val deviceId: String,
    val deviceSecret: String,
)

/**
 * 配对兑换的瞬时失败重试退避（纯常量，可单测）。长度 = 首次失败后允许的额外重试次数。
 *
 * 由来（M-458）：真实用户路径是「一次点击 → 一次 redeem」。中转腿（Cloudflare 隧道 / nginx 直连腿）
 * 偶发的一次连接抖动会让这一次失败，App 停在 `Connection`，设备门禁 `device_pairing` 的 step 13
 * 随之红（2026-11-26 实测状态行 `Cannot reach the server — retrying`，网关侧读数 0 = 码没被兑换）。
 * 码是**一次性**、只在网关真正处理后才算用掉：所以「请求根本没到」这一类重试是安全的 —— 到了就会
 * 404、不重试、如实报错；没到则重试能把它救回来，用户与门禁都不必再点一次。
 *
 * 只对**网络层**失败（[java.io.IOException]：DNS / TLS / 连接或读取超时）重试；HTTP 4xx/5xx 与
 * 解析错误不重试（网关已经给了答案，或重试结果相同）。有界（次数 + 退避都写死），不无限重试。
 */
internal val PAIR_REDEEM_BACKOFF_MS = longArrayOf(700L, 1500L)

/**
 * R5: exchange a 6-character pairing code for the app token.
 *
 * Top-level rather than a [GatewayApi] method on purpose: at pairing time nothing is configured yet, so
 * there is no client and no token to build one with — the code itself is the credential for this one call.
 * The gateway answers once per code and returns the same app token the manual form would have required.
 */
suspend fun redeemPairing(serverUrl: String, code: String): PairingResult = withContext(Dispatchers.IO) {
    val base = serverUrl.trim().trimEnd('/')
    if (base.isBlank()) throw GatewayException("server url is empty")
    val body = JSONObject().put("code", code.trim().uppercase())
    val req = okhttp3.Request.Builder()
        .url("$base/api/v1/pairing/redeem")
        .post(body.toString().toByteArray().toRequestBody("application/json; charset=utf-8".toMediaType()))
        .build()
    var networkFailure: java.io.IOException? = null
    // 首次 + PAIR_REDEEM_BACKOFF_MS.size 次重试：网络层失败才循环，其余失败立刻抛出。
    for (attempt in 0..PAIR_REDEEM_BACKOFF_MS.size) {
        try {
            val result = Http.rest().newCall(req).execute().use { resp ->
                val text = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    val why = if (resp.code == 404) "code not valid" else "HTTP ${resp.code}: ${text.take(120)}"
                    throw GatewayException(why, resp.code)
                }
                parsePairingResponse(text, base)
            }
            Diagnostics.note("pair.redeem", "ok $base")
            return@withContext result
        } catch (e: java.io.IOException) {
            networkFailure = e
            if (attempt < PAIR_REDEEM_BACKOFF_MS.size) {
                Diagnostics.note("pair.redeem",
                    "network retry ${attempt + 1}/${PAIR_REDEEM_BACKOFF_MS.size}: ${e.message ?: e::class.java.simpleName}")
                delay(PAIR_REDEEM_BACKOFF_MS[attempt])
            }
        }
    }
    Diagnostics.note("pair.redeem", "failed: ${networkFailure?.message ?: "unknown"}")
    throw networkFailure ?: GatewayException("pairing failed")
}

/**
 * `/api/v1/vnc/url` 的响应 → [VncAllocation]。
 *
 * 缺 ws 或 health 的条目直接丢掉：它们是"上报过但描述不全"，留着只会让客户端拼出一个
 * 连不上也探不了的地址。空列表是正常状态（没有节点上报过直连入口）。
 */
internal fun parseVncAllocation(o: JSONObject): VncAllocation {
    val arr = o.optJSONArray("direct") ?: JSONArray()
    return VncAllocation(
        url = o.optString("url"),
        direct = (0 until arr.length()).mapNotNull { i ->
            val d = arr.optJSONObject(i) ?: return@mapNotNull null
            val ws = d.optString("ws")
            val health = d.optString("health")
            if (ws.isBlank() || health.isBlank()) return@mapNotNull null
            VncDirect(
                device = d.optString("device"),
                ws = ws,
                health = health,
                pin = d.optString("pin"),
                ageS = d.optInt("age_s"),
            )
        },
    )
}

/**
 * 解析兑换响应（纯函数，可单测）。
 *
 * 安全约束记在这里，别让下一个人"顺手"改回去：**v0.3 起网关不再下发共享 app token**
 * ——发出去就等于把不可吊销的 owner 凭据交给每台设备。兑换只给设备身份
 * （`device_id` + `device_secret`），客户端后续全部用 `id.secret`。
 *
 * 因此判据必须是"设备身份或旧 token 至少有一个"，而不是"必须有 token"；
 * 后者会让所有新设备配对失败，而网关明明回了 200。
 */
internal fun parsePairingResponse(text: String, base: String): PairingResult {
    val o = JSONObject(text)
    val token = o.optString("token")
    val deviceId = o.optString("device_id").trim()
    val secret = o.optString("device_secret").trim()
    if (token.isBlank() && (deviceId.isBlank() || secret.isBlank())) {
        throw GatewayException("pairing returned no credential")
    }
    return PairingResult(
        server = o.optString("server").ifBlank { base },
        token = token,
        deviceId = deviceId,
        deviceSecret = secret,
    )
}

/**
 * 配对成功后该把哪个地址写进 `store.server`。
 *
 * #174 的本意是"用调用方给的地址，不依赖 redeem 回显"（commit 2db9aa6）。回显只是网关自报的
 * 门牌（`settings.public_url`；staging 是 Cloudflare 隧道），而调用方给的地址是**操作者特意选的**：
 * 设备门禁的投放口 `--es hl_server <直连腿>`、设置页里用户手输的地址。回显优先会把这些拽回隧道，
 * 于是"直连腿 40ms 连上"被换成隧道 25s 握手超时/证书不受 pin（实测 2026-11-26：
 * `socket failed: SSLHandshakeException: gateway certificate is not pinned` → 设备门禁拿不到 hello.ack）。
 *
 * 调用方地址非空就先用它；真为空（老网关不回显调用方）才退回回显。
 */
internal fun serverAfterPairing(provided: String, echoed: String): String =
    provided.trim().ifBlank { echoed.trim() }