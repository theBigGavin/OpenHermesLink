package cd.hermes.hermeslink

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface

/**
 * Debug-only renderer for the text attachment preview.
 *
 *   adb shell am start -n cd.hermes.hermeslink/.TextPreviewHarness --es name notes.md
 *
 * It exists because the alternative is putting an attachment into a real conversation with an
 * agent just to take a screenshot. Same composable the dialog uses (`TextPreviewScreen`), so what
 * this renders is what the user sees.
 */
class TextPreviewHarness : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val name = intent?.getStringExtra("name") ?: "notes.md"
        val kind = textKindOf(name, null) ?: TextKind.MARKDOWN
        val sample = when (kind) {
            TextKind.MARKDOWN -> MARKDOWN
            TextKind.CSV -> CSV
            TextKind.CODE -> CODE
            TextKind.PLAIN -> PLAIN
        }
        setContent {
            MaterialTheme {
                Surface { 
                    TextPreviewScreen(
                        name = name,
                        kind = kind,
                        text = sample,
                        failed = false,
                        binary = false,
                        truncatedBytes = 0,
                        sizeLabel = "${sample.length / 1024} KB",
                        onClose = { finish() },
                        onOpenExternal = {},
                    )
                }
            }
        }
    }

    companion object {
        private val MARKDOWN = """
            # 交接文档 · 2026-10-30

            **目标**：把 mac 端的智能交接补上，与 Android 行为一致。

            ## 下一步

            1. 认领走 `POST /api/v1/handoff/start`（CAS，只有一台设备赢）
            2. 跟着 `handoff.progress` 显示进度
            3. 完成后 `resolve`，让所有设备的横幅一起消失

            > 执行权在网关：客户端进程死了，交接也不会停在半路。

            ```kotlin
            suspend fun startHandoff(node: String, profile: String): Boolean
            ```

            参考 [docs/GAP-macos-vs-android.md](docs/GAP-macos-vs-android.md)。
        """.trimIndent()

        private val CODE = """
            package cd.hermes.hermeslink

            // 帧 → 状态镜像；执行在网关
            data class HandoffFrame(val op: String, val node: String, val profile: String)

            fun bannerOf(step: String?, state: String?): String? = when {
                step != null -> "交接进行中…"              // 0.6.1: step 由网关广播
                state == "running" -> "交接已在其他端处理"
                state == "pending" -> "建议交接"
                else -> null
            }

            suspend fun claim(node: String, profile: String): Boolean {
                val won = api.startHandoff(node, profile)
                return if (won) true else false
            }
        """.trimIndent()

        private val CSV = """
            node,profile,version,build,handoff_state
            node-1,default,0.6.1,284,pending
            node-3,default,0.6.1,284,running
            m1,default,0.6.1,284,resolved
            m4,default,0.6.1,284,
            devbox,default,0.6.1,284,pending
        """.trimIndent()

        private val PLAIN = """
            2026-10-30T11:24:27Z frame op=handoff.progress step=writing key=node-3/default
            2026-10-30T11:24:29Z handoff claimed key=node-3/default（执行在网关）
            2026-10-30T11:24:31Z handoff.progress step=rotating
        """.trimIndent()
    }
}
