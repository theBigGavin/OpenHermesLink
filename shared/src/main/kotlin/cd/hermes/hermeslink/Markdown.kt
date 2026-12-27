package cd.hermes.hermeslink

/**
 * A deliberately small Markdown subset, enough for what agents actually send in chat: headings,
 * paragraphs, bullet/numbered lists, quotes, fenced code and pipe tables, plus inline bold /
 * italic / code / strikethrough / links.
 *
 * No third-party renderer: the app already carries a 35 MB APK and the available Compose Markdown
 * libraries are compiled against older Compose/Kotlin than this build uses (Kotlin 2.4.20, Compose
 * BOM 2026.09). Parsing is split from rendering so it can be unit-tested without a device.
 *
 * Parsing never throws and never drops text: anything it does not recognise becomes a paragraph, so
 * an unsupported construct shows up as text instead of disappearing.
 */
sealed interface MdBlock {
    data class Heading(val level: Int, val text: String) : MdBlock
    data class Paragraph(val text: String) : MdBlock
    data class Bullet(val items: List<String>) : MdBlock
    data class Numbered(val items: List<String>) : MdBlock
    data class Quote(val text: String) : MdBlock
    data class Code(val lang: String, val code: String) : MdBlock
    data class Table(val header: List<String>, val rows: List<List<String>>) : MdBlock
    /**
     * `- [ ] todo` / `- [x] done`. Agents emit task lists constantly (plan → progress), and the
     * old parser rendered them as bullets whose text began with a literal "[ ]".
     */
    data class Task(val items: List<TaskItem>) : MdBlock
    /** A paragraph that is exactly one `![alt](url)` — rendered as an image, not as text. */
    data class Image(val alt: String, val url: String) : MdBlock
    data object Rule : MdBlock
}

data class TaskItem(val text: String, val done: Boolean)

/** One inline run: the text plus the styles that apply to it. */
data class MdSpan(
    val text: String,
    val bold: Boolean = false,
    val italic: Boolean = false,
    val code: Boolean = false,
    val strike: Boolean = false,
    val link: String? = null,
)

private val BULLET = Regex("""^\s*[-*+]\s+(.*)$""")
private val NUMBERED = Regex("""^\s*(\d+)[.)]\s+(.*)$""")
private val HEADING = Regex("""^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$""")
private val TABLE_DIVIDER = Regex("""^\s*\|?[\s:|-]+\|[\s:|-]*$""")
private val FENCE = Regex("""^\s*```(.*)$""")
private val TASK = Regex("""^\s*[-*+]\s+\[( |x|X)]\s+(.*)$""")
/** A whole paragraph that is a single image. Inline images stay text (see [parseInline]). */
private val IMAGE_ONLY = Regex("""^\s*!\[([^]]*)]\(([^)\s]+)\)\s*$""")

/**
 * A bare URL — `https://…`, `http://…` or `www.…`. This is the form an LLM emits most often, and
 * it used to render as plain text. The match is greedy on printable ASCII (non-ASCII — i.e. the
 * Chinese a URL is usually followed by — stops it), and trailing punctuation is trimmed off
 * afterwards so `https://x.com/path.` does not swallow the full stop.
 */
private val BARE_URL = Regex("""(?:https?://|www\.)[\x21-\x7E]+""")

/**
 * Punctuation that may follow a URL but does not belong to it. Half-width per the report, plus the
 * full-width set an agent writes after a Chinese sentence, plus closing brackets/quotes.
 */
private const val URL_TRAILING = ".,;:!?)]}\"'。，、；：！？）】》"

fun parseMarkdown(src: String): List<MdBlock> {
    val lines = src.replace("\r\n", "\n").replace('\r', '\n').split('\n')
    val out = mutableListOf<MdBlock>()
    var i = 0
    val para = StringBuilder()

    fun flushPara() {
        val text = para.toString().trim()
        para.clear()
        if (text.isBlank()) return
        val image = IMAGE_ONLY.find(text)
        if (image != null) {
            out.add(MdBlock.Image(image.groupValues[1], image.groupValues[2]))
        } else {
            out.add(MdBlock.Paragraph(text))
        }
    }

    while (i < lines.size) {
        val line = lines[i]
        val trimmed = line.trim()

        val fence = FENCE.find(line)
        if (fence != null) {
            flushPara()
            val lang = fence.groupValues[1].trim()
            val body = StringBuilder()
            i++
            while (i < lines.size && FENCE.find(lines[i]) == null) {
                body.append(lines[i]).append('\n')
                i++
            }
            i++ // closing fence, or past the end when it is missing
            out.add(MdBlock.Code(lang, body.toString().trimEnd('\n')))
            continue
        }

        when {
            trimmed.isEmpty() -> {
                flushPara()
                i++
            }

            HEADING.matches(line) -> {
                flushPara()
                val m = HEADING.find(line)!!
                out.add(MdBlock.Heading(m.groupValues[1].length, m.groupValues[2]))
                i++
            }

            trimmed == "---" || trimmed == "***" || trimmed == "___" -> {
                flushPara()
                out.add(MdBlock.Rule)
                i++
            }

            trimmed.startsWith(">") -> {
                flushPara()
                val quoted = mutableListOf<String>()
                while (i < lines.size && lines[i].trim().startsWith(">")) {
                    quoted.add(lines[i].trim().removePrefix(">").trimStart())
                    i++
                }
                out.add(MdBlock.Quote(quoted.joinToString("\n").trim()))
            }

            trimmed.startsWith("|") && i + 1 < lines.size &&
                lines[i + 1].contains('|') && TABLE_DIVIDER.matches(lines[i + 1]) -> {
                flushPara()
                val header = splitRow(lines[i])
                i += 2
                val rows = mutableListOf<List<String>>()
                while (i < lines.size && lines[i].trim().startsWith("|")) {
                    rows.add(splitRow(lines[i]))
                    i++
                }
                out.add(MdBlock.Table(header, rows))
            }

            BULLET.matches(line) -> {
                flushPara()
                val tasks = mutableListOf<TaskItem>()
                val items = mutableListOf<String>()
                while (i < lines.size && BULLET.matches(lines[i])) {
                    val body = BULLET.find(lines[i])!!.groupValues[1]
                    val task = TASK.find(lines[i])
                    if (task != null) {
                        tasks.add(TaskItem(task.groupValues[2], task.groupValues[1].lowercase() == "x"))
                    } else {
                        items.add(body)
                    }
                    i++
                }
                // A mixed list is a task list: the checkbox is the stronger signal, and splitting
                // it into two blocks would reorder the lines the agent wrote.
                if (tasks.isNotEmpty()) {
                    items.forEach { tasks.add(TaskItem(it, false)) }
                    out.add(MdBlock.Task(tasks))
                } else {
                    out.add(MdBlock.Bullet(items))
                }
            }

            NUMBERED.matches(line) -> {
                flushPara()
                val items = mutableListOf<String>()
                while (i < lines.size && NUMBERED.matches(lines[i])) {
                    items.add(NUMBERED.find(lines[i])!!.groupValues[2])
                    i++
                }
                out.add(MdBlock.Numbered(items))
            }

            else -> {
                if (para.isNotEmpty()) para.append(' ')
                para.append(trimmed)
                i++
            }
        }
    }
    flushPara()
    return out
}

private fun splitRow(line: String): List<String> =
    line.trim().trim('|').split('|').map { it.trim() }

/**
 * Inline styles. Handles `code` first so the other markers inside it stay literal, which is the
 * common way an agent writes something like `**not bold**` inside backticks.
 */
fun parseInline(src: String): List<MdSpan> {
    val spans = mutableListOf<MdSpan>()
    var i = 0
    val buf = StringBuilder()

    fun flush() {
        if (buf.isNotEmpty()) {
            spans.add(MdSpan(buf.toString()))
            buf.clear()
        }
    }

    while (i < src.length) {
        val c = src[i]
        // A bare URL beats every inline marker: a URL contains `_`, `*`, `:`, `/`, `?` — the style
        // branches below would otherwise split or mangle it. `matchAt` pins the match to `i`, so a
        // URL that starts mid-buffer is not consumed out of order. A URL inside a code span is safe:
        // it never starts with a backtick, so the `\`` branch below consumes the span first.
        val url = BARE_URL.matchAt(src, i)
        if (url != null) {
            flush()
            val raw = url.value
            val trimmed = raw.trimEnd(*URL_TRAILING.toCharArray())
            // `www.` carries no scheme; the browser needs one, so the link gets `https://` while the
            // text stays exactly what the agent wrote.
            val href = if (raw.startsWith("www.")) "https://$trimmed" else trimmed
            spans.add(MdSpan(trimmed, link = href))
            i += trimmed.length
            continue
        }
        when {
            c == '`' -> {
                val end = src.indexOf('`', i + 1)
                if (end > i) {
                    flush()
                    spans.add(MdSpan(src.substring(i + 1, end), code = true))
                    i = end + 1
                } else {
                    buf.append(c); i++
                }
            }
            src.startsWith("**", i) || src.startsWith("__", i) -> {
                val marker = src.substring(i, i + 2)
                val end = src.indexOf(marker, i + 2)
                if (end > i + 1) {
                    flush()
                    spans.add(MdSpan(src.substring(i + 2, end), bold = true))
                    i = end + 2
                } else {
                    buf.append(marker); i += 2
                }
            }
            src.startsWith("~~", i) -> {
                val end = src.indexOf("~~", i + 2)
                if (end > i + 1) {
                    flush()
                    spans.add(MdSpan(src.substring(i + 2, end), strike = true))
                    i = end + 2
                } else {
                    buf.append("~~"); i += 2
                }
            }
            c == '*' || c == '_' -> {
                val end = src.indexOf(c, i + 1)
                if (end > i + 1) {
                    flush()
                    spans.add(MdSpan(src.substring(i + 1, end), italic = true))
                    i = end + 1
                } else {
                    buf.append(c); i++
                }
            }
            c == '[' -> {
                val close = src.indexOf(']', i + 1)
                val open = if (close > 0) src.indexOf('(', close) else -1
                val end = if (open == close + 1) src.indexOf(')', open) else -1
                if (close > i && open > 0 && end > open) {
                    flush()
                    spans.add(
                        MdSpan(
                            src.substring(i + 1, close),
                            link = src.substring(open + 1, end),
                        )
                    )
                    i = end + 1
                } else {
                    buf.append(c); i++
                }
            }
            else -> {
                buf.append(c); i++
            }
        }
    }
    flush()
    return spans
}

/**
 * One-line plain text for previews (chat list row, reply-quote header).
 *
 * Those two places showed the raw source — `**bold**`, backticks, `| a | b |` — because they only
 * ever had the message text. Parsing and flattening keeps them honest without rendering a whole
 * markdown document in a line that is 30 characters wide.
 */
fun markdownPreview(src: String?, limit: Int = 120): String {
    if (src.isNullOrBlank()) return ""
    val flat = parseMarkdown(src).joinToString(" ") { block ->
        when (block) {
            is MdBlock.Heading -> inlinePlain(block.text)
            is MdBlock.Paragraph -> inlinePlain(block.text)
            is MdBlock.Bullet -> block.items.joinToString(" ") { inlinePlain(it) }
            is MdBlock.Numbered -> block.items.joinToString(" ") { inlinePlain(it) }
            is MdBlock.Quote -> inlinePlain(block.text)
            is MdBlock.Code -> block.code
            is MdBlock.Table -> (block.header + block.rows.flatten()).joinToString(" ") { inlinePlain(it) }
            is MdBlock.Task -> block.items.joinToString(" ") { inlinePlain(it.text) }
            is MdBlock.Image -> block.alt.ifBlank { "image" }
            MdBlock.Rule -> ""
        }
    }
    val collapsed = flat.replace(Regex("\\s+"), " ").trim()
    return if (collapsed.length <= limit) collapsed else collapsed.take(limit - 1).trimEnd() + "…"
}

private fun inlinePlain(src: String): String = parseInline(src).joinToString("") { it.text }

/**
 * The raw Markdown source of a block, used by the tap-to-copy affordance. Rebuilt from the parsed
 * form rather than kept alongside it, so there is one representation of the content.
 */
fun MdBlock.rawText(): String = when (this) {
    is MdBlock.Heading -> "#".repeat(level) + " " + text
    is MdBlock.Paragraph -> text
    is MdBlock.Bullet -> items.joinToString("\n") { "- $it" }
    is MdBlock.Numbered -> items.mapIndexed { i, s -> "${i + 1}. $s" }.joinToString("\n")
    is MdBlock.Quote -> text.lines().joinToString("\n") { "> $it" }
    is MdBlock.Code -> code
    is MdBlock.Table -> buildString {
        append("| ").append(header.joinToString(" | ")).append(" |\n")
        append("| ").append(header.joinToString(" | ") { "---" }).append(" |")
        rows.forEach { row ->
            append("\n| ").append(row.joinToString(" | ")).append(" |")
        }
    }
    is MdBlock.Task -> items.joinToString("\n") { (if (it.done) "- [x] " else "- [ ] ") + it.text }
    is MdBlock.Image -> "![$alt]($url)"
    MdBlock.Rule -> "---"
}
