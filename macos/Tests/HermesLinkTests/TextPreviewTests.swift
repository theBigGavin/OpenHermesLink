import XCTest
@testable import HermesLink

/// 文本附件预览的分类与词法。与 Android `TextPreviewTest` 同一批断言：
/// 同一份文件在两端必须都被判成"能读的文本"，否则手机能看、Mac 又打不开。
final class TextPreviewTests: XCTestCase {

    func testKnownTextExtensions() {
        XCTAssertEqual(textKindOf(name: "HANDOFF.md", mime: "application/octet-stream"), .markdown)
        XCTAssertEqual(textKindOf(name: "notes.markdown", mime: nil), .markdown)
        XCTAssertEqual(textKindOf(name: "nodes.csv", mime: nil), .csv)
        XCTAssertEqual(textKindOf(name: "nodes.tsv", mime: "text/plain"), .csv)
        XCTAssertEqual(textKindOf(name: "protocol.json", mime: nil), .code)
        XCTAssertEqual(textKindOf(name: "config.yaml", mime: "application/octet-stream"), .code)
        XCTAssertEqual(textKindOf(name: "Link.kt", mime: nil), .code)
        XCTAssertEqual(textKindOf(name: "Dockerfile", mime: nil), .code)
        XCTAssertEqual(textKindOf(name: "run.log", mime: nil), .plain)
        XCTAssertEqual(textKindOf(name: "README", mime: nil), .plain)
    }

    func testNonTextStaysOutOfTheInAppViewer() {
        XCTAssertNil(textKindOf(name: "photo.png", mime: "image/png"))
        XCTAssertNil(textKindOf(name: "manual.pdf", mime: "application/pdf"))
        XCTAssertNil(textKindOf(name: "blob", mime: "application/octet-stream"))
        XCTAssertEqual(textKindOf(name: nil, mime: "text/plain"), .plain)
        // 名字比 MIME 可信：源文件常常以 octet-stream 上报。
        XCTAssertEqual(textKindOf(name: "notes.md", mime: "text/plain"), .markdown)
    }

    func testLanguageFromName() {
        XCTAssertEqual(codeLanguageOf(name: "Link.kt"), "clike")
        XCTAssertEqual(codeLanguageOf(name: "probe.py"), "python")
        XCTAssertEqual(codeLanguageOf(name: "config.yml"), "yaml")
        XCTAssertEqual(codeLanguageOf(name: "protocol.json"), "json")
        XCTAssertEqual(codeLanguageOf(name: "notes.md"), "markdown")
        XCTAssertNil(codeLanguageOf(name: "run.log"))
    }

    func testJsonKeysAreDistinguishedFromValues() {
        let line = "  \"node\": \"node-3\","
        let tokens = tokenizeLine(line, language: "json")
        XCTAssertEqual(tokens.first?.type, .property)
        let chars = Array(line)
        if let first = tokens.first {
            XCTAssertEqual(String(chars[first.start..<first.end]), "\"node\"")
        }
        XCTAssertTrue(tokens.contains { token in
            token.type == .string && String(Array(line)[token.start..<token.end]) == "\"node-3\""
        })
    }

    func testCommentsSwallowTheRestOfTheLine() {
        let py = "def claim():  # 认领一次"
        let tokens = tokenizeLine(py, language: "python")
        XCTAssertEqual(tokens.first?.type, .keyword)
        guard let comment = tokens.first(where: { $0.type == .comment }) else {
            return XCTFail("没有识别出注释")
        }
        XCTAssertEqual(comment.end, py.count)
        XCTAssertTrue(String(Array(py)[comment.start..<comment.end]).contains("认领"))

        let sh = "# 整行注释"
        XCTAssertEqual(tokenizeLine(sh, language: "shell").first?.type, .comment)
    }

    func testIniKeyAndNumber() {
        let line = "count = 12"
        let tokens = tokenizeLine(line, language: "ini")
        XCTAssertEqual(tokens.first?.type, .property)
        XCTAssertTrue(tokens.contains { token in
            token.type == .number && String(Array(line)[token.start..<token.end]) == "12"
        })
    }

    func testWindowsLineEndingsDoNotAddBlankLine() {
        XCTAssertEqual(splitLines("a\r\nb\r\nc"), ["a", "b", "c"])
        XCTAssertEqual(splitLines("a\nb\nc").count, 3)
    }

    func testCsvQuoting() {
        let rows = parseCSV("node,note\nnode-3,\"a,b\"\nm1,\"say \"\"hi\"\"\"\n")
        XCTAssertEqual(rows.count, 3)
        XCTAssertEqual(rows[0], ["node", "note"])
        XCTAssertEqual(rows[1], ["node-3", "a,b"])
        XCTAssertEqual(rows[2], ["m1", "say \"hi\""])
    }

    func testBinaryIsRefusedAndUtf8Decodes() {
        let binary = decodeText(Data([0x50, 0x4B, 0x00, 0x04]))
        XCTAssertNil(binary.text)
        XCTAssertEqual(decodeText(Data("交接完成".utf8)).text, "交接完成")
    }

    func testSizeCapIsReported() {
        let big = Data(repeating: 0x61, count: 64)
        let (text, truncated) = decodeText(big, maxBytes: 16)
        XCTAssertEqual(text?.count, 16)
        XCTAssertTrue(truncated)
    }
}
