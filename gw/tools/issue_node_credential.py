#!/usr/bin/env python3
"""Issue per-node credentials and print what each node's config needs.

    .venv/bin/python gw/tools/issue_node_credential.py node-1 devbox m1 m4 node-3
    .venv/bin/python gw/tools/issue_node_credential.py --list
    .venv/bin/python gw/tools/issue_node_credential.py --revoke m4

The secret is printed once — the gateway keeps only its hash. Rotating is the same call as issuing.

Rollout order (do not restart a node before its file is in place):

  1. issue for one node, write the credential into that node's env file, restart THAT node only
  2. confirm the node re-links (the gateway logs "node <id> linked", and nodes.agent_version fills)
  3. repeat for the rest — the shared token keeps working the whole time
  4. only when every node carries its own: HERMESLINK_NODE_TOKEN_STRICT=1 on the gateway

Rollback at any point: leave the strict flag at 0 (shared token still valid), or re-issue.
Revoking one node does not touch the others — that is the whole point.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.environ.get("HERMESLINK_GW_BASE", "https://127.0.0.1:50191")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw.env")
OUT = Path("/home/user/hermes_space/hermeslink-node-credentials.json")


def token() -> str:
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit("no app token in " + str(ENV_FILE))


def call(method: str, path: str, body: dict | None = None) -> dict:
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
        return json.loads(r.read() or b"{}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("nodes", nargs="*", help="node ids to issue (rotate = issue again)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--revoke", metavar="NODE")
    args = ap.parse_args()

    if args.list:
        for row in call("GET", "/api/v1/nodes/credentials").get("credentials", []):
            state = "revoked" if row["revoked"] else "active"
            print(f"{row['node_id']:14} {state:8} since {row['created_at']}")
        return 0

    if args.revoke:
        print(call("POST", "/api/v1/nodes/credential/revoke", {"node_id": args.revoke}))
        return 0

    if not args.nodes:
        ap.print_help()
        return 2

    issued: dict[str, str] = {}
    if OUT.exists():
        issued = json.loads(OUT.read_text())  # keep earlier ones so one run does not lose the rest
    for node in args.nodes:
        cred = call("POST", "/api/v1/nodes/credential", {"node_id": node})["credential"]
        issued[node] = cred
        print(f"{node:14} HERMESLINK_NODE_CREDENTIAL={cred}")

    OUT.write_text(json.dumps(issued, indent=2) + "\n")
    OUT.chmod(stat.S_IRUSR | stat.S_IWUSR)
    print(f"\nwritten to {OUT} (0600). Secrets are shown once; the gateway stores only hashes.")
    print("Next: put each node's line into that node's env file, then restart THAT node.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
