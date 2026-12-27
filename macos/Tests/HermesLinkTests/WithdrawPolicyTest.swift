import XCTest
@testable import HermesLink

/// 撤回窗口的纯判定。对应"M1-2 撤回没有入口"：`withdraw`/`fireNow` 逻辑已存在，缺的是
/// 可测的判定与 UI 入口。先写用例（引用不存在的 `WithdrawPolicy` → 编译失败即"红"）。
final class WithdrawPolicyTest: XCTestCase {

    func testWithdrawInsideWindowCancelsAndRefills() {
        // 宽限窗内：msgId 还在 withdrawable 集合里 → 取消任务 + 草稿回填原文。
        XCTAssertTrue(WithdrawPolicy.shouldWithdraw(msgId: "m1", withdrawable: ["m1"]))
        XCTAssertEqual(WithdrawPolicy.draftAfterWithdraw(msgText: "你好", currentDraft: ""), "你好")
    }

    func testWithdrawOutsideWindowIsNoop() {
        // 窗外：msgId 不在集合里（已派发 / 根本没进窗）→ 无操作。
        XCTAssertFalse(WithdrawPolicy.shouldWithdraw(msgId: "m1", withdrawable: []))
        XCTAssertFalse(WithdrawPolicy.shouldWithdraw(msgId: "m1", withdrawable: ["m2"]))
    }

    func testDraftAfterWithdrawKeepsInProgressDraft() {
        // 已有半句草稿时不覆盖 —— 与 AppState.withdraw 的 `if draft.isEmpty` 一致。
        XCTAssertEqual(WithdrawPolicy.draftAfterWithdraw(msgText: "你好", currentDraft: "我在打"), "我在打")
    }

    func testRemainingSeconds() {
        let deadline = Date(timeIntervalSince1970: 100)
        XCTAssertEqual(WithdrawPolicy.remainingSeconds(deadline: deadline, now: Date(timeIntervalSince1970: 94)), 6)
        XCTAssertEqual(WithdrawPolicy.remainingSeconds(deadline: deadline, now: Date(timeIntervalSince1970: 99.4)), 1)
        XCTAssertEqual(WithdrawPolicy.remainingSeconds(deadline: deadline, now: Date(timeIntervalSince1970: 110)), 0)
        XCTAssertNil(WithdrawPolicy.remainingSeconds(deadline: nil, now: Date()))
    }
}
