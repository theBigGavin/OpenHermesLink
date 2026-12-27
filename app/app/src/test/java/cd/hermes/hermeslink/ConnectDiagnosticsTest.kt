package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** #171：断线时设备名 / 当前路径 / 最后一次失败三行都必须非空 —— 空白正是这条缺陷本身。 */
class ConnectDiagnosticsTest {

    private val unknown = "未知设备"
    private val none = "没有失败记录"

    private fun diag(
        device: String? = "Pixel 7",
        endpoint: String? = "",
        direct: Boolean = false,
        reason: String? = null,
    ) = connectDiagnostics(device, endpoint, direct, reason, unknown, none)

    @Test
    fun `disconnected link still names the device, the path and the last failure`() {
        val d = diag()
        assertTrue("device: '${d.device}'", d.device.isNotBlank())
        assertEquals("Pixel 7", d.device)
        assertTrue("path: '${d.path.key}'", d.path.key.isNotBlank())
        assertTrue("failure: '${d.failure}'", d.failure.isNotBlank())
        assertEquals(none, d.failure)
    }

    @Test
    fun `unknown device and missing failure fall back to readable placeholders`() {
        val d = diag(device = null, reason = "  ")
        assertEquals(unknown, d.device)
        assertEquals(none, d.failure)
    }

    @Test
    fun `the last failure is carried verbatim once one exists`() {
        assertEquals("Connect timed out", diag(reason = "Connect timed out").failure)
    }

    @Test
    fun `the path is one of the three the story names`() {
        assertEquals(ConnectPath.DIRECT, diag(endpoint = "https://gateway.example.com", direct = true).path)
        assertEquals(ConnectPath.GATEWAY, diag(endpoint = "https://gateway.example.com").path)
        assertEquals(ConnectPath.TCP, diag(endpoint = "127.0.0.1:50191").path)
        assertEquals(ConnectPath.GATEWAY, diag(endpoint = "").path)
    }
}
