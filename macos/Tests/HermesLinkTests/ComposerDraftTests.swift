import XCTest
@testable import HermesLink

/// #364：草稿隔离要落在 **AppState 的接线**上，不只是 `DraftBook` 的纯函数。
///
/// `DraftBookTest` 断言的是 `DraftBook.switching/restoring` 两个纯函数本身；但判据若不碰
/// `AppState.selected.didSet` / `restoreDraft` / `clearDraft` 这几处接线，就无法证明"切窗和
/// 异步还原真的把草稿放回了各自那把椅子"—— 而这正是 owner 真机报的场景。
///
/// 先红：本文件引用 `restoreDraft` / `clearDraft` / `drafts`（修前不存在）→ 编译失败即红。
@MainActor
final class ComposerDraftTests: XCTestCase {

    /// 切窗：上一窗没发出的半句留在它自己那把椅子上，新窗空着（plain switch）。
    func testSwitchingSessionsKeepsDraftsPerWindow() {
        let state = AppState()
        state.selected = "m1/default"
        state.draft = "第一窗没发完的半句"

        state.selected = "m4/default"
        XCTAssertEqual(state.draft, "", "切到新窗不该带上一窗的草稿")

        state.draft = "第二窗"
        state.selected = "m1/default"
        XCTAssertEqual(state.draft, "第一窗没发完的半句", "切回应恢复自己那份")
        XCTAssertEqual(state.drafts["m4/default"], "第二窗", "另一窗的草稿各自保留")
    }

    /// 发送失败 / 撤回 / 重发的异步还原：文本要回到**它自己的窗**，当前窗的草稿一字不动。
    func testAsyncRestoreLandsInOwningWindowNotCurrent() {
        let state = AppState()
        state.selected = "m4/default"
        state.draft = "第二窗正在打的字"

        // 第一窗那条消息的发送在往返期间失败（或用户按了撤回）：
        state.restoreDraft("第一窗失败的那句", to: "m1/default")

        XCTAssertEqual(state.draft, "第二窗正在打的字", "失败内容不该落到当前窗（粘连）")
        XCTAssertEqual(state.drafts["m1/default"], "第一窗失败的那句", "要放回它自己的窗")
        XCTAssertEqual(state.drafts["m4/default"], "第二窗正在打的字", "当前窗的草稿也不能被覆盖")
    }

    /// 失败那条就在当前窗：还原要直接可见（走普通发送路径时 `draft` 得是它）。
    func testAsyncRestoreToCurrentWindowShowsInComposer() {
        let state = AppState()
        state.selected = "m1/default"

        state.restoreDraft("失败的那句", to: "m1/default")

        XCTAssertEqual(state.draft, "失败的那句", "当前窗的还原要直接出现在输入框")
        XCTAssertEqual(state.drafts["m1/default"], "失败的那句")
    }

    /// 发送成功后清空：`draft` 与表里那一格一起清，别留着已经发出去的半句。
    func testClearDraftClearsCurrentWindowSlot() {
        let state = AppState()
        state.selected = "m1/default"
        state.draft = "要发的内容"

        state.clearDraft()

        XCTAssertEqual(state.draft, "")
        XCTAssertEqual(state.drafts["m1/default"], "", "表里也不该留着已发出的半句")
    }
}
