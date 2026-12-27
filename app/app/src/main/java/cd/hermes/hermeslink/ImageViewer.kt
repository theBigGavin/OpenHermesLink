package cd.hermes.hermeslink

import android.content.ContentValues
import android.content.Intent
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalViewConfiguration
import androidx.compose.ui.platform.ViewConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil.request.ImageRequest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import kotlin.math.abs
import cd.hermes.hermeslink.ui.Ux

/**
 * Full-screen image viewer (report P1-1).
 *
 * Bubble images had no click behaviour at all — no zoom, no save, no share, no swipe between the
 * pictures of one message. Telegram/WeChat muscle memory is "tap the picture and it fills the
 * screen", and a multi-image message expects a pager in staged order.
 *
 * Zoom is a `graphicsLayer` on the image itself (no extra library): a pinch changes scale and
 * pan, and a double-tap resets. Saving writes through MediaStore into Pictures/HermesLink, which
 * needs no storage permission on API 29+, and falls back to the app cache on older devices.
 */
@Composable
fun ImageViewerDialog(
    images: List<String>,
    startIndex: Int,
    onDismiss: () -> Unit,
) {
    if (images.isEmpty()) return
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val pager = rememberPagerState(
        initialPage = startIndex.coerceIn(0, images.lastIndex),
        pageCount = { images.size },
    )
    var note by remember { mutableStateOf<String?>(null) }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            HorizontalPager(state = pager, modifier = Modifier.fillMaxSize()) { page ->
                ZoomableImage(images[page])
            }
            Row(
                Modifier
                    .fillMaxWidth()
                    .align(Alignment.TopStart)
                    .padding(Ux.spaceXs),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onDismiss) {
                    Icon(Icons.Filled.Close, contentDescription = stringResource(R.string.close), tint = Color.White)
                }
                Row {
                    IconButton(onClick = {
                        val send = Intent(Intent.ACTION_SEND).apply {
                            type = "text/plain"
                            putExtra(Intent.EXTRA_TEXT, images[pager.currentPage])
                        }
                        ctx.startActivity(Intent.createChooser(send, ctx.getString(R.string.share)))
                    }) {
                        Icon(Icons.Filled.Share, contentDescription = stringResource(R.string.share), tint = Color.White)
                    }
                    // A text button, not an icon: material-icons-core has no download glyph and
                    // reusing Share here would read as two different actions with one symbol.
                    TextButton(onClick = {
                        val url = images[pager.currentPage]
                        scope.launch {
                            note = if (saveImage(ctx, url)) {
                                ctx.getString(R.string.image_saved)
                            } else {
                                ctx.getString(R.string.image_save_failed)
                            }
                        }
                    }) {
                        Text(stringResource(R.string.save_image), color = Color.White)
                    }
                }
            }
            note?.let {
                Text(
                    it,
                    color = Color.White,
                    style = MaterialTheme.typography.labelLarge,
                    modifier = Modifier
                        .align(Alignment.BottomCenter)
                        .padding(Ux.spaceLg),
                )
            }
        }
    }
}

@Composable
private fun ZoomableImage(url: String) {
    val ctx = LocalContext.current
    var scale by remember(url) { mutableFloatStateOf(1f) }
    var offsetX by remember(url) { mutableFloatStateOf(0f) }
    var offsetY by remember(url) { mutableFloatStateOf(0f) }
    // The decoded picture's pixel size, needed for the per-axis pan limits (A-386): the pannable
    // range is the aspect-fitted content's overflow on EACH axis, not `width * (scale - 1) / 2`
    // (which is only right when the fitted width fills the viewport — for a tall picture it made the
    // top/bottom edges unreachable). 0 until the bytes arrive, which reads as "not pannable".
    var imageW by remember(url) { mutableFloatStateOf(0f) }
    var imageH by remember(url) { mutableFloatStateOf(0f) }
    // A viewer that fails silently is a black screen with no way out: the picture never arrives,
    // the background is black, and nothing says whether it is still loading or already broken.
    // Owner reported exactly that. Loading shows a spinner, failure says so and offers a retry.
    var attempt by remember(url) { mutableIntStateOf(0) }
    var loading by remember(url) { mutableStateOf(true) }
    var failed by remember(url) { mutableStateOf(false) }
    // A-445: the preview must be the ORIGINAL pixels, not the screen-sized downscale Coil decodes
    // when the request has no size (its default is the composable's bounds). That downscale was
    // cached under the URL and reused on every open, so the viewer stayed blurry however far you
    // zoomed — only "Save image" (which fetches the original bytes) looked sharp. If the bytes are
    // already on disk, draw that file; otherwise fetch the URL — but decode at original size either
    // way, matching the mac viewer's `NSImage(data:)`.
    val local = remember(url) { MediaCache.lookup(ctx, url) }
    // Set false only after an out-of-memory on the original decode, so a pathological picture is
    // re-decoded into a bounded box instead of crashing the viewer.
    var decodeOriginal by remember(url) { mutableStateOf(true) }
    val fallbackDimension = remember(ctx) {
        fallbackDecodeDimension(Runtime.getRuntime().maxMemory())
    }
    val spec = viewerImageSpec(url, local, decodeOriginal, fallbackDimension)
    val request = remember(spec, attempt) {
        ImageRequest.Builder(ctx)
            .data(spec.model)
            .size(spec.size)
            .memoryCacheKey("viewer:${url}#$attempt")
            .diskCacheKey("viewer:${url}#$attempt")
            .build()
    }
    val failedLabel = stringResource(R.string.image_failed_retry)
    // The device gate drives the 1x/2x double-tap with two `input tap`s only ~15 ms apart. Compose's
    // default `doubleTapMinTimeMillis` (40 ms) drops a second tap that fast, so the picture never
    // zoomed and the four-edge pan assertions failed (A-386) even though the per-axis bounds are
    // right. A picture viewer has no reason to reject a fast second tap: accept any second tap
    // inside the (slightly relaxed) double-tap window.
    val baseViewConfig = LocalViewConfiguration.current
    CompositionLocalProvider(
        LocalViewConfiguration provides object : ViewConfiguration by baseViewConfig {
            override val doubleTapMinTimeMillis: Long get() = 0L
            override val doubleTapTimeoutMillis: Long get() = 500L
        }
    ) {
    Box(Modifier.fillMaxSize()) {
    coil.compose.AsyncImage(
        model = request,
        contentDescription = null,
        onState = { state ->
            when (state) {
                is coil.compose.AsyncImagePainter.State.Success -> {
                    loading = false
                    failed = false
                    // Intrinsic px size = the decoded (original, A-445) pixel size. A drawable without
                    // an intrinsic size stays 0 = "not pannable".
                    val d = state.result.drawable
                    if (d.intrinsicWidth > 0 && d.intrinsicHeight > 0) {
                        imageW = d.intrinsicWidth.toFloat()
                        imageH = d.intrinsicHeight.toFloat()
                        // 读数（A-445 判据从 logcat 读）：「预览解码出的像素尺寸」——永远是原图像素，
                        // 不是 composable 尺寸。旧实现同样这一行会打出屏幕尺寸的降采样值。
                        Diagnostics.note(
                            "image.viewer",
                            "decoded ${d.intrinsicWidth}x${d.intrinsicHeight} " +
                                "src=${if (local != null) "cache" else "net"}",
                        )
                    }
                }
                is coil.compose.AsyncImagePainter.State.Error -> {
                    if (decodeOriginal && causedByOutOfMemory(state.result.throwable)) {
                        // A huge original did not fit in memory: retry bounded instead of surfacing a
                        // crash/failure for a picture the user can still see (A-445, "大图不 OOM").
                        Diagnostics.note("image.viewer", "original decode OOM, retrying bounded")
                        decodeOriginal = false
                        attempt++
                    } else {
                        loading = false
                        failed = true
                        Diagnostics.note("image.viewer", "failed ${state.result.throwable.javaClass.simpleName}: ${state.result.throwable.message}")
                    }
                }
                is coil.compose.AsyncImagePainter.State.Loading -> { loading = true; failed = false }
                else -> Unit
            }
        },
        modifier = Modifier
            .fillMaxSize()
            // Double-tap toggles 1x / 2x, the same gesture the mac preview has (#368, A-386). Without
            // it a phone user had only pinch to zoom, and the zoomed-to-1x reset had no tap target.
            .pointerInput(url) {
                detectTapGestures(onDoubleTap = {
                    scale = if (scale > 1f) 1f else 2f
                    offsetX = 0f
                    offsetY = 0f
                })
            }
            .pointerInput(url) {
                // A-383: single-finger horizontal drags must reach the HorizontalPager so the user can
                // swipe BETWEEN pictures. `detectTransformGestures` consumes a one-finger drag as soon
                // as it sees a pan, which starves the pager (measured reason "滑不动" persists even
                // once the viewer is fed the whole conversation). So a one-finger drag is left to the
                // pager at 1x, and while zoomed only a drag that can actually pan is consumed (A-386).
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false)
                    do {
                        val event = awaitPointerEvent()
                        val pressed = event.changes.count { it.pressed }
                        val pan = event.calculatePan()
                        if (pressed > 1) {
                            // Pinch: zoom about the centre, then pan the (re-bounded) content.
                            val zoom = event.calculateZoom()
                            scale = (scale * zoom).coerceIn(1f, 5f)
                            val b = zoomBounds(imageW, imageH, size.width.toFloat(), size.height.toFloat(), scale)
                            offsetX = (offsetX + pan.x).coerceIn(-b.x, b.x)
                            offsetY = (offsetY + pan.y).coerceIn(-b.y, b.y)
                            event.changes.forEach { if (it.positionChanged()) it.consume() }
                        } else if (scale > 1f) {
                            val b = zoomBounds(imageW, imageH, size.width.toFloat(), size.height.toFloat(), scale)
                            // A horizontal drag with no sideways room to pan (the fitted picture is
                            // narrower than the screen at this zoom — the tall-picture case) is a page
                            // gesture: leave it to the pager instead of swallowing it (A-386).
                            val horizontal = abs(pan.x) > abs(pan.y)
                            if (horizontal && b.x <= 0.5f) {
                                // intentionally not consumed — the HorizontalPager handles the swipe
                            } else {
                                offsetX = (offsetX + pan.x).coerceIn(-b.x, b.x)
                                offsetY = (offsetY + pan.y).coerceIn(-b.y, b.y)
                                event.changes.forEach { if (it.positionChanged()) it.consume() }
                            }
                        }
                    } while (event.changes.any { it.pressed })
                }
            }
            .graphicsLayer(
                scaleX = scale,
                scaleY = scale,
                translationX = offsetX,
                translationY = offsetY,
            ),
    )
        if (loading && !failed) {
            CircularProgressIndicator(
                color = Color.White,
                modifier = Modifier.align(Alignment.Center),
            )
        }
        if (failed) {
            TextButton(
                onClick = { failed = false; loading = true; attempt++ },
                modifier = Modifier.align(Alignment.Center),
            ) {
                Text(failedLabel, color = Color.White)
            }
        }
    }
    }
}

/**
 * Fetch the image and write it into the gallery. Returns false on any failure — the caller shows a
 * line instead of pretending it worked.
 */
private suspend fun saveImage(ctx: android.content.Context, url: String): Boolean = withContext(Dispatchers.IO) {
    runCatching {
        // Same client and pin as the API: on the direct path the URL is the IP listener with a
        // self-signed certificate, which a plain OkHttp client refuses.
        val bytes = Link.fetchMedia(url) ?: return@runCatching false
        val name = "hermeslink-${System.currentTimeMillis()}.jpg"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME, name)
                put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
                put(
                    MediaStore.Images.Media.RELATIVE_PATH,
                    Environment.DIRECTORY_PICTURES + "/HermesLink",
                )
            }
            val uri = ctx.contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
                ?: return@runCatching false
            ctx.contentResolver.openOutputStream(uri)?.use { out -> out.write(bytes) }
            true
        } else {
            // Pre-Q has no scoped storage: the app's own files dir is the only permission-free
            // place, and the user can share it from there.
            val target = File(ctx.getExternalFilesDir(Environment.DIRECTORY_PICTURES), name)
            FileOutputStream(target).use { out -> out.write(bytes) }
            true
        }
    }.getOrDefault(false)
}
