import XCTest
import SwiftUI
@testable import HermesLink

/// M-386：决策面板的底色要和对话页**同一套主题背景**，不能再是「弹层默认材质」那一层。
///
/// 判据是**色值比对**（`0xAARRGGBB`，不比 `Color` 实例 —— `Color` 不保证 Equatable）：
/// 面板与对话页各自经由一条命名入口取背景，这里断言两条入口的色值相等、且都等于主题 surface。
/// 视图侧调用点：`ChatView` 用 `ContentBackground.chat`、`DecisionPanelView` 用
/// `ContentBackground.decisionPanel` —— 只改其中一条，这条等式就不成立。
final class MacPanelBackgroundGateTests: XCTestCase {

    /// ① 面板背景 == 对话页背景（浅色 / 深色各一次）。
    func testPanelBackgroundMatchesChatPage() {
        for scheme in [ColorScheme.light, ColorScheme.dark] {
            XCTAssertEqual(ContentBackground.decisionPanelRaw(scheme), ContentBackground.chatRaw(scheme),
                           "面板背景与对话页背景必须同值（\(scheme)）")
        }
    }

    /// ② 两者都必须是主题 surface，不是随手换的颜色（防「换个好看的颜色」）。
    func testBothUseThemeSurface() {
        for scheme in [ColorScheme.light, ColorScheme.dark] {
            XCTAssertEqual(ContentBackground.chatRaw(scheme), Ux.surfaceRaw(scheme), "对话页背景（\(scheme)）")
            XCTAssertEqual(ContentBackground.decisionPanelRaw(scheme), Ux.surfaceRaw(scheme), "面板背景（\(scheme)）")
        }
    }

    /// ③ 背景必须真的跟随主题：浅色与深色不同值（否则等于没跟随）。
    func testBackgroundFollowsTheme() {
        XCTAssertNotEqual(ContentBackground.chatRaw(.light), ContentBackground.chatRaw(.dark))
    }

    /// ④ 反向（能红）：换成模块里另一个色值时这条比对必须判不等 —— 钉住它有鉴别力。
    func testDifferentColourIsDetected() {
        XCTAssertNotEqual(ContentBackground.decisionPanelRaw(.light), Ux.surfaceContainerLight,
                          "面板若被改成 surfaceContainer，这条比对必须判不等")
        XCTAssertNotEqual(ContentBackground.chatRaw(.dark), Ux.surfaceRaisedDark)
    }
}
