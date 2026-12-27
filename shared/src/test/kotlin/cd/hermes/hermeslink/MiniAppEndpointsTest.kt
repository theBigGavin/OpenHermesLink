package cd.hermes.hermeslink

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * M-428 的跨端口径单测：直连腿判定 + 声明校验 + **隧道→直连** 的可操作改写。
 * 修前 `nodestatus`/`stockscan` 的声明落在隧道域名上，这里把该形状钉死。
 */
class MiniAppEndpointsTest {

    @Test
    fun directLegIsThePinnedDomainSpace() {
        assertTrue(MiniAppEndpoints.isDirectLeg("https://ss.d.example.com:50191/"))
        assertTrue(MiniAppEndpoints.isDirectLeg("https://gw.d.example.com:50191/miniapp/nodestatus/"))
        assertFalse(MiniAppEndpoints.isDirectLeg("https://ss.example.com"))
        assertFalse(MiniAppEndpoints.isDirectLeg("https://gateway.example.com/miniapp/nodestatus/"))
        assertFalse(MiniAppEndpoints.isDirectLeg("https://example.com"))
        assertFalse(MiniAppEndpoints.isDirectLeg("not a url"))
    }

    @Test
    fun declarationProblemIsNullOnDirectLeg() {
        assertNull(MiniAppEndpoints.declarationProblem("https://ss.d.example.com:50191/"))
    }

    /** 隧道域名声明必须被拒，且给出的改写要真的落在直连腿上。 */
    @Test
    fun tunnelDeclarationIsRejectedWithActionableFix() {
        val problem = MiniAppEndpoints.declarationProblem("https://ss.example.com")
        assertNotNull(problem)
        assertTrue(problem.contains("ss.example.com"), "问题文案要带上违规主机：$problem")
        assertTrue(problem.contains("ss.d.example.com"), "要给出可操作改写：$problem")

        assertNotNull(MiniAppEndpoints.declarationProblem("https://gateway.example.com/miniapp/nodestatus/"))
        assertNotNull(MiniAppEndpoints.declarationProblem("https://example.com"))
    }

    @Test
    fun suffixConstantsAreTheCrossEndContract() {
        assertEquals(".d.example.com", MiniAppEndpoints.DIRECT_SUFFIX)
        assertEquals(".example.com", MiniAppEndpoints.TUNNEL_SUFFIX)
    }
}
