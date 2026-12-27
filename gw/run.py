#!/usr/bin/env python
"""Run the HermesLink gateway.

Two listeners on purpose:

* ``127.0.0.1:8890`` — what the Cloudflare tunnel forwards to. Loopback only, so a mistake in
  tunnel config cannot expose anything extra.
* ``0.0.0.0:$HERMESLINK_DIRECT_PORT`` (off by default; 50191 here) — direct IP access for clients
  the tunnel would route overseas. Same app, same token check.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/run.py

systemd user unit: hermeslink-gw.service
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import ssl
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiohttp import web  # noqa: E402

from hermeslink_gateway import Settings, Store, create_app  # noqa: E402

log = logging.getLogger(__name__)


async def _serve(settings: Settings) -> None:
    app = create_app(settings, Store(settings.db_url))
    runner = web.AppRunner(app, shutdown_timeout=15)
    await runner.setup()
    await web.TCPSite(runner, settings.host, settings.port).start()
    if settings.direct_port:
        ctx = None
        if settings.tls_cert and settings.tls_key:
            # Self-signed; the App pins the certificate fingerprint, so no CA is involved.
            ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ctx.load_cert_chain(settings.tls_cert, settings.tls_key)
        await web.TCPSite(runner, "0.0.0.0", settings.direct_port, ssl_context=ctx).start()
        log.info(
            "direct listener on 0.0.0.0:%d (%s)",
            settings.direct_port, "TLS, pinned" if ctx else "PLAINTEXT — token is exposed",
        )
    dl_runner = None
    if settings.download_port:
        # Same handler, different app: only GET /m/<id> exists here — no tokens, no API, nothing
        # writable. A browser can fetch it over plain HTTP without a certificate prompt.
        gateway = app["gateway"]
        dl_app = web.Application(client_max_size=settings.max_body_bytes)
        dl_app.router.add_get("/m/{media_id}", gateway.handle_media_download)
        dl_runner = web.AppRunner(dl_app)
        await dl_runner.setup()
        await web.TCPSite(dl_runner, "0.0.0.0", settings.download_port).start()
        log.info("download listener on 0.0.0.0:%d (plain HTTP, media reads only)", settings.download_port)
    try:
        # Bare SIGTERM (systemd restart) kills the process without touching the finally
        # below — measured: on_shutdown never ran, so app links never got the
        # server.restarting notice (N10). Convert the signal into an event so the
        # runner cleanup (and with it on_shutdown → on_cleanup) actually executes.
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        await stop.wait()
    finally:
        if dl_runner is not None:
            await dl_runner.cleanup()
        await runner.cleanup()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    # One synchronous write per request, straight to journald. Measured 2026-10-28: with this on,
    # authenticated reads plateau at ~220 rps and the p50 climbs with concurrency exactly like a
    # queue behind a single writer. Off by default only for measurement; the audit table is the
    # durable record of who did what, this line is just traffic noise.
    if (os.environ.get("HERMESLINK_ACCESS_LOG", "1") or "1").strip() == "0":
        logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    settings = Settings()
    log.info("starting hermeslink gateway: %s", settings.describe())
    try:
        asyncio.run(_serve(settings))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
