#!/usr/bin/env python3
"""每个 Hermes 节点怎么连 —— 只读本机配置，不猜。

为什么要有它：这 5 台机器的管理方式**不一样**（一台本机、四台走 frp 的 stcp visitor，
其中 m1 另有 Tailscale 备用），靠记忆去连就会反复搞错：SSH 直连 Tailscale 的 22 被拒、
换个用户名再试、最后得出"连不上"的错误结论。机器能回答的事不要让记忆回答。

配置（真实值，不进 git）：

    ~/.hermes_space/node-access.json      # 可用 HERMESLINK_NODE_ACCESS 覆盖
    仓库里只有 docs/node-access.sample.json

用法：

    tools/nodes.py list                 # 节点 / 类型 / 用户 / 连接方式
    tools/nodes.py host devbox            # 该节点该用的 ssh 目标，如 gavin@127.0.0.1 -p 6012
    tools/nodes.py ssh devbox 'uname -a'  # 直接执行一条命令（未给命令则开交互）
    tools/nodes.py check                # 逐个真连一次，打印 hostname
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

DEFAULT = Path.home() / ".hermes_space/node-access.json"


def load() -> dict:
    path = Path(os.environ.get("HERMESLINK_NODE_ACCESS") or DEFAULT)
    if not path.exists():
        sys.exit(f"!! no node-access config at {path} (see docs/node-access.sample.json)")
    with path.open() as fh:
        cfg = json.load(fh)
    nodes = {n["node"]: n for n in cfg.get("hermes-nodes", [])}
    if not nodes:
        sys.exit(f"!! {path} has no hermes-nodes")
    return nodes


def target(node: dict) -> tuple[str, int | None]:
    """(host, port) 或抛 SystemExit 说清为什么连不了。"""
    if node.get("connecttype") == "local" or node.get("type") == "local":
        return node.get("hostname") or "127.0.0.1", None
    frp = node.get("frp") or {}
    if frp.get("host") and frp.get("port"):
        return frp["host"], int(frp["port"])
    alt = node.get("alt") or {}
    if alt.get("host"):
        return alt["host"], None
    sys.exit(f"!! {node['node']}: no frp visitor and no alt route in the config")


def ssh_argv(node: dict, command: str | None) -> list[str]:
    host, port = target(node)
    argv = ["ssh", "-o", "BatchMode=yes" if command else "BatchMode=no",
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=30"]
    if port:
        argv += ["-p", str(port)]
    argv.append(f"{node['sshuser']}@{host}")
    if command:
        argv.append(command)
    return argv


def main(argv: list[str]) -> int:
    nodes = load()
    cmd = argv[0] if argv else "list"

    if cmd == "list":
        print(f"{'node':<12}{'type':<8}{'user':<9}{'connect':<10}route")
        for n in nodes.values():
            host, port = (None, None)
            try:
                host, port = target(n)
            except SystemExit:
                pass
            route = "local" if not port else f"frp {host}:{port}"
            print(f"{n['node']:<12}{n.get('type',''):<8}{n.get('sshuser',''):<9}"
                  f"{n.get('connecttype',''):<10}{route}")
        return 0

    if cmd in ("host", "ssh", "check"):
        if cmd == "check":
            bad = 0
            for name, n in nodes.items():
                if n.get("type") == "local":
                    argv_ = ["bash", "-lc", "hostname; whoami"]
                else:
                    argv_ = ssh_argv(n, "hostname; whoami")
                p = subprocess.run(argv_, capture_output=True, text=True, timeout=40)
                out = (p.stdout or p.stderr).strip().replace("\n", " / ")
                ok = p.returncode == 0
                bad += 0 if ok else 1
                print(f"{'ok ' if ok else 'FAIL'} {name:<12} {out[:90]}")
            return 1 if bad else 0

        if len(argv) < 2 or argv[1] not in nodes:
            sys.exit(f"usage: nodes.py {cmd} <node> [command]  (have: {', '.join(nodes)})")
        n = nodes[argv[1]]
        if cmd == "host":
            host, port = target(n)
            print(f"{n['sshuser']}@{host}" + (f" -p {port}" if port else ""))
            return 0
        command = " ".join(argv[2:]) or None
        if n.get("type") == "local":
            return subprocess.call(["bash", "-lc", command or "exec bash"])
        return subprocess.call(ssh_argv(n, command))

    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
