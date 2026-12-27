"""The owner decision an agent ASKS FOR in prose — detected at the production end (G-367).

Why this exists. The gateway already files a decision when it ingests a card an owner must answer
(M-496): an exec-approval or an `offer_choices` card becomes a `decisions` row linked to the card's
message seq, and answering the card flips it. But an agent very often asks in PROSE instead —
"这个方案要不要我继续？你定" — with no card and no tool call. Then nothing writes the table, the panel
stays empty, and the owner sees "决策面板一条都没出现过" (#363). The gateway already ingests every
node message, so it is the production end that can notice the ask without a separate frame.

The trigger is deliberately narrow and readable: a plain node `message` whose text contains one of
[ASK_MARKERS]. The marker class is the story's own ("要你拍板/要不要/你定" 类措辞); anything wider
would file decisions for ordinary prose, which is the exact failure this story is fixing in reverse.

Pure (no store, no I/O) so the rule is pinned by a unit test rather than by eyeballing.
"""

from __future__ import annotations

#: The phrases that mean "the owner must decide". Kept short and literal on purpose.
ASK_MARKERS = (
    "要你拍板",
    "你拍板",
    "要不要",
    "你定",
    "你来定",
    "你决定",
    "怎么选",
    "选哪个",
)

#: Longest title we mint from a message; the panel row is one line.
MAX_TITLE_CHARS = 80

#: Stable title when the ask is only markers and has no readable text (the server refuses a blank
#: title with 400).
FALLBACK_TITLE = "需要你拍板"


def is_ask(text: str) -> bool:
    """True when ``text`` contains one of the decision-asking markers."""
    text = text or ""
    return bool(text.strip()) and any(m in text for m in ASK_MARKERS)


def title_for(text: str) -> str:
    """A one-line title for the decision, from the message body.

    The row the owner reads must be the ask itself, not a generic label, so: first non-blank line,
    leading markdown markers stripped, whitespace collapsed, trimmed to [MAX_TITLE_CHARS]. A message
    that is only markers still gets a stable fallback rather than an empty title.
    """
    first = ""
    for line in (text or "").splitlines():
        if line.strip():
            first = line
            break
    stripped = first.strip().lstrip("#>-*+ \t").replace("**", "").replace("`", "")
    stripped = " ".join(stripped.split())
    title = stripped or FALLBACK_TITLE
    return title if len(title) <= MAX_TITLE_CHARS else title[: MAX_TITLE_CHARS - 1] + "…"


def reply_option(text: str) -> str:
    """The `decided_option` recorded when the owner answers a prose ask (the panel shows
    `已决策：<option>`). The reply is the answer, so surface its first line rather than a generic
    word."""
    return title_for(text)
