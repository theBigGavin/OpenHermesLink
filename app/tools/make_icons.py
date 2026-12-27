#!/usr/bin/env python3
"""Turn a square artwork into Android launcher icon assets, fitting the SUBJECT to the mask.

Two artworks on the same canvas behave completely differently under a launcher mask: one
whose subject spans ~90% of the canvas gets its wing tips clipped, one at ~65% has room to
spare. A fixed inset ratio cannot be right for both — so this measures the subject's
bounding box and scales *that* into the adaptive-icon safe zone.

    ~/hermes_space/hermeslink/.venv/bin/python app/tools/make_icons.py <source.jpg> \
        [--safe 0.60] [--preview-dir /tmp]

`safe` = the share of the 108dp canvas the subject may occupy. Launcher masks guarantee
roughly the inner 66dp (61%), so 0.60 leaves a visible margin on every mask shape.

Outputs, under app/src/main/res:
    drawable-nodpi/ic_launcher_foreground.png   adaptive foreground
    values/colors.xml                           ic_launcher_background (sampled corners)
    mipmap-*dpi/ic_launcher.png                 legacy square icons
    mipmap-*dpi/ic_launcher_round.png           legacy circular icons
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
RES = Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "res"
DENSITIES = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}
FOREGROUND_PX = 432  # 108dp at 4x


def sample_background(img: Image.Image) -> tuple[int, int, int]:
    """Median corner colour — the artwork's own backdrop, reused to fill the mask area."""
    w, h = img.size
    patch = max(8, w // 32)
    boxes = [(0, 0, patch, patch), (w - patch, 0, w, patch),
             (0, h - patch, patch, h), (w - patch, h - patch, w, h)]
    rgb = [img.crop(b).resize((1, 1), RESAMPLE).getpixel((0, 0))[:3] for b in boxes]
    return tuple(sorted(v[i] for v in rgb)[len(rgb) // 2] for i in range(3))  # type: ignore[return-value]


def subject_bbox(img: Image.Image, bg: tuple[int, int, int], threshold: int = 26):
    """Bounding box of everything that differs from the background colour.

    Blurred first so painterly texture noise does not inflate the box; falls back to the
    whole canvas when nothing stands out.
    """
    w, h = img.size
    flat = Image.new("RGB", img.size, bg)
    diff = ImageChops.difference(img, flat).convert("L").filter(ImageFilter.GaussianBlur(w // 200 + 1))
    mask = diff.point(lambda v: 255 if v > threshold else 0)
    return mask.getbbox() or (0, 0, w, h)


def circular(img: Image.Image) -> Image.Image:
    """Square image -> circle, anti-aliased edge, transparent outside."""
    size = img.size[0]
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask.resize((size, size), RESAMPLE))
    return out


def compose(src: Image.Image, bg: tuple[int, int, int], bbox, size: int, safe: float) -> Image.Image:
    """Place *src* so its SUBJECT occupies `safe` of `size`, centred, on a bg fill."""
    canvas = Image.new("RGB", (size, size), bg)
    bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    scale = (size * safe) / max(bw, bh)
    scaled = src.resize((max(1, int(src.width * scale)), max(1, int(src.height * scale))), RESAMPLE)
    # centre the subject, not the canvas: off-centre artwork stays visually centred
    cx = (bbox[0] + bbox[2]) / 2 * scale
    cy = (bbox[1] + bbox[3]) / 2 * scale
    canvas.paste(scaled, (int(size / 2 - cx), int(size / 2 - cy)))
    return canvas


def previews(src: Image.Image, bg, bbox, safe: float, out_dir: Path) -> None:
    px = 512
    base = compose(src, bg, bbox, px, safe)
    for shape, radius in (("circle", None), ("squircle", 0.22)):
        mask = Image.new("L", (px * 4, px * 4), 0)
        d = ImageDraw.Draw(mask)
        if radius is None:
            d.ellipse((0, 0, px * 4 - 1, px * 4 - 1), fill=255)
        else:
            d.rounded_rectangle((0, 0, px * 4 - 1, px * 4 - 1), radius=int(px * 4 * radius), fill=255)
        masked = base.convert("RGBA")
        masked.putalpha(mask.resize((px, px), RESAMPLE))
        flat = Image.new("RGB", (px, px), (17, 19, 24))
        flat.paste(masked, (0, 0), masked)
        path = out_dir / f"icon_preview_{shape}.png"
        flat.save(path)
        print(f"preview -> {path}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--safe", type=float, default=0.60,
                    help="share of the canvas the subject may occupy (default 0.60)")
    ap.add_argument("--preview-dir", default=None)
    args = ap.parse_args()

    src = Image.open(args.source).convert("RGB")
    side = min(src.size)
    src = src.crop(((src.width - side) // 2, (src.height - side) // 2,
                    (src.width + side) // 2, (src.height + side) // 2))
    bg = sample_background(src)
    bbox = subject_bbox(src, bg)
    print(f"source {src.size}  background #{bg[0]:02x}{bg[1]:02x}{bg[2]:02x}")
    print(f"subject bbox {bbox} = "
          f"{(bbox[2] - bbox[0]) / src.width:.0%} x {(bbox[3] - bbox[1]) / src.height:.0%} of canvas")
    print(f"fitting the subject to {args.safe:.0%} of the icon canvas")

    fg_dir = RES / "drawable-nodpi"
    fg_dir.mkdir(parents=True, exist_ok=True)
    compose(src, bg, bbox, FOREGROUND_PX, args.safe).save(fg_dir / "ic_launcher_foreground.png")
    print("wrote drawable-nodpi/ic_launcher_foreground.png")

    colors = RES / "values" / "colors.xml"
    colors.parent.mkdir(parents=True, exist_ok=True)
    colors.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        f'    <color name="ic_launcher_background">#{bg[0]:02x}{bg[1]:02x}{bg[2]:02x}</color>\n'
        "</resources>\n"
    )
    print(f"wrote values/colors.xml (#{bg[0]:02x}{bg[1]:02x}{bg[2]:02x})")

    for directory, px in DENSITIES.items():
        target = RES / directory
        target.mkdir(parents=True, exist_ok=True)
        square = compose(src, bg, bbox, px, args.safe)
        square.save(target / "ic_launcher.png")
        circular(square.convert("RGBA")).save(target / "ic_launcher_round.png")
        print(f"wrote {directory}/ic_launcher.png + _round.png ({px}px)")

    if args.preview_dir:
        previews(src, bg, bbox, args.safe, Path(args.preview_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
