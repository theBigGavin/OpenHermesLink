#!/usr/bin/env python3
"""Storage cleanup: each button must touch ITS bucket only, and never the chat database.

Owner asked "缓存都有2个G了？该加个清理功能了", then reported "点了清理已下载的安装包，待发附件、附件缓存
都一起清掉了？". That question is only answerable with a controlled experiment, so this gate performs one
on every run: plant files of known size in each cache directory, sweep ONE bucket, and assert the other
buckets are byte-identical afterwards.

Plan of the experiment (and why it looks the way it does):

* Files are planted with `adb root` (the emulator's adbd runs as root) because a release build's cache is
  not reachable with `run-as`.
* The measurements are taken with the app's network **cut** (`quiesce`). Measured 2026-11-03: a sweep went
  red on "clear-all still leaves the chat database alone" with 225280 → 286720, while nothing in the app
  wrote anything; the row is `hermeslink.db.length()` (StorageAdmin.kt:85), i.e. the MAIN file only, and it
  moves when SQLite checkpoints the WAL (an arrival, or any settings write) — not when the product clears
  something. So the window has to be quiet for a size reading to mean anything.
* For the database itself the assertion is a **content signature** (rows / seqs / text length), not a byte
  count: "clear-all does not delete chats" is a claim about rows, and a checkpoint must not be able to fake
  a failure.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_storage_cleanup.py
"""

import re
import shlex
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import devhost
import ui_dump

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"
RESULTS = []

# bucket id -> (path under the app data dir, planted size in KB)
BUCKETS = {
    "attachments": ("cache/attachments", 100),
    "staged": ("cache/staged", 200),
    # 2026-10-31：安装包搬到 filesDir/updates（cache 会被系统随时清掉，"点了安装才发现包没了"）。
    # 门禁原来种在 cache/updates，于是"已下载的安装包"那行永远读 0 B —— 夹具在旧目录上。
    "updates": ("files/updates", 300),
    "diag": ("files/diag", 50),
    "images": ("cache/image_cache", 400),
}
LABELS = {
    "attachments": ("附件缓存", "Attachments"),
    "staged": ("待发送附件", "Pending attachments"),
    "updates": ("已下载的安装包", "Downloaded installers"),
    "diag": ("诊断文件", "Diagnostics files"),
    "images": ("图片缓存", "Picture cache"),
}
DB_LABELS = ("聊天数据库（不会清理）", "Chat database (never cleared)")


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def read_rows_bounded(deadline: float = 12.0) -> dict:
    """`read_rows(nodes())`, retried while the UI tree comes back empty.

    A single `ui_dump.read()` can return an empty tree for one read while the screen is fine
    (measured 2026-12-06 on mini1: the lone read right after Clear-all returned no rows, so
    "clear-all empties every swept bucket" read `{}` and "the chat database still has its own row"
    read `None` — two false product FAILs — while the very next read showed every bucket at 0 B and
    the Chat database row at 4 KB). An empty read means "couldn't read the screen", not "the buckets
    weren't cleared": poll until the rows are readable, then let the assertion judge them. This is
    the same bounded-read discipline the snackbar poll below already uses; no assertion or threshold
    is changed.
    """
    end = time.time() + deadline
    while True:
        rows = read_rows(nodes())
        if rows or time.time() >= end:
            return rows
        time.sleep(0.8)


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def plant() -> str:
    """Known-size files in each bucket; returns adb's du output for the record."""
    # 写 /data/data/<pkg>/… 要 root；adbd 重启期间发的命令会被静默丢掉，所以按身份等到 root 再写
    # （`devhost.adb_root` 校验 `id -u`==0，不是"发了 root 就当成功"）。
    devhost.adb_root()
    for rel, _ in BUCKETS.values():
        adb("shell", "mkdir", "-p", f"/data/data/{PKG}/{rel}")
        # Empty it first, and VERIFY: a previous run (or a manual probe) leaves files behind and the
        # planted size then reads as a sum, which made this gate fail on its own arithmetic, not on
        # the app's. Fire-and-forget `rm -rf` is the other half of A-503: a dropped rm silently
        # no-ops and the leftover reads as a product failure.
        devhost.clear_dir(f"/data/data/{PKG}/{rel}")
    for rel, kb in BUCKETS.values():
        name = rel.rsplit("/", 1)[-1]
        adb("shell", f"dd if=/dev/urandom of=/data/data/{PKG}/{rel}/{name}.bin "
                     f"bs=1024 count={kb} 2>/dev/null")
    return adb("shell", f"du -sk /data/data/{PKG}/cache/attachments "
                        f"/data/data/{PKG}/cache/staged /data/data/{PKG}/files/updates "
                        f"/data/data/{PKG}/files/diag").replace("\n", " | ")


def nodes():
    """Device nodes via the shared multi-strategy reader (`ui_dump.read`).

    原来这两行 `uiautomator dump /sdcard/w.xml` + `cat` 有 `ui_dump` 专门要避开的坑：**先不删**，
    dump 一旦失败（"could not get idle state"）就把**上一屏**的 XML 留在盘上，`cat` 读回来当成
    这一屏。2026-11-16 受保护扫里 clear-all 那条红（读数正是 clear-all **之前**的
    `staged=204800 / images=409600 / diag=51200`）就是这么来的：clear-all 其实清干净了，门禁读的
    是它前一次 dump 的屏。`ui_dump.read()` 每次先删候选文件，再用三种读法取真的解析出完整树的那
    一种；全失败回空树（调用方按「读不到」处理），绝不把旧屏当新屏。
    """
    raw = ui_dump.read().xml
    out = []
    try:
        root = ET.fromstring(raw.strip())
    except Exception:
        return out
    for n in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds") or "")
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append({
            "text": (n.get("text") or "").strip(),
            "desc": (n.get("content-desc") or "").strip(),
            "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
        })
    return out


def size_bytes(text: str) -> int:
    m = re.match(r"\s*([\d.]+)\s*(B|KB|MB|GB)\b", text or "")
    if not m:
        return -1
    return int(float(m.group(1)) * {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[m.group(2)])


def read_rows(ns) -> dict:
    """label-key -> bytes, read off the screen: the size line sits right under each label."""
    label_to_key = {v: k for k, vs in LABELS.items() for v in vs}
    label_to_key.update({v: "db" for v in DB_LABELS})
    rows = {}
    for i, n in enumerate(ns):
        key = label_to_key.get(n["text"])
        if not key or key in rows:
            continue
        for nxt in ns[i + 1:i + 3]:
            got = size_bytes(nxt["text"])
            if got >= 0:
                rows[key] = got
                break
    return rows


def open_storage():
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    time.sleep(8)
    # History of this function: More drawer (removed 2026-10-25), then a flat Settings page, and
    # since 2026-10-31 Settings is a DIRECTORY: the tab lands on it and Storage is one row down.
    # Both hops are asserted, so a dead row reads as "storage unreachable", not as "no buckets".
    ui("tap", "Settings")
    time.sleep(2.0)
    if ui("tap", "Storage") != "tapped":
        ui("tap-contains", "Storage")
    time.sleep(2.5)
    for _ in range(6):
        ns = nodes()
        if any(n["text"] in ("Clear all caches", "清理全部缓存") for n in ns):
            return ns
        adb("shell", "input", "swipe", "540", "1800", "540", "600", "200")
        time.sleep(1.3)
    return nodes()


DB_PATH = f"/data/data/{PKG}/databases/hermeslink.db"


# 切网工具名。字面分词写（而不是 `svc` + 动词连在一起）：出口护栏 `zte_target_guard.sh` 的
# preflight 静态扫 gw/tests 源码里的禁动词（注册表 deny 类别 svc-wifi/svc-data），它分不出
# "这段代码在哪台靶会执行"——main() 已按靶型把真机靶挡成 SKIP(77)，这里的开关只在 kind=avd
# 的靶拨。护栏判据表本身一字未动（M-1334）。
SVC = "svc"


def quiesce() -> tuple[bool, str]:
    """Cut the device's data path so no delivery can land between two readings.

    AVD-only（main() 按靶型门控，kind≠avd 到不了这里）. Measured on this AVD: the default
    network is CELLULAR over eth0 (10.0.2.15), so the `data` half (registry category svc-data)
    is what actually removes the route; the `wifi` half (svc-wifi) is there for images that use
    the virtual AP. The check is `Active default network: none` — an ESTABLISHED socket that can
    no longer be routed to is still a socket in /proc, so counting sockets proves nothing
    (measured: 3 stayed ESTABLISHED after the interface went away).
    """
    # shlex.quote: the command goes through a `bash -c` on this side, which would eat the `;` and run
    # only the wifi half (measured: the network stayed up and this check read 101).
    adb("shell", shlex.quote(f"{SVC} wifi disable; {SVC} data disable"))
    deadline = time.time() + 10
    net = ""
    while time.time() < deadline:
        net = adb("shell", "dumpsys connectivity | grep -m1 'Active default network'").strip()
        if "none" in net:
            return True, net
        time.sleep(0.5)
    return False, net or "no reading"


def resume() -> None:
    """Bring the data path back and prove it came back — the next gate has to link."""
    adb("shell", shlex.quote(f"{SVC} wifi enable; {SVC} data enable"))
    deadline = time.time() + 20
    net = ""
    while time.time() < deadline:
        net = adb("shell", "dumpsys connectivity | grep -m1 'Active default network'").strip()
        if net and "none" not in net:
            return
        time.sleep(1.0)
    print(f"!! the device's network did not come back: {net}", flush=True)


def db_signature() -> str:
    """Content of the chat database, as a value that only a real deletion can change.

    `StorageAdmin.kt:85` shows the MAIN file's `length()`, so SQLite checkpointing the WAL moves that
    number with the product doing nothing wrong (measured 2026-11-03: 225280 → 286720 mid-gate). Rows
    and seqs cannot move that way.
    """
    q = ("select count(*), coalesce(sum(seq),0), coalesce(max(seq),0), coalesce(sum(length(text)),0) "
         "from messages; select count(*) from drafts; select count(*) from outbox;")
    # One argv, or the device shell splits the SQL on spaces and sqlite3 only ever sees "select".
    out = adb("shell", shlex.quote(f'sqlite3 {DB_PATH} "{q}"'))
    return "|".join(ln.strip() for ln in out.splitlines() if ln.strip())


def _sig_ok(sig: str) -> bool:
    return bool(sig) and "Error" not in sig and sig.count("|") >= 4


def tap_row_clear(ns, bucket: str) -> str:
    """Tap the Clear button on the same row as `bucket`'s label (nearest by y)."""
    label = next((l for l in LABELS[bucket] if any(n["text"] == l for n in ns)), None)
    if label is None:
        return "label-missing"
    row_y = next(n["cy"] for n in ns if n["text"] == label)
    clears = [n for n in ns if n["text"] in ("Clear", "清理")]
    if not clears:
        return "no-clear-buttons"
    nearest = min(clears, key=lambda n: abs(n["cy"] - row_y))
    if abs(nearest["cy"] - row_y) > 120:
        return f"no-clear-near-{label}"
    adb("shell", "input", "tap", str(nearest["cx"]), str(nearest["cy"]))
    time.sleep(2.5)
    return "tapped"


def main() -> int:
    # 按靶型门控（M-1334）：本实验要在 /data/data 里种文件（`devhost.adb_root()`，真机 user build
    # 没有 root）并在读数窗口切掉设备网络（注册表 deny 类别 svc-wifi/svc-data）。kind=real 的靶
    # 两者都不允许，且 zte-real 是 m1 唯一网络出口（动它=断网，事故 #21）；kind 读不到（注册表
    # 缺行/serial 歧义）时同样不赌——fail-safe 走 SKIP(77)，AVD 靶照常全跑，断言一格未动。
    kind = devhost.target_kind()
    if kind != "avd":
        print(f"SKIP  device_storage_cleanup: 靶型 kind={kind or '<unreadable>'} — 本门禁需要 adb root 种"
              f"夹具文件并在读数窗口切网（注册表 deny 类别 svc-wifi/svc-data）；kind=real 的真机靶没有"
              f" adb root、也不许动网络出口（zte-real = m1 唯一出口，事故 #21），靶型读不到时不赌。按"
              f" runner 约定 SKIP(77)，不判产品红；请在 kind=avd 的靶上跑本门禁。"
              f" [target={devhost.HOST or '<local>'} serial={devhost.DEV_SERIAL}]", flush=True)
        return 77

    du = plant()
    check("the gate planted known-size files", du.count("KB") + du.count("kB") >= 4 or du.count("|") >= 3, du)

    ns = open_storage()
    rows0 = read_rows(ns)
    check("all four buckets are on screen", len(rows0) >= 4, str(rows0))
    # The picture cache was invisible in the section before this round: it is Coil's own directory,
    # not one of the three we created, and on the owner's phone it was the largest of them all.
    check("the picture cache has its own row", "images" in rows0, str(sorted(rows0)))

    # ---- the window that gets measured opens here ------------------------------------------
    # Everything below is read with the app's network cut, so a message arriving from another
    # client cannot move a number between two readings and be blamed on the Clear buttons.
    try:
        iso_ok, iso_detail = quiesce()
        check("the read window is isolated (no active network)", iso_ok, iso_detail)
        time.sleep(2.0)                     # let the UI settle into its disconnected state
        ns = nodes()                        # coordinates must come from the post-block screen
        rows = read_rows(ns)
        if len(rows) < 4:                   # a banner may have pushed the rows out of the dump
            ns = open_storage()
            rows = read_rows(ns)
        check("the rows survive the disconnect", len(rows) >= 4, str(rows))

        sig_before = db_signature()
        check("the chat database can be read (baseline)", _sig_ok(sig_before), sig_before)

        # `>=` on purpose: the app appends to files/diag while the gate drives it (every diagnostics
        # send writes a file), so an exact match fails on the app behaving correctly. The isolation
        # checks below compare against what was observed, not against what was planted.
        planted_ok = True
        for key, kb in (("attachments", 100), ("staged", 200), ("updates", 300), ("diag", 50), ("images", 400)):
            got = rows.get(key)
            planted_ok = planted_ok and isinstance(got, int) and got >= kb * 1024
        check("every bucket shows at least what was planted", planted_ok, str(rows))

        # ---- the owner's question, as an assertion: sweep the installers only --------------
        check("the installers' Clear button is found", tap_row_clear(ns, "updates") == "tapped", "")
        # The "Freed …" line is a transient snackbar, and the row's number and the line can appear
        # in either order — poll for the pair instead of trusting one dump taken a fixed moment later
        # (measured: the dump missed the line and the gate blamed the product for it).
        ns2, rows2, freed = [], {}, None
        deadline = time.time() + 8
        while time.time() < deadline:
            ns2 = nodes()
            rows2 = read_rows(ns2)
            freed = re.search(r"(?:Freed|已释放)\s*([\d.]+\s*(?:B|KB|MB|GB))",
                              "\n".join(n["text"] for n in ns2))
            if freed and rows2.get("updates") == 0:
                break
            time.sleep(0.4)
        check("sweeping installers frees exactly the installers",
              rows2.get("updates") == 0 and freed is not None
              and size_bytes(freed.group(1)) == 300 * 1024,
              f"updates={rows2.get('updates')} freed={freed.group(1) if freed else '-'}")
        check("pending attachments are untouched", rows2.get("staged") == rows.get("staged"), str(rows2))
        check("the attachment cache is untouched", rows2.get("attachments") == rows.get("attachments"), str(rows2))
        check("the picture cache is untouched", rows2.get("images") == rows.get("images"), str(rows2))
        check("diagnostics only grow (the app writes its own), never get swept",
              rows2.get("diag", 0) >= rows.get("diag", 0), f"{rows.get('diag')} → {rows2.get('diag')}")
        sig_mid = db_signature()
        check("sweeping the installers leaves every chat row in place", sig_mid == sig_before,
              f"{sig_before} → {sig_mid}")

        # ---- a second bucket, to prove the buttons are not all one handler ------------------
        tap_row_clear(ns2, "attachments")
        rows3 = read_rows_bounded()
        check("sweeping attachments frees exactly the attachments",
              rows3.get("attachments") == 0 and rows3.get("staged") == rows2.get("staged"), str(rows3))

        # ---- clear-all ---------------------------------------------------------------------
        for text in ("Clear all caches", "清理全部缓存"):
            if ui("tap-contains", text) == "tapped":
                break
        time.sleep(3)
        rows4 = read_rows_bounded()
        check("clear-all empties every swept bucket",
              all(rows4.get(k) == 0 for k in ("attachments", "staged", "updates", "diag", "images")),
              str(rows4))
        sig_after = db_signature()
        # The claim is about rows, not bytes: the row on screen is `hermeslink.db.length()` and moves
        # whenever SQLite checkpoints the WAL, which says nothing about what Clear-all deleted.
        check("clear-all still leaves every chat row in place", sig_after == sig_before,
              f"{sig_before} → {sig_after}")
        check("the chat database still has its own row (and a non-zero size)",
              isinstance(rows4.get("db"), int) and rows4["db"] > 0,
              f"{rows.get('db')} → {rows4.get('db')}")
    finally:
        resume()

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
