import SwiftUI
import AppKit

/// 多端设计 token 的 **mac 侧镜像**。
///
/// 唯一真源是 Android 的 `app/src/main/java/cd/hermes/hermeslink/ui/DesignTokens.kt`
/// （`object Tokens` + `object Ux`，规格见 v0.2 UI 设计系统 §1）。这里不发明任何数字：
/// 每个常量都能在 Kotlin 里找到同名同值的一份，`tools/check_design_tokens.py` 会逐项对比，
/// 少一个、差一个都报红。
///
/// 为什么单独立一个文件而不是继续在视图里写字面量：多端一致性靠"记得抄"是保不住的 ——
/// mac 侧导航栏曾经比 Android 宽出 100pt（170 vs 64 的行高基准），一屏白白少一列内容。
enum Ux {
    // ---- 颜色 light / dark（与 Kotlin `0xAARRGGBB` 逐位一致）----
    static let surfaceLight: UInt32 = 0xFFFFFFFF
    static let surfaceDark: UInt32 = 0xFF111311
    static let surfaceContainerLight: UInt32 = 0xFFF4F6F3
    static let surfaceContainerDark: UInt32 = 0xFF1B1E1B
    static let surfaceRaisedLight: UInt32 = 0xFFFFFFFF
    static let surfaceRaisedDark: UInt32 = 0xFF232623
    static let onSurfaceLight: UInt32 = 0xFF1A1C1A
    static let onSurfaceDark: UInt32 = 0xFFE2E3E0
    static let onSurfaceVariantLight: UInt32 = 0xFF5C615C
    static let onSurfaceVariantDark: UInt32 = 0xFFC0C6BF
    static let primaryLight: UInt32 = 0xFF3E6B35
    static let primaryDark: UInt32 = 0xFFA6D38F
    static let onPrimaryLight: UInt32 = 0xFFFFFFFF
    static let onPrimaryDark: UInt32 = 0xFF1A2E14
    static let primaryContainerLight: UInt32 = 0xFFDFF5D2
    static let primaryContainerDark: UInt32 = 0xFF2C4A24
    static let attentionLight: UInt32 = 0xFFB35C00
    static let attentionDark: UInt32 = 0xFFFFB77C
    static let dangerLight: UInt32 = 0xFFB3261E
    static let dangerDark: UInt32 = 0xFFF2B8B5
    static let liveLight: UInt32 = 0xFF2E6B5E
    static let liveDark: UInt32 = 0xFF7BD8C4
    static let outlineVariantLight: UInt32 = 0xFFDDE3DB
    static let outlineVariantDark: UInt32 = 0xFF2E332E

    // ---- 间距（SPACE_*）----
    static let space2xs: CGFloat = 4
    static let spaceXs: CGFloat = 8
    static let spaceSm: CGFloat = 12
    static let spaceMd: CGFloat = 16
    static let spaceLg: CGFloat = 24
    static let spaceXl: CGFloat = 32

    // ---- 行高 ----
    /// 列表行最小高度（Kotlin `ROW_MIN`）。也是导航栏宽度：一个图标的触摸目标就是这个尺寸。
    static let rowMin: CGFloat = 64
    /// 设置页两级目录的行高（Kotlin `ROW_COMPACT`）。
    static let rowCompact: CGFloat = 48

    // ---- 圆角（RADIUS_*）----
    static let radiusControl: CGFloat = 4
    static let radiusField: CGFloat = 8
    static let radiusCard: CGFloat = 12
    static let radiusSheet: CGFloat = 16

    // ---- 字号 / 行高（*_SP / *_LINE）----
    static let displaySp: CGFloat = 28
    static let displayLine: CGFloat = 34
    static let titleLgSp: CGFloat = 22
    static let titleLgLine: CGFloat = 28
    static let titleSp: CGFloat = 16
    static let titleLine: CGFloat = 22
    static let bodySp: CGFloat = 15
    static let bodyLine: CGFloat = 22
    static let bodySmSp: CGFloat = 13
    static let bodySmLine: CGFloat = 18
    static let labelSp: CGFloat = 12
    static let labelLine: CGFloat = 16
    static let codeSp: CGFloat = 13
    static let codeLine: CGFloat = 20

    /// 中文行高统一 1.45×（Kotlin `CJK_LINE_FACTOR`；上面的行高已经按它算好）。
    static let cjkLineFactor: CGFloat = 1.45

    /// 1pt 分隔/描边线宽（Kotlin `Ux.hairline`）。卡片描边与列表分隔线共用。
    static let hairline: CGFloat = CGFloat(1)

    // ---- 字重（Kotlin 把 400/500/600 写在 TextStyle 里；这里给它们命名，复合项引用同一份）----
    static var weightRegular: Font.Weight { .regular }
    static var weightMedium: Font.Weight { .medium }
    static var weightSemibold: Font.Weight { .semibold }

    // ---- 复合排版（Android `TextStyle` 组合语义）----
    // 字号 / 行高 / 字重 / 等宽各自来自上面的 token，不在这里另写数字。
    static let display = style(displaySp, displayLine, weightSemibold)
    static let titleLg = style(titleLgSp, titleLgLine, weightSemibold)
    static let title = style(titleSp, titleLine, weightSemibold)
    static let body = style(bodySp, bodyLine, weightRegular)
    static let bodySm = style(bodySmSp, bodySmLine, weightRegular)
    static let label = style(labelSp, labelLine, weightMedium)
    static let code = style(codeSp, codeLine, weightRegular, mono: true)

    /// Material `Typography` 在 mac 侧的对应物：只映射两端实际用到的层级。
    static let typography = TypeScale(
        displayLarge: display,
        titleLarge: titleLg,
        titleMedium: title,
        bodyLarge: body,
        bodyMedium: body,
        bodySmall: bodySm,
        labelLarge: label,
        labelMedium: label,
        labelSmall: label
    )

    // ---- 颜色访问器：同一份色值按 light/dark 解析，不在视图里再写一遍 ----
    /// 纯函数返回的 `0xAARRGGBB` 值还原成 `Color`（如 `chipColors` 的单测接口）。
    static func color(raw: UInt32) -> Color {
        Color(hex: raw)
    }

    static func color(light: UInt32, dark: UInt32, scheme: ColorScheme) -> Color {
        Color(hex: scheme == .dark ? dark : light)
    }

    static func color(light: UInt32, dark: UInt32, mode: ThemeMode) -> Color {
        Color(hex: isDark(mode) ? dark : light)
    }

    static func surface(_ scheme: ColorScheme) -> Color {
        color(light: surfaceLight, dark: surfaceDark, scheme: scheme)
    }
    /// surface 的**原始色值**（0xAARRGGBB）：给判据做色值比对用 —— `Color` 不保证 Equatable，
    /// 单测一律比色值，不比 `Color` 实例（与 `chipColors` 单测同一口径）。
    static func surfaceRaw(_ scheme: ColorScheme) -> UInt32 {
        scheme == .dark ? surfaceDark : surfaceLight
    }
    static func surfaceContainer(_ scheme: ColorScheme) -> Color {
        color(light: surfaceContainerLight, dark: surfaceContainerDark, scheme: scheme)
    }
    static func surfaceRaised(_ scheme: ColorScheme) -> Color {
        color(light: surfaceRaisedLight, dark: surfaceRaisedDark, scheme: scheme)
    }
    static func onSurface(_ scheme: ColorScheme) -> Color {
        color(light: onSurfaceLight, dark: onSurfaceDark, scheme: scheme)
    }
    static func onSurfaceVariant(_ scheme: ColorScheme) -> Color {
        color(light: onSurfaceVariantLight, dark: onSurfaceVariantDark, scheme: scheme)
    }
    static func primary(_ scheme: ColorScheme) -> Color {
        color(light: primaryLight, dark: primaryDark, scheme: scheme)
    }
    static func onPrimary(_ scheme: ColorScheme) -> Color {
        color(light: onPrimaryLight, dark: onPrimaryDark, scheme: scheme)
    }
    static func primaryContainer(_ scheme: ColorScheme) -> Color {
        color(light: primaryContainerLight, dark: primaryContainerDark, scheme: scheme)
    }
    static func attention(_ scheme: ColorScheme) -> Color {
        color(light: attentionLight, dark: attentionDark, scheme: scheme)
    }
    static func danger(_ scheme: ColorScheme) -> Color {
        color(light: dangerLight, dark: dangerDark, scheme: scheme)
    }
    static func live(_ scheme: ColorScheme) -> Color {
        color(light: liveLight, dark: liveDark, scheme: scheme)
    }
    static func outlineVariant(_ scheme: ColorScheme) -> Color {
        color(light: outlineVariantLight, dark: outlineVariantDark, scheme: scheme)
    }

    static func surface(_ mode: ThemeMode) -> Color {
        color(light: surfaceLight, dark: surfaceDark, mode: mode)
    }
    static func surfaceContainer(_ mode: ThemeMode) -> Color {
        color(light: surfaceContainerLight, dark: surfaceContainerDark, mode: mode)
    }
    static func surfaceRaised(_ mode: ThemeMode) -> Color {
        color(light: surfaceRaisedLight, dark: surfaceRaisedDark, mode: mode)
    }
    static func onSurface(_ mode: ThemeMode) -> Color {
        color(light: onSurfaceLight, dark: onSurfaceDark, mode: mode)
    }
    static func onSurfaceVariant(_ mode: ThemeMode) -> Color {
        color(light: onSurfaceVariantLight, dark: onSurfaceVariantDark, mode: mode)
    }
    static func primary(_ mode: ThemeMode) -> Color {
        color(light: primaryLight, dark: primaryDark, mode: mode)
    }
    static func onPrimary(_ mode: ThemeMode) -> Color {
        color(light: onPrimaryLight, dark: onPrimaryDark, mode: mode)
    }
    static func primaryContainer(_ mode: ThemeMode) -> Color {
        color(light: primaryContainerLight, dark: primaryContainerDark, mode: mode)
    }
    static func attention(_ mode: ThemeMode) -> Color {
        color(light: attentionLight, dark: attentionDark, mode: mode)
    }
    static func danger(_ mode: ThemeMode) -> Color {
        color(light: dangerLight, dark: dangerDark, mode: mode)
    }
    static func live(_ mode: ThemeMode) -> Color {
        color(light: liveLight, dark: liveDark, mode: mode)
    }
    static func outlineVariant(_ mode: ThemeMode) -> Color {
        color(light: outlineVariantLight, dark: outlineVariantDark, mode: mode)
    }

    /// `.system` 解析成当前 App 外观；没有 NSApp（单测）时按浅色处理。
    private static func isDark(_ mode: ThemeMode) -> Bool {
        switch mode {
        case .dark: return true
        case .light: return false
        case .system:
            return NSApp?.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        }
    }

    private static func style(
        _ size: CGFloat,
        _ line: CGFloat,
        _ weight: Font.Weight,
        mono: Bool = false
    ) -> TypeStyle {
        TypeStyle(size: size, line: line, weight: weight, design: mono ? .monospaced : .default)
    }
}

/// 内容页统一背景（M-386）：对话页与决策面板各有**一条命名入口**，两条都取自主题 `Ux.surface`。
///
/// 为什么不是让视图直接写 `Ux.surface(scheme)`：不变量是「面板背景 == 对话页背景」，要能被
/// 判据断言成一条等式（`PanelBackgroundTests`）；两处各自抄一个色值，抄歪一个没人发现。
/// macOS 的 `.sheet` 默认材质会把面板染成另一层灰，这正是 M-386 报的「差太远」。
enum ContentBackground {
    /// 对话页（聊天正文）背景。
    static func chat(_ scheme: ColorScheme) -> Color { Ux.surface(scheme) }
    /// 决策面板背景 —— 必须与 `chat` 同值（同一套主题 surface）。
    static func decisionPanel(_ scheme: ColorScheme) -> Color { Ux.surface(scheme) }

    /// 两条入口的**原始色值**：判据只比这两个数（`Color` 不保证 Equatable）。
    static func chatRaw(_ scheme: ColorScheme) -> UInt32 { Ux.surfaceRaw(scheme) }
    static func decisionPanelRaw(_ scheme: ColorScheme) -> UInt32 { Ux.surfaceRaw(scheme) }
}

/// Android `TextStyle` 的 mac 镜像：字号 + 行高 + 字重 + 字体族。
struct TypeStyle {
    let size: CGFloat
    let line: CGFloat
    let weight: Font.Weight
    let design: Font.Design

    var font: Font { .system(size: size, weight: weight, design: design) }
}

/// Android `Typography` 的 mac 镜像（只保留两端实际使用的层级）。
struct TypeScale {
    let displayLarge: TypeStyle
    let titleLarge: TypeStyle
    let titleMedium: TypeStyle
    let bodyLarge: TypeStyle
    let bodyMedium: TypeStyle
    let bodySmall: TypeStyle
    let labelLarge: TypeStyle
    let labelMedium: TypeStyle
    let labelSmall: TypeStyle
}
