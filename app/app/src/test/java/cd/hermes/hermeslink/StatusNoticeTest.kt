package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Runtime notices are not answers. They arrive inside a turn and therefore carry a `reply_to`, and
 * rendering that anchor put a quote header (usually 「原文未加载」) on system messages.
 */
class StatusNoticeTest {

    @Test
    fun theRuntimeNoticesAreRecognised() {
        assertTrue(isStatusNotice("↪ Redirected current run (iteration 12)"))
        assertTrue(isStatusNotice("💾 Self-improvement review: Skill updated"))
        assertTrue(isStatusNotice("⏳ Working — 3 min — iteration 21/150"))
        assertTrue(isStatusNotice("⚠ Context is over the compression threshold …"))
        assertTrue(isStatusNotice("  📦 Preflight compression: ~900,000 tokens"))
    }

    @Test
    fun aRealAnswerIsNotANotice() {
        assertFalse(isStatusNotice("测试引用改好了没，这是回答"))
        assertFalse(isStatusNotice("The build failed: ↪ check line 12"))
        assertFalse(isStatusNotice(null))
        assertFalse(isStatusNotice(""))
    }
}
