package cd.hermes.hermeslink

import android.util.Log

/*
 * 诊断日志的"发出去"这一半，从 Link.kt 里搬出来（体量棘轮：Link.kt 只许变小）。
 *
 * 它自成一体：攒正文 → 找收件人 → 发。收件人规则在 [diagnosticsTarget]（纯函数、可单测），
 * 所以这里只剩"怎么把现场送到手里"——发送本身必须能在接收路径坏掉时仍然工作，
 * 这也是它存在的全部理由。
 */

/**
 * Hand the in-app pipeline log to the owner through the chat itself.
 *
 * Sending works even when the receive path is broken (that is exactly the state this exists
 * for), so the log travels as a normal message. A copy is also written to the app's files dir
 * in case the send is what broke.
 */
internal suspend fun Link.sendDiagnosticsToChat(): Boolean {
    // Prefer the chat the user is looking at (that is the one they are reporting about), then
    // the default profile, then anything — never guess a *node* though, it comes from contacts.
    // 收件人规则见 LinkRules.diagnosticsTarget（维护 agent 优先）。
    val (targetNode, targetProfile) = diagnosticsTarget(
        contacts = contacts,
        maintenanceNode = maintenanceNodeOrBlank(),
        openNode = openNode,
        openProfile = openProfile,
        lastChatNode = lastChatNode,
        lastChatProfile = lastChatProfile,
    ) ?: return false
    val full = DebugLog.dump()
    runCatching {
        val dir = java.io.File(appCtxOrNull()?.filesDir ?: return@runCatching, "diag").apply { mkdirs() }
        java.io.File(dir, "diag-${System.currentTimeMillis()}.txt").writeText(full)
    }
    // The window geometry goes FIRST and is read live: the log tail is only the last 3500
    // chars of a chatty pipeline, so anything appended at the end can be trimmed away —
    // and for a layout report these five numbers are the whole diagnosis.
    // Order matters: window geometry and the snapshot are read live and must survive log
    // trimming, so they sit before the tail. The snapshot is the structured half — it is the same
    // object the debug panel renders, and it travels in RELEASE builds too (that is the point of
    // collecting it always instead of only in a debug APK).
    val body = ("-- window --\n" + WindowProbe.report() +
        "\n" + Diagnostics.render(appCtxOrNull()) +
        "\n-- log --\n" + full.takeLast(3500)).trim()
    val header = "【diagnostics " + (System.currentTimeMillis() / 1000).toString() + "】"
    send(targetNode, targetProfile, header + "\n" + body)
    return true
}
