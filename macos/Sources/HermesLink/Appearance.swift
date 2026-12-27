import SwiftUI

/// 外观：主题模式 + 强调色。移植自 Android 的 `AppearanceState` / `Accents`。
///
/// 为什么要有它：Android 早就能切浅色/深色和五个主题色，Mac 一直只跟随系统 —— 同一个产品
/// 在两端的可配置项不一样，用户会以为是两个东西。这里照 Android 的键名和色值来，
/// 不另起一套（`brand` 是设计系统的主色 #3E6B35，不是早期的薄荷绿）。
enum ThemeMode: String, CaseIterable, Identifiable {
    case system, light, dark
    var id: String { rawValue }

    var label: String {
        switch self {
        case .system: return "跟随系统"
        case .light: return "浅色"
        case .dark: return "深色"
        }
    }

    /// nil = 交给系统（`.preferredColorScheme(nil)`）。
    var colorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}

struct AccentOption: Identifiable, Equatable {
    let key: String
    let rgb: (Double, Double, Double)
    var id: String { key }

    /// 元组不是 Equatable，按 key 比即可（key 决定颜色）。
    static func == (a: AccentOption, b: AccentOption) -> Bool { a.key == b.key }

    var color: Color { Color(red: rgb.0, green: rgb.1, blue: rgb.2) }

    /// 勾选标记的颜色：与 Android 同一判据（相对亮度 > 0.5 用黑，否则用白）。
    /// 第一版在苔绿 #3E6B35 上用了黑色勾，渲出来几乎看不见。
    var checkTint: Color {
        let l = 0.2126 * rgb.0 + 0.7152 * rgb.1 + 0.0722 * rgb.2
        return l > 0.5 ? Color.black.opacity(0.75) : Color.white.opacity(0.92)
    }

    /// 与 Android `Accents` 同序同值：第一个是品牌苔绿。
    static let all: [AccentOption] = [
        AccentOption(key: "brand", rgb: (0x3E / 255, 0x6B / 255, 0x35 / 255)),
        AccentOption(key: "blue", rgb: (0x8E / 255, 0xA6 / 255, 0xD8 / 255)),
        AccentOption(key: "violet", rgb: (0xB6 / 255, 0x9B / 255, 0xE0 / 255)),
        AccentOption(key: "amber", rgb: (0xE2 / 255, 0xB1 / 255, 0x5C / 255)),
        AccentOption(key: "rose", rgb: (0xE0 / 255, 0x8C / 255, 0xA6 / 255)),
    ]

    /// 存的 key 不认识时回落到第一个（Android 同规则：老的 "mint" 直接落到 brand）。
    static func resolve(_ key: String) -> AccentOption {
        all.first { $0.key == key } ?? all[0]
    }
}

/// 两端的映射都是纯函数，便于单测：UI 只读 `mode` / `accentKey`。
enum AppearanceMap {
    static func colorScheme(for mode: ThemeMode) -> ColorScheme? { mode.colorScheme }
    static func accent(for key: String) -> Color { AccentOption.resolve(key).color }
}

@MainActor
final class Appearance: ObservableObject {
    @Published var mode: ThemeMode {
        didSet { defaults.set(mode.rawValue, forKey: Keys.mode) }
    }
    @Published var accentKey: String {
        didSet { defaults.set(accentKey, forKey: Keys.accent) }
    }

    private let defaults = UserDefaults.standard
    private enum Keys {
        static let mode = "appearance.mode"
        static let accent = "appearance.accent"
    }

    init() {
        let raw = defaults.string(forKey: Keys.mode) ?? ThemeMode.system.rawValue
        mode = ThemeMode(rawValue: raw) ?? .system
        accentKey = AccentOption.resolve(defaults.string(forKey: Keys.accent) ?? "brand").key
    }

    var colorScheme: ColorScheme? { AppearanceMap.colorScheme(for: mode) }
    var accent: Color { AppearanceMap.accent(for: accentKey) }
}
