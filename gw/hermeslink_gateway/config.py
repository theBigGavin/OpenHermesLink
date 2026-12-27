"""Gateway settings: env file, tokens, listen address.

Credentials live in ``~/.hermes/hermeslink-gw.env`` (mode 600) and are NEVER written into
code, docs or logs. This module generates missing tokens on first run and only ever logs
a fingerprint, never a value.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import ssl
from pathlib import Path
from typing import Dict

DEFAULT_ENV_FILE = Path(
    os.environ.get("HERMESLINK_GW_ENV") or "~/.hermes/hermeslink-gw.env"
).expanduser()

# 127.0.0.1 only: the Cloudflare tunnel is the single public entrance (AGENTS.md §3.2).
LISTEN_HOST = os.environ.get("HERMESLINK_GW_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("HERMESLINK_GW_PORT", "8890"))
# Optional second listener for direct IP access. The Cloudflare tunnel may egress overseas
# (measured: a request to gateway.example.com can leave from a foreign edge), so a phone on the same
# network path is better off dialling this port straight — ufw already allows it. Empty = off.
DIRECT_PORT = int(os.environ.get("HERMESLINK_DIRECT_PORT", "0") or "0")
# TLS for the direct listener. Self-signed, pinned by the App: the direct path carries the app
# token, and sending it in the clear over the public internet is not acceptable.
# Plain-HTTP file download listener (GET /m/<id> only). Browsers refuse to fetch from the
# self-signed direct listener without a warning; media ids are unguessable and carry no token, so
# a read-only HTTP port is an acceptable trade for a download that just works.
DOWNLOAD_PORT = int(os.environ.get("HERMESLINK_DOWNLOAD_PORT", "0") or "0")
TLS_CERT = os.environ.get("HERMESLINK_TLS_CERT", "")
TLS_KEY = os.environ.get("HERMESLINK_TLS_KEY", "")

GENERATED_KEYS = {
    "HERMESLINK_NODE_TOKEN": 32,
    "HERMESLINK_APP_TOKEN": 32,
}


def read_env_file(path: Path = DEFAULT_ENV_FILE) -> Dict[str, str]:
    """Parse KEY=VALUE lines; missing file is not an error."""
    data: Dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip()
    return data


def ensure_env_file(path: Path = DEFAULT_ENV_FILE) -> Dict[str, str]:
    """Create the env file with generated tokens if absent; fill in any missing token."""
    existing = read_env_file(path)
    missing = {k: n for k, n in GENERATED_KEYS.items() if not existing.get(k)}
    if not path.exists() or missing:
        for key, nbytes in missing.items():
            existing[key] = secrets.token_urlsafe(nbytes)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{k}={v}" for k, v in existing.items()]
        path.write_text("\n".join(lines) + "\n")
        os.chmod(path, 0o600)
    return existing


def fingerprint(token: str) -> str:
    """Stable short id for a token — safe to log, useless for authentication."""
    return hashlib.sha256(token.encode()).hexdigest()[:8]


def _leaf_pin(cert_path: str) -> str:
    """base64(sha256(leaf certificate DER)), or "" when there is no readable cert file.

    The public tunnel presents a chain a normal trust store accepts; a direct address usually
    presents our own leaf only. Clients that want the direct path have to pin it, and the pin has to
    come from the served certificate — a hand-typed pin is a pin that goes stale silently.
    """
    try:
        with open(cert_path, "r", encoding="utf-8") as fh:
            pem = fh.read()
        # Only the FIRST block: Let's Encrypt ships fullchain (leaf + intermediate) in one file,
        # and ssl.PEM_cert_to_DER_cert chokes on two certificates — the pin then came out empty and
        # clients silently fell back to a stale one from another cert.
        first = pem.split("-----END CERTIFICATE-----", 1)[0] + "-----END CERTIFICATE-----\n"
        if "BEGIN CERTIFICATE" not in first:
            return ""
        der = ssl.PEM_cert_to_DER_cert(first)
        return base64.b64encode(hashlib.sha256(der).digest()).decode()
    except Exception:  # noqa: BLE001 - a missing cert must not stop the gateway from booting
        return ""


class Settings:
    """Resolved runtime settings."""

    def __init__(self, env_file: Path = DEFAULT_ENV_FILE) -> None:
        env = ensure_env_file(env_file)
        # Env vars win over the file so a one-off override cannot be forgotten on disk.
        merged = {**env, **{k: v for k, v in os.environ.items() if k.startswith("HERMESLINK_")}}

        self.env_file = env_file
        self.node_token = merged.get("HERMESLINK_NODE_TOKEN", "")
        self.app_token = merged.get("HERMESLINK_APP_TOKEN", "")
        self.db_url = merged.get("HERMESLINK_DB_URL", "")
        self.host = merged.get("HERMESLINK_GW_HOST", LISTEN_HOST)
        self.port = int(merged.get("HERMESLINK_GW_PORT", LISTEN_PORT))
        self.direct_port = int(merged.get("HERMESLINK_DIRECT_PORT", DIRECT_PORT) or 0)
        # Media/attachment ceiling. Read here (env file included) so raising it does not need a
        # code change — os.environ alone would miss values that only exist in the env file.
        self.max_body_bytes = int(
            merged.get("HERMESLINK_MAX_MEDIA_BYTES", str(64 * 1024 * 1024)) or 0
        )
        self.download_port = int(merged.get("HERMESLINK_DOWNLOAD_PORT", DOWNLOAD_PORT) or 0)
        self.tls_cert = str(merged.get("HERMESLINK_TLS_CERT", TLS_CERT) or "")
        self.tls_key = str(merged.get("HERMESLINK_TLS_KEY", TLS_KEY) or "")
        # Direct endpoints a client may use INSTEAD of the public tunnel, in preference order
        # (typically a Tailscale address and/or a LAN address). Empty means "tunnel only".
        # Handed to clients at pairing time so they do not have to be configured by hand, and so a
        # moved server only needs one env line instead of a reinstall on every device.
        self.direct_urls = [
            u.strip().rstrip("/")
            for u in str(merged.get("HERMESLINK_DIRECT_URLS", "") or "").split(",")
            if u.strip()
        ]
        # base64(sha256(DER leaf)) — exactly the value the phone's "certificate pin" field takes.
        # Computed from the cert the gateway actually serves, so it cannot drift from it.
        self.cert_pin = _leaf_pin(self.tls_cert)
        # EVERY certificate this deployment serves must be pinned. One port can answer with several
        # leaves, one per namespace (SNI): here the IP endpoints, gw.example.com and
        # *.d.example.com each get their own. A leaf the gateway does not publish is a leaf every
        # client rejects — that is exactly how all the *.d miniapps went dark on 2026-11-25, when
        # nginx served d-wild.pem while the config only knew cert.pem + le.pem. Clients already
        # accept a SET (`cert_pins`); the gateway was the half that stopped at two.
        #
        # Sources, in order (first readable cert also stays the single-value `cert_pin` for old
        # clients):
        #   * HERMESLINK_TLS_CERT      — primary leaf.
        #   * HERMESLINK_TLS_CERT_ALT  — historical second slot, kept for existing deployments.
        #   * HERMESLINK_TLS_CERTS     — comma-separated list for N>2 (this is the fix).
        #   * HERMESLINK_TLS_PINS      — explicit base64 pins, ONLY for leaves this process cannot
        #                                read (e.g. root-owned nginx certs). A typed pin does not
        #                                track the file and can go stale silently, so prefer a path
        #                                whenever one is readable.
        self.tls_cert_alt = str(merged.get("HERMESLINK_TLS_CERT_ALT") or "")
        cert_paths = [self.tls_cert, self.tls_cert_alt]
        cert_paths += str(merged.get("HERMESLINK_TLS_CERTS") or "").split(",")
        self.cert_pins = []
        for path in (p.strip() for p in cert_paths):
            pin = _leaf_pin(path) if path else ""
            if pin and pin not in self.cert_pins:
                self.cert_pins.append(pin)
        for pin in (p.strip() for p in str(merged.get("HERMESLINK_TLS_PINS") or "").split(",")):
            if pin and pin not in self.cert_pins:
                self.cert_pins.append(pin)
        self.protocol = 1
        # Optional: the address clients actually use (e.g. https://gateway.example.com). Set it when
        # a proxy in front does not forward the scheme/host headers correctly — otherwise share
        # links come out as http://127.0.0.1 and are useless outside this box.
        self.public_url = str(merged.get("HERMESLINK_PUBLIC_URL") or "").rstrip("/")
        # 谁是这台网关的"维护 agent"：诊断日志、运行报告这类**只该有一份**的东西发到这里。
        # 客户端不猜（猜的结果是发进一条不相干的聊天），表单里也没必要让人手填——
        # 这是部署事实，由网关声明一次（2026-10-31 owner：产品化时要有指定的维护 agent）。
        self.maintenance_node = str(merged.get("HERMESLINK_MAINTENANCE_NODE") or "").strip()
        # 收藏夹会话（M-441，owner 2026-11-06 口述）：一个**不接任何节点**的本地会话。消息照常进
        # `messages` 表、照常广播给订阅这台设备的，但网关**从不**把它投给节点 —— 没有 `deliver`
        # 就没有 agent turn，也就不可能有 run 或 token 消耗。用保留的合成 node id 承载它：
        # 前导下划线不是合法主机名，真节点不可能撞名；_handshake 还会显式拒绝该 id（见 app.py）。
        # 名字由部署声明一次（和 maintenance_node 同一条规矩），客户端从 /api/v1/manifest 或
        # /api/v1/contacts 读，不硬编码。
        self.favorites_node = str(merged.get("HERMESLINK_FAVORITES_NODE") or "_favorites").strip()
        self.favorites_profile = str(merged.get("HERMESLINK_FAVORITES_PROFILE") or "favorites").strip()
        self.favorites_title = str(merged.get("HERMESLINK_FAVORITES_TITLE") or "收藏夹").strip()
        # Where the read-only project board listens (tools/dashboard). Proxied under /status so the
        # board never needs its own public port; unset means the route answers 502 instead of guessing.
        self.dashboard_base = str(
            merged.get("HERMESLINK_DASHBOARD_BASE") or "http://127.0.0.1:8899"
        ).rstrip("/")
        # Latest-release manifest for the app's self-update check (GET /api/v1/app-version).
        # Written by app/tools/publish.sh after every release; a missing file just means
        # "no release has been published yet", answered as version_code 0.
        self.app_latest_file = Path(
            merged.get("HERMESLINK_APP_LATEST_FILE")
            or "~/.hermes/hermeslink-latest-app.json"
        ).expanduser()
        # Per-platform releases: Android and macOS ship different binaries, so they cannot
        # share one manifest — a Mac client must never be offered an APK. Android keeps the
        # historical path (it is what the phone polls); other platforms get a suffix.
        self.app_latest_files = {"android": self.app_latest_file}
        for platform in ("macos", "windows", "linux"):
            self.app_latest_files[platform] = Path(
                merged.get(f"HERMESLINK_APP_LATEST_FILE_{platform.upper()}")
                or (str(self.app_latest_file).replace(".json", f"-{platform}.json"))
            ).expanduser()
        # Endpoints the macOS client should prefer. It runs inside a .app, where URLSession
        # refuses the IP endpoints' self-signed CA:FALSE leaf (-9802); the *.d wildcard is
        # CA:TRUE and passes with the same pin. Empty = same list as everyone else.
        self.direct_macos = [
            u.strip().rstrip("/") for u in
            str(merged.get("HERMESLINK_DIRECT_MACOS") or "").split(",") if u.strip()
        ]
        # Mandatory allowlist for the raw TCP relay ("host:port,host:port"). Empty disables
        # the endpoint — an unconstrained proxy would expose the whole LAN to the phone.
        raw_targets = str(merged.get("HERMESLINK_RELAY_TARGETS") or "")
        self.relay_targets = {t.strip() for t in raw_targets.split(",") if t.strip()}

        # 小程序：网页版直接由网关下发（<web_dir>/<slug>/index.html），五端共用一份。
        # 旧的原生 bundle 目录（Lynx）已经废弃，保留这个设置只为不破坏现有 .env。
        from pathlib import Path as _Path

        self.miniapps_dir = _Path(
            merged.get("HERMESLINK_MINIAPPS_DIR")
            or "~/hermes_space/hermeslink/miniapps/dist"
        ).expanduser()
        # 网页小程序的根目录：miniapps/web/<slug>/index.html（与 bundle 目录同级）
        self.web_apps_dir = _Path(
            merged.get("HERMESLINK_WEBAPPS_DIR")
            or str(self.miniapps_dir.parent / "web")
        ).expanduser()
        # 小程序登记代理（G-417）：已认证节点经网关触发本机登记服务。登记服务只绑 127.0.0.1，
        # 其令牌文件由网关侧读、随请求带上，节点侧永不接触。默认值与 ops/miniapp_registry.py 对齐。
        self.miniapp_registry_base = str(
            merged.get("HERMESLINK_MINIAPP_REGISTRY_BASE") or "http://127.0.0.1:8892"
        ).rstrip("/")
        self.miniapp_registry_token_file = _Path(
            merged.get("HERMESLINK_MINIAPP_REGISTRY_TOKEN_FILE")
            or "~/.hermes/hermeslink-miniapp-registry.token"
        ).expanduser()

        if not self.db_url:
            raise SystemExit(
                f"HERMESLINK_DB_URL missing in {env_file} — cannot start without a message store"
            )
        if not self.node_token or not self.app_token:
            raise SystemExit(f"node/app tokens missing in {env_file}")

    def describe(self) -> str:
        return (
            f"listen={self.host}:{self.port} direct={self.direct_port or '-'}"
            f"{'(tls)' if self.tls_cert else ''} db={_redact(self.db_url)} "
            f"node_token#{fingerprint(self.node_token)} app_token#{fingerprint(self.app_token)} "
            f"public={self.public_url or '<from request>'} relay_targets={len(self.relay_targets)}"
        )


def _redact(url: str) -> str:
    """host/db only; password never appears in logs."""
    tail = url.rsplit("@", 1)[-1] if "@" in url else url
    return f"…@{tail}"
