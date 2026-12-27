package cd.hermes.hermeslink

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * bspatch 的回归测试。
 *
 * 夹具是**真的 bsdiff** 生成的（`app/src/test/resources/bspatch/`）：old.bin + patch.bin → new.bin，
 * 覆盖插入、删除、改写三种 ctrl 组合；big_* 那一组把长度推到 400KB，确保分块读写
 * （循环里按 8KB/整段交替）不会被边界切坏。
 *
 * 为什么值得单独测：补丁应用错一个字节，装出来的就是一个签名/integrity 都过不了、却已经
 * 覆盖了旧包的 APK —— 这种错误在设备上表现为"装完打不开"，很难回查。
 */
class BsPatchTest {

    private fun fixture(name: String): File =
        File(javaClass.classLoader!!.getResource("bspatch/$name")!!.toURI())

    private fun tmp(name: String): File = File.createTempFile(name, ".bin").also { it.deleteOnExit() }

    @Test
    fun `applies a real bsdiff patch byte for byte`() {
        val out = tmp("small")
        BsPatch.apply(fixture("old.bin"), fixture("patch.bin"), out)
        assertArrayEquals(fixture("new.bin").readBytes(), out.readBytes())
    }

    @Test
    fun `applies a 400KB patch across chunk boundaries`() {
        val out = tmp("big")
        BsPatch.apply(fixture("big_old.bin"), fixture("big_patch.bin"), out)
        assertArrayEquals(fixture("big_new.bin").readBytes(), out.readBytes())
    }

    @Test
    fun `declared size matches the applied result`() {
        val out = tmp("size")
        BsPatch.apply(fixture("old.bin"), fixture("patch.bin"), out)
        assertTrue(out.length() == BsPatch.expectedSize(fixture("patch.bin")))
    }

    @Test
    fun `rejects a file that is not a patch`() {
        assertFalse(BsPatch.looksLikePatch(fixture("old.bin")))
        var threw = false
        try {
            BsPatch.apply(fixture("old.bin"), fixture("old.bin"), tmp("bad"))
        } catch (e: IllegalArgumentException) {
            threw = true
        }
        assertTrue("非补丁文件必须被拒绝", threw)
    }

    /**
     * 真实世界的验证：用发布流程生成的补丁把上一版 APK 还原成新版。
     *
     * 只在设置了 HL_DELTA_DIR 时跑（该目录里放 old.apk / new.apk / patch.bin），
     * 因为 22.5MB 的夹具不该进仓库；但发版前必须跑一次，它证明的是"补丁能还原出**同一份**
     * 安装包"，而夹具只能证明算法在一小段数据上对。
     */
    @Test
    fun `rebuilds a real published APK from its delta`() {
        val dir = System.getenv("HL_DELTA_DIR") ?: return
        val base = File(dir)
        val out = tmp("real")
        BsPatch.apply(File(base, "old.apk"), File(base, "patch.bin"), out)
        val expected = File(base, "new.apk").readBytes()
        assertArrayEquals(expected, out.readBytes())
    }

    @Test
    fun `deletes the output when the result is the wrong size`() {
        // 用一个被截断的补丁：头声明的大小仍然有效，但数据不够 → 必须抛错且不留半截文件。
        val truncated = tmp("trunc")
        val bytes = fixture("patch.bin").readBytes()
        truncated.writeBytes(bytes.copyOf(bytes.size - 40))
        val out = tmp("out")
        var threw = false
        try {
            BsPatch.apply(fixture("old.bin"), truncated, out)
        } catch (e: Exception) {
            threw = true
        }
        assertTrue("截断的补丁必须失败", threw)
        assertFalse("失败后不能留下可安装的文件", out.exists())
    }
}
