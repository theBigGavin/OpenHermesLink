#!/usr/bin/env python3
"""`check_token_usage.py` 的红/绿自证：先在 fixture 上证明它会红，再接进门禁。

每个用例都在临时目录里造一个 Swift fixture（不碰产品文件），覆盖：
  1. 干净文件 → 绿
  2. `Color(red:)` / `Color(hex:)` / `#RRGGBB` → 红
  3. `.padding(12)` / `spacing: 6` / `cornerRadius: 12` / `.frame(width: 2)` → 红
  4. `0` / `1` 与 token 推导表达式 → 绿
  5. 注释里的裸值不误报

用法：python3 tools/check_token_usage_test.py
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "check_token_usage.py"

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


def run(source: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as td:
        path = pathlib.Path(td) / "Fixture.swift"
        path.write_text(source, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(path)],
            capture_output=True,
            text=True,
        )


CLEAN = """\
struct Fixture: View {
    var body: some View {
        VStack(spacing: Ux.spaceXs) {
            Text("hi")
                .padding(Ux.spaceSm)
                .background(Ux.surface(scheme))
                .clipShape(RoundedRectangle(cornerRadius: Ux.radiusCard))
                .frame(width: Ux.rowMin)
            Text("dot").padding(0).padding(1)
            Spacer(minLength: Ux.spaceSm / 2)
            RoundedRectangle(cornerRadius: 1).frame(width: Ux.hairline * 2)
        }
    }
}
"""


def main() -> int:
    r = run(CLEAN)
    check("干净 fixture 退出 0", r.returncode == 0, r.stdout + r.stderr)
    check("干净 fixture 报 0 处", "0 处裸色值/裸尺寸" in r.stdout, r.stdout)

    r = run(CLEAN.replace(".background(Ux.surface(scheme))", ".background(Color(red: 0.1, green: 0.2, blue: 0.3))"))
    check("Color(red:) 退出 1", r.returncode == 1, r.stdout)
    check("Color(red:) 被点名", "Color(red:)" in r.stdout, r.stdout)

    r = run(CLEAN.replace(".background(Ux.surface(scheme))", ".background(Color(hex: 0xFF0000))"))
    check("Color(hex:) 退出 1", r.returncode == 1, r.stdout)
    check("Color(hex:) 被点名", "Color(hex:)" in r.stdout, r.stdout)

    r = run(CLEAN.replace(".background(Ux.surface(scheme))", '.background(Color("#AABBCC"))'))
    check("#RRGGBB 退出 1", r.returncode == 1, r.stdout)
    check("#RRGGBB 被点名", "#RRGGBB" in r.stdout, r.stdout)

    r = run(CLEAN.replace(".padding(Ux.spaceSm)", ".padding(12)"))
    check(".padding(12) 退出 1", r.returncode == 1, r.stdout)
    check(".padding 被点名", ".padding 的实参是裸数字" in r.stdout, r.stdout)

    r = run(CLEAN.replace("spacing: Ux.spaceXs", "spacing: 6"))
    check("spacing: 6 退出 1", r.returncode == 1, r.stdout)
    check("spacing 被点名", "spacing: 的实参是裸数字" in r.stdout, r.stdout)

    r = run(CLEAN.replace("cornerRadius: Ux.radiusCard", "cornerRadius: 12"))
    check("cornerRadius: 12 退出 1", r.returncode == 1, r.stdout)
    check("cornerRadius 被点名", "cornerRadius: 的实参是裸数字" in r.stdout, r.stdout)

    r = run(CLEAN.replace("width: Ux.hairline * 2", "width: 2"))
    check(".frame(width: 2) 退出 1", r.returncode == 1, r.stdout)
    check(".frame(width:) 被点名", ".frame(width:) 的实参是裸数字" in r.stdout, r.stdout)

    commented = CLEAN.replace(
        "struct Fixture: View {",
        "// 这里写 #FFFFFF 与 .padding(12) 只是注释\nstruct Fixture: View {",
    )
    r = run(commented)
    check("注释里的裸值不误报", r.returncode == 0, r.stdout + r.stderr)

    print(f"{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
