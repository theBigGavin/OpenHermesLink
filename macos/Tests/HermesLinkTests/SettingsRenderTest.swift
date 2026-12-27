import XCTest
@testable import HermesLink

/// `--render-settings` 的取证图必须跟着真实设置页走（M-1g）。
///
/// 旧实现把 7 行写死在渲染器里，于是能产出「漂亮但过期」的图：`发送 / 更新 / 诊断`
/// 早已按 Android 删掉，图里还在。这里把「渲染器行 == Page.allCases」钉住，增删页时
/// 测试会红，而不是等下一次有人拿截图当验收。
@MainActor
final class SettingsRenderTest: XCTestCase {

    /// 当前真实设置页（Android 为基准，`tools/check_settings_parity.py` 守着）。
    private let expectedKeys = [
        "connection", "background", "appearance", "quiet", "handoff",
        "security", "devices", "storage", "outbox", "maintenance", "about",
    ]

    func testRendererUsesEverySettingsPageInOrder() {
        let specs = RenderShot.settingsNavSpecs
        let pages = SettingsView.allPages

        XCTAssertEqual(pages.map { $0.key }, expectedKeys, "设置页列表与当前 11 页不一致")
        XCTAssertEqual(specs.count, pages.count, "渲染器页数必须等于 Page.allCases.count")
        XCTAssertEqual(specs.map(\.key), pages.map { $0.key }, "渲染器顺序必须与 Page.allCases 一致")
        XCTAssertEqual(specs.map(\.title), pages.map { $0.title }, "标题必须走真实设置页的同一 L10n key")
    }

    func testRendererDoesNotEmbedStaleRuntimeValues() {
        let stale = ["online", "10 秒", "m1 — Guowei", "0.5.2", "275"]
        for spec in RenderShot.settingsNavSpecs {
            XCTAssertEqual(spec.value, "", "渲染器没有运行时 store，值列必须留空而不是写假值")
            for fake in stale {
                XCTAssertFalse(spec.value.contains(fake), "\(spec.key) 仍带过期假值 \(fake)")
            }
        }
    }
}
