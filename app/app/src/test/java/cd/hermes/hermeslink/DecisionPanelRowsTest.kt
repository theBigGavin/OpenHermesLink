package cd.hermes.hermeslink

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A-363: the decision panel must show the decisions the owner is actually waiting on.
 *
 * Real reading that drove this: the server `decisions` table had **0 rows** while `messages` held
 * 271 `kind=approval|card` rows. The panel read only `/api/v1/decisions`, so it was empty in every
 * real scenario. These cases pin the panel's merge rule — a live approval/choice card becomes a
 * row, a real decision keeps its 决策/延期 actions, and a card row does not.
 */
class DecisionPanelRowsTest {

    private fun decision(id: String, status: String = "pending", seq: Long? = 7L) =
        GatewayApi.DecisionItem(
            id = id, title = "Ship it", status = status, recommendation = null,
            waitingMs = 1000L, decidedOption = null, messageSeq = seq,
        )

    private fun card(seq: Long, profile: String = "default", kind: String = "approval") =
        GatewayApi.PendingItem(
            seq = seq, node = "n", profile = profile, kind = kind,
            text = "", labels = listOf("批准", "拒绝"), createdAt = null,
            title = "exec: rm -rf /tmp/x",
        )

    @Test
    fun aPendingApprovalCardBecomesAPanelRow() {
        val rows = decisionPanelRows(decisions = emptyList(), cards = listOf(card(5)), profile = "default")
        assertEquals("一条待决审批卡就是面板要找的『一条决策』", 1, rows.size)
        val row = rows.single()
        assertEquals("行名来自卡片的 title", "exec: rm -rf /tmp/x", row.title)
        assertEquals("行指回原消息", 5L, row.messageSeq)
        assertEquals("卡行带着它的种类", "approval", row.cardKind)
        assertEquals("选项来自卡片", listOf("批准", "拒绝"), row.options)
    }

    @Test
    fun otherProfilesCardsAreExcluded() {
        val rows = decisionPanelRows(
            decisions = emptyList(),
            cards = listOf(card(5, profile = "other")),
            profile = "default",
        )
        assertTrue("面板只属于本会话，别的 profile 的卡不能露出来", rows.isEmpty())
    }

    @Test
    fun serverDecisionsAndCardsAreBothShown() {
        val rows = decisionPanelRows(
            decisions = listOf(decision("D-1")),
            cards = listOf(card(5)),
            profile = "default",
        )
        assertEquals("服务端决策与真实卡片都要在", listOf("D-1", "card-5"), rows.map { it.id })
    }

    @Test
    fun aCardRowOffersNoDecideAction() {
        val cardRow = decisionPanelRows(emptyList(), listOf(card(5)), "default").single()
        assertFalse(
            "卡行在聊天里就地答复：面板给它决策按钮会 POST 到不存在的 /decisions/card-5/decide（404）",
            decisionRowTakesAction(cardRow),
        )
    }

    @Test
    fun aRealPendingDecisionKeepsItsActions() {
        assertTrue(
            "真正的服务端决策仍可就地决策/延期",
            decisionRowTakesAction(decision("D-1")),
        )
    }

    @Test
    fun aDecidedDecisionHasNoPendingActions() {
        assertFalse("已决策的行不再有决策/延期按钮", decisionRowTakesAction(decision("D-1", status = "decided")))
    }

    @Test
    fun cardRowsAreLabelledByKind() {
        val approval = decisionPanelRows(emptyList(), listOf(card(5, kind = "approval")), "default").single()
        val chooser = decisionPanelRows(emptyList(), listOf(card(6, kind = "card")), "default").single()
        assertEquals("待审批", decisionRowLabel(approval))
        assertEquals("待选择", decisionRowLabel(chooser))
    }

    @Test
    fun aDecisionTapLeavesTheWaitingTabEvenBeforeTheServerAnswers() {
        // A-363b: on the devbox target the server recorded the choice in ~2s while the panel row sat in
        // 待决策 for 26s (it only moved when the slow response landed). The tap itself must move it.
        val shown = overrideResolvedRows(
            rows = listOf(decision("D-1")),
            overrides = mapOf("D-1" to decision("D-1", status = "decided")),
            onlyPending = true,
        )
        assertTrue("就地决策后行必须立刻离开待决策，不等服务端响应", shown.isEmpty())
    }

    @Test
    fun aDeferTapShowsInAllEvenIfTheServerStillSaysPending() {
        val shown = overrideResolvedRows(
            rows = listOf(decision("D-1")),
            overrides = mapOf("D-1" to decision("D-1", status = "deferred")),
            onlyPending = false,
        )
        assertEquals("全部里显示已延期，不被服务端旧的 pending 覆盖", "deferred", shown.single().status)
        assertEquals("已延期", decisionRowLabel(shown.single()))
    }

    @Test
    fun anOverrideOnlyTouchesItsOwnRow() {
        val shown = overrideResolvedRows(
            rows = listOf(decision("D-1"), decision("D-2")),
            overrides = mapOf("D-1" to decision("D-1", status = "decided")),
            onlyPending = true,
        )
        assertEquals("另一行仍在待决策", listOf("D-2"), shown.map { it.id })
    }

    @Test
    fun pendingCountIsTheWaitingTabSize() {
        // A-368: the handle bubble must equal the 待决策 tab, so it merges both real sources.
        val n = pendingDecisionCount(
            decisions = listOf(decision("D-1"), decision("D-2")),
            cards = listOf(card(5)),
            profile = "default",
        )
        assertEquals("两条待决 + 一张待决卡 = 面板待决策的三条", 3, n)
    }

    @Test
    fun pendingCountIgnoresOtherProfilesCards() {
        val n = pendingDecisionCount(
            decisions = listOf(decision("D-1")),
            cards = listOf(card(5, profile = "other")),
            profile = "default",
        )
        assertEquals("别的会话的卡不算这条聊天的待决数", 1, n)
    }

    @Test
    fun pendingCountDropsResolvedDecisions() {
        val n = pendingDecisionCount(
            decisions = listOf(
                decision("D-1", status = "decided"),
                decision("D-2", status = "deferred"),
            ),
            cards = emptyList(),
            profile = "default",
        )
        assertEquals("已决策/已延期都不再待决，数字必须归零（0 隐藏气泡）", 0, n)
    }

    @Test
    fun pendingCountIsZeroWhenNothingWaits() {
        assertEquals(0, pendingDecisionCount(emptyList(), emptyList(), "default"))
    }

    @Test
    fun theBadgeCountIsExactlyTheWaitingPanelRows() {
        // A-368's acceptance rule, pinned as an invariant: "the badge says N" and "the 待决策 list
        // shows N rows" must be one computation, not two. The badge (no local overrides) and the
        // panel's own 待决策 rows (overrides folded in) must agree for the same input.
        val decisions = listOf(
            decision("D-1"),
            decision("D-2"),
            decision("D-3", status = "decided"),
        )
        val cards = listOf(card(5), card(6, kind = "card"))
        val badge = pendingDecisionCount(decisions, cards, "default")
        val listRows = pendingDecisionPanelRows(decisions, cards, emptyMap(), "default")
        assertEquals("气泡数字 == 待决列表行数", listRows.size, badge)
        assertEquals("两条待决 + 两张待决卡；已决策的不算", 4, badge)
    }

    @Test
    fun aZeroCountDrawsNoBubble() {
        assertFalse(
            "0 条待决时不画气泡（不显示 0）",
            decisionBadgeVisible(pendingDecisionCount(emptyList(), emptyList(), "default")),
        )
        assertTrue("有一条待决就画", decisionBadgeVisible(1))
    }

    @Test
    fun theBadgeTagCarriesTheNumber() {
        assertEquals("待决策气泡 3", decisionBadgeDescription(3))
    }

    @Test
    fun anAnnouncedDecisionEntersTheSharedList() {
        // G-367 client side / #363: the gateway attaches the row it just filed to the ask's broadcast
        // `meta["decision"]`; folding it in is what makes the panel/badge render a decision the
        // gateway filed while the chat was already open (no REST refetch on a live message).
        val after = upsertDecision(emptyList(), decision("D-9"))
        assertEquals("公告的决策必须进入共享列表", listOf("D-9"), after.map { it.id })
    }

    @Test
    fun reAnnouncingTheSameIdReplacesInsteadOfDuplicating() {
        val after = upsertDecision(
            rows = listOf(decision("D-1", status = "pending"), decision("D-2")),
            item = decision("D-1", status = "decided"),
        )
        assertEquals("同一 id 只留一行", listOf("D-2", "D-1"), after.map { it.id })
        assertEquals("最新的状态覆盖旧的", "decided", after.single { it.id == "D-1" }.status)
    }

    @Test
    fun ablankAnnouncedIdIsIgnored() {
        val rows = listOf(decision("D-1"))
        assertTrue("没有 id 的公告不许凭空长出一行", upsertDecision(rows, decision("")) === rows)
    }

    @Test
    fun cardTitlePrefersTheHumanDescriptionOverTheCommand() {
        val meta = JSONObject()
            .put("description", "是否允许运行部署脚本")
            .put("command", "bash deploy.sh")
        assertEquals(
            "审批卡的 title 用 description（command 是 shell 行，不适合当行名）",
            "是否允许运行部署脚本",
            cardTitle(meta, text = ""),
        )
    }

    @Test
    fun cardTitleFallsBackToTheBodyWhenMetaHasNoName() {
        assertEquals("meta 没有可读名时退到正文", "hello", cardTitle(JSONObject(), text = "hello"))
    }
}
