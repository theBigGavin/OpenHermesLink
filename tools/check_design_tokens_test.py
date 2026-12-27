#!/usr/bin/env python3
"""`check_design_tokens.py` 的红/绿自证：新门禁必须先能证明它会红。

每个用例都在临时目录里造两份 fixture（不碰产品文件）：
  1. 完全镜像 → 绿
  2. Android 有、Mac 缺 → MISSING（红）
  3. Mac 多出 token → EXTRA（红）
  4. 同名不同值 → MISMATCH（红）
  5. 非数值 token（TextStyle）缺失 → MISSING（红）
  6. `Ux` 里的 `.dp` / `RoundedCornerShape(...)` 纯包装不得被数两遍

用法：python3 tools/check_design_tokens_test.py
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "check_design_tokens.py"

BASE_KT = """\
package fixture
object Tokens {
    const val SURFACE_LIGHT = 0xFFFFFFFFL
    const val BODY_SP = 15f
    const val SPACE_MD = 16
}
object Ux {
    val spaceMd = Tokens.SPACE_MD.dp
    val hairline = androidx.compose.ui.unit.Dp(1f)
}
"""

BASE_SW = """\
enum Ux {
    static let surfaceLight: CGFloat = 4294967295
    static let bodySp: CGFloat = 15
    static let spaceMd: CGFloat = 16
    static let hairline = Dp(1)
}
"""

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS {name}")
    else:
        failed += 1
        print(f"  FAIL {name}{(' — ' + detail) if detail else ''}")


def run(kt: str, sw: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td)
        (d / "DesignTokens.kt").write_text(kt, encoding="utf-8")
        (d / "DesignTokens.swift").write_text(sw, encoding="utf-8")
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--android",
                str(d / "DesignTokens.kt"),
                "--mac",
                str(d / "DesignTokens.swift"),
            ],
            capture_output=True,
            text=True,
        )


def main() -> int:
    # 1. 完全镜像 → 绿。spaceMd 是包装，不应被额外计数（total=4，不是 5）。
    r = run(BASE_KT, BASE_SW)
    check("镜像齐全时退出 0", r.returncode == 0, r.stdout + r.stderr)
    check(
        "汇总行 total=4 matched=4",
        "tokens total=4 matched=4 missing=0 extra=0 mismatch=0" in r.stdout,
        r.stdout,
    )

    # 2. 缺 token → 红，且点名。
    r = run(BASE_KT, BASE_SW.replace("    static let bodySp: CGFloat = 15\n", ""))
    check("缺 token 退出 1", r.returncode == 1, r.stdout)
    check(
        "缺 token 汇总 missing=1",
        "tokens total=4 matched=3 missing=1 extra=0 mismatch=0" in r.stdout,
        r.stdout,
    )
    check("缺 token 列出 [MISSING] bodySp", "[MISSING] BODY_SP" in r.stdout, r.stdout)

    # 3. 多 token → 红。
    r = run(BASE_KT, BASE_SW + "    static let strayToken: CGFloat = 7\n")
    check("多 token 退出 1", r.returncode == 1, r.stdout)
    check(
        "多 token 汇总 extra=1",
        "tokens total=4 matched=4 missing=0 extra=1 mismatch=0" in r.stdout,
        r.stdout,
    )
    check("多 token 列出 [EXTRA] strayToken", "[EXTRA] strayToken" in r.stdout, r.stdout)

    # 4. 同名不同值 → 红。
    r = run(BASE_KT, BASE_SW.replace("bodySp: CGFloat = 15", "bodySp: CGFloat = 14"))
    check("值不等退出 1", r.returncode == 1, r.stdout)
    check(
        "值不等汇总 mismatch=1",
        "tokens total=4 matched=3 missing=0 extra=0 mismatch=1" in r.stdout,
        r.stdout,
    )
    check("值不等列出 [MISMATCH] bodySp", "[MISMATCH] bodySp" in r.stdout, r.stdout)

    # 5. 非数值 token：Android 的 TextStyle 在 Mac 缺失也要红。
    kt_nonnum = BASE_KT.replace(
        "}\nobject Ux {",
        "}\nobject Ux {\n    val display = style(Tokens.BODY_SP, 22f, 600)",
    )
    r = run(kt_nonnum, BASE_SW)
    check("非数值 token 缺失退出 1", r.returncode == 1, r.stdout)
    check("非数值 token 列 [MISSING] display", "[MISSING] display" in r.stdout, r.stdout)
    check(
        "非数值 token 计入 total=5",
        "tokens total=5 matched=4 missing=1 extra=0 mismatch=0" in r.stdout,
        r.stdout,
    )

    # 6. 纯包装不得被数两遍：RADIUS_CARD + radiusCard(shape) 只算一个 token。
    kt_wrap = """\
package fixture
object Tokens {
    const val RADIUS_CARD = 12
}
object Ux {
    val radiusCard = RoundedCornerShape(Tokens.RADIUS_CARD.dp)
}
"""
    sw_wrap = """\
enum Ux {
    static let radiusCard: CGFloat = 12
}
"""
    r = run(kt_wrap, sw_wrap)
    check("包装不重复计数退出 0", r.returncode == 0, r.stdout)
    check(
        "包装不重复计数 total=1",
        "tokens total=1 matched=1 missing=0 extra=0 mismatch=0" in r.stdout,
        r.stdout,
    )

    # 7. 缺文件 → 退出 2（配置错误，不是“一致性失败”）。
    with tempfile.TemporaryDirectory() as td:
        only = pathlib.Path(td) / "only.kt"
        only.write_text(BASE_KT, encoding="utf-8")
        r = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--android",
                str(only),
                "--mac",
                str(pathlib.Path(td) / "nope.swift"),
            ],
            capture_output=True,
            text=True,
        )
    check("缺文件退出 2", r.returncode == 2, r.stdout + r.stderr)

    # 8. Swift 的十六进制色值（0xAARRGGBB）必须按数值比对，不能当成非数值 token。
    r = run(BASE_KT, BASE_SW.replace("4294967295", "0xFFFFFFFF"))
    check("Swift 十六进制色值退出 0", r.returncode == 0, r.stdout + r.stderr)
    check(
        "Swift 十六进制色值被当作数值",
        "tokens total=4 matched=4 missing=0 extra=0 mismatch=0" in r.stdout,
        r.stdout,
    )

    print(f"{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
