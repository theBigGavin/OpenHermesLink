import Foundation
import SQLite3

/// 消息持久层（mac）：**SQLite，按 (node, profile, seq) 建主键**，和 Android 的 Room 表对齐。
///
/// 为什么要换掉 `threads.json`：
/// - 那是一份**全量文件**：每次保存把全部会话重新编码一遍（实测 596,696 B / 10 会话 / 689 条，
///   且 `scheduleSave` 在有变更时每 2 秒写一次），历史越多写得越久；
/// - 读也是全量解码，会话数增长直接线性拖慢启动；
/// - 没有索引，按会话取一页只能内存里 filter。
/// SQLite 把这三件事都变成按行操作：upsert 只碰改动的行，取一页走主键索引，裁剪是 DELETE。
///
/// 字段集合与 Android `MessageEntity` 对齐（见 docs/HISTORY-STORE.md）：
/// node, profile, seq, direction, text, kind, media_url, reply_to, attachments_json,
/// meta_json, created_at_ms, client_at_ms, delivered_at, agent_read_at, deleted
///
/// 本文件目前**只提供存储能力**，还没有接到 AppState —— 接线与首屏流程在下一步，
/// 这样每一步都能单独编译、单独测。
/// `@unchecked Sendable`：所有数据库访问都在串行队列 `queue` 里（`sqlite3*` 本身不是线程安全的），
/// 所以这个类可以安全地在后台线程与主线程之间共享同一个实例。
final class MessageStore: @unchecked Sendable {

    enum StoreError: Error { case open(String), prepare(String), step(String) }

    private var db: OpaquePointer?
    private let queue = DispatchQueue(label: "cc.hermes.messagestore")

    /// 每个会话在本地保留多少条。和旧 JSON 缓存同量级，但裁剪现在是一条 DELETE。
    static let keepPerConversation = 400

    init(path: String) throws {
        var handle: OpaquePointer?
        guard sqlite3_open(path, &handle) == SQLITE_OK, let handle else {
            let msg = String(cString: sqlite3_errmsg(handle))
            sqlite3_close(handle)
            throw StoreError.open(msg)
        }
        db = handle
        try exec("PRAGMA journal_mode=WAL;")
        try exec("PRAGMA synchronous=NORMAL;")
        try exec("""
            CREATE TABLE IF NOT EXISTS messages(
                node TEXT NOT NULL,
                profile TEXT NOT NULL,
                seq INTEGER NOT NULL,
                msg_id TEXT,
                at TEXT,
                direction TEXT NOT NULL,
                text TEXT NOT NULL,
                kind TEXT NOT NULL,
                media_url TEXT,
                reply_to TEXT,
                attachments_json TEXT,
                meta_json TEXT,
                created_at_ms INTEGER NOT NULL DEFAULT 0,
                client_at_ms INTEGER,
                delivered_at INTEGER,
                agent_read_at INTEGER,
                deleted INTEGER NOT NULL DEFAULT 0,
                resolved_choice TEXT,
                PRIMARY KEY (node, profile, seq)
            );
            """)
        try exec("CREATE INDEX IF NOT EXISTS ix_profile_seq ON messages(profile, seq);")
        try exec("CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value INTEGER NOT NULL);")
    }

    deinit { sqlite3_close(db) }

    // MARK: - 基本执行

    private func exec(_ sql: String) throws {
        var err: UnsafeMutablePointer<CChar>?
        if sqlite3_exec(db, sql, nil, nil, &err) != SQLITE_OK {
            let msg = err.map { String(cString: $0) } ?? "unknown"
            sqlite3_free(err)
            throw StoreError.prepare(msg)
        }
    }

    private func prepare(_ sql: String) throws -> OpaquePointer? {
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            throw StoreError.prepare(String(cString: sqlite3_errmsg(db)))
        }
        return stmt
    }

    // MARK: - 写

    /// 一批 upsert。同 seq 覆盖可变字段（回执、卡片态、删除标记），不新增行。
    /// 整批放进一个事务：一次 fsync，200 条也只付一次代价。
    func upsert(_ rows: [Row]) throws {
        guard !rows.isEmpty else { return }
        try queue.sync {
            try exec("BEGIN IMMEDIATE;")
            defer { try? exec("COMMIT;") }
            let stmt = try prepare("""
                INSERT INTO messages
                    (node, profile, seq, msg_id, at, direction, text, kind, media_url, reply_to,
                     attachments_json, meta_json, created_at_ms, client_at_ms,
                     delivered_at, agent_read_at, deleted, resolved_choice)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(node, profile, seq) DO UPDATE SET
                    msg_id=excluded.msg_id,
                    at=excluded.at,
                    direction=excluded.direction,
                    text=excluded.text,
                    kind=excluded.kind,
                    media_url=excluded.media_url,
                    reply_to=excluded.reply_to,
                    attachments_json=excluded.attachments_json,
                    meta_json=excluded.meta_json,
                    created_at_ms=excluded.created_at_ms,
                    client_at_ms=excluded.client_at_ms,
                    delivered_at=excluded.delivered_at,
                    agent_read_at=excluded.agent_read_at,
                    deleted=excluded.deleted,
                    resolved_choice=excluded.resolved_choice;
                """)
            defer { sqlite3_finalize(stmt) }
            for r in rows {
                sqlite3_reset(stmt)
                bind(stmt, 1, r.node); bind(stmt, 2, r.profile)
                sqlite3_bind_int64(stmt, 3, r.seq)
                bind(stmt, 4, r.msgId); bind(stmt, 5, r.at)
                bind(stmt, 6, r.direction); bind(stmt, 7, r.text); bind(stmt, 8, r.kind)
                bind(stmt, 9, r.mediaUrl); bind(stmt, 10, r.replyTo)
                bind(stmt, 11, r.attachmentsJson); bind(stmt, 12, r.metaJson)
                sqlite3_bind_int64(stmt, 13, r.createdAtMs)
                bindOpt(stmt, 14, r.clientAtMs)
                bindOpt(stmt, 15, r.deliveredAt)
                bindOpt(stmt, 16, r.agentReadAt)
                sqlite3_bind_int(stmt, 17, r.deleted ? 1 : 0)
                bind(stmt, 18, r.resolvedChoice)
                guard sqlite3_step(stmt) == SQLITE_DONE else {
                    throw StoreError.step(String(cString: sqlite3_errmsg(db)))
                }
            }
        }
    }

    /// 只留最近 `keep` 条：裁剪从"重新编码整个文件"变成一条 DELETE。
    func trim(node: String, profile: String, keep: Int = MessageStore.keepPerConversation) throws {
        try queue.sync {
            let stmt = try prepare("""
                DELETE FROM messages
                 WHERE node = ? AND profile = ?
                   AND seq <= (SELECT seq FROM messages WHERE node = ? AND profile = ?
                                ORDER BY seq DESC LIMIT 1 OFFSET ?);
                """)
            defer { sqlite3_finalize(stmt) }
            bind(stmt, 1, node); bind(stmt, 2, profile)
            bind(stmt, 3, node); bind(stmt, 4, profile)
            sqlite3_bind_int(stmt, 5, Int32(keep))
            guard sqlite3_step(stmt) == SQLITE_DONE else {
                throw StoreError.step(String(cString: sqlite3_errmsg(db)))
            }
        }
    }

    func setKV(_ key: String, _ value: Int64) throws {
        try queue.sync {
            let stmt = try prepare("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value;")
            defer { sqlite3_finalize(stmt) }
            bind(stmt, 1, key)
            sqlite3_bind_int64(stmt, 2, value)
            _ = sqlite3_step(stmt)
        }
    }

    func kv(_ key: String) throws -> Int64 {
        try queue.sync {
            let stmt = try prepare("SELECT value FROM kv WHERE key = ?;")
            defer { sqlite3_finalize(stmt) }
            bind(stmt, 1, key)
            return sqlite3_step(stmt) == SQLITE_ROW ? sqlite3_column_int64(stmt, 0) : 0
        }
    }

    // MARK: - 读

    /// 取一页：`before > 0` 取更早的一页（往上翻），否则取最新一页。返回按 seq 升序。
    func page(node: String, profile: String, before: Int64 = 0, limit: Int = 200) throws -> [Row] {
        try queue.sync {
            let sql = before > 0
                ? "SELECT \(Row.columns) FROM messages WHERE node=? AND profile=? AND seq<? ORDER BY seq DESC LIMIT ?;"
                : "SELECT \(Row.columns) FROM messages WHERE node=? AND profile=? ORDER BY seq DESC LIMIT ?;"
            let stmt = try prepare(sql)
            defer { sqlite3_finalize(stmt) }
            bind(stmt, 1, node); bind(stmt, 2, profile)
            if before > 0 {
                sqlite3_bind_int64(stmt, 3, before)
                sqlite3_bind_int(stmt, 4, Int32(limit))
            } else {
                sqlite3_bind_int(stmt, 3, Int32(limit))
            }
            var out: [Row] = []
            while sqlite3_step(stmt) == SQLITE_ROW {
                out.append(Row(stmt: stmt))
            }
            return out.reversed()
        }
    }

    /// 库里有哪些会话（启动时按此逐会话取一页，而不是把整库读进来）。
    func conversations() throws -> [(node: String, profile: String)] {
        try queue.sync {
            let stmt = try prepare("SELECT DISTINCT node, profile FROM messages;")
            defer { sqlite3_finalize(stmt) }
            var out: [(String, String)] = []
            while sqlite3_step(stmt) == SQLITE_ROW {
                let n = sqlite3_column_text(stmt, 0).map { String(cString: $0) } ?? ""
                let pr = sqlite3_column_text(stmt, 1).map { String(cString: $0) } ?? ""
                out.append((n, pr))
            }
            return out
        }
    }

    func count(node: String, profile: String) throws -> Int {
        try queue.sync {
            let stmt = try prepare("SELECT COUNT(*) FROM messages WHERE node=? AND profile=?;")
            defer { sqlite3_finalize(stmt) }
            bind(stmt, 1, node); bind(stmt, 2, profile)
            return sqlite3_step(stmt) == SQLITE_ROW ? Int(sqlite3_column_int64(stmt, 0)) : 0
        }
    }

    // MARK: - 行

    /// 存储层的一行。故意与 `Msg` 解耦：存储只认列，UI 的 `Msg` 想怎么变都行。
    struct Row: Equatable {
        var node = ""
        var profile = ""
        var seq: Int64 = 0
        /// `msg_id` 与 `at`（线上原串）是 macOS 侧的额外列：Android 的行不需要它们
        /// （它按 seq 定位、时间用 created_at_ms），但 mac 的回复锚点与日期分组读的是它们。
        var msgId: String?
        var at: String?
        var direction = ""
        var text = ""
        var kind = "message"
        var mediaUrl: String?
        var replyTo: String?
        var attachmentsJson: String?
        var metaJson: String?
        var createdAtMs: Int64 = 0
        var clientAtMs: Int64?
        var deliveredAt: Int64?
        var agentReadAt: Int64?
        var deleted = false
        /// 卡片被谁答过（approval.resolved 回填）。mac 渲染要用，Android 从 meta 里取。
        var resolvedChoice: String?

        static let columns = """
            node, profile, seq, msg_id, at, direction, text, kind, media_url, reply_to, \
            attachments_json, meta_json, created_at_ms, client_at_ms, delivered_at, agent_read_at, \
            deleted, resolved_choice
            """

        init() {}

        init(stmt: OpaquePointer?) {
            func str(_ i: Int32) -> String {
                guard let c = sqlite3_column_text(stmt, i) else { return "" }
                return String(cString: c)
            }
            func optStr(_ i: Int32) -> String? {
                guard sqlite3_column_type(stmt, i) != SQLITE_NULL,
                      let c = sqlite3_column_text(stmt, i) else { return nil }
                return String(cString: c)
            }
            func optInt(_ i: Int32) -> Int64? {
                sqlite3_column_type(stmt, i) == SQLITE_NULL ? nil : sqlite3_column_int64(stmt, i)
            }
            node = str(0); profile = str(1); seq = sqlite3_column_int64(stmt, 2)
            msgId = optStr(3); at = optStr(4)
            direction = str(5); text = str(6); kind = str(7)
            mediaUrl = optStr(8); replyTo = optStr(9)
            attachmentsJson = optStr(10); metaJson = optStr(11)
            createdAtMs = sqlite3_column_int64(stmt, 12)
            clientAtMs = optInt(13); deliveredAt = optInt(14); agentReadAt = optInt(15)
            deleted = sqlite3_column_int(stmt, 16) != 0
            resolvedChoice = optStr(17)
        }
    }
}

// MARK: - 绑定小工具

private func bindOpt(_ stmt: OpaquePointer?, _ i: Int32, _ v: Int64?) {
    if let v { sqlite3_bind_int64(stmt, i, v) } else { sqlite3_bind_null(stmt, i) }
}

private func bind(_ stmt: OpaquePointer?, _ i: Int32, _ v: String?) {
    if let v { sqlite3_bind_text(stmt, i, v, -1, SQLITE_TRANSIENT) } else { sqlite3_bind_null(stmt, i) }
}

private let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
