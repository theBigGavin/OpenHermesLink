package cd.hermes.hermeslink

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.res.ResourcesCompat
import kotlinx.coroutines.launch
import org.connectbot.terminal.Terminal
import org.connectbot.terminal.TerminalEmulator
import org.connectbot.terminal.TerminalEmulatorFactory

/**
 * SSH terminal that reaches the node through the gateway's raw TCP relay.
 *
 * The terminal itself is **ConnectBot's termlib** (Apache-2.0, `org.connectbot:termlib`), the
 * same VT emulator and Compose widget ConnectBot ships — not a hand-written parser. That
 * parser had been patched three times (erase semantics, wrap width, prompt repaints) before it
 * was clear the right move was to take the battle-tested engine, including colour, selection,
 * scrollback and IME handling.
 *
 * The private key is pasted once and kept in the Keystore-backed [SecureStore]; sshj does the
 * cryptography on this device. The gateway only relays encrypted bytes.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TerminalScreen(
    store: SecureStore,
    onBack: () -> Unit,
    /** Inside the home tabs the tab bar owns navigation, so no back arrow is drawn. */
    embedded: Boolean = false,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()

    var targets by remember { mutableStateOf<List<String>>(emptyList()) }
    var target by remember { mutableStateOf(store.sshTarget) }
    var user by remember { mutableStateOf(store.sshUser) }
    var key by remember { mutableStateOf(store.sshPrivateKey) }
    var showTargets by remember { mutableStateOf(false) }
    val connected = TerminalSession.connected.value
    var busy by remember { mutableStateOf(false) }
    val error = TerminalSession.error.value

    // Icons render now that a Nerd Font ships with the app, so colours stay on by default; the
    // checkbox is for the case where a theme's prompt is still unreadable on a phone.
    var plainPrompt by remember { mutableStateOf(false) }

    val emulator = remember { TerminalSession.emulatorOrCreate() }
    // The widget only receives keystrokes once something asks for focus; without this the
    // terminal looked connected but ignored the keyboard (measured: mInputShown=false).
    val termFocus = remember { androidx.compose.ui.focus.FocusRequester() }

    val typeface = remember {
        androidx.core.content.res.ResourcesCompat.getFont(ctx, R.font.terminal_nerd)
            ?: android.graphics.Typeface.MONOSPACE
    }

    LaunchedEffect(connected) {
        if (connected) {
            kotlinx.coroutines.delay(300)
            runCatching { termFocus.requestFocus() }
        }
    }

    LaunchedEffect(Unit) {
        try {
            targets = Link.relayTargets()
            if (target.isBlank() && targets.isNotEmpty()) target = targets.first()
        } catch (e: Exception) {
            TerminalSession.error.value = e.message
        }
    }

    var hosts by remember { mutableStateOf(SshHosts.parse(store.sshHosts)) }
    var showAdd by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf(SshHost("", "", "")) }

    /**
     * One connect path for every entry point (saved host, relay target, the button). It used to
     * live inline in the button's onClick, so a saved host could not reuse it.
     */
    fun connect(hostTarget: String, hostUser: String, viaGateway: Boolean = false) {
        if (busy) return
        // Read the key at call time. A composition-scoped copy went stale as soon as the key was
        // generated on this screen: the Connect button stayed disabled and a saved host did nothing
        // at all, with no error anywhere (measured on the emulator).
        val pem = store.sshPrivateKey
        if (pem.isBlank()) {
            TerminalSession.error.value = ctx.getString(R.string.ssh_key_missing)
            return
        }
        busy = true
        scope.launch {
            try {
                store.sshPrivateKey = pem
                store.sshUser = hostUser
                store.sshTarget = hostTarget
                target = hostTarget
                user = hostUser
                val term = SshTerminal(store)
                val dims = emulator.dimensions
                kotlinx.coroutines.withTimeout(150_000) {
                    term.connect(
                        target = hostTarget,
                        user = hostUser,
                        plainPrompt = plainPrompt,
                        viaGateway = viaGateway,
                        columns = dims.columns,
                        rows = dims.rows,
                        onOutput = { bytes -> emulator.writeInput(bytes) },
                    )
                }
                TerminalSession.attach(term)
                term.resize(dims.columns, dims.rows, dims.widthPixels, dims.heightPixels)
            } catch (e: Exception) {
                TerminalSession.fail(e.message ?: e::class.java.simpleName)
            } finally {
                busy = false
            }
        }
    }

    if (showAdd) {
        SshHostDialog(
            initial = editing,
            onDismiss = { showAdd = false },
            onSave = { host ->
                hosts = SshHosts.upsert(hosts, host)
                store.sshHosts = SshHosts.serialize(hosts)
                store.sshTarget = host.target
                store.sshUser = host.user
                target = host.target
                user = host.user
                showAdd = false
            },
        )
    }

    AppScaffold(
        embedded = embedded,
        topBar = {
            AppTopBar(
                title = stringResource(R.string.terminal_title),
                embedded = embedded,
                onBack = if (embedded) null else onBack,
                actions = {
                    if (connected) {
                        TextButton(onClick = { TerminalSession.disconnect() }) {
                            Text(stringResource(R.string.disconnect))
                        }
                    }
                },
            )
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            if (!connected) {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .verticalScroll(rememberScrollState())
                        .padding(Ux.spaceMd),
                    verticalArrangement = Arrangement.spacedBy(Ux.spaceSm),
                ) {
                    // Key first: without one nothing else on this screen can work, and the old
                    // layout buried it below two text fields as if it were optional.
                    KeyCard(
                        store = store,
                        onKeyChanged = { key = it },
                    )

                    Text(
                        stringResource(R.string.ssh_hosts),
                        style = MaterialTheme.typography.titleSmall,
                        modifier = Modifier.padding(top = Ux.spaceSm),
                    )
                    if (hosts.isEmpty()) {
                        Text(
                            stringResource(R.string.ssh_hosts_empty),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    } else {
                        hosts.forEach { host ->
                            SshHostRow(
                                host = host,
                                onClick = { connect(host.target, host.user, host.viaGateway) },
                                onDelete = {
                                    hosts = SshHosts.remove(hosts, host)
                                    store.sshHosts = SshHosts.serialize(hosts)
                                },
                            )
                        }
                    }
                    OutlinedButton(
                        onClick = { editing = SshHost("", "", "") ; showAdd = true },
                        modifier = Modifier.fillMaxWidth(),
                    ) { Text(stringResource(R.string.ssh_host_add)) }

                    if (targets.isNotEmpty()) {
                        Text(
                            stringResource(R.string.ssh_relay_targets),
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(top = Ux.spaceSm),
                        )
                        targets.forEach { t ->
                            // Relay targets are, by definition, reached through the gateway.
                            TextButton(onClick = { connect(t, user, viaGateway = true) }) { Text(t) }
                        }
                    }

                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(checked = plainPrompt, onCheckedChange = { plainPrompt = it })
                        Text(
                            stringResource(R.string.plain_prompt),
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }

                    Button(
                        enabled = !busy && target.isNotBlank() && user.isNotBlank() && store.sshPrivateKey.isNotBlank(),
                        onClick = { connect(target, user) },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        if (busy) CircularProgressIndicator(Modifier.padding(end = Ux.spaceXs))
                        Text(stringResource(R.string.connect))
                    }
                    error?.let {
                        Text(
                            stringResource(R.string.send_failed, it),
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
            } else {
                // A shell that sleeps its screen mid-build is a dropped session: the phone's
                // default is 30s, and `make` on a node takes longer than that.
                val view = androidx.compose.ui.platform.LocalView.current
                androidx.compose.runtime.DisposableEffect(Unit) {
                    view.keepScreenOn = true
                    onDispose { view.keepScreenOn = false }
                }
                Terminal(
                    terminalEmulator = emulator,
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                    typeface = typeface,
                    // 9sp keeps ~80 columns visible on a 1080px-wide phone. At 12sp only ~55
                    // columns fit, and anything formatted for 80 (Ubuntu's MOTD, most tools)
                    // gets clipped on the right — correct terminal behaviour, wrong default here.
                    initialFontSize = 9.sp,
                    minFontSize = 6.sp,
                    maxFontSize = 20.sp,
                    backgroundColor = Color(0xFF0B0F14),
                    foregroundColor = Color(0xFFE6E6E6),
                    keyboardEnabled = true,
                    showSoftKeyboard = true,
                    focusRequester = termFocus,
                )
                // A phone keyboard has no Ctrl, no Esc and no arrows, which makes vim, tmux and
                // htop unusable over SSH. These send the raw sequences directly to the session.
                androidx.compose.foundation.layout.Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = Ux.space2xs, vertical = 2.dp),
                    horizontalArrangement = Arrangement.spacedBy(Ux.space2xs),
                ) {
                    listOf(
                        "Esc" to "\u001b",
                        "Tab" to "\t",
                        "Ctrl-C" to "\u0003",
                        "Ctrl-D" to "\u0004",
                        "Ctrl-Z" to "\u001a",
                        "Ctrl-L" to "\u000c",
                        "Ctrl-R" to "\u0012",
                        "↑" to "\u001b[A",
                        "↓" to "\u001b[B",
                        "→" to "\u001b[C",
                        "←" to "\u001b[D",
                        "|" to "|",
                        "~" to "~",
                        "-" to "-",
                        "/" to "/",
                    ).forEach { (label, seq) ->
                        androidx.compose.material3.Surface(
                            onClick = { TerminalSession.terminal?.sendBytes(seq.toByteArray(Charsets.UTF_8)) },
                            shape = androidx.compose.foundation.shape.RoundedCornerShape(6.dp),
                            color = MaterialTheme.colorScheme.surfaceVariant,
                        ) {
                            Text(
                                label,
                                style = MaterialTheme.typography.labelMedium,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}

/**
 * The key is the first thing on this screen because nothing else works without it, and because
 * "paste a private key" assumed the user already had one on the phone. Generate mints a pair here
 * and shows the PUBLIC half, which is the only thing that needs to reach a server.
 */
@Composable
private fun KeyCard(store: SecureStore, onKeyChanged: (String) -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var status by remember { mutableStateOf(store.sshPrivateKey) }
    var pasteOpen by remember { mutableStateOf(false) }
    var pasteText by remember { mutableStateOf("") }
    var publicKey by remember { mutableStateOf(store.sshPublicKey) }
    var note by remember { mutableStateOf("") }

    val importer = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.OpenDocument()
    ) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        runCatching {
            val text = ctx.contentResolver.openInputStream(uri)?.bufferedReader()?.use { it.readText() }
                ?: return@runCatching
            if (!SshKeygen.looksUsable(text)) throw IllegalArgumentException("not an OpenSSH RSA key")
            store.sshPrivateKey = text
            status = text
            onKeyChanged(text)
            note = ctx.getString(R.string.ssh_key_imported)
        }.onFailure { note = it.message ?: it.javaClass.simpleName }
    }

    androidx.compose.material3.Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Ux.spaceMd), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.ssh_key_title), style = MaterialTheme.typography.titleSmall)
            Text(
                if (status.isBlank()) stringResource(R.string.ssh_key_missing)
                else stringResource(R.string.ssh_key_saved, SshKeygen.fingerprint(publicKey)),
                style = MaterialTheme.typography.bodySmall,
                color = if (status.isBlank()) MaterialTheme.colorScheme.error
                else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            androidx.compose.foundation.layout.FlowRow(
                horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs),
                verticalArrangement = Arrangement.spacedBy(Ux.spaceXs),
            ) {
                OutlinedButton(onClick = {
                    scope.launch {
                        note = ""
                        runCatching {
                            val generated = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                                SshKeygen.generate()
                            }
                            store.sshPrivateKey = generated.privatePem
                            store.sshPublicKey = generated.publicLine
                            status = generated.privatePem
                            publicKey = generated.publicLine
                            onKeyChanged(generated.privatePem)
                        }.onFailure { note = it.message ?: it.javaClass.simpleName }
                    }
                }) { Text(stringResource(R.string.ssh_key_generate)) }

                OutlinedButton(onClick = { importer.launch(arrayOf("*/*")) }) {
                    Text(stringResource(R.string.ssh_key_import))
                }
                OutlinedButton(onClick = { pasteOpen = !pasteOpen }) {
                    Text(stringResource(R.string.ssh_key_paste))
                }
                if (publicKey.isNotBlank()) {
                    OutlinedButton(onClick = {
                        val clip = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                            as android.content.ClipboardManager
                        clip.setPrimaryClip(android.content.ClipData.newPlainText("ssh public key", publicKey))
                        note = ctx.getString(R.string.ssh_key_copied)
                    }) { Text(stringResource(R.string.ssh_key_copy_public)) }
                }
            }
            if (publicKey.isNotBlank()) {
                Text(
                    publicKey,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 3,
                    overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                )
            }
            if (pasteOpen) {
                OutlinedTextField(
                    value = pasteText,
                    onValueChange = { pasteText = it },
                    label = { Text(stringResource(R.string.ssh_key)) },
                    minLines = 3,
                    maxLines = 8,
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(
                    enabled = pasteText.isNotBlank(),
                    onClick = {
                        if (SshKeygen.looksUsable(pasteText)) {
                            store.sshPrivateKey = pasteText
                            status = pasteText
                            onKeyChanged(pasteText)
                            note = ctx.getString(R.string.ssh_key_imported)
                            pasteOpen = false
                        } else {
                            note = ctx.getString(R.string.ssh_key_unusable)
                        }
                    },
                ) { Text(stringResource(R.string.ssh_key_paste_confirm)) }
            }
            if (note.isNotBlank()) {
                Text(note, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
private fun SshHostRow(host: SshHost, onClick: () -> Unit, onDelete: () -> Unit) {
    androidx.compose.material3.Card(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().clickable(onClick = onClick).padding(Ux.spaceMd),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                Text(host.display, style = MaterialTheme.typography.titleSmall)
                Text(
                    "${host.user}@${host.target}" + if (host.viaGateway) " · via gateway" else "",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            IconButton(onClick = onDelete) {
                Icon(Icons.Filled.Delete, contentDescription = stringResource(R.string.ssh_host_delete))
            }
        }
    }
}

@Composable
private fun SshHostDialog(
    initial: SshHost,
    onDismiss: () -> Unit,
    onSave: (SshHost) -> Unit,
) {
    var label by remember { mutableStateOf(initial.label) }
    var target by remember { mutableStateOf(initial.target) }
    var user by remember { mutableStateOf(initial.user) }
    var viaGateway by remember { mutableStateOf(initial.viaGateway) }
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.ssh_host_add)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Ux.spaceSm)) {
                OutlinedTextField(label, { label = it }, label = { Text(stringResource(R.string.ssh_host_label)) }, singleLine = true)
                OutlinedTextField(target, { target = it }, label = { Text(stringResource(R.string.ssh_target)) }, singleLine = true)
                OutlinedTextField(user, { user = it }, label = { Text(stringResource(R.string.ssh_user)) }, singleLine = true)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    androidx.compose.material3.Switch(checked = viaGateway, onCheckedChange = { viaGateway = it })
                    Text(
                        stringResource(R.string.ssh_via_gateway),
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(start = Ux.spaceXs),
                    )
                }
            }
        },
        confirmButton = {
            androidx.compose.material3.TextButton(
                enabled = target.isNotBlank() && user.isNotBlank(),
                onClick = { onSave(SshHost(label.trim(), target.trim(), user.trim(), viaGateway)) },
            ) { Text(stringResource(R.string.ssh_host_save)) }
        },
        dismissButton = {
            androidx.compose.material3.TextButton(onClick = onDismiss) {
                Text(stringResource(R.string.ssh_host_cancel))
            }
        },
    )
}
