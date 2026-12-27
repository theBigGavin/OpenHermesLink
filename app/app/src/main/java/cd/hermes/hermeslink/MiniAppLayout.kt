package cd.hermes.hermeslink

import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject

/**
 * 小应用桌面的本地布局：顺序、隐藏、以及自己加的条目。
 *
 * 为什么存在本地而不是网关：`manifest` 是**节点发布**的清单（谁跑着哪个服务），属于事实；
 * 而"我把哪个放在第一排、哪个拖进回收站"是**这台设备上的人**的选择。把用户偏好写回
 * manifest，下一台设备登录就会继承别人的桌面，而且节点下次上报会覆盖掉。
 *
 * 键一律用 `node/slug`：slug 只在单个节点内唯一（同一个 slug 可能出现在两台机器上）。
 */
class MiniAppLayout private constructor(private val prefs: SharedPreferences) {

    fun keyOf(app: MiniApp): String = "${app.node}/${app.slug}"

    fun order(): List<String> = jsonStrings(K_ORDER)

    fun hidden(): Set<String> = jsonStrings(K_HIDDEN).toSet()

    /** org.json 的 JSONArray 没有 Kotlin 集合的 map；这里集中处理一次解析。 */
    private fun jsonStrings(key: String): List<String> = runCatching {
        val arr = JSONArray(prefs.getString(key, "[]"))
        (0 until arr.length()).mapNotNull { arr.optString(it).takeIf(String::isNotEmpty) }
    }.getOrDefault(emptyList())

    fun custom(): List<MiniApp> = runCatching {
        val arr = JSONArray(prefs.getString(K_CUSTOM, "[]"))
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            MiniApp(
                slug = o.optString("slug"),
                title = o.optString("title"),
                url = o.optString("url"),
                node = o.optString("node").ifBlank { LOCAL_NODE },
                icon = o.optString("icon"),
                runtime = "web",
            )
        }
    }.getOrDefault(emptyList())

    /**
     * 清单（节点发布）+ 本地新增，减去隐藏项，按保存的顺序排列。
     *
     * 没在 order 里的新条目排在最后：节点的清单会变，新来的应用不该插到用户排好的前面。
     */
    /** 每格的本地覆盖：用户改过的名字与图标。清单刷新不会把它们冲掉。 */
    fun overrides(): Map<String, org.json.JSONObject> = runCatching {
        val root = org.json.JSONObject(prefs.getString(K_OVERRIDES, "{}") ?: "{}")
        root.keys().asSequence().associateWith { root.getJSONObject(it) }
    }.getOrDefault(emptyMap())

    fun setOverride(key: String, title: String? = null, icon: String? = null) {
        val root = org.json.JSONObject(prefs.getString(K_OVERRIDES, "{}") ?: "{}")
        val entry = root.optJSONObject(key) ?: org.json.JSONObject()
        title?.let { entry.put("title", it) }
        icon?.let { entry.put("icon", it) }
        root.put(key, entry)
        prefs.edit().putString(K_OVERRIDES, root.toString()).apply()
    }

    fun merge(manifest: List<MiniApp>): List<MiniApp> {
        val hidden = hidden()
        val ov = overrides()
        val all = (manifest + custom())
            .distinctBy { keyOf(it) }
            .map { app ->
                val o = ov[keyOf(app)] ?: return@map app
                app.copy(
                    title = o.optString("title").ifBlank { app.title },
                    icon = o.optString("icon").ifBlank { app.icon },
                )
            }
        val visible = all.filter { keyOf(it) !in hidden }
        val index = order().withIndex().associate { (i, k) -> k to i }
        return visible.sortedWith(
            compareBy(
                { index[keyOf(it)] ?: Int.MAX_VALUE },
                // 同一批未知条目保持清单给的原顺序：sortedWith 是稳定排序。
                { 0 },
            )
        )
    }

    /**
     * 把 visible 里 fromKey 挪到 toKey 的位置，并**整份**落盘。
     *
     * 必须整份写：还没进 order 的新条目 index 都是 MAX_VALUE，只按旧 order 做增量移动会得到
     * 0→0 的空操作，用户看到"拖了但没动"。
     */
    fun reorder(visible: List<MiniApp>, fromKey: String, toKey: String) {
        val keys = visible.map { keyOf(it) }.toMutableList()
        val from = keys.indexOf(fromKey)
        val to = keys.indexOf(toKey)
        if (from < 0 || to < 0 || from == to) return
        keys.add(to, keys.removeAt(from))
        saveOrder(keys)
    }

    fun hide(key: String) {
        prefs.edit().putString(K_HIDDEN, JSONArray(hidden() + key).toString()).apply()
        // 自己加的应用被删掉就是真删：隐藏一个不存在的条目只会让 prefs 无限增长。
        val customNow = custom().filterNot { keyOf(it) == key }
        prefs.edit().putString(K_CUSTOM, serialize(customNow)).apply()
    }

    fun addCustom(title: String, url: String): MiniApp {
        val normalized = url.trim().let { if (it.contains("://")) it else "https://$it" }
        val slug = "local-" + normalized.hashCode().toUInt().toString(16)
        val app = MiniApp(slug = slug, title = title.trim().ifBlank { normalized }, url = normalized, node = LOCAL_NODE)
        val next = custom().filterNot { it.slug == slug } + app
        prefs.edit().putString(K_CUSTOM, serialize(next)).apply()
        // 新加的排到最后：用户刚加的东西不该打乱已排好的桌面。
        prefs.edit().putString(K_HIDDEN, JSONArray(hidden() - keyOf(app)).toString()).apply()
        return app
    }

    /** 撤销删除：把隐藏清单清空。节点发布的应用只是被"藏起来"，必须能找回来。 */
    fun restoreHidden(): Int {
        val count = hidden().size
        prefs.edit().remove(K_HIDDEN).apply()
        return count
    }

    fun resetOrder() {
        prefs.edit().remove(K_ORDER).apply()
    }

    private fun saveOrder(keys: List<String>) {
        prefs.edit().putString(K_ORDER, JSONArray(keys).toString()).apply()
    }

    private fun serialize(apps: List<MiniApp>): String {
        val arr = JSONArray()
        apps.forEach {
            arr.put(
                JSONObject()
                    .put("slug", it.slug)
                    .put("title", it.title)
                    .put("url", it.url)
                    .put("node", it.node)
                    .put("icon", it.icon)
            )
        }
        return arr.toString()
    }

    companion object {
        const val LOCAL_NODE = "本地"
        private const val K_ORDER = "order"
        private const val K_HIDDEN = "hidden"
        private const val K_OVERRIDES = "overrides"
        private const val K_CUSTOM = "custom"

        fun of(ctx: Context): MiniAppLayout =
            MiniAppLayout(ctx.applicationContext.getSharedPreferences("miniapp-layout", Context.MODE_PRIVATE))
    }
}
