package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

/**
 * provider 维度一族（#103 #104 #105 #87）。
 *
 * 四处身份键都必须把 provider 带上、交接配置必须按 (node, profile) 存：
 *  * ① 模型选择：`isModelChosen` 只比模型名会让两个 provider 上的同名模型同时选中（#103）。
 *  * ② 交接配置键：裸 node 键让同一 node 的两个 profile 互相覆盖，必须是复合键（#104）。
 *  * ③ 交接配置值：不存 provider 会让重名模型落到错误 provider，必须往返不丢（#104）。
 *  * ④ 交接执行：自己拼 `/model <id>` 会漏 `--provider`，必须与手动换模型共用构造点（#105/#87）。
 *
 * 断言都钉在真实逻辑上：把上面任一处的 provider 去掉，对应的用例就会变红。
 */
class ModelProviderScopeTest {

    /** ① 两个 provider 上有同名模型，选择只认自己那一个 provider。 */
    @Test
    fun modelSelectionIsScopedToItsProvider() {
        val current = "q_lqai_cn" to "deepseek-flash"
        assertEquals(true, isModelChosen(current, "q_lqai_cn", "deepseek-flash"))
        assertEquals(false, isModelChosen(current, "local", "deepseek-flash"))
        // 换个模型名同理，反向也要关死：光比模型名会让第二行也亮。
        assertEquals(false, isModelChosen(current, "q_lqai_cn", "deepseek-pro"))
    }

    /** ② 交接配置键是 (node, profile)：同一 node 的两个 profile 是两把不同的键，互不覆盖。 */
    @Test
    fun handoffConfigKeyIsTheNodeProfilePair() {
        assertEquals("m4/default", handoffConfigKey("m4", "default"))
        assertNotEquals(
            "same node, another profile must not alias the key",
            handoffConfigKey("m4", "default"),
            handoffConfigKey("m4", "work"),
        )
        assertNotEquals(
            "same profile on another node must not alias the key",
            handoffConfigKey("m4", "default"),
            handoffConfigKey("node-1", "default"),
        )
    }

    /** ② 用它当键写两份配置，同一 node 的两个 profile 各自留一份。 */
    @Test
    fun twoProfilesOnOneNodeDoNotOverwriteEachOther() {
        val config = linkedMapOf<String, String>()
        config[handoffConfigKey("m4", "default")] = handoffModelValue("q_lqai_cn", "deepseek-flash")
        config[handoffConfigKey("m4", "work")] = handoffModelValue("local", "deepseek-flash")
        assertEquals(2, config.size)
        assertEquals("q_lqai_cn" to "deepseek-flash", parseHandoffModel(config.getValue("m4/default")))
        assertEquals("local" to "deepseek-flash", parseHandoffModel(config.getValue("m4/work")))
    }

    /** ③ 写进去再读出来，provider 与 model 都要对得上（往返不丢 provider）。 */
    @Test
    fun handoffModelValueRoundTripsProviderAndModel() {
        assertEquals(
            "q_lqai_cn" to "deepseek-flash",
            parseHandoffModel(handoffModelValue("q_lqai_cn", "deepseek-flash")),
        )
        // 没 provider 的老节点：退回只有模型名，读回来 provider 为空。
        assertEquals(
            "" to "deepseek-flash",
            parseHandoffModel(handoffModelValue("", "deepseek-flash")),
        )
        assertEquals("" to "deepseek-flash", parseHandoffModel("deepseek-flash"))
    }

    /** ④ 交接执行与手动换模型同一个构造点：有 provider 必须带 `--provider`。 */
    @Test
    fun handoffSwitchCommandCarriesTheProvider() {
        val stored = handoffModelValue("q_lqai_cn", "deepseek-flash")
        assertEquals("/model deepseek-flash --provider q_lqai_cn", handoffSwitchCommand(stored))
        assertEquals(
            "交接路径必须与手动换模型同一条命令",
            modelSwitchCommand("deepseek-flash", "q_lqai_cn"),
            handoffSwitchCommand(stored),
        )
    }

    /** ④ provider 为空时才退回 `/model <id>`（老节点、老配置）。 */
    @Test
    fun handoffSwitchCommandFallsBackWhenProviderIsBlank() {
        assertEquals("/model deepseek-flash", handoffSwitchCommand("deepseek-flash"))
        assertEquals(
            "/model deepseek-flash",
            handoffSwitchCommand(handoffModelValue("   ", "deepseek-flash")),
        )
    }
}
