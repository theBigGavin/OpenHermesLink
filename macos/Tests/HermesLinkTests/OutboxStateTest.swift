import XCTest
@testable import HermesLink

/// 发件箱状态机。对照 Android `OutboxManager` 的生命周期：
/// queued → sending → sent / failed，failed → retry → sending，failed → discard → removed。
///
/// 先写用例（引用当时不存在的 `OutboxTransition` → 编译失败即红），再补实现到绿。
final class OutboxStateTest: XCTestCase {

    func testQueuedToSendingToSent() {
        XCTAssertEqual(OutboxTransition.dispatch(.queued), .sending)
        XCTAssertEqual(OutboxTransition.succeed(.sending), .sent)
        XCTAssertEqual(OutboxTransition.fail(.sending), .failed)
    }

    func testFailedRetryGoesBackToSending() {
        XCTAssertEqual(OutboxTransition.retry(.failed), .sending)
        XCTAssertNil(OutboxTransition.retry(.queued))
        XCTAssertNil(OutboxTransition.retry(.sent))
    }

    func testFailedDiscardRemovesTheRow() {
        XCTAssertEqual(OutboxTransition.discard(.failed), .removed)
        XCTAssertEqual(OutboxTransition.discard(.queued), .removed)
        // 已经发出去的不能从队列里「丢弃」，它已经不在队列里了。
        XCTAssertNil(OutboxTransition.discard(.sent))
        XCTAssertNil(OutboxTransition.discard(.sending))
    }

    func testOnlyPendingStatesAreVisible() {
        XCTAssertTrue(OutboxState.queued.isPending)
        XCTAssertTrue(OutboxState.sending.isPending)
        XCTAssertTrue(OutboxState.failed.isPending)
        XCTAssertFalse(OutboxState.sent.isPending)
        XCTAssertFalse(OutboxState.removed.isPending)
    }
}
