#!/usr/bin/env python
"""What a gateway advertises as its own direct endpoints — and whether it is telling the truth.

The client's endpoint policy probes every advertised address and takes the fastest, so a gateway
that advertises an address it does not own silently moves every paired phone onto *another*
gateway. That is not hypothetical: on 2026-11-04 staging was created by copying the production env
file, kept `HERMESLINK_DIRECT_URLS` pointing at production, and the ZTE paired to staging then
dialled `https://203.0.113.10:50191` (production) with its brand-new staging credential. Redeem
returned 200 and every log line looked fine.

The rule is derivable from configuration, which is why it can be a gate:

  * `DIRECT_PORT=0` means "this instance does not listen for direct connections", so its advertised
    direct list must be empty. A non-empty list there can only be someone else's addresses.
  * any advertised address must answer `/healthz` — otherwise every client spends a probe round
    discovering that, and a fast-but-dead entry can still win an unlucky race.
  * the list served over the public URL must be the list served locally, or the tunnel points at a
    different instance and no amount of client-side logic can reconcile it.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/gw_endpoint_advertise_test.py

Read-only: it mints nothing, writes nothing, and can be re-run at any time.
"""

from __future__ import annotations

import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def get_json(url: str, token: str, timeout: int = 15) -> tuple[int, dict | None, str]:
    # A default `Python-urllib/3.x` UA is answered with 403 by the edge in front of the public URL
    # (measured 2026-11-04), which reads as "the tunnel points at a broken instance". The app sends
    # a real UA, so the gate should look like a client rather than like a script.
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "User-Agent": "HermesLinkGate/1.0 (+gate)",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read()), ""
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return 0, None, f"{type(exc).__name__}: {exc}"


def healthz(url: str) -> str:
    """'ok' when the address answers, otherwise the reason. Certificate is not verified here:
    the point is reachability, and the pin is the client's job."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/healthz", timeout=12, context=ctx) as resp:
            return "ok" if resp.status == 200 else f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return f"{type(exc).__name__}: {exc}"


def main() -> int:
    cfg = env()
    token = cfg.get("HERMESLINK_APP_TOKEN", "")
    port = cfg.get("HERMESLINK_GW_PORT", "9890")
    public = (cfg.get("HERMESLINK_PUBLIC_URL") or "").rstrip("/")
    direct_port = cfg.get("HERMESLINK_DIRECT_PORT", "").strip()
    local = f"http://127.0.0.1:{port}"

    code, body, err = get_json(f"{local}/api/v1/endpoints", token)
    check("/api/v1/endpoints answers locally", code == 200 and body is not None,
          f"{local} → {code or err}")
    if body is None:
        print(f"PASS count: 0, FAIL count: {len(results)}", flush=True)
        return 1

    direct = [str(u).strip().rstrip("/") for u in (body.get("direct") or [])]
    check("response carries a direct list (contract)", "direct" in body, f"direct={direct}")

    if direct_port == "0":
        # The whole point: an instance that listens for nothing must advertise nothing.
        check("DIRECT_PORT=0 therefore nothing is advertised", direct == [],
              f"advertised {direct} while not listening" if direct else "[]")
    elif direct:
        dead = {u: healthz(u) for u in direct if healthz(u) != "ok"}
        check("every advertised direct address answers /healthz", not dead,
              f"dead: {dead}" if dead else f"{len(direct)} address(es)")

    if public:
        pcode, pbody, perr = get_json(f"{public}/api/v1/endpoints", token)
        check("the public URL serves the same instance",
              pcode == 200 and pbody is not None and pbody.get("cert_pin") == body.get("cert_pin"),
              f"{public} → {pcode or perr}")
        if pbody is not None:
            pdirect = [str(u).strip().rstrip("/") for u in (pbody.get("direct") or [])]
            check("…with the same direct list", pdirect == direct, f"public={pdirect} local={direct}")

    passed = sum(results)
    print(f"PASS count: {passed}, FAIL count: {len(results) - passed}", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # a crash must read as a failure, not as "nothing failed"
        import traceback
        traceback.print_exc()
        check("gate crashed", False, f"{type(exc).__name__}: {exc}")
        sys.exit(1)
