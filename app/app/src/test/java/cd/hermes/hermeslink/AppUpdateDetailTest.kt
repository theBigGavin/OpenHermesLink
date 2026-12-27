package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * HO-3：更新气泡四态的文案与判据（与 mac 端 `Updater` 的状态机同一口径）。
 *
 * 为什么测这个而不是只测"能不能下载"：两端各自写一套文案时，用户在 mac 上看到
 * "已下载"，在手机上看到"安装"，会以为是两件事。文案只有一处出处，就必须有断言。
 */
class AppUpdateDetailTest {

    private fun st(
        status: AppUpdate.Status,
        progress: Int = 0,
        bytes: Long = 0,
        total: Long = 0,
        source: String? = null,
        attempts: Int = 0,
    ) = AppUpdate.State(
        versionCode = 999, versionName = "0.9.9", status = status,
        progress = progress, bytes = bytes, total = total, source = source, attempts = attempts,
    )

    @Test
    fun `下载中带百分比 字节与来源`() {
        val s = st(AppUpdate.Status.DOWNLOADING, progress = 62,
            bytes = 13_002_752, total = 20_971_520, source = "直连", attempts = 1)
        val d = AppUpdate.detail(s)
        assertTrue(d, d.startsWith("62%"))
        assertTrue(d, d.contains("12.4 MB/20.0 MB"))
        assertTrue(d, d.contains("直连"))
    }

    @Test
    fun `下载中重试要标第几次`() {
        val d = AppUpdate.detail(st(AppUpdate.Status.DOWNLOADING, progress = 5,
            bytes = 1024, total = 2048, source = "隧道", attempts = 3))
        assertTrue(d, d.contains("第3次"))
    }

    @Test
    fun `失败显示重试 n 分之 3`() {
        assertEquals("重试 2/3", AppUpdate.detail(st(AppUpdate.Status.FAILED, attempts = 2)))
        assertEquals("重试 1/3", AppUpdate.detail(st(AppUpdate.Status.FAILED, attempts = 0)))
    }

    @Test
    fun `已下载显示字节数`() {
        val d = AppUpdate.detail(st(AppUpdate.Status.READY, bytes = 20_971_520, total = 20_971_520))
        assertTrue(d, d.startsWith("已下载"))
        assertTrue(d, d.contains("20.0 MB"))
    }

    @Test
    fun `字节格式化 KB 与 B 两档`() {
        assertTrue(AppUpdate.detail(st(AppUpdate.Status.DOWNLOADING, progress = 1,
            bytes = 2048, total = 4096, source = "直连")).contains("2 KB/4 KB"))
        assertTrue(AppUpdate.detail(st(AppUpdate.Status.DOWNLOADING, progress = 1,
            bytes = 512, total = 1024, source = "直连")).contains("512 B/1 KB"))
    }

    @Test
    fun `最多重试三次`() {
        assertEquals(3, AppUpdate.maxAttempts)
    }
}
