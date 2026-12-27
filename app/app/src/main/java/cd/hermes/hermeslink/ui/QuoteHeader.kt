package cd.hermes.hermeslink.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.R

/**
 * One reply header: a hairline bar, who it answers, and the first line of that message.
 *
 * Shared by both bubble renderers on purpose — the pending row (undo window) and the sent row used
 * to disagree: the quote appeared only after `dispatch`, so a quoted reply looked unquoted for the
 * whole countdown (owner: "为什么立即发送之后才显示引用、缓存期间没有").
 *
 * `text == null` means the original is not in the loaded window; the header still names the author
 * instead of disappearing (§13-① A).
 */
@Composable
fun QuoteHeader(
    author: String,
    text: String?,
    modifier: Modifier = Modifier,
    accent: Boolean = true,
) {
    Row(
        modifier.fillMaxWidth().padding(bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier
                .width(2.dp)
                .height(28.dp)
                .background(
                    if (accent) MaterialTheme.colorScheme.primary.copy(alpha = 0.7f)
                    else MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f)
                )
        )
        Spacer(Modifier.width(6.dp))
        Column {
            Text(
                author,
                style = MaterialTheme.typography.labelSmall,
                color = if (accent) MaterialTheme.colorScheme.primary
                else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                text?.let { cd.hermes.hermeslink.markdownPreview(it, 48) }
                    ?: stringResource(R.string.quote_not_loaded),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
