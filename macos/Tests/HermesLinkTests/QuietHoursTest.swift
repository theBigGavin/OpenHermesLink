import XCTest
@testable import HermesLink

/// 静音时段的纯判定。对应 Android `shared/src/.../QuietHoursTest.kt`：
/// 跨午夜是一段不是两段，起点等于终点不是全天。
///
/// 先写用例（引用当时不存在的 `QuietHours` / `NotificationPolicy` → 编译失败即红），
/// 再补实现到绿。
final class QuietHoursTest: XCTestCase {

    func testWindowWrapsMidnight() {
        // 22:30 → 07:00：23:00 在窗口内，06:59 也在；中午与 07:00 整点不在。
        XCTAssertTrue(QuietHours.active(nowMinute: 23 * 60,
                                        fromMinute: 22 * 60 + 30,
                                        toMinute: 7 * 60))
        XCTAssertTrue(QuietHours.active(nowMinute: 6 * 60 + 59,
                                        fromMinute: 22 * 60 + 30,
                                        toMinute: 7 * 60))
        XCTAssertFalse(QuietHours.active(nowMinute: 12 * 60,
                                         fromMinute: 22 * 60 + 30,
                                         toMinute: 7 * 60))
        XCTAssertFalse(QuietHours.active(nowMinute: 7 * 60,
                                         fromMinute: 22 * 60 + 30,
                                         toMinute: 7 * 60))
    }

    func testSameStartAndEndMeansNoWindow() {
        // 一个时间点不是区间；当成「全天静音」会让开关一开就永远收不到通知。
        XCTAssertFalse(QuietHours.active(nowMinute: 12 * 60,
                                         fromMinute: 9 * 60,
                                         toMinute: 9 * 60))
    }

    func testInsideAndOutsideDaytimeWindow() {
        XCTAssertTrue(QuietHours.active(nowMinute: 12 * 60,
                                        fromMinute: 9 * 60,
                                        toMinute: 18 * 60))
        XCTAssertFalse(QuietHours.active(nowMinute: 8 * 60 + 59,
                                         fromMinute: 9 * 60,
                                         toMinute: 18 * 60))
        XCTAssertFalse(QuietHours.active(nowMinute: 18 * 60,
                                         fromMinute: 9 * 60,
                                         toMinute: 18 * 60))
    }

    func testDisabledSwitchIsNeverQuiet() {
        XCTAssertFalse(QuietHours.active(nowMinute: 23 * 60,
                                         fromMinute: 22 * 60,
                                         toMinute: 7 * 60,
                                         enabled: false))
    }

    func testDecideMatchesAndroidContract() {
        let inside = QuietHours.decide(enabled: true, from: "22:30", to: "07:00",
                                       nowMinute: 23 * 60)
        XCTAssertTrue(inside.valid)
        XCTAssertTrue(inside.active)

        // 笔误不是错误，是「没有窗口」：日志能区分 valid=false 与 active=false。
        let broken = QuietHours.decide(enabled: true, from: "25:00", to: "07:00",
                                       nowMinute: 23 * 60)
        XCTAssertFalse(broken.valid)
        XCTAssertFalse(broken.active)
    }

    func testOldPreferencesWithoutQuietKeysStillDecode() throws {
        // 旧文件没有 quiet_* 三列：整份解码失败会让升级后的置顶/免打扰一起消失。
        let data = #"{"pinned":["m1/default"],"sendGraceSeconds":30}"#.data(using: .utf8)!
        let prefs = try JSONDecoder().decode(ConversationPrefs.self, from: data)
        XCTAssertEqual(prefs.pinned, ["m1/default"])
        XCTAssertEqual(prefs.sendGraceSeconds, 30)
        XCTAssertFalse(prefs.quietEnabled)
        XCTAssertEqual(prefs.quietFrom, "22:00")
        XCTAssertEqual(prefs.quietTo, "07:00")
    }

    func testNotificationIsSuppressedInsideWindowButApprovalStillArrives() {
        // 对应 Android `Notify.kt` 的 quietNow + 审批旁路：普通消息静音，审批仍到。
        let quiet = QuietHours.decide(enabled: true, from: "22:30", to: "07:00",
                                      nowMinute: 23 * 60)
        XCTAssertFalse(NotificationPolicy.allowsMessage(muted: false, quiet: quiet,
                                                        kind: "message"))
        XCTAssertTrue(NotificationPolicy.allowsMessage(muted: false, quiet: quiet,
                                                       kind: "approval"))

        // 会话级免打扰与时段无关，优先级更高。
        let outside = QuietHours.decide(enabled: true, from: "22:30", to: "07:00",
                                        nowMinute: 12 * 60)
        XCTAssertFalse(NotificationPolicy.allowsMessage(muted: true, quiet: outside,
                                                        kind: "message"))
        XCTAssertTrue(NotificationPolicy.allowsMessage(muted: false, quiet: outside,
                                                       kind: "message"))
    }
}
