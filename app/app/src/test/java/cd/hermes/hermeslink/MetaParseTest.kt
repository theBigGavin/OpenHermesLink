package cd.hermes.hermeslink

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class MetaParseTest {
    private val restMeta = """{"actions": [{"label": "允许一次", "style": "primary", "choice": "once"}], "command": "ls", "session_key": "sk", "resolved_choice": "once"}"""

    @Test
    fun restMetaStringParses() {
        // exactly the REST path's when-branch
        val o = JSONObject("""{"seq": 805, "kind": "approval", "meta": ${JSONObject.quote(restMeta)}}""")
        val meta = when (val m = o.opt("meta")) {
            is JSONObject -> m
            is String -> runCatching { JSONObject(m) }.getOrNull()
            else -> null
        }
        assertNotNull(meta)
        assertEquals("once", meta!!.optString("resolved_choice"))
        assertEquals(1, meta.optJSONArray("actions")!!.length())
    }
}
