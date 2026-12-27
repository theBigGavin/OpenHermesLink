package cd.hermes.hermeslink

import androidx.annotation.StringRes

import android.content.Context
import java.io.File

/**
 * Storage the app can reclaim without losing anything the user cares about.
 *
 * Owner: "缓存都有2个G了？该加个清理功能了". Two gigabytes is not one thing — downloaded attachments, staged
 * files waiting to be sent, APKs from the update channel, and the diagnostics dumps all live in
 * different directories, and only the first three are safe to delete blind. So the buckets are named
 * explicitly and the chat database is deliberately NOT one of them: a cache sweep must never look like
 * it might eat the conversation.
 */
enum class CleanBucket(val id: String, @param:StringRes val labelRes: Int, val subdir: String) {
    ATTACHMENTS("attachments", R.string.storage_bucket_attachments, "attachments"),
    STAGED("staged", R.string.storage_bucket_staged, "staged"),
    UPDATES("updates", R.string.storage_bucket_updates, "updates"),
    IMAGE_CACHE("image_cache", R.string.storage_bucket_images, "image_cache"),
    /** 小程序图标缓存（filesDir/miniapp-icons）：可重下，属于缓存。 */
    MINIAPP_ICONS("miniapp_icons", R.string.storage_bucket_miniapp_icons, "miniapp-icons"),
    /** 性能测试输出（filesDir/perf）：一次性读数，留着只会占地方。 */
    PERF("perf", R.string.storage_bucket_perf, "perf"),
    ;

    // 更新包不在 cache 下：AppUpdate 把它下载到 filesDir/updates（cache 会被系统随时清掉，
    // 而"点了安装才发现包没了"是更糟的体验）。这里必须指同一个目录，否则存储页显示 0 B
    // 而真实占用是 256 MB（2026-10-31 实测）。
    fun dir(ctx: Context): File = when (this) {
        UPDATES, MINIAPP_ICONS, PERF -> File(ctx.filesDir, subdir)
        else -> File(ctx.cacheDir, subdir)
    }
}

/** The diagnostics dumps live in files/, not cache/ — they are small but they are also pure noise. */
internal fun diagDir(ctx: Context): File = File(ctx.filesDir, "diag")

/** One line of the storage table: what it is, how big, and whether the app may delete it. */
data class StorageRow(val label: String, val path: String, val bytes: Long, val files: Int, val bucket: CleanBucket? = null)

internal fun storageRows(ctx: Context): List<StorageRow> {
    val rows = mutableListOf<StorageRow>()
    CleanBucket.entries.forEach { bucket ->
        val dir = bucket.dir(ctx)
        rows += StorageRow(
            label = ctx.getString(bucket.labelRes),
            path = dir.absolutePath,
            bytes = dirBytes(dir),
            files = dir.listFiles()?.size ?: 0,
            bucket = bucket,
        )
    }
    val diag = diagDir(ctx)
    rows += StorageRow(ctx.getString(R.string.storage_row_diagnostics), diag.absolutePath, dirBytes(diag), diag.listFiles()?.size ?: 0)
    // `files/` 以前**完全不枚举**：一个 277 MB 的目录在存储页上等于不存在（owner 的机器实测
    // 277.2 MB / 6 项，而页面上只有 11 MB 的可清缓存，两边对不上，排障无从下手）。
    // 规则：目录一律列出；单个文件 ≥1 MB 列出；其余小的聚合成一行，页面才不会被噪声淹掉。
    var smallBytes = 0L
    var smallCount = 0
    // 已经作为桶（updates / miniapp-icons / perf）或独立行（diag）出现过的目录不再重复列：
    // 第一版把 files/updates 列成了"普通行、没有清理按钮"，而"更新包"桶看的是 cache 下的
    // 同名目录（永远 0 B）——同一块 256.9 MB 在两行里各说各的（owner 的截图）。
    val handled = CleanBucket.entries.map { it.subdir }.toSet() + diag.name
    runCatching {
        (ctx.filesDir.listFiles() ?: emptyArray())
            .filter { it.name !in handled }
            .map { it to dirBytes(it) }
            .sortedByDescending { it.second }
            .forEach { (f, bytes) ->
                if (f.isDirectory || bytes >= 1024L * 1024L) {
                    rows += StorageRow(f.name, f.absolutePath, bytes, f.listFiles()?.size ?: 1)
                } else {
                    smallBytes += bytes
                    smallCount++
                }
            }
    }.onFailure { Diagnostics.note("storage.files", it.message ?: "enumeration failed") }
    if (smallCount > 0) {
        rows += StorageRow(ctx.getString(R.string.storage_row_other_files), ctx.filesDir.absolutePath, smallBytes, smallCount)
    }
    val db = runCatching { ctx.getDatabasePath("hermeslink.db") }.getOrNull()
    if (db != null) {
        rows += StorageRow(ctx.getString(R.string.storage_row_db), db.absolutePath, if (db.exists()) db.length() else 0, 1)
    }
    return rows
}

/**
 * Delete a bucket's contents and report what was freed.
 *
 * Deliberately returns the freed bytes instead of Unit: "清理完成" without a number is how a button that
 * does nothing stays in a product for months.
 */
internal fun clearBucket(dir: File): Long {
    if (!dir.exists()) return 0
    val before = dirBytes(dir)
    dir.listFiles()?.forEach { file ->
        runCatching { if (file.isDirectory) file.deleteRecursively() else file.delete() }
    }
    return before - dirBytes(dir)
}

/** Everything the sweep may touch, in one call. The database is not in this list on purpose. */
internal fun clearAllCaches(ctx: Context): Long =
    CleanBucket.entries.filter { it != CleanBucket.IMAGE_CACHE }.sumOf { clearBucket(it.dir(ctx)) } +
        clearBucket(diagDir(ctx)) +
        clearImageCache(ctx)

/** One bucket's contents, going through the owner of the directory when there is one. */
internal fun clearOne(ctx: Context, bucket: CleanBucket): Long =
    if (bucket == CleanBucket.IMAGE_CACHE) clearImageCache(ctx) else clearBucket(bucket.dir(ctx))
