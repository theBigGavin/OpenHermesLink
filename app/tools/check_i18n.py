#!/usr/bin/env python3
"""Refuse to build a release whose Chinese resources lag behind the default ones.

Gradle does not fail on a missing translation — a key present in `values/strings.xml` and absent
from `values-zh-rCN/strings.xml` silently renders in English inside a Chinese UI. That is exactly
what happened with the forward menu: five new keys shipped, the Chinese phone showed "Forward",
"Forward to", "Forwarded to …" in the middle of a Chinese chat, and nothing complained.

The unit test `StringLocalizationTest` covers the same rule for a local `testDebugUnitTest` run,
but Gradle can report that task UP-TO-DATE when only a resource file changed, so the release path —
which is the one that ships — checks the files itself.

    python3 tools/check_i18n.py .        # exit 1 with the offending keys listed
"""

import re
import sys
from pathlib import Path

KEY = re.compile(r'<(?:string|plurals)\s+name="([^"]+)"')


def keys(path: Path) -> set[str]:
    return set(KEY.findall(path.read_text(encoding="utf-8")))


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else ".")
    res = root / "app" / "src" / "main" / "res"
    default = res / "values" / "strings.xml"
    zh = res / "values-zh-rCN" / "strings.xml"

    for path in (default, zh):
        if not path.is_file():
            print(f"!! missing resource file: {path}")
            return 1

    missing = sorted(keys(default) - keys(zh))
    extra = sorted(keys(zh) - keys(default))
    if missing:
        print(f"!! {len(missing)} string(s) have no Chinese translation:")
        for k in missing:
            print(f"   - {k}")
    if extra:
        print(f"!! {len(extra)} Chinese string(s) have no default counterpart:")
        for k in extra:
            print(f"   - {k}")
    if missing or extra:
        print("!! add both, then build again (see values-zh-rCN/strings.xml)")
        return 1

    print(f"i18n: {len(keys(default))} keys, Chinese complete")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
