package cd.hermes.hermeslink

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 跨端 markdown 强一致门禁（M-427）：与 macOS 侧（`macos/Tests/HermesLinkTests/MarkdownTests.swift`
 * 的 `testMarkdownConstructFixture`）和网关分享页渲染器（`tools/markdown_fixtures/parity.py` 喂
 * `gw/hermeslink_gateway/markdown.py`）共用同一份构件夹具 [tools/markdown_fixtures/constructs.json]。
 *
 * v1 只断言「构件渲染成立」（缺哪个构件红），够不着「两端解析结果不一致」——M-426 的表格列参差
 * 就是这么漏过的。v2 把夹具升级成**强一致**的单一真源：把 parseMarkdown 结果归一化后与
 * `expect.parse` **逐字段**比对（多块/少块/落成别的块/字段不同/表格列宽逐列不同，都红并点名
 * 首个分歧点）。三端各自等于同一份期望 ⇒ 三端彼此相等。
 *
 * 列宽口径本体是 [MdTableWidth]（渲染与断言共用一份，不另写一把尺子）。
 */
class MarkdownConstructFixtureTest {

    /** 从模块目录往上找仓库根（Gradle 的 user.dir 可能是 `app/app` 或仓库根）。 */
    private val fixture: File = generateSequence(File(System.getProperty("user.dir") ?: ".")) { it.parentFile }
        .map { File(it, "tools/markdown_fixtures/constructs.json") }
        .firstOrNull { it.isFile }
        ?: error("找不到 tools/markdown_fixtures/constructs.json：测试必须在仓库内运行")

    @Test
    fun everyConstructRendersOnAndroid() {
        val root = JSONObject(fixture.readText())
        assertTrue("夹具版本必须是 v2（强一致）", root.getInt("version") >= 2)
        val constructs = root.getJSONArray("constructs")
        assertTrue("构件夹具条数不足：只跑了 ${constructs.length()} 条", constructs.length() >= 10)

        val failures = mutableListOf<String>()
        for (i in 0 until constructs.length()) {
            val c = constructs.getJSONObject(i)
            val id = c.getString("id")
            val kind = c.getString("kind")
            val input = c.getString("input")
            val want = c.getJSONObject("expect").getJSONObject("parse")
            val before = failures.size

            // ① 解析结构逐字段相等。
            val gotBlocks = normalize(parseMarkdown(input))
            firstDivergence(want.getJSONArray("blocks"), gotBlocks, "blocks")?.let { failures += "$id — $it" }
            // ② 行内 run 逐条相等（仅 inline 构件）。
            if (kind == "inline") {
                firstDivergence(want.getJSONArray("spans"), spansJson(parseInline(input)), "spans")
                    ?.let { failures += "$id — $it" }
            }
            println(if (failures.size == before) "构件 $id ✓" else "构件 $id ✗（见失败明细）")
            // 列宽读数（M-427）：把每张表的 units 与 widths 逐列打出来，供三端并排比对。
            for (k in 0 until gotBlocks.length()) {
                val b = gotBlocks.getJSONObject(k)
                if (b.optString("type") == "table") {
                    println("列宽 $id units=${b.getJSONArray("column_units")} widths=${b.getJSONArray("column_widths")}")
                }
            }
        }
        assertTrue("Markdown 构件未强一致：\n" + failures.joinToString("\n"), failures.isEmpty())
    }

    // MARK: - 归一化 / 序列化

    /** 连续同类列表项合并成一个块（Android parseMarkdown 已按此出块，这里对任何输入都归一）。 */
    private fun normalize(blocks: List<MdBlock>): JSONArray {
        val out = JSONArray()
        var i = 0
        while (i < blocks.size) {
            when (val b = blocks[i]) {
                is MdBlock.Bullet -> {
                    val items = mutableListOf<String>()
                    while (i < blocks.size && blocks[i] is MdBlock.Bullet) {
                        items += (blocks[i] as MdBlock.Bullet).items; i++
                    }
                    out.put(JSONObject().put("type", "bullet").put("items", JSONArray(items)))
                }
                is MdBlock.Numbered -> {
                    val items = mutableListOf<String>()
                    while (i < blocks.size && blocks[i] is MdBlock.Numbered) {
                        items += (blocks[i] as MdBlock.Numbered).items; i++
                    }
                    out.put(JSONObject().put("type", "ordered").put("items", JSONArray(items)))
                }
                is MdBlock.Task -> {
                    val items = mutableListOf<JSONObject>()
                    while (i < blocks.size && blocks[i] is MdBlock.Task) {
                        (blocks[i] as MdBlock.Task).items.forEach {
                            items += JSONObject().put("text", it.text).put("done", it.done)
                        }
                        i++
                    }
                    out.put(JSONObject().put("type", "task").put("items", JSONArray(items)))
                }
                else -> { out.put(serialize(b)); i++ }
            }
        }
        return out
    }

    private fun serialize(b: MdBlock): JSONObject = when (b) {
        is MdBlock.Heading -> JSONObject().put("type", "heading").put("level", b.level).put("text", b.text)
        is MdBlock.Paragraph -> JSONObject().put("type", "paragraph").put("text", b.text)
        is MdBlock.Bullet -> JSONObject().put("type", "bullet").put("items", JSONArray(b.items))
        is MdBlock.Numbered -> JSONObject().put("type", "ordered").put("items", JSONArray(b.items))
        is MdBlock.Task -> JSONObject().put(
            "type", "task",
        ).put("items", JSONArray(b.items.map { JSONObject().put("text", it.text).put("done", it.done) }))
        is MdBlock.Quote -> JSONObject().put("type", "quote").put("text", b.text)
        is MdBlock.Code -> JSONObject().put("type", "code").put("lang", b.lang).put("text", b.code)
        is MdBlock.Table -> JSONObject()
            .put("type", "table")
            .put("header", JSONArray(b.header))
            .put("rows", JSONArray(b.rows.map { JSONArray(it) }))
            .put("column_units", JSONArray(MdTableWidth.units(b.header, b.rows)))
            .put("column_widths", JSONArray(MdTableWidth.widthStrings(b.header, b.rows)))
        is MdBlock.Image -> JSONObject().put("type", "image").put("alt", b.alt).put("url", b.url)
        MdBlock.Rule -> JSONObject().put("type", "rule")
    }

    private fun spansJson(spans: List<MdSpan>): JSONArray {
        val out = JSONArray()
        for (s in spans) {
            val styles = mutableListOf<String>()
            if (s.bold) styles += "bold"
            if (s.italic) styles += "italic"
            if (s.code) styles += "code"
            if (s.strike) styles += "strike"
            val o = JSONObject().put("text", s.text).put("styles", JSONArray(styles))
            s.link?.let { o.put("link", it) }
            out.put(o)
        }
        return out
    }

    // MARK: - 逐字段比对（点名首个分歧点，便于红读数定位）

    private fun firstDivergence(want: Any?, got: Any?, path: String): String? = when {
        want is JSONObject && got is JSONObject -> {
            val keys = sortedSetOf<String>()
            keys.addAll(want.keys().asSequence()); keys.addAll(got.keys().asSequence())
            keys.asSequence().mapNotNull { k ->
                if (!want.has(k)) "$path.$k: 期望里没有这一项，实得多出 ${canon(got.get(k))}"
                else if (!got.has(k)) "$path.$k: 期望 ${canon(want.get(k))}，实得缺项"
                else firstDivergence(want.get(k), got.get(k), "$path.$k")
            }.firstOrNull()
        }
        want is JSONArray && got is JSONArray -> {
            if (want.length() != got.length()) {
                "$path.length: 期望 ${want.length()} 项，实得 ${got.length()} 项（顺序/条数不一致）"
            } else {
                (0 until want.length()).asSequence()
                    .mapNotNull { firstDivergence(want.get(it), got.get(it), "$path[$it]") }.firstOrNull()
            }
        }
        canon(want) != canon(got) -> "$path: 期望 ${canon(want)}，实得 ${canon(got)}"
        else -> null
    }

    /** 与键序无关的规范字符串。 */
    private fun canon(v: Any?): String = when (v) {
        is JSONObject -> "{" + v.keys().asSequence().sorted()
            .joinToString(",") { "\"$it\":${canon(v.get(it))}" } + "}"
        is JSONArray -> "[" + (0 until v.length()).joinToString(",") { canon(v.get(it)) } + "]"
        is String -> "\"" + v + "\""
        else -> v.toString()
    }
}
