package cd.hermes.hermeslink

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import java.io.File

/**
 * Handing a downloaded APK to the system installer.
 *
 * Two of our builds replace each other — release and debug — and the system refuses a LOWER
 * versionCode outright. `PackageInstaller.SessionParams#setRequestDowngrade` would be the documented
 * way to ask, but it is **not in the public SDK** (checked against the installed android-37 platform
 * jar: the method is absent), so an app cannot request a downgrade at all.
 *
 * The fix therefore lives in the release process, not here: `release.sh --code N` publishes a channel
 * PAIR with the same versionCode, and an equal code with an equal certificate is an ordinary update in
 * both directions. Verified on the emulator: release(167) → debug(167) → release(167), no `-d` needed.
 *
 * One install entry point on purpose: the supported flow is then exercised by every update, not only
 * by channel switches.
 */
internal fun installApk(ctx: Context, apk: File): String {
    // 这里必须自己兜住异常：调用点是 Compose 的点击回调，抛出去就是进程崩溃 ——
    // 用户看到的是"点安装，App 直接退出"，而真正的原因（FileProvider 没覆盖 filesDir）看不见。
    val uri = runCatching { FileProvider.getUriForFile(ctx, "${ctx.packageName}.updates", apk) }
        .getOrElse { e ->
            Diagnostics.note("update.install_failed", "getUriForFile: ${e.message}")
            android.widget.Toast.makeText(
                ctx,
                "安装包路径未授权（${e.javaClass.simpleName}）：已记录到诊断",
                android.widget.Toast.LENGTH_LONG,
            ).show()
            return "provider-error"
        }
    return runCatching {
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        )
        Diagnostics.note("update.install", "installer opened for ${apk.name} (${apk.length()} B)")
        "intent"
    }.getOrElse { e ->
        Diagnostics.note("update.install_failed", "startActivity: ${e.message}")
        android.widget.Toast.makeText(
            ctx,
            "没有可用的安装器：${e.javaClass.simpleName}",
            android.widget.Toast.LENGTH_LONG,
        ).show()
        "no-activity"
    }
}
