import XCTest
import SwiftUI
import AppKit
@testable import HermesLink

/// Markdown 解析的门禁用例。都是本机可跑、不依赖网关的纯函数。
final class MarkdownTests: XCTestCase {
    func testHeadingCodeQuote() {
        let blocks = MarkdownParser.parse("""
        ## 标题
        正文一段。

        ```swift
        let x = 1
        ```
        > 引用
        """)
        XCTAssertEqual(blocks.count, 4)
        if case .heading(let level, let text) = blocks[0] {
            XCTAssertEqual(level, 2); XCTAssertEqual(text, "标题")
        } else { XCTFail("第一条应为标题") }
        if case .code(let lang, let body) = blocks[2] {
            XCTAssertEqual(lang, "swift"); XCTAssertEqual(body, "let x = 1")
        } else { XCTFail("第三条应为代码块") }
    }

    func testTable() {
        let blocks = MarkdownParser.parse("""
        | 项 | 值 |
        |---|---|
        | a | 1 |
        | b | 2 |
        """)
        guard case .table(let header, let rows)? = blocks.first else { return XCTFail("应解析为表格") }
        XCTAssertEqual(header, ["项", "值"])
        XCTAssertEqual(rows.count, 2)
        XCTAssertEqual(rows[1], ["b", "2"])
    }

    func testListAndRule() {
        let blocks = MarkdownParser.parse("""
        - 一
        - 二

        ---
        """)
        XCTAssertEqual(blocks.count, 3)
        if case .bullet(_, let t) = blocks[1] { XCTAssertEqual(t, "二") } else { XCTFail() }
        if case .rule = blocks[2] {} else { XCTFail("最后应为分隔线") }
    }

    /// 会话列表预览：不能把 ** 之类的标记原样显示出来。
    func testPlainStripsMarkers() {
        let plain = MarkdownParser.plain("**发货**：`order/123` 已出库 [详情](https://x.y)")
        XCTAssertFalse(plain.contains("**"))
        XCTAssertFalse(plain.contains("`"))
        XCTAssertFalse(plain.contains("]("))
        XCTAssertTrue(plain.contains("发货"))
        XCTAssertTrue(plain.contains("详情"))
    }

    /// 表格里出现半个围栏、空行、纯空格行时不能崩（真实消息里都出现过）。
    func testRobustAgainstJunk() {
        _ = MarkdownParser.parse("```\n未闭合的代码块")
        _ = MarkdownParser.parse("| 只有一个竖线")
        _ = MarkdownParser.parse("\n\n   \n")
        _ = MarkdownParser.parse("")
    }

    // MARK: - 表格列宽（整表共享，与 Android 同口径，M-426）

    /// 每列宽度由**全表**（表头 + 所有行）该列最长单元格决定，不是逐行各算各的。
    /// 回归点：旧实现 `TableBlock.row` 每行各自 `HStack` + 写死 `minWidth: 60`，长单元格
    /// 所在行把该列撑宽、其余行不跟 → 列参差。这里断言"一个答案"来自全表最长值。
    func testTableColumnWidthsAreSharedAcrossTheWholeTable() {
        let header = ["a", "b"]
        let rows = [
            ["x", "1"],
            ["y", "2"],
            ["a-very-long-cell-value", "3"],   // 第一列的最长值在第 3 行，不在表头/首行
        ]
        let widths = MdTableLayout.columnWidths(header: header, rows: rows)
        XCTAssertEqual(widths.count, 2)
        XCTAssertEqual(widths[0],
                       CGFloat(MdTableLayout.cellUnits("a-very-long-cell-value")) * MdTableLayout.unitWidth,
                       accuracy: 0.001,
                       "第一列宽度须由全表最长单元格决定（旧实现逐行各算 → 参差）")
        // 第二列全都很短 → 落到下限 56（旧实现写死 60，口径不同）。
        XCTAssertEqual(widths[1], MdTableLayout.minWidth)
    }

    /// CJK 记 2 单位：与 Android `cellUnits` 的 `ch.code > 0x2E80` 同口径。
    func testTableColumnUnitsCountCJKAsTwo() {
        XCTAssertEqual(MdTableLayout.cellUnits("abc"), 3)
        XCTAssertEqual(MdTableLayout.cellUnits("指标"), 4)
        XCTAssertEqual(MdTableLayout.cellUnits("a指b"), 4)
        XCTAssertEqual(MdTableLayout.cellUnits(""), 0)
    }

    /// 钳位 56…260（与 Android `coerceIn(56.dp, 260.dp)` 同值）。
    func testTableColumnWidthsClampTo56Through260() {
        XCTAssertEqual(MdTableLayout.columnWidths(header: ["a"], rows: []), [56])
        XCTAssertEqual(MdTableLayout.columnWidths(header: [String(repeating: "x", count: 50)], rows: []), [260])
    }

    /// 两端并排读数：同一张表在 mac 上算出的"每列单位数 / 宽度"必须与 Android 公式
    /// （MarkdownUi.kt:311-332）逐列一致。读数打进日志，便于与 Android 侧对照。
    func testTableColumnReadingsMatchAndroidFormula() {
        let header = ["指标", "真源"]
        let rows = [
            ["请求数", "device_list"],
            ["错误率", "0.0%"],
        ]
        let units = MdTableLayout.columnUnits(header: header, rows: rows)
        let widths = MdTableLayout.columnWidths(header: header, rows: rows)
        print("table_column_units=\(units) widths=\(widths.map { Int($0) })")
        // 口径等价：widths == clamp(units × 6.2, 56, 260)。
        XCTAssertEqual(widths, units.map { min(max(CGFloat($0) * 6.2, 56), 260) })
        // 逐列单位数（口径以 Android cellUnits 为准）：指标/请求数/错误率 = 4/6/6 → 6；
        // 真源 = 4，device_list = 11，0.0% = 4 → 11。
        XCTAssertEqual(units, [6, 11])
    }

    /// **判据本体（M-426）**：同一列在所有行（含表头）里的起始 x 必须相同。
    /// 用 owner 报的混排表（CJK + latin）：旧实现逐行各算列宽，同一列的 x 随行变化 → 这条红。
    func testColumnsLandOnSameXAcrossRowsForMixedText() {
        let header = ["指标", "note"]
        let rows = [
            ["请求数很长很长", "requests"],   // 第 0 列在这一行最宽（> 60pt，旧实现只撑开这一行）
            ["qps", "吞吐量"],                // 第 0 列 latin（窄）
            ["延迟 ms", "latency"],
        ]
        let origins = MdTableLayout.rowOrigins(header: header, rows: rows)
        XCTAssertEqual(origins.count, rows.count + 1, "表头 + 每行一条列起点")
        XCTAssertEqual(origins[0].first ?? -1, 0, "第 0 列从 x=0 起")
        for (i, o) in origins.enumerated() {
            XCTAssertEqual(o, origins[0], "第 \(i) 行的列起点与表头不同 → 列对不齐")
        }
    }

    /// 反例夹具：证明"逐行各自算宽"就会参差（旧实现）——不是随便挑的表能红。
    func testMixedTextTableIsRaggedWhenEachRowSizesItsOwnColumns() {
        // 旧实现：每行只看本行格子（写死下限 60），列宽随行变化。
        func legacyOrigins(_ cells: [String]) -> [CGFloat] {
            var x: CGFloat = 0
            return cells.map { c in
                let w = max(60, CGFloat(MdTableLayout.cellUnits(c)) * MdTableLayout.unitWidth)
                let v = x
                x += w
                return v
            }
        }
        let header = ["指标", "note"]
        let rows = [["请求数很长很长", "requests"], ["qps", "吞吐量"]]
        XCTAssertNotEqual(legacyOrigins(header), legacyOrigins(rows[0]),
                          "夹具必须能复现缺陷：含长单元格的那一行把第 0 列撑开 → 与表头起点不同")
        XCTAssertNotEqual(legacyOrigins(rows[0]), legacyOrigins(rows[1]),
                          "同一列在不同行里起点不同 = owner 报的列参差")
    }

    /// 宽表：列宽整表共享后，整表宽度 = 各列宽之和；列多/列宽时超出单列上限 → 交给横向滚动
    /// （不挤压气泡、不截断）。这条锁住"宽表保持可滚动"的完成定义 3。
    func testWideTableKeepsItsWidthForHorizontalScrolling() {
        let header = ["k1", "k2", "k3", "k4"]
        let rows = [[String(repeating: "很宽的一列", count: 3), "b", "c", "d"]]
        let widths = MdTableLayout.columnWidths(header: header, rows: rows)
        XCTAssertEqual(widths.count, 4, "列数 = 表头/行的最大列数")
        XCTAssertEqual(MdTableLayout.gridWidth(widths), widths.reduce(0, +),
                       "整表宽 = 各列宽之和")
        XCTAssertGreaterThan(MdTableLayout.gridWidth(widths), MdTableLayout.maxWidth,
                             "宽表总宽应超过单列上限，由 ScrollView(.horizontal) 承载")
    }

    // MARK: - 表格占满气泡宽度 + 单元格不换行（M-437）

    /// **判据本体（M-437）**：表格总宽 = 气泡可用宽度，且每个单元格按分配到的列宽渲染**不换行**。
    /// owner 2026-11-25 报：M-426 修好列对齐后，整表没有占满气泡（总宽 < 可用宽度），单元格在列内换行。
    /// 旧实现（只取自然宽、不分配余量）在这里红：总宽停在自然宽 124.2 ≠ 320；接入 `fittedWidths`
    /// 后总宽恰好 320，且各列更宽、单元格一行显示。
    func testFittedTableWidthsFillBubbleAndDoNotWrapCells() {
        let header = ["指标", "真源"]
        let rows = [["请求数", "device_list"], ["错误率", "0.0%"]]
        let available: CGFloat = 320
        let natural = MdTableLayout.columnWidths(header: header, rows: rows)
        let fitted = MdTableLayout.fittedWidths(header: header, rows: rows, availableWidth: available)
        print("table_fit units=\(MdTableLayout.columnUnits(header: header, rows: rows)) "
              + "natural=\(natural) fitted=\(fitted) total=\(MdTableLayout.gridWidth(fitted)) "
              + "available=\(available)")

        // 夹具前提：自然总宽确实 < 可用宽度（否则量不出"没占满"）。
        XCTAssertLessThan(MdTableLayout.gridWidth(natural), available,
                          "夹具前提：自然总宽应小于可用宽度")

        // ① 表格总宽 = 可用宽度（不再留余量）。
        XCTAssertEqual(MdTableLayout.gridWidth(fitted), available, accuracy: 0.5,
                       "表格总宽必须等于气泡可用宽度")

        // ② 余量只增不减：每列不小于自然宽 → 内容不会被压窄。
        for (c, n) in natural.enumerated() {
            XCTAssertGreaterThanOrEqual(fitted[c], n - 0.001, "第 \(c) 列被压到比自然宽还窄")
        }

        // ③ 单元格不换行：按分配到的列宽渲染，高度 = 单行高度。
        let one = measuredTextHeight("Ag", width: 500)
        XCTAssertGreaterThan(one, 0)
        let contentPad = Ux.spaceXs - 2
        for (c, w) in fitted.enumerated() {
            for cells in [header] + rows where c < cells.count {
                let h = measuredTextHeight(cells[c], width: w - contentPad)
                XCTAssertEqual(h, one, accuracy: 0.5,
                               "「\(cells[c])」在列宽 \(w) 下换行（应一行显示）")
            }
        }
    }

    /// 宽表（基准总宽 ≥ 可用宽度）不缩放：列多/列宽时总宽**不缩**，超出交给横向滚动
    /// （与 Android「横向滚动容器 + 每列固定宽」同口径）。
    func testFittedTableWidthsKeepBaseWidthWhenTableOverflows() {
        let header = ["k1", "k2", "k3", "k4"]
        let rows = [[String(repeating: "很宽的一列", count: 3), "b", "c", "d"]]
        let base = MdTableLayout.displayWidths(header: header, rows: rows)
        let natural = MdTableLayout.columnWidths(header: header, rows: rows)
        let fitted = MdTableLayout.fittedWidths(header: header, rows: rows, availableWidth: 100)
        XCTAssertEqual(fitted, base, "基准总宽 ≥ 可用宽度时不做任何缩放（超出 = 横向滚动）")
        XCTAssertGreaterThanOrEqual(MdTableLayout.gridWidth(fitted), 100)
        for (c, n) in natural.enumerated() {
            XCTAssertGreaterThanOrEqual(fitted[c], n - 0.001, "第 \(c) 列不小于估算宽下限")
        }
    }

    /// 拉丁单元格被 `cellUnits × 6.2` 低估：`displayWidths` 以**实量显示宽 + 列内间隔**为下限，
    /// 保证列宽放得下（估算口径不变，只补"不换行"下限）。`info@example.com` 估 99.2 / 实量 106.9。
    func testDisplayWidthsFloorAtMeasuredLatinWidth() {
        let header = ["path"]
        let rows = [["info@example.com"]]
        let est = MdTableLayout.columnWidths(header: header, rows: rows)
        let disp = MdTableLayout.displayWidths(header: header, rows: rows)
        let measured = ceil(TextMeasure.width("info@example.com", size: MdTableLayout.cellFontSize))
            + MdTableLayout.cellGap
        print("table_display est=\(est) disp=\(disp) measured=\(measured)")
        XCTAssertGreaterThanOrEqual(disp[0], est[0] - 0.001, "下限只增不减：不小于估算宽")
        XCTAssertGreaterThanOrEqual(disp[0], measured - 0.001, "下限 ≥ 实量显示宽 + 列内间隔")
    }

    /// 反例夹具：证明"不分配余量"（旧实现）就会留白 —— 总宽停在自然宽，离可用宽度差一大截。
    func testLegacyNaturalWidthLeavesTheBubbleUnfilled() {
        let header = ["指标", "真源"]
        let rows = [["请求数", "device_list"], ["错误率", "0.0%"]]
        let legacyTotal = MdTableLayout.gridWidth(MdTableLayout.columnWidths(header: header, rows: rows))
        XCTAssertLessThan(legacyTotal, 320,
                          "旧实现（只取自然宽）总宽 < 可用宽度 = owner 报的『不占满气泡』")
    }

    /// **判据本体②（M-437）：单元格不换行 —— 宽表（列宽保持自然宽）也是。**
    /// 容器 124pt → 表格可用宽 112 < 自然总宽 124.2 → 列宽不放大，保持自然宽；加粗 `device_list`
    /// 自然宽 63.7 > 该列内容宽 62.2 —— 旧实现（只给固定列宽、无 `.fixedSize`）会折成两行，整表
    /// 变高（这条红）；`.fixedSize(horizontal:)` 后与短表同高（单行）。量的是产品渲染器本身。
    func testTableCellsNeverWrapEvenWhenTableOverflows() {
        func renderedHeight(_ md: String) -> CGFloat {
            let host = NSHostingView(rootView: MarkdownText(source: md))
            host.frame = NSRect(x: 0, y: 0, width: 124, height: 0)
            host.layoutSubtreeIfNeeded()
            return host.fittingSize.height
        }
        let short = renderedHeight("| 指标 | note |\n| --- | --- |\n| a | b |")
        let boldLong = renderedHeight("| 指标 | device_list |\n| --- | --- |\n| a | b |")
        print("table_nowrap short=\(short) boldLong=\(boldLong)")
        XCTAssertGreaterThan(short, 0)
        XCTAssertEqual(boldLong, short, accuracy: 0.5,
                       "加粗长单元格在自然列宽内被折行（应单行，超出交给横向滚动）")
    }

    /// **渲染级取证（M-437）**：把带表格的 `MarkdownText` 放进固定 320pt 宽的容器，表格横向滚动
    /// 内容宽必须 = 容器宽 − 表格自身内边距（= 占满气泡内容宽）。旧实现里内容宽停在自然宽 124.2。
    func testRenderedTableFillsAvailableWidth() {
        let source = "| 指标 | 真源 |\n| --- | --- |\n| 请求数 | device_list |\n| 错误率 | 0.0% |"
        let container: CGFloat = 320
        let pad = Ux.spaceXs - 2
        let host = NSHostingView(rootView: MarkdownText(source: source))
        host.frame = NSRect(x: 0, y: 0, width: container, height: 200)
        let window = NSWindow(contentRect: host.frame, styleMask: [.borderless],
                              backing: .buffered, defer: false)
        window.contentView = host
        window.layoutIfNeeded()
        host.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        host.layoutSubtreeIfNeeded()
        let contentWidth = firstScrollContentWidth(host) ?? -1
        let available = container - 2 * pad
        print("table_render content=\(contentWidth) available=\(available)")
        XCTAssertEqual(contentWidth, available, accuracy: 1.0,
                       "表格内容宽应等于气泡可用宽度（不再停在自然宽）")
    }

    /// 找第一个 `NSScrollView`（表格的横向滚动容器）的内容宽 —— 渲染级读数。
    private func firstScrollContentWidth(_ v: NSView) -> CGFloat? {
        if let sv = v as? NSScrollView, let doc = sv.documentView { return doc.frame.width }
        for s in v.subviews { if let w = firstScrollContentWidth(s) { return w } }
        return nil
    }

    /// SwiftUI `Text` 在固定宽下列出的实际高度（换行即变高）。用与 `TableBlock` 同一支字体/行内解析，
    /// 量的是渲染器真会换不换行，而不是"看起来应该"。无需窗口（NSHostingView.fittingSize 自足）。
    private func measuredTextHeight(_ text: String, width: CGFloat) -> CGFloat {
        let host = NSHostingView(rootView:
            Text(mdInline(text))
                .font(.system(size: 12))
                .frame(width: width, alignment: .leading))
        host.frame = NSRect(x: 0, y: 0, width: width, height: 0)
        host.layoutSubtreeIfNeeded()
        return host.fittingSize.height
    }

    // MARK: - 构件夹具（与 Android / 网关同清单，强一致 M-427）

    /// 同一份 `tools/markdown_fixtures/constructs.json` 喂 mac 渲染器：把解析结果归一化后与
    /// `expect.parse`（blocks + 行内 spans + 表格列宽）**逐字段**比对，`firstDivergence` 点名
    /// 首个分歧点。三端各自等于同一份期望 ⇒ 三端彼此相等。夹具是三方共用的单一真源。
    func testMarkdownConstructFixture() throws {
        let url = repoRoot.appendingPathComponent("tools/markdown_fixtures/constructs.json")
        let data = try Data(contentsOf: url)
        let root = try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
        let constructs = root["constructs"] as? [[String: Any]] ?? []
        XCTAssertGreaterThanOrEqual(constructs.count, 10, "构件夹具条数不足：只跑了 \(constructs.count) 条")

        var failures: [String] = []
        for c in constructs {
            let id = c["id"] as? String ?? "?"
            let kind = c["kind"] as? String ?? ""
            let input = c["input"] as? String ?? ""
            let want = (c["expect"] as? [String: Any])?["parse"] as? [String: Any] ?? [:]
            let before = failures.count
            let gotBlocks = structureBlocks(input)
            if let div = firstDivergence(want["blocks"], gotBlocks, "blocks") {
                failures.append("\(id) — \(div)")
            }
            if kind == "inline", let div = firstDivergence(want["spans"], structureSpans(input), "spans") {
                failures.append("\(id) — \(div)")
            }
            print("构件 \(id) \(failures.count == before ? "✓" : "✗")")
            // 列宽读数（M-427）：把每张表的 units 与 widths 逐列打出来，供三端并排比对。
            if let blocks = gotBlocks as? [[String: Any]],
               let table = blocks.first(where: { $0["type"] as? String == "table" }) {
                let units = table["column_units"] as? [Int] ?? []
                let widths = table["column_widths"] as? [String] ?? []
                print("列宽 \(id) units=\(units) widths=\(widths)")
            }
        }
        XCTAssertTrue(failures.isEmpty, "Markdown 构件未强一致：\n" + failures.joined(separator: "\n"))
    }

    /// 解析结果归一化：连续同类列表项合并成一个块（Android parseMarkdown 的形态即真源）。
    private func structureBlocks(_ source: String) -> Any {
        let blocks = MarkdownParser.parse(source)
        var out: [[String: Any]] = []
        var i = 0
        while i < blocks.count {
            switch blocks[i] {
            case .bullet(_, let text):
                var items: [String] = [text]; i += 1
                while i < blocks.count, case .bullet(_, let t) = blocks[i] { items.append(t); i += 1 }
                out.append(["type": "bullet", "items": items])
            case .ordered(_, _, let text):
                var items: [String] = [text]; i += 1
                while i < blocks.count, case .ordered(_, _, let t) = blocks[i] { items.append(t); i += 1 }
                out.append(["type": "ordered", "items": items])
            case .task(let done, let text):
                var items: [[String: Any]] = [["text": text, "done": done]]; i += 1
                while i < blocks.count, case .task(let d, let t) = blocks[i] {
                    items.append(["text": t, "done": d]); i += 1
                }
                out.append(["type": "task", "items": items])
            default:
                out.append(serializeBlock(blocks[i])); i += 1
            }
        }
        return out
    }

    private func serializeBlock(_ b: MdBlock) -> [String: Any] {
        switch b {
        case .heading(let level, let text): return ["type": "heading", "level": level, "text": text]
        case .paragraph(let text): return ["type": "paragraph", "text": text]
        case .quote(let text): return ["type": "quote", "text": text]
        case .code(let lang, let text): return ["type": "code", "lang": lang, "text": text]
        case .table(let header, let rows):
            return [
                "type": "table", "header": header, "rows": rows,
                "column_units": MdTableLayout.columnUnits(header: header, rows: rows),
                "column_widths": MdTableLayout.widthStrings(header: header, rows: rows),
            ]
        case .image(let alt, let url): return ["type": "image", "alt": alt, "url": url]
        case .rule: return ["type": "rule"]
        case .bullet(_, let t): return ["type": "bullet", "items": [t]]
        case .ordered(_, _, let t): return ["type": "ordered", "items": [t]]
        case .task(let done, let text): return ["type": "task", "items": [["text": text, "done": done]]]
        }
    }

    /// 行内 run：从 mdInline 的 AttributedString run 读出文本与样式（顺序敏感，逐条比对）。
    private func structureSpans(_ source: String) -> Any {
        let attr = mdInline(source)
        var out: [[String: Any]] = []
        for run in attr.runs {
            let intent = run.inlinePresentationIntent ?? []
            var styles: [String] = []
            if intent.contains(.stronglyEmphasized) { styles.append("bold") }
            if intent.contains(.emphasized) { styles.append("italic") }
            if intent.contains(.code) { styles.append("code") }
            if intent.contains(.strikethrough) { styles.append("strike") }
            var o: [String: Any] = ["text": String(attr[run.range].characters), "styles": styles]
            if let link = run.link?.absoluteString { o["link"] = link }
            out.append(o)
        }
        return out
    }

    // MARK: - 任务列表 / 图片 / 裸 URL（与 Android 清单对齐）

    func testTaskListBecomesCheckboxes() {
        let blocks = MarkdownParser.parse("- [x] 读代码\n- [ ] 改代码\n- 普通条目")
        XCTAssertEqual(blocks.count, 3)
        if case .task(let done, let text) = blocks[0] {
            XCTAssertTrue(done); XCTAssertEqual(text, "读代码")
        } else { XCTFail("第一条应为已完成任务") }
        if case .task(let done, let text) = blocks[1] {
            XCTAssertFalse(done); XCTAssertEqual(text, "改代码")
        } else { XCTFail("第二条应为未完成任务") }
        // 任务列表里的普通条目按未勾选任务处理，不会被拆成第二个块（与 Android 同口径）。
        if case .task(let done, _) = blocks[2] {
            XCTAssertFalse(done)
        } else { XCTFail("任务列表里的普通条目应按未勾选任务") }
    }

    func testPlainBulletsAreNotTasks() {
        let blocks = MarkdownParser.parse("- one\n- two")
        if case .bullet = blocks.first {} else { XCTFail("普通列表项不应判成任务") }
    }

    func testImageOnlyParagraphBecomesAnImage() {
        let blocks = MarkdownParser.parse("![chart](https://gateway.example.com/m/abc)\n\nnext line")
        if case .image(let alt, let url) = blocks.first {
            XCTAssertEqual(alt, "chart")
            XCTAssertEqual(url, "https://gateway.example.com/m/abc")
        } else { XCTFail("整段图片应解析成 image") }
        if case .paragraph = blocks.dropFirst().first {} else { XCTFail("图片后的文字应仍是段落") }
    }

    func testInlineImageKeepsItsAltTextAsText() {
        let blocks = MarkdownParser.parse("see ![x](https://e/x.png) here")
        guard case .paragraph(let t)? = blocks.first else { return XCTFail("行内图不应吃掉整段") }
        XCTAssertTrue(t.contains("see"))
        XCTAssertTrue(t.contains("here"))
    }

    func testBareURLIsLinked() {
        let attr = mdInline("见 https://example.com/a_b?x=1")
        let links = attr.runs.compactMap { $0.link }
        XCTAssertEqual(links.count, 1)
        XCTAssertEqual(links.first?.absoluteString, "https://example.com/a_b?x=1")
    }

    func testBareWWWURLGetsScheme() {
        let link = MarkdownParser.inlinePieces("见 www.example.com 就行").first { $0.href != nil }
        XCTAssertEqual(link?.href, "https://www.example.com")
        XCTAssertEqual(link?.text, "www.example.com")
    }

    func testBareURLTrailingPunctuationStaysText() {
        let pieces = MarkdownParser.inlinePieces("见 https://example.com/path。完")
        XCTAssertEqual(pieces.first { $0.href != nil }?.href, "https://example.com/path")
        XCTAssertTrue(pieces.contains { $0.href == nil && $0.text.contains("。完") })
    }

    func testBareURLInsideCodeStaysLiteral() {
        let pieces = MarkdownParser.inlinePieces("`https://example.com`")
        XCTAssertTrue(pieces.allSatisfy { $0.href == nil }, "代码段里的 URL 不该被链接")
    }

    func testURLWithUnderscoresIsNotSplit() {
        let link = MarkdownParser.inlinePieces("https://example.com/a_b_c").first { $0.href != nil }
        XCTAssertEqual(link?.href, "https://example.com/a_b_c")
    }

    // MARK: - 辅助

    private var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()  // HermesLinkTests
            .deletingLastPathComponent()  // Tests
            .deletingLastPathComponent()  // macos
            .deletingLastPathComponent()  // repo root
    }

    /// 递归找首个分歧的叶子（want/got 都是 JSON 容器/标量）——红读数据此点名是哪个块 /
    /// 哪一列 / 哪条 span 不同，而不是「输出不一样」。
    private func firstDivergence(_ want: Any?, _ got: Any?, _ path: String) -> String? {
        if let w = want as? [String: Any], let g = got as? [String: Any] {
            for key in Set(w.keys).union(g.keys).sorted() {
                if w[key] == nil { return "\(path).\(key): 期望里没有这一项，实得多出 \(describe(g[key]))" }
                if g[key] == nil { return "\(path).\(key): 期望 \(describe(w[key]))，实得缺项" }
                if let d = firstDivergence(w[key], g[key], "\(path).\(key)") { return d }
            }
            return nil
        }
        if let w = want as? [Any], let g = got as? [Any] {
            if w.count != g.count { return "\(path).length: 期望 \(w.count) 项，实得 \(g.count) 项（顺序/条数不一致）" }
            for (i, pair) in zip(w, g).enumerated() {
                if let d = firstDivergence(pair.0, pair.1, "\(path)[\(i)]") { return d }
            }
            return nil
        }
        return scalarEqual(want, got) ? nil : "\(path): 期望 \(describe(want))，实得 \(describe(got))"
    }

    /// JSONSerialization 给出 NSNumber，Swift 字典给出 Int/Bool；按字段类型逐一比对。
    private func scalarEqual(_ a: Any?, _ b: Any?) -> Bool {
        if let x = a as? String, let y = b as? String { return x == y }
        if let x = a as? Int, let y = b as? Int { return x == y }
        if let x = a as? Bool, let y = b as? Bool { return x == y }
        if let x = a as? Double, let y = b as? Double { return x == y }
        return false
    }

    private func describe(_ v: Any?) -> String {
        guard let v = v else { return "nil" }
        if let s = v as? String { return "\"\(s)\"" }
        return String(describing: v)
    }
}
