package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M-442 收藏夹会话·两端 UI（Android 侧纯逻辑）。
 *
 * 口径与网关侧 M-441 一致：收藏夹是一个真的 `(node, profile)` 行，但它的 node 是合成的，
 * **从来不是一台机器**。所以这一层只负责三件事，且都必须能在没有节点、没有历史时成立：
 *  ① 列表里可见（哪怕还没丢过任何东西）；
 *  ② 恒排最前（凌驾于用户置顶之上，且不写 pin）；
 *  ③ 节点轴（筛选胶囊）不把它当节点。
 */
class FavoritesSessionTest {

    private fun contact(
        profile: String,
        lastSeq: Long = 1,
        node: String = "n",
        favorites: Boolean = false,
        title: String? = null,
    ) = Contact(
        node = node,
        profile = profile,
        online = false,
        preview = "",
        lastSeq = lastSeq,
        title = title,
        favorites = favorites,
    )

    private val fav = contact("favorites", lastSeq = 0, node = "_favorites",
        favorites = true, title = "收藏夹")

    /** ① 还没丢过东西的收藏夹，也必须出现在会话列表里。 */
    @Test
    fun favoritesVisibleWithoutHistory() {
        val rows = conversationRows(listOf(fav, contact("default", lastSeq = 0)))
        assertEquals(listOf("favorites"), rows.map { it.profile })
    }

    /** 普通会话没有历史就还是"端点"，不进会话列表（旧行为不变）。 */
    @Test
    fun plainEndpointWithoutHistoryIsNotAConversation() {
        assertTrue(conversationRows(listOf(contact("default", lastSeq = 0))).isEmpty())
    }

    /** ② 恒排最前，即使别的会话被用户置顶。 */
    @Test
    fun favoritesSortsAboveUserPins() {
        val list = listOf(contact("a"), contact("b"), fav)
        val ordered = orderConversations(list, setOf("n/a"))
        assertEquals(listOf("favorites", "a", "b"), ordered.map { it.profile })
    }

    /** 收藏夹的排序不依赖 pin：不写 pin 也恒在第一位（每台设备一致）。 */
    @Test
    fun favoritesNeedsNoPinToLead() {
        val ordered = orderConversations(listOf(contact("a"), fav), emptySet())
        assertEquals("favorites", ordered.first().profile)
    }

    /** 没有收藏夹时，旧排序语义逐字不变（回归）。 */
    @Test
    fun withoutFavoritesOrderingIsUnchanged() {
        val list = listOf(contact("a"), contact("b"))
        assertEquals(list, orderConversations(list, emptySet()))
    }

    /** ③ 显示名用 owner 可辨的标题（如「收藏夹」），不是合成的 `node · profile`。 */
    @Test
    fun favoritesShowsOwnerTitle() {
        assertEquals("收藏夹", fav.displayTitle)
    }

    /** 普通会话没有标题时退回 `node · profile`（旧行为不变）。 */
    @Test
    fun plainContactFallsBackToNodeProfile() {
        assertEquals("n · default", contact("default").displayTitle)
    }

    /** favorites 默认 false：老构造点/老载荷不会被误判成收藏夹。 */
    @Test
    fun favoritesDefaultsToFalse() {
        assertFalse(contact("default").favorites)
    }
}
