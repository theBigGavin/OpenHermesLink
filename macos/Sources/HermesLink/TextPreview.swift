import SwiftUI
import AppKit

/// 文本附件的 App 内预览（owner 2026-10-30）。
///
/// mac 上点一个 `.md`/`.yaml`/`.kt` 附件，之前只能交系统默认应用（很多机器上根本没有），
/// 于是一个明明能读的文件"打不开"。这里就地渲染：Markdown 走 `MarkdownText`，CSV 成表格，
/// 源码按语言上色，全部带文件名与行号；非文本/二进制仍交回系统。
///
/// 与 Android 的 `TextPreview.kt` 用同一张分类表和同一套词法规则 —— 两端对"这是不是文本"
/// 必须给出同一个答案，否则同一份文件在手机能看、在 Mac 上又打不开。
enum TextKind { case markdown, csv, code, plain }

/// 取不到附件（没连着网关 / 签名链接失败）。界面只需要"失败"这一个信息。
enum TextLoadFailure: Error { case unavailable }

private let markdownExt: Set<String> = ["md", "markdown", "mdx"]
private let csvExt: Set<String> = ["csv", "tsv"]
private let plainExt: Set<String> = ["txt", "log", "text", "out", "err", "nfo"]
private let codeExt: Set<String> = [
    "json", "jsonl", "ndjson", "yaml", "yml", "toml", "ini", "cfg", "conf", "config",
    "properties", "env", "xml", "html", "htm", "css", "scss", "less", "js", "mjs", "cjs",
    "ts", "tsx", "jsx", "vue", "svelte", "py", "sh", "bash", "zsh", "fish", "go", "rs",
    "java", "kt", "kts", "swift", "c", "h", "cc", "cpp", "hpp", "cs", "rb", "php", "sql",
    "lua", "pl", "r", "gradle", "dockerfile", "makefile", "mk", "gitignore", "editorconfig",
    "lock", "patch", "diff",
]

/// 扩展名优先、MIME 兜底：源文件几乎都以 `application/octet-stream` 上报，
/// 只按 MIME 判断会把 `notes.md` 判成"不是文本"。
func textKindOf(name: String?, mime: String?) -> TextKind? {
    let ext = (name as NSString?)?.pathExtension.lowercased() ?? ""
    let base = ((name ?? "") as NSString).deletingPathExtension.lowercased()
    if markdownExt.contains(ext) { return .markdown }
    if csvExt.contains(ext) { return .csv }
    if plainExt.contains(ext) { return .plain }
    if codeExt.contains(ext) { return .code }
    if ["dockerfile", "makefile", "rakefile"].contains(base) { return .code }
    if ["readme", "license"].contains(base) { return .plain }
    let m = (mime ?? "").lowercased()
    if m == "text/markdown" || m == "text/x-markdown" { return .markdown }
    if m == "text/csv" || m == "text/tab-separated-values" { return .csv }
    if m == "application/json" || m == "application/yaml" || m == "application/x-yaml" { return .code }
    if m.hasPrefix("text/") { return .plain }
    return nil
}

func codeLanguageOf(name: String?) -> String? {
    let ext = (name as NSString?)?.pathExtension.lowercased() ?? ""
    let base = ((name ?? "") as NSString).deletingPathExtension.lowercased()
    if base == "dockerfile" { return "docker" }
    if base == "makefile" { return "make" }
    switch ext {
    case "json", "jsonl", "ndjson": return "json"
    case "yaml", "yml": return "yaml"
    case "toml": return "toml"
    case "ini", "cfg", "conf", "config", "properties", "env", "editorconfig": return "ini"
    case "xml", "html", "htm", "vue", "svelte": return "xml"
    case "css", "scss", "less": return "css"
    case "js", "mjs", "cjs", "ts", "tsx", "jsx": return "js"
    case "py": return "python"
    case "sh", "bash", "zsh", "fish": return "shell"
    case "kt", "kts", "java", "go", "rs", "swift", "c", "h", "cc", "cpp", "hpp", "cs", "gradle": return "clike"
    case "rb": return "ruby"
    case "php": return "php"
    case "sql": return "sql"
    case "lua": return "lua"
    case "pl": return "perl"
    case "r": return "r"
    case "md", "markdown", "mdx": return "markdown"
    case "dockerfile": return "docker"
    case "makefile", "mk": return "make"
    default: return nil
    }
}

enum TokenType { case comment, string, number, keyword, property }

struct CodeToken: Equatable {
    let start: Int
    let end: Int
    let type: TokenType
}

private let keywords: [String: Set<String>] = [
    "json": ["true", "false", "null"],
    "yaml": ["true", "false", "null", "yes", "no", "on", "off"],
    "toml": ["true", "false"],
    "ini": ["true", "false", "yes", "no", "on", "off"],
    "js": ["const", "let", "var", "function", "return", "if", "else", "for", "while", "import",
           "export", "from", "class", "new", "await", "async", "try", "catch", "throw", "typeof",
           "interface", "type", "extends", "implements", "null", "undefined", "true", "false"],
    "python": ["def", "class", "return", "if", "elif", "else", "for", "while", "import", "from",
               "as", "try", "except", "finally", "with", "lambda", "yield", "None", "True", "False",
               "not", "and", "or", "in", "is", "pass", "raise", "async", "await"],
    "shell": ["if", "then", "else", "elif", "fi", "for", "while", "do", "done", "case", "esac",
              "function", "return", "export", "local", "set", "unset", "readonly"],
    "clike": ["class", "fun", "func", "fn", "struct", "enum", "interface", "public", "private",
              "protected", "static", "final", "override", "return", "if", "else", "for", "while",
              "switch", "case", "break", "continue", "new", "try", "catch", "throw", "import",
              "package", "void", "int", "long", "double", "float", "bool", "boolean", "let", "var",
              "const", "val", "async", "await", "guard", "defer", "nil", "null", "true", "false"],
    "ruby": ["def", "class", "module", "end", "if", "elsif", "else", "unless", "while", "do",
             "yield", "return", "require", "include", "nil", "true", "false"],
    "php": ["function", "class", "public", "private", "protected", "static", "return", "if",
            "else", "foreach", "while", "echo", "new", "use", "namespace", "null", "true", "false"],
    "sql": ["select", "from", "where", "insert", "into", "values", "update", "set", "delete",
            "create", "table", "alter", "drop", "join", "left", "right", "inner", "outer", "on",
            "group", "by", "order", "limit", "offset", "and", "or", "not", "null", "as", "index"],
    "lua": ["function", "end", "local", "if", "then", "else", "elseif", "for", "while", "do",
            "return", "nil", "true", "false"],
    "perl": ["sub", "my", "our", "if", "else", "elsif", "while", "for", "foreach", "return",
             "use", "package"],
    "r": ["function", "if", "else", "for", "while", "return", "library", "TRUE", "FALSE", "NULL"],
    "make": ["ifeq", "ifneq", "ifdef", "ifndef", "else", "endif", "include", "export"],
    "docker": ["FROM", "RUN", "CMD", "LABEL", "ENV", "ADD", "COPY", "ENTRYPOINT", "EXPOSE",
               "VOLUME", "WORKDIR", "ARG", "USER", "HEALTHCHECK", "SHELL"],
    "css": ["import", "media", "supports", "keyframes", "important"],
]

private let commentPrefixes: [String: [String]] = [
    "yaml": ["#"], "toml": ["#"], "ini": ["#", ";"], "js": ["//", "/*"], "python": ["#"],
    "shell": ["#"], "clike": ["//", "/*"], "ruby": ["#"], "php": ["//", "/*", "#"],
    "sql": ["--"], "lua": ["--"], "perl": ["#"], "r": ["#"], "make": ["#"], "docker": ["#"],
    "css": ["/*"], "xml": ["<!--"], "json": [], "markdown": [],
]

/// 逐行词法：只做"看起来像"的高亮，不建 AST —— 它跑在滚动热路径上，
/// 必须 O(字符数)、不分配中间树、遇到畸形输入也不抛。
func tokenizeLine(_ line: String, language: String?) -> [CodeToken] {
    guard let language, !line.isEmpty else { return [] }
    let chars = Array(line)
    let comments = commentPrefixes[language] ?? []
    let words = keywords[language] ?? []
    let propertyStyle = ["ini", "toml", "yaml", "json", "properties"].contains(language)
    var out: [CodeToken] = []
    var i = 0

    func rest(after index: Int) -> String {
        guard index < chars.count else { return "" }
        return String(chars[index...]).trimmingCharacters(in: .whitespaces)
    }

    while i < chars.count {
        if let c = comments.first(where: { prefix in
            let p = Array(prefix)
            guard i + p.count <= chars.count else { return false }
            return Array(chars[i..<(i + p.count)]) == p
        }) {
            out.append(CodeToken(start: i, end: chars.count, type: .comment))
            _ = c
            break
        }
        let ch = chars[i]
        if ch == "\"" || ch == "'" || ch == "`" {
            var j = i + 1
            while j < chars.count {
                if chars[j] == "\\" { j += 2; continue }
                if chars[j] == ch { j += 1; break }
                j += 1
            }
            let end = min(j, chars.count)
            let after = rest(after: end)
            let isKey = propertyStyle && (after.hasPrefix(":") || after.hasPrefix("="))
            out.append(CodeToken(start: i, end: end, type: isKey ? .property : .string))
            i = end
            continue
        }
        if ch.isNumber {
            var j = i
            while j < chars.count, chars[j].isNumber || chars[j] == "." || chars[j] == "_" { j += 1 }
            out.append(CodeToken(start: i, end: j, type: .number))
            i = j
            continue
        }
        if ch.isLetter || ch == "_" || ch == "$" {
            var j = i
            while j < chars.count, chars[j].isLetter || chars[j].isNumber || chars[j] == "_" || chars[j] == "-" || chars[j] == "$" { j += 1 }
            let word = String(chars[i..<j])
            let after = rest(after: j)
            let isKey = propertyStyle && (after.hasPrefix("=") || after.hasPrefix(":"))
            if isKey {
                out.append(CodeToken(start: i, end: j, type: .property))
            } else if words.contains(word) || words.contains(word.lowercased()) {
                out.append(CodeToken(start: i, end: j, type: .keyword))
            }
            i = j
            continue
        }
        i += 1
    }
    return out
}

func splitLines(_ text: String) -> [String] {
    text.replacingOccurrences(of: "\r\n", with: "\n")
        .replacingOccurrences(of: "\r", with: "\n")
        .components(separatedBy: "\n")
}

/// RFC 4180 风格（引号字段、转义双引号），带行数上限：预览不是编辑器。
func parseCSV(_ text: String, delimiter: Character = ",", maxRows: Int = 3000) -> [[String]] {
    var rows: [[String]] = []
    var row: [String] = []
    var field = ""
    var inQuotes = false
    let chars = Array(text)
    var i = 0
    while i < chars.count, rows.count < maxRows {
        let c = chars[i]
        if inQuotes, c == "\"", i + 1 < chars.count, chars[i + 1] == "\"" {
            field.append("\""); i += 1
        } else if c == "\"" {
            inQuotes.toggle()
        } else if !inQuotes, c == delimiter {
            row.append(field); field = ""
        } else if !inQuotes, c == "\n" || c == "\r" {
            row.append(field); field = ""
            rows.append(row); row = []
            if c == "\r", i + 1 < chars.count, chars[i + 1] == "\n" { i += 1 }
        } else {
            field.append(c)
        }
        i += 1
    }
    if !field.isEmpty || !row.isEmpty { row.append(field); rows.append(row) }
    return rows
}

/// 字节 → 文本。二进制直接拒绝；UTF-8 大面积坏字符时退 GBK（中文机器上的日志）。
func decodeText(_ data: Data, maxBytes: Int = 2_000_000) -> (text: String?, truncated: Bool) {
    if data.isEmpty { return ("", false) }
    let slice = data.count > maxBytes ? data.prefix(maxBytes) : data
    if slice.contains(0) { return (nil, data.count > maxBytes) }
    let gbk = CFStringConvertEncodingToNSStringEncoding(CFStringEncoding(CFStringEncodings.GB_18030_2000.rawValue))
    let gbkEncoding = String.Encoding(rawValue: gbk)
    var text = String(data: slice, encoding: .utf8) ?? String(data: slice, encoding: gbkEncoding) ?? ""
    // UTF-8 解码成功但满屏替换字符，说明它其实不是 UTF-8（中文机器上的 GBK 日志就是这样）：
    // Swift 的 String(data:encoding:.utf8) 在字节不合法时返回 nil，所以这里只在确有替换字符时补一次。
    let bad = text.filter { $0 == "\u{FFFD}" }.count
    if bad > 0, bad * 20 > text.count, let alt = String(data: slice, encoding: gbkEncoding) {
        text = alt
    }
    return (text.isEmpty ? nil : text, data.count > maxBytes)
}

// MARK: - UI

/// 附件气泡 → 这个 sheet。加载与渲染分开：渲染部分（`TextPreviewBody`）可以被
/// `--render-text` 离屏截图，不需要真的有一个附件。
struct TextAttachmentSheet: View {
    @EnvironmentObject private var state: AppState
    let attachment: Attachment
    @Environment(\.dismiss) private var dismiss
    @State private var text: String?
    @State private var failed = false
    @State private var binary = false
    @State private var truncated = false

    var body: some View {
        TextPreviewBody(
            name: attachment.name,
            kind: textKindOf(name: attachment.name, mime: nil) ?? .plain,
            text: text,
            failed: failed,
            binary: binary,
            truncated: truncated,
            onClose: { dismiss() },
            onOpenExternal: {
                dismiss()
                state.openExternally(attachment)
            })
        .frame(minWidth: 640, minHeight: 520)
        .task {
            let result = await state.textAttachment(attachment)
            switch result {
            case .success(let loaded):
                binary = loaded.binary
                truncated = loaded.truncated
                text = loaded.text
            case .failure:
                failed = true
            }
        }
    }
}

struct TextPreviewBody: View {
    let name: String
    let kind: TextKind
    let text: String?
    let failed: Bool
    let binary: Bool
    let truncated: Bool
    var onClose: () -> Void = {}
    var onOpenExternal: () -> Void = {}

    @State private var sourceMode = 0
    /// ImageRenderer 画不出 ScrollView 的内容（截出来是空白），所以离屏渲染时直接铺开。
    @Environment(\.eagerRender) private var eagerRender

    private var lines: [String] { text.map(splitLines) ?? [] }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: Ux.spaceXs) {
                Button(action: onClose) { Image(systemName: "chevron.left") }
                    .buttonStyle(.plain)
                VStack(alignment: .leading, spacing: 1) {
                    Text(name).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                    Text(meta).font(.system(size: 10)).foregroundStyle(.secondary)
                }
                Spacer()
                if let text {
                    Button {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(text, forType: .string)
                    } label: {
                        Image(systemName: "doc.on.doc")
                    }
                    .buttonStyle(.plain)
                    .help(L10n.t("复制文字"))
                }
                Button(action: onOpenExternal) { Image(systemName: "arrow.up.forward.app") }
                    .buttonStyle(.plain)
                    .help(L10n.t("用其他应用打开"))
            }
            .padding(.horizontal, Ux.spaceSm)
            .padding(.vertical, Ux.spaceXs)
            Divider()

            if text != nil, kind == .markdown || kind == .csv {
                Picker("", selection: $sourceMode) {
                    Text(L10n.t(kind == .markdown ? "预览" : "表格")).tag(0)
                    Text(L10n.t("源码")).tag(1)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .padding(.horizontal, Ux.spaceSm)
                .padding(.vertical, Ux.spaceXs - 2)
            }

            Group {
                if binary || failed {
                    VStack(spacing: Ux.spaceXs + 2) {
                        Text(L10n.t(binary ? "看起来是二进制文件，请用其他应用打开。" : "这个文件读不出来，请用其他应用打开。"))
                            .foregroundStyle(.secondary)
                        Button(L10n.t("用其他应用打开"), action: onOpenExternal)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if text == nil {
                    ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if kind == .markdown && sourceMode == 0 {
                    if eagerRender {
                        MarkdownText(source: text ?? "")
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(Ux.spaceMd)
                    } else {
                        ScrollView {
                            MarkdownText(source: text ?? "")
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(Ux.spaceMd)
                        }
                    }
                } else if kind == .csv && sourceMode == 0 {
                    CSVTable(rows: parseCSV(text ?? "", delimiter: name.lowercased().hasSuffix(".tsv") ? "\t" : ","))
                } else {
                    CodeLinesView(lines: lines, language: kind == .markdown ? "markdown" : codeLanguageOf(name: name), truncated: truncated)
                }
            }
        }
    }

    private var meta: String {
        guard let text else { return "…" }
        var s = "\(lines.count) 行"
        if truncated { s += " · 只显示开头 2 MB" }
        return s
    }
}

struct CodeLinesView: View {
    let lines: [String]
    let language: String?
    let truncated: Bool
    @Environment(\.eagerRender) private var eagerRender

    private let maxLines = 5000

    var body: some View {
        let content = LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(lines.prefix(maxLines).enumerated()), id: \.offset) { index, line in
                    HStack(alignment: .top, spacing: Ux.spaceXs) {
                        Text("\(index + 1)")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(.secondary.opacity(0.6))
                            .frame(width: Ux.spaceXl + Ux.spaceSm, alignment: .trailing)
                        Text(highlight(line, language: language))
                            .font(.system(size: 12, design: .monospaced))
                            .textSelection(.enabled)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
                if lines.count > maxLines || truncated {
                    Text("只显示前 \(min(lines.count, maxLines)) 行")
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                        .padding(Ux.spaceSm)
                }
            }
            .padding(.vertical, Ux.spaceXs)
        return Group {
            if eagerRender {
                content
            } else {
                ScrollView([.vertical, .horizontal]) { content }
            }
        }
    }
}

func highlight(_ line: String, language: String?) -> AttributedString {
    var s = AttributedString(line)
    guard !line.isEmpty else { return s }
    let chars = Array(line)
    for token in tokenizeLine(line, language: language) {
        guard token.start < token.end, token.end <= chars.count else { continue }
        let color: Color
        switch token.type {
        case .comment: color = SyntaxPalette.comment
        case .string: color = SyntaxPalette.string
        case .number: color = SyntaxPalette.number
        case .keyword: color = SyntaxPalette.keyword
        case .property: color = SyntaxPalette.property
        }
        let startIndex = s.index(s.startIndex, offsetByCharacters: token.start)
        let endIndex = s.index(s.startIndex, offsetByCharacters: token.end)
        s[startIndex..<endIndex].foregroundColor = color
        if token.type == .comment { s[startIndex..<endIndex].inlinePresentationIntent = .emphasized }
    }
    return s
}

struct CSVTable: View {
    let rows: [[String]]
    @Environment(\.eagerRender) private var eagerRender

    var body: some View {
        let grid = Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 3) {
                ForEach(Array(rows.prefix(3000).enumerated()), id: \.offset) { index, row in
                    GridRow {
                        Text("\(index + 1)")
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundStyle(.secondary.opacity(0.6))
                        ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                            Text(cell)
                                .font(.system(size: 11, design: .monospaced))
                                .fontWeight(index == 0 ? .semibold : .regular)
                                .textSelection(.enabled)
                        }
                    }
                }
            }
            .padding(Ux.spaceSm)
        return Group {
            if eagerRender {
                grid
            } else {
                ScrollView([.vertical, .horizontal]) { grid }
            }
        }
    }
}

