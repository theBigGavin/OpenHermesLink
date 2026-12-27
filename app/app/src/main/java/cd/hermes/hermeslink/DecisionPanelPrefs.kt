package cd.hermes.hermeslink

import android.content.Context

/**
 * Remembers, per conversation, whether the user folded the docked decisions panel (A-419).
 *
 * On a pad wide enough for three columns the panel now docks by default — the owner read 0.7.97 as
 * "no three-column layout" because it always started closed and the edge handle was easy to miss.
 * The one thing that must survive a re-entry is the user's own choice: once they collapse the panel
 * it stays collapsed for that conversation instead of springing back open every time.
 *
 * Keyed by (node, profile), the conversation identity used everywhere else ([ScrollMemory] does the
 * same). Plain SharedPreferences: "the panel is folded" is not a secret.
 */
object DecisionPanelPrefs {
    private const val PREFS = "decision-panel"

    private fun prefs(ctx: Context) =
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun key(node: String, profile: String) = "$node/$profile"

    /** True when the user explicitly folded the docked panel in this conversation. */
    fun isCollapsed(ctx: Context, node: String, profile: String): Boolean =
        prefs(ctx).getBoolean(key(node, profile) + ".collapsed", false)

    fun setCollapsed(ctx: Context, node: String, profile: String, collapsed: Boolean) {
        prefs(ctx).edit().putBoolean(key(node, profile) + ".collapsed", collapsed).apply()
    }
}
