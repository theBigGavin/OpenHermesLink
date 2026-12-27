#!/usr/bin/env python3
"""版本号一致性门禁：Android 与 macOS 必须发同一套版本号。

规则（tools/version.sh 是实现，这里是判据）：VERSION / BUILD 是唯一来源，两端清单的
version_name / 构建号必须等于它；Android 的 versionCode 必须单调不减（系统不许降级安装）。
发布历史（VERSION-LOG.tsv）构建号严格递增、版本不回退，且必须覆盖当前 VERSION 之前的连续
3 个补丁版本（缺行 = 「构建号单调」判据悬空，#186）。发版链的 **[S1] 环境面**（备份演练新鲜度、
网关 env 可读性）也在这条门禁里判（#194）：依赖（备份目录 / `~/.hermes/hermeslink-gw.env`）
**不存在 = SKIP**（不可判，绝不判红），存在但不合规（dump 缺 manifest/非 0600/演练没通过或太旧）
= FAIL —— 「查不到」与「有问题」是两回事。发版脚本打印的产物地址必须能直接下载
——裸存储路径 `/m/<id>` 会 403（link expired or unsigned），只能是 `/api/v1/` 入口或带
`exp=`/`sig=` 的签名直链（#136）：既查脚本里打印该地址的模板（发布前拦），也对 Android 清单
里的 `url` 做**两态**判据（R-2）：未过期要求当场 HEAD 200，已过期的只要清单留了重签入口
（`url_expires_at` + `url_resign`）就不判红（只露状态码与字节数，绝不打印签名/token）。
豁免（docs/VERSION-PARITY-WAIVER.tsv）：owner 裁决「Android 先发、mac 追平」这类过渡态时，
可署名豁免某端当前这一对 (version, build)。豁免行要逐字命中该端清单实测值，且
reason/owner/date/until 齐全、date 合法非未来、until 未过期，否则该行判红；清单更新后不再
命中即自动失效。豁免文件缺失 = 照常全判。
用法：python3 tools/check_version_parity.py [--phase pre|post] [--releasing android|macos|both]
      [--waiver 路径]（环境变量 HERMESLINK_VERSION_WAIVER 覆盖 --waiver）。
退出码：0 一致；1 有真不一致；4 参数/豁免表读不到或格式坏到无法解析。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
PLATFORMS = ("android", "macos")
BUILD_KEY = {"android": "version_code", "macos": "build"}
HEADER = ["platform", "version", "build", "reason", "owner", "date", "until"]


def read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def check_row(lineno, cells, manifests, today):
    """返回 (waiver, error)：error 非 None 表示该豁免行不合法（判红，不许静默忽略）。"""
    err = lambda why: (None, f"豁免表第 {lineno} 行不合法：{why}")
    if len(cells) < 7:
        return err(f"列数不足 7（实际 {len(cells)}）")
    p, ver, bld, reason, owner, date, until = (c.strip() for c in cells[:7])
    if p not in PLATFORMS:
        return err(f"platform 必须是 android/macos：{p!r}")
    if not (ver and bld and reason and owner and date and until):
        return err("version/build/reason/owner/date/until 有空值")
    d = datetime.datetime.strptime(date, "%Y-%m-%d").date() if _is_date(date) else None
    if d is None or d > today:
        return err(f"date 非法或未来：{date!r}")
    man = manifests.get(p)
    if man is None:
        return err(f"没有 {p} 发布清单可核对")
    got_v = str(man.get("version_name") or man.get("version"))
    got_b = str(man.get(BUILD_KEY[p]))
    if ver != got_v:
        return err(f"version {ver} 与 {p} 清单实测 {got_v} 不符")
    if bld != got_b:
        return err(f"build {bld} 与 {p} 清单实测 {got_b} 不符")
    if _is_date(until) and datetime.datetime.strptime(until, "%Y-%m-%d").date() < today:
        return err(f"until 已过期：{until}")
    return {"platform": p, "reason": reason, "owner": owner, "date": date, "until": until}, None


def _is_date(s: str) -> bool:
    try:
        datetime.datetime.strptime(s, "%Y-%m-%d")
        return True
    except Exception:
        return False


def version_log_coverage_problems(version: str,
                                  logged: list[tuple[int, ...]]) -> list[str]:
    """门禁 (a)：VERSION-LOG.tsv 必须覆盖当前 VERSION 之前的连续版本（#186）。

    发布历史是「构建号单调 / 版本不回退」判据的底账；缺行 = 判据悬空，真回退或漏记都看不出来
    （#186：0.7.90–0.7.92 一度缺行，门禁照样全绿）。这里要求当前 VERSION 之前的**至少 3 个连续
    补丁版本**都在册。判据对着文件内容（不看发布日期/时间戳）。
    """
    problems: list[str] = []
    cur = tuple(int(x) for x in version.split(".") if x.isdigit())
    if len(cur) != 3 or cur[2] < 3:
        return problems  # 补丁号不足 3：没有「前三个连续补丁版本」可判，不硬凑
    want = [cur[:2] + (cur[2] - k,) for k in (1, 2, 3)]
    have = set(logged)
    missing = [v for v in want if v not in have]
    if missing:
        problems.append(
            "FAIL VERSION-LOG 未覆盖当前 %s 之前的连续 3 个版本，缺：%s（在册 %d 条，最近 %s）"
            % (version, "、".join(".".join(map(str, v)) for v in missing), len(logged),
               ".".join(map(str, logged[-1])) if logged else "无"))
    return problems


def publish_address_problems(root: Path) -> list[str]:
    """门禁 (b)：发版输出里的产物地址必须能直接下载（#136）。

    裸存储路径 `/m/<id>` 会 403（`link expired or unsigned`）——人照着日志里打印的地址下载必失败，
    只能靠记住另一个入口。可下载的是网关的 `/api/v1/media/url` 重签入口，或带 `exp=`/`sig=` 的
    签名直链。判据对着**脚本里打印该地址的模板**（不看终端里有没有人下载过）。
    """
    problems: list[str] = []
    for rel in ("app/tools/publish.sh", "macos/tools/publish_mac.sh"):
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        # 只判脚本里 `echo` 出来的地址模板：字面量 + 一层简单变量赋值（VAR="…"）。
        values: dict[str, str] = {}
        for m in re.finditer(r'(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)=(["\'])(.*)\2\s*$', text):
            values[m.group(1)] = m.group(3)
        for lineno, line in enumerate(text.splitlines(), 1):
            if "echo" not in line:
                continue
            exprs = [values.get(v, "") for v in re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", line)]
            exprs += re.findall(r"[^\s\"']+", line)
            bare = {e for e in exprs
                    if "/m/" in e and "/api/v1/" not in e and not ("exp=" in e and "sig=" in e)}
            for b in sorted(bare):
                problems.append(
                    f"FAIL {rel}:{lineno} 打印的产物地址是裸存储路径"
                    f"（会 403 link expired or unsigned）：{b}")
    return problems


GATEWAY_URL_DEFAULT = "http://127.0.0.1:8890"


def _redacted(url: str) -> str:
    """去掉 query（签名链在 query 里）——门禁只露 host+path，绝不打印 token/签名。"""
    return url.split("?", 1)[0]


def _probe_download(url: str, gateway: str) -> tuple[int, int]:
    """HEAD 探测下载地址，返回 (状态码, Content-Length)。只读状态码与字节数。

    把清单里存的 origin 换成**本机网关**再探（m1 不参与）：判据是「这个地址现在能不能下」，
    不是「公网这条路今天通不通」。连不上/异常记 (0, 0) —— "连不上"本身是一个可判读数。
    """
    from urllib.parse import urlsplit, urlunsplit
    try:
        u, g = urlsplit(url), urlsplit(gateway)
        target = urlunsplit((g.scheme, g.netloc, u.path, u.query, ""))
        req = urllib.request.Request(target, method="HEAD")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return int(r.status), int(r.headers.get("Content-Length") or 0)
        except urllib.error.HTTPError as e:
            return int(e.code), int(e.headers.get("Content-Length") or 0)
    except Exception:
        return 0, 0


def _url_expiry_epoch(url: str, manifest: dict) -> int | None:
    """签名直链的到期时刻（epoch 秒）；无从判断返回 None。

    优先取 query 里的 `exp=`（网关签发的、权威）；没有再从清单的 `url_expires_at` 读。
    两个都取不到 = 判不了过期 → None（按未过期处理，仍要求当场 HEAD 200）。
    """
    from urllib.parse import parse_qs, urlsplit
    try:
        exp = (parse_qs(urlsplit(url).query).get("exp") or [None])[0]
    except Exception:
        exp = None
    if exp and re.fullmatch(r"-?\d+", exp):
        return int(exp)
    uea = manifest.get("url_expires_at")
    if isinstance(uea, bool):
        return None
    if isinstance(uea, (int, float)):
        return int(uea)
    if isinstance(uea, str) and re.fullmatch(r"-?\d+", uea.strip()):
        return int(uea.strip())
    return None


def release_download_problems(manifests: dict, gateway: str) -> list[str]:
    """门禁 (c)：发布清单的下载地址必须「现在能下」或「过期后能重签」（#136）——两态判据。

    为什么不能再无条件要求当场 200（R-2）：R-1（e10a46f）起清单存的是**24h 签名直链**
    （`/m/<id>?exp=…&sig=…` + `url_expires_at`）。发布满 24h 后直链必然过期，旧判据却仍要求
    HEAD 200 —— 那条红与代码好坏无关（2026-11-15 15:31 实测就这么红过一次）。也别退回只查模板
    （F-3 的 (b)）：模板对不代表清单里那一条真能下（2026-11-15 11:5x 实测清单存裸 `/m/<id>` 时下
    载 403，56 bytes）。

    新判据：
      · 裸存储路径（`/m/` 且既无 `exp=`+`sig=` 也不含 `/api/v1/`）→ FAIL（会 403）。
      · 带 `exp=`+`sig=` 且**未过期** → 仍要求当场 HEAD 200（有效期内必须真能下）。
      · 带 `exp=`+`sig=` 但**已过期** → 清单**同时**留了 `url_expires_at` 与 `url_resign`
        （重签入口）就不判红；缺任一 → FAIL 并**点名缺哪个字段**（否则「红」只说明过期，不说明
        清单有没有能力重签）。
    只打状态码与字节数；url 一律抹掉 query，绝不打印签名/token。
    """
    problems: list[str] = []
    now = time.time()
    # 只判 #136 的那条：Android 的 publish.sh 写回/打印的是**可直接下载**的签名直链（mac 的
    # publish_mac.sh 存 `?exp=0&sig=pending` 占位、由网关按请求重签 —— 那条本来就**不**设计成
    # 可直接 curl）。所以这里只对 android 清单判「现在能不能下 / 过期后能不能重签」。
    for platform in ("android",):
        man = manifests.get(platform)
        if not man:
            continue  # 没有清单（未发布过）= 无可判地址，跳过
        if "url" not in man:
            # 清单里根本没有下载地址这一项（例如合成树里的桩发布只写版本号）—— 没有可判的地址，
            # 报一句说明就跳过，不能判红：判红会把不涉及发布的夹具（version_gate_waiver_test 的
            # 桩 manifest）整片扫成红，那是假红。有 url 才判它能不能下。
            print(f"  · {platform} 发布清单没有下载地址（url 缺失，跳过探测）")
            continue
        url = str(man.get("url") or "").strip()
        if not url:
            problems.append(f"FAIL {platform} 发布清单有 url 字段但为空")
            continue
        signed = "exp=" in url and "sig=" in url
        if "/m/" in url and "/api/v1/" not in url and not signed:
            problems.append(
                f"FAIL {platform} 发布清单的下载地址是裸存储路径"
                f"（会 403 link expired or unsigned）：{_redacted(url)}")
            continue
        expiry = _url_expiry_epoch(url, man) if signed else None
        if expiry is not None and expiry < now:
            missing = [f for f in ("url_expires_at", "url_resign") if not man.get(f)]
            if missing:
                problems.append(
                    f"FAIL {platform} 发布清单的下载地址签名已过期，且清单缺重签入口字段："
                    f"{'、'.join(missing)}（#136：过期后必须能按 url_resign 重签）")
            else:
                print(f"  · {platform} 清单下载地址签名已过期，但保留 url_expires_at 与 "
                      f"url_resign（可按重签入口刷新），不判红")
            continue
        code, nbytes = _probe_download(url, gateway)
        print(f"  · {platform} 清单下载地址探测（网关 {gateway}）：HTTP {code}，{nbytes} bytes")
        if code != 200:
            problems.append(
                f"FAIL {platform} 发布清单的下载地址不可直接下载：HTTP {code}（{nbytes} bytes）"
                "（#136：发布时必须把当场签发的签名直链写回清单）")
    return problems


# ── (d) 发版链 [S1] 环境面：缺依赖 SKIP，存在则判 ───────────────────────────
# 与 app/tools/audit_surfaces.py 的 [S1] backup-drill-fresh 同源（同一路径约定、同一判据口径）；
# 放在这条门禁里是因为 `check_version_parity` 是发版链（tools/release-all.sh）的验收门禁。
_DRILL_MAX_AGE_DAYS = 8    # 与 audit_surfaces.backup_drill_fresh 同一阈值


def release_env_deps() -> dict[str, Path]:
    """发版链 [S1] 环境面依赖的路径（都只在宿主机上存在）。"""
    home = Path.home()
    return {
        "backup_dir": Path(os.environ.get("HERMESLINK_BACKUP_DIR")
                           or home / "hermes_space/hermeslink-backups"),
        "gw_env": home / ".hermes/hermeslink-gw.env",
    }


def release_env_problems() -> tuple[list[str], list[str]]:
    """门禁 (d)：发版链 [S1] 环境面 —— 返回 (problems, notes)。

    为什么（#194 实测 2026-11-13 08:05）：`tools/release-all.sh` 这条发版链在 lane 沙箱里
    必然停在 `audit_surfaces` 的 `[S1] backup-drill-fresh FAIL` —— bwrap 沙箱把 $HOME 换成空
    tmpfs，`~/hermes_space/hermeslink-backups` 与 `~/.hermes/hermeslink-gw.env` 都读不到，于是把
    「查不到」当成「没备份」；而宿主上同一判据 rc=0（备份目录里有 0600 + manifest 的新鲜 dump）。

    判据（与 m1 的 host 口径一致）：
      · 依赖不存在 → **SKIP**（不可判 ≠ 有问题，#138 同口径），点名缺什么、为什么、在哪台机器上判。
      · 依赖存在但不合规 → FAIL：备份目录里没有 dump / 最新 dump 缺 manifest / 非 0600 /
        演练未通过或 >8 天。断言不删、不改成永远通过 —— 合规与不合规两条路都真的判。
    只露权限位与文件年龄，绝不打印 env 内容或任何凭据。
    """
    deps = release_env_deps()
    problems: list[str] = []
    notes: list[str] = []
    backups = deps["backup_dir"]
    if not backups.is_dir():
        notes.append(
            f"SKIP [S1] backup-drill-fresh — 缺依赖：备份目录 {backups} 不存在"
            "（发版链的备份/演练只在宿主机上做；lane 沙箱 $HOME 是空 tmpfs，查不到≠没备份，"
            "此项不可判，不判红）")
    else:
        dumps = sorted(backups.glob("hermeslink-*.dump.gpg"), key=lambda p: p.stat().st_mtime)
        if not dumps:
            problems.append(f"FAIL [S1] backup-drill-fresh — {backups} 里没有任何加密 dump"
                            "（备份目录在，却没有可恢复的备份）")
        else:
            newest = dumps[-1]
            mode = newest.stat().st_mode & 0o777
            if not newest.with_name(newest.name + ".manifest").exists():
                problems.append(f"FAIL [S1] backup-drill-fresh — 最新 dump {newest.name} 没有 manifest")
            if mode & 0o077:
                problems.append(f"FAIL [S1] backup-drill-fresh — 最新 dump {newest.name} 对他人可读"
                                f"（{oct(mode)}，要求 0600）")
            log = backups / "restore-drill.log"
            if not log.exists():
                problems.append(f"FAIL [S1] backup-drill-fresh — 从未有过演练记录：{log}")
            else:
                age = (time.time() - log.stat().st_mtime) / 86400
                tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-12:]
                if not any("restore drill passed" in ln for ln in tail):
                    problems.append(f"FAIL [S1] backup-drill-fresh — 最近一次演练没有通过：{log}")
                elif age > _DRILL_MAX_AGE_DAYS:
                    problems.append(f"FAIL [S1] backup-drill-fresh — 最近一次演练 {age:.1f} 天前"
                                    f"（>{_DRILL_MAX_AGE_DAYS} 天）：{log}")
                else:
                    notes.append(f"backup-drill-fresh ok — 最新 dump {newest.name}"
                                 f"（{oct(mode)}+manifest），演练 {age:.1f} 天前通过")
    gw_env = deps["gw_env"]
    if not gw_env.is_file():
        notes.append(
            f"SKIP [S1] gw-env-present — 缺依赖：网关 env {gw_env} 不存在"
            "（只在宿主机上；沙箱读不到≠泄漏，此项不可判，不判红）")
    else:
        notes.append(f"gw env present — {oct(gw_env.stat().st_mode & 0o777)} {gw_env}")
    return problems, notes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="版本号一致性门禁")
    ap.add_argument("--phase", choices=("pre", "post"), default="post")
    ap.add_argument("--releasing", choices=("android", "macos", "both"), default="both")
    ap.add_argument("--waiver", default="docs/VERSION-PARITY-WAIVER.tsv")
    args = ap.parse_args(argv)

    wpath = Path(os.environ.get("HERMESLINK_VERSION_WAIVER") or args.waiver)
    if not wpath.is_absolute():
        wpath = ROOT / wpath

    version = (ROOT / "VERSION").read_text().strip()
    build = int((ROOT / "BUILD").read_text().strip())
    problems: list[str] = []
    notes: list[str] = []
    waived: list[str] = []
    manifests = {"android": read(HOME / ".hermes/hermeslink-latest-app.json"),
                 "macos": read(HOME / ".hermes/hermeslink-latest-app-macos.json")}
    try:
        lines = [ln for ln in wpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except FileNotFoundError:
        lines = []
    except OSError as exc:
        print(f"读不到豁免表：{wpath}（{exc}）", file=sys.stderr)
        return 4
    if lines and lines[0].split("\t") != HEADER:
        print(f"豁免表表头不合法：{wpath}（应为 {'|'.join(HEADER)}）", file=sys.stderr)
        return 4
    today = datetime.date.today()
    wv: dict[str, dict] = {}
    for i, cells in enumerate((ln.split("\t") for ln in lines[1:]), start=2):
        w, e = check_row(i, cells, manifests, today)
        if e:
            problems.append(e)
        else:
            wv[w["platform"]] = w

    def add(name: str, text: str) -> None:
        w = wv.get(name)
        if w:
            waived.append(f"  WAIVED {name}: {text} [waiver: {w['reason']} | {w['owner']} | {w['date']} → {w['until']}]")
        else:
            problems.append(f"{name}: {text}")

    # pre：只判「非本轮平台」的清单（本轮平台的清单要 publish 之后才更新）；both 时本轮两端
    # 都要 publish，pre 阶段没有可判的清单，只判发布历史（VERSION-LOG.tsv），否则任何双端
    # 批次都会被天生判红。post：两端全判。
    releasing = set(PLATFORMS) if args.releasing == "both" else {args.releasing}
    if args.phase == "post":
        order = list(PLATFORMS)
    elif args.releasing == "both":
        order = []
        notes.append("both：本轮两端清单 publish 后才更新，pre 阶段不判清单")
    else:
        order = [p for p in PLATFORMS if p not in releasing]
    for name in order:
        manifest = manifests[name]
        if manifest is None:
            notes.append(f"{name}: 没有发布清单（跳过）")
            continue
        seen = manifest.get("version_name") or manifest.get("version")
        if str(seen) != version:
            add(name, f"清单版本 {seen} ≠ VERSION {version}")
        if int(manifest.get(BUILD_KEY[name]) or 0) != build:
            add(name, f"清单构建号 {manifest.get(BUILD_KEY[name])} ≠ BUILD {build}")

    if args.phase == "post" and manifests["android"] and manifests["macos"]:
        av = int(manifests["android"].get("version_code") or 0)
        bv = int(manifests["macos"].get("build") or 0)
        if av and bv and av != bv:
            who = "android" if wv.get("android") else ("macos" if wv.get("macos") else None)
            if who:
                add(who, f"两端构建号不一致：android={av} macos={bv}")
            else:
                problems.append(f"两端构建号不一致：android={av} macos={bv}")

    # 发布历史：构建号严格递增、版本不回退（VERSION-LOG.tsv 由 `version.sh log` 追加）。
    log_path = ROOT / "VERSION-LOG.tsv"
    logged: list[tuple[int, ...]] = []
    if log_path.exists():
        rows = [ln.split("\t") for ln in log_path.read_text().splitlines() if ln.strip()]
        prev_build = -1
        prev_ver: tuple[int, ...] | None = None
        for r in rows:
            if len(r) < 2:
                continue
            ver, bld = r[0], int(r[1])
            if bld <= prev_build:
                problems.append(f"构建号未递增：{ver} build {bld} 在 {prev_build} 之后")
            parts = tuple(int(x) for x in ver.split(".") if x.isdigit())
            if prev_ver and parts < prev_ver:
                problems.append(f"版本回退：{ver} 在 {'.'.join(map(str, prev_ver))} 之后")
            prev_build, prev_ver = bld, parts
            logged.append(parts)
        # (a) 发布历史必须覆盖当前 VERSION 之前的连续版本（#186）。
        problems.extend(version_log_coverage_problems(version, logged))

    # (b) 发版输出（脚本模板）里的产物地址必须能直接下载（#136）——改脚本那次就拦下。
    problems.extend(publish_address_problems(ROOT))

    # (c) 发布清单里那条地址必须**当场可 200**（#136）——只判 post：pre 阶段本轮平台的清单
    # 还是上一版（签名可能已过期），拿它判红会把发版本身挡死。post = publish 之后对账。
    if args.phase == "post":
        gateway = os.environ.get("HERMESLINK_GATEWAY_URL") or GATEWAY_URL_DEFAULT
        problems.extend(release_download_problems(manifests, gateway))

    # (d) 发版链 [S1] 环境面（#194）：缺依赖 SKIP（不判红），存在但不合规 FAIL。
    # 两个阶段都判：pre 拦在出包之前，post 对账；沙箱里缺依赖，两条都走 SKIP 分支。
    env_problems, env_notes = release_env_problems()
    problems.extend(env_problems)
    notes.extend(env_notes)

    for note in notes:
        print(f"  · {note}")
    for line in waived:
        print(line)
    if problems:
        for p in problems:
            print(f"  ✗ {p}")
        print(f"版本门禁：{len(problems)} 项不一致（VERSION={version} BUILD={build}）")
        return 1
    print(f"版本门禁通过：VERSION={version} BUILD={build}（android={manifests['android'] is not None}, macos={manifests['macos'] is not None}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
