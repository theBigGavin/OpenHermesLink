package cd.hermes.hermeslink

import cd.hermes.hermeslink.ui.Ux

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.OpenInNew
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * In-app preview for text attachments (owner, 2026-10-30): "有些终端没有内置这些文件的阅读器".
 *
 * The tap on a non-image bubble used to hand the file to another app. That works only when some
 * app claims the MIME type — on a stock phone there is no viewer for `.md`, `.yaml` or a `.kt`
 * file, so the attachment was effectively unreadable even though the bytes arrived fine.
 *
 * This screen renders what the file *is*: Markdown formatted, CSV as a table, code with
 * per-language highlighting, everything with the file name and line numbers. Non-text files
 * (and anything that fails to decode) still offer "open in another app".
 */
enum class TextKind { MARKDOWN, CSV, CODE, PLAIN }

private val MARKDOWN_EXT = setOf("md", "markdown", "mdx")
private val CSV_EXT = setOf("csv", "tsv")
private val PLAIN_EXT = setOf("txt", "log", "text", "out", "err", "nfo")
private val CODE_EXT = setOf(
    "json", "jsonl", "ndjson", "yaml", "yml", "toml", "ini", "cfg", "conf", "config",
    "properties", "env", "xml", "html", "htm", "css", "scss", "less", "js", "mjs", "cjs",
    "ts", "tsx", "jsx", "vue", "svelte", "py", "sh", "bash", "zsh", "fish", "go", "rs",
    "java", "kt", "kts", "swift", "c", "h", "cc", "cpp", "hpp", "cs", "rb", "php", "sql",
    "lua", "pl", "r", "gradle", "dockerfile", "makefile", "mk", "gitignore", "editorconfig",
    "lock", "patch", "diff",
)

/**
 * Which viewer a file gets, or null for "not text — hand it to another app".
 *
 * Extension first, MIME second: gateways and browsers report `application/octet-stream` for most
 * source files, while the name is what the user recognises. `text/plain` alone therefore cannot
 * decide that `notes.md` is Markdown.
 */
fun textKindOf(name: String?, mime: String?): TextKind? {
    val ext = name?.substringAfterLast('.', "")?.lowercase().orEmpty()
    val base = name?.substringBeforeLast('.')?.lowercase().orEmpty()
    when {
        ext in MARKDOWN_EXT -> return TextKind.MARKDOWN
        ext in CSV_EXT -> return TextKind.CSV
        ext in PLAIN_EXT -> return TextKind.PLAIN
        ext in CODE_EXT -> return TextKind.CODE
        base == "dockerfile" || base == "makefile" || base == "rakefile" -> return TextKind.CODE
        base == "readme" || base == "license" -> return TextKind.PLAIN
    }
    val m = mime?.lowercase().orEmpty()
    return when {
        m == "text/markdown" || m == "text/x-markdown" -> TextKind.MARKDOWN
        m == "text/csv" || m == "text/tab-separated-values" -> TextKind.CSV
        m == "application/json" || m == "application/x-yaml" || m == "application/yaml" -> TextKind.CODE
        m.startsWith("text/") -> TextKind.PLAIN
        else -> null
    }
}

/** Highlighting grammar; null means "no keyword table" (plain text). */
fun codeLanguageOf(name: String?): String? {
    val ext = name?.substringAfterLast('.', "")?.lowercase().orEmpty()
    val base = name?.substringBeforeLast('.')?.lowercase().orEmpty()
    if (base == "dockerfile") return "docker"
    if (base == "makefile") return "make"
    return when (ext) {
        "json", "jsonl", "ndjson" -> "json"
        "yaml", "yml" -> "yaml"
        "toml" -> "toml"
        "ini", "cfg", "conf", "config", "properties", "env", "editorconfig" -> "ini"
        "xml", "html", "htm", "vue", "svelte" -> "xml"
        "css", "scss", "less" -> "css"
        "js", "mjs", "cjs", "ts", "tsx", "jsx" -> "js"
        "py" -> "python"
        "sh", "bash", "zsh", "fish" -> "shell"
        "kt", "kts", "java", "go", "rs", "swift", "c", "h", "cc", "cpp", "hpp", "cs" -> "clike"
        "gradle" -> "clike"
        "rb" -> "ruby"
        "php" -> "php"
        "sql" -> "sql"
        "lua" -> "lua"
        "pl" -> "perl"
        "r" -> "r"
        "md", "markdown", "mdx" -> "markdown"
        "dockerfile" -> "docker"
        "makefile", "mk" -> "make"
        else -> null
    }
}

enum class TokenType { COMMENT, STRING, NUMBER, KEYWORD, PROPERTY }

/** One highlighted span. Plain ranges are simply absent (the base text colour applies). */
data class Token(val start: Int, val end: Int, val type: TokenType)

private val KEYWORDS = mapOf(
    "json" to setOf("true", "false", "null"),
    "yaml" to setOf("true", "false", "null", "yes", "no", "on", "off"),
    "toml" to setOf("true", "false"),
    "ini" to setOf("true", "false", "yes", "no", "on", "off"),
    "js" to setOf(
        "const", "let", "var", "function", "return", "if", "else", "for", "while", "import",
        "export", "from", "class", "new", "await", "async", "try", "catch", "throw", "typeof",
        "interface", "type", "extends", "implements", "null", "undefined", "true", "false",
    ),
    "python" to setOf(
        "def", "class", "return", "if", "elif", "else", "for", "while", "import", "from", "as",
        "try", "except", "finally", "with", "lambda", "yield", "None", "True", "False", "not",
        "and", "or", "in", "is", "pass", "raise", "async", "await",
    ),
    "shell" to setOf(
        "if", "then", "else", "elif", "fi", "for", "while", "do", "done", "case", "esac",
        "function", "return", "export", "local", "set", "unset", "readonly",
    ),
    "clike" to setOf(
        "class", "fun", "func", "fn", "struct", "enum", "interface", "public", "private",
        "protected", "static", "final", "override", "return", "if", "else", "for", "while",
        "switch", "case", "break", "continue", "new", "try", "catch", "throw", "import",
        "package", "void", "int", "long", "double", "float", "bool", "boolean", "let", "var",
        "const", "val", "async", "await", "guard", "defer", "nil", "null", "true", "false",
    ),
    "ruby" to setOf(
        "def", "class", "module", "end", "if", "elsif", "else", "unless", "while", "do", "yield",
        "return", "require", "include", "attr_accessor", "nil", "true", "false",
    ),
    "php" to setOf(
        "function", "class", "public", "private", "protected", "static", "return", "if", "else",
        "foreach", "while", "echo", "new", "use", "namespace", "null", "true", "false",
    ),
    "sql" to setOf(
        "select", "from", "where", "insert", "into", "values", "update", "set", "delete",
        "create", "table", "alter", "drop", "join", "left", "right", "inner", "outer", "on",
        "group", "by", "order", "limit", "offset", "and", "or", "not", "null", "as", "index",
    ),
    "lua" to setOf("function", "end", "local", "if", "then", "else", "elseif", "for", "while", "do", "return", "nil", "true", "false"),
    "perl" to setOf("sub", "my", "our", "if", "else", "elsif", "while", "for", "foreach", "return", "use", "package"),
    "r" to setOf("function", "if", "else", "for", "while", "return", "library", "TRUE", "FALSE", "NULL"),
    "make" to setOf("ifeq", "ifneq", "ifdef", "ifndef", "else", "endif", "include", "export"),
    "docker" to setOf("FROM", "RUN", "CMD", "LABEL", "ENV", "ADD", "COPY", "ENTRYPOINT", "EXPOSE", "VOLUME", "WORKDIR", "ARG", "USER", "HEALTHCHECK", "SHELL"),
    "markdown" to emptySet(),
    "css" to setOf("import", "media", "supports", "keyframes", "important"),
    "xml" to emptySet(),
)

private val COMMENT_PREFIXES = mapOf(
    "json" to emptyList<String>(),
    "yaml" to listOf("#"),
    "toml" to listOf("#"),
    "ini" to listOf("#", ";"),
    "js" to listOf("//", "/*"),
    "python" to listOf("#"),
    "shell" to listOf("#"),
    "clike" to listOf("//", "/*"),
    "ruby" to listOf("#"),
    "php" to listOf("//", "/*", "#"),
    "sql" to listOf("--"),
    "lua" to listOf("--"),
    "perl" to listOf("#"),
    "r" to listOf("#"),
    "make" to listOf("#"),
    "docker" to listOf("#"),
    "markdown" to emptyList<String>(),
    "css" to listOf("/*"),
    "xml" to listOf("<!--"),
)

/**
 * Highlight one line. Deliberately not a parser: it must stay O(chars), never allocate per token,
 * and never throw on malformed input — a 20k-line log has to scroll smoothly on a phone.
 */
fun tokenizeLine(line: String, language: String?): List<Token> {
    if (language == null || line.isEmpty()) return emptyList()
    val comments = COMMENT_PREFIXES[language].orEmpty()
    val keywords = KEYWORDS[language].orEmpty()
    val out = ArrayList<Token>(8)
    var i = 0
    // Property-ish languages: `key = value` / `key: value` / `"key": value`.
    val propertyStyle = language == "ini" || language == "toml" || language == "yaml" ||
        language == "json" || language == "properties"

    while (i < line.length) {
        // Comments swallow the rest of the line.
        val comment = comments.firstOrNull { line.startsWith(it, i) }
        if (comment != null) {
            out.add(Token(i, line.length, TokenType.COMMENT))
            break
        }
        val ch = line[i]
        if (ch == '"' || ch == '\'' || ch == '`') {
            var j = i + 1
            while (j < line.length) {
                if (line[j] == '\\') { j += 2; continue }
                if (line[j] == ch) { j += 1; break }
                j += 1
            }
            val end = j.coerceAtMost(line.length)
            // A quoted string at the start of a JSON/YAML line is a key, not a value.
            val rest = line.substring(end).trimStart()
            val isKey = propertyStyle && (rest.startsWith(":") || rest.startsWith("="))
            out.add(Token(i, end, if (isKey) TokenType.PROPERTY else TokenType.STRING))
            i = end
            continue
        }
        if (ch.isDigit()) {
            var j = i
            while (j < line.length && (line[j].isDigit() || line[j] == '.' || line[j] == '_' ||
                    line[j] == 'x' || line[j] in 'a'..'f' || line[j] in 'A'..'F')) j++
            out.add(Token(i, j, TokenType.NUMBER))
            i = j
            continue
        }
        if (ch.isLetter() || ch == '_' || ch == '$') {
            var j = i
            while (j < line.length && (line[j].isLetterOrDigit() || line[j] == '_' || line[j] == '-' || line[j] == '$')) j++
            val word = line.substring(i, j)
            val after = line.substring(j).trimStart()
            val isKey = propertyStyle && (after.startsWith("=") || after.startsWith(":"))
            when {
                isKey -> out.add(Token(i, j, TokenType.PROPERTY))
                keywords.contains(word) || keywords.contains(word.lowercase()) -> out.add(Token(i, j, TokenType.KEYWORD))
            }
            i = j
            continue
        }
        i++
    }
    return out
}

/** 1-based line numbers for the gutter; `\r` from Windows files is stripped. */
fun splitLines(text: String): List<String> = text.replace("\r\n", "\n").replace('\r', '\n').split('\n')

/** RFC 4180-ish CSV/TSV: quoted fields, embedded commas, doubled quotes. Capped for huge files. */
fun parseCsv(text: String, delimiter: Char = ',', maxRows: Int = 3000): List<List<String>> {
    val rows = ArrayList<List<String>>()
    var field = StringBuilder()
    var row = ArrayList<String>()
    var inQuotes = false
    var i = 0
    while (i < text.length && rows.size < maxRows) {
        val c = text[i]
        when {
            inQuotes && c == '"' && i + 1 < text.length && text[i + 1] == '"' -> { field.append('"'); i++ }
            c == '"' -> inQuotes = !inQuotes
            !inQuotes && c == delimiter -> { row.add(field.toString()); field = StringBuilder() }
            !inQuotes && (c == '\n' || c == '\r') -> {
                row.add(field.toString()); field = StringBuilder()
                rows.add(row); row = ArrayList()
                if (c == '\r' && i + 1 < text.length && text[i + 1] == '\n') i++
            }
            else -> field.append(c)
        }
        i++
    }
    if (field.isNotEmpty() || row.isNotEmpty()) {
        row.add(field.toString())
        rows.add(row)
    }
    return rows
}

/**
 * The attachment a tap asked to preview. A module-level state instead of threading a lambda
 * through bubble → row → chip: the bubble tree is rebuilt on every frame, and this value must
 * outlive those recompositions.
 */
val textPreviewRequest = androidx.compose.runtime.mutableStateOf<AttachmentRef?>(null)

/**
 * Hand the file to another app: download it first (through the pinned client), then share a
 * `content://` URI with a read grant. A remote https URI resolves to nothing, which is why the
 * tap used to do nothing at all.
 */
suspend fun openExternally(context: android.content.Context, ref: AttachmentRef) {
    val name = ref.name ?: ref.uri.substringAfterLast('/').ifBlank { "attachment" }
    val mime = ref.mime ?: "application/octet-stream"
    val file = Link.openAttachment(ref.uri, name, mime).getOrElse {
        android.widget.Toast.makeText(context, context.getString(R.string.file_download_failed), android.widget.Toast.LENGTH_SHORT).show()
        return
    }
    val uri = runCatching {
        androidx.core.content.FileProvider.getUriForFile(context, "${context.packageName}.updates", file)
    }.getOrElse {
        android.widget.Toast.makeText(context, context.getString(R.string.no_app_for_file), android.widget.Toast.LENGTH_SHORT).show()
        return
    }
    runCatching {
        context.startActivity(
            android.content.Intent(android.content.Intent.ACTION_VIEW)
                .setDataAndType(uri, mime)
                .addFlags(
                    android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION or
                        android.content.Intent.FLAG_ACTIVITY_NEW_TASK,
                ),
        )
    }.recoverCatching {
        context.startActivity(
            android.content.Intent.createChooser(
                android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                    type = mime
                    putExtra(android.content.Intent.EXTRA_STREAM, uri)
                    addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
                },
                name,
            ).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }.onFailure {
        android.widget.Toast.makeText(context, context.getString(R.string.no_app_for_file), android.widget.Toast.LENGTH_SHORT).show()
    }
}

/** Bytes → text, with a hard cap so a 50MB log cannot OOM the app. */
fun decodeTextAttachment(bytes: ByteArray, maxBytes: Int = 2_000_000): String? {
    if (bytes.isEmpty()) return ""
    val slice = if (bytes.size > maxBytes) bytes.copyOf(maxBytes) else bytes
    if (slice.contains(0.toByte())) return null // binary
    val text = String(slice, Charsets.UTF_8)
    // Replacement chars in a big share of the text means it was not UTF-8 (GBK logs are common
    // on Chinese machines); decode as GBK before giving up.
    val bad = text.count { it == '\uFFFD' }
    if (bad > 0 && bad * 20 > text.length) {
        return runCatching { String(slice, charset("GBK")) }.getOrNull() ?: text
    }
    return text
}

// ---------------------------------------------------------------- UI

@Composable
fun TextPreviewDialog(ref: AttachmentRef, onDismiss: () -> Unit, onOpenExternal: () -> Unit) {
    val name = ref.name ?: ref.uri.substringAfterLast('/').ifBlank { "attachment" }
    val kind = textKindOf(name, ref.mime) ?: TextKind.PLAIN
    var text by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    var binary by remember { mutableStateOf(false) }
    var truncated by remember { mutableStateOf(0L) }

    LaunchedEffect(ref.uri) {
        val result = withContext(Dispatchers.IO) {
            Link.openAttachment(ref.uri, name, ref.mime).map { file ->
                val size = file.length()
                val bytes = file.readBytes()
                val decoded = decodeTextAttachment(bytes)
                Triple(decoded, size, bytes.size)
            }
        }
        result.onSuccess { (decoded, size, bytesRead) ->
            if (decoded == null) binary = true else text = decoded
            if (size > bytesRead) truncated = size
        }.onFailure { failed = true }
    }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize()) {
            TextPreviewScreen(
                name = name,
                kind = kind,
                text = text,
                failed = failed,
                binary = binary,
                truncatedBytes = truncated,
                sizeLabel = ref.size?.let { humanBytes(it) },
                onClose = onDismiss,
                onOpenExternal = onOpenExternal,
            )
        }
    }
}

/**
 * The preview itself, without the fetch. Split out so the debug harness
 * (`TextPreviewHarness`, debug source set only) can render real Compose on an emulator without a
 * message carrying an attachment — and so the loading/decoding path stays testable on its own.
 */
@Composable
fun TextPreviewScreen(
    name: String,
    kind: TextKind,
    text: String?,
    failed: Boolean,
    binary: Boolean,
    truncatedBytes: Long,
    sizeLabel: String?,
    onClose: () -> Unit,
    onOpenExternal: () -> Unit,
) {
    var sourceMode by remember { mutableIntStateOf(0) }
    var copied by remember { mutableStateOf(false) }
    val clipboard = LocalClipboardManager.current
    val scope = rememberCoroutineScope()

    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = Ux.space2xs, vertical = Ux.space2xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onClose) {
                Icon(
                    Icons.AutoMirrored.Filled.ArrowBack,
                    contentDescription = androidx.compose.ui.res.stringResource(R.string.close),
                )
            }
            Column(Modifier.weight(1f)) {
                Text(name, style = MaterialTheme.typography.titleSmall, maxLines = 1)
                val lines = text?.let { splitLines(it).size } ?: 0
                val meta = buildString {
                    if (text != null) append(androidx.compose.ui.res.stringResource(R.string.text_preview_lines, lines))
                    if (sizeLabel != null) {
                        if (isNotEmpty()) append(" · ")
                        append(sizeLabel)
                    }
                }
                Text(
                    meta.ifEmpty { "…" },
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (text != null) {
                IconButton(onClick = {
                    clipboard.setText(AnnotatedString(text))
                    copied = true
                    scope.launch {
                        kotlinx.coroutines.delay(1200)
                        copied = false
                    }
                }) {
                    Icon(
                        Icons.Filled.ContentCopy,
                        contentDescription = androidx.compose.ui.res.stringResource(R.string.text_preview_copy),
                        tint = if (copied) MaterialTheme.colorScheme.primary
                        else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            IconButton(onClick = onOpenExternal) {
                Icon(
                    Icons.Filled.OpenInNew,
                    contentDescription = androidx.compose.ui.res.stringResource(R.string.text_preview_open_external),
                )
            }
        }
        HorizontalDivider()
        // Markdown and CSV get a preview/source switch: the formatted view is what people want,
        // but "raw text with line numbers" must stay one tap away — the owner asked for line
        // numbers on every file type.
        if (text != null && (kind == TextKind.MARKDOWN || kind == TextKind.CSV)) {
            val labels = if (kind == TextKind.MARKDOWN) {
                listOf(
                    androidx.compose.ui.res.stringResource(R.string.text_preview_rendered),
                    androidx.compose.ui.res.stringResource(R.string.text_preview_source),
                )
            } else {
                listOf(
                    androidx.compose.ui.res.stringResource(R.string.text_preview_table),
                    androidx.compose.ui.res.stringResource(R.string.text_preview_source),
                )
            }
            SingleChoiceSegmentedButtonRow(
                Modifier.fillMaxWidth().padding(horizontal = Ux.spaceSm, vertical = Ux.space2xs + 2.dp),
            ) {
                labels.forEachIndexed { index, label ->
                    SegmentedButton(
                        selected = sourceMode == index,
                        onClick = { sourceMode = index },
                        shape = SegmentedButtonDefaults.itemShape(index, labels.size),
                    ) { Text(label, style = MaterialTheme.typography.labelMedium) }
                }
            }
        }
        when {
            binary -> CenteredNote(androidx.compose.ui.res.stringResource(R.string.text_preview_binary), onOpenExternal)
            failed -> CenteredNote(androidx.compose.ui.res.stringResource(R.string.text_preview_failed), onOpenExternal)
            text == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            kind == TextKind.MARKDOWN && sourceMode == 0 -> Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Ux.spaceMd),
            ) {
                SelectionContainer { MarkdownText(text = text) }
            }
            kind == TextKind.CSV && sourceMode == 0 -> CsvTable(text, name)
            else -> CodeLines(
                lines = splitLines(text),
                language = if (kind == TextKind.MARKDOWN) "markdown" else codeLanguageOf(name),
                truncatedBytes = truncatedBytes,
            )
        }
    }
}

@Composable
private fun CenteredNote(message: String, onOpenExternal: () -> Unit) {
    Column(
        Modifier.fillMaxSize().padding(Ux.spaceLg),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(message, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center)
        Spacer(Modifier.height(Ux.spaceSm))
        TextButton(onClick = onOpenExternal) {
            Text(androidx.compose.ui.res.stringResource(R.string.text_preview_open_external))
        }
    }
}

/**
 * Numbered, highlighted text. One `LazyColumn` row per line: a 5,000-line file stays scrollable,
 * and the shared `ScrollState` lets long lines pan sideways without every row scrolling alone.
 */
@Composable
private fun CodeLines(lines: List<String>, language: String?, truncatedBytes: Long) {
    val hScroll = rememberScrollState()
    val codeColor = MaterialTheme.colorScheme.onSurface
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    // The content is ONE horizontally scrollable block: a per-row `horizontalScroll` looks right
    // but does nothing — each row is measured against the viewport, so long lines were simply
    // clipped (measured on the emulator: a 650px swipe moved 0 pixels). The width is computed
    // from the longest line instead of letting the list measure it, because a LazyColumn inside
    // a horizontal scroll gets infinite width constraints and collapses.
    val gutter = 56.dp
    // 整块横向滚动：内容宽度按最长行算出来交给 LazyColumn。实测过的两条错路——
    //   · 每行各自 `horizontalScroll`：拖 650px，屏幕一个像素都没动（内容按视口测量后裁掉）；
    //   · LazyColumn 直接塞进 horizontalScroll：拿到无限宽约束，排不出来。
    // 代价是横向滚动时行号会跟着走；换来的是长行真的能看全。
    val width = remember(lines) { codeContentWidth(lines) }
    Box(Modifier.fillMaxSize().horizontalScroll(hScroll)) {
        LazyColumn(Modifier.width(gutter + width)) {
            itemsIndexed(lines) { index, line ->
                Row(Modifier.fillMaxWidth()) {
                    Text(
                        (index + 1).toString(),
                        Modifier.width(gutter).padding(end = Ux.spaceXs),
                        textAlign = TextAlign.End,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        color = muted.copy(alpha = 0.65f),
                    )
                    Text(
                        highlight(line, language, codeColor),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        softWrap = false,
                    )
                }
            }
            if (truncatedBytes > 0) {
                item {
                    Text(
                        androidx.compose.ui.res.stringResource(R.string.text_preview_truncated, truncatedBytes / 1024),
                        Modifier.padding(Ux.spaceSm),
                        style = MaterialTheme.typography.labelSmall,
                        color = muted,
                    )
                }
            }
        }
    }
}

/** 12sp 等宽：ASCII 约 7.4dp，CJK 约 12dp。只用来定滚动宽度，宁可宽一点。 */
private fun codeContentWidth(lines: List<String>): androidx.compose.ui.unit.Dp {
    var units = 0
    for (line in lines) {
        var u = 0
        for (ch in line) u += if (ch.code > 0x2E80) 2 else 1
        if (u > units) units = u
    }
    return (units.coerceIn(40, 400) * 7.4f).dp
}

private fun highlight(line: String, language: String?, base: Color): AnnotatedString {
    val tokens = tokenizeLine(line, language)
    if (tokens.isEmpty()) return AnnotatedString(line)
    val comment = Color(0xFF7F8C8D)
    val string = Color(0xFF2E9E5B)
    val number = Color(0xFFB26A00)
    val keyword = Color(0xFF2F6FED)
    val property = Color(0xFF9B4DCA)
    return buildAnnotatedString {
        append(line)
        for (t in tokens) {
            if (t.start < 0 || t.end > line.length || t.start >= t.end) continue
            val color = when (t.type) {
                TokenType.COMMENT -> comment
                TokenType.STRING -> string
                TokenType.NUMBER -> number
                TokenType.KEYWORD -> keyword
                TokenType.PROPERTY -> property
            }
            addStyle(
                SpanStyle(color = color, fontStyle = if (t.type == TokenType.COMMENT) FontStyle.Italic else null),
                t.start,
                t.end,
            )
        }
        if (line.isEmpty()) addStyle(SpanStyle(color = base), 0, 0)
    }
}

/** CSV as a table: row numbers + a bold header row, horizontally scrollable. */
@Composable
private fun CsvTable(text: String, name: String) {
    val delimiter = if (name.substringAfterLast('.', "").equals("tsv", true)) '\t' else ','
    val rows = remember(text) { parseCsv(text, delimiter) }
    val hScroll = rememberScrollState()
    if (rows.isEmpty()) {
        Text("—", Modifier.padding(Ux.spaceMd))
        return
    }
    val width = maxOf(rows.maxOf { it.size }, 1)
    // 同 CodeLines：宽度显式给出，LazyColumn 才能在横向滚动里排开（否则被裁掉，滚不动）。
    Box(Modifier.fillMaxSize().horizontalScroll(hScroll)) {
    LazyColumn(Modifier.width(44.dp + 160.dp * width)) {
        itemsIndexed(rows) { index, row ->
            Row(
                Modifier
                    .background(
                        if (index == 0) MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f)
                        else Color.Transparent,
                    )
                    .padding(vertical = 3.dp),
            ) {
                Text(
                    (index + 1).toString(),
                    Modifier.width(44.dp).padding(end = Ux.spaceXs),
                    textAlign = TextAlign.End,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.sp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.6f),
                )
                for (c in 0 until width) {
                    Text(
                        row.getOrElse(c) { "" },
                        Modifier.width(160.dp).padding(end = Ux.spaceXs + 2.dp),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        maxLines = 3,
                        style = if (index == 0) MaterialTheme.typography.labelMedium
                        else MaterialTheme.typography.bodySmall,
                    )
                }
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.4f))
        }
    }
    }
}

// 字节数的显示复用 DebugHud 里的 humanBytes（同一套单位，不再造第二个）。
