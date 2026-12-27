#!/usr/bin/env python3
"""No new raw *gaps* in the UI: spacing goes through the token scale, geometry may stay explicit.

Why a gate and not a convention: the app grew TWO spacing scales (`Spacing` with sm=8 in Theme.kt
and `Ux` with sm=12 in ui/DesignTokens.kt) plus hundreds of raw literals, so "which 12 is this?"
could not be answered from the code. The sweep that removed the duplicate scale is only worth
anything if the numbers cannot creep back the moment someone is in a hurry.

What counts (2026-11-01, after the first honest reading of this gate):

* **spacing** — `padding(...)`, `Arrangement.spacedBy(...)`, `PaddingValues(...)`, and the width /
  height of a `Spacer`. These are the scale: they must be `Ux.space*`, and growth fails the gate.
* **geometry** — component sizes, stroke widths, radii, image boxes, font sizes, elevations. These
  are legitimately explicit (an 88dp thumbnail is not "spacing x 11"); they are counted and printed
  for the record, and they do NOT fail.

The first version of this gate counted both with one regex, so its baseline grew quietly from 172
to 273 while the UI was being built out (mini apps grid + floating window, bob pet, SSH terminal,
attachment text preview, conversation detail). A number that counts the wrong thing is not a gate;
it is a number. Splitting the two is what makes the remaining baseline mean something.

The baseline is a snapshot, not a target: a file's spacing count may go DOWN freely; going UP fails.
After a real reduction run `--update` and say in the commit what was tokenised.

    gw/tests/token_hygiene_test.py            # verify
    gw/tests/token_hygiene_test.py --update   # rewrite the baseline after a real reduction
"""

import json
import re
import sys
from pathlib import Path

APP = Path("/home/user/hermes_space/hermeslink/app/app/src/main/java/cd/hermes/hermeslink")
BASELINE = Path(__file__).with_name("token_baseline.json")
LITERAL = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\.(?:dp|sp)\b")
CALL = re.compile(r"(?:\.|(?<![\w.]))(\w+)\s*\(")
# The token file itself is the one place allowed to name numbers.
EXEMPT = {"ui/DesignTokens.kt"}
# Calls whose argument IS a gap on the spacing scale.
SPACING_CALLS = {"padding", "spacedBy", "PaddingValues", "paddingValues"}


def classify(line: str, pos: int) -> str:
    """'spacing' or 'geometry' for the literal at `pos` on `line`."""
    head = line[:pos]
    calls = [m.group(1) for m in CALL.finditer(head)]
    if not calls:
        return "geometry"
    innermost = calls[-1]
    if innermost in SPACING_CALLS:
        return "spacing"
    # Spacer(Modifier.width(6.dp)) — the literal is the size of a gap, not of a component.
    if innermost in {"width", "height", "size"} and "Spacer(" in head:
        return "spacing"
    return "geometry"


def counts() -> tuple[dict[str, int], dict[str, int]]:
    spacing: dict[str, int] = {}
    geometry: dict[str, int] = {}
    for path in sorted(APP.rglob("*.kt")):
        rel = path.relative_to(APP).as_posix()
        if rel in EXEMPT:
            continue
        sp = geo = 0
        for line in path.read_text().splitlines():
            for m in LITERAL.finditer(line):
                if classify(line, m.start()) == "spacing":
                    sp += 1
                else:
                    geo += 1
        if sp:
            spacing[rel] = sp
        if geo:
            geometry[rel] = geo
    return spacing, geometry


def main(update: bool) -> int:
    spacing, geometry = counts()
    if update:
        BASELINE.write_text(json.dumps(spacing, indent=2, sort_keys=True) + "\n")
        print(f"baseline updated: {len(spacing)} files, {sum(spacing.values())} spacing literals "
              f"(geometry {sum(geometry.values())} in {len(geometry)} files, not gated)")
        return 0
    if not BASELINE.is_file():
        print(f"!! no baseline at {BASELINE}; run with --update once")
        return 1
    base = json.loads(BASELINE.read_text())

    grew, new_files = [], []
    for rel, n in spacing.items():
        if rel not in base:
            new_files.append((rel, n))
        elif n > base[rel]:
            grew.append((rel, base[rel], n))
    shrank = [(rel, base[rel], n) for rel, n in spacing.items()
              if rel in base and n < base[rel]]

    ok = True
    for rel, was, now in grew:
        print(f"FAIL  {rel}: raw spacing went {was} → {now} (use Ux.space*, please)")
        ok = False
    for rel, n in new_files:
        print(f"FAIL  {rel}: new file with {n} raw spacing and no baseline entry")
        ok = False
    for rel, was, now in shrank:
        print(f"note  {rel}: {was} → {now} (reduced; run --update to lock it in)")
    print(f"\nraw spacing: {sum(spacing.values())} across {len(spacing)} files "
          f"(baseline {sum(base.values())}) — {'OK' if ok else 'REGRESSION'}")
    print(f"geometry (informational, not gated): {sum(geometry.values())} across {len(geometry)} files")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main("--update" in sys.argv))
