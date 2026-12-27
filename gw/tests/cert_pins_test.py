#!/usr/bin/env python
"""Every certificate the deployment serves must be published as a pin (M-433).

Why this gate exists (2026-11-25 incident): a single ``:50191`` port serves three leaves by SNI —
``cert.pem`` (IP endpoints), ``le.pem`` (gw.example.com) and ``d-wild.pem`` (*.d.example.com) —
but the gateway config only knew the first two. ``d-wild`` was therefore never in
``/api/v1/endpoints``'s ``cert_pins``, and **every** mini app failed the client's challenge with
"A TLS error caused the secure connection to fail". The four miniapp gates in the roster at the
time (mapping/forwarding/port/end-to-end) were all green because none of them look at the
certificate: reachable != trusted.

The clients already accept a SET (macOS ``CertPin.matches`` over ``allPins``, Android
``PinOnlyTrustManager`` matching ANY pin). The gateway was the half that stopped at two, so the
fix is here: ``HERMESLINK_TLS_CERT`` + ``HERMESLINK_TLS_CERT_ALT`` + ``HERMESLINK_TLS_CERTS``
(comma list) + ``HERMESLINK_TLS_PINS`` (explicit escape hatch) all feed ``cert_pins``.

This gate is hermetic: it mints throwaway self-signed certs into a temp dir, builds the product
``Settings`` from a throwaway env file (no gateway process, no Postgres) and asserts the published
set. It can go red and green — a leaf whose fingerprint is not configured reads as "host not
trusted", which is the same predicate ``ops/checks/miniapp_hosts_trusted.sh`` applies in the field.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/cert_pins_test.py
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway import Gateway, Settings  # noqa: E402
from hermeslink_gateway.config import _leaf_pin  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def make_cert(folder: Path, name: str, cn: str, san: str) -> Path:
    """A throwaway self-signed leaf. Public material only; safe to print its fingerprint."""
    key = folder / f"{name}.key"
    crt = folder / f"{name}.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
         "-keyout", str(key), "-out", str(crt), "-subj", f"/CN={cn}",
         "-addext", f"subjectAltName={san}"],
        check=True, capture_output=True,
    )
    return crt


def build_settings(env_text: str) -> Settings:
    """Settings from a throwaway env file, with ambient HERMESLINK_TLS_* kept out of the way.

    ``Settings`` lets process env win over the file (a one-off override must not be forgotten on
    disk), so a developer shell that exports HERMESLINK_TLS_CERT would otherwise poison the case.
    """
    folder = Path(tempfile.mkdtemp(prefix="hl-certpins-"))
    env_file = folder / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://cert-pins-selftest/local\n" + env_text)
    return Settings(env_file=env_file)


def host_trusted(leaf: str, published: list[str]) -> bool:
    """The field predicate (ops/checks/miniapp_hosts_trusted.sh): a leaf is trusted iff the
    gateway published its fingerprint. This is what the client's challenge callback checks."""
    return leaf in published


class _FakeStore:
    async def touch_legacy_device(self, *_a, **_k) -> None:
        return None


class _FakeRequest:
    def __init__(self, token: str) -> None:
        self.headers = {"Authorization": f"Bearer {token}"}
        self.remote = "cert-pins-selftest"
        self.query: dict = {}


async def endpoints_pins(settings: Settings) -> list[str]:
    """The pins the API actually hands out, via the real handler (not a re-implementation)."""
    g = Gateway.__new__(Gateway)  # bind the handler to our Settings/store without booting the app
    g.settings = settings
    g.store = _FakeStore()
    resp = await g.handle_endpoints(_FakeRequest(settings.app_token))
    return list(json.loads(resp.text).get("cert_pins") or [])


def main() -> int:
    saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("HERMESLINK_TLS_")}
    try:
        folder = Path(tempfile.mkdtemp(prefix="hl-certpins-certs-"))
        c_ip = make_cert(folder, "cert", "hermeslink-gw", "IP:127.0.0.1")
        c_le = make_cert(folder, "le", "gw.example.com", "DNS:gw.example.com")
        c_d = make_cert(folder, "d-wild", "HermesLink App CA", "DNS:*.d.example.com")
        c_extra = make_cert(folder, "extra", "extra.example", "DNS:extra.example")
        p_ip, p_le, p_d, p_extra = (_leaf_pin(str(c)) for c in (c_ip, c_le, c_d, c_extra))

        # 1. The regression itself: three served certs -> three pins, in order, primary stays single.
        s = build_settings(
            f"HERMESLINK_TLS_CERT={c_ip}\n"
            f"HERMESLINK_TLS_CERT_ALT={c_le}\n"
            f"HERMESLINK_TLS_CERTS={c_d}\n"
        )
        check("three served certs publish three pins", s.cert_pins == [p_ip, p_le, p_d],
              f"pins={len(s.cert_pins)}")
        check("primary cert keeps the single-value cert_pin (old clients)",
              s.cert_pin == p_ip, f"pin={s.cert_pin[:16]}…")
        check("the *.d leaf (the one that was missing) is published",
              p_d in s.cert_pins, f"d-wild pin={p_d[:16]}…")

        # 2. N>3 works too — the list is not capped at two.
        s4 = build_settings(
            f"HERMESLINK_TLS_CERT={c_ip}\n"
            f"HERMESLINK_TLS_CERT_ALT={c_le}\n"
            f"HERMESLINK_TLS_CERTS={c_d},{c_extra}\n"
        )
        check("the cert list is not capped (N=4)", s4.cert_pins == [p_ip, p_le, p_d, p_extra],
              f"pins={len(s4.cert_pins)}")

        # 3. Dedup and a missing/unreadable path must not create duplicates or crash.
        s_dup = build_settings(
            f"HERMESLINK_TLS_CERT={c_ip}\n"
            f"HERMESLINK_TLS_CERT_ALT={c_ip}\n"
            f"HERMESLINK_TLS_CERTS={c_ip},{folder / 'does-not-exist.pem'}\n"
        )
        check("same cert listed many times collapses to one pin (missing path skipped)",
              s_dup.cert_pins == [p_ip], f"pins={len(s_dup.cert_pins)}")

        # 4. Escape hatch for a leaf this process cannot read (root-owned nginx cert).
        s_pin = build_settings(
            f"HERMESLINK_TLS_CERT={c_ip}\n"
            f"HERMESLINK_TLS_PINS={p_le}\n"
        )
        check("explicit HERMESLINK_TLS_PINS is published and deduped", s_pin.cert_pins == [p_ip, p_le],
              f"pins={len(s_pin.cert_pins)}")

        # 5. The published set is what the API serves (the real handler, not a copy).
        api = asyncio.run(endpoints_pins(s))
        check("/api/v1/endpoints serves the full set", api == [p_ip, p_le, p_d],
              f"api_pins={len(api)}")

        # 6. Red -> green, the exact field predicate. d-wild served but not released = red; once
        #    the gateway knows it = green. This is what the miniapp gate must be able to see.
        red = build_settings(f"HERMESLINK_TLS_CERT={c_ip}\nHERMESLINK_TLS_CERT_ALT={c_le}\n")
        check("RED: a served leaf that is not published reads as untrusted",
              host_trusted(p_d, red.cert_pins) is False, "d-wild not in pins -> client rejects")
        check("GREEN: the same leaf is trusted once the gateway publishes it",
              host_trusted(p_d, s.cert_pins) is True, "d-wild in pins -> client accepts")
    finally:
        os.environ.update(saved)

    passed = sum(results)
    failed = len(results) - passed
    print(f"PASS count: {passed}, FAIL count: {failed}", flush=True)
    # 账本口径：hlopd 按门禁输出里的 `fails=N` 行判红/绿（ops/checks/cert_pins_test.sh 转发壳）。
    print(f"fails={failed}", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # a crash must read as a failure, not as "nothing failed"
        import traceback

        traceback.print_exc()
        check("gate crashed", False, f"{type(exc).__name__}: {exc}")
        sys.exit(1)
