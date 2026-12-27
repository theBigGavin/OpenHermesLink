package cd.hermes.hermeslink

import android.app.Application
import coil.ImageLoader
import coil.ImageLoaderFactory
import coil.disk.DiskCache
import cd.hermes.hermeslink.data.HermesDatabase
import java.io.File

/**
 * Coil needs the API's TLS trust for **both** origins: the tunnel (real Cloudflare certificate) and
 * the direct listener (self-signed, pinned). The composite trust manager covers the pair; a pin-only
 * client rejects the tunnel and a stock client rejects the direct listener (both measured on the
 * device: pictures rendered blank either way).
 *
 * The disk cache is capped here on purpose. Coil's default grows with the device and nothing ever
 * trims it, so every picture the owner scrolled past stayed on disk — one of the biggest parts of the
 * 2 GB he reported. 256 MB holds a long scrollback on a phone screen; older entries fall out on their
 * own, and Settings can clear it on demand.
 */
class HermesLinkApp : Application(), ImageLoaderFactory {
    override fun onCreate() {
        super.onCreate()
        // Before Coil can restore a chat: media URLs are signed and expire, so the interceptor that
        // renews them needs the context from the very first request, not from the first login.
        Link.holdAppContext(this)
        // Before anything opens Room: a schema we cannot migrate must not cost the user the
        // messages they wrote and have not sent (see HermesDatabase.rescueUnmigratableOutbox).
        runCatching { HermesDatabase.rescueUnmigratableOutbox(this) }
    }

    override fun newImageLoader(): ImageLoader =
        ImageLoader.Builder(this)
            .okHttpClient { Link.mediaClient() }
            .diskCache {
                DiskCache.Builder()
                    .directory(imageCacheDir(this))
                    .maxSizeBytes(IMAGE_CACHE_MAX_BYTES)
                    .build()
            }
            // The debug build narrates its cache decisions ("isCached", "cachePolicy"); without that the
            // only visible symptom of "nothing is ever cached" is an empty directory.
            .apply { if (BuildConfig.UI_DEBUG) logger(coil.util.DebugLogger()) }
            .build()
}

internal const val IMAGE_CACHE_MAX_BYTES = 256L * 1024 * 1024

internal fun imageCacheDir(context: android.content.Context): File =
    File(context.cacheDir, "image_cache").apply { mkdirs() }

/**
 * Empty the picture cache through Coil's own handle.
 *
 * Deleting the files behind Coil's back leaves its journal pointing at entries that no longer exist;
 * `diskCache.clear()` is the supported way. Residual files are removed afterwards so the number on
 * screen cannot lie about free space.
 */
internal fun clearImageCache(context: android.content.Context): Long {
    val dir = imageCacheDir(context)
    val before = dirBytes(dir)
    runCatching { coil.Coil.imageLoader(context).diskCache?.clear() }
    runCatching {
        dir.listFiles()?.forEach { f -> runCatching { if (f.isDirectory) f.deleteRecursively() else f.delete() } }
    }
    return (before - dirBytes(dir)).coerceAtLeast(0)
}
