package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * How many card buttons share a row.
 *
 * Two long labels in one Row collapsed the second into a vertical sliver — the first button took
 * the remaining width and the second was measured against nothing (owner: "B 成了竖线"). Short
 * labels keep the two-column look; anything longer gets its own row.
 */
class CardColumnsTest {

    @Test
    fun `short labels keep two per row`() {
        assertEquals(2, cardColumns(listOf("好", "不用", "再看")))
        assertEquals(2, cardColumns(listOf("Yes", "No")))
    }

    @Test
    fun `one long label is enough to use a full row`() {
        assertEquals(1, cardColumns(listOf("A", "B · 产物管道（§9-3）：node 生成的文件走正路进 App")))
    }

    @Test
    fun `the rule looks at every label, not the first`() {
        assertEquals(1, cardColumns(listOf("好", "这个标签明显很长很长很长")))
        assertEquals(2, cardColumns(listOf("好", "好", "好")))
    }

    @Test
    fun `a single option still renders`() {
        // One option takes the whole row either way; the empty case never reaches the layout
        // (CardButtons returns before it), so it is not a decision the rule has to make.
        assertEquals(2, cardColumns(listOf("继续")))
    }
}
