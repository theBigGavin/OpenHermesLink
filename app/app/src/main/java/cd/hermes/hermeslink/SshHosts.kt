package cd.hermes.hermeslink

import org.json.JSONArray
import org.json.JSONObject

/**
 * A saved SSH destination: what to connect to, and what to call it.
 *
 * The terminal used to hold exactly one target in three text fields, so "the two boxes I ssh into"
 * meant retyping host and user every time, and the only remembered thing was the last one used.
 * A phone is not a laptop with ~/.ssh/config; the list *is* the config.
 */
data class SshHost(
    val label: String,
    val target: String,
    val user: String,
    /**
     * True = reach the host through the gateway's byte relay (for machines the phone cannot route
     * to). False = plain SSH from the phone, the way any terminal app does it: one hop less, works
     * while the gateway is down, and nothing in the middle at all.
     */
    val viaGateway: Boolean = false,
) {
    /** `label` when it has one, otherwise the target: never an empty row. */
    val display: String get() = label.ifBlank { target }

    fun toJson(): JSONObject = JSONObject()
        .put("label", label)
        .put("target", target)
        .put("user", user)
        .put("viaGateway", viaGateway)
}

object SshHosts {

    fun parse(raw: String): List<SshHost> {
        val text = raw.trim()
        if (text.isEmpty()) return emptyList()
        return runCatching {
            val arr = JSONArray(text)
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val target = o.optString("target").trim()
                if (target.isBlank()) null
                else SshHost(
                    label = o.optString("label").trim(),
                    target = target,
                    user = o.optString("user").trim(),
                    viaGateway = o.optBoolean("viaGateway", false),
                )
            }
        }.getOrDefault(emptyList())
    }

    fun serialize(hosts: List<SshHost>): String {
        val arr = JSONArray()
        hosts.forEach { arr.put(it.toJson()) }
        return arr.toString()
    }

    /** Same host+user replaces the old entry instead of piling up duplicates. */
    fun upsert(hosts: List<SshHost>, host: SshHost): List<SshHost> =
        hosts.filterNot { it.target == host.target && it.user == host.user } + host

    fun remove(hosts: List<SshHost>, host: SshHost): List<SshHost> =
        hosts.filterNot { it.target == host.target && it.user == host.user }
}
