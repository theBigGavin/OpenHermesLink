package cd.hermes.hermeslink.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import cd.hermes.hermeslink.R

/**
 * N10: the image-failure state (spec §14E.2) — a placeholder box that says what happened and
 * offers the one action that fixes it, instead of an empty hole the user can only stare at.
 *
 * Coil does not retry on its own and does not cache failures, so a retry is just a fresh request
 * with fresh cache keys (the `#attempt` suffix busts any negative entry the transport layer kept).
 *
 * The failure text is also the contentDescription: device gates read the accessible tree, and a
 * screen reader must announce the hole as a failure, not skip it.
 */
@Composable
fun RetryableAsyncImage(
    url: String,
    contentDescription: String?,
    modifier: Modifier = Modifier,
    contentScale: ContentScale = ContentScale.Crop,
    onClick: (() -> Unit)? = null,
) {
    var attempt by remember(url) { mutableIntStateOf(0) }
    var failed by remember(url) { mutableStateOf(false) }
    val ctx = LocalContext.current
    val failedLabel = stringResource(R.string.image_failed_retry)
    if (failed) {
        Box(
            modifier
                .background(MaterialTheme.colorScheme.surfaceVariant)
                .clickable {
                    failed = false
                    attempt++
                }
                .semantics { this.contentDescription = failedLabel },
            contentAlignment = Alignment.Center,
        ) {
            Text(
                failedLabel,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
        }
    } else {
        val request = remember(url, attempt) {
            coil.request.ImageRequest.Builder(ctx)
                .data(url)
                .memoryCacheKey("$url#$attempt")
                .diskCacheKey("$url#$attempt")
                .build()
        }
        coil.compose.AsyncImage(
            model = request,
            contentDescription = contentDescription,
            modifier = modifier.then(
                if (onClick != null) Modifier.clickable { onClick() } else Modifier,
            ),
            contentScale = contentScale,
            onError = { failed = true },
        )
    }
}
