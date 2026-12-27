package cd.hermes.hermeslink

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * §13-③ 的规则：通知栏按钮必须选**最低权限**的那个选项。
 *
 * 这条逻辑写错的后果不是界面难看，而是「一次误触 = 永久放行」。所以三种情况都要钉住：有「一次」就选一次、
 * 拒绝类永远不选、只剩危险选项时宁可不显示按钮。
 */
class ApprovalChoiceTest {

    private fun meta(vararg actions: Triple<String, String, String>): JSONObject {
        val arr = JSONArray()
        actions.forEach { (label, choice, style) ->
            arr.put(JSONObject().put("label", label).put("choice", choice).put("style", style))
        }
        return JSONObject().put("actions", arr)
    }

    @Test
    fun `once wins over always`() {
        val m = meta(
            Triple("总是允许", "always", "default"),
            Triple("允许一次", "once", "primary"),
        )
        assertEquals("once", Notify.lowestPrivilegeChoice(m)?.first)
    }

    @Test
    fun `english labels are recognised too`() {
        val m = meta(
            Triple("Allow always", "always", ""),
            Triple("Allow once", "allow_once", ""),
        )
        assertEquals("allow_once", Notify.lowestPrivilegeChoice(m)?.first)
    }

    @Test
    fun `a deny option is never chosen`() {
        val m = meta(
            Triple("拒绝", "deny", "danger"),
            Triple("总是允许", "always", "default"),
        )
        assertEquals("always", Notify.lowestPrivilegeChoice(m)?.first)
    }

    @Test
    fun `only dangerous options means no button at all`() {
        val m = meta(Triple("拒绝", "deny", "danger"))
        assertNull(Notify.lowestPrivilegeChoice(m))
    }

    @Test
    fun `a card without actions shows no button`() {
        assertNull(Notify.lowestPrivilegeChoice(JSONObject()))
    }
}
