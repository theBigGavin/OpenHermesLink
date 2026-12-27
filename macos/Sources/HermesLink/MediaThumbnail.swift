import SwiftUI
import AppKit

/// 缩略图的显示态（纯值，单测直接打）：**失败必须可见**，不许无限转圈（M-422）。
enum MediaThumbnailPhase: Equatable {
    case loading
    case loaded
    case failed(String)
}

/// 附件缩略图：**缓存优先**（#369），下载由后台台账持有（#374）。
///
/// 取代直接吃签名 URL 的 `AsyncImage` —— 那个组件每次重绘/滚动都会重新打网关（点开一次下载一次，
/// profile 详情页网格同理）。这里统一走 `state.imageBytes`：命中本地缓存连网关都不碰；
/// 未命中走后台下载，离开/滚动不打断，重进看得到同一份进度。
///
/// `mediaId` 必须是**裸 id**（网关 `/api/v1/media/url` 只认裸 id）；调用点手上只有 `/m/<id>` URL 时
/// 用 `GatewayAPI.bareMediaId` 解析，别原样传（M-422：实测 30 分钟 433 次 400 `bad media_id`）。
///
/// 失败可见（M-422）：拿到非 200 / 拿不到地址 / 解码失败时给错误面 + 重试入口，而不是一直转圈。
struct MediaThumbnail: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.colorScheme) private var scheme
    let mediaId: String
    /// 载入后按这个方式摆放（缩略图/网格）。
    var mode: ContentMode = .fit
    @State private var image: NSImage?
    /// 字节拿到了但不是图片（解码失败）—— 也算失败态，不再转圈。
    @State private var decodeFailed = false
    /// 重试计数：换一个 `.task(id:)` 触发重新 `load`。
    @State private var attempt = 0

    private var phase: MediaThumbnailPhase {
        MediaThumbnail.phase(hasImage: image != nil, decodeFailed: decodeFailed,
                             job: state.mediaJob(mediaId))
    }

    var body: some View {
        ZStack {
            switch phase {
            case .loaded:
                if let image {
                    Image(nsImage: image)
                        .resizable()
                        .interpolation(.high)
                        .aspectRatio(contentMode: mode)
                }
            case .failed(let reason):
                failure(reason)
            case .loading:
                Rectangle().fill(Color.secondary.opacity(0.12))
                ProgressView().controlSize(.small)
            }
        }
        .task(id: "\(mediaId)#\(attempt)") { await load() }
    }

    private func load() async {
        guard image == nil else { return }
        guard let data = await state.imageBytes(mediaId) else { return }
        if let decoded = NSImage(data: data) {
            image = decoded
        } else {
            decodeFailed = true
        }
    }

    private func failure(_ reason: String) -> some View {
        VStack(spacing: Ux.space2xs) {
            Image(systemName: "exclamationmark.triangle")
                .foregroundStyle(Ux.danger(scheme))
            Text(reason).font(Ux.label.font).lineLimit(2).multilineTextAlignment(.center)
            Button(L10n.t("重试")) {
                decodeFailed = false
                attempt += 1
            }
        }
        .padding(Ux.space2xs)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .foregroundStyle(Ux.onSurfaceVariant(scheme))
    }

    /// 显示态判定（纯函数）：有图 → loaded；解码失败 / 台账里失败 → failed；否则 loading。
    static func phase(hasImage: Bool, decodeFailed: Bool, job: MediaDownload?) -> MediaThumbnailPhase {
        if hasImage { return .loaded }
        if decodeFailed { return .failed(L10n.t("图片解码失败")) }
        if let failure = job?.failure { return .failed(failure.reason) }
        return .loading
    }
}
