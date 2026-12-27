package cd.hermes.hermeslink.data

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import cd.hermes.hermeslink.BuildConfig

/**
 * The single Room database for the App.
 *
 * `fallbackToDestructiveMigration(dropAllTables = true)` is intentional for the v0.1.x dev
 * cycle: there is only one user, and shipping a broken migration on the first persistence
 * layer would be worse than erasing one device's local cache. This must be removed before
 * the first external release; the rule lives in `hermeslink-HANDOFF-room-cache.md` too.
 *
 * Schema files land under `app/schemas/` on every build (exportSchema = true + the KSP
 * arg `room.schemaLocation`); committed to the repo so migrations are reviewable.
 */
@Database(
    entities = [MessageEntity::class, OutboxEntity::class, DraftEntity::class, MetricEntity::class],
    version = 10,
    exportSchema = true,
    /*
     * v4 adds `outbox.nextAttemptAtMs`, v5 adds `messages.attachmentsJson/metaJson` — all
     * nullable columns, so both migrations are mechanical and must NOT be destructive: an
     * unsent outbox row is a message the user wrote and has not withdrawn, and the messages
     * table is what lets a chat open without a network. `fallbackToDestructiveMigration`
     * would erase both on upgrade.
     */
    autoMigrations = [
        androidx.room.AutoMigration(from = 3, to = 4),
        androidx.room.AutoMigration(from = 4, to = 5),
        // v6 adds `messages.clientAtMs` — nullable, mechanical (report §9-2).
        androidx.room.AutoMigration(from = 5, to = 6),
        // v7 adds `messages.msgId` — nullable, mechanical; without it every cached row lost its
        // reply identity and quotes of cached messages rendered 「原文未加载」.
        androidx.room.AutoMigration(from = 6, to = 7),
    ],
)
abstract class HermesDatabase : RoomDatabase() {
    abstract fun messageDao(): MessageDao
    abstract fun outboxDao(): OutboxDao
    abstract fun draftDao(): DraftDao
    abstract fun metricsDao(): MetricsDao

    companion object {
        /**
         * v7 → v8: the drafts table's primary key becomes (node, profile).
         *
         * SQLite cannot change a primary key in place, so the table is rebuilt: create the new
         * shape, copy the rows over, drop the old table, rename. A draft is one unsent
         * composition, so the rows are worth keeping — a destructive fallback would throw
         * away what the user was typing.
         */
        val MIGRATION_7_8 = object : androidx.room.migration.Migration(7, 8) {
            override fun migrate(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS drafts_new (
                        node TEXT NOT NULL,
                        profile TEXT NOT NULL,
                        text TEXT NOT NULL,
                        attachmentsJson TEXT,
                        updatedAtMs INTEGER NOT NULL,
                        PRIMARY KEY(node, profile)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    INSERT OR REPLACE INTO drafts_new (node, profile, text, attachmentsJson, updatedAtMs)
                    SELECT node, profile, text, attachmentsJson, updatedAtMs FROM drafts
                    """.trimIndent(),
                )
                db.execSQL("DROP TABLE drafts")
                db.execSQL("ALTER TABLE drafts_new RENAME TO drafts")
            }
        }

        /**
         * Receipts become part of the cache: without these two columns a cold start dropped them
         * and every own row rendered as ⏱ (device_receipts, 2026-10-27).
         */
        val MIGRATION_8_9 = object : androidx.room.migration.Migration(8, 9) {
            override fun migrate(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE messages ADD COLUMN deliveredAt TEXT")
                db.execSQL("ALTER TABLE messages ADD COLUMN agentReadAt TEXT")
            }
        }

        /**
         * v9 → v10: 加 `metrics` 表（维护页仪表盘）。
         *
         * 只加表、不动既有列 —— 指标是空表开始攒的，而消息/草稿/发件箱一个字都不能丢，
         * 所以这条迁移绝不能走 destructive 回退。
         */
        val MIGRATION_9_10 = object : androidx.room.migration.Migration(9, 10) {
            override fun migrate(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                db.execSQL(
                    "CREATE TABLE IF NOT EXISTS metrics (" +
                        "bucketMs INTEGER NOT NULL PRIMARY KEY, " +
                        "batteryPct INTEGER, " +
                        "charging INTEGER NOT NULL DEFAULT 0, " +
                        "pingP50Ms INTEGER, " +
                        "reconnects INTEGER NOT NULL DEFAULT 0, " +
                        "outboxPeak INTEGER NOT NULL DEFAULT 0, " +
                        "webviewsRunning INTEGER NOT NULL DEFAULT 0, " +
                        "firstRowsMs INTEGER, " +
                        "rssMb INTEGER NOT NULL DEFAULT 0)"
                )
            }
        }

        @Volatile
        private var instance: HermesDatabase? = null

        /** Declared upgrade paths. 7→8 and 8→9 are manual (they need column defaults). */
        private val DECLARED: Set<Pair<Int, Int>> = setOf(
            3 to 4, 4 to 5, 5 to 6, 6 to 7, 7 to 8, 8 to 9, 9 to 10,
        )

        /**
         * Copy the UN-SENT outbox out of a database we cannot migrate, before Room opens it.
         *
         * Schema v1 and v2 have no declared migration (their added columns are NOT NULL without a
         * default, which Room cannot auto-migrate). With the destructive fallback now DEBUG-only, an
         * install still on v1/v2 would otherwise fail to open — and a blind table-recreate written
         * from an old JSON is riskier than rescuing the one irreplaceable thing first: **an outbox
         * row is a message the user wrote and has not withdrawn**. Everything else in this database
         * is a cache the gateway can re-send.
         *
         * Writes `outbox-rescue-<version>-<ts>.json` into the app's files dir (app-private), plus a
         * log line. Returns the number of rows rescued.
         */
        fun rescueUnmigratableOutbox(context: Context): Int {
            val file = context.getDatabasePath("hermeslink.db")
            if (!file.exists()) return 0
            var db: android.database.sqlite.SQLiteDatabase? = null
            return try {
                db = android.database.sqlite.SQLiteDatabase.openDatabase(
                    file.path, null, android.database.sqlite.SQLiteDatabase.OPEN_READONLY,
                )
                val version = db.version
                if (version <= 0 || version >= 9 || (version to version + 1) in DECLARED) return 0
                val rows = org.json.JSONArray()
                db.rawQuery("SELECT * FROM outbox", null).use { c ->
                    while (c.moveToNext()) {
                        val row = org.json.JSONObject()
                        c.columnNames.forEach { name -> row.put(name, c.getString(c.getColumnIndexOrThrow(name))) }
                        rows.put(row)
                    }
                }
                if (rows.length() == 0) return 0
                val out = java.io.File(
                    context.filesDir,
                    "outbox-rescue-v$version-${System.currentTimeMillis()}.json",
                )
                out.writeText(rows.toString())
                android.util.Log.w(
                    "HermesLink",
                    "schema v$version has no migration — rescued ${rows.length()} outbox row(s) to ${out.name}",
                )
                rows.length()
            } catch (e: Exception) {
                android.util.Log.w("HermesLink", "outbox rescue failed: ${e.javaClass.simpleName}: ${e.message}")
                0
            } finally {
                runCatching { db?.close() }
            }
        }

        fun get(context: Context): HermesDatabase =
            instance ?: synchronized(this) {
                instance ?: Room.databaseBuilder(
                    context.applicationContext,
                    HermesDatabase::class.java,
                    "hermeslink.db",
                )
                    .addMigrations(MIGRATION_7_8, MIGRATION_8_9, MIGRATION_9_10)
                    .apply {
                        // Destructive fallback is a DEBUG-only convenience: in a release build it
                        // silently drops the unsent outbox, the drafts and the message cache on any
                        // upgrade path we forgot to declare. A release that cannot migrate must
                        // fail loudly, not eat the user's written-but-unsent messages.
                        if (BuildConfig.DEBUG) fallbackToDestructiveMigration(dropAllTables = true)
                    }
                    .build()
                    .also { instance = it }
            }

        /** Drop the singleton so the next [get] rebuilds it (used when the cache is unreadable). */
        fun reset() = synchronized(this) { runCatching { instance?.close() }; instance = null }
    }
}
