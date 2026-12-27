import Foundation
import SwiftUI
import AppKit

/// 智能交接（0.6.2）：开关/模型配置的读写 + 认领/忽略 + 30s 对账。
///
/// 执行权在网关，客户端只认领与显示；这里搬出来是为了让"交接"能独立演进。
extension AppState {
    // MARK: - 智能交接

    /// 读网关的交接设置（开关 + 按节点模型）。多设备共享：手机上改过，这里也要看到。
    func refreshHandoffConfig() async {
        guard let api, let cfg = try? await api.handoffConfig() else { return }
        handoffEnabled = cfg.enabled
        handoffModels = cfg.models
        Log.info("handoff", "config: enabled=\(cfg.enabled) nodes=\(cfg.models.count)")
    }

    /// 写回网关。成功返回 nil；失败返回给界面看的文案（不做静默成功）。
    func saveHandoff(enabled: Bool, models: [String: String]) async -> String? {
        guard let api else { return "未连接" }
        do {
            try await api.setHandoffConfig(enabled: enabled, models: models)
            handoffEnabled = enabled
            handoffModels = models
            Log.info("handoff", "config saved: enabled=\(enabled) nodes=\(models.count)")
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    /// 点「立即交接」：本地先占位，再向网关认领（CAS）。输了说明别的设备正在租约内跑。
    /// 本地占位必须在往返**之前**——网关会把 `handoff.running` 也广播给本机，那时 step 还是 nil，
    /// 横幅就会翻成「已在其他端处理」。
    func startHandoff(node: String, profile: String) async {
        let key = HandoffMirror.key(node, profile)
        guard handoff.step(key) == nil else { return }
        handoff.claim(key)
        guard let api else { handoff.claimLost(key); return }
        do {
            if try await api.startHandoff(node: node, profile: profile) {
                Log.info("handoff", "claimed key=\(key)（执行在网关）")
            } else {
                handoff.claimLost(key)
                Log.info("handoff", "claim lost key=\(key)（别的设备在租约内）")
            }
        } catch {
            handoff.claimLost(key)
            banner = "交接未能开始：\(error.localizedDescription)"
        }
    }

    /// 忽略：本地清 + 服务端 resolve，让每台设备的横幅一起消失。
    func dismissHandoff(node: String, profile: String) {
        let key = HandoffMirror.key(node, profile)
        handoff.dismiss(key)
        Task { try? await api?.resolveHandoff(node: node, profile: profile) }
    }

    /// 某节点上报的模型清单（设置页「按节点选模型」用）。
    func models(for node: String) async -> [(label: String, models: [String])] {
        guard let api else { return [] }
        return (try? await api.models(node: node)) ?? []
    }

    /// 30 秒一次的对账：帧会漏（离线、重连窗口），联系人载荷里的 `handoff_state` 是权威值。
    /// 与 Android 的 TTL 30s 一次 REST 对账同一个目的。
    func startHandoffReconcile() {
        handoffTask?.cancel()
        handoffTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 30_000_000_000)
                guard let self else { return }
                await self.reconcileHandoff()
            }
        }
    }

    private func reconcileHandoff() async {
        guard status == .online, let api, let rows = try? await api.contacts() else { return }
        handoff.applyContacts(rows.map { ($0.id, $0.handoffState) })
        for i in contacts.indices {
            if let r = rows.first(where: { $0.id == contacts[i].id }) {
                contacts[i].handoffState = r.handoffState
            }
        }
    }

}
