package cd.hermes.hermeslink

import android.content.Context
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * The picture cache, owned by us.
 *
 * Coil's disk cache was configured and never wrote a byte (measured: after a 1.8 MB picture rendered,
 * `cache/image_cache` held only an empty journal, and every re-open fetched the bytes again). Rather
 * than depend on a library's internal decision, the bytes are stored here, keyed by the media id, and
 * the LRU is ours: a bucket the user can see in Settings has to be a bucket we can account for.
 *
 * Keys: the media id out of the URL (`/m/<id>`), which is content-addressed on the server, so the same
 * key always means the same bytes. Anything that is not a `/m/` URL is not cached here at all.
 */
internal object MediaCache {
    /** 256 MB, the number Settings advertises. */
    const val MAX_BYTES = 256L * 1024 * 1024

    private val locks = ConcurrentHashMap<String, kotlinx.coroutines.sync.Mutex>()

    internal fun key(url: String): String? {
        val id = url.substringAfterLast("/m/", "").substringBefore('?').trim()
        return id.takeIf { it.isNotEmpty() && it.all { c -> c.isLetterOrDigit() || c == '-' || c == '_' } }
    }

    internal fun file(ctx: Context, url: String): File? =
        key(url)?.let { imageCacheDir(ctx).resolve("$it.img") }

    /** A cached copy, if one exists. Touches the file so the LRU sees it as recently used. */
    fun lookup(ctx: Context, url: String): File? =
        file(ctx, url)?.takeIf { it.isFile && it.length() > 0 }?.also { it.setLastModified(System.currentTimeMillis()) }

    /**
     * The bytes for [url], from disk or from the network. Null when the fetch failed — the caller draws
     * its empty state; a zero-byte file is never written, so a failure can never look like a hit.
     */
    suspend fun ensure(ctx: Context, url: String): File? {
        HlLog.d("media", "ensure enter url=${url.take(60)}")
        lookup(ctx, url)?.let { return it.also { f -> HlLog.d("media", "ensure hit ${f.name}") } }
        val target = file(ctx, url) ?: return null.also {
            HlLog.w("media", "ensure no target for ${url.take(60)}")
        }
        // One fetch per URL at a time: the request is a suspension point, so a monitor would either not
        // compile or block every other picture behind it.
        HlLog.d("media", "ensure target=${target.name} ${target.absolutePath}")
        val mutex = locks.getOrPut(url) { Mutex() }
        return mutex.withLock {
            lookup(ctx, url) ?: run {
                val bytes = runCatching { Link.fetchMedia(url) }.getOrNull()
                if (bytes == null || bytes.isEmpty()) {
                    HlLog.w("media", "fetch failed url=${url.take(60)} bytes=${bytes?.size ?: -1}")
                    null
                } else {
                    runCatching {
                        val tmp = File(target.parentFile, "${target.name}.part")
                        tmp.writeBytes(bytes)
                        if (!tmp.renameTo(target)) {
                            tmp.copyTo(target, overwrite = true)
                            tmp.delete()
                        }
                        trim(ctx)
                        target
                    }.getOrNull()
                }
            }
        }
    }

    /**
     * Drop least-recently-used files until the directory is under [MAX_BYTES].
     *
     * Called after every write: a cap that is only checked when Settings is opened is not a cap.
     */
    internal fun trim(ctx: Context, maxBytes: Long = MAX_BYTES): Long {
        val files = imageCacheDir(ctx).listFiles()?.filter { it.isFile } ?: return 0
        var total = files.sumOf { it.length() }
        if (total <= maxBytes) return 0
        var freed = 0L
        files.sortedBy { it.lastModified() }.forEach { f ->
            if (total <= maxBytes) return@forEach
            val len = f.length()
            if (f.delete()) {
                total -= len
                freed += len
            }
        }
        return freed
    }

    /** Bytes on disk, for the Settings row and the diagnostics snapshot. */
    internal fun size(ctx: Context): Long =
        imageCacheDir(ctx).listFiles()?.filter { it.isFile }?.sumOf { it.length() } ?: 0

    /** Remove everything; the next view re-fetches. */
    internal fun clear(ctx: Context): Long {
        val before = size(ctx)
        imageCacheDir(ctx).listFiles()?.forEach { runCatching { it.delete() } }
        return before - size(ctx)
    }
}
