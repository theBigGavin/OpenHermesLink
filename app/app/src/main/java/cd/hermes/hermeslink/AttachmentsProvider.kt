package cd.hermes.hermeslink

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.DocumentsContract.Root
import android.provider.DocumentsProvider
import java.io.File
import java.io.FileNotFoundException

/**
 * 把 App 的附件缓存挂成一个 SAF 存储位置，系统「文件」和任何支持 SAF 的文件管理器侧栏里都能看到。
 *
 * 为什么要有它：附件下载后落在 `cacheDir/attachments`，那是应用私有目录 —— 未 root 的手机在
 * 文件管理器里根本进不去。以前只有图片能靠 MediaStore 进相册，其余附件（zip/apk/pdf…）只能
 * "打开"，拿不出来。有了这个 provider，"另存为"是单次拷贝，"随时能翻到"是它的活。
 *
 * 只读、只暴露一个专用目录。不做任意路径映射：这个 provider 一旦接受外部 URI，能被别的 App
 * （在你授权之后）读取，路径穿模就是把私有数据整片交出去。`<provider>` 上的
 * `MANAGE_DOCUMENTS` 权限保证只有系统/SAF 选择器能直接查询它，普通 App 只能拿到你亲手授予的
 * 单条 URI。
 *
 * 目录选 cacheDir 而不是 filesDir：这里的东西本来就是"可以再下载一次"的副本，系统在存储紧张时
 * 清掉它也不会丢用户数据；真需要长期保留的，用户会另存到自己选的位置。
 */
class AttachmentsProvider : DocumentsProvider() {

    companion object {
        /** 必须与 AndroidManifest 里的 authorities 一致。 */
        const val AUTHORITY = "cd.hermes.hermeslink.documents"

        /** 根的 document id，也是本 provider 唯一的目录。 */
        const val ROOT_ID = "attachments"

        private const val MIME_DIR = Document.MIME_TYPE_DIR
        private val DEFAULT_ROOT_PROJECTION = arrayOf(
            Root.COLUMN_ROOT_ID, Root.COLUMN_DOCUMENT_ID, Root.COLUMN_TITLE,
            Root.COLUMN_FLAGS, Root.COLUMN_ICON, Root.COLUMN_AVAILABLE_BYTES,
        )
        private val DEFAULT_DOC_PROJECTION = arrayOf(
            Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE,
            Document.COLUMN_SIZE, Document.COLUMN_LAST_MODIFIED, Document.COLUMN_FLAGS,
        )
    }

    private lateinit var rootDir: File

    override fun onCreate(): Boolean {
        val ctx = context ?: return false
        rootDir = File(ctx.cacheDir, "attachments").apply { mkdirs() }
        return true
    }

    override fun queryRoots(projection: Array<out String>?): Cursor {
        val cols = projection ?: DEFAULT_ROOT_PROJECTION
        val cursor = MatrixCursor(cols)
        val row = cursor.newRow()
        for (col in cols) {
            when (col) {
                Root.COLUMN_ROOT_ID -> row.add(ROOT_ID)
                // 文档树（文件管理器左侧"存储位置"要的就是这个 id），不是单条文件。
                Root.COLUMN_DOCUMENT_ID -> row.add(ROOT_ID)
                Root.COLUMN_TITLE -> row.add(context?.getString(R.string.provider_title) ?: "HermesLink")
                Root.COLUMN_FLAGS -> row.add(Root.FLAG_LOCAL_ONLY)
                Root.COLUMN_ICON -> row.add(R.drawable.ic_launcher_foreground)
                Root.COLUMN_AVAILABLE_BYTES -> row.add(freeBytes())
                else -> row.add(null)
            }
        }
        return cursor
    }

    override fun queryDocument(documentId: String, projection: Array<out String>?): Cursor {
        val cols = projection ?: DEFAULT_DOC_PROJECTION
        val cursor = MatrixCursor(cols)
        addRow(cursor, cols, fileFor(documentId))
        return cursor
    }

    override fun queryChildDocuments(
        parentDocumentId: String,
        projection: Array<out String>?,
        sortOrder: String?,
    ): Cursor {
        val cols = projection ?: DEFAULT_DOC_PROJECTION
        val cursor = MatrixCursor(cols)
        val parent = fileFor(parentDocumentId)
        // 只列一层：附件缓存是平的，不做递归 —— 递归会把 `.part` 这类中间文件也带进去。
        parent.listFiles()?.sortedByDescending { it.lastModified() }?.forEach { f ->
            if (f.isFile && !f.name.endsWith(".part")) addRow(cursor, cols, f)
        }
        return cursor
    }

    override fun openDocument(
        documentId: String,
        mode: String,
        signal: CancellationSignal?,
    ): ParcelFileDescriptor {
        // 只读：附件是网关上的副本，改这里不会改回服务端，给写权限只会制造"改了但没生效"的错觉。
        if (mode != "r") throw FileNotFoundException("read-only provider")
        val f = fileFor(documentId)
        if (!f.isFile) throw FileNotFoundException(documentId)
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun getDocumentType(documentId: String): String {
        val f = fileFor(documentId)
        return if (f.isDirectory) MIME_DIR else guessMime(f.name)
    }

    override fun isChildDocument(parentDocumentId: String, documentId: String): Boolean =
        documentId.startsWith("$ROOT_ID/")

    // ---------------------------------------------------------------- helpers

    /** 文档 id 就是 `attachments/<文件名>`；任何越界路径直接拒绝，不做规范化补救。 */
    private fun fileFor(documentId: String): File {
        if (documentId == ROOT_ID) return rootDir
        if (!documentId.startsWith("$ROOT_ID/")) throw FileNotFoundException(documentId)
        val name = documentId.removePrefix("$ROOT_ID/")
        if (name.isEmpty() || name.contains('/') || name == "." || name == "..") {
            throw FileNotFoundException(documentId)
        }
        val f = File(rootDir, name)
        // 双保险：符号链接指到根外也拒（缓存目录里不该有链接，但不赌）。
        if (f.canonicalFile.parentFile != rootDir.canonicalFile && f.canonicalFile != rootDir.canonicalFile) {
            throw FileNotFoundException(documentId)
        }
        return f
    }

    private fun addRow(cursor: MatrixCursor, cols: Array<out String>, f: File) {
        val id = if (f == rootDir) ROOT_ID else "$ROOT_ID/${f.name}"
        val isDir = f.isDirectory
        val row = cursor.newRow()
        for (col in cols) {
            when (col) {
                Document.COLUMN_DOCUMENT_ID -> row.add(id)
                Document.COLUMN_DISPLAY_NAME -> row.add(if (isDir) title() else f.name)
                Document.COLUMN_MIME_TYPE -> row.add(if (isDir) MIME_DIR else guessMime(f.name))
                Document.COLUMN_SIZE -> row.add(if (isDir) null else f.length())
                Document.COLUMN_LAST_MODIFIED -> row.add(if (isDir) null else f.lastModified())
                Document.COLUMN_FLAGS -> row.add(0)
                else -> row.add(null)
            }
        }
    }

    private fun title(): String = context?.getString(R.string.provider_title) ?: "HermesLink"

    private fun freeBytes(): Long = runCatching { rootDir.usableSpace }.getOrDefault(0L)

    /** 缓存目录里的文件名带原来的扩展名（Link.openAttachment 保留），按扩展名给 mime 即可。 */
    private fun guessMime(name: String): String =
        android.webkit.MimeTypeMap.getSingleton()
            .getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase())
            ?: "application/octet-stream"
}

/** 供 UI 直接构造本 provider 的根 URI（分享/打开用）。 */
fun attachmentsRootUri(): Uri =
    DocumentsContract.buildRootUri(AttachmentsProvider.AUTHORITY, AttachmentsProvider.ROOT_ID)
