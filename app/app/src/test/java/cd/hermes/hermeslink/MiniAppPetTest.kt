package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 浮窗小球扇形布点的几何：这部分是纯函数，钉住了相机式改 UI 时最容易歪的两件事 ——
 * 子球数量变了要对齐（等分）、球贴右边时扇必须朝屏幕里开（否则子球被裁到屏幕外）。
 */
class MiniAppPetTest {

    @Test
    fun `single session sits on the inward axis`() {
        assertEquals(listOf(180f), fanAngles(1, 180f, 96f))
        assertEquals(listOf(0f), fanAngles(1, 0f, 96f))
    }

    @Test
    fun `odd count is symmetric around the inward axis`() {
        assertEquals(listOf(132f, 180f, 228f), fanAngles(3, 180f, 96f))
    }

    @Test
    fun `even count straddles the axis without a centre slot`() {
        assertEquals(listOf(132f, 228f), fanAngles(2, 180f, 96f))
        // 4 个：等分 96° → 步长 32°
        assertEquals(listOf(132f, 164f, 196f, 228f), fanAngles(4, 180f, 96f))
    }

    @Test
    fun `no sessions means no slots`() {
        assertTrue(fanAngles(0, 180f, 96f).isEmpty())
    }

    @Test
    fun `offsets point the way the angle says`() {
        val right = fanOffset(0f, 100f)
        assertEquals(100f, right.x, 0.01f)
        assertEquals(0f, right.y, 0.01f)

        val down = fanOffset(90f, 100f)
        assertEquals(0f, down.x, 0.01f)
        assertEquals(100f, down.y, 0.01f)

        // 贴右边的小球：扇朝左开（x 为负）
        val inward = fanOffset(180f, 100f)
        assertEquals(-100f, inward.x, 0.01f)
        assertEquals(0f, inward.y, 0.01f)
    }

    @Test
    fun `every slot keeps the same radius`() {
        fanAngles(4, 180f, 96f).forEach { a ->
            val o = fanOffset(a, 120f)
            assertEquals(120f, kotlin.math.hypot(o.x, o.y), 0.01f)
        }
    }
}
