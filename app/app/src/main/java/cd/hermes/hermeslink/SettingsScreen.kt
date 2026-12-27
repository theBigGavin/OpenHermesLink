package cd.hermes.hermeslink

import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material3.AlertDialog
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.FilterChip
import androidx.compose.material.icons.filled.Check
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.HorizontalDivider
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.produceState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.password
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.ui.Ux
import kotlinx.coroutines.launch

/**
 * Settings is a reading column, not a chat pane: keep the old 840dp measure here. The chat itself
 * has no cap (owner, 2026-11-06) — this constant is deliberately local so it cannot be mistaken for
 * the shared layout rule again.
 */
private const val SETTINGS_READING_MAX_DP = 840

/**
 * Connection state as one chip: a coloured dot, which path is live (direct or tunnel) and the
 * state word. Previously this was two loose grey texts reading "direct 已连接" — the path was
 * hardcoded English inside a Chinese UI and the state colour was buried in the alpha.
 */
@Composable
internal fun ConnectionChip(
    state: LinkState,
    retryIn: Long,
    direct: Boolean,
    showPath: Boolean,
) {
    val dot = when (state) {
        LinkState.LINKED -> MaterialTheme.colorScheme.primary
        LinkState.CONNECTING -> MaterialTheme.colorScheme.tertiary
        LinkState.OFFLINE -> MaterialTheme.colorScheme.error
        LinkState.UNCONFIGURED -> MaterialTheme.colorScheme.outline
    }
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(percent = 50))
            .background(MaterialTheme.colorScheme.surfaceContainerHigh)
            .padding(horizontal = Ux.spaceXs, vertical = Ux.space2xs),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(Ux.space2xs),
    ) {
        Box(
            Modifier
                .size(6.dp)
                .clip(CircleShape)
                .background(dot)
        )
        val label = buildString {
            if (showPath) {
                append(stringResource(if (direct) R.string.path_direct else R.string.path_tunnel))
                append(" · ")
            }
            append(stateLabel(state, retryIn))
        }
        Text(
            label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
        )
    }
}

@Composable
private fun stateLabel(state: LinkState, retryIn: Long): String {
    // N10: a gateway-announced restart outranks the raw socket state — "restarting" is the truth,
    // "offline" would only be the symptom.
    val slot = RestartNotice.slot(state, Link.restartNoticeAtMs.value, System.currentTimeMillis())
    val base = stringResource(
        when {
            slot == ConnectionSlot.RESTARTING -> R.string.chat_state_restarting
            state == LinkState.CONNECTING -> R.string.state_connecting
            state == LinkState.LINKED -> R.string.state_linked
            state == LinkState.OFFLINE -> R.string.state_offline
            else -> R.string.state_unconfigured
        }
    )
    return if (retryIn > 0 && state != LinkState.LINKED) {
        stringResource(R.string.state_with_retry, base, retryIn.toInt())
    } else {
        base
    }
}


// ---------------------------------------------------------------- settings

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    store: SecureStore,
    onDone: () -> Unit,
    /** True inside the home tabs, where the outer Scaffold already consumed the insets. */
    embedded: Boolean = false,
    pinEnabled: Boolean = false,
    onChangePin: () -> Unit = {},
    onDisablePin: () -> Unit = {},
) {
    var server by remember { mutableStateOf(store.server) }
    var status by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val ctx = androidx.compose.ui.platform.LocalContext.current

    // 两级结构：一级只是目录（一行一个入口 + 当前值），进去才是表单。微信/Telegram 都是这样，
    // 因为一张长表单会让人找不到东西；每加一个开关，页面就再长一截。null = 目录页。
    var page by remember { mutableStateOf<String?>(null) }
    androidx.activity.compose.BackHandler(enabled = page != null) { page = null }

    AppScaffold(
        embedded = embedded,
        topBar = {
            AppTopBar(
                title = if (page == null) stringResource(R.string.settings_title) else pageTitle(page!!),
                embedded = embedded,
                onBack = if (page == null) null else { { page = null } },
            )
        },
    ) { pad ->
        // Wide windows: the settings page is a single reading column, capped and centred. Eight
        // group cards stretched across a 1200dp tablet put the label of a switch a hand's width away
        // from the switch itself (v0.3 §3; a two-column grid needs the groups as separate composables,
        // which this page does not have yet — logged as follow-up, not silently dropped).
        Box(Modifier.fillMaxSize().padding(pad), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier
                .widthIn(max = SETTINGS_READING_MAX_DP.dp)
                .fillMaxHeight()
                .verticalScroll(rememberScrollState())
                // One page, grouped by WHAT the switch affects: connection, delivery, appearance,
                // handoff, security, storage, maintenance, about (owner, 2026-10-25: 布局没有信息架构).
                // Every group is one card; headers come from the page so a row never repeats its
                // section title. Spacing/typography come from Ux, not raw dp/sp.
                .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceSm)
        ) {
            if (page == null) {
                // 分组标题留空：页面大标题已经是 Settings，再挂一个同名小标题只是多占 40dp。
                SettingsSection(title = "") {
                    val entries = listOf(
                        Triple("connection", R.string.settings_section_connection, hostOf(store.server)),
                        Triple("background", R.string.bg_section, ""),
                        Triple("appearance", R.string.appearance, ""),
                        Triple("quiet", R.string.quiet_title, ""),
                        Triple("handoff", R.string.handoff_title, ""),
                        Triple("security", R.string.settings_section_security, ""),
                        Triple("devices", R.string.devices_title, ""),
                        Triple("storage", R.string.storage_title, ""),
                        Triple("outbox", R.string.outbox_title, ""),
                        Triple("maintenance", R.string.settings_section_maintenance, ""),
                        Triple("about", R.string.settings_section_about, BuildConfig.VERSION_NAME),
                    )
                    entries.forEachIndexed { i, (key, titleRes, value) ->
                        if (i > 0) SectionDivider()
                        SettingsNavRow(stringResource(titleRes), value) { page = key }
                    }
                }
                Spacer(Modifier.height(Ux.spaceXl))
            }

            if (page == "connection") {
SettingsSection(
                title = stringResource(R.string.settings_section_connection),
                summary = stringResource(R.string.settings_section_connection_summary),
            ) {
                OutlinedTextField(
                    value = server,
                    onValueChange = { server = it },
                    label = { Text(stringResource(R.string.server_url)) },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next
                    ),
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Ux.spaceSm))
                // Optional direct endpoint. The Cloudflare tunnel can egress overseas (measured
                // 3-20s per request from a phone-side host) while a direct IP over Tailscale
                // answered in ~20ms; Link uses this one when it answers and falls back otherwise.
                var direct by remember { mutableStateOf(store.directServer) }
                OutlinedTextField(
                    value = direct,
                    onValueChange = { direct = it; store.directServer = it },
                    label = { Text(stringResource(R.string.direct_url)) },
                    placeholder = { Text(stringResource(R.string.direct_url_hint)) },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next
                    ),
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Ux.spaceSm))
                // Pin for the direct listener's self-signed certificate. Empty falls back to the
                // built-in default, which is the fingerprint the gateway currently serves.
                var pin by remember { mutableStateOf(store.directPin) }
                // R5: a 6-character code replaces hand-copying a 43-character token.
                var pairCode by remember { mutableStateOf("") }
                var pairing by remember { mutableStateOf(false) }
                OutlinedTextField(
                    value = pin,
                    onValueChange = { pin = it; store.directPin = it },
                    label = { Text(stringResource(R.string.direct_pin)) },
                    placeholder = { Text(PinnedTls.DEFAULT_PIN) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                // What the gateway says it can be reached on. Read-only on purpose: these are
                // refreshed from the server on every start (`GET /api/v1/endpoints`), and a hand
                // edit would be overwritten anyway. The field above stays the manual override.
                val served = store.directServers
                if (served.isNotEmpty()) {
                    Spacer(Modifier.height(Ux.spaceSm))
                    Text(
                        stringResource(R.string.settings_endpoints_hint),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    served.forEach { base ->
                        Text(
                            base,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                // APP 令牌（共享 token）已退役：设备配对后用自己的 device 凭据认证，这一格不再展示 ——
                // 空输入框会让人以为配置缺了一块（owner：「APP 令牌是空的，现在不需要了吗？」之后明确
                // 要求去掉）。旧安装的 token 仍留在 SecureStore 里、网关的 legacy 路径也还认它，只是不进 UI。
                Text(
                    stringResource(R.string.token_not_needed),
                    style = Ux.bodySm,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(Ux.spaceSm))
                // R5: pairing by code. The server URL above is still needed because the code has to
                // be redeemed against a specific host, but the long credential never has to be typed.
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = pairCode,
                        onValueChange = { pairCode = it.uppercase().take(6) },
                        label = { Text(stringResource(R.string.pair_code)) },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii, imeAction = ImeAction.Done),
                        modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(Ux.spaceXs))
                    Button(
                        enabled = !pairing && pairCode.length == 6,
                        onClick = {
                            val target = server.trim()
                            if (target.isBlank()) {
                                status = ctx.getString(R.string.pair_needs_server)
                                return@Button
                            }
                            pairing = true
                            scope.launch {
                                val result = Link.pairWithCode(target, pairCode)
                                pairing = false
                                result.fold(
                                    onSuccess = { paired ->
                                        // #174: 回显为空时不能把 server 写成空串 —— 那样
                                        // isConfigured 为假、Link 连拨都不会拨（网关侧自然没有
                                        // hello）。**非空回显也不能压过用户输入的地址**：投放/手输
                                        // 给的直连腿会被回显的隧道换掉（见 serverAfterPairing），
                                        // 与 intent 投放路径同一口径。
                                        store.server = serverAfterPairing(target, paired.server)
                                        // The gateway stopped handing out the shared token; a
                                        // blank must not erase a value an older install set.
                                        if (paired.token.isNotBlank()) store.token = paired.token
                                        // v0.3 §1: the code now buys a device identity. An older
                                        // gateway sends none, and then the shared token is all
                                        // there is — say so by clearing any stale device.
                                        if (paired.deviceId.isNotBlank() && paired.deviceSecret.isNotBlank()) {
                                            store.deviceId = paired.deviceId
                                            store.deviceSecret = paired.deviceSecret
                                        } else {
                                            store.clearDevice()
                                        }
                                        // #174: 旧的直连/缓存端点必须一起清掉。换网关（或重配）
                                        // 之后它们仍会被端点策略优先选中，新凭据拿去打旧地方 →
                                        // 401 → 新网关侧永远等不到 hello（与 intent 投放路径同一原因）。
                                        store.directServer = ""
                                        store.directServers = emptyList()
                                        store.lastEndpoint = ""
                                        status = ctx.getString(R.string.pair_ok)
                                        pairCode = ""
                                        // M-458：凭据已落盘，**落回会话列表**这一下不许被建链那一步挡掉。
                                        // 若 connectAfterPairing 抛（例如 Keystore 读失败），用户会停在已
                                        // 配对的 Connection 页、还得自己退出去 —— 静默把原因记进诊断即可。
                                        runCatching { Link.connectAfterPairing(store) }
                                            .onFailure {
                                                Diagnostics.note("pair.connect",
                                                    it.message ?: it::class.java.simpleName)
                                            }
                                        onDone()
                                    },
                                    onFailure = { e ->
                                        Diagnostics.note("pair.redeem_failed",
                                            e.message ?: e::class.java.simpleName)
                                        status = Failures.text(ctx, e.message ?: e::class.java.simpleName)
                                        // M-446: a rejected code must not wedge the form. `onValueChange`
                                        // keeps the FIRST six characters (`it.uppercase().take(6)`), so any
                                        // text left in the field after a failure swallows every later entry:
                                        // the user (and the device gate, which appends via `input text`)
                                        // re-types a fresh code, the stale prefix wins, the same wrong code
                                        // is re-sent, and the page is stuck on "Connection" forever.
                                        pairCode = ""
                                    },
                                )
                            }
                        },
                    ) { Text(stringResource(R.string.pair_connect)) }
                }
                Spacer(Modifier.height(Ux.spaceMd))
                status?.let {
                    Spacer(Modifier.height(Ux.spaceXs))
                    Text(it, style = Ux.bodySm, color = MaterialTheme.colorScheme.primary)
                }
            }
                // #171：断线可观测面。只读、不联网，断线正是它存在的场景。
                ConnectionDiagnosticsRow()
}

            if (page == "background") {
SettingsSection(title = "") {
                BackgroundDeliveryRow(ctx)
                SectionDivider()
                SendGraceRow(store)
            }
}

            if (page == "appearance") {
SettingsSection(title = "") {
                AppearanceRow()
                SectionDivider(gap = Ux.spaceSm)
                LanguageRow()
            }
}

            // Quiet hours: the phone already mutes per chat; this is the clock-based version, so a
            // night of agent chatter does not become a night of banners. Approvals are exempt.
            if (page == "quiet") {
SettingsSection(
                title = "",
                summary = stringResource(R.string.quiet_summary),
            ) {
                QuietHoursRow(store)
            }
}

            if (page == "handoff") {
SettingsSection(title = "") {
                SmartHandoffRow(store)
            }
}

            if (page == "security") {
SettingsSection(title = "") {
                PinRow(
                    enabled = pinEnabled,
                    onChange = onChangePin,
                    onDisable = {
                        PinStore(store, ctx.applicationContext).clearPin()
                        onDisablePin()
                    },
                )
            }
}

            if (page == "devices") {
                DevicesSection(store)
            }

            if (page == "outbox") {
                SettingsSection(
                    title = "",
                    summary = stringResource(R.string.outbox_summary),
                ) {
                    OutboxSection()
                }
            }

            if (page == "storage") {
                SettingsSection(
                    title = "",
                    summary = stringResource(R.string.storage_summary),
                ) {
                    StorageSection()
                }
            }

            if (page == "maintenance") {
                // 两段分开：仪表盘是"看"，维护操作是"做"。第一版把它们放进同一张卡，
                // owner 的反馈是"布局有点乱"——层级没分开，按钮和图表互相抢注意力。
                MaintenanceDashboardSection()
                SettingsSection(
                    title = stringResource(R.string.dash_actions_title),
                    summary = stringResource(R.string.settings_section_maintenance_summary),
                ) {
                    MaintenanceSection()
                }
            }

            if (page == "about") {
SettingsSection(title = "") {
                AboutHeader()
                SectionDivider()
                VersionRow(store)
                SectionDivider()
                BuildInfoRow()
                SectionDivider()
                ConnectionInfoRow(store)
                SectionDivider()
                OpenSourceRow()
                SectionDivider()
                PrivacyNote()
            }
}

            // Room under the last group: without it the final card ends flush against the
            // navigation bar and the next group's header is clipped at the fold.
            Spacer(Modifier.height(Ux.spaceXl))

            // 手机端不再放"返回对话"按钮：顶栏的返回箭头已经在做同一件事，
            // 两个入口叠在一个页面里只会把下半屏留成空洞（实测语言区到按钮之间空出 130dp）。
        }
        }
    }
}

/**
 * One settings group: a quiet header, an optional one-line explanation, and a card holding the
 * rows that belong together.
 *
 * Owner's complaint (2026-10-25) was that the page had no information architecture: nineteen
 * controls in one scroll, ordered by the order they happened to be written, with no headers. The
 * rule now is that a group is defined by **what the switch affects** (can I reach the server / will
 * messages arrive / how does it look / who can open it / how much disk / is it current), not by
 * which module implements it.
 */
/**
 * 已连接设备（v0.3 §2）。
 *
 * Reads `/api/v1/devices` on entry and again whenever a revoke is announced on the socket, so a
 * device signed out on another phone disappears from this list without a manual refresh. The
 * current device is badged and cannot be removed here — signing out the phone you are holding is
 * what the pairing screen is for.
 */
@Composable
private fun DevicesSection(store: SecureStore) {
    var rows by remember { mutableStateOf<List<DeviceRow>>(emptyList()) }
    var connected by remember { mutableStateOf<Int?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var pending by remember { mutableStateOf<DeviceRow?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val revision = Link.devicesRevision.value
    val yesterday = stringResource(R.string.yesterday)

    LaunchedEffect(revision) {
        Link.devices().fold(
            onSuccess = { (count, list) ->
                connected = count
                rows = list
                error = null
            },
            onFailure = { e ->
                // #43：原始异常（未配置时是 OkHttp 的 "Expected URL scheme…"）只进诊断日志，
                // 屏幕上永远是一句本地化的话。
                Diagnostics.note("devices.load_failed", e.message ?: e::class.java.simpleName)
                error = deviceLoadErrorCopy(
                    e.message,
                    store.isConfigured,
                    ctx.getString(R.string.device_load_failed),
                    ctx.getString(R.string.device_needs_server),
                )
            },
        )
    }

    SettingsSection(
        title = connected?.let { ctx.getString(R.string.settings_section_devices_count, it) }
            ?: stringResource(R.string.settings_section_devices),
        summary = stringResource(R.string.settings_section_devices_summary),
    ) {
        if (rows.isEmpty()) {
            Text(
                error ?: stringResource(R.string.device_none),
                style = Ux.bodySm,
                color = if (error != null) MaterialTheme.colorScheme.error
                        else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        rows.forEachIndexed { index, device ->
            if (index > 0) SectionDivider()
            val label = device.name.ifBlank { device.model.ifBlank { device.deviceId } }
            val parts = buildList {
                if (device.kind == "legacy") add(ctx.getString(R.string.device_legacy))
                // osVersion 自带系统名（"Android 15"），再拼 platform 会显示成
                // "android Android 15"（macOS 端同样的重影）。
                val os = if (device.osVersion.isNotBlank()) device.osVersion else device.platform
                if (os.isNotBlank()) add(os)
                if (device.model.isNotBlank() && device.model != device.name) add(device.model)
                if (device.appVersion.isNotBlank()) add("App " + device.appVersion)
            }
            Row(
                Modifier.fillMaxWidth().padding(vertical = Ux.spaceXs),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(label, style = Ux.body, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (device.current) {
                            Spacer(Modifier.width(Ux.spaceXs))
                            Text(
                                stringResource(R.string.device_current),
                                style = Ux.label,
                                color = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                    if (parts.isNotEmpty()) {
                        Text(
                            parts.joinToString(" · "),
                            style = Ux.bodySm,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 2,
                        )
                    }
                    device.lastSeen?.let { iso ->
                        relativeTime(iso, yesterday)?.let { when_ ->
                            Text(
                                ctx.getString(R.string.device_last_seen, when_),
                                style = Ux.bodySm,
                                color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
                            )
                        }
                    }
                }
                if (device.revocable) {
                    TextButton(enabled = !busy, onClick = { pending = device; note = null }) {
                        Text(
                            stringResource(R.string.device_sign_out),
                            color = MaterialTheme.colorScheme.error,
                        )
                    }
                }
            }
        }
        note?.let {
            Text(it, style = Ux.bodySm, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }

    pending?.let { device ->
        val label = device.name.ifBlank { device.model.ifBlank { device.deviceId } }
        AlertDialog(
            onDismissRequest = { if (!busy) pending = null },
            title = { Text(ctx.getString(R.string.device_sign_out_title, label)) },
            text = { Text(stringResource(R.string.device_sign_out_body)) },
            confirmButton = {
                TextButton(
                    enabled = !busy,
                    onClick = {
                        busy = true
                        scope.launch {
                            val result = Link.revokeDevice(device.deviceId)
                            busy = false
                            pending = null
                            result.fold(
                                onSuccess = { note = ctx.getString(R.string.device_sign_out_ok) },
                                onFailure = { e ->
                                    Diagnostics.note("devices.revoke_failed", e.message ?: e::class.java.simpleName)
                                    note = ctx.getString(R.string.device_action_failed)
                                },
                            )
                            Link.devicesRevision.value = Link.devicesRevision.value + 1
                        }
                    },
                ) { Text(stringResource(R.string.device_sign_out_confirm)) }
            },
            dismissButton = {
                TextButton(enabled = !busy, onClick = { pending = null }) {
                    Text(stringResource(R.string.dialog_cancel))
                }
            },
        )
    }
}

@Composable
private fun SettingsSection(
    title: String,
    summary: String? = null,
    content: @Composable androidx.compose.foundation.layout.ColumnScope.() -> Unit,
) {
    Column(Modifier.fillMaxWidth().padding(top = if (title.isEmpty()) Ux.space2xs else Ux.spaceMd)) {
        if (title.isNotEmpty()) Text(
            title,
            style = Ux.label,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(start = Ux.space2xs),
        )
        summary?.let {
            Text(
                it,
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.75f),
                modifier = Modifier.padding(start = Ux.space2xs, top = Ux.space2xs),
            )
        }
        Spacer(Modifier.height(Ux.spaceXs))
        androidx.compose.material3.Surface(
            color = MaterialTheme.colorScheme.surfaceContainerHigh,
            shape = Ux.radiusCard,
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.fillMaxWidth().padding(Ux.spaceMd), content = content)
        }
    }
}

/** Hairline between two rows of the same group. */
@Composable
private fun SectionDivider(gap: androidx.compose.ui.unit.Dp = 0.dp) {
    // 列表行之间：行本身已经有 ROW_COMPACT 的高度，分隔线不再自带留白
    // （原来上下各 16dp，加上行内 14dp×2，一行之间能空出 35dp）。
    // 但"块"之间（例如色板与语言选择）没有行高撑着，必须显式给 gap，
    // 否则分隔线会贴着下一段标题（实测在深色下像把字切了一半）。
    if (gap > 0.dp) Spacer(Modifier.height(gap))
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.6f))
    if (gap > 0.dp) Spacer(Modifier.height(gap))
}

/**
 * 仪表盘：两张图各一张卡，数据来自本机 `metrics` 表（15 分钟一桶，留 14 天）。
 *
 * 打开这一页先补采一次，否则新装的机器要等 15 分钟才出现第一个点——"装了没反应"是最容易
 * 劝退的一种空状态。
 */
@Composable
private fun MaintenanceDashboardSection() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    LaunchedEffect(ctx) { Metrics.sample(ctx) }
    val rows by produceState(initialValue = emptyList<cd.hermes.hermeslink.data.MetricEntity>(), ctx) {
        val dao = runCatching { cd.hermes.hermeslink.data.HermesDatabase.get(ctx).metricsDao() }
            .onFailure { Diagnostics.note("dash.db", it.message ?: "metrics dao unavailable") }
            .getOrNull()
        if (dao == null) return@produceState
        dao.observeSince(System.currentTimeMillis() - Metrics.KEEP_MS).collect { value = it }
    }
    SettingsSection(
        title = stringResource(R.string.dash_section_title),
        summary = stringResource(R.string.dash_section_summary),
    ) {
        BatteryChartCard(rows, stringResource(R.string.dash_battery_title))
        BatteryChartSpacer()
        ConnectivityHeatmapCard(
            rows,
            stringResource(R.string.dash_heatmap_title),
            stringResource(R.string.dash_heatmap_none),
        )
    }
}

/** 两张卡之间的呼吸：8dp，走 token，不写字面量。 */
@Composable
private fun BatteryChartSpacer() {
    androidx.compose.foundation.layout.Spacer(
        Modifier.fillMaxWidth().height(Ux.spaceSm),
    )
}

/** 维护页的一行操作：整行可点，文案左对齐，长文案折行也不挤压别的动作。 */
@Composable
private fun MaintenanceActionRow(
    title: String,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(enabled = enabled, onClick = onClick)
            .heightIn(min = Ux.rowCompact)
            .padding(vertical = Ux.spaceSm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            title,
            style = Ux.body,
            color = if (enabled) MaterialTheme.colorScheme.primary
            else MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f),
            modifier = Modifier.weight(1f),
        )
    }
}

/**
 * Maintenance: the two recovery actions and the last frame-handler failure.
 *
 * Grouped away from the connection form on purpose — these are things you do when something is
 * already wrong, not fields you configure once.
 */
@Composable
private fun MaintenanceSection() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    var resyncing by remember { mutableStateOf(false) }
    var sendingLog by remember { mutableStateOf(false) }
    // 性能测试：用真实数据量一遍热路径，结果写 filesDir/perf/perf-<ts>.log
    var perfRunning by remember { mutableStateOf(false) }
    var perfReport by remember { mutableStateOf<String?>(null) }


    // 一行一个操作。第一版是两行 TextButton 平铺，结果 `Performance test` 被挤成竖排
    // （Perf/orm/anc/e/test），四个动作也没有对齐逻辑——owner 的反馈是"布局有点乱"。
    // 设置页其它地方都是"一行一个动作 + 分隔线"，这里跟随同一套，长文案也不会崩。
    MaintenanceActionRow(
        title = if (resyncing) stringResource(R.string.resyncing) else stringResource(R.string.resync_now),
        enabled = !resyncing,
        onClick = { resyncing = true; scope.launch { runCatching { Link.resyncAll() }; resyncing = false } },
    )
    SectionDivider()
    MaintenanceActionRow(
        title = stringResource(R.string.notify_preview),
        onClick = { Notify.postSample(ctx) },
    )
    SectionDivider()
    MaintenanceActionRow(
        title = if (sendingLog) stringResource(R.string.sending_log) else stringResource(R.string.send_log),
        enabled = !sendingLog,
        onClick = { sendingLog = true; scope.launch { runCatching { Link.sendDiagnosticsToChat() }; sendingLog = false } },
    )
    SectionDivider()
    MaintenanceActionRow(
        title = if (perfRunning) stringResource(R.string.perf_running) else stringResource(R.string.perf_test),
        enabled = !perfRunning,
        onClick = {
            perfRunning = true
            scope.launch {
                perfReport = runCatching { PerfProbe.run(ctx).summary }.getOrElse { "性能测试失败：${it.message}" }
                perfRunning = false
            }
        },
    )

    perfReport?.let { report ->
        AlertDialog(
            onDismissRequest = { perfReport = null },
            title = { Text(stringResource(R.string.perf_test)) },
            text = {
                Text(
                    report,
                    style = androidx.compose.material3.MaterialTheme.typography.bodySmall.copy(
                        fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace,
                    ),
                    modifier = Modifier.verticalScroll(rememberScrollState()),
                )
            },
            confirmButton = {
                TextButton(onClick = { perfReport = null }) { Text(stringResource(R.string.done)) }
            },
        )
    }
    // The last frame-handler failure, in plain words. A phone has no logcat; a screenshot of this
    // line is enough to tell a transport problem from a data problem.
    Diagnostics.summary()?.let { line ->
        Spacer(Modifier.height(Ux.spaceXs))
        Text(
            "link: ${Link.state.value} · $line",
            style = Ux.bodySm,
            color = MaterialTheme.colorScheme.error,
        )
    }
}

/**
 * Build identity + self-update check.
 *
 * The fetch runs once per visit to this screen, keyed on nothing else: the gateway answer can
 * change between visits (a new publish) but not meaningfully within one. A failed or absent
 * answer shows no badge at all rather than an error line — "is there an update" is a
 * nice-to-have and must never make the settings screen look broken on a bad connection.
 */
@Composable
private fun VersionRow(store: SecureStore) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var latest by remember { mutableStateOf<AppVersion?>(null) }
    // Refresh on entry AND whenever the screen comes back to the foreground: the published channels move
    // while the app is running (a debug build appears the moment it is published), and a value fetched
    // once at first composition made the engineering row show a stale build forever (owner: "设置页
    // 不刷新 服务器上的 调试版").
    var refreshTick by remember { mutableStateOf(0) }
    LaunchedEffect(refreshTick) {
        // 失败要说出来：静默吞掉会让"网络坏了"看起来像"已是最新"。
        // 但取消不是失败：离开这一页会取消 LaunchedEffect 的 scope，runCatching 连
        // CancellationException 一起吞下，快照里就记成 "update.check_failed: The coroutine scope
        // left the composition"（owner 的 328 真机快照，2026-11-01）—— 与搜索结果页同一条坑。
        latest = runCatching { Link.apiOrThrow().latestAppVersion() }
            .onFailure { e ->
                if (e is kotlinx.coroutines.CancellationException) throw e
                Diagnostics.note("update.check_failed", e.message ?: e::class.java.simpleName)
            }
            .getOrNull()
    }
    val lifecycleOwner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    androidx.compose.runtime.DisposableEffect(lifecycleOwner) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            if (event == androidx.lifecycle.Lifecycle.Event.ON_RESUME) refreshTick += 1
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    val newer = latest?.takeIf { it.versionCode > BuildConfig.VERSION_CODE }

    // 下载状态来自应用级单例（AppUpdate），不是页面里的协程：
    // 离开关于页、切到别的 tab、甚至锁屏，下载都继续；回来时角标直接显示当前进度。
    val updateState by AppUpdate.state.collectAsState()
    LaunchedEffect(newer?.versionCode) {
        newer?.let { AppUpdate.ensure(ctx, it, preferDirect(it.url, store)) }
    }

    // Hidden engineering mode: 7 taps within 3 s on the version line. Deliberately silent — a
    // toast on every tap would make the easter egg visible to anyone who taps twice.
    var engUnlocked by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(store.engMode) }
    var taps by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(0) }
    var firstTapAt by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(0L) }

    Row(
        // 有「新版本」气泡时这一行才 ~20dp，没有气泡时就只剩一行小字，夹在两条分隔线之间
        // 显得特别矮（而且它是"连点 7 次进工程模式"的热区，太矮根本点不准）。
        // 用目录行高兜底：有没有气泡行高一致，页面不会因为角标出现/消失而跳动。
        Modifier.fillMaxWidth().heightIn(min = Ux.rowCompact),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            // Which build is running has to be readable at a glance: the two channels are published
            // with the SAME versionCode, so the number alone cannot tell release from debug (owner:
            // "APP上好像看不到 当前 调试版 的版本号").
            text = stringResource(
                R.string.version_line,
                BuildConfig.VERSION_NAME,
                BuildConfig.VERSION_CODE,
            ) + if (BuildConfig.UI_DEBUG) " · " + stringResource(R.string.channel_debug) else "",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.clickable {
                val now = System.currentTimeMillis()
                if (firstTapAt == 0L || now - firstTapAt > ENG_TAP_WINDOW_MS) {
                    firstTapAt = now
                    taps = 0
                }
                taps += 1
                if (engModeReached(taps, now - firstTapAt)) {
                    taps = 0
                    firstTapAt = 0L
                    store.engMode = true
                    engUnlocked = true
                    android.widget.Toast.makeText(
                        ctx, ctx.getString(R.string.eng_mode_on), android.widget.Toast.LENGTH_SHORT
                    ).show()
                }
            },
        )
        newer?.let { v ->
            Spacer(Modifier.width(Ux.spaceXs))
            Box(
                Modifier
                    .clip(RoundedCornerShape(10.dp))
                    .background(MaterialTheme.colorScheme.error)
                    .clickable(enabled = updateState.status != AppUpdate.Status.DOWNLOADING) {
                        // 已经下好的包直接交给系统安装器；没下过才触发下载（下载本身在后台继续）。
                        val apk = AppUpdate.readyApk()
                        if (apk != null) {
                            installApk(ctx, apk)
                        } else if (updateState.status == AppUpdate.Status.FAILED) {
                            AppUpdate.retry(ctx, v, preferDirect(v.url, store))
                        } else {
                            AppUpdate.ensure(ctx, v, preferDirect(v.url, store))
                        }
                    }
                    .padding(horizontal = Ux.spaceXs, vertical = Ux.space2xs),
            ) {
                Text(
                    when {
                        // 四态文案统一由 AppUpdate.detail 产出（与 mac 端同一套规则）：
                        // 下载中要有 百分比 + 字节 + 走的是直连还是隧道；失败要能看见重试第几次。
                        updateState.versionCode == v.versionCode &&
                            updateState.status == AppUpdate.Status.DOWNLOADING -> AppUpdate.detail(updateState)
                        updateState.versionCode == v.versionCode &&
                            updateState.status == AppUpdate.Status.FAILED -> "${stringResource(R.string.update_failed)} ${AppUpdate.detail(updateState)}"
                        updateState.versionCode == v.versionCode &&
                            updateState.status == AppUpdate.Status.READY -> stringResource(R.string.update_install_now, v.versionName)
                        else -> stringResource(R.string.update_available, v.versionName, v.versionCode)
                    },
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onError,
                )
            }
        }
    }

    if (engUnlocked) {
        Spacer(Modifier.height(Ux.spaceXs))
        EngineeringSection(
            store = store,
            latest = latest,
            debugChannel = latest?.debug,
            onRefresh = { refreshTick += 1 },
            onDisable = {
            store.engMode = false
            engUnlocked = false
            android.widget.Toast.makeText(
                ctx, ctx.getString(R.string.eng_mode_off), android.widget.Toast.LENGTH_SHORT
            ).show()
        })
    }
}

/** How many taps, inside what window, reveal the engineering mode. Pure so it can be unit-tested. */
internal const val ENG_TAPS_NEEDED = 7
internal const val ENG_TAP_WINDOW_MS = 3_000L

internal fun engModeReached(taps: Int, elapsedMs: Long): Boolean =
    taps >= ENG_TAPS_NEEDED && elapsedMs <= ENG_TAP_WINDOW_MS

/**
 * The engineering section shown once the version line has been tapped enough times.
 *
 * The switch is the gate; the yellow bubble under it is the second (UI-debug) build channel, so the
 * owner can switch between release and debug from the phone instead of asking for a link.
 */
@Composable
private fun EngineeringSection(
    store: SecureStore,
    latest: AppVersion?,
    debugChannel: AppVersion?,
    onDisable: () -> Unit,
    onRefresh: () -> Unit,
) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var enabled by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(store.engMode) }
    var busy by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    var percent by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(0) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()

    Row(
        Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.eng_mode), style = MaterialTheme.typography.titleSmall)
            Text(
                stringResource(R.string.eng_mode_summary),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Switch(
            checked = enabled,
            onCheckedChange = { on ->
                enabled = on
                store.engMode = on
                // Opening engineering mode is exactly when the user wants the channels: ask the server
                // then, not only when this screen was first drawn.
                if (on) onRefresh()
                if (!on) onDisable()
            },
        )
    }

    if (!enabled) return
    Spacer(Modifier.height(Ux.spaceXs))
    Text(
        stringResource(
            R.string.eng_running,
            if (BuildConfig.UI_DEBUG) stringResource(R.string.channel_debug)
            else stringResource(R.string.channel_release),
            BuildConfig.VERSION_NAME,
            BuildConfig.VERSION_CODE,
        ),
        style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    // Which channel is this build? Decided by the flavour, not by versionCode: the two channels are
    // published with the SAME code so they can replace each other in both directions (a normal app
    // cannot request a downgrade — see Updates.kt), which makes a code comparison useless here.
    // Running a debug build whose code EQUALS the published debug build means it is already the debug
    // channel: offering "install" there is a prompt to install the build you are holding (owner:
    // "当前版本和服务器版本一致，还提示 安装？"). A release build with the same code still offers the
    // switch, because that is a different build with the same code.
    val installable = debugChannelInstallable(
        uiDebug = BuildConfig.UI_DEBUG,
        runningCode = BuildConfig.VERSION_CODE,
        channelCode = debugChannel?.versionCode ?: 0,
    )
    val label = when {
        debugChannel == null -> stringResource(R.string.eng_debug_channel_missing)
        !installable -> stringResource(
            R.string.eng_debug_channel_installed, debugChannel.versionName, debugChannel.versionCode,
        )
        percent in 1..99 -> "${debugChannel.versionName} · $percent%"
        else -> stringResource(
            R.string.eng_debug_channel, debugChannel.versionName, debugChannel.versionCode,
        )
    }
    // Yellow on purpose: this is the one row that can replace the app with a debug build.
    Box(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(androidx.compose.ui.graphics.Color(0xFFFFC107))
            .clickable(enabled = installable && !busy) {
                val target = debugChannel ?: return@clickable
                scope.launch {
                    busy = true
                    percent = 0
                    runCatching {
                        Link.downloadUpdate(preferDirect(target.url, store)) { done, total ->
                            if (total > 0) percent = ((done * 100) / total).toInt()
                        }
                    }.recoverCatching {
                        Link.downloadUpdate(target.url) { done, total ->
                            if (total > 0) percent = ((done * 100) / total).toInt()
                        }
                    }.onSuccess { apk ->
                        installApk(ctx, apk)
                    }.onFailure { percent = -1 }
                    busy = false
                }
            }
            .padding(horizontal = Ux.spaceSm, vertical = 10.dp),
    ) {
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = androidx.compose.ui.graphics.Color(0xFF1B1B1B),
        )
    }
    Spacer(Modifier.height(Ux.space2xs))
    Text(
        stringResource(R.string.eng_debug_channel_hint),
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/**
 * Download URLs default to the tunnel origin (clean TLS through Cloudflare). When the user has
 * a direct address configured, swap the origin — same /m/<id> path, measured 3.4s vs 32s for a
 * 35MB APK. The browser's self-signed-cert prompt on the direct origin is the known trade-off
 * the user accepted by configuring it.
 */
private fun preferDirect(url: String, store: SecureStore): String =
    preferDirectUrl(url, store.directServer)


/**
 * Delivery while the app is in the background (report P0-1).
 *
 * A foreground service only helps if the OS lets it run: Android 13+ needs the notification
 * permission, and Doze can still suspend the process unless the user excludes the app from
 * battery optimisation. Both are one tap from here, and both are optional — the in-app list keeps
 * working without them, the phone just stops telling you when something arrives.
 */
/**
 * 智能交接 (auto-handoff). The switch and the per-node model choice live here; the executor that
 * watches for the compression anomaly and drives /new runs in the plugin
 * (design: ~/hermes_space/hermeslink-自动交接-设计-20261022.md).
 *
 * Per-node on purpose: a swarm has several Hermes nodes and each has its own model catalogue, so a
 * single global "switch to model X" would be wrong on every other node.
 */
@Composable
private fun SmartHandoffRow(store: SecureStore) {
    val enabled by Link.handoffEnabled
    val mapping = Link.handoffModels.toMap()
    var dialogOpen by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { runCatching { Link.refreshHandoff() } }
    // The node list is the swarm's registered nodes: only those that published a profile.
    val nodes = Link.contacts.map { it.node }.filter { it.isNotBlank() }.distinct().sorted()
    // 交接是会话级动作：同一 node 上每个 profile 各存一份模型（#104），不能让同 node 的 profile 互相覆盖。
    val profilesByNode = Link.contacts
        .filter { it.node.isNotBlank() && it.profile.isNotBlank() }
        .groupBy({ it.node }, { it.profile })
        .mapValues { (_, v) -> v.distinct().sorted() }

    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                stringResource(R.string.handoff_switch_label),
                style = Ux.bodySm, modifier = Modifier.weight(1f),
            )
            Switch(
                checked = enabled,
                onCheckedChange = { on ->
                    scope.launch { runCatching { Link.saveHandoff(on, mapping) } }
                },
            )
        }
        Spacer(Modifier.height(Ux.space2xs))
        Text(
            stringResource(R.string.handoff_summary),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (enabled) {
            Spacer(Modifier.height(Ux.spaceXs))
            if (mapping.isEmpty()) {
                Text(
                    stringResource(R.string.handoff_empty),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            mapping.entries.sortedBy { it.key }.forEach { (key, stored) ->
                val (provider, model) = parseHandoffModel(stored)
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        if (provider.isBlank()) "$key · $model" else "$key · $model ($provider)",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    TextButton(
                        contentPadding = androidx.compose.foundation.layout.PaddingValues(
                            horizontal = 4.dp, vertical = 0.dp,
                        ),
                        onClick = {
                            scope.launch {
                                runCatching { Link.saveHandoff(enabled, mapping - key) }
                            }
                        },
                    ) { Text(stringResource(R.string.handoff_remove)) }
                }
            }
            TextButton(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                    horizontal = 4.dp, vertical = 0.dp,
                ),
                onClick = { dialogOpen = true },
            ) { Text(stringResource(R.string.handoff_add)) }
        }
    }

    if (dialogOpen) {
        HandoffNodeModelDialog(
            nodes = nodes,
            profilesByNode = profilesByNode,
            onDismiss = { dialogOpen = false },
            onSave = { node, profile, provider, model ->
                dialogOpen = false
                scope.launch {
                    runCatching {
                        Link.saveHandoff(
                            true,
                            mapping + (
                                handoffConfigKey(node, profile) to handoffModelValue(provider, model)
                                ),
                        )
                    }
                }
            },
        )
    }
}

/**
 * Node → model picker, in two zones instead of one long scroll.
 *
 * Zone 1 (fixed): the node, as chips — a swarm has a handful of nodes and they must stay visible
 * while scrolling through a model list that can be dozens of rows.
 * Zone 2 (scrollable): search + provider-grouped models. Providers are real section headers with a
 * count and a divider; models are monospace rows with a radio mark, so "GitHub Copilot" can never be
 * mistaken for a model name (the flat list the owner called out).
 */
@Composable
private fun HandoffNodeModelDialog(
    nodes: List<String>,
    profilesByNode: Map<String, List<String>>,
    onDismiss: () -> Unit,
    onSave: (String, String, String, String) -> Unit,
) {
    var node by remember { mutableStateOf(nodes.firstOrNull().orEmpty()) }
    var profile by remember { mutableStateOf("") }
    var provider by remember { mutableStateOf("") }
    var model by remember { mutableStateOf("") }
    var query by remember { mutableStateOf("") }
    var catalogue by remember { mutableStateOf<List<Pair<String, List<String>>>>(emptyList()) }
    var loading by remember { mutableStateOf(false) }

    LaunchedEffect(node) {
        profile = profilesByNode[node].orEmpty().firstOrNull().orEmpty()
        provider = ""
        model = ""
        loading = true
        catalogue = if (node.isBlank()) {
            emptyList()
        } else {
            runCatching { Link.modelsFor(node) }.getOrDefault(emptyList())
        }
        loading = false
    }
    val filtered = remember(catalogue, query) {
        if (query.isBlank()) {
            catalogue
        } else {
            catalogue.mapNotNull { (provider, ids) ->
                val hit = ids.filter { it.contains(query.trim(), ignoreCase = true) }
                if (hit.isEmpty()) null else provider to hit
            }
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Column {
                Text(stringResource(R.string.handoff_dialog_title))
                Text(
                    stringResource(R.string.handoff_dialog_subtitle),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        },
        text = {
            Column(Modifier.fillMaxWidth()) {
                // ---- zone 1: node chips (fixed) ----
                androidx.compose.foundation.lazy.LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    items(nodes) { candidate ->
                        FilterChip(
                            selected = node == candidate,
                            onClick = { node = candidate },
                            label = { Text(candidate) },
                        )
                    }
                }
                if (nodes.isEmpty()) {
                    Text(
                        stringResource(R.string.handoff_no_nodes),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                // ---- zone 1b: profile chips (fixed) —— 交接键是 (node, profile)（#104） ----
                val profiles = profilesByNode[node].orEmpty()
                if (profiles.isNotEmpty()) {
                    androidx.compose.foundation.lazy.LazyRow(
                        horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
                    ) {
                        items(profiles) { candidate ->
                            FilterChip(
                                selected = profile == candidate,
                                onClick = { profile = candidate },
                                label = { Text(candidate) },
                            )
                        }
                    }
                }
                Spacer(Modifier.height(Ux.spaceXs))

                // ---- zone 2: search + provider-grouped models (scrolls) ----
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    label = { Text(stringResource(R.string.handoff_search_models)) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Ux.space2xs))
                if (loading) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                    Spacer(Modifier.height(Ux.space2xs))
                }
                Column(
                    Modifier
                        .fillMaxWidth()
                        .heightIn(max = 300.dp)
                        .verticalScroll(rememberScrollState()),
                ) {
                    filtered.forEach { (label, ids) ->
                        ProviderSection(label, ids.size) {
                            ids.forEach { id ->
                                ModelPickRow(
                                    id = id,
                                    selected = provider == label && model == id,
                                    onClick = { provider = label; model = id },
                                )
                            }
                        }
                    }
                    when {
                        loading -> Unit
                        filtered.isEmpty() && node.isNotBlank() -> Text(
                            stringResource(R.string.handoff_no_models),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(vertical = Ux.spaceXs),
                        )
                        filtered.isEmpty() -> Text(
                            stringResource(R.string.handoff_no_nodes),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                Spacer(Modifier.height(Ux.spaceXs))
                Text(
                    if (model.isBlank()) stringResource(R.string.handoff_model_none)
                    else stringResource(
                        R.string.handoff_model_chosen,
                        handoffConfigKey(node, profile),
                        model,
                    ),
                    style = MaterialTheme.typography.labelMedium,
                    color = if (model.isBlank()) {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    } else {
                        MaterialTheme.colorScheme.primary
                    },
                )
            }
        },
        confirmButton = {
            TextButton(
                enabled = node.isNotBlank() && profile.isNotBlank() && model.isNotBlank(),
                onClick = { onSave(node.trim(), profile.trim(), provider.trim(), model.trim()) },
            ) { Text(stringResource(R.string.handoff_save)) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(R.string.pin_cancel)) }
        },
    )
}

/** A provider is a section, not a row: label + count + hairline, models underneath. */
@Composable
private fun ProviderSection(label: String, count: Int, content: @Composable () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = Ux.spaceSm)) {
        Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(label, style = MaterialTheme.typography.titleSmall, maxLines = 1)
            Text(
                count.toString(),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        HorizontalDivider(
            thickness = 1.dp,
            color = HairlineColor,
            modifier = Modifier.padding(vertical = Ux.space2xs),
        )
        content()
    }
}

/** One model: monospace id + radio mark, so it reads differently from a provider header. */
@Composable
private fun ModelPickRow(id: String, selected: Boolean, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(
                if (selected) MaterialTheme.colorScheme.primary.copy(alpha = 0.12f)
                else androidx.compose.ui.graphics.Color.Transparent
            )
            .clickable(onClick = onClick)
            .padding(horizontal = Ux.spaceXs, vertical = Ux.spaceXs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected = selected, onClick = null, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(Ux.spaceXs))
        Text(
            id,
            style = MaterialTheme.typography.bodySmall.copy(
                fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace,
            ),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun BackgroundDeliveryRow(ctx: android.content.Context) {
    val enabled = Notify.areEnabled(ctx)
    Column(Modifier.fillMaxWidth()) {
        Text(
            stringResource(if (enabled) R.string.bg_notifications_on else R.string.bg_notifications_off),
            style = MaterialTheme.typography.bodySmall,
            color = if (enabled) {
                MaterialTheme.colorScheme.onSurfaceVariant
            } else {
                MaterialTheme.colorScheme.error
            },
        )
        Spacer(Modifier.height(Ux.space2xs))
        Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            TextButton(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                    horizontal = 4.dp, vertical = 0.dp,
                ),
                onClick = {
                    runCatching {
                        ctx.startActivity(
                            android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, ctx.packageName)
                                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                        )
                    }
                },
            ) { Text(stringResource(R.string.bg_open_notification_settings)) }
            TextButton(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                    horizontal = 4.dp, vertical = 0.dp,
                ),
                onClick = {
                    runCatching {
                        val pm = ctx.getSystemService(android.content.Context.POWER_SERVICE)
                                as android.os.PowerManager
                        if (!pm.isIgnoringBatteryOptimizations(ctx.packageName)) {
                            ctx.startActivity(
                                android.content.Intent(
                                    android.provider.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS
                                )
                                    .setData(android.net.Uri.parse("package:" + ctx.packageName))
                                    .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                            )
                        }
                    }
                },
            ) { Text(stringResource(R.string.bg_ignore_battery)) }
        }
    }
}

/**
 * The withdrawable send window (recall spec item 3).
 *
 * A switch plus a length picker, both backed by one int in [SecureStore]: `0` means off
 * (sends POST immediately, nothing to withdraw), any positive value is that many seconds of
 * local buffering. Keeping it a single int rather than a boolean + a number means the two
 * controls cannot drift into an impossible combination like "on, 0 s".
 *
 * The value is read per send by `OutboxManager`, so edits apply to the next message — a
 * message already sitting in its window keeps the duration it was queued with, which is the
 * honest behaviour: shortening the window does not retroactively kill a pending send.
 */
/**
 * Quiet hours for message notifications.
 *
 * The window is validated as you type (`isError`) but stored raw: a half-typed "2" must not be
 * rejected on the way in, or the field would be impossible to fill. Notification time re-parses it
 * and treats anything invalid as "no window" — a typo must never mute the phone silently.
 */
@Composable
private fun QuietHoursRow(store: SecureStore) {
    var enabled by remember { mutableStateOf(store.quietEnabled) }
    var from by remember { mutableStateOf(store.quietFrom) }
    var to by remember { mutableStateOf(store.quietTo) }

    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(stringResource(R.string.quiet_enable), style = MaterialTheme.typography.titleSmall)
            // The Switch has no text, so it was invisible to accessibility and to the device
            // driver alike (measured: three tap strategies all missed a control that IS there).
            // A description fixes both — a screen reader now says what the toggle does.
            Switch(
                checked = enabled,
                onCheckedChange = { on -> enabled = on; store.quietEnabled = on },
                modifier = Modifier.semantics {
                    contentDescription = "quiet hours toggle"
                    stateDescription = if (enabled) "on" else "off"
                },
            )
        }
        if (enabled) {
            Spacer(Modifier.height(Ux.spaceSm))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Ux.spaceSm)) {
                OutlinedTextField(
                    value = from,
                    onValueChange = { from = it; store.quietFrom = it },
                    label = { Text(stringResource(R.string.quiet_from)) },
                    singleLine = true,
                    isError = QuietHours.minuteOfDay(from) == null,
                    modifier = Modifier.weight(1f),
                )
                OutlinedTextField(
                    value = to,
                    onValueChange = { to = it; store.quietTo = it },
                    label = { Text(stringResource(R.string.quiet_to)) },
                    singleLine = true,
                    isError = QuietHours.minuteOfDay(to) == null,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(Ux.space2xs))
            Text(
                stringResource(R.string.quiet_hint),
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun SendGraceRow(store: SecureStore) {
    var seconds by remember { mutableStateOf(store.sendGraceSeconds) }
    var pickerOpen by remember { mutableStateOf(false) }

    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(stringResource(R.string.send_grace_title), style = MaterialTheme.typography.titleSmall)
            Switch(
                checked = seconds > 0,
                onCheckedChange = { on ->
                    // Turning off = 0. Turning back on restores the last non-zero length the
                    // user picked, so the toggle never destroys their configuration.
                    seconds = if (on) {
                        if (seconds > 0) seconds else SecureStore.DEFAULT_SEND_GRACE_SECONDS
                    } else {
                        0
                    }
                    store.sendGraceSeconds = seconds
                },
            )
        }
        Spacer(Modifier.height(Ux.space2xs))
        Text(
            stringResource(R.string.send_grace_summary),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (seconds > 0) {
            Spacer(Modifier.height(Ux.spaceXs))
            TextButton(
                onClick = { pickerOpen = true },
                contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = Ux.space2xs, vertical = 0.dp),
            ) {
                Text(stringResource(R.string.send_grace_seconds_label, seconds))
            }
        }
    }

    if (pickerOpen) {
        SendGracePickerDialog(
            current = seconds,
            onDismiss = { pickerOpen = false },
            onPick = { picked ->
                seconds = picked
                store.sendGraceSeconds = picked
                pickerOpen = false
            },
        )
    }
}

/**
 * Preset lengths rather than a free-text field: a slider invites sub-second values that the
 * one-second countdown cannot even show, and typing invites units mistakes. 15/30/60/120/300
 * are the lengths a person actually wants between "send it" and "let me write it properly".
 */
@Composable
private fun SendGracePickerDialog(
    current: Int,
    onDismiss: () -> Unit,
    onPick: (Int) -> Unit,
) {
    // 10s is the default (Gmail-style undo); leaving it out of the list meant the current
    // value could not be re-selected once changed.
    val options = listOf(10, 15, 30, 60, 120, 300)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.send_grace_dialog_title)) },
        text = {
            Column {
                options.forEach { secs ->
                    TextButton(
                        onClick = { onPick(secs) },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            stringResource(R.string.send_grace_seconds_label, secs),
                            style = if (secs == current) {
                                MaterialTheme.typography.titleSmall
                            } else {
                                MaterialTheme.typography.bodyMedium
                            },
                        )
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(R.string.pin_cancel)) }
        },
    )
}

/**
 * Appearance: light/dark mode plus the accent colour.
 *
 * Neither choice needs an activity recreate — [AppearanceState] is a Compose state object read by
 * HermesLinkTheme, so the whole tree re-themes as soon as a chip is tapped.
 */
@Composable
private fun AppearanceRow() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    Column(Modifier.fillMaxWidth()) {
        // Title lives on the section card now (SettingsSection); this row starts with the chips.
        Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            listOf(
                ThemeMode.SYSTEM to R.string.theme_system,
                ThemeMode.LIGHT to R.string.theme_light,
                ThemeMode.DARK to R.string.theme_dark,
            ).forEach { (mode, label) ->
                FilterChip(
                    selected = AppearanceState.mode == mode,
                    onClick = { AppearanceState.setMode(ctx, mode) },
                    label = { Text(stringResource(label)) },
                )
            }
        }
        // N7: Material You. Only offered where the wallpaper palette exists (Android 12+); when it
        // is on, the accent row below is inert, so it greys out instead of pretending to work.
        if (AppearanceState.dynamicAvailable(android.os.Build.VERSION.SDK_INT)) {
            Spacer(Modifier.height(Ux.spaceMd))
            Row(
                Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(
                        stringResource(R.string.dynamic_color),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        stringResource(R.string.dynamic_color_sub),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                androidx.compose.material3.Switch(
                    checked = AppearanceState.dynamicColor,
                    onCheckedChange = { AppearanceState.setDynamicColor(ctx, it) },
                    modifier = Modifier.semantics {
                        contentDescription = ctx.getString(R.string.dynamic_color)
                    },
                )
            }
        }
        Spacer(Modifier.height(Ux.spaceMd))
        Text(
            stringResource(R.string.accent_color),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant.let {
                if (AppearanceState.dynamicColor) it.copy(alpha = 0.45f) else it
            },
        )
        Spacer(Modifier.height(Ux.spaceXs))
        val paletteInert = AppearanceState.dynamicColor
        Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceSm)) {
            Accents.forEach { accent ->
                val selected = AppearanceState.accent.key == accent.key
                Box(
                    Modifier
                        .size(34.dp)
                        .alpha(if (paletteInert) 0.35f else 1f)
                        .clip(CircleShape)
                        .background(accent.seed)
                        .border(
                            width = if (selected) 2.dp else 1.dp,
                            color = if (selected) {
                                MaterialTheme.colorScheme.onSurface
                            } else {
                                MaterialTheme.colorScheme.outlineVariant
                            },
                            shape = CircleShape,
                        )
                        // 动态取色开着时，手动主题色不会生效：让它不可点，
                        // 而不是"点了没反应"（截图里看不出区别，用户只会以为坏了）。
                        .clickable(enabled = !paletteInert) { AppearanceState.setAccent(ctx, accent.key) }
                        // Named for screen readers, and it makes the dot tappable by name in
                        // UI tests instead of by hardcoded coordinates.
                        .semantics {
                            contentDescription = ctx.getString(
                                R.string.accent_named,
                                accent.key,
                            )
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    if (selected) {
                        Icon(
                            Icons.Filled.Check,
                            contentDescription = null,
                            tint = if (accent.seed.luminance() > 0.5f) Color.Black.copy(alpha = 0.7f)
                            else Color.White.copy(alpha = 0.9f),
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
            }
        }
    }
}

/**
 * Selection checkbox shown next to every bubble while multi-select is active. Filled with a tick
 * when the message is included, a hollow ring otherwise, so the current selection is readable at a
 * glance without relying on the bubble tint.
 */
@Composable
internal fun SelectMark(selected: Boolean) {
    val tint = MaterialTheme.colorScheme.primary
    Box(
        Modifier
            .size(22.dp)
            .clip(CircleShape)
            .background(if (selected) tint else Color.Transparent)
            .border(
                width = if (selected) 0.dp else 1.5.dp,
                color = if (selected) Color.Transparent else MaterialTheme.colorScheme.outline,
                shape = CircleShape,
            ),
        contentAlignment = Alignment.Center,
    ) {
        if (selected) {
            Icon(
                Icons.Filled.Check,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onPrimary,
                modifier = Modifier.size(14.dp),
            )
        }
    }
}

/**
 * In-app language switch. Uses AppCompatDelegate so it works below API 33 too; the choice is
 * persisted by the framework and applied by recreating the activity.
 */
@Composable
private fun LanguageRow() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val current = androidx.core.os.LocaleListCompat.getDefault()
    val active = current.toLanguageTags().ifBlank { "system" }
    Column(Modifier.fillMaxWidth()) {
        Text(
            stringResource(R.string.language),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f),
        )
        Spacer(Modifier.height(Ux.spaceXs))
        Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            listOf(
                "system" to stringResource(R.string.language_system),
                "en" to stringResource(R.string.language_english),
                "zh-CN" to stringResource(R.string.language_chinese),
            ).forEach { (tag, label) ->
                // 系统区域是 "en-US"/"zh-Hans-CN" 这类带地区的形式，按前缀比；
                // 原来用 == 比 "en"，在英文系统上三个选项一个都不亮（实测截图里看不出选了哪个）。
                val selected = if (tag == "system") {
                    active.isBlank()
                } else {
                    active.equals(tag, true) || active.startsWith("$tag-", true)
                }
                // 和主题选择同一控件（FilterChip）：原来用 Button + surface 底色，
                // 浅色主题下未选中项与卡片同色，三个选项像散落的文字，也看不出当前选的是哪个。
                androidx.compose.material3.FilterChip(
                    selected = selected,
                    onClick = {
                        val locales = if (tag == "system") {
                            androidx.core.os.LocaleListCompat.getEmptyLocaleList()
                        } else {
                            androidx.core.os.LocaleListCompat.forLanguageTags(tag)
                        }
                        androidx.appcompat.app.AppCompatDelegate.setApplicationLocales(locales)
                        (ctx as? android.app.Activity)?.recreate()
                    },
                    label = { Text(label, style = MaterialTheme.typography.bodySmall) },
                    leadingIcon = if (selected) {
                        {
                            Icon(
                                Icons.Filled.Check,
                                contentDescription = null,
                                modifier = Modifier.size(16.dp),
                            )
                        }
                    } else null,
                )
            }
        }
    }
}

/** PIN lock controls: the gate itself lives in MainActivity (see HermesLinkRoot). */
@Composable
private fun PinRow(enabled: Boolean, onChange: () -> Unit, onDisable: () -> Unit) {
    Column(Modifier.fillMaxWidth()) {
        Text(
            stringResource(R.string.pin_section) + if (enabled) " · " + stringResource(R.string.pin_enabled_on) else "",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f),
        )
        Spacer(Modifier.height(Ux.spaceXs))
        Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
            Button(
                onClick = onChange,
                contentPadding = PaddingValues(horizontal = Ux.spaceSm, vertical = 6.dp),
            ) {
                Text(
                    stringResource(if (enabled) R.string.pin_change else R.string.pin_set),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (enabled) {
                TextButton(onClick = onDisable) {
                    Text(stringResource(R.string.pin_disable), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

// ---------------------------------------------------------------- contacts

/**
 * Storage & cleanup — a user feature, not a debug tool.
 *
 * Owner: "缓存都有2个G了？该加个清理功能了". The table names every bucket with its size, and the chat
 * database is shown but explicitly not clearable: a sweep that might eat the conversation is a sweep
 * nobody presses.
 */
/**
 * 发送队列：现在到底有什么没发出去、为什么没发出去、能不能不再发。
 *
 * 为什么要有这一页：诊断能报 `outbox: 1`，而 App 里没有任何地方能显示那一条（2026-10-31
 * owner 实测）。一条看不见的待发消息在排障时等于不存在——用户只能说"我觉得有东西没发出去"，
 * 而工程师只能猜。这一页把重试次数、最后错误和两个动作（立即发送 / 删除）摊在同一屏。
 */
@Composable
private fun OutboxSection() {
    val manager = Link.outboxOrNull()
    val scope = rememberCoroutineScope()
    if (manager == null) {
        Text(stringResource(R.string.outbox_unavailable), style = Ux.bodySm,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    val rows by manager.observeAll().collectAsState(initial = emptyList())
    if (rows.isEmpty()) {
        Text(stringResource(R.string.outbox_empty), style = Ux.bodySm,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    Column(Modifier.fillMaxWidth()) {
        rows.forEach { row ->
            Column(Modifier.fillMaxWidth().padding(vertical = Ux.spaceXs)) {
                Text(
                    row.text.replace('\n', ' ').take(120).ifBlank { "（附件）" },
                    style = Ux.body, maxLines = 2,
                )
                Text(
                    "${row.node}/${row.profile} · ${row.state} · 尝试 ${row.attemptCount} 次" +
                        (row.lastError?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""),
                    style = Ux.bodySm,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 2,
                )
                Row {
                    TextButton(onClick = { scope.launch { manager.fireNow(row.clientMsgId) } }) {
                        Text(stringResource(R.string.outbox_retry))
                    }
                    TextButton(onClick = { scope.launch { manager.drop(row.clientMsgId) } }) {
                        Text(stringResource(R.string.outbox_delete))
                    }
                }
            }
            SectionDivider()
        }
    }
}

@Composable
private fun StorageSection() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    // Counted on entry and again whenever the screen comes back to the foreground. Without the
    // re-count the numbers were a snapshot from the first composition: the owner staged an attachment,
    // returned, and saw "no change" (his words) because nothing recounted.
    var rows by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(storageRows(ctx)) }
    androidx.compose.runtime.LaunchedEffect(Unit) {
        rows = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { storageRows(ctx) }
    }
    val lifecycleOwner = androidx.compose.ui.platform.LocalLifecycleOwner.current
    androidx.compose.runtime.DisposableEffect(lifecycleOwner) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            if (event == androidx.lifecycle.Lifecycle.Event.ON_RESUME) {
                rows = storageRows(ctx)
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    var message by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf<String?>(null) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()

    Column(Modifier.fillMaxWidth()) {
        // 标题与摘要由外层 SettingsSection 提供，这里从总占用开始。
        Spacer(Modifier.height(Ux.space2xs))
        val cacheTotal = rows.filter { it.bucket != null }.sumOf { it.bytes } +
            (rows.firstOrNull { it.label == ctx.getString(R.string.storage_row_diagnostics) }?.bytes ?: 0L)
        Text(
            stringResource(R.string.storage_total, humanBytes(cacheTotal)),
            style = MaterialTheme.typography.labelMedium,
        )
        rows.forEach { row ->
            Row(
                Modifier.fillMaxWidth().padding(vertical = Ux.space2xs),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(row.label, style = MaterialTheme.typography.bodySmall)
                    Text(
                        humanBytes(row.bytes) + " · " + stringResource(R.string.storage_files, row.files),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                if (row.bucket != null) {
                    TextButton(onClick = {
                        scope.launch {
                            val freed = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                                clearOne(ctx, row.bucket)
                            }
                            // Record WHICH bucket was swept and what it freed: "清理安装包把附件也清了？"
                            // is unanswerable from a screenshot taken after the fact, and this line in
                            // the next snapshot's features.lastOps answers it in one read.
                            Diagnostics.note("storage.clear", "${row.bucket.id} freed $freed B")
                            rows = storageRows(ctx)
                            message = if (freed > 0) ctx.getString(R.string.storage_freed, humanBytes(freed))
                            else ctx.getString(R.string.storage_nothing)
                        }
                    }) { Text(stringResource(R.string.storage_clear)) }
                }
            }
        }
        Button(
            onClick = {
                scope.launch {
                    val freed = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                        clearAllCaches(ctx)
                    }
                    Diagnostics.note("storage.clear", "ALL freed $freed B")
                    rows = storageRows(ctx)
                    message = if (freed > 0) ctx.getString(R.string.storage_freed, humanBytes(freed))
                    else ctx.getString(R.string.storage_nothing)
                }
            },
            modifier = Modifier.fillMaxWidth(),
        ) { Text(stringResource(R.string.storage_clear_all)) }
        message?.let {
            Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
        }
    }
}

/** 一级目录的一行：标题 + 当前值 + 箭头。当前值让人不点进去就知道现在是什么。 */
@Composable
private fun SettingsNavRow(title: String, value: String, onClick: () -> Unit) {
    Row(
        // 行高由 token 决定，不再用 14dp 上下留白堆高度：那会让行高随字体大小漂移，
        // 也不受设计系统约束（实测 92dp/行，一屏只放 7 行）。
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = Ux.rowCompact)
            .clickable(onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(title, style = Ux.body, modifier = Modifier.weight(1f))
        if (value.isNotBlank()) {
            Text(
                value,
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                modifier = Modifier.padding(start = Ux.spaceXs).widthIn(max = 180.dp),
            )
        }
        Icon(
            androidx.compose.material.icons.Icons.Filled.ChevronRight,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** 目录 key → 二级页标题。 */
@Composable
private fun pageTitle(key: String): String = when (key) {
    "connection" -> stringResource(R.string.settings_section_connection)
    "background" -> stringResource(R.string.bg_section)
    "appearance" -> stringResource(R.string.appearance)
    "quiet" -> stringResource(R.string.quiet_title)
    "handoff" -> stringResource(R.string.handoff_title)
    "security" -> stringResource(R.string.settings_section_security)
    "devices" -> stringResource(R.string.devices_title)
    "storage" -> stringResource(R.string.storage_title)
    "outbox" -> stringResource(R.string.outbox_title)
    "maintenance" -> stringResource(R.string.settings_section_maintenance)
    "about" -> stringResource(R.string.settings_section_about)
    else -> stringResource(R.string.settings_title)
}

/** 关于页顶部的产品标识：logo + 名称 + 一句定位，放在版本号上面。 */
@Composable
private fun AboutHeader() {
    Column(
        modifier = Modifier.fillMaxWidth().padding(vertical = Ux.spaceSm),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        // 用前景层 PNG，不用 R.mipmap.ic_launcher：后者是自适应图标（XML），
        // painterResource 只吃矢量图或位图，直接加载会抛
        // "Only VectorDrawables and rasterized asset types are supported" 而闪退（实测）。
        Box(
            modifier = Modifier
                .size(72.dp)
                .clip(androidx.compose.foundation.shape.RoundedCornerShape(18.dp))
                .background(Color(0xFF0E1A2B)),
            contentAlignment = Alignment.Center,
        ) {
            androidx.compose.foundation.Image(
                painter = androidx.compose.ui.res.painterResource(id = R.drawable.ic_launcher_foreground),
                contentDescription = null,
                modifier = Modifier.size(56.dp),
            )
        }
        Text(
            text = "HermesLink",
            style = MaterialTheme.typography.titleMedium,
            modifier = Modifier.padding(top = Ux.spaceSm),
        )
        Text(
            text = stringResource(R.string.about_tagline),
            style = Ux.bodySm,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
            modifier = Modifier.padding(top = Ux.space2xs),
        )
    }
}

/** 连接行显示的当前值：只给主机名，完整地址会把一行撑爆。 */
private fun hostOf(url: String): String =
    url.substringAfter("://").substringBefore("/").ifBlank { "未配置" }


/**
 * 设置页里「标题 + 若干行说明」的信息行。
 *
 * 关于页原来四行各写一个 `padding(vertical = 6/10/14.dp)`，同一张卡片里行高 42/46/50dp 三种；
 * 48dp 的 `Ux.rowCompact` 是设置页统一的目录行高，信息行没有理由另开一套。竖向留白只取
 * `Ux.spaceXs`，行高下限取 `Ux.rowCompact` —— 高与宽的节奏都由 token 决定。
 */
@Composable
private fun SettingsInfoRow(
    title: String,
    lines: List<String>,
    onClick: (() -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .heightIn(min = Ux.rowCompact)
            .padding(vertical = Ux.spaceXs),
        verticalArrangement = Arrangement.Center,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
            trailing?.invoke()
        }
        lines.filter { it.isNotBlank() }.forEach {
            Text(
                it,
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}


/**
 * 「标题在左、值在右」的一行 —— 设置页里所有行都是这个读法，关于页原来把两行写成了上下堆叠，
 * 一进页面就像换了一套排版。长值（端点、sha）用中点省略，完整值仍可点选复制。
 */
@Composable
private fun SettingsKeyValueRow(
    title: String,
    value: String,
    mono: Boolean = false,
    showsDivider: Boolean = true,
) {
    Row(
        modifier = Modifier.fillMaxWidth().heightIn(min = Ux.rowCompact),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // 按比例分：标题占 45%、值占 55%，不写死像素宽度 —— 宽屏/分屏下两边都跟着走，
        // 也不会因为值太长把标题挤成竖排。
        Text(
            title,
            style = MaterialTheme.typography.bodyLarge,
            modifier = Modifier.weight(0.45f),
        )
        Text(
            value,
            style = if (mono) Ux.code else Ux.bodySm,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = androidx.compose.ui.text.style.TextAlign.End,
            maxLines = 1,
            overflow = androidx.compose.ui.text.style.TextOverflow.MiddleEllipsis,
            modifier = Modifier.weight(0.55f),
        )
    }
    if (showsDivider) SectionDivider()
}

/** 构建标识：版本号只说"哪一版"，说不清"哪个构建"。排查问题要的就是 sha 和时间。 */
@Composable
private fun BuildInfoRow() {
    Column(Modifier.fillMaxWidth()) {
        SettingsKeyValueRow(
            title = stringResource(R.string.about_version),
            value = "${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})",
            mono = true,
        )
        SettingsKeyValueRow(
            title = stringResource(R.string.about_build),
            value = "${BuildConfig.GIT_SHA} · ${BuildConfig.BUILD_TIME}",
            mono = true,
            showsDivider = false,
        )
    }
}

/** 当前连的是哪个网关、直连走的哪个地址。报问题时第一句就该说清这个。 */
@Composable
private fun ConnectionInfoRow(store: SecureStore) {
    Column(Modifier.fillMaxWidth()) {
        SettingsKeyValueRow(
            title = stringResource(R.string.about_connection),
            value = hostOf(store.server).ifBlank { "—" },
            mono = true,
            showsDivider = store.directServer.isNotBlank(),
        )
        if (store.directServer.isNotBlank()) {
            SettingsKeyValueRow(
                title = stringResource(R.string.about_direct),
                value = hostOf(store.directServer),
                mono = true,
                showsDivider = false,
            )
        }
    }
}

/**
 * #171 断线可观测面：设备名 / 当前路径 / 最后一次失败。三行全部来自本机已知事实，所以断线时仍然
 * 是满的 —— 这正是它区别于连接配置行的地方（配置行读「期望连哪里」，这里读「我是谁、为什么断」）。
 */
@Composable
private fun ConnectionDiagnosticsRow() {
    val endpoint by Link.activeEndpoint
    val direct by Link.usingDirect
    val reason by Link.reason
    val ctx = androidx.compose.ui.platform.LocalContext.current
    // Build.MODEL 是给人看的名字（"Pixel 7"），Build.DEVICE 是代号；都取不到才回落占位串。
    val model = listOf(android.os.Build.MODEL, android.os.Build.DEVICE)
        .firstOrNull { !it.isNullOrBlank() }
    val diag = connectDiagnostics(
        device = model,
        endpoint = endpoint,
        direct = direct,
        reason = reason,
        deviceFallback = ctx.getString(R.string.connect_diag_device_unknown),
        failureFallback = ctx.getString(R.string.connect_diag_no_failure),
    )
    val pathLabel = stringResource(when (diag.path) {
        ConnectPath.DIRECT -> R.string.connect_path_direct
        ConnectPath.GATEWAY -> R.string.connect_path_gateway
        ConnectPath.TCP -> R.string.connect_path_tcp
    })
    // 能分类就给出可操作的一句，分不了照原样显示；没有失败时**不**走 Failures.text（会把占位串
    // 也归成一条通用错误）。
    val failureLabel = if (reason.isNullOrBlank()) diag.failure else Failures.text(ctx, reason) ?: diag.failure
    SettingsSection(title = stringResource(R.string.connect_diag_title)) {
        SettingsKeyValueRow(stringResource(R.string.connect_diag_device), diag.device)
        SettingsKeyValueRow(stringResource(R.string.connect_diag_path), pathLabel)
        SettingsKeyValueRow(stringResource(R.string.connect_diag_failure), failureLabel, showsDivider = false)
    }
}

/**
 * 开源许可。
 *
 * 这不是"礼貌性链接"：打包进来的 OkHttp、Coil、Compose 都是 Apache-2.0，
 * 许可证要求分发时保留声明。清单写死在这里而不是运行时扫描依赖，是因为这行字是给读者的，
 * 扫描结果里会混进一堆编译期依赖，反而没人看。
 */
@Composable
private fun OpenSourceRow() {
    var open by remember { mutableStateOf(false) }
    if (open) {
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { open = false },
            title = { Text(stringResource(R.string.about_oss_title)) },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text(OSS_TEXT, style = Ux.bodySm)
                }
            },
            confirmButton = {
                TextButton(onClick = { open = false }) { Text(stringResource(R.string.done)) }
            },
        )
    }
    SettingsInfoRow(
        title = stringResource(R.string.about_oss_title),
        lines = emptyList(),
        onClick = { open = true },
        trailing = {
            Icon(
                androidx.compose.material.icons.Icons.Filled.ChevronRight,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        },
    )
}

private val OSS_TEXT = """
HermesLink 使用了以下开源组件，均遵循 Apache License 2.0：

• OkHttp（Square）—— HTTP / WebSocket 客户端
• Coil（Coil Contributors）—— 图片加载
• Jetpack Compose / Material 3（Google）—— 界面框架
• Kotlin 标准库与协程（JetBrains）

Apache License 2.0 全文：https://www.apache.org/licenses/LICENSE-2.0
""".trimIndent()

/** 隐私一句话：这条是产品的底线，不是法律条款。 */
@Composable
private fun PrivacyNote() {
    Text(
        stringResource(R.string.about_privacy),
        style = Ux.bodySm,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.fillMaxWidth().heightIn(min = Ux.rowCompact).padding(vertical = Ux.spaceXs),
    )
}
