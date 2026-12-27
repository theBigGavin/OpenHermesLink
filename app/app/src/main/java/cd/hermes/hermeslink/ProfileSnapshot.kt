package cd.hermes.hermeslink

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 会话详情页的离线快照。
 *
 * 为什么要有：详情页的每一段都来自服务端，断网时如果只是报错，用户就分不清
 * "这条会话没有附件"和"我没连上"—— 那是两个完全不同的事实。所以最近一次成功的读数
 * 落一份在本机，断网时显示它并明确标出"快照 · N 分钟前"，绝不假装是现状。
 *
 * 存的是**页面要显示的字段**，不是原始响应：字段集合变了也不会让旧快照解析成半张空卡。
 */
internal object ProfileSnapshot {

    private fun file(ctx: Context, node: String, profile: String): File {
        val dir = File(ctx.filesDir, "profile-snapshot").apply { mkdirs() }
        val safe = (node + "__" + profile).replace(Regex("[^A-Za-z0-9_.-]"), "_")
        return File(dir, "$safe.json")
    }

    fun save(ctx: Context, detail: ChatDetail) {
        val providers = JSONArray()
        detail.modelProviders.forEach { (label, models) ->
            providers.put(JSONObject().put("label", label).put("models", JSONArray(models)))
        }
        val counts = JSONObject()
        detail.attachments.forEach { (k, v) -> counts.put(k, v) }
        val payload = JSONObject()
            .put("node", detail.node)
            .put("profile", detail.profile)
            .put("online", detail.online)
            .put("last_seen", detail.lastSeen ?: JSONObject.NULL)
            .put("last_seq", detail.lastSeq)
            .put("read_seq", detail.readSeq)
            .put("model_fetched_at", detail.modelFetchedAt ?: JSONObject.NULL)
            .put("providers", providers)
            .put("attachments", counts)
            .put("ver_hermes", detail.versions.hermes)
            .put("ver_plugin", detail.versions.plugin)
            .put("ver_plugin_expected", detail.versions.pluginExpected)
            .put("saved_at_ms", System.currentTimeMillis())
        runCatching { file(ctx, detail.node, detail.profile).writeText(payload.toString()) }
    }

    fun load(ctx: Context, node: String, profile: String): Pair<ChatDetail, Long>? {
        val f = file(ctx, node, profile)
        if (!f.isFile) return null
        return try {
            val o = JSONObject(f.readText())
            val providers = mutableListOf<Pair<String, List<String>>>()
            val arr = o.optJSONArray("providers") ?: JSONArray()
            for (i in 0 until arr.length()) {
                val p = arr.optJSONObject(i) ?: continue
                val models = p.optJSONArray("models") ?: continue
                providers += p.optString("label") to (0 until models.length()).map { models.optString(it) }
            }
            val countsJson = o.optJSONObject("attachments") ?: JSONObject()
            val detail = ChatDetail(
                node = o.optString("node", node),
                profile = o.optString("profile", profile),
                online = o.optBoolean("online"),
                lastSeen = o.optString("last_seen").ifBlank { null },
                lastSeq = o.optLong("last_seq"),
                readSeq = o.optLong("read_seq"),
                modelProviders = providers,
                modelFetchedAt = if (o.isNull("model_fetched_at")) null else o.optLong("model_fetched_at"),
                attachments = mapOf(
                    "image" to countsJson.optInt("image"),
                    "video" to countsJson.optInt("video"),
                    "document" to countsJson.optInt("document"),
                    "archive" to countsJson.optInt("archive"),
                ),
                versions = ComponentVersions(
                    hermes = o.optString("ver_hermes"),
                    plugin = o.optString("ver_plugin"),
                    pluginExpected = o.optString("ver_plugin_expected"),
                ),
            )
            detail to o.optLong("saved_at_ms")
        } catch (e: Exception) {
            null
        }
    }
}
