"""Live node connections. One multiplexed WebSocket per node, regardless of profile count.

Nothing here is authoritative — if a link dies the store still holds every message and the
node drains it on reconnect via ``since_seq``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Presence is judged in three states (G-363), from how long ago the node's last *frame* landed.
# Every node frame refreshes it, not only the heartbeat (Gateway.handle_node_ws calls
# ``link.heartbeat()`` for any op), so the age here is time-since-any-activity:
#
#   online  – link live AND age ≤ PRESENCE_TTL_S                       (90s — 3 × the plugin's
#              nominal 30s beat, so one lost beat still reads online)
#   stale   – link live AND PRESENCE_TTL_S < age ≤ PRESENCE_STALE_S    (90s–300s — suspect: the
#              App draws a warning, but the link is KEPT, not force-closed; a late beat is
#              degraded, not dead)
#   offline – no link, or age > PRESENCE_STALE_S                       (≥300s — confirmed silent;
#              the watchdog force-closes it and announces it to every App exactly once)
#
# The two thresholds (90s / 300s) are the story's contract and are what the App's lamps read.
# Both are env-overridable. A gate that shrinks the TTL (HL_PRESENCE_TTL_S) shrinks the stale
# bound with it by the same 300:90 ratio, so the two never drift and the gate stays fast.
PRESENCE_TTL_S = float(os.environ.get("HL_PRESENCE_TTL_S", "90"))
PRESENCE_STALE_S = float(
    os.environ.get("HL_PRESENCE_STALE_S", str(PRESENCE_TTL_S * (300.0 / 90.0))))


class NodeLink:
    """One node's WebSocket, with a write lock.

    aiohttp's ``send_str`` is a coroutine: awaiting it is what actually writes the frame.
    Forgetting the await silently drops frames while the socket still looks healthy
    (AGENTS.md §5.3), so every write goes through :meth:`send`.
    """

    def __init__(self, node_id: str, ws: Any, profiles: Optional[List[str]] = None) -> None:
        self.node_id = node_id
        self.ws = ws
        self.profiles = list(profiles or [])
        self.since_seq = 0
        self._lock = asyncio.Lock()
        self.closed = False
        # A transient sender borrows the node id for a frame or two (the plugin's cron
        # standalone sender does exactly this) and must NOT be held as the node's live link:
        # installing it would evict the persistent link, which the node then reads as a drop
        # and reconnects — the "self-inflicted reconnect" of G-388. A transient link is never
        # registered in the hub, so ``hub.get(node)`` keeps returning the real link.
        self.transient = False
        # Last heartbeat from this node (op=ping/pong, or any frame that proves the wire is
        # alive). A half-open TCP never fires a close event, so this timestamp is the ONLY thing
        # that separates "still here" from "radio died 20 minutes ago" — hence it is what the
        # three-state judgment (``presence_state``) ages against. Monotonic for the age math;
        # ``last_hb_wall`` is the wall-clock twin handed to clients as ``last_seen``.
        self.last_hb = time.monotonic()
        self.last_hb_wall = time.time()
        # Monotonic generation assigned by :meth:`Hub.register` when this link became the node's
        # current one. A dispatch recorded against a lower generation was written to a socket a
        # reconnect has since superseded — that is what lets the delivery path tell "already
        # handed to the live link" apart from "died with the old one" (M-463).
        self.generation = 0
        # Set once a presence{state:offline} has been broadcast for this link, so a sweep that
        # runs again before the socket finishes closing does not spam every app.
        self.marked_offline = False
        # Last presence state this link was judged to be in. The sweep compares against it so a
        # transition is broadcast exactly once (事件化), never re-sent for an unchanged state.
        self.state = "online"
        # Recent inter-heartbeat gaps (monotonic seconds), newest last, bounded. The gateway
        # learns each node's real cadence from these and feeds it back as the adaptive interval
        # (``Hub.advised_heartbeat_s``), instead of assuming every node beats at exactly 30s.
        self._hb_gaps: List[float] = []

    def heartbeat(self, now: Optional[float] = None) -> None:
        """Record a heartbeat and clear any offline marking (a live node may come back)."""
        now = time.monotonic() if now is None else now
        gap = now - self.last_hb
        if gap > 0:
            self._hb_gaps.append(gap)
            del self._hb_gaps[:-8]  # keep the last 8 gaps; enough for a robust median
        self.last_hb = now
        self.last_hb_wall = time.time()
        self.marked_offline = False

    def age(self, now: Optional[float] = None) -> float:
        return (time.monotonic() if now is None else now) - self.last_hb

    def observed_interval(self) -> Optional[float]:
        """Median of the recent heartbeat gaps, or None before a second beat has landed."""
        if not self._hb_gaps:
            return None
        ordered = sorted(self._hb_gaps)
        return ordered[len(ordered) // 2]

    def is_fresh(self, ttl: float, now: Optional[float] = None) -> bool:
        return self.age(now) <= ttl

    def presence_state(
        self, ttl_s: float, stale_s: float, now: Optional[float] = None
    ) -> str:
        """Judge this link into online / stale / offline from its last-frame age alone.

        ``ttl_s`` is the online→stale bound, ``stale_s`` the stale→offline bound. A closed socket
        is offline immediately: that is a real event, not a timeout.
        """
        if self.closed:
            return "offline"
        age = self.age(now)
        if age <= ttl_s:
            return "online"
        if age <= stale_s:
            return "stale"
        return "offline"

    async def send(self, payload: Dict[str, Any]) -> bool:
        if self.closed or self.ws.closed:
            return False
        frame = json.dumps(payload, ensure_ascii=False)
        async with self._lock:
            try:
                await self.ws.send_str(frame)
                return True
            except Exception:
                logger.warning("node %s: write failed", self.node_id, exc_info=True)
                self.closed = True
                return False


class Hub:
    """Registry of live node links, keyed by node_id."""

    def __init__(
        self,
        ttl: Optional[float] = None,
        stale_s: Optional[float] = None,
    ) -> None:
        self._links: Dict[str, NodeLink] = {}
        self._lock = asyncio.Lock()
        # Monotonic times of *genuine* node reconnects (a new socket replacing a live one).
        # A transient sender must never appear here (it does not supersede the live link).
        # Bounded to the last 64 so a long-lived hub cannot grow without limit.
        self._reconnect_times: List[float] = []
        # Same events, per node: "which node started flapping" has to be readable before the
        # owner bumps into it (M-463 §4). Bounded per node to the last 64.
        self._churn: Dict[str, List[float]] = {}
        # node_id -> {seq: generation} for app->node `deliver` frames handed to a live link. The
        # generation records *which* link took the frame, so a retry is only re-pushed when the
        # original hand-off died with a superseded socket (M-463). In memory on purpose: it is a
        # liveness hint, and a restart correctly treats every row as not-yet-dispatched.
        self._dispatched: Dict[str, Dict[int, int]] = {}
        # Assigned on every register; a link's generation never changes while it owns the node.
        self._generation = 0
        self.ttl = PRESENCE_TTL_S if ttl is None else ttl
        if stale_s is not None:
            self.stale_s = stale_s
        elif ttl is None:
            # No override: use the env-derived constant verbatim (honours HL_PRESENCE_STALE_S).
            self.stale_s = PRESENCE_STALE_S
        else:
            # A caller that overrides only the TTL (gates do, to run fast) gets a stale bound
            # scaled by the same 300:90 ratio, so the two thresholds never drift apart.
            self.stale_s = ttl * (300.0 / 90.0)

    async def register(self, link: NodeLink) -> None:
        """Install *link*, closing any previous socket for the same node (reconnect)."""
        async with self._lock:
            previous = self._links.get(link.node_id)
            self._generation += 1
            link.generation = self._generation
            self._links[link.node_id] = link
        if previous is not None:
            # Carry the learned cadence across a reconnect: a node that reconnects after a blip
            # should keep the interval the gateway already adapted to, not restart from scratch.
            link._hb_gaps = list(previous._hb_gaps)
        if previous is not None and previous.ws is not link.ws:
            if not getattr(previous, "transient", False):
                # A real reconnect (the node's socket was replaced by a newer one). A transient
                # sender never reaches register(), so anything counted here is genuine.
                now = time.monotonic()
                self._reconnect_times.append(now)
                del self._reconnect_times[:-64]
                churn = self._churn.setdefault(link.node_id, [])
                churn.append(now)
                del churn[:-64]
            prev_inst = getattr(previous, "instance_id", "")
            new_inst = getattr(link, "instance_id", "")
            if prev_inst and new_inst and prev_inst != new_inst:
                # Two processes claiming one node id (cloned host, copied ~/.hermes/.env). The
                # reconnect path must still work, but this must be visible: silently superseding
                # made "my node keeps dropping" impossible to diagnose (owner, 2026-10-27).
                logger.warning(
                    "node id collision: %s was %s, now %s — the older process keeps reconnecting "
                    "and will fight this one; give each Hermes a unique HERMESLINK_NODE",
                    link.node_id, prev_inst, new_inst)
            else:
                logger.info("node %s reconnected; closing the superseded socket", link.node_id)
            previous.closed = True
            try:
                await previous.ws.close()
            except Exception:
                pass

    async def unregister(self, link: NodeLink) -> bool:
        """Drop *link* if it is still the node's current one; return whether it was.

        The return value is what tells a closing socket apart from a *superseded* one: a link
        that was already replaced (or evicted by the watchdog) is not the node's link any more,
        so its close must not be announced as the node going offline (G-388 — that announcement
        was the App's grey flash on every reconnect).
        """
        async with self._lock:
            if self._links.get(link.node_id) is link:
                self._links.pop(link.node_id, None)
                return True
        return False

    def reconnect_count(self) -> int:
        """Genuine node reconnects seen since start (bounded history)."""
        return len(self._reconnect_times)

    def reconnects_in_window(self, window_s: float, now: Optional[float] = None) -> int:
        """Genuine node reconnects whose socket superseded a live one within *window_s*."""
        now = time.monotonic() if now is None else now
        return sum(1 for t in self._reconnect_times if 0.0 <= now - t <= window_s)

    def churn_counts(self, window_s: float = 3600.0,
                     now: Optional[float] = None) -> Dict[str, int]:
        """Per-node genuine-reconnect counts inside *window_s* — the hourly churn reading.

        ``reconnects_in_window`` is the fleet total; this is the same events split by node, so
        "m1 is the one flapping" is a query, not an incident review (M-463 §4).
        """
        now = time.monotonic() if now is None else now
        return {nid: sum(1 for t in times if 0.0 <= now - t <= window_s)
                for nid, times in self._churn.items()}

    def is_current(self, link: NodeLink) -> bool:
        """Whether *link* still owns its node (False once a reconnect superseded it)."""
        return self._links.get(link.node_id) is link

    def note_dispatched(self, node_id: str, seq: int) -> None:
        """Record that a ``deliver`` for *seq* was written to the node's current link.

        Only used to answer "was this row already handed to the live link?" on a duplicate send;
        a row dispatched under an older generation is not counted against the new link (M-463).
        """
        link = self._links.get(node_id)
        generation = link.generation if link is not None else self._generation
        rows = self._dispatched.setdefault(node_id, {})
        rows[seq] = generation
        if len(rows) > 1024:
            for old in list(rows)[:-1024]:
                rows.pop(old, None)

    def dispatched_on_current(self, node_id: str, seq: int) -> bool:
        """Was *seq* already written to the node's **current** link? (generation-exact)."""
        link = self._links.get(node_id)
        if link is None:
            return False
        return self._dispatched.get(node_id, {}).get(seq) == link.generation

    def get(self, node_id: str) -> Optional[NodeLink]:
        return self._links.get(node_id)

    def state_of(self, node_id: str, now: Optional[float] = None) -> str:
        """The three-state judgment for one node; an unlinked node is offline."""
        link = self._links.get(node_id)
        if link is None:
            return "offline"
        return link.presence_state(self.ttl, self.stale_s, now)

    def states(self, now: Optional[float] = None) -> Dict[str, str]:
        """Every linked node's state — the single source the App lamps and REST rows read."""
        return {nid: link.presence_state(self.ttl, self.stale_s, now)
                for nid, link in self._links.items()}

    def online(self, now: Optional[float] = None) -> List[str]:
        """Node ids that are linked AND not yet confirmed offline.

        This is the boolean ``online`` every existing caller already expects; it deliberately
        includes ``stale`` links (a late beat is degraded, not dead). The three-state detail is
        in :meth:`states`. A live socket alone is not enough: a half-open TCP stays registered
        forever, which is the "m1 shows green 20 minutes after its radio died" bug. Callers that
        only care about closing every socket (shutdown/cleanup) must use :meth:`all_ids`.
        """
        return sorted(nid for nid, link in self._links.items()
                      if link.presence_state(self.ttl, self.stale_s, now) != "offline")

    def all_ids(self) -> List[str]:
        """Every registered link, fresh or not — for shutdown, where nothing may be leaked."""
        return sorted(self._links)

    def sweep(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Advance every link's state and return the transitions that must be broadcast.

        One entry per *changed* link: ``{"node", "state", "online", "last_seen"}`` where ``state``
        is the new three-state value and ``online`` is the legacy boolean — true only for a
        genuinely fresh link (``online == (state == "online")``), so an App that only knows
        green/grey keeps its old meaning. A link whose state is unchanged emits nothing, so the
        watchdog can run twice a second without spamming every App (事件化: transition = event,
        not a periodic heartbeat).
        """
        now = time.monotonic() if now is None else now
        events: List[Dict[str, Any]] = []
        for node_id, link in self._links.items():
            state = link.presence_state(self.ttl, self.stale_s, now)
            if state == link.state:
                continue
            link.state = state
            if state == "offline":
                link.marked_offline = True
            events.append({
                "node": node_id,
                "state": state,
                "online": state == "online",
                "last_seen": link.last_hb_wall,
            })
        return events

    def advised_heartbeat_s(self, link: Optional[NodeLink] = None) -> float:
        """The heartbeat interval the gateway asks this node to beat at (心跳自适应).

        The node no longer has to guess a constant: the gateway learns its real cadence
        (:meth:`NodeLink.observed_interval`) and echoes it back, capped so it is never slower
        than the stale window (at least two beats must fit inside the online window, so a single
        lost beat leaves the link ``stale``, never ``offline``). With no observation yet, the
        online window is the safe default. The node's own idle/active policy may beat faster.
        """
        ceiling = max(self.stale_s, 1e-3)
        default = max(min(self.ttl, ceiling), 1e-3)
        if link is None:
            return default
        observed = link.observed_interval()
        if observed is None or observed <= 0:
            return default
        return max(min(observed, ceiling), 1e-3)

    def mark_stale(self, now: Optional[float] = None) -> List[str]:
        """Compatibility shim: mark links that are offline and not yet marked; return their ids.

        (:meth:`sweep` supersedes this — it also carries the stale transition — but this keeps
        the older single-purpose callers working.)
        """
        now = time.monotonic() if now is None else now
        stale = []
        for node_id, link in self._links.items():
            if not link.marked_offline and link.presence_state(
                    self.ttl, self.stale_s, now) == "offline":
                link.marked_offline = True
                link.state = "offline"
                stale.append(node_id)
        return sorted(stale)

    def any_online(self) -> Optional[NodeLink]:
        """Fallback target when an app message does not name a node (single-node homes)."""
        if len(self._links) == 1:
            return next(iter(self._links.values()))
        return None

    async def send_to(self, node_id: str, payload: Dict[str, Any]) -> bool:
        link = self._links.get(node_id)
        if link is None:
            return False
        return await link.send(payload)
