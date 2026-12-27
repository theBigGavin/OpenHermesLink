import SwiftUI
import AppKit

/// 「关于」页顶部标识的图标来源。
///
/// 只用打包进 `Contents/Resources/AppIcon.icns` 的那一份（`tools/make_app.sh` 从
/// `macos/AppIcon.icns` 复制），不另生成一套图：Dock / 通知横幅 / 关于页必须看起来是同一个产品。
enum AboutIcon {
    static func load(bundle: Bundle = .main) -> NSImage? {
        if let url = bundle.url(forResource: "AppIcon", withExtension: "icns"),
           let image = NSImage(contentsOf: url) {
            return image
        }
        return NSImage(named: "AppIcon")
    }

    /// 单测读取仓库里的同一份 icns（`macos/AppIcon.icns`），验证它真能解码出像素。
    static func load(contentsOf url: URL) -> NSImage? {
        NSImage(contentsOf: url)
    }
}

/// 关于页顶部：72pt 圆角方块 + 56pt 图标 + 产品名 + 一句定位。
/// 结构与 Android `SettingsScreen.kt:2068 AboutHeader()` 同构成分、同尺寸（`AboutMetrics`）。
struct AboutHeader: View {
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                RoundedRectangle(cornerRadius: AboutMetrics.iconRadius, style: .continuous)
                    .fill(Ux.color(raw: AboutMetrics.iconBackground))
                if let icon = AboutIcon.load() {
                    Image(nsImage: icon)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: AboutMetrics.iconGlyph, height: AboutMetrics.iconGlyph)
                        .accessibilityIdentifier("about-icon-glyph")
                }
            }
            .frame(width: AboutMetrics.iconBox, height: AboutMetrics.iconBox)
            .clipShape(RoundedRectangle(cornerRadius: AboutMetrics.iconRadius, style: .continuous))
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("about-icon")

            Text("HermesLink")
                .font(Ux.typography.titleMedium.font)
                .padding(.top, Ux.spaceSm)

            Text(L10n.t("私有、自托管的智能体通道"))
                .font(Ux.typography.bodySmall.font)
                .foregroundStyle(Ux.onSurfaceVariant(scheme))
                .multilineTextAlignment(.center)
                .padding(.top, Ux.space2xs)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, Ux.spaceSm)
    }
}
