package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/** `/model` 命令必须带 provider（同名模型会落到错误 provider）。 */
class ModelSwitchCommandTest {

    @Test
    fun providerIsAppendedAfterModel() {
        assertEquals(
            "/model deepseek-flash --provider q_lqai_cn",
            modelSwitchCommand("deepseek-flash", "q_lqai_cn"),
        )
    }

    @Test
    fun blankProviderFallsBackToModelOnly() {
        assertEquals("/model deepseek-flash", modelSwitchCommand("deepseek-flash", ""))
    }

    @Test
    fun whitespaceProviderIsBlankToo() {
        assertEquals("/model deepseek-flash", modelSwitchCommand("deepseek-flash", "   "))
    }
}
