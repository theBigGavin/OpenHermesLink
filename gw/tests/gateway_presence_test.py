#!/usr/bin/env python3
"""Node presence is a three-state judgment, not a boolean (story G-363; extends GW-254).

Why the original gate existed (measured 2026-11-14/15): m1 lost its radio at 23:38 (ZTE phone
rebooted), the TCP went black with no FIN, and at 23:58 the App still drew m1's status light
green. A node link's WebSocket has no WS-level heartbeat (control-frame pings get no pong through
the Cloudflare tunnel), so a half-open TCP sat in ``Hub._links`` forever and ``hub.online()``
kept answering "m1 is up".

G-363 turns that binary judgment into the three states an App lamp needs, and adds the machinery
the old watchdog was missing:

  * three states — ``online`` (fresh, <90s), ``stale`` (a beat or two late, 90–300s: a warning,
    NOT a gravestone — the link is KEPT) and ``offline`` (confirmed silent, ≥300s);
  * event-ization — the sweep broadcasts exactly one ``presence`` frame per *transition*, never
    the same state twice, and the sweep is driven off activity on ANY node frame;
  * adaptive heartbeat — the gateway echoes back a per-node interval (never slower than the
    stale window) in ``hello.ack`` and every ``pong``;
  * offline-broadcast hysteresis — a link in the 90–300s band is announced ``stale`` once, not
    ``offline``; only past the stale bound is it force-closed and announced ``offline`` once.

Contract proven here with no gateway process and no Postgres (a fake ws + fake store is enough —
the logic under test is the presence judgment, not the socket plumbing):

  T. the thresholds are the contract: <90s online, 90–300s stale (link kept), ≥300s offline;
  A. a freshly linked node reads ``online`` (state + boolean);
  B. a node a beat late reads ``stale``: still linked (NOT force-closed), ``online == false``,
     one ``presence{state:stale}`` frame broadcast;
  C. broadcast hysteresis: a re-sweep at the SAME state emits nothing, a heartbeat inside the
     window returns ``online`` with no ``offline`` flap;
  D. silent past 300s -> ``offline``: evicted + ``presence{state:offline}`` once, ``online=false``;
  E. ``/api/v1/nodes`` and ``/api/v1/contacts`` read the SAME judgment (``node_state`` +
     ``last_active_at``), not a second source;
  F. the watchdog loop drives the flip on its own (no manual sweep call);
  G. the advertised heartbeat interval adapts to the observed cadence and reaches the node in
     ``hello.ack`` / ``pong``.

G-388 (the loopback reconnect report) extends this with the identity rules that keep a node
from reconnecting against itself:

  H. a transient (cron) hello borrows the node id and must NOT evict the live link — no
     supersede, no profile clobber, no backlog drain, no presence frame (measured baseline
     before the fix: every cron send closed the live socket once);
  I. a *genuine* reconnect counts once and must not announce the node ``offline`` while the
     newer link is live (that announcement was the App's grey flash); a genuine close still does;
  J. a message stored while the node was away is re-delivered on reconnect (``replay`` frame),
     never silently dropped;
  K. over a controlled window, transient sends consume no reconnect budget (threshold N=1;
     measured baseline before the fix: 10 transient sends -> 10 reconnects).

  .venv/bin/python gw/tests/gateway_presence_test.py

``HL_PRESENCE_TTL_S`` shortens the TTL so the gate is fast; the stale bound scales with it by the
same 300:90 ratio, and section T pins the production 90s/300s values explicitly. Production
defaults live in ``hub.PRESENCE_TTL_S`` / ``hub.PRESENCE_STALE_S``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway.hub import Hub, NodeLink  # noqa: E402
from hermeslink_gateway.app import AppClient, Gateway, PROTOCOL_VERSION  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402

TTL = float(os.environ.get("HL_PRESENCE_TTL_S", "2"))
NODE = "gate-presence-node"
NODE2 = "gate-presence-endpoints"
NODE3 = "gate-presence-watchdog"
ACK_NODE = "gate-presence-ack"

_results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeWS:
    """Enough of a WebSocketResponse for AppClient/NodeLink to write into."""

    def __init__(self) -> None:
        self.closed = False
        self.frames: list[dict] = []

    async def send_str(self, frame: str) -> None:
        self.frames.append(json.loads(frame))

    async def close(self, **_: object) -> None:
        self.closed = True

    def force_close(self) -> None:
        self.closed = True


async def _fake_identity(_request: object):
    return {"kind": "legacy", "device_id": "gate"}


async def _noop_async(*_a: object, **_k: object) -> None:
    return None


async def _empty_backlog(*_a: object, **_k: object) -> list:
    return []


class FakeStore:
    """A store that records the calls whose absence/presence the G-388 assertions read.

    ``upsert_node`` overwrites ``nodes.profiles`` with whatever it is given, and ``backlog`` is
    the offline re-delivery source, so "did a cron hello touch either?" is a real reading, not a
    proxy: before the fix a transient hello called both (clobbering the profile list and
    draining the whole backlog to a socket that closes 0.5s later).
    """

    def __init__(self) -> None:
        self.upserts: list[dict] = []
        self.backlogs: list[dict] = []
        self.backlog_rows: list[dict] = []
        self.node_messages: list[dict] = []

    async def upsert_node(self, node_id, agent_version="", profiles=None, **_kw):
        self.upserts.append({"node_id": node_id, "profiles": list(profiles or [])})

    async def add_node_message(self, node_id, profile, text, *, msg_id=None, reply_to=None,
                               kind="message", is_final=True, media=None, meta=None,
                               attachments=None):
        self.node_messages.append({"node_id": node_id, "profile": profile, "text": text,
                                   "msg_id": msg_id})
        return 100 + len(self.node_messages)

    async def backlog(self, node_id, since):
        self.backlogs.append({"node_id": node_id, "since": since})
        return list(self.backlog_rows)

    async def touch_node(self, *_a, **_k):
        return None

    async def list_nodes(self):
        return await _nodes()

    async def contacts(self):
        return await _contacts()


def _presence_frames(client: AppClient, node: str) -> list[dict]:
    return [f for f in client.ws.frames if f.get("op") == "presence" and f.get("node") == node]


async def _settle() -> None:
    await asyncio.sleep(0.1)  # let the client writer drain the queued frame


def _settings_for_test() -> Settings:
    """The gateway's own ``Settings``, from a throwaway env file.

    A hand-rolled ``SimpleNamespace`` decays: A-377 (resumable uploads) added
    ``settings.max_body_bytes`` to ``Gateway.__init__`` and the bare namespace made this gate die
    with an ``AttributeError`` before it ever reached the presence logic. Building the product
    Settings keeps the construction honest — every current and future field arrives with its
    default — while the throwaway env file (a dummy DSN plus generated tokens) means no gateway
    process and no Postgres is contacted.
    """
    env_file = Path(tempfile.mkdtemp(prefix="hl-presence-selftest-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://presence-selftest/local\n")
    return Settings(env_file=env_file)


def _make_gateway(hub: Hub) -> Gateway:
    settings = _settings_for_test()
    store = FakeStore()
    gateway = Gateway(settings=settings, store=store, hub=hub)
    gateway.test_store = store  # noqa: attribute added for the assertions
    return gateway


async def main() -> int:
    # T. The thresholds ARE the contract (story G-363), independent of the fast gate TTL:
    # <90s -> online, 90–300s -> stale (link kept), >=300s -> offline.
    prod = Hub(ttl=90.0)
    check("T_prod_ttl_is_90", prod.ttl == 90.0, f"ttl={prod.ttl}")
    check("T_prod_stale_bound_is_300", prod.stale_s == 300.0, f"stale_s={prod.stale_s}")
    tlink = NodeLink("t-thresholds", FakeWS(), ["default"])
    await prod.register(tlink)
    check("T_fresh_is_online", prod.state_of("t-thresholds") == "online",
          f"state={prod.state_of('t-thresholds')}")
    tlink.last_hb = time.monotonic() - 100.0
    check("T_100s_is_stale", prod.state_of("t-thresholds") == "stale",
          f"state={prod.state_of('t-thresholds')} age={tlink.age():.1f}")
    tlink.last_hb = time.monotonic() - 299.0
    check("T_299s_is_still_stale_not_offline", prod.state_of("t-thresholds") == "stale",
          f"state={prod.state_of('t-thresholds')} age={tlink.age():.1f}")
    tlink.last_hb = time.monotonic() - 301.0
    check("T_301s_is_offline", prod.state_of("t-thresholds") == "offline",
          f"state={prod.state_of('t-thresholds')} age={tlink.age():.1f}")
    await prod.unregister(tlink)

    # The gate runs fast: the stale bound scales with the TTL by the same 300:90 ratio.
    hub = Hub(ttl=TTL)
    check("T_gate_stale_scales_with_ttl", abs(hub.stale_s - TTL * 300.0 / 90.0) < 1e-9,
          f"ttl={hub.ttl} stale_s={hub.stale_s}")

    gateway = _make_gateway(hub)
    gateway._app_identity = _fake_identity
    gateway._expire_due_approvals = _noop_async
    gateway._ensure_favorites = _noop_async

    app_client = AppClient(FakeWS())
    app_client.device_id = "gate-presence-app"
    app_client.client_id = "gate-presence-app"
    gateway.app_clients.add(app_client)

    # A. a linked, heartbeating node is online in all three views.
    link = NodeLink(NODE, FakeWS(), ["default"])
    await hub.register(link)
    check("A_linked_node_is_online", hub.state_of(NODE) == "online",
          f"state={hub.state_of(NODE)} ttl={TTL}")
    check("A_online_lists_fresh_node", NODE in hub.online(), f"online={hub.online()}")
    check("A_states_reports_online", hub.states().get(NODE) == "online", f"states={hub.states()}")

    # G. adaptive heartbeat reaches the node in hello.ack, with the thresholds spelled out.
    ack_ws = FakeWS()
    await gateway._handshake(ack_ws, {
        "op": "hello", "protocol": PROTOCOL_VERSION, "node": ACK_NODE,
        "profiles": ["default"], "since_seq": 0,
    })
    ack = next((f for f in ack_ws.frames if f.get("op") == "hello.ack"), None)
    check("G_hello_ack_advertises_heartbeat",
          bool(ack) and isinstance(ack.get("heartbeat_interval"), (int, float))
          and ack["heartbeat_interval"] > 0,
          f"heartbeat_interval={ack.get('heartbeat_interval') if ack else None}")
    check("G_hello_ack_advertises_thresholds",
          bool(ack) and ack.get("heartbeat_online_s") == hub.ttl
          and ack.get("heartbeat_stale_s") == hub.stale_s,
          f"online={ack.get('heartbeat_online_s') if ack else None} "
          f"stale={ack.get('heartbeat_stale_s') if ack else None}")

    # G (cont.) the interval follows the observed cadence, but never exceeds the stale window.
    fast = NodeLink("gate-presence-fast", FakeWS(), ["default"])
    t0 = 1000.0
    fast.heartbeat(now=t0)
    fast.heartbeat(now=t0 + 0.3)
    fast.heartbeat(now=t0 + 0.6)
    slow = NodeLink("gate-presence-slow", FakeWS(), ["default"])
    slow.heartbeat(now=t0)
    slow.heartbeat(now=t0 + 5.0)
    fast_adv = hub.advised_heartbeat_s(fast)
    slow_adv = hub.advised_heartbeat_s(slow)
    check("G_heartbeat_adapts_to_cadence",
          0 < fast_adv < slow_adv <= hub.stale_s + 1e-9,
          f"observed={fast.observed_interval():.2f}->{fast_adv:.3f} "
          f"slow={slow.observed_interval():.2f}->{slow_adv:.3f} stale={hub.stale_s:.3f}")

    # G (cont.) every pong carries the adapted interval too.
    await gateway._on_frame(link, {"op": "ping", "node": NODE})
    await _settle()
    pongs = [f for f in link.ws.frames if f.get("op") == "pong"]
    check("G_pong_carries_heartbeat",
          bool(pongs) and pongs[-1].get("heartbeat_interval", 0) > 0,
          f"pong={pongs[-1] if pongs else None}")

    # B. a beat late -> stale, still linked (not force-closed), one presence event state=stale.
    # Mid-band age: ttl < age < stale_s by construction (stale_s == 10/3 * ttl in this gate).
    stale_age = hub.ttl + (hub.stale_s - hub.ttl) / 2.0
    link.last_hb = time.monotonic() - stale_age
    stale_events = await gateway._presence_sweep()
    await _settle()
    check("B_late_node_is_stale", hub.state_of(NODE) == "stale",
          f"state={hub.state_of(NODE)} age={link.age():.3f} stale_s={hub.stale_s:.3f}")
    check("B_stale_link_kept", hub.get(NODE) is not None and not link.closed
          and not link.ws.closed,
          f"link={hub.get(NODE)} closed={link.closed} ws_closed={link.ws.closed}")
    check("B_no_offline_emitted", stale_events == [], f"offline={stale_events}")
    stale_frames = [f for f in _presence_frames(app_client, NODE) if f.get("state") == "stale"]
    check("B_presence_stale_broadcast", len(stale_frames) == 1,
          f"frames={_presence_frames(app_client, NODE)}")
    check("B_stale_frame_online_false",
          bool(stale_frames) and stale_frames[-1].get("online") is False,
          f"online={stale_frames[-1].get('online') if stale_frames else None}")

    # C. broadcast hysteresis: re-sweeping an unchanged state emits nothing; a heartbeat inside
    # the window returns the node to online and never produces an offline flap.
    held = await gateway._presence_sweep()
    await _settle()
    stale_again = [f for f in _presence_frames(app_client, NODE) if f.get("state") == "stale"]
    check("C_unchanged_state_not_rebroadcast",
          held == [] and len(stale_again) == 1,
          f"held={held} stale_frames={len(stale_again)}")
    link.heartbeat()
    recovered = await gateway._presence_sweep()
    await _settle()
    check("C_recovery_returns_online",
          hub.state_of(NODE) == "online" and NODE in hub.online(),
          f"offline={recovered} state={hub.state_of(NODE)}")
    offline_frames = [f for f in _presence_frames(app_client, NODE) if f.get("state") == "offline"]
    check("C_no_offline_flap", not offline_frames, f"offline_frames={offline_frames}")

    # D. silent past the stale bound -> offline: evicted + one broadcast.
    link.last_hb = time.monotonic() - (hub.stale_s + 1.0)
    gone = await gateway._presence_sweep()
    await _settle()
    check("D_silent_node_is_offline", hub.state_of(NODE) == "offline",
          f"state={hub.state_of(NODE)} age={link.age():.3f}")
    check("D_offline_causes_eviction", hub.get(NODE) is None, f"link={hub.get(NODE)}")
    check("D_offline_reported", gone == [NODE], f"sweep={gone}")
    check("D_offline_not_in_online", NODE not in hub.online(), f"online={hub.online()}")
    off_frames = [f for f in _presence_frames(app_client, NODE) if f.get("state") == "offline"]
    check("D_presence_offline_broadcast", len(off_frames) == 1,
          f"frames={_presence_frames(app_client, NODE)}")

    # E. the public endpoints read the SAME judgment, with node_state + last_active_at.
    e2 = NodeLink(NODE2, FakeWS(), ["default"])
    await hub.register(e2)

    nodes_body = json.loads((await gateway.handle_nodes(SimpleNamespace())).text)
    row = next(n for n in nodes_body["nodes"] if n["node_id"] == NODE2)
    check("E_nodes_endpoint_online_fresh",
          row["online"] is True and row.get("node_state") == "online",
          f"online={row.get('online')} node_state={row.get('node_state')}")
    check("E_nodes_endpoint_last_active_at",
          isinstance(row.get("last_active_at"), str) and row["last_active_at"],
          f"last_active_at={row.get('last_active_at')!r}")

    e2.last_hb = time.monotonic() - (hub.ttl + (hub.stale_s - hub.ttl) / 2)
    nodes_body = json.loads((await gateway.handle_nodes(SimpleNamespace())).text)
    row = next(n for n in nodes_body["nodes"] if n["node_id"] == NODE2)
    check("E_nodes_endpoint_reports_stale",
          row["online"] is False and row.get("node_state") == "stale",
          f"online={row.get('online')} node_state={row.get('node_state')}")

    e2.last_hb = time.monotonic() - (hub.stale_s + 1.0)
    nodes_body = json.loads((await gateway.handle_nodes(SimpleNamespace())).text)
    row = next(n for n in nodes_body["nodes"] if n["node_id"] == NODE2)
    check("E_nodes_endpoint_flips_offline",
          row["online"] is False and row.get("node_state") == "offline",
          f"online={row.get('online')} node_state={row.get('node_state')}")

    contacts_body = json.loads((await gateway.handle_contacts(SimpleNamespace())).text)
    crow = next(c for c in contacts_body["contacts"] if c["node_id"] == NODE2)
    check("E_contacts_endpoint_same_judgment",
          crow["online"] is False and crow.get("node_state") == "offline"
          and "last_active_at" in crow,
          f"online={crow.get('online')} node_state={crow.get('node_state')}")

    # F. the watchdog loop actually drives the flip on its own (no manual sweep call).
    watch = NodeLink(NODE3, FakeWS(), ["default"])
    await hub.register(watch)
    watch.last_hb = time.monotonic() - (hub.stale_s + 1.0)
    task = asyncio.create_task(gateway._presence_loop())
    try:
        deadline = time.monotonic() + hub.stale_s * 2 + 4
        while time.monotonic() < deadline and NODE3 in hub.online():
            await asyncio.sleep(0.05)
        check("F_watchdog_flips_offline_automatically", NODE3 not in hub.online(),
              f"online={hub.online()} after ttl={TTL}")
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # ---------------------------------------------------------------- G-388
    # The loopback reconnect report: the local node's link kept dropping with no network between
    # it and the gateway. Cause (measured, probe 2026-11-23): the plugin's cron standalone sender
    # opens a SHORT-LIVED socket with the SAME node id and `cron: true` + an empty profile list.
    # The gateway treated that hello as the node reconnecting, superseded (closed) the persistent
    # link, and the plugin — reading its own link closed — reconnected and superseded the cron
    # socket back: a self-inflicted reconnect, the App's grey flash (offline broadcast from the
    # superseded socket), and a full backlog re-drain. The rules below pin each half.

    NODE388 = "gate-presence-cron"
    store = gateway.test_store

    # H. a transient (cron) hello must not evict, clobber, drain, or announce.
    presence_before = len(_presence_frames(app_client, NODE388))

    live_ws = FakeWS()
    live = await gateway._handshake(live_ws, {
        "op": "hello", "protocol": PROTOCOL_VERSION, "node": NODE388,
        "profiles": ["default"], "since_seq": 900, "instance": "inst-g388",
    })
    await _settle()
    check("H_live_link_registered", hub.get(NODE388) is live, f"hub.get={hub.get(NODE388)}")
    upserts_after_live = len(store.upserts)
    backlogs_after_live = len(store.backlogs)

    cron_ws = FakeWS()
    cron = await gateway._handshake(cron_ws, {
        "op": "hello", "protocol": PROTOCOL_VERSION, "node": NODE388,
        "profiles": [], "since_seq": 0, "cron": True,
    })
    await _settle()
    check("H_transient_flagged", getattr(cron, "transient", False) is True,
          f"transient={getattr(cron, 'transient', None)}")
    check("H_transient_did_not_evict_live_link", hub.get(NODE388) is live,
          f"hub.get is live={hub.get(NODE388) is live}")
    check("H_live_socket_not_closed", not live.closed and not live_ws.closed,
          f"closed={live.closed} ws_closed={live_ws.closed}")
    check("H_no_backlog_drain_for_transient", len(store.backlogs) == backlogs_after_live,
          f"backlogs {backlogs_after_live}->{len(store.backlogs)}")
    check("H_no_profile_clobber_for_transient", len(store.upserts) == upserts_after_live,
          f"upserts {upserts_after_live}->{len(store.upserts)}")
    check("H_no_presence_for_transient",
          len(_presence_frames(app_client, NODE388)) == presence_before + 1,
          f"presence={_presence_frames(app_client, NODE388)}")

    # H3. the transient sender's OWN frame must still land — the fix stopped the eviction, not
    # the delivery. A cron job that cannot post its result is worse than the reconnect it caused.
    await gateway._on_frame(cron, {
        "op": "message", "node": NODE388, "target": {"profile": "default"},
        "text": "cron says hi", "msg_id": "cron-1",
    })
    check("H_transient_message_still_stored",
          any(m["text"] == "cron says hi" and m["profile"] == "default"
              for m in store.node_messages),
          f"node_messages={store.node_messages}")

    # I. a genuine reconnect counts ONCE; the superseded socket's close is not an offline event.
    def _offline_count() -> int:
        return len([f for f in _presence_frames(app_client, NODE388)
                    if f.get("state") == "offline"])

    reconnects_before = hub.reconnect_count()
    new_ws = FakeWS()
    new_link = await gateway._handshake(new_ws, {
        "op": "hello", "protocol": PROTOCOL_VERSION, "node": NODE388,
        "profiles": ["default"], "since_seq": 900, "instance": "inst-g388",
    })
    await _settle()
    check("I_reconnect_counted_once", hub.reconnect_count() == reconnects_before + 1,
          f"count {reconnects_before}->{hub.reconnect_count()}")
    check("I_newer_link_owns_node", hub.get(NODE388) is new_link, f"hub.get={hub.get(NODE388)}")
    check("I_superseded_old_link_closed", live.closed, f"old=live closed={live.closed}")
    offline_before = _offline_count()
    retired = await gateway._retire_node_link(live)  # the superseded socket's finally
    await _settle()
    check("I_superseded_close_not_announced_offline",
          retired is False and _offline_count() == offline_before,
          f"retired={retired} offline {offline_before}->{_offline_count()}")
    offline_before_cron = _offline_count()
    cron_retired = await gateway._retire_node_link(cron)
    await _settle()
    check("I_transient_close_not_announced",
          cron_retired is False and _offline_count() == offline_before_cron,
          f"retired={cron_retired} offline={_offline_count()}")

    # I (positive). A REAL close (no newer link owns the node) is still announced exactly once —
    # the fix suppresses only the superseded case, it does not gag the offline signal.
    goner_ws = FakeWS()
    goner = await gateway._handshake(goner_ws, {
        "op": "hello", "protocol": PROTOCOL_VERSION, "node": NODE388,
        "profiles": ["default"], "since_seq": 900, "instance": "inst-g388",
    })
    await _settle()
    # a fresh reconnect replaced new_link, so retire new_link (superseded: no announce)…
    await gateway._retire_node_link(new_link)
    await _settle()
    off = _offline_count()
    # …then retire the node's actual link: this one IS announced.
    was_current = await gateway._retire_node_link(goner)
    await _settle()
    check("I_genuine_close_still_announced",
          was_current is True and _offline_count() == off + 1,
          f"was_current={was_current} offline {off}->{_offline_count()}")

    # J. a message stored while the node was away is re-delivered on reconnect (never dropped).
    jnode = "gate-presence-redrain"
    store.backlog_rows = [{
        "seq": 42, "msg_id": "m-42", "profile": "default", "text": "held while offline",
        "media": None, "attachments": None, "reply_to": None, "created_at": None,
    }]
    try:
        jws = FakeWS()
        await gateway._handshake(jws, {
            "op": "hello", "protocol": PROTOCOL_VERSION, "node": jnode,
            "profiles": ["default"], "since_seq": 41,
        })
        delivers = [f for f in jws.frames if f.get("op") == "deliver"]
        check("J_offline_message_redelivered_on_reconnect",
              any(f.get("seq") == 42 and f.get("replay") is True for f in delivers),
              f"delivers={delivers}")
    finally:
        store.backlog_rows = []

    # K. reconnect budget over a controlled window. Threshold N=1; the measured baseline before
    # the fix was one reconnect per transient send (10 sends -> 10 reconnects, probe 2026-11-23).
    window = 600.0
    window_before = hub.reconnects_in_window(window)
    knode = "gate-presence-window"
    kws = FakeWS()
    klink = await gateway._handshake(kws, {
        "op": "hello", "protocol": PROTOCOL_VERSION, "node": knode,
        "profiles": ["default"], "since_seq": 0,
    })
    for _ in range(10):
        klink.heartbeat()
        await gateway._handshake(FakeWS(), {
            "op": "hello", "protocol": PROTOCOL_VERSION, "node": knode,
            "profiles": [], "since_seq": 0, "cron": True,
        })
        await _settle()
    window_reconnects = hub.reconnects_in_window(window) - window_before
    check("K_transient_sends_within_reconnect_budget", window_reconnects <= 1,
          f"reconnects in {window:.0f}s window={window_reconnects} (N=1; "
          f"baseline before fix: 10 sends -> 10 reconnects)")
    check("K_live_link_still_online_after_cron_sends",
          hub.state_of(knode) == "online" and hub.get(knode) is klink,
          f"state={hub.state_of(knode)}")

    app_client.stop_writer()
    failed = _results.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


async def _nodes():
    return [{"node_id": NODE2, "profiles": ["default"], "last_seen": None}]


async def _contacts():
    return [{"node_id": NODE2, "profile": "default", "last_active": None}]


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
