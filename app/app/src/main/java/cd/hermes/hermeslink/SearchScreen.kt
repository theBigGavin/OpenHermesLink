package cd.hermes.hermeslink

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.ui.Ux
import kotlinx.coroutines.delay

/**
 * One place to find a conversation or a line of text.
 *
 * Two result groups, because they answer different questions: the top matches conversations you
 * already know by name (filtered on device, instant, no round trip), the bottom matches what was
 * said (server-side, debounced). Tapping a message opens that chat **at the hit** — a search result
 * that drops you at the bottom of a three-week-old conversation is not a result.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SearchScreen(
    onBack: () -> Unit,
    onOpen: (node: String, profile: String, seq: Long) -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var hits by remember { mutableStateOf<List<SearchHit>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val focus = remember { FocusRequester() }

    val contacts = Link.contacts.toList()
    val needle = query.trim().lowercase()
    val matchedContacts = remember(needle, contacts) {
        if (needle.isEmpty()) emptyList()
        else contacts.filter { c ->
            c.profile.lowercase().contains(needle) || c.node.lowercase().contains(needle) ||
                c.preview.lowercase().contains(needle)
        }
    }

    LaunchedEffect(Unit) { focus.requestFocus() }

    // Debounced: one request per pause, not one per keystroke. Under two characters the gateway
    // answers 400 by design, so the UI says so instead of firing the request.
    LaunchedEffect(needle) {
        error = null
        if (needle.length < 2) {
            hits = emptyList()
            busy = false
            return@LaunchedEffect
        }
        busy = true
        delay(280)
        try {
            hits = Link.searchMessages(query.trim())
        } catch (cancelled: kotlinx.coroutines.CancellationException) {
            // A newer keystroke cancelled this request. Reporting that as an error put
            // "The coroutine scope left the composition" in red under perfectly good results
            // (owner, 2026-10-28). Cancellation is control flow, not failure.
            throw cancelled
        } catch (e: Exception) {
            error = e.message ?: e.javaClass.simpleName
        }
        busy = false
    }

    AppScaffold(
        embedded = false,
        topBar = {
            AppTopBar(
                title = stringResource(R.string.search),
                embedded = false,
                onBack = onBack,
            )
        },
    ) { pad ->
        Column(Modifier.fillMaxSize().padding(pad)) {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                singleLine = true,
                label = { Text(stringResource(R.string.search_hint)) },
                trailingIcon = {
                    if (query.isNotEmpty()) {
                        IconButton(onClick = { query = ""; hits = emptyList() }) {
                            Icon(Icons.Filled.Close, contentDescription = stringResource(R.string.clear))
                        }
                    }
                },
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceSm)
                    .focusRequester(focus),
            )

            when {
                needle.isEmpty() -> Hint(stringResource(R.string.search_idle))
                needle.length < 2 -> Hint(stringResource(R.string.search_too_short))
                else -> LazyColumn(Modifier.fillMaxSize()) {
                    if (matchedContacts.isNotEmpty()) {
                        item { SectionLabel(stringResource(R.string.search_conversations)) }
                        items(matchedContacts, key = { "c:" + it.node + "/" + it.profile }) { c ->
                            ResultRow(
                                title = c.profile,
                                subtitle = c.node + if (c.preview.isBlank()) "" else " · " + c.preview.take(60),
                                onClick = { onOpen(c.node, c.profile, -1L) },
                            )
                        }
                    }
                    if (busy && hits.isEmpty()) {
                        item {
                            Box(Modifier.fillMaxWidth().padding(Ux.spaceMd), Alignment.Center) {
                                CircularProgressIndicator()
                            }
                        }
                    }
                    if (hits.isNotEmpty()) {
                        item { SectionLabel(stringResource(R.string.search_messages)) }
                        items(hits, key = { "m:" + it.node + "/" + it.profile + "/" + it.seq }) { h ->
                            ResultRow(
                                title = h.text.replace("\n", " ").take(140),
                                subtitle = h.node + " · " + h.profile + " · " + h.at.take(16).replace("T", " "),
                                onClick = { onOpen(h.node, h.profile, h.seq) },
                            )
                        }
                    }
                    error?.let { item { Hint(it, error = true) } }
                    if (!busy && hits.isEmpty() && matchedContacts.isEmpty() && error == null) {
                        item { Hint(stringResource(R.string.search_no_results)) }
                    }
                }
            }
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = Ux.spaceMd, top = Ux.spaceSm, bottom = Ux.space2xs),
    )
}

@Composable
private fun ResultRow(title: String, subtitle: String, onClick: () -> Unit) {
    Column(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = Ux.spaceMd, vertical = Ux.spaceSm),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(title, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text(
            subtitle,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun Hint(text: String, error: Boolean = false) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall,
        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.fillMaxWidth().padding(Ux.spaceMd),
    )
}
