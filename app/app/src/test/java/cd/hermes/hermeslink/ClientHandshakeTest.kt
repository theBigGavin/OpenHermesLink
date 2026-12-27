package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * #174 — 配对/重连后客户端该不该立刻建链、握手失败怎么退避、已在连接时会不会开第二条。
 *
 * 三台设备同形（OP5973L1 / Mario_12_2_5G / ZTE）：配对兑换成功，网关侧却长时间没有 WS hello，
 * 杀掉 App 重开才恢复。判据是 Link.kt 里被真实路径调用的两个纯函数：[pairingLink] ← 配对屏的
 * `Link.connectAfterPairing`；[reconnectDelayS] ← `runLink` 的重试路径。回退任一处的真实逻辑
 * （去掉 linkActive 分支、改掉退避序列/封顶）下面都会变红。
 */
class ClientHandshakeTest {

    @Test
    fun redeemSuccessDialsAtOnceOnAColdLink() {
        // 兑换成功、凭据刚换：立刻建链，而不是等用户再点一次或等下次冷启动。
        assertEquals(PairingLink.DIAL_NOW, pairingLink(true, credentialChanged = true, linkActive = false))
        // 凭据没换但当前没有活链路（之前失败过）：同样要立刻拨。
        assertEquals(PairingLink.DIAL_NOW, pairingLink(true, credentialChanged = false, linkActive = false))
    }

    @Test
    fun notConfiguredNeverDials() {
        assertEquals(PairingLink.UNCONFIGURED, pairingLink(false, credentialChanged = true, linkActive = false))
        assertEquals(PairingLink.UNCONFIGURED, pairingLink(false, credentialChanged = false, linkActive = true))
    }

    @Test
    fun repeatTriggerWhileLinkIsUpOpensNoSecondSocket() {
        // #173 重连风暴：已在连接/已连上时同一份凭据再触发，绝不开第二条 socket。
        assertEquals(PairingLink.ALREADY_UP, pairingLink(true, credentialChanged = false, linkActive = true))
    }

    @Test
    fun repairToAnotherGatewayStillRedials() {
        // 重配到另一个网关时旧 socket 的凭据已作废，即使链路健在也必须重拨。
        assertEquals(PairingLink.DIAL_NOW, pairingLink(true, credentialChanged = true, linkActive = true))
    }

    @Test
    fun handshakeFailureSchedulesRetryOnABackoff() {
        // 链路没在窗口内起来（hello.ack 超时）：安排一次从 1s 起递退的重试，不是立刻狂打。
        assertEquals(1L, reconnectDelayS(0))
        assertEquals(2L, reconnectDelayS(1))
        assertEquals(10L, reconnectDelayS(3))
    }

    @Test
    fun backoffIsCappedSoRetriesCannotRunAway() {
        // 封顶 = 不能无限增长（也不越界）：超过序列后稳定停在最大值。
        assertEquals(60L, reconnectDelayS(RECONNECT_BACKOFF_S.lastIndex))
        assertEquals(60L, reconnectDelayS(Int.MAX_VALUE))
        assertEquals(1L, reconnectDelayS(-1))
    }
}
