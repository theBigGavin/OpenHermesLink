import SwiftUI
import CoreTransferable

struct MiniAppEditGrid: View {
    let apps: [MiniApp]
    let hiddenApps: [MiniApp]
    @Binding var editMode: Bool
    @Binding var wiggleEnabled: Bool

    let onOpen: (MiniApp) -> Void
    let onDelete: (MiniApp) -> Void
    let onReorder: (String, String) -> Void
    let onAdd: (String, String) -> Void
    let onRestore: (String) -> Void
    let onRestoreAll: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showAdd = false
    @State private var showHidden = false
    @State private var newTitle = ""
    @State private var newURL = ""
    @State private var longPressedApp: String?

    private let columns = [GridItem(.adaptive(minimum: 220), spacing: Ux.spaceSm)]
    private var animating: Bool { wiggleEnabled && !reduceMotion }

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            HStack(spacing: Ux.spaceXs) {
                Button(editMode ? L10n.t("完成") : L10n.t("编辑")) {
                    withAnimation {
                        editMode.toggle()
                    }
                }
                .buttonStyle(.plain)
                .foregroundStyle(.tint)

                if editMode {
                    Toggle(L10n.t("抖动"), isOn: $wiggleEnabled)
                        .toggleStyle(.switch)
                        .controlSize(.mini)
                }

                Spacer()

                if editMode {
                    Text(L10n.t("点空白处退出编辑"))
                        .font(.system(size: Ux.labelSp))
                        .foregroundStyle(.secondary)
                }
            }

            LazyVGrid(columns: columns, alignment: .leading, spacing: Ux.spaceSm) {
                ForEach(apps) { app in
                    cell(for: app)
                }
                if editMode {
                    addTile
                    if !hiddenApps.isEmpty {
                        restoreTile
                    }
                }
            }
            .contentShape(Rectangle())
            .onTapGesture {
                guard editMode else { return }
                withAnimation {
                    editMode = false
                }
            }
        }
        .sheet(isPresented: $showAdd) {
            addSheet
        }
        .sheet(isPresented: $showHidden) {
            hiddenSheet
        }
        .onChange(of: editMode) { _, editing in
            if !editing { longPressedApp = nil }
        }
    }

    @ViewBuilder
    private func cell(for app: MiniApp) -> some View {
        if editMode {
            MiniAppTile(app: app, editing: true, wiggle: animating,
                        phase: MiniAppLayout.stableHash(app.id) & 1 == 0)
                .overlay(alignment: .topLeading) {
                    Button {
                        onDelete(app)
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: Ux.titleSp))
                            .symbolRenderingMode(.palette)
                            .foregroundStyle(.white, .black.opacity(0.75))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(L10n.t("删除"))
                    .offset(x: -Ux.space2xs, y: -Ux.space2xs)
                }
                .draggable(app.id) {
                    MiniAppTile(app: app, editing: false, wiggle: false, phase: false)
                        .frame(width: Ux.rowMin * 3)
                }
                .dropDestination(for: String.self) { items, _ in
                    guard let from = items.first else { return false }
                    onReorder(from, app.id)
                    return true
                }
        } else {
            MiniAppTile(app: app, editing: false, wiggle: false, phase: false)
                .contentShape(Rectangle())
                .onTapGesture {
                    if longPressedApp == app.id {
                        longPressedApp = nil
                        return
                    }
                    onOpen(app)
                }
                .onLongPressGesture(minimumDuration: 0.5) {
                    longPressedApp = app.id
                    withAnimation {
                        editMode = true
                    }
                }
        }
    }

    private var addTile: some View {
        Button {
            newTitle = ""
            newURL = ""
            showAdd = true
        } label: {
            VStack(spacing: Ux.spaceXs) {
                ZStack {
                    RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous)
                        .stroke(Color.secondary.opacity(0.5), lineWidth: 1.5)
                    Image(systemName: "plus")
                        .font(.system(size: Ux.titleLgSp))
                        .foregroundStyle(.secondary)
                }
                .frame(width: Ux.rowMin, height: Ux.rowMin)
                Text(L10n.t("添加"))
                    .font(.system(size: Ux.bodySmSp, weight: .semibold))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(L10n.t("添加小应用"))
    }

    private var restoreTile: some View {
        Button {
            showHidden = true
        } label: {
            VStack(spacing: Ux.spaceXs) {
                ZStack {
                    RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous)
                        .fill(Color.secondary.opacity(0.12))
                    Image(systemName: "arrow.uturn.backward")
                        .font(.system(size: Ux.titleLgSp))
                        .foregroundStyle(.secondary)
                }
                .frame(width: Ux.rowMin, height: Ux.rowMin)
                Text("\(L10n.t("恢复")) \(hiddenApps.count)")
                    .font(.system(size: Ux.bodySmSp, weight: .semibold))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(L10n.t("已隐藏"))
    }

    private var addSheet: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            Text(L10n.t("添加小应用")).font(.system(size: Ux.titleSp, weight: .semibold))
            TextField(L10n.t("名称"), text: $newTitle)
            TextField(L10n.t("地址"), text: $newURL)
            HStack {
                Spacer()
                Button(L10n.t("取消")) { showAdd = false }
                Button(L10n.t("添加")) {
                    let url = newURL.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !url.isEmpty else { return }
                    onAdd(newTitle, url)
                    showAdd = false
                }
                .disabled(newURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(Ux.spaceLg)
        .frame(width: Ux.rowMin * 6)
    }

    private var hiddenSheet: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            Text(L10n.t("已隐藏")).font(.system(size: Ux.titleSp, weight: .semibold))
            if hiddenApps.isEmpty {
                EmptyState(
                    title: L10n.t("没有已隐藏的小应用"),
                    reason: L10n.t("隐藏后的小应用会在这里，随时可以恢复。")
                )
                Spacer()
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: Ux.spaceXs) {
                        ForEach(hiddenApps) { app in
                            HStack(spacing: Ux.spaceXs) {
                                Text(app.title).lineLimit(1)
                                Text(app.node)
                                    .font(.system(size: Ux.labelSp))
                                    .foregroundStyle(.secondary)
                                Spacer()
                                Button(L10n.t("恢复")) {
                                    onRestore(app.id)
                                    if hiddenApps.count <= 1 { showHidden = false }
                                }
                                .buttonStyle(.plain)
                                .foregroundStyle(.tint)
                            }
                            Divider()
                        }
                    }
                }
            }
            HStack {
                Button(L10n.t("全部恢复")) {
                    onRestoreAll()
                    showHidden = false
                }
                .disabled(hiddenApps.isEmpty)
                Spacer()
                Button(L10n.t("完成")) { showHidden = false }
            }
        }
        .padding(Ux.spaceLg)
        .frame(width: Ux.rowMin * 6, height: Ux.rowMin * 4)
    }
}

private struct MiniAppTile: View {
    let app: MiniApp
    let editing: Bool
    let wiggle: Bool
    let phase: Bool

    @State private var swing = false

    private var angle: Double {
        guard wiggle else { return 0 }
        let base: Double = phase ? 1.2 : -1.2
        return swing ? base : -base
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.space2xs) {
            HStack(spacing: Ux.spaceXs) {
                ZStack {
                    RoundedRectangle(cornerRadius: Ux.radiusField, style: .continuous)
                        .fill(Color.secondary.opacity(0.12))
                    Text(String(app.title.prefix(1)))
                        .font(.system(size: Ux.titleSp, weight: .semibold))
                }
                .frame(width: Ux.rowCompact, height: Ux.rowCompact)

                VStack(alignment: .leading, spacing: Ux.space2xs / 2) {
                    Text(app.title)
                        .font(.system(size: Ux.bodySp, weight: .semibold))
                        .lineLimit(1)
                    Text(app.browserURL.replacingOccurrences(of: "https://", with: ""))
                        .font(.system(size: Ux.labelSp))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            if !app.node.isEmpty {
                Text(app.node)
                    .font(.system(size: Ux.labelSp))
                    .foregroundStyle(.tertiary)
                    .lineLimit(1)
            }
        }
        .padding(Ux.spaceSm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(editing ? 0.12 : 0.08))
        .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard, style: .continuous))
        .rotationEffect(.degrees(angle))
        .animation(wiggle ? .easeInOut(duration: 0.16).repeatForever(autoreverses: true) : .default,
                   value: swing)
        .onAppear {
            if wiggle { swing = true }
        }
        .onChange(of: wiggle) { _, on in
            swing = on
        }
    }
}
