import SwiftUI
import AppKit

/// 消息正文的 Markdown 渲染。
///
/// 为什么自己写块解析：SwiftUI 的 `AttributedString(markdown:)` 只处理**行内**标记，
/// 代码块、表格、标题会被原样吐出来 —— 而智能体默认就用 Markdown 回复，
/// 于是聊天里全是字面的 `**`、`|---|`、`##`（Android 端早就为此写了 MarkdownUi.kt）。
///
/// 这里覆盖 Android 那套子集：标题、围栏代码、引用、列表、任务列表、表格、整段图片、分隔线、
/// 段落；行内（粗体/斜体/行内码/链接/删除线）交给 Foundation 的解析器，裸 URL 另做链接化。
/// 构件清单的单一真源是 `tools/markdown_fixtures/constructs.json`（与 Android 共用）。
enum MdBlock: Identifiable {
    case heading(level: Int, text: String)
    case code(lang: String, text: String)
    case quote(String)
    case bullet(level: Int, text: String)
    case ordered(level: Int, number: Int, text: String)
    case table(header: [String], rows: [[String]])
    case rule
    case paragraph(String)
    /// `- [ ] todo` / `- [x] done`。智能体拿它当进度写（plan → progress），旧解析器把它当普通
    /// 列表项、正文里留着字面的 "[ ]"（与 Android `Markdown.kt` 的 `Task` 同口径）。
    case task(done: Bool, text: String)
    /// 整段就是一张图（`![alt](url)`），与行内图区分（见 `MarkdownParser.imageOnly`）。
    case image(alt: String, url: String)

    var id: String {
        switch self {
        case .heading(let l, let t): return "h\(l)-\(t)"
        case .code(_, let t): return "c-\(t.prefix(24))"
        case .quote(let t): return "q-\(t.prefix(24))"
        case .bullet(let l, let t): return "b\(l)-\(t.prefix(24))"
        case .ordered(let l, let n, let t): return "o\(l)\(n)-\(t.prefix(24))"
        case .table(let h, _): return "t-\(h.joined(separator: "|"))"
        case .rule: return "hr"
        case .paragraph(let t): return "p-\(t.prefix(24))"
        case .task(let d, let t): return "k\(d ? 1 : 0)-\(t.prefix(24))"
        case .image(_, let u): return "i-\(u)"
        }
    }
}

enum MarkdownParser {
    /// 解析结果缓存（按源文本）。`MarkdownText.body` 每次求值都会调用 `parse`，而列表重绘很频繁：
    /// 450 行真实会话离屏渲染实测 4.08s，其中大头就是重复解析同一段文字。文本不可变，缓存安全。
    nonisolated(unsafe) private static var cache: [String: [MdBlock]] = [:]  // 由下面那把 NSLock 保护
    nonisolated(unsafe) private static var order: [String] = []
    private static let cacheLimit = 800
    private static let lock = NSLock()

    static func parse(_ source: String) -> [MdBlock] {
        lock.lock()
        if let hit = cache[source] { lock.unlock(); return hit }
        lock.unlock()
        let parsed = parseUncached(source)
        lock.lock()
        if cache[source] == nil {
            cache[source] = parsed
            order.append(source)
            if order.count > cacheLimit {
                let drop = order.removeFirst()
                cache.removeValue(forKey: drop)
            }
        }
        lock.unlock()
        return parsed
    }

    private static func parseUncached(_ source: String) -> [MdBlock] {
        var blocks: [MdBlock] = []
        let lines = source.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
        var i = 0
        var paragraph: [String] = []

        func flushParagraph() {
            guard !paragraph.isEmpty else { return }
            // 多行段落用**空格**拼接（与 Android `Markdown.kt:flushPara` 同口径）：两端解析结构
            // 逐字段相等是 M-427 的强一致要求，旧的 `\n` 拼接会让同一段文本两端不同。
            let text = paragraph.joined(separator: " ")
            if let img = imageOnly(text) {
                blocks.append(.image(alt: img.0, url: img.1))
            } else {
                blocks.append(.paragraph(text))
            }
            paragraph = []
        }

        while i < lines.count {
            let raw = lines[i]
            let line = raw.trimmingCharacters(in: .whitespaces)
            let indent = (raw.count - raw.drop(while: { $0 == " " || $0 == "\t" }).count) / 2

            // 围栏代码：``` 或 ~~~，语言标注可缺省
            if let fence = fenceMarker(line) {
                flushParagraph()
                var body: [String] = []
                i += 1
                while i < lines.count, fenceMarker(lines[i].trimmingCharacters(in: .whitespaces)) == nil {
                    body.append(lines[i]); i += 1
                }
                if i < lines.count { i += 1 }  // 跳过收尾围栏
                blocks.append(.code(lang: fence, text: body.joined(separator: "\n")))
                continue
            }

            if line.isEmpty {
                flushParagraph(); i += 1; continue
            }

            if line == "---" || line == "***" || line == "___" {
                flushParagraph(); blocks.append(.rule); i += 1; continue
            }

            if let (level, text) = heading(line) {
                flushParagraph(); blocks.append(.heading(level: level, text: text)); i += 1; continue
            }

            if line.hasPrefix(">") {
                flushParagraph()
                var quoted: [String] = []
                while i < lines.count, lines[i].trimmingCharacters(in: .whitespaces).hasPrefix(">") {
                    quoted.append(lines[i].trimmingCharacters(in: .whitespaces).dropFirst().trimmingCharacters(in: .whitespaces))
                    i += 1
                }
                blocks.append(.quote(quoted.joined(separator: "\n")))
                continue
            }

            // 表格：当前行与下一行（分隔行）都以 | 为主
            if line.contains("|"), i + 1 < lines.count, isTableSeparator(lines[i + 1]) {
                flushParagraph()
                let header = splitRow(line)
                var rows: [[String]] = []
                i += 2
                while i < lines.count {
                    let row = lines[i].trimmingCharacters(in: .whitespaces)
                    guard row.contains("|"), !row.isEmpty else { break }
                    rows.append(splitRow(row)); i += 1
                }
                blocks.append(.table(header: header, rows: rows))
                continue
            }

            if let (number, text) = orderedItem(line) {
                flushParagraph(); blocks.append(.ordered(level: indent, number: number, text: text)); i += 1; continue
            }

            // 列表 run：连续 `- / * / +` 行。只要其中有一项是任务项，整段按任务列表出（普通条目补成
            // 未勾选），与 Android `Markdown.kt:parseMarkdown` 的「混合列表即任务列表」同口径 ——
            // 否则智能体写的 plan/progress 会被拆成两种块，还丢掉勾选态。
            if bulletItem(line) != nil {
                flushParagraph()
                var run: [(done: Bool?, level: Int, text: String)] = []
                var j = i
                while j < lines.count {
                    let rawLine = lines[j]
                    let listLine = rawLine.trimmingCharacters(in: .whitespaces)
                    let listIndent = (rawLine.count - rawLine.drop(while: { $0 == " " || $0 == "\t" }).count) / 2
                    if let (done, text) = taskItem(listLine) {
                        run.append((done, listIndent, text))
                    } else if let text = bulletItem(listLine) {
                        run.append((nil, listIndent, text))
                    } else {
                        break
                    }
                    j += 1
                }
                let hasTask = run.contains { $0.done != nil }
                if hasTask {
                    // 混合列表整体判为任务列表，且**普通条目排到勾选项之后** —— Android
                    // `Markdown.kt` 先把带复选框的收进 tasks、再把普通项补在后面，顺序必须逐字段
                    // 一致（M-427）。旧实现按行序交错，`task_mixed` 因此两端不同。
                    for item in run where item.done != nil {
                        blocks.append(.task(done: item.done!, text: item.text))
                    }
                    for item in run where item.done == nil {
                        blocks.append(.task(done: false, text: item.text))
                    }
                } else {
                    for item in run {
                        blocks.append(.bullet(level: item.level, text: item.text))
                    }
                }
                i = j
                continue
            }

            paragraph.append(line)
            i += 1
        }
        flushParagraph()
        return blocks
    }

    // MARK: - 小解析

    private static func fenceMarker(_ line: String) -> String? {
        for marker in ["```", "~~~"] where line.hasPrefix(marker) {
            return String(line.dropFirst(3)).trimmingCharacters(in: .whitespaces)
        }
        return nil
    }

    private static func heading(_ line: String) -> (Int, String)? {
        var level = 0
        for ch in line { if ch == "#" { level += 1 } else { break } }
        guard (1...6).contains(level) else { return nil }
        let rest = line.dropFirst(level).trimmingCharacters(in: .whitespaces)
        guard !rest.isEmpty else { return nil }
        return (level, rest)
    }

    private static func bulletItem(_ line: String) -> String? {
        for prefix in ["- ", "* ", "+ ", "• "] where line.hasPrefix(prefix) {
            return String(line.dropFirst(prefix.count))
        }
        return nil
    }

    /// `- [ ] todo` / `- [x] done`。必须在 `bulletItem` 之前判，否则任务项会先被当普通列表项。
    private static func taskItem(_ line: String) -> (Bool, String)? {
        for prefix in ["- ", "* ", "+ "] where line.hasPrefix(prefix) {
            let rest = String(line.dropFirst(prefix.count))
            guard rest.hasPrefix("["), rest.count >= 3 else { continue }
            let marker = rest[rest.index(rest.startIndex, offsetBy: 1)]
            let close = rest[rest.index(rest.startIndex, offsetBy: 2)]
            guard close == "]", marker == " " || marker == "x" || marker == "X" else { continue }
            let text = String(rest.dropFirst(3)).trimmingCharacters(in: .whitespaces)
            return (marker == "x" || marker == "X", text)
        }
        return nil
    }

    /// 整段恰好是一张 `![alt](url)` 才算图片；行内的图（句子中间）仍按文字保留，
    /// 不至于从正文里消失（与 Android `Markdown.kt` 的 `IMAGE_ONLY` 同口径）。
    private static func imageOnly(_ text: String) -> (String, String)? {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard t.hasPrefix("!["), t.hasSuffix(")"),
              let closeBracket = t.firstIndex(of: "]") else { return nil }
        let afterBracket = t.index(after: closeBracket)
        guard afterBracket < t.endIndex, t[afterBracket] == "(" else { return nil }
        let openParen = t.index(after: afterBracket)
        let closeParen = t.index(before: t.endIndex)
        guard openParen < closeParen else { return nil }
        let alt = String(t[t.index(t.startIndex, offsetBy: 2)..<closeBracket])
        let url = String(t[openParen..<closeParen])
        guard !url.isEmpty, !url.contains(" ") else { return nil }
        return (alt, url)
    }

    private static func orderedItem(_ line: String) -> (Int, String)? {
        guard let dot = line.firstIndex(of: "."), dot > line.startIndex else { return nil }
        let num = line[line.startIndex..<dot]
        guard !num.isEmpty, num.allSatisfy(\.isNumber), let n = Int(num) else { return nil }
        let after = line[line.index(after: dot)...]
        guard after.hasPrefix(" ") else { return nil }
        return (n, after.trimmingCharacters(in: .whitespaces))
    }

    private static func isTableSeparator(_ line: String) -> Bool {
        let t = line.trimmingCharacters(in: .whitespaces)
        guard t.contains("-"), t.contains("|") else { return false }
        return t.allSatisfy { $0 == "|" || $0 == "-" || $0 == ":" || $0 == " " }
    }

    private static func splitRow(_ line: String) -> [String] {
        var t = line.trimmingCharacters(in: .whitespaces)
        if t.hasPrefix("|") { t.removeFirst() }
        if t.hasSuffix("|") { t.removeLast() }
        return t.split(separator: "|", omittingEmptySubsequences: false)
            .map { $0.trimmingCharacters(in: .whitespaces) }
    }

    /// 列表行用的纯文本（会话列表预览用：一行、不带标记）。
    static func plain(_ source: String) -> String {
        parse(source).compactMap { block -> String? in
            switch block {
            case .heading(_, let t), .paragraph(let t), .quote(let t), .bullet(_, let t),
                 .ordered(_, _, let t), .task(_, let t):
                return stripInline(t)
            case .code(_, let t): return t
            case .table(let header, _): return header.joined(separator: " · ")
            case .image(let alt, _): return alt.isEmpty ? "image" : alt
            case .rule: return nil
            }
        }.joined(separator: " ").replacingOccurrences(of: "\n", with: " ")
    }

    static func stripInline(_ text: String) -> String {
        var out = text
        for token in ["**", "__", "`", "*", "_", "~~"] {
            out = out.replacingOccurrences(of: token, with: "")
        }
        // [标题](链接) → 标题
        while let open = out.firstIndex(of: "["), let mid = out[open...].firstIndex(of: "]"),
              mid < out.endIndex, out.index(after: mid) < out.endIndex,
              out[out.index(after: mid)] == "(",
              let close = out[out.index(after: mid)...].firstIndex(of: ")") {
            let label = out[out.index(after: open)..<mid]
            out.replaceSubrange(open...close, with: label)
        }
        return out
    }

    // MARK: - 行内裸 URL

    /// 悬在 URL 尾、但不属于 URL 的标点：半角按报告，全角是中文句尾，外加收尾括号/引号。
    private static let urlTrailing = CharacterSet(charactersIn: ".,;:!?)]}\"'。，、；：！？）】》")
    /// 裸 URL。只吃可打印 ASCII，所以 URL 后面紧跟的中文会停住匹配；尾部标点随后再剥。
    private static let bareURL = try! NSRegularExpression(pattern: "(?:https?://|www\\.)[\\x21-\\x7E]+")

    /// 把行内文本切成片段：URL 片段带 href，其余原样（反引号代码段整段照抄、不解析、不链接）。
    static func inlinePieces(_ text: String) -> [(text: String, href: String?)] {
        var pieces: [(text: String, href: String?)] = []
        let chars = Array(text)
        var i = 0
        var plain = ""
        func flushPlain() {
            guard !plain.isEmpty else { return }
            pieces.append(contentsOf: splitURLs(plain))
            plain = ""
        }
        while i < chars.count {
            if chars[i] == "`" {
                var j = i + 1
                while j < chars.count && chars[j] != "`" { j += 1 }
                if j < chars.count {
                    flushPlain()
                    pieces.append((text: String(chars[i...j]), href: nil))
                    i = j + 1
                    continue
                }
            }
            plain.append(chars[i]); i += 1
        }
        flushPlain()
        return pieces
    }

    private static func splitURLs(_ s: String) -> [(text: String, href: String?)] {
        let ns = s as NSString
        let matches = bareURL.matches(in: s, range: NSRange(location: 0, length: ns.length))
        guard !matches.isEmpty else { return [(text: s, href: nil)] }
        var out: [(text: String, href: String?)] = []
        var cursor = 0
        for m in matches {
            // `[标题](https://…)` / `![alt](https://…)` 里的 URL 已经由 Foundation 当链接处理，
            // 不能在 "(" 后拆开（否则链接会被切成字面 "[标题](" + URL）。
            if m.range.location >= 2,
               ns.substring(with: NSRange(location: m.range.location - 2, length: 2)) == "](" {
                continue
            }
            if m.range.location > cursor {
                out.append((text: ns.substring(with: NSRange(location: cursor, length: m.range.location - cursor)), href: nil))
            }
            let raw = ns.substring(with: m.range)
            let trimmed = raw.trimmingCharacters(in: urlTrailing)
            let trailing = String(raw.dropFirst(trimmed.count))
            let href = raw.hasPrefix("www.") ? "https://\(trimmed)" : trimmed
            out.append((text: trimmed, href: href))
            if !trailing.isEmpty { out.append((text: trailing, href: nil)) }
            cursor = m.range.location + m.range.length
        }
        if cursor < ns.length { out.append((text: ns.substring(from: cursor), href: nil)) }
        return out
    }
}

/// 行内 Markdown → AttributedString（粗体/斜体/行内码/链接/删除线）。
///
/// 裸 URL（`https://…` / `www.…`）先切成独立片段再各自解析：Foundation 的解析器不认裸 URL，
/// 智能体却最常这么写（与 Android `parseInline` 的 `BARE_URL` 同口径）。URL 片段设 `.link`，
/// 其余片段仍交给 Foundation 处理行内标记。
func mdInline(_ text: String) -> AttributedString {
    let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
    var result = AttributedString()
    for piece in MarkdownParser.inlinePieces(text) {
        if let href = piece.href, let url = URL(string: href) {
            var link = AttributedString(piece.text)
            link.link = url
            result += link
        } else if let parsed = try? AttributedString(markdown: piece.text, options: options) {
            result += parsed
        } else {
            result += AttributedString(piece.text)
        }
    }
    return result
}

/// 一个消息气泡的富文本正文。
struct MarkdownText: View {
    let source: String

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceXs - 2) {
            ForEach(MarkdownParser.parse(source)) { block in
                view(for: block)
            }
        }
    }

    @ViewBuilder
    private func view(for block: MdBlock) -> some View {
        switch block {
        case .heading(let level, let text):
            Text(mdInline(text))
                .font(.system(size: level <= 2 ? 17 : 15, weight: .semibold))
        case .paragraph(let text):
            Text(mdInline(text)).textSelection(.enabled)
        case .quote(let text):
            HStack(alignment: .top, spacing: Ux.spaceXs - 2) {
                Rectangle().fill(Color.secondary.opacity(0.35)).frame(width: Ux.hairline * 2)
                Text(mdInline(text)).foregroundStyle(.secondary)
            }
        case .bullet(let level, let text):
            HStack(alignment: .firstTextBaseline, spacing: Ux.spaceXs - 2) {
                // 用 SF Symbol 而不是 "•" 字符：图标统一走符号集，字号/粗细跟着系统走。
                Image(systemName: "circle.fill")
                    .font(.system(size: 3.5))
                    .foregroundStyle(.secondary)
                Text(mdInline(text)).textSelection(.enabled)
            }
            .padding(.leading, CGFloat(min(level, 3)) * Ux.spaceSm)
        case .ordered(let level, let number, let text):
            HStack(alignment: .firstTextBaseline, spacing: Ux.spaceXs - 2) {
                Text("\(number).").foregroundStyle(.secondary).monospacedDigit()
                Text(mdInline(text)).textSelection(.enabled)
            }
            .padding(.leading, CGFloat(min(level, 3)) * Ux.spaceSm)
        case .task(let done, let text):
            HStack(alignment: .firstTextBaseline, spacing: Ux.spaceXs - 2) {
                // 复选框也走 SF Symbol：勾选态实心、未选态空心，字色用次色区分已完成。
                Image(systemName: done ? "checkmark.square.fill" : "square")
                    .font(.system(size: 11))
                    .foregroundStyle(done ? Color.secondary : Color.primary)
                Text(mdInline(text))
                    .textSelection(.enabled)
                    .foregroundStyle(done ? Color.secondary : Color.primary)
            }
        case .code(let lang, let text):
            CodeBlock(text: text, lang: lang)
        case .table(let header, let rows):
            TableBlock(header: header, rows: rows)
        case .image(let alt, let url):
            ImageBlock(alt: alt, url: url)
        case .rule:
            Divider()
        }
    }
}

private struct CodeBlock: View {
    let text: String
    let lang: String

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            HStack(spacing: Ux.spaceXs - 2) {
                Text(lang.isEmpty ? "code" : lang).font(.caption2).foregroundStyle(.secondary)
                Spacer()
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(text, forType: .string)
                } label: { Image(systemName: "doc.on.doc").font(.caption2) }
                    .buttonStyle(.plain)
                    .help("复制")
            }
            ScrollView(.horizontal, showsIndicators: false) {
                Text(text)
                    .font(.system(size: 12, design: .monospaced))
                    .textSelection(.enabled)
            }
        }
        .padding(Ux.spaceXs)
        .background(Color.black.opacity(0.18))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
    }
}

/// 表格列宽：与 Android `MarkdownUi.kt` 的 `tableColumnWidths`/`cellUnits` 同口径 ——
/// 每列宽度 = **全表**（表头 + 所有行）该列最长单元格的“字宽单位”（CJK 记 2 单位）× 6.2，
/// 钳位 56…260。表头与每一行共用同一组列宽，列才会对齐。
///
/// 此前 `TableBlock.row` 每行各自 `HStack` + 写死 `minWidth: 60`：宽度逐行独立算，长单元格
/// 所在行把该列撑宽、其余行不跟，列因此参差（M-426）。这里把列宽算法单独拎出来，既能被
/// 整表算一次，也能被单测直接断言（`MarkdownTests`）。
enum MdTableLayout {
    static let minWidth: CGFloat = 56
    static let maxWidth: CGFloat = 260
    static let unitWidth: CGFloat = 6.2

    /// 列数 = 表头与所有行里最宽的一行。行/表头不齐时按最宽补齐（缺格算空）。
    static func columnCount(header: [String], rows: [[String]]) -> Int {
        max(header.count, rows.map(\.count).max() ?? 0)
    }

    /// 单元格字宽单位：码位 `> 0x2E80`（CJK 等全角）记 2，其余记 1。
    /// 用 `utf16` 迭代，与 Android 的 `Char.code`（UTF-16 码元）逐字符同口径。
    static func cellUnits(_ cell: String) -> Int {
        var units = 0
        for unit in cell.utf16 { units += unit > 0x2E80 ? 2 : 1 }
        return units
    }

    /// 每列取全表最长单元格的单位数（列宽的唯一输入；两端并排读的就是它）。
    static func columnUnits(header: [String], rows: [[String]]) -> [Int] {
        let columns = columnCount(header: header, rows: rows)
        guard columns > 0 else { return [] }
        var widest = [Int](repeating: 1, count: columns)
        for cells in [header] + rows {
            for c in 0..<columns {
                let units = c < cells.count ? cellUnits(cells[c]) : 0
                if units > widest[c] { widest[c] = units }
            }
        }
        return widest
    }

    /// 单位数 → 点宽，钳位 56…260（与 Android `coerceIn(56.dp, 260.dp)` 同值）。
    static func columnWidths(header: [String], rows: [[String]]) -> [CGFloat] {
        columnUnits(header: header, rows: rows)
            .map { min(max(CGFloat($0) * unitWidth, minWidth), maxWidth) }
    }

    /// 列内尾部间隔（与 `TableBlock.row` 的 `.padding(.trailing:` 同值）：列宽 = 内容宽 + 本间隔。
    static let cellGap: CGFloat = Ux.spaceXs - 2
    /// 表格正文字号（与 `TableBlock.row` 的 `.font(.system(size:` 同值），量宽与渲染共用。
    static let cellFontSize: CGFloat = 12

    /// 每列的**显示宽度下限**：全表（表头 + 所有行）该列最长单元格按真实字体量出的宽 + `cellGap`。
    ///
    /// `cellUnits × 6.2` 会**低估拉丁**（`info@example.com` 估 99.2 / 实量 106.9；大写与 `m/W`
    /// 更甚：`WWWWWWWWWWWWWWWW` 估 99.2 / 实量 185.8）。只给估算宽时，单元格会被折成两行 —— 正是
    /// owner 报的「列内换行」。这里以**实量显示宽**作下限（即 owner 说的「按最宽单元格的显示宽度
    /// 换算」），使列宽足够单行放下内容。**不改** `columnWidths`（units×6.2 钳 56…260）——那是三端
    /// 并排读数（`widthStrings`）的契约值；本函数只在其上加"不换行"下限。
    static func displayWidths(header: [String], rows: [[String]]) -> [CGFloat] {
        let columns = columnCount(header: header, rows: rows)
        guard columns > 0 else { return [] }
        var widths = columnWidths(header: header, rows: rows)
        for c in 0..<columns {
            for (r, cells) in ([header] + rows).enumerated() where c < cells.count {
                let weight: NSFont.Weight = r == 0 ? .semibold : .regular
                let text = MarkdownParser.stripInline(cells[c])
                let need = ceil(TextMeasure.width(text, size: cellFontSize, weight: weight)) + cellGap
                if need > widths[c] { widths[c] = need }
            }
        }
        return widths
    }

    /// 渲染列宽（M-437）：以 `displayWidths`（估算与实量取大 → 单行放得下）为基准，
    /// 当总宽 **小于** 可用宽度时，把余量（available − total）**按各列比例**分下去，
    /// 使总宽恰好 = 可用宽度 —— 内容短的列也随之变宽（owner 2026-11-25 报「不占满气泡」）。
    /// 总宽 ≥ 可用宽度时原样返回（内容放不下 → 整表超出，交给外层横向滚动，与 Android
    /// 「横向滚动容器 + 每列固定宽」同口径）。**不改** `columnWidths` 本身：那是两端并排读数的契约。
    static func fittedWidths(header: [String], rows: [[String]], availableWidth: CGFloat) -> [CGFloat] {
        let base = displayWidths(header: header, rows: rows)
        let total = gridWidth(base)
        guard total > 0, availableWidth > total else { return base }
        let extra = availableWidth - total
        return base.map { $0 + extra * ($0 / total) }
    }

    /// 列宽的一位小数字符串（如 "56.0"/"68.2"/"260.0"）—— 夹具逐列并排读数用，三端同值。
    static func widthStrings(header: [String], rows: [[String]]) -> [String] {
        columnWidths(header: header, rows: rows).map { String(format: "%.1f", $0) }
    }

    /// 各列起点 x（列宽的累计和）：第 c 列从 `origins[c]` 起、占 `widths[c]` 宽。
    static func columnOrigins(_ widths: [CGFloat]) -> [CGFloat] {
        var x: CGFloat = 0
        return widths.map { let v = x; x += $0; return v }
    }

    /// 表头 + 每一行的列起点。整表共享列宽 → 所有行的起点**完全一致**（判据本体）。
    /// 旧实现逐行各算，这里会随行变化 —— 正是 owner 报的列参差。
    static func rowOrigins(header: [String], rows: [[String]]) -> [[CGFloat]] {
        let origins = columnOrigins(columnWidths(header: header, rows: rows))
        return Array(repeating: origins, count: rows.count + 1)
    }

    /// 整表宽度（各列宽之和）= 横向滚动内容的宽度。列多/列宽时超出气泡，交给 ScrollView。
    static func gridWidth(_ widths: [CGFloat]) -> CGFloat { widths.reduce(0, +) }
}

/// 表格：整表宽按**可用宽度**分配（M-437）。基准列宽取 `displayWidths`（估算与实量显示宽取大 →
/// 单行放得下）；总宽 < 气泡内容宽时余量按各列比例分下去（`fittedWidths`），整表恰好占满气泡 ——
/// 短列也变宽，不再被压窄换行；总宽 ≥ 可用宽度时保持基准宽、由外层 `ScrollView(.horizontal)`
/// 承载（与 Android 同口径）。列宽整表算一次，所有行共用。
private struct TableBlock: View {
    let header: [String]
    let rows: [[String]]
    /// 气泡给这张表的内容宽（由背景 GeometryReader 测得）。0 = 尚未测到 → 先按自然宽渲染，
    /// 测到后按可用宽填满。ScrollView 自身填满父级所给宽度，故这里量到的是可用宽度、与内容无关。
    @State private var available: CGFloat = 0

    private let pad = Ux.spaceXs - 2

    var body: some View {
        let widths = MdTableLayout.fittedWidths(
            header: header, rows: rows, availableWidth: max(available - 2 * pad, 0))
        let columns = widths.count
        ScrollView(.horizontal, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 0) {
                row(header, widths: widths, columns: columns, bold: true)
                Divider()
                ForEach(Array(rows.enumerated()), id: \.offset) { idx, r in
                    row(r, widths: widths, columns: columns, bold: false)
                    if idx < rows.count - 1 { Divider().opacity(0.3) }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(pad)
        .background(GeometryReader { geo in
            Color.clear
                .onAppear { available = geo.size.width }
                .onChange(of: geo.size.width) { _, w in available = w }
        })
        .background(Color.secondary.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusField))
    }

    /// 一行单元格。所有行**共用**同一组 `widths`（整表算一次），每格给固定列宽 →
    /// 表头与各行的同一列落在同一 x 上。尾部 6pt 间隔在列宽**之内**（`padding` 先于 `frame`，
    /// 与 Android `.width(w).padding(end = 6.dp)` 同口径：总宽 = w，内容宽 = w − 6）。
    ///
    /// 单元格加 `.fixedSize(horizontal: true)`（M-437）：列宽已由 `displayWidths` 保证放得下，
    /// 这一步再钉死"绝不换行"（只给固定列宽时，`device_list` 这类自然宽略超「列宽 − 6」的单元格，
    /// 尤其加粗表头，会被 SwiftUI 折成两行 —— 就是 owner 报的「单元格列内换行」）。宽表（列宽
    /// 取显示宽下限、整表超出）里也一样保证单行。
    private func row(_ cells: [String], widths: [CGFloat], columns: Int, bold: Bool) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(Array(0..<columns), id: \.self) { c in
                Text(mdInline(c < cells.count ? cells[c] : ""))
                    .font(.system(size: MdTableLayout.cellFontSize, weight: bold ? .semibold : .regular))
                    .fixedSize(horizontal: true, vertical: false)
                    .padding(.trailing, MdTableLayout.cellGap)
                    .frame(width: widths[c], alignment: .leading)
            }
        }
        .padding(.vertical, Ux.space2xs)
    }
}

/// 整段图片：不做网络加载（Markdown 里的图 URL 不保证可缓存、也没有 media id 可挂本地缓存），
/// 落成一行可点开的图片条 —— 构件被识别（不再打印字面的 `![alt](url)`），alt 保留，点开看原图。
private struct ImageBlock: View {
    let alt: String
    let url: String

    var body: some View {
        Button {
            if let u = URL(string: url) { NSWorkspace.shared.open(u) }
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: Ux.spaceXs - 2) {
                Image(systemName: "photo")
                Text(alt.isEmpty ? url : alt).lineLimit(1)
            }
            .font(.caption)
        }
        .buttonStyle(.plain)
        .help(url)
    }
}
