#!/usr/bin/env python3
"""Device check: 附件目录作为只读 SAF 存储位置出现，且只暴露那一个目录。

为什么要有它：附件落在 `cacheDir/attachments`（应用私有），未 root 的文件管理器看不见。"另存为"
是一次性拷出，这道门禁管的是另一半 —— 随时能翻到：系统「文件」侧栏里有一个根，进去就是附件。

门禁只认四件事，每件都只认读数：

  1. 侧栏里能看到这个根（标题、可用空间），进去能看到文件 —— 由系统选择器自己查 provider，
     不是我们替它查；
  2. 文件字节能读出来（sha256 与种子一致），即"能拷出"；
  3. 只读：写/删一律拒绝，`.part` 半成品不列出来；
  4. 越界 id（`../`、多级路径、根外文件）一律拒绝，不做"规范化补救"。

列目录与读字节走 `adb root` 的 `content` CLI：`MANAGE_DOCUMENTS` 让 provider 只对系统选择器开放，
root shell 是除 DocumentsUI 之外唯一能直接走 ContentResolver 的读者。UI 那几条断言则证明
DocumentsUI（system uid）确实在用同一个 provider。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_attachment_provider.py
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

import devhost

PKG = "cd.hermes.hermeslink"
AUTHORITY = f"{PKG}.documents"
ROOT_ID = "attachments"
RUN = str(int(time.time()))
NAME = f"prov-{RUN}.zip"
PART = f"prov-{RUN}.zip.part"
OUTSIDE = f"outside-{RUN}.txt"  # lives in cache/, one level above the exposed dir
TITLES = ("HermesLink attachments", "HermesLink 附件")

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(f'cd /tmp && python3 emu_ui.py {cmd}', timeout).stdout.strip()


def screen() -> list[str]:
    return [t for t in dev("dump").splitlines() if t.strip()]


def raw_ui_xml() -> str:
    """The picker's uiautomator dump, unparsed (structure intact).

    `screen()` returns just the visible texts with the tree thrown away, and the roots drawer and the
    collapsing toolbar both draw the same root title — only the tree's `resource-id` tells them apart
    (see `drawer_root_row`). Returns "" when the dump came back empty (animating window), so callers
    never mistake "could not read it" for "the row is not there".
    """
    out = device("rm -f /sdcard/ui.xml; uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; cat /sdcard/ui.xml")
    return out if out.strip().startswith("<?xml") else ""


def drawer_root_row() -> tuple[bool, bool, tuple[int, int] | None, str | None]:
    """One dump: ``(picker_present, drawer_present, center_or_None, matched_title)``.

    `picker_present` is whether the dump is DocumentsUI's picker at all (its own chrome is on screen).
    `drawer_present` is whether the roots drawer (`roots_list`) is open. `center_or_None` is OUR
    root's sidebar row (under `roots_list`), or None when it is not there yet.

    The drawer is only readable for a short window — on this AVD DocumentsUI closes it again within
    ~1 s — and a dump taken while it animates comes back EMPTY, so one dump may cost ~10 s. That is
    why the caller must converge on the ROW, not on the title text: `screen()` also matches the
    collapsing-toolbar chip, which is painted whether or not the drawer is open, so "the title is on
    screen" does not mean "the sidebar row is there" (measured 2026-11-20).
    """
    xml = raw_ui_xml()
    if not xml:
        return False, False, None, None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return False, False, None, None
    picker = ("Show roots" in xml) or ("Open from" in xml)
    parents = {child: parent for parent in root.iter() for child in parent}
    drawer = any(n.attrib.get("resource-id", "").endswith((":id/roots_list", ":id/drawer_roots"))
                 for n in root.iter("node"))
    for node in root.iter("node"):
        title = node.attrib.get("text")
        if title not in TITLES:
            continue
        anc, in_drawer = node, False
        while anc is not None:
            rid = anc.attrib.get("resource-id", "")
            if rid.endswith(":id/roots_list") or rid.endswith(":id/drawer_roots"):
                in_drawer = True
                break
            anc = parents.get(anc)
        if not in_drawer:
            continue
        bounds = re.findall(r"\[(\d+),(\d+)\]", node.attrib.get("bounds", ""))
        if len(bounds) == 2:
            x1, y1 = int(bounds[0][0]), int(bounds[0][1])
            x2, y2 = int(bounds[1][0]), int(bounds[1][1])
            return picker, True, ((x1 + x2) // 2, (y1 + y2) // 2), title
    return picker, drawer, None, None


def device(cmd: str, timeout: int = 90) -> str:
    """Run one whole shell command ON THE DEVICE with stderr merged.

    `content` and `am` report their failures on stderr, and devhost.shell returns stdout only — so an
    error came back as an empty string, and "write refused" / "../ refused" then passed against '' .
    Quoting the command with shlex keeps the redirect on the device side instead of the local shell.
    """
    return devhost.shell("adb shell " + shlex.quote(cmd + " 2>&1"), timeout).strip()


def content(verb: str, uri: str, extra: str = "") -> str:
    """One ContentResolver call as the root shell (the only non-DocumentsUI reader)."""
    return device(f"content {verb} --uri '{uri}' {extra}".strip())


def doc_uri(document_id: str) -> str:
    # document ids contain a "/" ("attachments/<name>"); DocumentsContract encodes it as %2F. Passing
    # it raw makes the CLI match `document/*` with the ROOT id only and open the directory — which
    # reads as "FileNotFoundException: attachments", i.e. a fixture bug that looks like a product bug.
    return f"content://{AUTHORITY}/document/{quote(document_id, safe='')}"


def sha256_device(path: str) -> str:
    out = adb("shell", f"sha256sum {path} 2>/dev/null").strip()
    return out.split()[0] if out else ""


def seed(body: bytes) -> bool:
    """Plant files with adb root: a release build's cache is not reachable with run-as.

    Bytes go in with `adb push`, not `echo … > path`: redirections and pipes in a command string are
    executed by the LOCAL shell (the gate runs `bash -c "adb shell …"`), so `echo x > /data/…` wrote a
    local file and the fixture silently never landed (measured on the first run of this gate).
    """
    # 写 /data/data/<pkg>/… 要 root；按身份等到 root（adbd 重启期间发的命令会被静默丢掉，A-503）。
    devhost.adb_root()
    base = f"/data/data/{PKG}"
    scratch = Path("/home/user/.hermes/cache/scratch")
    scratch.mkdir(parents=True, exist_ok=True)
    src = scratch / f"prov-seed-{RUN}.bin"
    src.write_bytes(body)
    host_tmp = f"/tmp/prov-seed-{RUN}.bin"
    devhost.push(str(src), host_tmp)
    # `adb push` prints its progress on stderr (devhost.shell returns stdout only), so the transfer is
    # verified by the sha256 at the end of this function rather than by scraping that line.
    adb("push", host_tmp, "/data/local/tmp/prov-seed.bin")
    adb("shell", f"mkdir -p {base}/cache/{ROOT_ID}")
    # Empty first, and VERIFY: leftovers from an earlier probe read as "the provider lists things it
    # should not". A fire-and-forget `rm -f` silently no-ops when adbd is mid-restart (A-503).
    devhost.clear_dir(f"{base}/cache/{ROOT_ID}")
    adb("shell", f"cp /data/local/tmp/prov-seed.bin {base}/cache/{ROOT_ID}/{NAME}")
    adb("shell", f"touch {base}/cache/{ROOT_ID}/{PART}")
    adb("shell", f"cp /data/local/tmp/prov-seed.bin {base}/cache/{OUTSIDE}")
    adb("shell", f"chmod 660 {base}/cache/{ROOT_ID}/{NAME} {base}/cache/{ROOT_ID}/{PART} "
                 f"{base}/cache/{OUTSIDE}")
    # chown to the app's OWN uid/cache-group, read off its cache dir — NOT a hardcoded `u0_a207`.
    # The uid is per install (this emulator gave the package u0_a216; it was u0_a207 when the literal
    # was written). Chowning the probe to a stale uid hands it to a *different* app: the provider runs
    # under the real uid, opens an unreadable file and gets EACCES, `content read` then writes nothing
    # and the sha256 is the empty digest e3b0c442… — the exact FAIL this gate hit, mistaken for "the
    # provider delivers 0 bytes". Deriving the owner from the app dir keeps the probe readable by the
    # provider on any install (measured 2026-11-16: u0_a207 → 0 bytes/EACCES, u0_a216 → sha256 match).
    owner = adb("shell", f"stat -c '%u:%g' {base}/cache").strip()
    if not owner:
        raise devhost.ToolError(f"cannot read the app cache owner: stat -c '%u:%g' {base}/cache")
    adb("shell", f"chown {owner} {base}/cache/{ROOT_ID}/{NAME} "
                 f"{base}/cache/{ROOT_ID}/{PART} {base}/cache/{OUTSIDE}")
    return sha256_device(f"{base}/cache/{ROOT_ID}/{NAME}") == hashlib.sha256(body).hexdigest()


def main() -> int:
    # 靶型门控（M-1336，同 M-1334 device_storage_cleanup 口径）：本门禁的 seed 要 `adb root`
    # 写 /data/data/<pkg>/cache（release 包 run-as 进不去），而真机 user build 的 adbd
    # **给不出 root**（adb root 在 production build 上是 "cannot run as root"）。旧版不判靶型：
    # AVD 上 15 条全绿，同一轮扫到 zte-real（user build）时 seed 植不进文件、打一句 `!! fixture:`
    # 后 return 1 —— 0 条可判断言，壳兜底 fails=1，读起来像产品红（story：15→0）。
    # 判据是注册表 kind 列（devhost.target_kind，与出口护栏/标靶同一张表，不自造第二份「是否真机」）：
    # 只有 kind=avd 才跑；kind=real 与解析不出（""/歧义）都 fail-safe SKIP(77)，不碰设备、不赌 root。
    kind = devhost.target_kind()
    if kind != "avd":
        print(f"SKIP  device_attachment_provider: 靶型 kind={kind or '<未解析>'} 不是 avd —— "
              "seed 需要 adb root 写 /data/data（release 包 run-as 不可用），真机 user build 没有 "
              "root，属**靶能力**不适用而非产品缺陷；按 runner 约定 SKIP(77)，不判红"
              "（同 gw/tests/device_storage_cleanup.py 的 M-1334 口径）", flush=True)
        return 77
    # 靶丢了 APK 时先报环境类 FAIL（见 devhost.require_app_installed），别对着 DocumentsUI 报产品红。
    if not devhost.require_app_installed():
        return 1
    body = os.urandom(3072) + RUN.encode()
    want = hashlib.sha256(body).hexdigest()
    if not seed(body):
        print("!! fixture: could not plant the probe file in the app cache (adb root?)")
        return 1
    print(f"seeded cache/{ROOT_ID}/{NAME} sha256={want[:16]}… ({len(body)} bytes)")

    declared = adb("shell", f"dumpsys package {PKG} | grep -c 'DOCUMENTS_PROVIDER'")
    check("provider is declared with the DOCUMENTS_PROVIDER action", declared not in ("", "0"), f"hits={declared}")

    root_out = content("query", f"content://{AUTHORITY}/root")
    root = {}
    for pair in root_out.replace("Row: 0 ", "").split(", "):
        if "=" in pair:
            k, v = pair.split("=", 1)
            root[k.strip()] = v.strip()
    check("the provider answers queryRoots with exactly one root",
          root_out.startswith("Row: 0") and "Row: 1" not in root_out, root_out[:120])
    check("the root is the attachments tree", root.get("root_id") == ROOT_ID,
          f"root_id={root.get('root_id')} document_id={root.get('document_id')}")
    check("the root carries a user-facing title", root.get("title") in TITLES, str(root.get("title")))
    flags = int(root.get("flags") or -1)
    # Root.FLAG_SUPPORTS_CREATE = 1, Root.FLAG_LOCAL_ONLY = 2. Read-only is the claim; a create flag
    # here would put a "new folder" button in the picker that the provider cannot honour.
    check("the root is read-only (no SUPPORTS_CREATE) and local", flags & 1 == 0 and flags & 2 == 2,
          f"flags={flags}")
    check("the root reports free space", int(root.get("available_bytes") or 0) > 0,
          f"available_bytes={root.get('available_bytes')}")

    listing = content("query", f"content://{AUTHORITY}/document/{ROOT_ID}/children")
    check("the probe file is listed as a child document", NAME in listing and f"_size={len(body)}" in listing,
          listing[:200])
    check("half-written .part files are not listed", PART not in listing, "absent" if PART not in listing else "LEAKED")

    uri = doc_uri(f"{ROOT_ID}/{NAME}")
    # The fixture is random bytes; `content read` would hand them back as mangled text. Hashing on the
    # device keeps the comparison byte-exact.
    read_hash = device(f"content read --uri '{uri}' | sha256sum")
    got = read_hash.split()[0] if read_hash else ""
    check("the file's bytes come back through the provider (sha256)", got == want,
          f"got={got[:16]}… want={want[:16]}…")

    denied = content("update", doc_uri(f"{ROOT_ID}/{NAME}"), "--bind _display_name:s:evil")
    check("writes are refused (read-only provider)",
          "UnsupportedOperationException" in denied or "not supported" in denied.lower(), denied[:120])

    escape = content("read", doc_uri(f"{ROOT_ID}/../{OUTSIDE}"))
    check("a ../ document id is refused", "FileNotFoundException" in escape, escape[:140])
    nested = content("read", doc_uri(f"{ROOT_ID}/sub/{NAME}"))
    check("a multi-level document id is refused", "FileNotFoundException" in nested, nested[:140])

    # The user path: the system picker must see the root and its contents on its own.
    device("am force-stop com.google.android.documentsui")
    # `*/*` must reach the device unexpanded: as separate local words the glob matched local paths.
    # The picker composes slowly on a cold start, and a dump taken while it animates comes back EMPTY
    # or still shows the app underneath — measured 2026-11-20: the chat list, because DocumentsUI
    # dropped out of the foreground again right after `am start`. Both read as "the root is not in
    # the sidebar". So keep driving: (re)launch while the picker is not on screen, open the drawer
    # only when the last dump read it CLOSED (a `Show roots` tap TOGGLES it), and converge on OUR
    # sidebar row. Not converging is a target/environment failure, not a provider defect.
    title = None
    row = None
    saw_picker = False
    deadline = time.time() + 180
    while time.time() < deadline:
        picker, present, row, title = drawer_root_row()
        if row is not None:
            break
        if not picker:
            device('am start -a android.intent.action.OPEN_DOCUMENT -t "*/*"')
            time.sleep(1.2)
            continue
        saw_picker = True
        if not present:
            dev("desc", "Show roots")
        time.sleep(0.4)
    rows = screen()
    if not saw_picker:
        check("the system picker comes to the foreground", False,
              "靶/环境：DocumentsUI 的 picker 始终没上屏 —— 不是 provider 缺陷，侧栏断言不成立")
    else:
        check("the root appears in the system Files sidebar", row is not None,
              f"row={row} title={title} screen={rows[:12]}")
        if row is not None:
            adb("shell", f"input tap {row[0]} {row[1]}")
            rows = []
            for attempt in range(10):
                time.sleep(1.0)
                rows = screen()
                if NAME in " | ".join(rows):
                    break
            joined = " | ".join(rows)
            check("opening the root lists the attachment", NAME in joined, f"screen={rows[:10]}")
            check("the picker does not list the .part file", PART not in joined)
            dev("back")

    device("am force-stop com.google.android.documentsui")
    adb("shell", f"rm -f /data/data/{PKG}/cache/{ROOT_ID}/{NAME} "
                 f"/data/data/{PKG}/cache/{ROOT_ID}/{PART} /data/data/{PKG}/cache/{OUTSIDE}")
    print("cleanup: probe files removed from the app cache")

    ok = all(results)
    print("\n" + ("✅ ATTACHMENT PROVIDER OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
