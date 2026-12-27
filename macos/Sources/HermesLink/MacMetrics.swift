import SwiftUI

/// macOS 专有的窗口/控件尺寸。
///
/// 这些数值在 Android 上没有对应物（手机没有桌面窗口、没有分栏最小宽度），所以
/// **不放进 `DesignTokens.swift`** —— 那份文件必须与 Kotlin 一一对应。集中在这里是为了
/// 让 `tools/check_token_usage.py` 能把它们识别成命名常量，而不是散落在视图里的裸数字。
enum WindowMetrics {
    /// 设置页里 Picker 的固定宽度（秒数、节点模型清单）。
    static let pickerWidth: CGFloat = 150
    /// 设置页里带菜单的 Picker 宽度。
    static let menuWidth: CGFloat = 180
    /// 智能交接编辑弹层。
    static let editorWidth: CGFloat = 380
    /// 「开源许可」弹层。
    static let licenseWidth: CGFloat = 460
    static let licenseHeight: CGFloat = 340
    /// 锁屏 PIN 输入框与设置 PIN 弹层。
    static let pinFieldWidth: CGFloat = 180
    static let pinSheetWidth: CGFloat = 360
    /// 配对页输入框。
    static let pairingFieldWidth: CGFloat = 220
    /// 终端「添加主机」弹层，与转发弹层同宽。
    static let formSheetWidth: CGFloat = 380
    /// 终端左侧主机列（窗口约束，不是间距 token）。
    static let hostListMinWidth: CGFloat = 200
    static let hostListMaxWidth: CGFloat = 260
    /// macOS 窗口自身的圆角（不是设计 token；Android 没有窗口圆角）。
    static let cornerRadius: CGFloat = 10
}

/// 「关于」页顶部的产品标识。数值与 Android `SettingsScreen.kt:2068 AboutHeader()` 同值：
/// 72dp 方块 / 18dp 圆角 / 内部前景图标 56dp / 底色 `0xFF0E1A2B`。
enum AboutMetrics {
    static let iconBox: CGFloat = 72
    static let iconRadius: CGFloat = 18
    static let iconGlyph: CGFloat = 56
    static let iconBackground: UInt32 = 0xFF0E1A2B
}

/// 代码高亮色。Android 用的是 Compose 的 `TextStyle` 色板，mac 端属于平台专有的可读性选择，
/// 不进跨端 token；集中在这里以免在视图文件里出现裸的 `Color(red:green:blue:)`。
enum SyntaxPalette {
    static let comment = Color(red: 0.49, green: 0.55, blue: 0.55)
    static let string = Color(red: 0.18, green: 0.62, blue: 0.36)
    static let number = Color(red: 0.70, green: 0.42, blue: 0.0)
    static let keyword = Color(red: 0.18, green: 0.44, blue: 0.93)
    static let property = Color(red: 0.61, green: 0.30, blue: 0.79)
}
