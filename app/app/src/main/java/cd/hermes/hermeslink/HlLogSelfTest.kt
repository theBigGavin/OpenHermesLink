package cd.hermes.hermeslink

/**
 * M-791 self-check for the trace-level logging facade.
 *
 * The masking rules in [HlLog] are the privacy boundary for trace logging, so they must be
 * verifiable without reading the code "and it looks fine": this object applies [HlLog.sanitize] to a
 * sample secret and asserts the plaintext is gone. It is pure (no network, no context) so it can be
 * exercised from a diagnostics screen or a gate that re-runs the same rule list.
 */
object HlLogSelfTest {

    /** A sample that must never survive masking verbatim (shape mirrors a device secret). */
    const val SAMPLE_TOKEN = "HLTRACE-SAMPLE-TOKEN-0123456789"

    /** True when the facade masks the sample token and leaves a visible mask marker. */
    fun maskSelfCheck(): Boolean {
        val sample = """{"device_secret":"$SAMPLE_TOKEN","text":"hi"}"""
        val masked = HlLog.sanitize(sample)
        return !masked.contains(SAMPLE_TOKEN) && masked.contains("***")
    }

    /** One entry/exit pair so the trace level is exercised through the facade (dev-only no-op in release). */
    fun traceSelfCheck(): Boolean {
        val t0 = System.nanoTime()
        HlLog.traceEnter("HlLogSelfTest.traceSelfCheck", mapOf("sampleChars" to SAMPLE_TOKEN.length))
        try {
            return maskSelfCheck()
        } finally {
            HlLog.traceExit(
                "HlLogSelfTest.traceSelfCheck",
                mapOf("sampleChars" to SAMPLE_TOKEN.length),
                ms = (System.nanoTime() - t0) / 1_000_000,
            )
        }
    }
}
