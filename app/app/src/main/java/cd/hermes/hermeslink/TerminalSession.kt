package cd.hermes.hermeslink

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.graphics.Color
import org.connectbot.terminal.TerminalEmulator
import org.connectbot.terminal.TerminalEmulatorFactory

/**
 * Process-wide SSH session for the terminal tab.
 *
 * The session used to live in the composable, so switching tabs (or rotating) tore the shell
 * down — the SSH connection, the scrollback and the PTY were all tied to the view's lifetime.
 * A terminal is a long-lived thing: holding it here means the tab can come and go while the
 * session keeps running, and re-entering the tab shows the same screen with its history.
 *
 * Everything is created lazily on the main looper because termlib's emulator is main-thread
 * bound. All mutation happens from the UI thread.
 */
object TerminalSession {

    var terminal: SshTerminal? = null
        private set

    var emulator: TerminalEmulator? = null
        private set

    val connected = mutableStateOf(false)
    val error = mutableStateOf<String?>(null)

    /** Created once per process: the emulator owns scrollback and the palette. */
    fun emulatorOrCreate(): TerminalEmulator {
        emulator?.let { return it }
        val created = TerminalEmulatorFactory.create(
            initialRows = 24,
            initialCols = 80,
            defaultForeground = Color(0xFFE6E6E6),
            defaultBackground = Color(0xFF0B0F14),
            boldAsBright = true,
            onKeyboardInput = { bytes -> terminal?.sendBytes(bytes) },
            onResize = { dims ->
                terminal?.resize(dims.columns, dims.rows, dims.widthPixels, dims.heightPixels)
            },
        )
        // termlib ships no palette; without one every SGR colour collapses to the default
        // foreground, which is why `ls --color=always` looked plain white.
        // Applied at creation, before any output is parsed. Setting the palette later (from a
        // LaunchedEffect, as this did at first) silently left already-parsed cells in the default
        // foreground, which is why `ls --color=always` looked plain white.
        created.setAnsiPalette(
            intArrayOf(
                0xFF1C1C1C.toInt(), 0xFFD26B6B.toInt(), 0xFF7FD1AE.toInt(), 0xFFD1A85A.toInt(),
                0xFF6FA8DC.toInt(), 0xFFB07FD1.toInt(), 0xFF5AC8D1.toInt(), 0xFFD0D0D0.toInt(),
                0xFF5F5F5F.toInt(), 0xFFFF8A80.toInt(), 0xFF9BE8C4.toInt(), 0xFFF0C674.toInt(),
                0xFF8AB4F8.toInt(), 0xFFD7A6F5.toInt(), 0xFF8FD8E0.toInt(), 0xFFFFFFFF.toInt(),
            )
        )
        created.setDefaultColors(0xFFE6E6E6.toInt(), 0xFF0B0F14.toInt())
        emulator = created
        return created
    }

    fun attach(session: SshTerminal) {
        terminal = session
        connected.value = true
        error.value = null
    }

    fun fail(message: String) {
        disconnect()
        error.value = message
    }

    fun disconnect() {
        terminal?.disconnect()
        terminal = null
        connected.value = false
    }
}
