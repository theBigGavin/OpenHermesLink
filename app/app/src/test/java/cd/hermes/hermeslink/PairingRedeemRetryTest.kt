package cd.hermes.hermeslink

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 配对兑换的重试策略（M-458）。
 *
 * 由来：真实用户路径（也是 device_pairing 门禁的路径）是「一次点击 → 一次 redeem」。中转腿偶发的一次
 * 连接抖动会让这一次失败、App 停在 Connection。redeemPairing 现在对**网络层**失败有界重试，这一组
 * 证明它确实重试、且有界（不会无限转），失败的形状仍是可分类的传输错误（IOException → 界面显示
 * "Cannot reach the server"）。
 *
 * 不重试 HTTP 4xx/5xx 与解析错误的行为由既有 PairingResponseTest + 对码一次性语义保证：网关一旦
 * 处理过，重试会拿到 404（`code not valid`），不会再转。
 */
class PairingRedeemRetryTest {

    @Test
    fun `an unreachable server is retried a bounded number of times then fails`() = runBlocking {
        val t0 = System.currentTimeMillis()
        val err = try {
            redeemPairing("http://127.0.0.1:1", "ABCDEF")
            null
        } catch (t: Throwable) {
            t
        }
        val ms = System.currentTimeMillis() - t0
        assertTrue("unreachable server must surface a transport failure", err is java.io.IOException)
        // 退避合计 = 700 + 1500 = 2200 ms（连接被拒是瞬时的）。证明它跑完了整条重试链、且没有死转。
        val expectedMin = PAIR_REDEEM_BACKOFF_MS.sum()
        assertTrue("must exhaust the bounded backoff (took ${ms}ms, expected ≥ ${expectedMin}ms)",
            ms >= expectedMin - 200)
        assertTrue("must stay bounded (took ${ms}ms)", ms < 15_000)
    }
}
