import XCTest
import SwiftUI
@testable import HermesLink

/// 外观映射的单元测试：主题 → ColorScheme、色 key → 颜色。
///
/// 这两个是纯函数，界面只是读它们；Android 侧同样只存 key（不认识的 key 回落到第一个色）。
final class AppearanceTest: XCTestCase {

    func testModeMapsToColorScheme() {
        XCTAssertNil(AppearanceMap.colorScheme(for: .system))
        XCTAssertEqual(AppearanceMap.colorScheme(for: .light), .light)
        XCTAssertEqual(AppearanceMap.colorScheme(for: .dark), .dark)
    }

    func testUnknownAccentFallsBackToBrand() {
        XCTAssertEqual(AccentOption.resolve("mint").key, "brand")
        XCTAssertEqual(AccentOption.resolve("").key, "brand")
        XCTAssertEqual(AccentOption.resolve("violet").key, "violet")
    }

    func testPaletteMatchesAndroid() {
        XCTAssertEqual(AccentOption.all.map(\.key), ["brand", "blue", "violet", "amber", "rose"])
    }

    func testModeRoundTripsThroughRawValue() {
        for mode in ThemeMode.allCases {
            XCTAssertEqual(ThemeMode(rawValue: mode.rawValue), mode)
        }
    }
}
