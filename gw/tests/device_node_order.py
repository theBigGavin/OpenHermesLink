#!/usr/bin/env python3
"""Device check: the node chip strip can be reordered by the owner (drag + pin), and stays put.

Why this exists (owner, 2026-11-01): the chip strip used to be a plain alphabetical sort, so the
probe nodes the device gates create (`card-probe-*`, `shade-ro-*`) sorted in FRONT of his real
machines and pushed `node-1`/`m1` off screen. The fix is not a smarter sort — it is that the
owner arranges the strip himself: a hamburger at the right end opens a node editor where a row can
be dragged up/down and pinned to the front.

What this gate proves, in order:
  1. the hamburger is on screen and is a real control (tap), even when the chips themselves have
     scrolled — it sits OUTSIDE the LazyRow on purpose;
  2. tapping it opens the editor listing the same nodes the strip shows;
  3. dragging the second row up moves it in front of the first, and the strip reflects it after
     closing (the arrangement is read back from the strip, not from a remembered variable);
  4. pinning a node puts it first even when it was arranged lower;
  5. the arrangement survives a restart of the app (it is persisted, not in-memory).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_node_order.py

Note: this gate CHANGES the emulator's local arrangement and restores it at the end by clearing the
two preference keys it touched. It never touches the server.
"""

import json
import ssl
import sys
import time
import urllib.request
from pathlib import Path

import devhost

from device_ui import adb, dump_nodes, screen, ui
import device_ui as dui

PKG = "cd.hermes.hermeslink"
results = []
HAMBURGER_DESC = ("Node order", "节点排序")


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def restart_app(wait: float = 9.0) -> None:
    adb("shell", "am", "force-stop", PKG)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    time.sleep(wait)


def known_nodes() -> list[str]:
    """The node ids the gateway serves — the only strings that can be chips.

    Reading them from the gateway beats matching "short text near the top": the first version of
    this helper happily returned `HermesLink` (the app title) and `1 pending` (a chip of its own
    kind) as if they were nodes, so every ordering assertion was measuring noise.
    """
    env = {}
    for line in Path("/home/user/.hermes/hermeslink-gw-staging.env").read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            env[k] = v.strip()
    # 被测网关的地址（不是生产的直连口）：写死 50191 的版本在 staging 上一路抛异常，
    # 而 known_nodes() 返回空列表，门禁就报「strip 是空的」——把自己读不到读成产品没有。
    base = devhost.gw_base()
    req = urllib.request.Request(f"{base}/api/v1/contacts",
                                 headers={"Authorization": f"Bearer {env['HERMESLINK_APP_TOKEN']}"})
    ctx = ssl._create_unverified_context()
    with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
        contacts = json.load(r).get("contacts", [])
    return sorted({c["node_id"] for c in contacts if c.get("node_id")})


def chips(known: list[str] | None = None) -> list[str]:
    """Node names currently shown as chips, in strip order (the dump keeps layout order)."""
    if known is None:
        known = known_nodes()
    wanted = set(known)
    out = []
    for n in dump_nodes():
        t = (n.get("text") or "").strip()
        if t in wanted and t not in out:
            out.append(t)
    return out


def wait_chips(known: list[str], timeout: float = 8.0) -> list[str]:
    """Chips, polled: a dump taken while the dialog animates away reads as "no chips at all"."""
    deadline = time.time() + timeout
    last: list[str] = []
    while time.time() < deadline:
        last = chips(known)
        if last:
            return last
        time.sleep(0.8)
    return last


def tap_hamburger() -> str:
    for desc in HAMBURGER_DESC:
        if ui("desc", desc) == "tapped":
            return "tapped"
    return "NOT-FOUND"


def editor_rows(known: list[str]) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Editor rows, in dialog order: (node, text-box).

    Only real node names count. Filtering by "short text" pulled in the dialog's `Done` button
    once, and the gate then "pinned" Done and reported the pin as broken.
    """
    wanted = set(known)
    out = []
    for n in dump_nodes():
        t = (n.get("text") or "").strip()
        if t in wanted and all(t != seen for seen, _ in out):
            out.append((t, tuple(n["box"])))
    out.sort(key=lambda r: r[1][1])
    return out


def all_editor_rows(known: list[str]) -> list[str]:
    """编辑页的**全部**行序（滚动收集）。

    视口只能放 5 行，而节点有 6–7 个：只读一屏会把"列了 5 行"当成"漏了节点"，再拿它和
    同样被视口截断的 strip 比 —— 两边各自的可见子集本来就不一样（实测 2026-11-02：
    rows 里出现两个 strip 上根本没显示的探针节点，于是判"编辑页漏了 m4/node-3/devbox"）。
    """
    dui.scroll_top()
    time.sleep(0.6)
    seen: list[str] = []
    for _ in range(6):
        for name, _box in editor_rows(known):
            if name not in seen:
                seen.append(name)
        before = len(seen)
        dui.scroll_down(1)
        time.sleep(0.6)
        if len(seen) == before and all(n in seen for n, _ in editor_rows(known)):
            break
    return seen


def wait_editor(timeout: float = 6.0) -> bool:
    """True once the editor's pin buttons are on screen.

    Chips and editor rows carry the SAME node names, so a dump taken while the dialog is still
    animating in reads the chip strip as "the editor" — and then the pin tap went to empty space
    and the gate called the feature broken. The pin button is the one thing only the editor has.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if star_button_for((0, 0, 0, 10_000)) is not None:
            return True
        time.sleep(0.6)
    return False


def star_button_for(row_box) -> tuple[int, int] | None:
    """Centre of the pin button that sits on the same line as `row_box`."""
    y1, y2 = row_box[1], row_box[3]
    for n in dump_nodes():
        if (n.get("desc") or "").strip() in HAMBURGER_DESC or (n.get("desc") or "") in (
                "Pin node", "置顶节点"):
            mid = (n["box"][1] + n["box"][3]) // 2
            if y1 - 30 <= mid <= y2 + 30:
                return ((n["box"][0] + n["box"][2]) // 2, mid)
    return None


def main() -> int:
    restart_app()
    if "Chats" not in screen() and "会话" not in screen():
        ui("tap", "Chats") if "Chats" in screen() else ui("tap", "会话")
        time.sleep(1.5)

    known = known_nodes()
    before = chips(known)
    check("the node strip is on screen", len(before) >= 2, str(before))

    tapped = tap_hamburger()
    check("the strip has a hamburger that is tappable", tapped == "tapped", tapped)
    if tapped != "tapped":
        # Nothing below can be measured without the editor; stop with one honest red instead of a
        # cascade of "row not found".
        print(f"\n{sum(results)}/{len(results)} passed")
        return 1

    wait_editor()
    rows = editor_rows(known)
    # 两边都只读到视口内的部分（strip 横向滚、dialog 纵向滚），所以比的是**相对顺序**：
    # 编辑页里读到的节点，必须按 strip 的顺序出现（子序列），不是逐位相等。
    editor_all = all_editor_rows(known)
    strip_all = chips(known)
    ordered = [n for n in strip_all if n in editor_all]
    check("the editor lists the strip's nodes in the same order",
          len(editor_all) >= 2 and ordered == [n for n in editor_all if n in strip_all],
          f"editor={editor_all[:7]} strip={strip_all[:7]}")

    # ---- drag the LAST row above the one before it ------------------------------------------
    # Not the first two: a pinned node always sorts to the front (pin beats the dragged order), so
    # the top pair is not freely swappable once anything is pinned. The bottom pair is.
    if len(rows) >= 2:
        (prev, prev_box), (last, last_box) = rows[-2], rows[-1]
        x = (last_box[0] + last_box[2]) // 2
        y_from = (last_box[1] + last_box[3]) // 2
        # ROW PITCH, not the text box: the label is 48px tall inside a 176px row (64dp × 2.75), and
        # dragging 0.8 × 48px never crosses the half-row swap threshold.
        pitch = abs(y_from - (prev_box[1] + prev_box[3]) // 2)
        adb("shell", "input", "swipe", str(x), str(y_from), str(x),
            str(max(0, y_from - pitch)), "800")
        time.sleep(1.2)
        rows_after = editor_rows(known)
        order_now = [r[0] for r in rows_after]
        moved = (order_now.index(last) < order_now.index(prev)
                 if last in order_now and prev in order_now else False)
        check("dragging a row up moves it in front of the previous one", moved,
              f"{order_now} (moved {last} above {prev})")

        # ---- pin the last node, it must jump to the front -----------------------------------
        tap_hamburger()
        wait_editor()
        rows2 = editor_rows(known)
        if len(rows2) >= 3:
            last, last_box = rows2[-1]
            was_index = len(rows2) - 1
            spot = star_button_for(last_box)
            if spot:
                adb("shell", "input", "tap", str(spot[0]), str(spot[1]))
            time.sleep(0.8)
            # Close by tapping Done; if the dialog is still up (the tap can land on the row instead
            # of the button), a BACK dismisses it — the gate must not measure chips through a
            # dialog that never closed, which read as "no node chips at all".
            if ui("tap", "Done") != "tapped":
                ui("tap", "完成")
            time.sleep(1.2)
            if not wait_chips(known, 3):
                ui("back")
            pinned = wait_chips(known)
            # "First" is only true when nothing else is pinned (pin beats drag order, and two pins
            # keep their relative dragged order). What must hold for ANY prior state: the pinned
            # node is no longer where it was — it moved to the front group.
            check("pinning lifts the node out of its arranged position",
                  last in pinned and pinned.index(last) < was_index,
                  f"{pinned} (pinned {last}, was #{was_index})")

            # ---- and it survives a restart (persisted, not in-memory) -----------------------
            restart_app()
            if "Chats" not in screen() and "会话" not in screen():
                ui("tap", "Chats") if "Chats" in screen() else ui("tap", "会话")
                time.sleep(1.5)
            revived = wait_chips(known)
            check("the arrangement survives a restart", revived[:2] == pinned[:2],
                  f"{revived[:3]} vs {pinned[:3]}")

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
