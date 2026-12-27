#!/usr/bin/env python3
"""把 bob 原型逐帧渲染成 GIF。

确定性来自两件事：每个场景的视觉完全由 `?t=` 算出（CSS 过渡在录制模式被关掉），
以及固定窗口尺寸与设备像素比。同样的输入永远得到同样的帧——所以 GIF 是可复跑的产物，
不是手画的示意图。

用法：
    .venv/bin/python tools/bob_gif.py                 # 全部场景
    .venv/bin/python tools/bob_gif.py hold fan        # 指定场景
    .venv/bin/python tools/bob_gif.py --fps 12        # 帧率
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROTO = ROOT / "docs" / "bob-prototype"
INDEX = PROTO / "index.html"
CHROME = Path.home() / ".cache/ms-playwright/chromium-1234/chrome-linux64/chrome"
FFMPEG = "ffmpeg"

W, H = 392, 850           # dp = CSS px（1080/2.75 × 2340/2.75）
SCALE = 2                 # 设备像素比：GIF 里字要清

SCENES = {
    "idle": 12.0,
    "hold": 6.0,
    "handoff": 14.0,
    "suggest": 9.0,
    "fan": 6.4,
    "dock": 10.0,
}


def shoot(scene: str, t_ms: int, out: Path) -> None:
    url = f"file://{INDEX}?scene={scene}&t={t_ms}&still=1"
    subprocess.run(
        [str(CHROME), "--headless=new", "--disable-gpu", "--hide-scrollbars",
         f"--force-device-scale-factor={SCALE}",
         f"--window-size={W},{H}", f"--screenshot={out}", url],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def build(scene: str, fps: int) -> Path:
    frames_dir = Path("/tmp/bobframes") / scene
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("*.png"):
        old.unlink()
    total = int(SCENES[scene] * fps)
    for i in range(total):
        shoot(scene, int(i * 1000 / fps), frames_dir / f"f{i:04d}.png")
    gif = PROTO / f"{scene}.gif"
    palette = Path("/tmp/bobframes") / f"{scene}.png"
    subprocess.run(
        [FFMPEG, "-y", "-framerate", str(fps), "-i", str(frames_dir / "f%04d.png"),
         "-vf", f"scale={W * SCALE}:-1:flags=lanczos,"
                f"split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer",
         "-loop", "0", str(gif)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"{scene}: {total} 帧 → {gif} ({gif.stat().st_size // 1024} KB)")
    return gif


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    fps = 12
    for a in sys.argv[1:]:
        if a.startswith("--fps"):
            fps = int(a.split("=")[-1]) if "=" in a else 12
    scenes = args or list(SCENES)
    for scene in scenes:
        if scene not in SCENES:
            print(f"!! 未知场景 {scene}（可选：{', '.join(SCENES)}）")
            return 2
    for scene in scenes:
        build(scene, fps)
    return 0


if __name__ == "__main__":
    sys.exit(main())
