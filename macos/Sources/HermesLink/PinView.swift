import SwiftUI

/// 锁屏：盖住整个窗口。与 Android 的 `LockScreen` 对齐 —— 灰色底、一个输入框、
/// 输满已存的位数就自动提交（只存长度，不存 PIN 本身）。
struct PinLockView: View {
    @EnvironmentObject private var state: AppState
    @State private var input = ""
    @State private var message: String?
    @FocusState private var focused: Bool

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .ignoresSafeArea()
            VStack(spacing: Ux.spaceMd) {
                Image(systemName: "lock.fill")
                    .font(.system(size: 34, weight: .regular))
                    .foregroundStyle(.secondary)
                Text(L10n.t("已锁定"))
                    .font(.title3.weight(.semibold))
                Text(L10n.t("输入 PIN 解锁"))
                    .font(.callout)
                    .foregroundStyle(.secondary)

                SecureField("PIN", text: $input)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: WindowMetrics.pinFieldWidth)
                    .multilineTextAlignment(.center)
                    .focused($focused)
                    .onSubmit(submit)
                    .onChange(of: input) { _, now in
                        // 输满就提交：位数是元数据（PinStore 只存长度）。
                        if let n = state.pin.pinLength, now.count >= n { submit() }
                    }

                if let message {
                    Text(message).font(.callout).foregroundStyle(.red)
                }

                Button(L10n.t("解锁"), action: submit)
                    .keyboardShortcut(.return, modifiers: [])
                    .disabled(input.isEmpty)

                Button(L10n.t("退出 App")) { NSApp.terminate(nil) }
                    .buttonStyle(.plain)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(Ux.spaceLg + Ux.space2xs)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Ux.radiusCard + 2))
            .overlay(RoundedRectangle(cornerRadius: Ux.radiusCard + 2).stroke(Color.secondary.opacity(0.2)))
        }
        .onAppear { focused = true }
    }

    private func submit() {
        switch state.unlock(with: input) {
        case .ok:
            message = nil
            input = ""
        case .wrong(let left):
            message = "PIN 不正确（还可试 \(left) 次）"
            input = ""
        case .cooling(let secs):
            message = "尝试过多，请 \(secs) 秒后再试"
            input = ""
        }
    }
}

/// 设置 / 修改 PIN。与 Android `SetPinScreen` 一致：两次输入一致、至少 4 位数字。
struct PinSetupSheet: View {
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var first = ""
    @State private var second = ""
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Ux.spaceSm) {
            Text(L10n.t("设置 PIN")).font(.headline)
            Text(L10n.t("至少 4 位数字。PIN 只以哈希形式保存在本机，不参与任何网络请求。"))
                .font(.caption)
                .foregroundStyle(.secondary)
            SecureField(L10n.t("输入 PIN"), text: $first)
            SecureField(L10n.t("再输一次"), text: $second)
            if let error { Text(error).font(.caption).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button(L10n.t("取消")) { dismiss() }
                Button(L10n.t("保存")) { save() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(first.count < 4 || second.count < 4)
            }
        }
        .padding(Ux.spaceMd + Ux.space2xs)
        .frame(width: WindowMetrics.pinSheetWidth)
    }

    private func save() {
        guard first == second else { error = L10n.t("两次输入不一致"); return }
        guard first.count >= 4, first.allSatisfy(\.isNumber) else {
            error = L10n.t("PIN 需为至少 4 位数字")
            return
        }
        state.pin.setPin(first)
        error = nil
        dismiss()
    }
}
