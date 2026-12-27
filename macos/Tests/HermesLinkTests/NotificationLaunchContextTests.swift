import XCTest
import UserNotifications
@testable import HermesLink

/// M-1 门禁（#215）：未注册的启动上下文里，通知取用点必须**退化为"不可用"**，绝不调
/// `UNUserNotificationCenter.current()` —— 它断言 `bundleProxyForCurrentProcess is nil`
/// -> SIGABRT（Objective-C 异常，Swift 的 `try` 接不住，只能在碰它之前判掉）。
///
/// 改动前必红：`HermesLinkApp.swift:45` 在 `applicationDidFinishLaunching` 里**无条件**
/// 写 `UNUserNotificationCenter.current().delegate = self`；而 `swift test` 自己就是未注册
/// 上下文，`.current()` 一碰即 SIGABRT。本测试把取用口换成计数替身，在未就绪上下文里跑
/// 真正的启动注册路径，断言替身调用次数 = 0。
@MainActor
final class NotificationLaunchContextTests: XCTestCase {

    /// 取用替身：记录调用次数；真被调用时返回 nil（真实现会 SIGABRT）。
    final class TripwireCenter {
        private(set) var calls = 0
        func take() -> UNUserNotificationCenter? { calls += 1; return nil }
    }

    final class FakeDelegate: NSObject, UNUserNotificationCenterDelegate {}

    private func restoreInjection() {
        Notifier.contextReady = { Notifier.defaultContextReady }
        Notifier.centerProvider = { UNUserNotificationCenter.current() }
    }

    func testUnregisteredLaunchContextNeverTouchesCenter() {
        defer { restoreInjection() }
        let trip = TripwireCenter()
        Notifier.contextReady = { false }                // 模拟未注册的启动上下文
        Notifier.centerProvider = { trip.take() }

        // 启动/回调路径上曾经（或可能）裸调 `.current()` 的三处：
        // bindDelegate ← 原 HermesLinkApp.swift:45；registerCategories ← 原 :50；clearDelivered
        Notifier.bindDelegate(FakeDelegate())
        Notifier.registerCategories()
        Notifier.clearDelivered(identifier: "sess-1")

        XCTAssertFalse(Notifier.available, "未注册上下文里 available 必须是 false")
        XCTAssertEqual(trip.calls, 0,
                       "未注册上下文里绝不能取用通知中心：UNUserNotificationCenter.current() 会断言 -> SIGABRT")
    }

    /// 对照：就绪时守卫放行，取用口确实被走到 —— 证明闸门是"守卫"，不是替身恰好返回 nil。
    func testReadyContextDoesReachTheInjectedCenter() {
        defer { restoreInjection() }
        let trip = TripwireCenter()
        Notifier.contextReady = { true }
        Notifier.centerProvider = { trip.take() }

        XCTAssertTrue(Notifier.available)
        Notifier.bindDelegate(FakeDelegate())
        Notifier.registerCategories()

        // bindDelegate 一次 + registerCategories 一次；替身返回 nil，守卫随即退出。
        XCTAssertEqual(trip.calls, 2)
    }
}
