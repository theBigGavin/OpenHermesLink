package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The panel's one status label. Four states, pinned here instead of eyeballed on a device;
 * an unknown token is returned verbatim so a server-side addition never renders an empty row.
 */
class DecisionActionLabelTest {

    @Test
    fun `pending reads as waiting for a decision`() {
        assertEquals("待决策", decisionActionLabel("pending", null))
    }

    @Test
    fun `decided shows the chosen option`() {
        assertEquals("已决策：Ship it", decisionActionLabel("decided", "Ship it"))
    }

    @Test
    fun `deferred reads as pushed out`() {
        assertEquals("已延期", decisionActionLabel("deferred", null))
    }

    @Test
    fun `an unknown status falls through unchanged`() {
        assertEquals("archived", decisionActionLabel("archived", "anything"))
    }
}
