package cd.hermes.hermeslink

/**
 * Reconcile one chat row against a REST snapshot (report F5).
 *
 * A snapshot is taken when the request starts, so a socket frame that landed while the request
 * was in flight is **newer** than the answer. The old `clear() + addAll(snapshot)` therefore moved
 * previews, timestamps and the unread marker backwards, which looked like messages arriving and
 * then un-arriving.
 *
 * Rules, in the order they matter:
 *  * the row with the higher `lastSeq` owns preview/time/direction — that is the one the user
 *    actually saw last;
 *  * presence is **latest-wins** (#258): the REST snapshot is the fallback source of truth and a
 *    `false` must reach the UI. The only exception is a presence frame that landed AFTER the pull
 *    started — that is newer than the snapshot and must not be rolled back, so the caller passes
 *    [incomingOnlineIsNewer] = false for that node (F5). #109's monotonic OR is retired: it made
 *    `false` unable to win, so a node that dropped stayed green until the next pull;
 *  * the read cursor is max-wins, like every other cursor in this app;
 *  * `pending` is NOT merged: it is a server-only fact recomputed from the cards table on every
 *    request, so a stale local row must never keep its old count, and a fresh snapshot must always
 *    win. Taking the `local` branch wholesale dropped it to zero, which is how the R1 badge stayed
 *    invisible with seven decisions waiting.
 */
internal fun mergeContactRow(
    local: Contact,
    incoming: Contact,
    incomingOnlineIsNewer: Boolean = true,
): Contact {
    val online = mergeOnline(local.online, incoming.online, incomingOnlineIsNewer)
    // A-364: node_state / last_active_at follow the same latest-wins rule as `online`. A presence
    // frame that landed after the snapshot started is newer for the boolean, but it carries no
    // node_state — so the fresh REST snapshot still owns it (fall back to the last known value only
    // when the snapshot omits the field).
    val nodeState = if (incomingOnlineIsNewer) (incoming.nodeState ?: local.nodeState)
    else (local.nodeState ?: incoming.nodeState)
    val lastActiveAt = if (incomingOnlineIsNewer) (incoming.lastActiveAt ?: local.lastActiveAt)
    else (local.lastActiveAt ?: incoming.lastActiveAt)
    if (incoming.lastSeq >= local.lastSeq) {
        return incoming.copy(
            online = online,
            readSeq = maxOf(incoming.readSeq, local.readSeq),
            nodeState = nodeState,
            lastActiveAt = lastActiveAt,
            // A blank preview is never more informative than a non-blank one. The REST snapshot
            // carries only the message TEXT (`store.contacts`), so a chat whose newest message is
            // pure-attachment (empty text) comes back blank even though the list had derived
            // "[File] handbook-v2.md" from the live frame (previewOfMessage). Without this the 30s
            // refresh would re-blank every attachment-only row and the file would vanish from the
            // list again — the owner's "手册还没发给我". A live frame for a newer text message
            // overwrites this, so no non-blank text preview is ever lost.
            preview = if (incoming.preview.isBlank()) local.preview else incoming.preview,
        )
    }
    return local.copy(
        online = online,
        readSeq = maxOf(incoming.readSeq, local.readSeq),
        pending = incoming.pending,
        nodeState = nodeState,
        lastActiveAt = lastActiveAt,
    )
}

/**
 * Chats the server no longer lists, keyed by the **(node, profile) pair** — not by profile name.
 *
 * Owner reported "两个 syslog 会话": a probe node had registered itself under the real profile name
 * `syslog`, so the list held `node-1/syslog` and `card-probe-<ts>/syslog`. The old prune compared
 * profile names only, saw `syslog` in the server answer and kept both — the stale one survived every
 * refresh and cold start forever. Comparing the pair is the only correct key: a profile name is not
 * unique across nodes, and a node is not unique across profiles.
 */
internal fun staleConversations(local: List<Contact>, fresh: List<Contact>): List<Contact> {
    val keep = fresh.map { it.node to it.profile }.toSet()
    return local.filter { (it.node to it.profile) !in keep }
}

/**
 * Which contacts the chat list shows as conversations (M-442).
 *
 * A row needs history (`lastSeq > 0`) to be a "conversation" — except the favorites session, whose
 * whole point is a fixed destination you can always drop things into. An empty favorites row must
 * still be visible (it is the invitation), so it bypasses the history filter.
 */
internal fun conversationRows(contacts: List<Contact>): List<Contact> =
    contacts.filter { it.lastSeq > 0 || it.favorites }

/**
 * Chat list order (report P1-4): pinned rows first, everything else untouched.
 *
 * A stable partition, not a re-sort: the server's order is "newest activity first", and re-sorting
 * the remainder here would let a pin silently change the order of rows the user did not touch.
 *
 * M-442: the favorites session (`contact.favorites`) is a local, node-less chat that must always sit
 * at the very top — above user pins — because it is not one conversation among many but a fixed
 * destination (like WeChat's 文件传输助手). It is treated as pinned without writing a pin, so the
 * ordering is the same on every device and a user cannot accidentally bury it.
 */
internal fun orderConversations(list: List<Contact>, pinned: Set<String>): List<Contact> {
    val (favorites, others) = list.partition { it.favorites }
    if (others.isEmpty()) return favorites
    // Match the PAIR, the same key the pin action writes: comparing the bare profile name meant a
    // pinned row never moved (six nodes all have `default`), so 置顶 looked like it did nothing.
    val (top, rest) = others.partition { "${it.node}/${it.profile}" in pinned }
    return favorites + top + rest
}
