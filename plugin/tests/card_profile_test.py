#!/usr/bin/env python3
"""G-366: a card's (node, profile) must come from the conversation, never a session id.

Measured in production (2026-11-20): the owner fired `offer_choices` and the card landed as
`profile=20261120_011206_47689d7a` — the id of the turn's *session*, not the chat. The app filters
history and the decision panel by profile, so that card was invisible everywhere. The old routing
accepted whatever chat id it was handed (including one sent inside the tool kwargs) and only fell
back to configured profiles when nothing was found.

This gate pins the contract with a session fixture whose session -> profile map is EMPTY ("查不到
chat 映射"), which is the condition under which the wrong value used to slip through:

  * a session id passed as a kwarg chat id, or remembered as the last chat, is never accepted as a
    profile;
  * when the map cannot resolve the session, a single-profile node falls back to that profile (and
    logs why) instead of using the session id;
  * a multi-profile node REFUSES the card rather than guess (fail-closed) — no frame is sent;
  * a resolvable session DOES route to its profile (the fix is not "always default");
  * a normal, non-session chat id is untouched.

Hermetic on purpose: imports only ``hermeslink.choices`` (stdlib), so it runs both in the lane
sandbox and under hlopd without the gateway package, aiohttp, ssh, or a live database. It asserts
the profile the node would put on the card frame — the exact value the gateway persists.

    python3 plugin/tests/card_profile_test.py
"""

import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path

# Load choices.py directly: `import hermeslink.choices` runs the package __init__, which pulls in
# adapter -> gateway.* — absent in the lane sandbox. This module is stdlib-only by design, so a
# file-level load keeps the gate runnable both in the lane and under hlopd.
_CHOICES_PATH = Path(__file__).resolve().parents[1] / "hermeslink" / "choices.py"
_spec = importlib.util.spec_from_file_location("hermeslink_choices_under_test", _CHOICES_PATH)
choices = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = choices
_spec.loader.exec_module(choices)

SESSION = "20261120_011206_47689d7a"
TITLE = "选一个方案"
OPTIONS = [{"value": "A", "label": "方案 A"}, {"value": "B", "label": "方案 B"}]

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


class _Result:
    success = True
    message_id = "card-1"
    error = None


class FakeAdapter:
    """Only the surface `choices` reads, plus a fake card sink.

    ``profile_for_session`` mirrors the real adapter's seam: the gateway-routing map. An empty map
    is the "查不到 chat 映射" fixture.
    """

    def __init__(self, profiles, *, last_chat=None, last_at=None, mapping=None, resolver_raises=False):
        self._profiles = list(profiles)
        self._active_chat_id = None
        self._last_chat_id = last_chat
        self._last_chat_at = time.monotonic() if last_at is None else last_at
        self._mapping = dict(mapping or {})
        self._resolver_raises = resolver_raises
        self.sent = []

    def profile_for_session(self, session_id):
        if self._resolver_raises:
            raise RuntimeError("routing map unreadable (fixture)")
        return self._mapping.get(str(session_id))

    async def send_choice_options(self, *, chat_id, title, text, options):
        self.sent.append({"chat_id": chat_id, "title": title, "options": options})
        return _Result()


async def _offer(adapter, **kwargs):
    saved = choices.live_adapter
    choices.live_adapter = lambda: adapter
    try:
        return json.loads(await choices.offer_choices(
            {"title": TITLE, "options": OPTIONS}, **kwargs))
    finally:
        choices.live_adapter = saved


def _sent_profile(adapter):
    return adapter.sent[-1]["chat_id"] if adapter.sent else None


async def main() -> int:
    print(f"fixture session={SESSION} (session->profile map empty unless stated)")

    # 1. The turn's session id smuggled in as a kwarg chat id (the production shape).
    a1 = FakeAdapter(["default"])
    out1 = await _offer(a1, chat_id=SESSION)
    check("a session id passed as chat_id is not used as the profile",
          out1.get("ok") is True and _sent_profile(a1) == "default" and _sent_profile(a1) != SESSION,
          f"ok={out1.get('ok')} profile={_sent_profile(a1)!r}")

    # 2. The remembered "last chat" is the session id (the other way it leaks in).
    a2 = FakeAdapter(["default"], last_chat=SESSION)
    out2 = await _offer(a2, session_id=SESSION)
    check("a session id remembered as the last chat is not used as the profile",
          out2.get("ok") is True and _sent_profile(a2) == "default" and _sent_profile(a2) != SESSION,
          f"ok={out2.get('ok')} profile={_sent_profile(a2)!r}")

    # 3. Multi-profile node, session unmapped -> fail-closed, nothing sent.
    a3 = FakeAdapter(["default", "work"], last_chat=SESSION)
    out3 = await _offer(a3, session_id=SESSION)
    check("with several profiles and no mapping the card is refused, not guessed",
          out3.get("ok") is False and not a3.sent,
          f"ok={out3.get('ok')} sent={a3.sent!r}")

    # 4. A resolvable session routes to its own profile (the fix is not a blanket "default").
    a4 = FakeAdapter(["default", "work"], last_chat=SESSION, mapping={SESSION: "work"})
    out4 = await _offer(a4, session_id=SESSION)
    check("a mapped session routes to its real profile",
          out4.get("ok") is True and _sent_profile(a4) == "work",
          f"ok={out4.get('ok')} profile={_sent_profile(a4)!r}")

    # 5. The session id from the kwarg is the resolution key even when no session_id kwarg exists.
    a5 = FakeAdapter(["default", "work"], mapping={SESSION: "work"})
    out5 = await _offer(a5, chat_id=SESSION)
    check("a session id in chat_id is used as a resolution key, then resolved",
          out5.get("ok") is True and _sent_profile(a5) == "work",
          f"ok={out5.get('ok')} profile={_sent_profile(a5)!r}")

    # 6. Resolver raising (map unreadable) must not fall through to the session id.
    a6 = FakeAdapter(["default"], last_chat=SESSION, resolver_raises=True)
    out6 = await _offer(a6, session_id=SESSION)
    check("a broken session->profile map still never yields the session id",
          out6.get("ok") is True and _sent_profile(a6) == "default",
          f"ok={out6.get('ok')} profile={_sent_profile(a6)!r}")

    # 7. Non-session chat ids are untouched (no regression to the normal path).
    a7 = FakeAdapter(["default"])
    out7 = await _offer(a7, chat_id="other-chat")
    check("an explicit non-session chat id is used as-is",
          out7.get("ok") is True and _sent_profile(a7) == "other-chat",
          f"profile={_sent_profile(a7)!r}")
    a7b = FakeAdapter(["default"], last_chat="default")
    out7b = await _offer(a7b)
    check("a fresh real last-chat is used as-is",
          out7b.get("ok") is True and _sent_profile(a7b) == "default",
          f"profile={_sent_profile(a7b)!r}")

    # 8. The shared predicate: sessions match, profiles do not.
    predicate = getattr(choices, "is_session_id", None)
    check("session-id predicate matches the incident id and rejects profiles",
          callable(predicate)
          and predicate(SESSION)
          and not predicate("default")
          and not predicate("oc-1757600000")
          and not predicate("")
          and not predicate("2026_11_20"),
          f"present={callable(predicate)}")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    print(f"fails={bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
