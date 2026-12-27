#!/usr/bin/env python3
"""发版门禁：APK 里编译死的 `PinnedTls.DEFAULT_PIN` 必须等于网关当前在服务的那张叶子证书。

为什么必须拦在发版前（2026-11-01 实测）：证书轮换后，客户端编译期的默认 pin 还停在旧叶子上
（`zA0+AVE…`），而网关服务的叶子已经是 `o1K47Sha…`。**已配对设备**不受影响（它们用配对时写入的
`store.directPin`），所以"手上这台好好的"完全不能证明没坏；真正的受害者是清数据/重装/新设备 ——
它们用编译期默认 pin 去连直连端点，TLS 阶段就被拒，表现是"装完连不上"，而不是一条可读的报错。

判据取值顺序与网关一致：`HERMESLINK_TLS_CERT`（默认 `~/.hermes/hermeslink-tls/cert.pem`）。
用 PEM 解出来的 DER 直接算 sha256 —— 不走 `openssl x509 -fingerprint`，那是冒号十六进制、不是客户端用的口径。

    python3 tools/check_default_pin.py            # 退出码 1 = 编译期 pin 与现场证书不符
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINNED_TLS = ROOT / "app/app/src/main/java/cd/hermes/hermeslink/PinnedTls.kt"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw.env")
DEFAULT_CERT = Path("/home/user/.hermes/hermeslink-tls/cert.pem")


def env_cert_path() -> Path:
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text().splitlines():
            if line.startswith("HERMESLINK_TLS_CERT="):
                value = line.split("=", 1)[1].strip()
                if value:
                    return Path(os.path.expanduser(value))
    return Path(os.path.expanduser(os.environ.get("HERMESLINK_TLS_CERT", str(DEFAULT_CERT))))


def leaf_pin(cert: Path) -> str:
    pem = cert.read_text()
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", pem, re.S)
    if not blocks:
        raise SystemExit(f"!! no PEM certificate in {cert}")
    der = base64.b64decode("".join(blocks[0].split()))
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def compiled_pin() -> str:
    src = PINNED_TLS.read_text()
    m = re.search(r'DEFAULT_PIN\s*=\s*"([^"]+)"', src)
    if not m:
        raise SystemExit(f"!! cannot find DEFAULT_PIN in {PINNED_TLS}")
    return m.group(1)


FIXTURE = ROOT / "app/app/src/test/resources/gw_cert.pem"


def main() -> int:
    cert = env_cert_path()
    if not cert.is_file():
        print(f"?? cert not found: {cert} — 无法判定，按通过处理（不拦在本机之外的发版机上）")
        return 0
    live = leaf_pin(cert)
    pinned = compiled_pin()
    if live != pinned:
        print("!! 编译期 pin 与服务端叶子证书不符（清数据/重装的新设备会在 TLS 阶段被拒）")
        print(f"   live   ({cert}): {live}")
        print(f"   compiled (PinnedTls.kt): {pinned}")
        print("   修法：把 DEFAULT_PIN 换成 live 值，并同步 MiniAppPinsTest 的 gatewayLeaf 夹具")
        return 1
    # 单元测试用的是 `gw_cert.pem` 这份拷贝：夹具过期时 `PinnedTlsTest` 会红，但那时已经在跑测试了。
    # 这里提前比一次，把"证书换了没换夹具"挡在发版之前。
    if FIXTURE.is_file():
        fixture_pin = leaf_pin(FIXTURE)
        if fixture_pin != live:
            print("!! 测试夹具 app/src/test/resources/gw_cert.pem 不是现场那张证书")
            print(f"   live    : {live}")
            print(f"   fixture : {fixture_pin}")
            print("   修法：cp ~/.hermes/hermeslink-tls/cert.pem app/app/src/test/resources/gw_cert.pem")
            return 1
    print(f"default_pin ok: {pinned}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
