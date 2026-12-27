package cd.hermes.hermeslink

import org.apache.commons.compress.compressors.bzip2.BZip2CompressorInputStream
import java.io.BufferedOutputStream
import java.io.ByteArrayInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile

/**
 * bsdiff 补丁的应用端（bspatch）。
 *
 * 为什么自己写：22.5MB 的安装包在只有 50–85 KB/s 的链路上要 5–8 分钟；相邻两版实测
 * 2.2MB 补丁（9.6×），下载时间从分钟级降到十几秒。系统没有 bspatch API，Android 也没有
 * bzip2 解码器（补丁的三段都是 bzip2），所以这里按 bsdiff 的文件格式直接实现。
 *
 * 格式（BSDIFF40 / BSDIFF41），全部大端、偏移量为「符号-幅值」编码：
 *   magic(8) | ctrlLen(8) | diffLen(8) | newSize(8) | bzip2(ctrl) | bzip2(diff) | bzip2(extra)
 *   ctrl 段每 24 字节一组 (x, y, z)：
 *     - 从旧文件拷 x 字节，逐字节加上 diff 流里的修正值；
 *     - 从 extra 流取 y 字节（旧文件里没有的新内容）；
 *     - 旧文件读指针再前进 z（可为负）。
 *
 * 内存策略：补丁整读（2MB 量级，上限 64MB 拒收）；旧包用 RandomAccessFile 分块读；
 * 新包顺序写。坏补丁宁可抛异常让调用方重下整包，也不留下半截 APK。
 */
object BsPatch {

    private const val MAGIC40 = "BSDIFF40"
    private const val MAGIC41 = "BSDIFF41"
    private const val MAX_PATCH = 64L * 1024 * 1024

    fun looksLikePatch(file: File): Boolean = runCatching {
        if (!file.isFile || file.length() < 32) return false
        RandomAccessFile(file, "r").use { raf ->
            val buf = ByteArray(8)
            raf.readFully(buf)
            val m = String(buf, Charsets.US_ASCII)
            m == MAGIC40 || m == MAGIC41
        }
    }.getOrDefault(false)

    /** 补丁头里声明的新文件大小。 */
    fun expectedSize(patch: File): Long {
        val head = patch.readBytes()
        require(head.size >= 32) { "补丁太短" }
        return decodeOffset(head, 24)
    }

    fun apply(oldFile: File, patchFile: File, out: File): File {
        require(oldFile.isFile) { "旧包不存在：${oldFile.name}" }
        require(patchFile.isFile) { "补丁不存在：${patchFile.name}" }
        require(patchFile.length() in 32..MAX_PATCH) { "补丁大小不合理：${patchFile.length()} B" }
        out.delete()

        val patch = patchFile.readBytes()
        val magic = String(patch, 0, 8, Charsets.US_ASCII)
        require(magic == MAGIC40 || magic == MAGIC41) { "不是 bsdiff 补丁（$magic）" }

        // 补丁整读进内存，所以这两段长度可以安全地截成 Int（上限由 MAX_PATCH 兜住）。
        val ctrlLen = decodeOffset(patch, 8).toInt()
        val diffLen = decodeOffset(patch, 16).toInt()
        val newSize = decodeOffset(patch, 24)
        require(ctrlLen >= 0 && diffLen >= 0) { "补丁头长度非法" }
        require(newSize in 1..(1024L * 1024 * 1024)) { "补丁声明的新文件大小不合理：$newSize" }

        val ctrlStart = 32
        val diffStart = ctrlStart + ctrlLen
        val extraStart = diffStart + diffLen
        require(extraStart.toLong() <= patch.size) { "补丁头长度越界" }

        val ctrl = BZip2CompressorInputStream(ByteArrayInputStream(patch, ctrlStart, ctrlLen))
        val diff = BZip2CompressorInputStream(ByteArrayInputStream(patch, diffStart, diffLen))
        val extra = BZip2CompressorInputStream(
            ByteArrayInputStream(patch, extraStart, patch.size - extraStart)
        )

        RandomAccessFile(oldFile, "r").use { old ->
            BufferedOutputStream(FileOutputStream(out), 1 shl 16).use { dst ->
                val ctrlBuf = ByteArray(24)
                var oldPos = 0L
                var written = 0L
                var oldBuf = ByteArray(0)

                while (written < newSize) {
                    if (!readFully(ctrl, ctrlBuf, 24)) break
                    val x = decodeOffset(ctrlBuf, 0)
                    val y = decodeOffset(ctrlBuf, 8)
                    val z = decodeOffset(ctrlBuf, 16)

                    if (x > 0) {
                        if (oldBuf.size < x) oldBuf = ByteArray(x.toInt())
                        val n = x.toInt()
                        // 旧包越界的部分按 0 处理（bsdiff 允许旧文件比读指针短）
                        var got = 0
                        if (oldPos < old.length()) {
                            old.seek(oldPos)
                            got = old.read(oldBuf, 0, n)
                            if (got < 0) got = 0
                        }
                        java.util.Arrays.fill(oldBuf, got, n, 0)
                        val d = ByteArray(n)
                        if (!readFully(diff, d, n)) throw IllegalStateException("diff 段提前结束")
                        for (i in 0 until n) {
                            val v = (oldBuf[i].toInt() and 0xFF) + (d[i].toInt() and 0xFF)
                            dst.write(v and 0xFF)
                        }
                        oldPos += n
                        written += n
                    }

                    if (y > 0) {
                        val n = y.toInt()
                        val e = ByteArray(n)
                        if (!readFully(extra, e, n)) throw IllegalStateException("extra 段提前结束")
                        dst.write(e)
                        written += n
                    }

                    oldPos += z
                    if (x == 0L && y == 0L && z == 0L) break
                }
            }
        }

        if (out.length() != newSize) {
            val got = out.length()
            out.delete()
            throw IllegalStateException("补丁应用后大小不符（期望 $newSize，实际 $got）")
        }
        return out
    }

    private fun readFully(stream: java.io.InputStream, buf: ByteArray, len: Int): Boolean {
        var read = 0
        while (read < len) {
            val r = stream.read(buf, read, len - read)
            if (r < 0) return false
            read += r
        }
        return true
    }

    /**
     * bsdiff 的 8 字节偏移：**小端幅值 + 最高位在第 7 字节做符号位**（bsdiff.c 的 offtout）。
     *
     * 第一版我按"大端 + 首字节符号位"解，结果 newSize 解出 -1495195076287004672 这种值，
     * 夹具里三个用例全挂 —— 格式细节只能照实现读，不能凭印象。
     */
    internal fun decodeOffset(b: ByteArray, at: Int): Long {
        var v = 0L
        for (i in 0 until 8) v = v or ((b[at + i].toLong() and 0xFF) shl (8 * i))
        val negative = (v and Long.MIN_VALUE) != 0L
        v = v and Long.MAX_VALUE
        return if (negative) -v else v
    }
}
