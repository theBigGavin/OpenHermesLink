package cd.hermes.hermeslink

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.FilterChip
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.ui.Ux
import cd.hermes.hermeslink.ui.presenceText
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch

/** 用户在模型目录里选中的一项：provider 与 model 一起记住，换模型命令要带 provider。 */
internal data class ModelChoice(val provider: String, val model: String)

/**
 * 某一行是否就是当前选中的模型。
 *
 * 模型身份是 (provider, model) 二元组，只比模型名会让重名模型跨 provider 串选。
 */
internal fun isModelChosen(current: Pair<String, String>?, label: String, model: String): Boolean =
    current?.first == label && current?.second == model

/**
 * 一条会话的详情页（设计：`docs/PROFILE-PAGE.md`，story S2 = 动作区）。
 *
 * 支撑什么决策：这条会话现在是什么状态、要不要交接、要换成哪个模型、它带过哪些附件。
 *
 * 两条硬规矩：
 *  * **读数来自服务端真相**：身份/在线/最近活动/模型目录/附件计数全部来自一个聚合端点，
 *    页面不拼接三个接口（拼出来的数字必然来自三个时刻）；只有"正在运行"取实时帧 ——
 *    REST 里的 run 状态渲染时就已过期。
 *  * **动作用已有的机制**：换模型 = 发一条 `/model <id> --provider <provider>` 消息，交接 = `handoff/start`（网关执行、
 *    逐步广播），取证 = 已有诊断通道（收件人是网关声明的维护 agent）。这个页面自己不带状态机。
 *
 * 当前模型只有 `/model` 卡片能证实时才显示；没有就说"未知"，不拿节点配置里的默认模型冒充
 * ——`/model` 只作用于当前会话，config.yaml 不会跟着变。
 */
@Composable
fun ProfileScreen(node: String, profile: String, onBack: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    val hkey = "$node/$profile"

    var detail by remember { mutableStateOf<ChatDetail?>(null) }
    var missing by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var picking by remember { mutableStateOf(false) }
    var confirmHandoff by remember { mutableStateOf(false) }
    var confirmModel by remember { mutableStateOf<ModelChoice?>(null) }
    var busy by remember { mutableStateOf(false) }
    // 断网时用最近一次成功的读数，并明确标出快照时间（三种空状态之一：离线快照）。
    var snapshotAtMs by remember { mutableStateOf<Long?>(null) }
    // 当前模型只能从节点给的 `/model` 卡片里认（`Link.currentModel`），随页面读数一起刷新。
    var current by remember { mutableStateOf<Pair<String, String>?>(null) }

    suspend fun load() {
        error = null
        Link.chatDetail(node, profile).fold(
            onSuccess = { d ->
                missing = d == null
                detail = d
                snapshotAtMs = null
                if (d != null) {
                    ProfileSnapshot.save(ctx, d)
                    // 页面一打开就用服务端状态对齐按钮门控：别赌那条广播我收到过。
                    Link.applyHandoffState(node, profile, d.handoffState)
                }
            },
            onFailure = { e ->
                error = e.message ?: e::class.java.simpleName
                // 先看本机快照：有就显示它并标明"快照 · N 分钟前"，没有就明说没有，
                // 绝不让"没连上"读成"这条会话什么都没有"。
                ProfileSnapshot.load(ctx, node, profile)?.let { (d, at) ->
                    detail = d
                    snapshotAtMs = at
                }
            },
        )
        current = try {
            Link.currentModel(node, profile)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            null
        }
        // The node answers asynchronously as an `op=runtime` frame; `load()` above seeds the card
        // fallback, the live frame (or the next screen entry) overrides it via displayCurrent.
        Link.requestRuntime(node, profile)
    }

    LaunchedEffect(node, profile) { load() }

    // issue #21: the runtime frame is the live source; the card scan in `current` is the cold-start
    // fallback. Reading the reactive map here makes the badge follow a `/model` switch on another
    // device without re-entering the page.
    val liveModel = Link.runtimeModels[hkey]
    val displayCurrent = liveModel?.let { it.provider to it.model } ?: current

    val hState = Link.handoffState[hkey]
    val hStep = Link.handoffStep[hkey]
    // 助手是否正在跑这一轮（"正在输入"）。主动交接的唯一前提：别在它干活时插队。
    val agentWorking = Link.isTyping(node, profile)
    val hNote = Link.handoffNote[hkey].orEmpty()
    val running = Link.isTyping(node, profile)
    val unread = Link.unreadCounts[hkey] ?: 0
    val outboxFlow = remember(node, profile) {
        Link.outboxOrNull()?.observe(node, profile) ?: flowOf(emptyList())
    }
    val queued by outboxFlow.collectAsState(initial = emptyList())
    val title = Link.contacts.firstOrNull { it.node == node && it.profile == profile }
        ?.displayTitle ?: Contact.displayTitle(node, profile)

    val modelChoice = confirmModel

    if (picking) {
        val catalogue = detail?.modelProviders.orEmpty()
        ModelPickerPage(
            catalogue = catalogue,
            current = displayCurrent,
            onBack = { picking = false },
            onPick = { choice ->
                picking = false
                confirmModel = choice
            },
        )
        return
    }

    AppScaffold(
        embedded = false,
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            AppTopBar(
                title = title,
                subtitle = node,
                embedded = false,
                onBack = onBack,
            )
        },
    ) { padding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(
                start = Ux.spaceMd, end = Ux.spaceMd, top = Ux.spaceSm, bottom = Ux.spaceXl,
            ),
            verticalArrangement = Arrangement.spacedBy(Ux.spaceMd),
        ) {
            item {
                IdentityCard(
                    profile = profile,
                    node = node,
                    // #109/A-364: the presence comes from the ONE source (Link.contacts), never from
                    // /api/v1/nodes' `detail.online` — two endpoints could disagree and this card
                    // used to be the one that did. A missing row reads "unknown", NOT "offline".
                    presence = nodePresence(Link.contacts, node, profile),
                    lastSeen = detail?.lastSeen,
                )
            }
            item {
                StateCard(
                    current = displayCurrent,
                    reportedAtSec = detail?.modelFetchedAt,
                    snapshotAtMs = snapshotAtMs,
                    running = running,
                    unread = unread,
                    queued = queued.size,
                    missing = missing,
                    error = error,
                    onRetry = { scope.launch { load() } },
                )
            }
            item {
                ComponentsCard(detail?.versions ?: ComponentVersions())
            }
            item {
                SectionLabel(stringResource(R.string.profile_actions))
                Surface(
                    shape = RoundedCornerShape(Ux.spaceSm),
                    color = MaterialTheme.colorScheme.surfaceContainer,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column {
                        ProfileActionRow(
                            label = stringResource(R.string.profile_switch_model),
                            value = displayCurrent?.second
                                ?: stringResource(R.string.profile_model_unknown),
                            enabled = detail != null && !busy,
                            onClick = { picking = true },
                        )
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        ProfileActionRow(
                            label = stringResource(R.string.profile_diagnostics),
                            value = Link.maintenanceNodeOrBlank().ifBlank {
                                stringResource(R.string.profile_no_maintenance)
                            },
                            enabled = !busy,
                            onClick = {
                                scope.launch {
                                    val sent = runCatching { Link.sendDiagnosticsToChat() }
                                    val ok = sent.getOrDefault(false)
                                    val why = sent.exceptionOrNull()?.message
                                    snackbar.showSnackbar(
                                        when {
                                            ok -> ctx.getString(R.string.profile_diagnostics_sent)
                                            why != null -> ctx.getString(
                                                R.string.profile_diagnostics_failed, why
                                            )
                                            else -> ctx.getString(
                                                R.string.profile_diagnostics_failed,
                                                ctx.getString(R.string.profile_no_maintenance),
                                            )
                                        }
                                    )
                                }
                            },
                        )
                    }
                }
            }
            // 交接单独一张卡，与上面的高频动作隔开：不可逆、影响整条会话，行首红色。
            item {
                Surface(
                    shape = RoundedCornerShape(Ux.spaceSm),
                    color = MaterialTheme.colorScheme.errorContainer,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    ProfileActionRow(
                        label = stringResource(R.string.handoff_start),
                        value = when {
                            hNote.isNotBlank() -> hNote
                            hStep != null || hState == "running" ->
                                stringResource(R.string.profile_handoff_running)
                            // 「立即交接」是用户手里的主动权：**不要求**先有上下文告警（那是智能
                            // 交接的触发条件），助手在干活也不拦——交接序列第一步本来就是停当前
                            // 回合，拦下来只会让用户多点一次。这里只把"会先停它"说清楚
                            // （owner 2026-11-02：主动权交给用户）。
                            agentWorking ->
                                stringResource(R.string.profile_handoff_busy)
                            else -> stringResource(R.string.profile_handoff_sub)
                        },
                        enabled = hStep == null && !busy && hState != "running",
                        danger = true,
                        onClick = { confirmHandoff = true },
                    )
                }
            }
            item {
                AttachmentsSection(
                    node = node,
                    profile = profile,
                    counts = detail?.attachments.orEmpty(),
                    ready = detail != null,
                )
            }
        }
    }

    if (confirmHandoff) {
        AlertDialog(
            onDismissRequest = { confirmHandoff = false },
            title = { Text(stringResource(R.string.profile_handoff_confirm_title)) },
            text = { Text(stringResource(R.string.profile_handoff_confirm_body)) },
            confirmButton = {
                TextButton(onClick = {
                    confirmHandoff = false
                    busy = true
                    scope.launch {
                        // 认领在网关（CAS）：抢输的一端会立刻被广播改成"已在其他端处理"。
                        // manual=true：用户主动发起，网关不需要先有上下文告警。
                        val ok = runCatching { Link.startHandoff(node, profile, manual = true) }
                            .onFailure { e -> error = e.message }
                            .getOrDefault(false)
                        busy = false
                        snackbar.showSnackbar(
                            ctx.getString(
                                when {
                                    ok -> R.string.profile_handoff_claimed
                                    // 没抢到的三种真相说清楚：别处在跑 / 根本没有待交接 / 请求没发出去。
                                    Link.lastHandoffRefusal == "no_pending" ->
                                        R.string.profile_handoff_none
                                    Link.lastHandoffRefusal == "request_failed" ->
                                        R.string.err_generic
                                    else -> R.string.profile_handoff_lost
                                }
                            )
                        )
                    }
                }) { Text(stringResource(R.string.profile_handoff_confirm_action)) }
            },
            dismissButton = {
                TextButton(onClick = { confirmHandoff = false }) {
                    Text(stringResource(R.string.cancel))
                }
            },
        )
    }

    if (modelChoice != null) {
        AlertDialog(
            onDismissRequest = { confirmModel = null },
            title = { Text(stringResource(R.string.profile_model_confirm_title)) },
            text = {
                Text(
                    stringResource(
                        R.string.profile_model_confirm_body,
                        modelChoice.model,
                        title,
                    )
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    val wanted = modelChoice
                    confirmModel = null
                    busy = true
                    scope.launch {
                        val outcome = Link.switchModel(node, profile, wanted.model, wanted.provider)
                        busy = false
                        outcome.fold(
                            onSuccess = {
                                // 模型目录要重读：节点在下一帧 `models` 里才会带上新值。
                                scope.launch { load() }
                                snackbar.showSnackbar(
                                    ctx.getString(R.string.profile_model_requested, wanted.model)
                                )
                            },
                            onFailure = { e ->
                                snackbar.showSnackbar(
                                    ctx.getString(
                                        R.string.profile_model_failed,
                                        e.message ?: e::class.java.simpleName,
                                    )
                                )
                            },
                        )
                    }
                }) { Text(stringResource(R.string.profile_confirm)) }
            },
            dismissButton = {
                TextButton(onClick = { confirmModel = null }) {
                    Text(stringResource(R.string.cancel))
                }
            },
        )
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(
        text = text,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary,
    )
}

/**
 * 身份段（只读）：profile 作标题、node 作副行。
 *
 * 同名 `default` 在 5 台 node 上都有，只显示 profile 等于没说对象是谁（多节点同名那次串台
 * 就是这条教训）。最近活动时间右侧对齐，缺失时写"没有记录"而不是留白。
 */
@Composable
private fun IdentityCard(profile: String, node: String, presence: NodePresence, lastSeen: String?) {
    val yesterday = stringResource(R.string.yesterday)
    val age = relativeTime(lastSeen, yesterday)
    Surface(
        shape = RoundedCornerShape(Ux.spaceSm),
        color = MaterialTheme.colorScheme.surfaceContainer,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(Ux.spaceMd), verticalArrangement = Arrangement.spacedBy(Ux.space2xs)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = profile,
                    style = MaterialTheme.typography.titleMedium,
                    color = MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.weight(1f),
                )
                Text(
                    text = age ?: stringResource(R.string.profile_never),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = node,
                    style = MaterialTheme.typography.labelMedium,
                    fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.weight(1f),
                )
                // A-364: four-state word (the age is already printed top-right, so no second
                // last-active stamp here). online is the only state that earns the accent colour.
                val label = presenceText(presence, null, yesterday)
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelSmall,
                    color = if (presence == NodePresence.ONLINE) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    },
                )
            }
        }
    }
}

/**
 * 状态段（只读）：当前模型 + 提供商 + 上报时间、run 状态、未读与发送队列。
 *
 * 模型上报时间必须可见：节点目录可能几小时前就停了，静默展示旧值会让人以为刚换过模型。
 */
@Composable
private fun StateCard(
    current: Pair<String, String>?,
    reportedAtSec: Long?,
    snapshotAtMs: Long?,
    running: Boolean,
    unread: Int,
    queued: Int,
    missing: Boolean,
    error: String?,
    onRetry: () -> Unit,
) {
    Surface(
        shape = RoundedCornerShape(Ux.spaceSm),
        color = MaterialTheme.colorScheme.surfaceContainer,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(Ux.spaceMd), verticalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            SectionLabel(stringResource(R.string.profile_state))
            if (snapshotAtMs != null) {
                // 快照不是现状：写清时间，别让旧读数冒充刚取到的事实。
                Text(
                    stringResource(
                        R.string.profile_snapshot,
                        minutesAgo(snapshotAtMs),
                    ),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            when {
                missing -> Text(
                    stringResource(R.string.profile_not_found),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                error != null -> Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = stringResource(R.string.profile_load_failed, error),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = onRetry) { Text(stringResource(R.string.profile_retry)) }
                }
            }
            StatusLine(
                label = stringResource(R.string.profile_model),
                value = current?.second ?: stringResource(R.string.profile_model_unknown),
            )
            if (current != null) {
                StatusLine(
                    label = stringResource(R.string.profile_provider),
                    value = current.first.ifBlank { "—" },
                )
            }
            StatusLine(
                label = stringResource(R.string.profile_reported),
                value = reportedAge(reportedAtSec),
            )
            StatusLine(
                label = stringResource(R.string.profile_run),
                value = if (running) {
                    stringResource(R.string.profile_run_running)
                } else {
                    stringResource(R.string.profile_run_idle)
                },
            )
            StatusLine(
                label = stringResource(R.string.profile_queue),
                value = stringResource(R.string.profile_queue_value, unread, queued),
            )
        }
    }
}

/**
 * 组件版本（只读）：这台节点跑的 Hermes 核心与 HermesLink 插件。
 *
 * 为什么要有：`agent_version` 一直是**插件**版本，核心版本没人上报 —— 于是"这台机器该不该升"
 * 只能靠人记。两行都显示，并用网关的仓库副本判"插件落后"（同一套 `<版本>+<代码哈希>` 口径，
 * 版本相同就等于跑同一份代码）。核心版本带 `.dirty` 是本地有未提交补丁，升级前要人判断。
 */
@Composable
private fun ComponentsCard(versions: ComponentVersions) {
    Surface(
        shape = RoundedCornerShape(Ux.spaceSm),
        color = MaterialTheme.colorScheme.surfaceContainer,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(Ux.spaceMd), verticalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            SectionLabel(stringResource(R.string.profile_components))
            StatusLine(
                label = stringResource(R.string.profile_ver_hermes),
                value = versions.hermes.ifBlank { stringResource(R.string.profile_ver_unknown) },
            )
            if (versions.hermesDirty) {
                Text(
                    stringResource(R.string.profile_hermes_dirty),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            StatusLine(
                label = stringResource(R.string.profile_ver_plugin),
                value = versions.plugin.ifBlank { stringResource(R.string.profile_ver_unknown) },
            )
            if (versions.pluginBehind) {
                Text(
                    stringResource(R.string.profile_plugin_behind, versions.pluginExpected),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
        }
    }
}

@Composable
private fun StatusLine(label: String, value: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.weight(1f),
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurface,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** 一行一个动作：整行可点，右侧是当前值（设置页同一条规矩：看与做不进同一张卡）。 */
@Composable
private fun ProfileActionRow(
    label: String,
    value: String,
    enabled: Boolean,
    danger: Boolean = false,
    onClick: () -> Unit,
) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        color = androidx.compose.ui.graphics.Color.Transparent,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = Ux.rowMin)
                .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceXs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.bodyLarge,
                color = when {
                    !enabled -> MaterialTheme.colorScheme.onSurfaceVariant
                    danger -> MaterialTheme.colorScheme.error
                    else -> MaterialTheme.colorScheme.onSurface
                },
                modifier = Modifier.weight(1f),
            )
            // 右侧当前值必须让出宽度：不给 weight 时长值（"Write a handoff document, open a new
            // session and resume"）会把左边的标签挤成竖排，一个字一行（实测截图即如此）。
            Text(
                text = value,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                textAlign = androidx.compose.ui.text.style.TextAlign.End,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
        }
    }
}

/**
 * 附件：四个 tab（各自带服务端计数）、每页 60、点开走已有查看器。
 *
 * 计数与列表必须同源：两个数字都来自网关的同一套分桶判据，客户端不再自己判扩展名 ——
 * 否则"计数说 77 张、翻页只有 70 张"这种账对不上，且只有某类扩展名才会触发。
 */
@Composable
private fun AttachmentsSection(
    node: String,
    profile: String,
    counts: Map<String, Int>,
    ready: Boolean,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var bucket by remember { mutableStateOf("image") }
    var items by remember { mutableStateOf<List<AttachmentItem>>(emptyList()) }
    var cursor by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(false) }
    var loadedOnce by remember { mutableStateOf(false) }
    var failure by remember { mutableStateOf<String?>(null) }
    var viewerIndex by remember { mutableStateOf<Int?>(null) }
    var preview by remember { mutableStateOf<AttachmentRef?>(null) }

    suspend fun page(reset: Boolean) {
        if (loading || !ready) return
        if (!reset && cursor == null) return
        loading = true
        val result = Link.chatAttachments(node, profile, bucket, if (reset) null else cursor)
        loading = false
        result.fold(
            onSuccess = { p ->
                items = if (reset) p.items else items + p.items
                cursor = p.next
                loadedOnce = true
                failure = null
            },
            onFailure = { e ->
                failure = e.message ?: e::class.java.simpleName
                loadedOnce = true
            },
        )
    }

    LaunchedEffect(node, profile, bucket, ready) {
        if (!ready) return@LaunchedEffect
        items = emptyList()
        cursor = null
        loadedOnce = false
        failure = null
        page(reset = true)
    }

    Surface(
        shape = RoundedCornerShape(Ux.spaceSm),
        color = MaterialTheme.colorScheme.surfaceContainer,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(Ux.spaceMd), verticalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            SectionLabel(stringResource(R.string.profile_attachments))
            Row(
                Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(Ux.space2xs),
            ) {
                listOf(
                    "image" to R.string.profile_att_image,
                    "video" to R.string.profile_att_video,
                    "document" to R.string.profile_att_document,
                    "archive" to R.string.profile_att_archive,
                ).forEach { (key, labelRes) ->
                    FilterChip(
                        selected = bucket == key,
                        onClick = { bucket = key },
                        label = {
                            Text("${stringResource(labelRes)} ${counts[key] ?: 0}")
                        },
                    )
                }
            }
            when {
                !ready -> Text(
                    stringResource(R.string.profile_attachments_offline),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                failure != null && items.isEmpty() -> Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        stringResource(R.string.profile_load_failed, failure.orEmpty()),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = { scope.launch { page(reset = true) } }) {
                        Text(stringResource(R.string.profile_retry))
                    }
                }
                !loadedOnce && loading -> Text(
                    stringResource(R.string.profile_loading),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                items.isEmpty() -> Text(
                    stringResource(R.string.profile_attachments_none),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                else -> {
                    if (bucket == "image") {
                        val urls = items.map { Link.mediaUrl(it.uri) ?: it.uri }
                        // 查看器按**时间顺序**翻页（旧 → 新），与对话里点开图片时的翻页方向一致
                        // （A-383 入口①）；网格本身仍是服务端的时间倒序（新 → 旧），先看到最近的。
                        // 服务端 `attachments_batch` 按 seq DESC 出页，所以这里翻回来喂查看器：
                        // 否则点最旧的一张（列表末位）再左滑是"没有下一张"，滑不动。
                        val viewerUrls = urls.asReversed()
                        items.chunked(3).forEachIndexed { rowIdx, rowItems ->
                            Row(horizontalArrangement = Arrangement.spacedBy(Ux.space2xs)) {
                                rowItems.forEachIndexed { col, item ->
                                    val gridIndex = rowIdx * 3 + col
                                    cd.hermes.hermeslink.ui.RetryableAsyncImage(
                                        url = urls[gridIndex],
                                        contentDescription = item.name,
                                        modifier = Modifier
                                            .weight(1f)
                                            .height(88.dp)
                                            .clip(RoundedCornerShape(Ux.spaceSm)),
                                        contentScale = androidx.compose.ui.layout.ContentScale.Crop,
                                        onClick = { viewerIndex = urls.size - 1 - gridIndex },
                                    )
                                }
                                repeat(3 - rowItems.size) { Spacer(Modifier.weight(1f)) }
                            }
                        }
                        viewerIndex?.let { idx ->
                            ImageViewerDialog(images = viewerUrls, startIndex = idx) { viewerIndex = null }
                        }
                    } else {
                        val refs = items.map {
                            AttachmentRef(
                                uri = it.uri,
                                sha256 = it.sha256,
                                name = it.name,
                                mime = it.mime.ifBlank { null },
                                size = it.size,
                            )
                        }
                        items.forEachIndexed { i, item ->
                            Surface(
                                onClick = {
                                    val ref = refs[i]
                                    if (textKindOf(ref.name, ref.mime) != null) {
                                        preview = ref
                                    } else {
                                        scope.launch { openExternally(ctx, ref) }
                                    }
                                },
                                color = androidx.compose.ui.graphics.Color.Transparent,
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Row(
                                    Modifier
                                        .fillMaxWidth()
                                        .heightIn(min = Ux.rowMin)
                                        .padding(vertical = Ux.space2xs),
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        text = item.name.ifBlank { item.uri },
                                        style = MaterialTheme.typography.bodyMedium,
                                        color = MaterialTheme.colorScheme.onSurface,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f),
                                    )
                                    Text(
                                        text = item.size?.let { formatSize(it) } ?: "",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                        preview?.let { ref ->
                            TextPreviewDialog(
                                ref = ref,
                                onDismiss = { preview = null },
                                onOpenExternal = {
                                    preview = null
                                    scope.launch { openExternally(ctx, ref) }
                                },
                            )
                        }
                    }
                    if (cursor != null) {
                        TextButton(
                            onClick = { scope.launch { page(reset = false) } },
                            enabled = !loading,
                        ) { Text(stringResource(R.string.profile_load_more)) }
                    }
                }
            }
        }
    }
}

/** 二级页：节点上报的模型目录（越权与本地配置都不在这里发生，选中只是发一条 `/model`）。 */
@Composable
private fun ModelPickerPage(
    catalogue: List<Pair<String, List<String>>>,
    current: Pair<String, String>?,
    onBack: () -> Unit,
    onPick: (ModelChoice) -> Unit,
) {
    AppScaffold(
        embedded = false,
        topBar = {
            AppTopBar(
                title = stringResource(R.string.profile_switch_model),
                subtitle = current?.let { "${it.second} · ${it.first}" },
                embedded = false,
                onBack = onBack,
            )
        },
    ) { padding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(
                start = Ux.spaceMd, end = Ux.spaceMd, top = Ux.spaceSm, bottom = Ux.spaceXl,
            ),
        ) {
            if (catalogue.isEmpty()) {
                item {
                    Text(
                        stringResource(R.string.profile_model_empty),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            catalogue.forEach { (label, models) ->
                item(key = "p:$label") {
                    Text(
                        text = label,
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.padding(top = Ux.spaceSm, bottom = Ux.space2xs),
                    )
                }
                models.forEachIndexed { index, model ->
                    // 模型身份是 (provider, model) 二元组，只比模型名会让重名模型跨 provider 串选。
                    val chosen = isModelChosen(current, label, model)
                    item(key = "m:$label:$index") {
                        Surface(
                            onClick = { onPick(ModelChoice(label, model)) },
                            color = androidx.compose.ui.graphics.Color.Transparent,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .heightIn(min = Ux.rowMin)
                                .padding(horizontal = Ux.spaceXs, vertical = Ux.space2xs),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = model,
                                style = MaterialTheme.typography.bodyMedium,
                                fontFamily = FontFamily.Monospace,
                                color = if (chosen) MaterialTheme.colorScheme.primary
                                else MaterialTheme.colorScheme.onSurface,
                                modifier = Modifier.weight(1f),
                            )
                            if (chosen) {
                                Text(
                                    text = stringResource(R.string.card_model_current_tag),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.primary,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
}

/**
 * 节点目录"多久以前上报的"。
 *
 * 这个数字是页面可信度的一半：目录过期时，用户看到的模型列表可能已经和节点实际不符，
 * 所以宁可写出"最后上报 N 分钟前"，也不把旧值安静地当现状。
 */
@Composable
private fun reportedAge(seconds: Long?): String {
    if (seconds == null || seconds <= 0L) return stringResource(R.string.profile_reported_never)
    val ageMin = ((System.currentTimeMillis() / 1000L) - seconds) / 60L
    return when {
        ageMin < 1L -> stringResource(R.string.profile_reported_just_now)
        ageMin < 60L -> stringResource(R.string.profile_reported_minutes, ageMin)
        else -> stringResource(R.string.profile_reported_hours, ageMin / 60L)
    }
}

/** 快照年龄（分钟）。0 = 刚刚取的，不回退成负数（时钟被改过时也要能显示）。 */
private fun minutesAgo(savedAtMs: Long): Long {
    val delta = System.currentTimeMillis() - savedAtMs
    return (delta / 60_000L).coerceAtLeast(0L)
}

/** 附件大小；`ChatScreen` 里那份是 private，这里各写一份小的，只为一行显示。 */
private fun formatSize(bytes: Long): String = when {
    bytes >= 1_048_576L -> "%.1f MB".format(bytes / 1_048_576.0)
    bytes >= 1024L -> "%.0f KB".format(bytes / 1024.0)
    else -> "$bytes B"
}
