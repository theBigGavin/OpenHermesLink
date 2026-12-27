#!/usr/bin/env python3
"""plugin_no_drift · 节点一律 IP 直连：任何节点的**生效网关地址**里出现 CF 隧道域名即红。

owner 硬口径（2026-11-23 原话）：
    「不允许节点走 cf 隧道，只能走 IP 直连，否则绕到海外 cf 节点，速度太慢了。」

为什么要有这条判据：这是"以后谁改回隧道会被机器当场抓住"的那台机器。节点地址不是写在
代码里的常量，而是每台机器各自的 Hermes 配置（上一版把 `wss://gateway.example.com` 当成 onboarding
默认，于是谁跑一次 `onboard-node.sh` 就把一台节点塞回了隧道）。判据只能去**读那些配置**，
不能靠人记。

生效地址的两处来源（读自 plugin/hermeslink/adapter.py `HermesLinkAdapter.__init__`，extra 优先）：
  1) `~/.hermes/config.yaml` 的 `platforms.hermeslink.extra.server`（extra wins）
  2) `~/.hermes/.env` 的 `HERMESLINK_SERVER`（Hermes 的 scoped secret，不进 os.environ）
本脚本对同一台机器两处都读，任一出现隧道域名即红（"生效"只看其中的有效值，但两处都留在
配置里迟早生效，所以都当红点）。

红点（`gateway.example.com` 出现在 server 值里）：
  * 本机 `~/.hermes/{.env,config.yaml}`
  * 远端节点（ssh 别名 m1/m4/devbox/node-3）的同两处
  * 仓库里的 onboarding 默认值：`tools/onboard-node.sh` 的 `SERVER=`（这就是"再跑一次就回隧道"的种子）
读不到的节点记 `unknown`（靶掉了 / 无 ssh），**不算红**（"查不到"≠"配错了"）；但会打印出来。

第二段（A-424，2026-11-25）：**插件版本不许漂移**。同一个"no drift"名下再守一件事 —— 节点自报的
`plugin_version` 必须等于它磁盘上那份 adapter 的哈希，且等于**已下发批次**（网关的 `plugin_expected`）。
红点：① 磁盘版本 ∉ 已下发批次（有人推了代码但没走下发流程）；② 自报 ≠ 磁盘（A-424：自报滞后，
网关还挂着上一次部署的哈希）；③ 自报 ≠ 期望（客户端据此亮「可升级」）。期望值读下发流程写的
marker（`~/.hermes/hermeslink-plugin-expected`），未记录时空串 → 不亮提示，**不算红**。
自检 E/F/G/H 是 hermetic 的：改代码→版本前进、合并不下发→期望不变、差→提示/同→静默。

用法：
    python3 tools/check_plugin_no_drift.py                 # 自检 + 扫真节点 + onboarding 默认 + 版本漂移
    python3 tools/check_plugin_no_drift.py --selftest      # 只跑自带夹具（能红能绿），不 ssh
    PLUGIN_NO_DRIFT_FIXTURE=f.tsv python3 …/check_plugin_no_drift.py   # 夹具 TSV：node<TAB>server
    PLUGIN_NO_DRIFT_NODES="m1 m4" python3 …/check_plugin_no_drift.py   # 覆盖节点别名表

退出码 = fails 数（0=全绿）。读数行：每条 `PASS/FAIL/unknown …`，末尾 `fails=N`（最后一行是总分）。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

# 隧道域名。owner 口径点名 gateway.example.com；gw.example.com 是同一个生产网关的另一张隧道证书
# （见产品仓 gw/tests/devhost.py 的 PROD_HOSTS）。再兜一层 `*.example.com` 后缀，但排除
# `*.d.example.com` 直连腿（staging.example.com 是 LE 证书的**直连** SNI，不是隧道）。
TUNNEL_HOSTS = ("gateway.example.com", "gw.example.com")
TUNNEL_SUFFIX = ".example.com"
DIRECT_LEG_SUFFIX = ".d.example.com"
# 默认节点：ssh 别名（用户/端口写在 ~/.ssh/config 里，不手拼）。可用 env 覆盖。
DEFAULT_NODES = ("m1", "m4", "devbox", "node-3")
REPO_ROOT = Path(__file__).resolve().parents[1]

_URL_RE = re.compile(r"^(?:wss?|https?)://", re.IGNORECASE)


def _host_of(value: str) -> str:
    """Host part of a wss/ws/http/https URL, lowercased. Falls back to the raw value."""
    m = re.match(r"^[a-z]+://([^/?#]+)", (value or "").strip(), re.IGNORECASE)
    hostport = m.group(1) if m else (value or "").strip()
    if "@" in hostport:                       # strip userinfo, never keep a credential in a host
        hostport = hostport.rsplit("@", 1)[-1]
    if hostport.startswith("["):              # IPv6 literal
        return hostport.split("]", 1)[0].lstrip("[").lower()
    return hostport.split(":", 1)[0].lower()


def _is_tunnel(value: str) -> bool:
    host = _host_of(value)
    if not host:
        return False
    if host in TUNNEL_HOSTS:
        return True
    if host.endswith(TUNNEL_SUFFIX) and not host.endswith(DIRECT_LEG_SUFFIX):
        return True
    return False


def _read_server_values(text: str) -> list[str]:
    """Extract gateway-address values from one node's config text.

    Covers both shapes the adapter reads:
      * `.env`     → `HERMESLINK_SERVER=<url>`
      * config.yaml → a `server:` key whose value is a URL (platforms.hermeslink.extra.server)
    """
    out: list[str] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or not stripped:
            continue
        m = re.match(r"^HERMESLINK_SERVER\s*=\s*(.+?)\s*$", stripped)
        if m:
            out.append(m.group(1).strip().strip("'\""))
            continue
        m = re.match(r"^server\s*:\s*(.+?)\s*$", stripped)
        if m:
            val = m.group(1).strip().strip("'\"")
            if _URL_RE.match(val):
                out.append(val)
    return out


def _local_config_files(hermes_home: Path) -> list[Path]:
    return [hermes_home / ".env", hermes_home / "config.yaml"]


def _eval_node(name: str, files: list[Path]) -> tuple[str, list[str]]:
    """Return (state, offending_values); state ∈ pass/fail/unknown/absent.

    files are the node's local paths (for the local host) — for remote nodes the caller passes
    the already-fetched text instead via `_eval_text`.
    """
    values: list[str] = []
    for f in files:
        try:
            values.extend(_read_server_values(f.read_text(encoding="utf-8", errors="replace")))
        except FileNotFoundError:
            continue
        except OSError:
            continue
    return _classify(values)


def _classify(values: list[str]) -> tuple[str, list[str]]:
    bad = [v for v in values if _is_tunnel(v)]
    if bad:
        return "fail", bad
    if values:
        return "pass", values
    return "absent", []


def _eval_text(text: str) -> tuple[str, list[str]]:
    return _classify(_read_server_values(text))


# ----------------------------------------------------------------- onboarding default (in-repo)

def _onboard_default() -> tuple[str, list[str]]:
    """The seed that turns a fresh node back onto the tunnel: `SERVER=` in tools/onboard-node.sh."""
    script = REPO_ROOT / "tools" / "onboard-node.sh"
    try:
        text = script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "absent", []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("SERVER="):
            # Allow ${HERMESLINK_SERVER:-<default>} and plain values.
            val = s.split("=", 1)[1]
            m = re.search(r":-\s*([^}]+)\}", val) or re.search(r"^([^}]+)$", val)
            if m:
                return _classify([m.group(1).strip().strip("'\"")])
    return "absent", []


# ----------------------------------------------------------------- remote nodes (ssh aliases)

def _ssh_text(alias: str, timeout_s: int = 12) -> str | None:
    """Read one node's config text over its ssh alias. None = unreachable (unknown, not red).

    Also emits a ``---PLUGIN---`` section with the installed adapter's hash and plugin.yaml
    version, so the version-drift pass needs no extra ssh round trip.
    """
    cmd = (
        "cat ~/.hermes/.env 2>/dev/null; echo '---CFG---'; "
        "cat ~/.hermes/config.yaml 2>/dev/null; echo '---PLUGIN---'; "
        "f=~/.hermes/plugins/hermeslink/adapter.py; "
        "if [ -f \"$f\" ]; then (sha256sum \"$f\" 2>/dev/null || shasum -a 256 \"$f\" 2>/dev/null) | cut -c1-8; "
        "grep -m1 '^version:' ~/.hermes/plugins/hermeslink/plugin.yaml 2>/dev/null; fi; true"
    )
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", alias, cmd],
            capture_output=True, text=True, timeout=timeout_s,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0 and not r.stdout.strip():
        return None
    return r.stdout


# ----------------------------------------------------------------- oracle

def scan(nodes: list[str], hermes_home: Path, fixture: Path | None, do_remote: bool) -> int:
    rows: list[tuple[str, str, str]] = []  # (name, state, detail)

    # 1) in-repo onboarding default — always available, this is the "who put the tunnel back" tripwire.
    state, vals = _onboard_default()
    rows.append(("onboard-node.sh:SERVER", state, vals[0] if vals else ""))

    # 2) local host (the gateway host is itself a node).
    state, vals = _eval_node("local", _local_config_files(hermes_home))
    rows.append(("local:~/.hermes", state, ", ".join(vals) if vals else ""))

    # 3) fixture mode: evaluate the fixture TSV instead of remote ssh.
    if fixture is not None:
        for line in fixture.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            name = parts[0].strip()
            val = parts[1].strip() if len(parts) > 1 else ""
            state, bad = _classify([val] if val else [])
            rows.append((f"fixture:{name}", state, val))
    elif do_remote:
        for alias in nodes:
            text = _ssh_text(alias)
            if text is None:
                rows.append((f"ssh:{alias}", "unknown", "ssh 不可达（靶掉了 / 无别名）"))
                continue
            state, vals = _eval_text(text)
            rows.append((f"ssh:{alias}", state, ", ".join(vals) if vals else ""))

    fails = 0
    for name, state, detail in rows:
        if state == "fail":
            fails += 1
            print(f"FAIL  {name} — 生效网关地址含隧道域名：{detail}")
        elif state == "pass":
            print(f"PASS  {name} — {detail}")
        else:
            print(f"unknown  {name} — {detail or '未配置'}")
    print(f"fails={fails}")
    return fails


# --------------------------------------------------------- version drift (A-424)

#: Where the deploy flow records the version it actually pushed. Same env override the gateway's
#: `plugin_expected.read_expected` honors, so the gate and the gateway can never disagree about
#: which file is authoritative.
EXPECTED_MARKER_ENV = "HERMESLINK_PLUGIN_EXPECTED_FILE"

_HASH8_RE = re.compile(r"^[0-9a-f]{8}$")


def _expected_marker_path() -> Path:
    explicit = os.environ.get(EXPECTED_MARKER_ENV)
    if explicit:
        return Path(explicit).expanduser()
    home = os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes")
    return Path(home).expanduser() / "hermeslink-plugin-expected"


def _expected_version() -> str:
    """The deployed-batch version the gateway will compare against, or ``""`` when unrecorded."""
    try:
        text = _expected_marker_path().read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def _parse_plugin_version(text: str) -> str | None:
    """`<version>+<hash8>` from one node's ``---PLUGIN---`` section; None when not readable."""
    if "---PLUGIN---" not in text:
        return None
    hash8, version = "", ""
    for line in text.split("---PLUGIN---", 1)[1].splitlines():
        stripped = line.strip()
        if stripped.startswith("version:"):
            version = stripped.split(":", 1)[1].strip()
        elif _HASH8_RE.match(stripped):
            hash8 = stripped
    if not hash8:
        return None
    return f"{version or 'unknown'}+{hash8}"


def _local_plugin_version(hermes_home: Path) -> str | None:
    base = hermes_home / "plugins" / "hermeslink"
    try:
        digest = hashlib.sha256((base / "adapter.py").read_bytes()).hexdigest()[:8]
    except OSError:
        return None
    version = "unknown"
    try:
        for line in (base / "plugin.yaml").read_text(encoding="utf-8").splitlines():
            if line.startswith("version:"):
                version = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return f"{version}+{digest}"


def _gateway_reported() -> dict[str, str] | None:
    """node_id -> self-reported plugin_version from the prod gateway DB; None = unreadable.

    The one authoritative place where ``self-report`` vs ``disk`` can actually be compared. Read
    via docker (the same path ``ops/plugin_sync_reload.sh`` uses); no docker / no DB is `unknown`,
    never red — "cannot read" is not "drifted".
    """
    try:
        r = subprocess.run(
            ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", "hermeslink",
             "-tAc", "select node_id, coalesce(plugin_version,'') from nodes"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    out: dict[str, str] = {}
    for line in r.stdout.splitlines():
        if "|" in line:
            node, _, ver = line.partition("|")
            out[node.strip()] = ver.strip()
    return out


def scan_versions(
    nodes: list[str],
    hermes_home: Path,
    do_remote: bool,
    *,
    fixture: list[tuple[str, str, str]] | None = None,
    reported: dict[str, str] | None = None,
    expected: str | None = None,
) -> int:
    """Compare, per node: on-disk version · self-reported version · deployed-batch expectation.

    Red when (a) a node's disk version is not the deployed batch, (b) a node's self-report does not
    match its disk (the A-424 symptom: gateway shows the previous deploy's hash), or (c) report !=
    expected — which is exactly the condition that makes the client render "可升级". An empty
    expected (nothing deployed) is never red: the client needs both sides non-blank to prompt.
    """
    if expected is None:
        expected = _expected_version()
    if reported is None:
        reported = _gateway_reported()

    def rows_():
        if fixture is not None:
            for name, disk, rep in fixture:
                yield name, disk, rep
            return
        yield "local", _local_plugin_version(hermes_home), (reported or {}).get(
            _local_node_id(hermes_home))
        if do_remote:
            for alias in nodes:
                text = _ssh_text(alias)
                disk = _parse_plugin_version(text) if text else None
                yield alias, disk, (reported or {}).get(alias)

    fails = 0
    print(f"expected(deployed): {expected or '(未记录 — 客户端不亮提示)'}")
    for name, disk, rep in rows_():
        problems = []
        if expected and disk and disk != expected:
            problems.append(f"磁盘={disk} ∉ 已下发批次")
        if disk and rep and disk != rep:
            problems.append(f"自报={rep} ≠ 磁盘={disk}(自报滞后)")
        if expected and rep and rep != expected:
            problems.append(f"自报={rep} ≠ 期望={expected}(客户端会亮「可升级」)")
        if problems:
            fails += 1
            print(f"FAIL  {name} — " + "；".join(problems))
        elif disk:
            print(f"PASS  {name} — disk={disk} report={rep or '(未上报/不可读)'}")
        else:
            print(f"unknown  {name} — 读不到插件版本（靶掉了 / 无安装副本）")
    print(f"fails={fails}")
    return fails


def _local_node_id(hermes_home: Path) -> str:
    """This host's node id, as the gateway knows it (``HERMESLINK_NODE`` or the hostname)."""
    node = (os.environ.get("HERMESLINK_NODE") or "").strip()
    if node:
        return node
    try:
        return socket.gethostname()
    except Exception:  # noqa: BLE001
        return ""


# ----------------------------------------------------------------- fixtures (能红能绿)

RED_SERVER = "wss://gateway.example.com"
GREEN_SERVER = "wss://203.0.113.10:50191"


def selftest() -> int:
    """Hermetic red/green proof — no ssh, no real config. Drives `scan()` on fixtures."""
    failures = 0

    def run_fixture(text: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as td:
            fx = Path(td) / "nodes.tsv"
            fx.write_text(text, encoding="utf-8")
            import io
            import contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = scan([], Path(td) / "no-home", fx, do_remote=False)
            return rc, buf.getvalue()

    # A. a node config that names the tunnel MUST go red.
    rc, out = run_fixture(f"red-node\t{RED_SERVER}\n")
    ok = rc > 0 and "FAIL  fixture:red-node" in out
    print(f"{'PASS' if ok else 'FAIL'}  A red fixture (tunnel) → red  (rc={rc})")
    failures += 0 if ok else 1

    # B. a node config on the direct IP MUST go green.
    rc, out = run_fixture(f"green-node\t{GREEN_SERVER}\n")
    ok = rc == 0 and "PASS  fixture:green-node" in out
    print(f"{'PASS' if ok else 'FAIL'}  B green fixture (direct IP) → green  (rc={rc})")
    failures += 0 if ok else 1

    # C. one red among greens must still be caught (no all-green masking).
    rc, out = run_fixture(f"a\t{GREEN_SERVER}\nb\t{RED_SERVER}\nc\t{GREEN_SERVER}\n")
    ok = rc == 1 and "FAIL  fixture:b" in out
    print(f"{'PASS' if ok else 'FAIL'}  C one tunnel among direct nodes → exactly 1 fail  (rc={rc})")
    failures += 0 if ok else 1

    # D. the parser must recognize both config shapes the adapter reads.
    vals = _read_server_values(f"HERMESLINK_SERVER={RED_SERVER}\n")
    ok = vals == [RED_SERVER]
    print(f"{'PASS' if ok else 'FAIL'}  D .env shape (HERMESLINK_SERVER=) parsed  ({vals})")
    failures += 0 if ok else 1
    vals = _read_server_values(f"platforms:\n  hermeslink:\n    extra:\n      server: {RED_SERVER}\n")
    ok = vals == [RED_SERVER]
    print(f"{'PASS' if ok else 'FAIL'}  D config.yaml shape (server:) parsed  ({vals})")
    failures += 0 if ok else 1

    # E. self-report freshness (A-424): the version READ must track the adapter on disk, so a
    #    deploy/reload advances the reported hash instead of being frozen at import.
    ver_mod = _load_module(REPO_ROOT / "plugin" / "hermeslink" / "version.py", "hl_version_under_test")
    exp_mod = _load_module(REPO_ROOT / "gw" / "hermeslink_gateway" / "plugin_expected.py",
                           "hl_expected_under_test")
    if ver_mod is None or exp_mod is None:
        print("FAIL  E/F modules — 找不到 version.py / plugin_expected.py（判据本体缺失）")
        failures += 1
    else:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "hermeslink"
            pdir.mkdir()
            (pdir / "plugin.yaml").write_text("version: 0.7.0\n", encoding="utf-8")
            (pdir / "adapter.py").write_text("x = 1\n", encoding="utf-8")
            v1 = ver_mod.plugin_version(pdir)
            (pdir / "adapter.py").write_text("x = 2\n", encoding="utf-8")
            v2 = ver_mod.plugin_version(pdir)
            want1 = "0.7.0+" + hashlib.sha256(b"x = 1\n").hexdigest()[:8]
            want2 = "0.7.0+" + hashlib.sha256(b"x = 2\n").hexdigest()[:8]
            ok = v1 == want1 and v2 == want2 and v1 != v2
            print(f"{'PASS' if ok else 'FAIL'}  E rewrite adapter.py → version advances"
                  f"  ({v1} -> {v2})")
            failures += 0 if ok else 1

        # F. expected is the DEPLOYED batch, not the live repo (A-424): a lane merge that changes
        #    the repo adapter must not move the expectation.
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "expected"
            marker.write_text("0.7.0+deadbeef\n", encoding="utf-8")
            repo_adapter = Path(td) / "repo_adapter.py"
            repo_adapter.write_text("shipped = 1\n", encoding="utf-8")
            e1 = exp_mod.read_expected(marker)
            repo_adapter.write_text("unshipped_lane_merge = 2\n", encoding="utf-8")
            e2 = exp_mod.read_expected(marker)
            ok = e1 == e2 == "0.7.0+deadbeef"
            print(f"{'PASS' if ok else 'FAIL'}  F repo merge without deploy → expected unchanged"
                  f"  ({e1} -> {e2})")
            failures += 0 if ok else 1

    # G. the client's "可升级" rule (plugin != expected, both non-blank) must be silent when equal
    #    or when nothing was ever deployed.
    def _behind(plugin: str, expected: str) -> bool:
        return bool(plugin) and bool(expected) and plugin != expected

    ok = (_behind("0.7.0+aaaaaaaa", "0.7.0+bbbbbbbb")
          and not _behind("0.7.0+aaaaaaaa", "0.7.0+aaaaaaaa")
          and not _behind("0.7.0+aaaaaaaa", ""))
    print(f"{'PASS' if ok else 'FAIL'}  G drift-vs-prompt rule (差→提示 / 同→静默 / 未下发→静默)")
    failures += 0 if ok else 1

    # H. the gateway's provider must read the deployed marker, not hash the live repo (A-424).
    #    Source-level tripwire: catches a revert to `sha256(<repo>/plugin/hermeslink/adapter.py)`,
    #    which no fixture can observe because it depends on the running gateway's cwd.
    src = _function_source(REPO_ROOT / "gw" / "hermeslink_gateway" / "app.py",
                           "_expected_plugin_version")
    ok = src is not None and "read_expected" in src and "adapter.py" not in src
    print(f"{'PASS' if ok else 'FAIL'}  H gateway expected reads marker, not the repo adapter")
    failures += 0 if ok else 1

    print(f"\nselftest fails={failures}")
    return failures


def _function_source(path: Path, name: str) -> str | None:
    """The source text of one function, via AST (whitespace/comment-insensitive scan)."""
    try:
        import ast
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(path.read_text(encoding="utf-8"), node)
    return None


def _load_module(path: Path, name: str):
    """Load a standalone stdlib-only module by file path (for the hermetic checks)."""
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true", help="只跑自带夹具（能红能绿）")
    ap.add_argument("--hermes-home", default=os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
    ap.add_argument("--no-remote", action="store_true", help="跳过 ssh 节点（沙箱/无别名）")
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    nodes = [n for n in (os.environ.get("PLUGIN_NO_DRIFT_NODES") or " ".join(DEFAULT_NODES)).split() if n]
    fixture_env = os.environ.get("PLUGIN_NO_DRIFT_FIXTURE", "").strip()
    fixture = Path(fixture_env) if fixture_env else None
    do_remote = not a.no_remote and fixture is None

    # Hermetic checks first: the gate must be able to go red/green even where ssh/docker are
    # unavailable (lane sandbox). Then the live passes. The single closing `fails=` is the total,
    # which is what the gate shell (`ops/checks/plugin_no_drift.sh`) greps.
    fails = selftest()
    try:
        fails += scan(nodes, Path(a.hermes_home), fixture, do_remote=do_remote)
    except Exception as exc:  # noqa: BLE001 - a broken live pass is red, not a traceback
        print(f"FAIL  scan — {type(exc).__name__}: {exc}")
        fails += 1
    try:
        fails += scan_versions(nodes, Path(a.hermes_home), do_remote=do_remote)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL  scan_versions — {type(exc).__name__}: {exc}")
        fails += 1
    print(f"fails={fails}")
    return fails


if __name__ == "__main__":
    sys.exit(main())
