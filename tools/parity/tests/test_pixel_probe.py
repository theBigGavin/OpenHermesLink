"""pixel_probe 的单元测试：用脚本合成 PNG 验证像素探针真的在读几何。

不依赖真机、不依赖网络、不依赖任何截图文件。每张图都是「纯色底 + 圆角矩形」现场合成，
几何已知，所以读数必须命中；再故意做一张偏 3px 的图，断言读数差 3，证明读数在动、
不是把期望值硬编码回去。

跑法（在仓库根）：  python3 -m pytest tools/parity/tests -q
"""
from __future__ import annotations

import os
import subprocess
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pixel_probe as pp  # noqa: E402

# 与 DesignTokens / MacMetrics 同值（见 pixel_probe.py 的注释）。
ABOUT_BOX = (0x0E, 0x1A, 0x2B)
DARK_PAGE_BG = (40, 44, 52)        # 暗色关于页底，与图标底色接近（已知坑）
BUBBLE_MINE_LIGHT = (0xDF, 0xF5, 0xD2)
ON_SURFACE_LIGHT = (0x1A, 0x1C, 0x1A)
SURFACE_LIGHT = (0xFF, 0xFF, 0xFF)
COMPOSER_BG_LIGHT = (0xE0, 0xE0, 0xE0)


def _save(img: Image.Image, path: str) -> str:
    img.save(path, format="PNG")
    return path


def _rect(d, x0, y0, w, h, **kw):
    # Pillow 的 rectangle/rounded_rectangle 第二个点是**含端点**的（实测 [10,66] 画 57px），
    # 所以画 w×h 要写 x0+w-1。别直接抄 x0+w——那会画出 w+1 像素，把已知几何污染掉。
    d.rectangle([x0, y0, x0 + w - 1, y0 + h - 1], **kw)


def _rounded(d, x0, y0, w, h, radius, fill):
    d.rounded_rectangle([x0, y0, x0 + w - 1, y0 + h - 1], radius=radius, fill=fill)


def _tmp(*name: str) -> str:
    # 合成图写系统临时目录，不污染仓库（`tools/parity/tests/` 下不留 PNG）。
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "pixel_probe_tests")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "_".join(name) + ".png")


def _run_probe(image: str, platform="mac", **kw):
    args = ["--image", image, "--platform", platform]
    for k, v in kw.items():
        args.append("--" + k.replace("_", "-"))
        args.append(str(v))
    return pp.main(args)


def _run_cli(image: str, *extra):
    return subprocess.run(
        [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                     "pixel_probe.py"),
         "--image", image, "--platform", "mac", *extra],
        capture_output=True, text=True)


# --------------------------------------------------------------------------
# 关于页图标（box + glyph）
# --------------------------------------------------------------------------


def _about_image(box_size=72, glyph_size=56, aa=False):
    """关于页：上部一个 #0E1A2B 圆角方块，内嵌白色 glyph。"""
    W, H = 400, 320
    bx0, by0 = (W - box_size) // 2, 24
    g0 = (box_size - glyph_size) // 2
    if aa:
        # 4× 超采样再 LANCZOS 降采样 → 抗锯齿边缘，测 uncertainty 机制。
        s = 4
        img = Image.new("RGB", (W * s, H * s), DARK_PAGE_BG)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([bx0 * s, by0 * s, (bx0 + box_size - 1) * s,
                             (by0 + box_size - 1) * s], radius=18 * s, fill=ABOUT_BOX)
        d.rectangle([(bx0 + g0) * s, (by0 + g0) * s,
                     (bx0 + g0 + glyph_size - 1) * s, (by0 + g0 + glyph_size - 1) * s],
                    fill=(255, 255, 255))
        img = img.resize((W, H), Image.LANCZOS)
        return _save(img, _tmp("about", str(box_size), str(glyph_size), "aa"))
    img = Image.new("RGB", (W, H), DARK_PAGE_BG)
    d = ImageDraw.Draw(img)
    _rounded(d, bx0, by0, box_size, box_size, 18, ABOUT_BOX)
    _rect(d, bx0 + g0, by0 + g0, glyph_size, glyph_size, fill=(255, 255, 255))
    return _save(img, _tmp("about", str(box_size), str(glyph_size)))


def _ns(**kw):
    import argparse
    defaults = dict(image=None, platform="mac", scale=1.0, density=160.0, theme="auto",
                    measure="bubble-pad,composer,about-box,about-glyph", tolerance=2.0,
                    expect_bubble_pad=None, expect_composer=None, expect_about_box=None,
                    expect_about_glyph=None, bubble_fill=None, bubble_text=None,
                    composer_color=None, composer_outline=None, about_box_color=None,
                    about_glyph_color=None)
    defaults.update(kw)
    return argparse.Namespace(**defaults)


def test_about_icon_box_hits_known_geometry():
    img = _about_image(box_size=72, glyph_size=56)
    out = pp.run(_ns(image=img, platform="mac", measure="about-box"))
    box = out["about_icon_box"]
    assert box is not None
    assert box["px"] == 72, box
    assert box["pt"] == 72.0, box
    assert box["uncertainty_px"] == 0.0, box   # 硬边：阈值扫幅里 bbox 不动


def test_about_icon_glyph_hits_known_geometry():
    img = _about_image(box_size=72, glyph_size=56)
    out = pp.run(_ns(image=img, platform="mac", measure="about-glyph"))
    glyph = out["about_icon_glyph"]
    assert glyph is not None
    assert glyph["px"] == 56, glyph
    assert glyph["pt"] == 56.0, glyph


def test_about_icon_uncertainty_reported_for_antialiased_edge():
    # 抗锯齿边缘下，窄阈会漏掉边缘像素 → bbox 随阈值漂移，uncertainty 必须 ≥1（如实写）。
    img = _about_image(box_size=72, glyph_size=56, aa=True)
    out = pp.run(_ns(image=img, platform="mac", measure="about-box"))
    box = out["about_icon_box"]
    assert box is not None
    assert abs(box["px"] - 72) <= 2, box          # 抗锯齿：读数在 72 附近
    assert box["uncertainty_px"] >= 1.0, box      # 且不确定度被如实报告


# --------------------------------------------------------------------------
# 输入框高度
# --------------------------------------------------------------------------


def _composer_image(height=56):
    W, H = 400, 320
    img = Image.new("RGB", (W, H), COMPOSER_BG_LIGHT)
    d = ImageDraw.Draw(img)
    # 底边留 4px，字段整块落在「底部 20%」（y≥256）区域内；否则加高 3px 会把顶边顶出区域，
    # 读数被区域裁掉，看起来像"读数不动"（假红）。
    y0 = H - height - 4
    _rounded(d, 24, y0, W - 48, height, 8, SURFACE_LIGHT)
    return _save(img, _tmp("composer", str(height)))


def test_composer_height_hits_known_geometry():
    img = _composer_image(height=56)
    out = pp.run(_ns(image=img, platform="mac", measure="composer"))
    c = out["composer_height"]
    assert c is not None
    assert c["px"] == 56, c
    assert c["pt"] == 56.0, c


def test_composer_height_moves_by_three_px():
    # 故意偏 3px：读 59 必须比读 56 多 3，证明读数真的在动（不是写死期望）。
    img56 = _composer_image(height=56)
    img59 = _composer_image(height=59)
    a = pp.run(_ns(image=img56, platform="mac", measure="composer"))["composer_height"]["px"]
    b = pp.run(_ns(image=img59, platform="mac", measure="composer"))["composer_height"]["px"]
    assert b - a == 3, (a, b)


# --------------------------------------------------------------------------
# 气泡内边距
# --------------------------------------------------------------------------


def _bubble_image(pad=12):
    W, H = 400, 320
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    bx0, by0 = 30, 100
    bw, bh = 220, 48
    _rounded(d, bx0, by0, bw, bh, 12, BUBBLE_MINE_LIGHT)
    # 正文块：离气泡左边 pad px
    _rect(d, bx0 + pad, by0 + 10, 140, 16, fill=ON_SURFACE_LIGHT)
    return _save(img, _tmp("bubble", str(pad)))


def test_bubble_padding_hits_known_geometry():
    img = _bubble_image(pad=12)
    out = pp.run(_ns(image=img, platform="mac", measure="bubble-pad"))
    b = out["bubble_padding"]
    assert b is not None
    assert b["px"] == 12, b
    assert b["pt"] == 12.0, b


def test_bubble_padding_moves_by_three_px():
    a = pp.run(_ns(image=_bubble_image(pad=12), platform="mac", measure="bubble-pad"))[
        "bubble_padding"]["px"]
    b = pp.run(_ns(image=_bubble_image(pad=15), platform="mac", measure="bubble-pad"))[
        "bubble_padding"]["px"]
    assert b - a == 3, (a, b)


# --------------------------------------------------------------------------
# 缺测语义 + 红/绿证据（CLI）
# --------------------------------------------------------------------------


def test_missing_is_null():
    # 纯白图：四项都找不到 → 全 null，退出码 0（缺测不是失败）。
    img = _save(Image.new("RGB", (400, 320), (255, 255, 255)), _tmp("empty"))
    out = pp.run(_ns(image=img, platform="mac"))
    assert out["bubble_padding"] is None
    assert out["composer_height"] is None
    assert out["about_icon_box"] is None
    assert out["about_icon_glyph"] is None


def test_cli_wrong_expect_goes_red():
    img = _bubble_image(pad=12)
    p = _run_cli(img, "--measure", "bubble-pad", "--expect-bubble-pad", "20")
    assert p.returncode == 1, p.stderr
    assert "FAIL bubble_padding" in p.stderr, p.stderr


def test_cli_right_expect_goes_green():
    img = _bubble_image(pad=12)
    p = _run_cli(img, "--measure", "bubble-pad", "--expect-bubble-pad", "12")
    assert p.returncode == 0, p.stderr
    assert "PASS bubble_padding" in p.stderr, p.stderr
