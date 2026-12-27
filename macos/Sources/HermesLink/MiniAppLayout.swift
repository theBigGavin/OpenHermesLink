import Foundation

struct MiniAppRecord: Codable, Equatable {
    var slug: String
    var title: String
    var url: String
    var node: String
    var icon: String
    var runtime: String
    var publicUrl: String

    init(slug: String, title: String, url: String, node: String,
         icon: String = "", runtime: String = "web", publicUrl: String = "") {
        self.slug = slug
        self.title = title
        self.url = url
        self.node = node
        self.icon = icon
        self.runtime = runtime
        self.publicUrl = publicUrl
    }

    init(app: MiniApp) {
        self.init(slug: app.slug, title: app.title, url: app.url, node: app.node,
                  icon: app.icon, runtime: app.runtime, publicUrl: app.publicUrl)
    }

    var miniApp: MiniApp {
        MiniApp(slug: slug, title: title, url: url, node: node,
                icon: icon, runtime: runtime, publicUrl: publicUrl)
    }
}

enum MiniAppRestoreResult: Equatable {
    case notHidden
    case original(index: Int)
    case appended(index: Int)
}

struct MiniAppLayout: Codable, Equatable {
    static let localNode = "本地"

    var order: [String]
    var hidden: Set<String>
    var hiddenIndex: [String: Int]
    var custom: [MiniAppRecord]

    init() {
        order = []
        hidden = []
        hiddenIndex = [:]
        custom = []
    }

    private enum CodingKeys: String, CodingKey {
        case order, hidden, hiddenIndex, custom
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        order = try c.decodeIfPresent([String].self, forKey: .order) ?? []
        hidden = try c.decodeIfPresent(Set<String>.self, forKey: .hidden) ?? []
        hiddenIndex = try c.decodeIfPresent([String: Int].self, forKey: .hiddenIndex) ?? [:]
        custom = try c.decodeIfPresent([MiniAppRecord].self, forKey: .custom) ?? []
    }

    static func key(of app: MiniApp) -> String { "\(app.node)/\(app.slug)" }

    func key(of app: MiniApp) -> String { Self.key(of: app) }

    private static func key(of record: MiniAppRecord) -> String { "\(record.node)/\(record.slug)" }

    func all(manifest: [MiniApp]) -> [MiniApp] {
        var seen = Set<String>()
        var result: [MiniApp] = []
        for app in manifest + custom.map(\.miniApp) {
            if seen.insert(key(of: app)).inserted {
                result.append(app)
            }
        }
        return result
    }

    func merge(manifest: [MiniApp]) -> [MiniApp] {
        let positions = Dictionary(order.enumerated().map { ($1, $0) },
                                   uniquingKeysWith: { first, _ in first })
        let visible = all(manifest: manifest).enumerated()
            .filter { !hidden.contains(key(of: $0.element)) }
        return visible.sorted { lhs, rhs in
            let left = positions[key(of: lhs.element)] ?? Int.max
            let right = positions[key(of: rhs.element)] ?? Int.max
            if left != right { return left < right }
            return lhs.offset < rhs.offset
        }.map(\.element)
    }

    func hiddenApps(manifest: [MiniApp]) -> [MiniApp] {
        all(manifest: manifest).filter { hidden.contains(key(of: $0)) }
    }

    mutating func setOrder(_ keys: [String]) {
        order = keys
    }

    mutating func reorder(visible: [MiniApp], fromKey: String, toKey: String) {
        var keys = visible.map { key(of: $0) }
        guard let from = keys.firstIndex(of: fromKey),
              let to = keys.firstIndex(of: toKey),
              from != to else { return }
        keys.insert(keys.remove(at: from), at: to)
        order = keys
    }

    mutating func hide(key: String) {
        guard !hidden.contains(key) else { return }
        if let index = order.firstIndex(of: key) {
            hiddenIndex[key] = index
        }
        hidden.insert(key)
    }

    mutating func restore(key: String) -> MiniAppRestoreResult {
        guard hidden.contains(key) else { return .notHidden }
        hidden.remove(key)
        let recorded = hiddenIndex.removeValue(forKey: key)
        if let index = order.firstIndex(of: key) {
            return .original(index: index)
        }
        guard recorded != nil else {
            return .appended(index: order.count)
        }
        order.append(key)
        return .appended(index: order.count - 1)
    }

    mutating func restoreAll() -> Int {
        let count = hidden.count
        hidden.removeAll()
        hiddenIndex.removeAll()
        return count
    }

    mutating func addCustom(title: String, url: String) -> MiniApp {
        let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = trimmedURL.contains("://") ? trimmedURL : "https://\(trimmedURL)"
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let slug = "local-" + String(Self.stableHash(normalized), radix: 16)
        let record = MiniAppRecord(
            slug: slug,
            title: trimmedTitle.isEmpty ? normalized : trimmedTitle,
            url: normalized,
            node: Self.localNode
        )
        custom.removeAll { Self.key(of: $0) == Self.key(of: record) }
        custom.append(record)
        hidden.remove(Self.key(of: record))
        hiddenIndex.removeValue(forKey: Self.key(of: record))
        return record.miniApp
    }

    static func stableHash(_ text: String) -> UInt64 {
        var hash: UInt64 = 1469598103934665603
        for byte in text.utf8 {
            hash ^= UInt64(byte)
            hash = hash &* 1099511628211
        }
        return hash
    }
}

struct MiniAppLayoutStore {
    let file: URL

    init(file: URL = MiniAppLayoutStore.defaultFile) {
        self.file = file
    }

    static var defaultFile: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("HermesLink", isDirectory: true)
            .appendingPathComponent("miniapp-layout.json")
    }

    func load(account: String) -> MiniAppLayout {
        loadAll()[account] ?? MiniAppLayout()
    }

    func loadAll() -> [String: MiniAppLayout] {
        guard let data = try? Data(contentsOf: file),
              let all = try? JSONDecoder().decode([String: MiniAppLayout].self, from: data) else {
            return [:]
        }
        return all
    }

    func save(_ layout: MiniAppLayout, account: String) {
        var all = loadAll()
        all[account] = layout
        write(all)
    }

    func saveAll(_ all: [String: MiniAppLayout]) {
        write(all)
    }

    private func write(_ all: [String: MiniAppLayout]) {
        guard let data = try? JSONEncoder().encode(all) else { return }
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try? data.write(to: file, options: .atomic)
    }
}
