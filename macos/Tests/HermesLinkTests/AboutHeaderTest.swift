import XCTest
import AppKit
@testable import HermesLink

/// 关于页顶部标识（M-2l）：尺寸/底色与 Android `SettingsScreen.kt:2068 AboutHeader()` 同值，
/// 图标必须真的是打包进 Resources 的那份 `AppIcon.icns`（不是另画一套）。
@MainActor
final class AboutHeaderTest: XCTestCase {

    func testMetricsMatchAndroidAboutHeader() {
        XCTAssertEqual(AboutMetrics.iconBox, 72, "Android AboutHeader 方块 72dp")
        XCTAssertEqual(AboutMetrics.iconRadius, 18, "Android AboutHeader 圆角 18dp")
        XCTAssertEqual(AboutMetrics.iconGlyph, 56, "Android AboutHeader 前景图标 56dp")
    }

    func testIconBackgroundMatchesAndroid() {
        XCTAssertEqual(AboutMetrics.iconBackground, UInt32(0xFF0E1A2B),
                       "Android AboutHeader 底色 #0E1A2B")
    }

    /// 读仓库里与打包同源的 `macos/AppIcon.icns`，确认 AppKit 能解码出真实像素。
    /// 读数会打印在 `swift test` 输出里（size / 各表示层像素）。
    func testBundledIcnsDecodesWithPixels() throws {
        let icon = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // HermesLinkTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // macos
            .appendingPathComponent("AppIcon.icns")
        XCTAssertTrue(FileManager.default.fileExists(atPath: icon.path), "缺 \(icon.path)")

        let image = try XCTUnwrap(AboutIcon.load(contentsOf: icon), "AppIcon.icns 解码失败")
        XCTAssertFalse(image.representations.isEmpty, "NSImage 没有任何表示层")
        XCTAssertTrue(image.representations.contains { $0.pixelsWide > 0 && $0.pixelsHigh > 0 },
                      "表示层没有像素")
        let reps = image.representations.map { "\($0.pixelsWide)x\($0.pixelsHigh)" }
        print("about icon loaded: size=\(image.size) reps=\(reps)")
    }
}
