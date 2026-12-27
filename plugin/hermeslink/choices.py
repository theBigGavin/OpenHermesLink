"""`offer_choices`: let the agent ask with buttons instead of a paragraph of options (§8-②).

The pipeline for tappable choices already existed — the app renders any `options` card, the gateway
keeps it in sync across devices, and a tap resolves through `card.resolve` — but the only thing that
ever produced one was a slash command. When the agent wrote "方案 A/B/C 你选哪个" the user had to
type the answer, which is exactly the case this closes.

There is no core change here on purpose. The tool lives in the platform plugin that already owns the
card machinery, so:
  * the tool's `check_fn` only reports available while THIS adapter is alive (no stray tool on
    Telegram, where the picker means something else);
  * a tap re-enters the adapter's normal inbound path, so the choice reaches the agent as a user
    message in that chat — the same turn shape as typing it, with history, streaming and the undo
    window all unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_OPTIONS = 6
ALLOWED_STYLES = {"", "primary", "danger"}

#: Hermes session ids are ``<date>_<time>_<hex>`` (e.g. ``20261120_011206_47689d7a``). A session is
#: NOT a chat: ``(node, profile)`` names the long-lived conversation, while a session is one run
#: inside it. When the turn's session id is mistaken for a profile the card is filed where the app
#: never looks (G-366: a real card landed under ``profile=20261120_011206_47689d7a``, invisible in
#: both the conversation and the decision panel). This predicate is the single definition; the
#: adapter imports it so the audit/stream paths refuse the same shape.
SESSION_ID_RE = re.compile(r"^\d{8}_\d{6}_[0-9a-fA-F]{6,}$")


def is_session_id(value: Any) -> bool:
    """True when ``value`` has the shape of a Hermes session id, not a chat/profile name."""
    return bool(value) and bool(SESSION_ID_RE.match(str(value).strip()))


def normalize_options(raw: Any) -> List[Dict[str, str]]:
    """Options as the app wants them: `{value,label,style}`, values unique and non-empty.

    A card with a blank value is a dead button (the tap has nothing to send back), so such entries
    are dropped rather than rendered; the first occurrence of a duplicated value wins.
    """
    out: List[Dict[str, str]] = []
    seen = set()
    for item in raw or []:
        if isinstance(item, str):
            value = item.strip()
            label = value
            style = ""
        elif isinstance(item, dict):
            value = str(item.get("value") or "").strip()
            label = str(item.get("label") or value).strip() or value
            style = str(item.get("style") or "").strip().lower()
        else:
            continue
        if not value or value in seen:
            continue
        seen.add(value)
        out.append({"value": value, "label": label, "style": style if style in ALLOWED_STYLES else ""})
        if len(out) >= MAX_OPTIONS:
            break
    return out


#: Card kinds whose card stands for an owner DECISION (G-367 / M-438). An exec-approval ("is it
#: OK to run this command?") and an agent-authored `offer_choices` card ("A or B?") both need the
#: owner to pick; a model picker / slash-command confirm is a UI control, not a decision, so the
#: adapter does not file one for them.
DECISION_CARD_KINDS = frozenset({"approval", "card"})


def decision_frame(
    *, profile: str, card_kind: str, card_id: str, title: str,
    background: str = "", options: Optional[List[Dict[str, Any]]] = None,
    recommendation: str = "",
) -> Dict[str, Any]:
    """The `op=decision` frame that files the decision a card stands for (G-367 / M-438).

    Pure, so the shape is pinned by a test rather than by eyeballing: the gateway links the filed
    row to the card by (card_id, card_kind) -> the card's message seq, which is what lets answering
    the card flip the row. Kept here (not in the adapter) so it is importable without the Hermes
    core and its contract is testable on its own.
    """
    kind = str(card_kind or "card").strip().lower()
    if kind not in DECISION_CARD_KINDS:
        kind = "card"
    return {
        "op": "decision",
        "target": {"profile": str(profile or "").strip()},
        "card_kind": kind,
        "card_id": str(card_id or ""),
        "title": str(title or "").strip(),
        "background": str(background or ""),
        "options": list(options or []),
        "recommendation": str(recommendation or ""),
    }


def live_adapter():
    """The adapter running in this process, if any (the card must be posted on a live link)."""
    from . import adapter as adapter_module

    # The plugin already keeps a weak set of live adapters (the stream hooks use it); reuse it
    # instead of a second registry that could disagree with it.
    for adapter in list(adapter_module._LIVE_ADAPTERS):
        return adapter
    return None


def available() -> bool:
    """`check_fn`: the tool exists only where a choice card can actually be delivered."""
    return live_adapter() is not None


def _err(message: str) -> str:
    return json.dumps({"ok": False, "error": message})


#: How long "the chat that just spoke" stays a valid answer. A tool call happens inside the turn
#: that message started, so minutes are generous; anything older is a stale guess and the tool
#: should ask instead of dropping a card into the wrong conversation.
LAST_CHAT_WINDOW_S = 900.0


def _session_to_profile(adapter, session_id: str) -> Optional[str]:
    """Resolve a Hermes session id to the profile that owns that conversation.

    The adapter's ``profile_for_session`` (the gateway-routing map) is the authority. The lazy
    import keeps this module importable without the gateway package (the pure-function tests), and
    a failure to resolve is ``None`` — never a guess.
    """
    if not session_id:
        return None
    resolver = getattr(adapter, "profile_for_session", None)
    if not callable(resolver):
        try:
            from . import adapter as _adapter  # lazy: avoid importing gateway.* at module load
            resolver = _adapter._profile_from_session
        except Exception:
            logger.debug("hermeslink: session->profile resolution unavailable", exc_info=True)
            return None
    try:
        return resolver(session_id) or None
    except Exception:
        logger.debug("hermeslink: profile_for_session(%s) failed", session_id, exc_info=True)
        return None


def _chat_id(kwargs: Dict[str, Any], adapter) -> str:
    """The conversation the card belongs in — a real profile, NEVER a session id (G-366).

    Order, most specific first:
      1. an explicit chat id in the tool kwargs (the model may name another conversation);
      2. the chat the adapter is currently dispatching;
      3. the last chat an inbound frame named, when still fresh;
      4. the turn's session id, resolved through the adapter's session -> profile map;
      5. this node's home profile, then its single profile.

    A candidate with the shape of a session id is not a profile: it is remembered as the session
    key for step 4 and never returned raw. Nothing resolvable → "" and the caller refuses, rather
    than filing the card under a per-turn session that the app filters out.
    """
    session_id = str(kwargs.get("session_id") or "").strip()
    for key in ("chat_id", "conversation_id", "chat", "session_chat_id"):
        value = kwargs.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        if is_session_id(value):
            session_id = session_id or value
            continue
        return value
    active = getattr(adapter, "_active_chat_id", None)
    if isinstance(active, str) and active.strip() and not is_session_id(active):
        return active.strip()
    # A tool runs after the inbound dispatch returned, so the active field is gone by now; the
    # adapter keeps the last chat it saw plus when, which is the conversation the user is in.
    last = getattr(adapter, "_last_chat_id", None)
    last_at = float(getattr(adapter, "_last_chat_at", 0.0) or 0.0)
    if isinstance(last, str) and last.strip():
        if is_session_id(last):
            session_id = session_id or last.strip()
        elif (time.monotonic() - last_at) <= LAST_CHAT_WINDOW_S:
            return last.strip()

    profile = _session_to_profile(adapter, session_id)
    if profile:
        return profile
    if session_id:
        logger.warning(
            "hermeslink: offer_choices has session %s but could not resolve a profile for it "
            "(no chat id in kwargs, stale/absent last-chat, session->profile map miss); "
            "falling back to the node's configured profile",
            session_id,
        )

    home = os.environ.get("HERMESLINK_HOME_PROFILE", "").strip()
    if home:
        return home
    profiles = getattr(adapter, "_profiles", None) or []
    if len(profiles) == 1:
        return str(profiles[0])
    return ""


async def offer_choices(args: Dict[str, Any], **kwargs: Any) -> str:
    """Post a choice card in the current chat and return immediately.

    Deliberately non-blocking: the tap arrives later as a normal user message, so the agent is not
    left holding a turn open waiting for a human, and a card nobody taps cannot strand a session.
    """
    try:
        adapter = live_adapter()
        if adapter is None:
            return _err("the HermesLink link is not running in this process")
        title = str(args.get("title") or "").strip() or "Choose"
        text = str(args.get("text") or "").strip()
        options = normalize_options(args.get("options"))
        if not options:
            return _err("options must contain at least one entry with a non-empty value")
        chat_id = _chat_id(kwargs, adapter)
        if not chat_id:
            return _err("no active chat to show the choices in")

        res = await adapter.send_choice_options(chat_id=chat_id, title=title, text=text, options=options)
        if not res.success:
            return _err(str(res.error or "could not send the choice card"))
        return json.dumps({
            "ok": True,
            "card_id": res.message_id,
            "values": [o["value"] for o in options],
            "note": ("The card is on the user's screen. Do not answer again for them — their tap "
                     "arrives as a normal message in this chat and the conversation continues then."),
        }, ensure_ascii=False)
    except Exception as exc:  # never raise into the agent loop
        logger.warning("hermeslink: offer_choices failed: %s", exc, exc_info=True)
        return _err(f"offer_choices failed: {exc}")


CHOICE_SCHEMA = {
    "name": "offer_choices",
    "description": (
        "Ask the user to pick one of a few options with tappable buttons instead of listing them in "
        "prose. Use it when you have already decided the options and only the choice is missing — "
        "plan variants, which of two files to open, yes/no on a risky step. Returns immediately; the "
        "user's tap arrives later as a normal message in this chat."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short question shown above the buttons."},
            "text": {"type": "string", "description": "Optional detail under the title (one or two lines)."},
            "chat_id": {"type": "string",
                        "description": ("Only when the choices belong in a conversation other than the one "
                                        "that just spoke. Leave it out normally.")},
            "options": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_OPTIONS,
                "description": "The choices, in the order they should be shown.",
                "items": {
                    "type": "object",
                    "properties": {
                        "value": {"type": "string", "description": "What is sent back when tapped."},
                        "label": {"type": "string", "description": "What the button reads. Defaults to value."},
                        "style": {"type": "string", "enum": ["", "primary", "danger"],
                                  "description": "Optional emphasis: primary for the recommended one."},
                    },
                    "required": ["value"],
                },
            },
        },
        "required": ["title", "options"],
        "additionalProperties": False,
    },
}
