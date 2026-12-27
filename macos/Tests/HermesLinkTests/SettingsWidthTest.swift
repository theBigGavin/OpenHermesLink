import XCTest
@testable import HermesLink

/// 设置页阅读列（M-2h）：与 Android 同宽 840、水平居中。
///
/// 真源是 Android `SettingsScreen.kt:78` 的私有常量 `SETTINGS_READING_MAX_DP = 840`
/// （`:193` 用 `.widthIn(max = …)`）；`shared/Layout.kt` 里已没有 `ADAPTIVE_CONTENT_MAX_DP`
/// （A-2f 删掉了）。聊天区**没有**这条上限（M-2f），别把这里当作全客户端规则。
final class SettingsWidthTest: XCTestCase {

    func testReadingMaxWidthMatchesAndroid() {
        XCTAssertEqual(SettingsMetrics.readingMaxWidth, 840,
                       "必须与 Android ADAPTIVE_CONTENT_MAX_DP == 840 同值")
    }

    func testReadingColumnAt1440Is840() {
        XCTAssertEqual(SettingsMetrics.readingWidth(total: 1440), 840)
    }

    func testReadingColumnAt600Is600() {
        XCTAssertEqual(SettingsMetrics.readingWidth(total: 600), 600,
                       "窄窗口不能反过来强制最小宽度")
    }

    func testReadingColumnIsCentred() {
        XCTAssertEqual(SettingsMetrics.leadingInset(total: 1440), 300)
        let width = SettingsMetrics.readingWidth(total: 1440)
        let leading = SettingsMetrics.leadingInset(total: 1440)
        let trailing = 1440 - leading - width
        XCTAssertEqual(leading, trailing, "左右留白必须相等")
        XCTAssertEqual(SettingsMetrics.leadingInset(total: 600), 0)
    }
}
