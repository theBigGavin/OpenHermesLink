package cd.hermes.hermeslink

import android.os.Bundle
import androidx.activity.ComponentActivity
import kotlinx.coroutines.runBlocking

/**
 * Debug-only entry for the performance probe.
 *
 *   adb shell am start -n cd.hermes.hermeslink/.PerfHarness
 *
 * The probe normally sits behind 设置 → 维护 → 性能测试, which is awkward to drive from a script.
 * This calls the same `PerfProbe.run`, so the file it writes is the real reading.
 */
class PerfHarness : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Thread {
            val result = runBlocking { PerfProbe.run(this@PerfHarness) }
            result.lines.forEach { android.util.Log.i("PerfHarness", it) }
            runOnUiThread { finish() }
        }.start()
    }
}
