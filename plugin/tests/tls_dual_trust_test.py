#!/usr/bin/env python3
"""TLS dual-trust gate for story T-3: ``HERMESLINK_CA_FILE`` must not replace system roots.

The gateway is reached over two hosts at once:

* the tunnel ``wss://gateway.example.com`` — public CA;
* the direct endpoint ``https://<public-ip>:50191`` — self-signed CA.

``ssl.create_default_context(cafile=ca)`` *replaces* the trust store with ``ca``, so a node
configured for the direct path lost the tunnel (observed as ``connect timed out after 30s``,
not a cert error). ``_ssl_context()`` must build the default store and then *append* the CA.

No Hermes core needed (``gateway.*`` is stubbed); stdlib + ``openssl`` only:

    python3 plugin/tests/tls_dual_trust_test.py

Exit code = number of failed assertions.
"""

from __future__ import annotations

import importlib.util
import os
import ssl
import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = ROOT / "plugin"
sys.path.insert(0, str(PLUGIN_ROOT))


def _install_gateway_stubs() -> None:
    if importlib.util.find_spec("gateway") is not None:
        return

    gateway = types.ModuleType("gateway")
    gateway.__path__ = []
    platforms = types.ModuleType("gateway.platforms")
    platforms.__path__ = []
    config = types.ModuleType("gateway.config")
    base = types.ModuleType("gateway.platforms.base")
    event = types.ModuleType("gateway.platforms.event")

    class Platform(str):
        pass

    class PlatformConfig:
        def __init__(self, extra=None, **kwargs):
            self.extra = dict(extra or {})
            for key, value in kwargs.items():
                setattr(self, key, value)

    class SendResult:
        def __init__(self, success=False, error=None, message_id=None, retryable=False, seq=None):
            self.success = success
            self.error = error
            self.message_id = message_id
            self.retryable = retryable
            self.seq = seq

    class BasePlatformAdapter:
        SUPPORTS_MESSAGE_EDITING = True

        def __init__(self, config=None, platform=None):
            self.config = config
            self.platform = platform

    class ExecApprovalPrompt:
        pass

    class MessageEvent:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class MessageType:
        TEXT = "text"
        PHOTO = "photo"
        DOCUMENT = "document"

    config.Platform = Platform
    config.PlatformConfig = PlatformConfig
    base.BasePlatformAdapter = BasePlatformAdapter
    base.ExecApprovalPrompt = ExecApprovalPrompt
    base.SendResult = SendResult
    event.MessageEvent = MessageEvent
    event.MessageType = MessageType

    sys.modules.update({
        "gateway": gateway,
        "gateway.platforms": platforms,
        "gateway.config": config,
        "gateway.platforms.base": base,
        "gateway.platforms.event": event,
    })


_install_gateway_stubs()
from hermeslink import adapter as adapter_mod  # noqa: E402

RESULTS: list = []
SYSTEM_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
)


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def _system_bundle() -> str:
    for candidate in SYSTEM_BUNDLES:
        if Path(candidate).is_file():
            return candidate
    try:
        import certifi  # optional
        return certifi.where()
    except Exception:
        return ""


def _make_self_signed(tmp: Path) -> Path:
    cert = tmp / "self-signed.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(tmp / "self-signed.key"), "-out", str(cert), "-days", "1",
            "-subj", "/CN=hermeslink-test-ca",
            "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
        ],
        check=True, capture_output=True,
    )
    return cert


def _harvest(ctx: ssl.SSLContext) -> set:
    return set(ctx.get_ca_certs(binary_form=True))


def _with_env(name: str, value: str):
    previous = os.environ.get(name)

    class _Restore:
        def __enter__(self):
            os.environ[name] = value
            return self

        def __exit__(self, *exc):
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous
            return False

    return _Restore()


def main() -> int:
    bundle = _system_bundle()

    with tempfile.TemporaryDirectory() as td:
        cert = _make_self_signed(Path(td))

        # Pin the system trust bundle so the baseline is deterministic across hosts where the
        # interpreter does not auto-discover /etc/ssl (seen: create_default_context() -> 0 CAs).
        ctx_env = _with_env("SSL_CERT_FILE", bundle) if bundle else None
        if ctx_env:
            ctx_env.__enter__()
        try:
            default_ders = _harvest(ssl.create_default_context())
            selfonly_ctx = ssl.create_default_context(cafile=str(cert))
            selfonly_ders = _harvest(selfonly_ctx)

            check("baseline: self-signed-only store has exactly 1 CA",
                  len(selfonly_ders) == 1, f"{len(selfonly_ders)} certs")
            check("baseline: system trust store has many CAs",
                  len(default_ders) > 1, f"{len(default_ders)} certs")

            with _with_env("HERMESLINK_CA_FILE", str(cert)):
                fixed = adapter_mod._ssl_context()

            check("_ssl_context() returns a context when CA is configured", fixed is not None)
            if fixed is None:
                return sum(1 for r in RESULTS if not r)

            fixed_ders = _harvest(fixed)
            check("fixed store is larger than self-signed-only store",
                  len(fixed_ders) > len(selfonly_ders),
                  f"{len(fixed_ders)} > {len(selfonly_ders)}")
            check("fixed store contains the configured self-signed CA",
                  selfonly_ders <= fixed_ders)
            check("fixed store still contains every system root",
                  default_ders <= fixed_ders,
                  f"missing {len(default_ders - fixed_ders)}")
            check("fixed store == system roots + the extra CA",
                  len(fixed_ders) == len(default_ders) + len(selfonly_ders - default_ders),
                  f"{len(fixed_ders)} vs {len(default_ders)}+{len(selfonly_ders - default_ders)}")
            check("verification is still on (CERT_REQUIRED + hostname check)",
                  fixed.verify_mode == ssl.CERT_REQUIRED and fixed.check_hostname)

            # Red control: the old implementation drops the system roots, so the tunnel host
            # (public CA) can no longer verify — this is the exact bug being fixed.
            old_ders = _harvest(ssl.create_default_context(cafile=str(cert)))
            check("RED: old create_default_context(cafile=ca) drops system roots",
                  not default_ders <= old_ders,
                  f"kept {len(default_ders & old_ders)}/{len(default_ders)} roots")
            check("RED: old store has fewer CAs than the fixed store",
                  len(old_ders) < len(fixed_ders),
                  f"{len(old_ders)} < {len(fixed_ders)}")
        finally:
            if ctx_env:
                ctx_env.__exit__(None, None, None)

    failed = sum(1 for r in RESULTS if not r)
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return failed


if __name__ == "__main__":
    sys.exit(main())
