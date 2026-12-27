package cd.hermes.hermeslink

/**
 * In-app ring buffer for the message pipeline.
 *
 * A phone has no logcat, and "my bubble flashed and vanished" cannot be diagnosed from a screenshot.
 * This keeps the last few hundred pipeline events (send → queue → dispatch → frame → merge → what
 * the chat decided to render) so the user can hand the sequence over in one tap.
 *
 * M-781: the buffer now lives in the single [HlLog] facade — this object stays as the pipeline's
 * named entry point so the (many) existing callers keep working, and so the send path stays tiny.
 */
object DebugLog {

    fun add(tag: String, message: String) = HlLog.store(tag, message)

    fun dump(): String = HlLog.dump()

    fun clear() = HlLog.clear()
}
