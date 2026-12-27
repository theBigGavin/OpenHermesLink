#!/usr/bin/env python3
"""plugin_drift_all —— 各节点**磁盘**插件与仓是否一致的判据本体（产品仓侧 · M-1074）。

gate: plugin_drift_all  ·  lane: gw-plugin

为什么有它（gate 口径）：patrol 的「插件无漂移」断言比的是**每台节点磁盘上的整目录插件指纹**
与**仓**（plugin/hermeslink）的指纹（tools/plugin_dir_fingerprint.sh，M-449 后按整目录，
不再只看 adapter.py）。有任一可达节点与仓不一致即红；不可达记 unknown，不算红。
口径的唯一实现是 `tools/check_plugin_drift_all.sh` —— 本文件**不重写**它，只做两件事：

  * 默认（无参）：把本次运行**委托**给那份 bash 本体（同一把尺子，不改判据口径）；
  * `--selftest`：hermetic 夹具（用假 `ssh` 顶替 m1/m4/devbox/node-3），断言本体**能红能绿**：
      - 节点报仓的指纹      → 逐台 `ok`、exit 0；
      - 节点报别的指纹      → `DRIFT`、exit 1；
      - 节点不可达          → 记 `unreachable`、**不算红**（exit 0）；
      - 一台漂移 + 其余掉线 → `DRIFT` + `unreachable` 并存、exit 1。
    这是 R3（门禁必须能红）对**本** gate 的自证：本体若哪天不再读「被测树的指纹」
    （写死路径 / 丢掉整目录比对），「红」那一路先在这里失败。

被测树：WT（手工覆盖）> PROD_REPO > HL_RUN_ROOT（hlopd 落账 run 的被测树）> 主仓默认。

    python3 gw/tests/plugin_drift_all.py --selftest    # hermetic，能红能绿（stdlib-only）
    python3 gw/tests/plugin_drift_all.py               # 委托 bash 本体（live，走 ssh 别名）
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def repo_root() -> Path:
    # gw/tests/plugin_drift_all.py → 仓根
    return Path(__file__).resolve().parents[2]


def resolve_tree() -> Path:
    for key in ("WT", "PROD_REPO", "HL_RUN_ROOT"):
        val = os.environ.get(key)
        if val:
            return Path(val)
    return Path.home() / "hermes_space" / "hermeslink"


def _run(cmd: list[str], *, env=None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def _fp(fp_script: Path, d: Path) -> str:
    return _run(["bash", str(fp_script), str(d)]).stdout.strip()


def _ver(fp_script: Path, d: Path) -> str:
    return _run(["bash", str(fp_script), "--version", str(d)]).stdout.strip()


def _write_shim(shim_dir: Path, per_host: dict[str, str | None]) -> None:
    """写一个假 `ssh`：先吞掉 stdin（本体把指纹脚本喂进来），再按 host 参数回读数。

    per_host 的值 = 该节点要报的 "<fp> <ver>"；None = 模拟不可达（无输出、exit 1）。
    """
    lines = ["#!/usr/bin/env bash", "cat >/dev/null 2>&1", 'for a in "$@"; do']
    for host, val in per_host.items():
        if val is None:
            lines.append(f"  if [ \"$a\" = {host!r} ]; then exit 1; fi")
        else:
            lines.append(f"  if [ \"$a\" = {host!r} ]; then printf '%s\\n' {val!r}; exit 0; fi")
    lines += ["done", "exit 1", ""]
    shim = shim_dir / "ssh"
    shim.write_text("\n".join(lines))
    shim.chmod(0o755)


def _body(body: Path, tree: Path, shim_dir: Path, home: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PATH"] = f"{shim_dir}{os.pathsep}{env.get('PATH', '')}"
    env["HOME"] = str(home)  # 空的 HOME ⇒ 本机安装副本不存在，记 unknown
    return _run(["bash", str(body)], env=env)


def selftest() -> int:
    root = repo_root()
    fp_script = root / "tools" / "plugin_dir_fingerprint.sh"
    body = root / "tools" / "check_plugin_drift_all.sh"
    if not fp_script.is_file() or not body.is_file():
        print(f"FAIL  body_present — 缺 {fp_script} 或 {body}")
        print("0/1 passed")
        return 1

    want = _fp(fp_script, root / "plugin" / "hermeslink")
    want_ver = _ver(fp_script, root / "plugin" / "hermeslink")
    bogus = "deadbeef0000"
    nodes = ("m1", "m4", "devbox", "node-3")

    passed = 0
    failed = 0

    def check(name: str, cond: bool, detail: str) -> None:
        nonlocal passed, failed
        if cond:
            print(f"PASS  {name} — {detail}")
            passed += 1
        else:
            print(f"FAIL  {name} — {detail}")
            failed += 1

    def scenario(per_host: dict[str, str | None]):
        with tempfile.TemporaryDirectory() as tmp:
            tmpd = Path(tmp)
            shim_dir = tmpd / "bin"
            shim_dir.mkdir()
            home = tmpd / "home"
            home.mkdir()
            _write_shim(shim_dir, per_host)
            return _body(body, root, shim_dir, home)

    # 0. 前置：仓指纹必须真算得出来（否则下面所有比对都没意义）。
    check("repo_fingerprint", bool(want) and want != "missing",
          f"repo fp={want} ver={want_ver}")

    # 1. 绿：四台都报仓的指纹 → 逐台 ok、exit 0、无 DRIFT。
    r = scenario({h: f"{want} {want_ver}" for h in nodes})
    n_ok = sum(1 for ln in r.stdout.splitlines() if ln.rstrip().endswith(" ok"))
    check("all_match_green", r.returncode == 0 and "DRIFT" not in r.stdout and n_ok == len(nodes),
          f"rc={r.returncode} ok_lines={n_ok}/{len(nodes)} has_drift={'DRIFT' in r.stdout}")

    # 2. 红：四台都报别的指纹 → DRIFT、exit 1。
    r = scenario({h: f"{bogus} {want_ver}" for h in nodes})
    n_drift = sum(1 for ln in r.stdout.splitlines() if "DRIFT" in ln)
    check("all_drift_red", r.returncode == 1 and n_drift == len(nodes),
          f"rc={r.returncode} drift_lines={n_drift}/{len(nodes)}")

    # 3. 不可达不算红：四台掉线 → unreachable、exit 0、无 DRIFT。
    r = scenario({h: None for h in nodes})
    n_unreach = sum(1 for ln in r.stdout.splitlines() if "unreachable" in ln)
    check("unreachable_not_red", r.returncode == 0 and "DRIFT" not in r.stdout
          and n_unreach == len(nodes),
          f"rc={r.returncode} unreachable_lines={n_unreach}/{len(nodes)}")

    # 4. 混合：一台漂移 + 其余掉线 → DRIFT 与 unreachable 并存、exit 1。
    r = scenario({"m1": f"{bogus} {want_ver}", "m4": None, "devbox": None, "node-3": None})
    check("mixed_drift_and_unreachable", r.returncode == 1
          and "DRIFT" in r.stdout and "unreachable" in r.stdout,
          f"rc={r.returncode} has_drift={'DRIFT' in r.stdout} "
          f"has_unreachable={'unreachable' in r.stdout}")

    print(f"\n{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    tree = resolve_tree()
    body = tree / "tools" / "check_plugin_drift_all.sh"
    if not body.is_file():
        print(f"FAIL  script_present — 被测树里没有 {body}（WT={tree}）")
        print("fails=1")
        return 1
    os.chdir(tree)
    os.execvp("bash", ["bash", str(body)])  # 口径唯一在 bash 本体，不重写
    return 0  # NOTREACHED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
