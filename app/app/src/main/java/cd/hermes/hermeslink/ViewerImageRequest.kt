package cd.hermes.hermeslink

import coil.size.Size
import java.io.File
import kotlin.math.sqrt

/**
 * A-445: what the full-screen picture viewer asks Coil to decode.
 *
 * The viewer used to render a bare `AsyncImage(url)`. Coil's default request size is the
 * composable's bounds, so it decoded — and then memoised under the URL — a *screen-sized*,
 * downscaled bitmap: the preview was blurry and stayed blurry no matter how far you zoomed. Only
 * "Save image" (which fetches the original bytes) looked sharp. The mac viewer draws
 * `NSImage(data:)` at the picture's native size (`LargeImageView`), so the two ends disagreed;
 * this pins the Android end to the original pixels as well.
 *
 * Kept out of the composable so a plain unit test can pin "we ask for the original pixels" — the
 * reported defect — without a device.
 */
internal data class ViewerImageSpec(val model: Any, val size: Size)

/**
 * The model and decode size for one viewer page.
 *
 * [localFile] is the already-downloaded original bytes ([MediaCache]); when present the picture is
 * drawn from that file (a disk read of the original), otherwise from [url]. Either way the decode
 * size is [Size.ORIGINAL] unless the caller has hit an out-of-memory while decoding this picture —
 * [original] = false then bounds the decode to a box of [fallbackDimension] so a pathological image
 * degrades instead of crashing the app.
 */
internal fun viewerImageSpec(
    url: String,
    localFile: File?,
    original: Boolean,
    fallbackDimension: Int,
): ViewerImageSpec = ViewerImageSpec(
    model = localFile ?: url,
    size = if (original) Size.ORIGINAL else Size(fallbackDimension, fallbackDimension),
)

/**
 * The square box an out-of-memory fallback decode is fitted into.
 *
 * Derived from the heap we are allowed to use, not a fixed number: roughly a quarter of the max
 * heap, at 4 bytes/pixel (ARGB_8888), clamped so it can neither be uselessly small nor admit a
 * multi-hundred-MB bitmap. `out-of-memory` is only reached on pictures too large for
 * [Size.ORIGINAL]; everything else is decoded at full resolution.
 */
internal fun fallbackDecodeDimension(maxMemoryBytes: Long): Int {
    val pixelBudget = (maxMemoryBytes / 4 / 4).coerceIn(1_000_000L, 16_000_000L)
    return sqrt(pixelBudget.toDouble()).toInt().coerceIn(1080, 4096)
}

/** Is this failure an `OutOfMemoryError`, directly or wrapped by the decoder? */
internal fun causedByOutOfMemory(throwable: Throwable?): Boolean {
    var cur = throwable
    while (cur != null) {
        if (cur is OutOfMemoryError) return true
        cur = cur.cause
    }
    return false
}
