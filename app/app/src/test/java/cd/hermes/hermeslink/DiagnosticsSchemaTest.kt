package cd.hermes.hermeslink

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The `diagnostics v1` contract.
 *
 * This object is what a report carries, so its shape is a promise: the layers named here are the ones
 * the assistant reads, and a version bump is only allowed when that promise changes. The test asserts
 * the LAYERS rather than every field, so adding a reading inside a layer stays additive.
 */
class DiagnosticsSchemaTest {

    private fun snapshot() = Diagnostics.snapshot(null)

    @Test
    fun `the snapshot declares its schema version`() {
        assertEquals(1, snapshot().getInt("v"))
        assertEquals(1, Diagnostics.SCHEMA)
    }

    @Test
    fun `every layer a report is read through is present`() {
        val o = snapshot()
        listOf("build", "link", "chat", "rows", "window", "layout", "storage").forEach { layer ->
            assertTrue("missing layer: $layer", o.has(layer))
        }
    }

    @Test
    fun `build and link carry the facts a version report needs`() {
        val o = snapshot()
        val build = o.getJSONObject("build")
        assertTrue(build.getString("name").isNotBlank())
        assertTrue(build.has("code"))
        assertTrue(build.has("uiDebug"))
        assertTrue(o.getJSONObject("link").has("clockOffsetMs"))
    }

    @Test
    fun `the chat layer always has a scroll block, even before a chat is open`() {
        val scroll = snapshot().getJSONObject("chat").getJSONObject("scroll")
        assertTrue(scroll.has("first"))
        assertTrue(scroll.has("followLocked"))
        assertEquals(-1, scroll.getInt("first"))
    }

    @Test
    fun `the rendered block is labelled and parseable`() {
        val text = Diagnostics.render(null)
        assertTrue(text.startsWith("-- snapshot v1 --"))
        val json = text.substringAfter("-- snapshot v1 --").trim()
        assertTrue(JSONObject(json).has("build"))
    }
}

/** The coverage rule: an area with no instrumentation must SAY so, not look complete. */
class DiagnosticsCoverageTest {

    @Test
    fun `instrumented features report their last operation`() {
        Diagnostics.note("probe.op", "ok 12 KB in 0.4s")
        val ops = Diagnostics.opsSnapshot()
        assertEquals("ok 12 KB in 0.4s", ops["probe.op"])
    }

    @Test
    fun `uninstrumented areas are named in the snapshot`() {
        Diagnostics.gap("probe.area")
        val o = Diagnostics.snapshot(null)
        val missing = o.getJSONObject("features").getJSONArray("notInstrumented")
        val names = (0 until missing.length()).map { missing.getString(it) }
        assertTrue("probe.area must be listed: $names", names.contains("probe.area"))
    }

    @Test
    fun `the shipped feature layer exists even before any feature reports`() {
        val features = Diagnostics.snapshot(null).getJSONObject("features")
        assertTrue(features.has("lastOps"))
        assertTrue(features.has("notInstrumented"))
        assertTrue(features.has("miniApps"))
    }
}

/**
 * The render trace: the owner's report was a SEQUENCE ("先显示我最后发的气泡，然后才刷屏加载"), and a
 * point-in-time snapshot cannot show a sequence. These assertions pin the shape that makes it visible.
 */
class RenderTraceTest {

    @Test
    fun `a cold start records the first paint and when the history landed`() {
        Diagnostics.chatEntered("probe")
        // first paint: the local bubble only
        Diagnostics.rendered(rows = 0, outbox = 1, timeline = 1, lastSeq = null)
        assertEquals(1, Diagnostics.coldStartFirstRows)
        // then the page arrives
        Diagnostics.rendered(rows = 200, outbox = 0, timeline = 200, lastSeq = 9514)
        val cold = Diagnostics.coldStart()
        assertEquals(1, cold.getInt("firstRows"))
        assertTrue("the seed must be timed", cold.getLong("seededAtMs") >= 0)
        assertTrue(cold.getInt("entries") >= 3)
    }

    @Test
    fun `the trace is bounded and ordered`() {
        Diagnostics.chatEntered("probe")
        repeat(120) { i -> Diagnostics.rendered(rows = i, outbox = 0, timeline = i, lastSeq = i.toLong()) }
        val lines = Diagnostics.traceLines()
        assertTrue("bounded at 40 entries, got ${lines.size}", lines.size <= 40)
        assertTrue(lines.first().contains("ms "))
        assertTrue("newest entries survive", lines.last().contains("rows=119"))
    }

    @Test
    fun `the snapshot carries the trace and the cold start`() {
        Diagnostics.chatEntered("probe")
        Diagnostics.rendered(rows = 1, outbox = 0, timeline = 1, lastSeq = 1)
        val chat = Diagnostics.snapshot(null).getJSONObject("chat")
        assertTrue(chat.has("coldStart"))
        assertTrue(chat.getJSONArray("trace").length() >= 1)
    }
}
