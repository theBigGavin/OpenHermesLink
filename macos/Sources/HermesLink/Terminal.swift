import Foundation
import SwiftUI
import SwiftTerm

/// 一台要 SSH 过去的主机。只存连接参数，**不存密码、不存私钥**：
/// 认证交给系统的 ssh（agent / keychain / known_hosts 都复用它），
/// 这样"App 里能连"和"终端里能连"是同一套信任关系，不会分裂成两份配置。
struct SshHost: Identifiable, Codable, Hashable {
    var id: String = UUID().uuidString
    var name: String
    var host: String
    var port: Int = 22
    var user: String = ""

    /// `ssh` 的参数。**不需要 `-tt`**：SwiftTerm 的 `LocalProcessTerminalView` 自己 forkpty，
    /// ssh 的 stdin/stdout 已经是 tty，远端的 PTY 由 ssh 自动分配（没有 PTY 就没有 vim/top）。
    /// 这里以前写着"用 -tt 强制分配"，注释与实现不符 —— 实现是对的，注释改掉。
    var arguments: [String] {
        var a: [String] = []
        if port != 22 { a += ["-p", String(port)] }
        a.append(user.isEmpty ? host : "\(user)@\(host)")
        return a
    }

    var label: String { "\(user.isEmpty ? host : "\(user)@\(host)")\(port == 22 ? "" : ":\(port)")" }
}

enum SshHostStore {
    static var file: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("HermesLink", isDirectory: true).appendingPathComponent("ssh-hosts.json")
    }

    static func load() -> [SshHost] {
        guard let data = try? Data(contentsOf: file) else { return [] }
        return (try? JSONDecoder().decode([SshHost].self, from: data)) ?? []
    }

    static func save(_ hosts: [SshHost]) {
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard let data = try? JSONEncoder().encode(hosts) else { return }
        try? data.write(to: file, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }
}

/// SwiftTerm 的本地进程视图：它自己开 PTY、转发按键、渲染 ANSI。
/// 进程就是系统 `/usr/bin/ssh` —— 不自己实现 SSH 协议，理由见 SshHost 的注释。
struct TerminalPane: NSViewRepresentable {
    let host: SshHost
    /// 会话结束（ssh 退出）时回调，用来把它从"运行中"列表里摘掉。
    var onExit: ((Int32) -> Void)?

    func makeNSView(context: Context) -> LocalProcessTerminalView {
        let view = LocalProcessTerminalView(frame: .zero)
        view.nativeBackgroundColor = NSColor(calibratedWhite: 0.06, alpha: 1)
        view.nativeForegroundColor = NSColor(calibratedWhite: 0.92, alpha: 1)
        view.font = NSFont.monospacedSystemFont(ofSize: 13, weight: .regular)
        view.processDelegate = context.coordinator
        view.startProcess(
            executable: "/usr/bin/ssh",
            args: host.arguments,
            environment: nil,
            execName: "/usr/bin/ssh"
        )
        return view
    }

    func updateNSView(_ nsView: LocalProcessTerminalView, context: Context) {}

    func makeCoordinator() -> Coordinator { Coordinator(onExit: onExit) }

    final class Coordinator: NSObject, LocalProcessTerminalViewDelegate {
        let onExit: ((Int32) -> Void)?
        init(onExit: ((Int32) -> Void)?) { self.onExit = onExit }

        func processTerminated(source: TerminalView, exitCode: Int32?) {
            onExit?(exitCode ?? -1)
        }

        func sizeChanged(source: LocalProcessTerminalView, newCols: Int, newRows: Int) {}
        func setTerminalTitle(source: LocalProcessTerminalView, title: String) {}
        func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}
    }
}

/// 终端页：左边主机列表（增删），右边当前会话。
struct TerminalView_: View {
    @EnvironmentObject private var state: AppState
    @State private var hosts: [SshHost] = SshHostStore.load()
    @State private var selected: SshHost?
    @State private var showAdd = false
    @State private var draft = SshHost(name: "", host: "")

    var body: some View {
        HSplitView {
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text(L10n.t("主机")).font(.headline)
                    Spacer()
                    Button { showAdd = true } label: { Image(systemName: "plus") }
                        .help(L10n.t("添加主机"))
                }
                .padding(Ux.spaceXs + 2)
                Divider()
                List(selection: $selected) {
                    ForEach(hosts) { h in
                        VStack(alignment: .leading, spacing: Ux.space2xs / 2) {
                            Text(h.name.isEmpty ? h.host : h.name)
                            Text(h.label).font(.caption2).foregroundStyle(.secondary)
                        }
                        .tag(h)
                        .contextMenu {
                            Button(L10n.t("删除"), role: .destructive) {
                                hosts.removeAll { $0.id == h.id }
                                SshHostStore.save(hosts)
                                if selected?.id == h.id { selected = nil }
                            }
                        }
                    }
                }
                .listStyle(.sidebar)
                if hosts.isEmpty {
                    EmptyState(
                        title: L10n.t("还没有主机"),
                        reason: L10n.t("点 + 添加，或用终端里的 ssh 直接连。")
                    )
                }
                Spacer()
            }
            .frame(minWidth: WindowMetrics.hostListMinWidth, maxWidth: WindowMetrics.hostListMaxWidth)

            if let host = selected {
                TerminalPane(host: host) { code in
                    state.banner = "ssh 会话结束（exit \(code)）"
                }
                .id(host.id)
            } else {
                EmptyState(
                    title: L10n.t("选一台主机开始会话"),
                    reason: L10n.t("认证走系统 ssh（agent/keychain/known_hosts），App 不保存任何密码或私钥。")
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .sheet(isPresented: $showAdd) {
            VStack(alignment: .leading, spacing: Ux.spaceXs + 2) {
                Text(L10n.t("添加主机")).font(.headline)
                TextField("名称（可留空）", text: $draft.name)
                TextField("地址（host 或 IP）", text: $draft.host)
                TextField("用户", text: $draft.user)
                TextField("端口", value: $draft.port, format: .number)
                HStack {
                    Spacer()
                    Button(L10n.t("取消")) { showAdd = false }
                    Button(L10n.t("添加")) {
                        // 端口 0 是明显的输入错误，归一成 22 而不是留一个连不上也不报错的配置。
                        if draft.port <= 0 { draft.port = 22 }
                        hosts.append(draft)
                        SshHostStore.save(hosts)
                        selected = draft
                        draft = SshHost(name: "", host: "")
                        showAdd = false
                    }
                    .keyboardShortcut(.defaultAction)
                    .disabled(draft.host.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .padding(Ux.spaceMd)
            .frame(width: WindowMetrics.formSheetWidth)
        }
    }
}
