import SwiftUI
import Combine

/// 把 GatewayLink 的状态转发到 SwiftUI，并在连接前把网关三要素落进 UserDefaults
/// （骨架阶段不做配对页，先用可编辑文本框；配对流程照搬 macOS 端后再替换）。
@MainActor
final class LinkViewModel: ObservableObject {
    @Published var base: String
    @Published var deviceId: String
    @Published var secret: String
    @Published var status: String = "未连接"
    @Published var event: String = ""

    private var link: GatewayLink?
    private var bag = Set<AnyCancellable>()

    init() {
        let c = AppConfig.load()
        base = c.base
        deviceId = c.deviceId
        secret = c.secret
    }

    func connect() {
        let d = UserDefaults.standard
        d.set(base, forKey: AppConfig.baseKey)
        d.set(deviceId, forKey: AppConfig.deviceIdKey)
        d.set(secret, forKey: AppConfig.secretKey)

        link?.stop()
        bag.removeAll()
        let l = GatewayLink(
            config: AppConfig(base: base, deviceId: deviceId, secret: secret),
            subscriptions: [],
            clientId: "ios_skeleton",
            appVersion: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.0.0"
        )
        link = l
        l.$status.receive(on: RunLoop.main).sink { [weak self] s in self?.status = s.label }.store(in: &bag)
        l.$lastEvent.receive(on: RunLoop.main).sink { [weak self] e in self?.event = e }.store(in: &bag)
        l.start()
    }
}

struct ContentView: View {
    @StateObject private var model = LinkViewModel()

    var body: some View {
        NavigationStack {
            Form {
                Section("网关") {
                    TextField("base（https://…）", text: $model.base)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("deviceId（d_…）", text: $model.deviceId)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("secret", text: $model.secret)
                    Button("保存并连接") { model.connect() }
                }
                Section("状态") {
                    LabeledContent("链路", value: model.status)
                    Text(model.event)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("HermesLink")
        }
    }
}
