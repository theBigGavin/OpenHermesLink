"""The panel's merge rule, in one place (M-438).

Both clients (Android `DecisionPanel.kt`, macOS `DecisionPanel.swift`) build the decision panel
the same way: **the server's `decisions` list PLUS one row per pending approval/choice card the
device already knows about** in that chat. That merge is what makes the panel show anything at all
today (the server table used to be empty — that was #363/A-363).

M-438 adds the missing server producer: the node files a decision for the card it just posted (an
exec-approval, or an `offer_choices` question), linked by ``decisions.message_seq`` = the card's
message seq. If the endpoint returned both the card-backed decision and the client also merged the
card, the same question would be listed twice. So the rule this module owns is:

    a decision that a STILL-PENDING card stands for is not returned by the decisions endpoint —
    the client's card merge already shows it. Once the card is answered the gateway flips the
    decision to ``decided``, the card leaves the pending set, and the row becomes the single
    visible record.

``panel_decisions`` is the pure half (no DB) so the rule is pinned by a test instead of being read
off a running server; ``Store.pending_card_message_seqs`` is the SQL half that answers "which of
these message seqs is still a pending card", using the same predicate as ``contacts()``.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Set


def panel_decisions(rows: Iterable[Dict[str, Any]], pending_card_seqs: Set[int]) -> List[Dict[str, Any]]:
    """The decisions the panel endpoint returns: `rows` minus pending card-backed duplicates.

    A row is hidden only when its ``message_seq`` names a message that is in ``pending_card_seqs``.
    Rows with no card link (``message_seq`` is ``None`` — every decision the REST endpoint or the
    panel created) are always returned. A seq that names a card which is already answered,
    superseded or deleted is not in the set, so the row is returned too.
    """
    pending = {int(s) for s in (pending_card_seqs or set()) if s is not None}
    out: List[Dict[str, Any]] = []
    for row in rows:
        seq = row.get("message_seq")
        if seq is not None and int(seq) in pending:
            continue
        out.append(row)
    return out
