import XCTest
@testable import HermesLink

/// M-2（#175）：输入框草稿按会话隔离 —— 切窗不能把上一窗没发出去的半句带过去，
/// 切回来要恢复自己那份。
///
/// 先写用例引用不存在的 `DraftBook` → 编译失败即"红"（与 WithdrawPolicyTest 同一做法）。
/// 运行期为什么必然失败：旧实现是 AppState.swift:116 的**单个** `@Published var draft`，
/// ChatView.swift:282 把每个会话的输入框都绑到同一个 `$state.draft`；切窗只改 `selected`、
/// 不改 `draft`，所以第一次 `go("a")` 之后写进去的草稿在 `go("b")` 时仍被读到（串窗）。
final class DraftBookTest: XCTestCase {

    /// 复刻 `AppState.selected.didSet` 的调用方式：每次切窗喂进当前草稿，取回新表与新草稿。
    private func go(_ key: String?, selected: inout String?, draft: inout String,
                    drafts: inout [String: String]) {
        let next = DraftBook.switching(from: selected, to: key, currentDraft: draft, drafts: drafts)
        drafts = next.drafts
        draft = next.draft
        selected = key
    }

    func testTwoSessionsDoNotLeakDraft() {
        var selected: String? = nil
        var draft = ""
        var drafts: [String: String] = [:]

        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        draft = "第一窗没发完的半句"

        go("m4/default", selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "", "切到新窗不该带上一窗的草稿")
        draft = "第二窗的草稿"

        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "第一窗没发完的半句", "切回应恢复自己那份")

        go("m4/default", selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "第二窗的草稿", "另一窗的草稿也要各自保留")
    }

    func testClearedDraftDoesNotResurrectInOtherSession() {
        var selected: String? = nil
        var draft = ""
        var drafts: [String: String] = [:]

        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        draft = "要发的内容"
        draft = ""                                  // 发送后清空当前窗

        go("m4/default", selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "")
        draft = "第二窗"

        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "", "已清空的窗不该把旧半句复活")
    }

    func testSameSessionSwitchIsNoop() {
        var selected: String? = nil
        var draft = ""
        var drafts: [String: String] = [:]

        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        draft = "半句"
        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "半句")
        XCTAssertEqual(drafts, ["m1/default": "半句"])
    }

    func testLeavingToNilKeepsDraftAndNewWindowStartsEmpty() {
        var selected: String? = nil
        var draft = ""
        var drafts: [String: String] = [:]

        go("m1/default", selected: &selected, draft: &draft, drafts: &drafts)
        draft = "草稿"
        go(nil, selected: &selected, draft: &draft, drafts: &drafts)
        XCTAssertEqual(draft, "", "回到无选中窗口，输入框清空")
        XCTAssertEqual(drafts["m1/default"], "草稿", "旧窗草稿仍留着，下次切回还在")
    }

    /// #364：发送失败还原 / 撤回 / 重发时，文本要放回**它自己的窗**，不能落到当前窗。
    ///
    /// 复刻 `AppState.restoreDraft(_:to:)` 的取值壳。旧写法一律 `draft = text`：
    /// 用户在网络往返期间切了窗，上一窗失败的那句就粘到新窗里（#364 粘连）。
    /// 修前这条必 FAIL（`DraftBook.restoring` 不存在 → 编译红）。
    private func restore(_ text: String, to key: String,
                         selected: inout String?, draft: inout String,
                         drafts: inout [String: String]) {
        let next = DraftBook.restoring(text, to: key, selected: selected,
                                       currentDraft: draft, drafts: drafts)
        drafts = next.drafts
        draft = next.draft
    }

    func testRestoredTextGoesBackToItsOwnWindowNotTheCurrentOne() {
        var selected: String? = "m4/default"
        var draft = "第二窗正在打的字"
        var drafts: [String: String] = ["m1/default": "", "m4/default": "第二窗正在打的字"]

        restore("第一窗失败的那句", to: "m1/default",
                selected: &selected, draft: &draft, drafts: &drafts)

        XCTAssertEqual(draft, "第二窗正在打的字", "失败内容不该落到当前窗（粘连）")
        XCTAssertEqual(drafts["m1/default"], "第一窗失败的那句", "要放回它自己的窗")
        XCTAssertEqual(drafts["m4/default"], "第二窗正在打的字", "当前窗的草稿也不能被覆盖")
    }

    func testRestoredTextToCurrentWindowLandsInComposer() {
        var selected: String? = "m1/default"
        var draft = ""
        var drafts: [String: String] = [:]

        restore("失败的那句", to: "m1/default",
                selected: &selected, draft: &draft, drafts: &drafts)

        XCTAssertEqual(draft, "失败的那句", "当前窗就等于输入框直接可见")
        XCTAssertEqual(drafts["m1/default"], "失败的那句")
    }

    func testRestoreRecordsCurrentDraftBeforeRedirecting() {
        // 切走后再还原：当前窗最新草稿要先记回表，不然切回来会丢（不变式）。
        var selected: String? = "m4/default"
        var draft = "还没存过的第二窗草稿"
        var drafts: [String: String] = [:]
        drafts["m4/default"] = "旧值"

        restore("第一窗的失败句", to: "m1/default",
                selected: &selected, draft: &draft, drafts: &drafts)

        XCTAssertEqual(drafts["m4/default"], "还没存过的第二窗草稿", "当前窗最新草稿要先记回表")
        XCTAssertEqual(draft, "还没存过的第二窗草稿")
    }
}
