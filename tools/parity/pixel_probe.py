#!/usr/bin/env python3
"""像素探针：从一张截图里读出三项真机几何读数（M-1 / M-2m）。

它回答的问题只有一个：**Mac 与 Android 的「气泡内边距 / 输入框高 / 关于页图标」各自是多少**，
而且是从截图像素里量出来的，不是看源码常量、也不是肉眼量。M-2i…M-2l 的三处数字此前只有
人工在截图与 `uiautomator dump` 上量的读数，没有进门禁——本脚本把那几次手量变成机器读数。

读什么（四项，全部走「颜色过渡找边界」，不写死坐标）：

  bubble_padding   气泡文字到气泡左边缘的水平留白（Mac 12pt ↔ Android 11.9dp）
  composer_height  输入条输入框的高度（Mac 56pt ↔ Android 56.1dp）
  about_icon_box   关于页图标的底色圆角方块边长（72pt ↔ 71.9dp）
  about_icon_glyph 方块内的前景图标边长（56pt ↔ 56.1dp）

像素/点比：mac 由 `--scale` 给（默认 1.0），android 由 `--density` 算（scale = density/160）。

方法（每一项都这样，这是 v2 的核心修正）：
  1. 用结构锚点框出候选区域（区域是相对比例，不是写死坐标；锚点说明为什么在暗/亮下成立）；
  2. 在区域里按目标色求掩码，再取**最大连通分量**（不是整区域 bbox——上一版就是栽在整图
     bbox 上：单像素噪声就把包围盒拉到 1355px 宽，读数是垃圾）；
  3. 色差阈值从窄到宽扫一遍，连通分量的 bbox 随阈值变化：取出现次数最多的那个稳定尺寸
     （plateau）作为读数，其余漂移的最大幅度就是 `uncertainty`。找不到稳定平台 = 返回 null，
     并且**不瞎报不确定度**。

找不到可量对象时，那一项输出 `null`，但退出码仍是 0（缺测不是失败，别把缺测当绿——
绿/红由调用方 `pixel_parity.sh` 按 ≤2 差额与「缺测=失败」的语义另行判）。

用法：

    python3 tools/parity/pixel_probe.py --image shot.png --platform mac
    python3 tools/parity/pixel_probe.py --image a.png --platform android --density 478
    python3 tools/parity/pixel_probe.py --image shot.png --platform mac \
        --expect-bubble-pad 12 --expect-composer 56 --expect-about-box 72 --expect-about-glyph 56

输出：JSON（stdout）。`px` = 截图像素，`pt`/`dp` = 逻辑点，`uncertainty_px` = 边界不确定度。
带 `--expect-*` 时额外在 stderr 打印 `PASS/FAIL <项> — 详情` 行，并按比较结果定退出码。

退出码：0 = 成功（含缺测 null）；1 = 有超出期望的项；2 = 硬错误（图打不开/参数错）。

依赖：Pillow + numpy（本仓网关门禁环境已装；见 README 口径一节）。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, deque

import numpy as np
from PIL import Image

# --------------------------------------------------------------------------
# 颜色与主题
# --------------------------------------------------------------------------

# 设计 token 的 RGB（DesignTokens.swift / MacMetrics.swift / Kotlin 同一组值）。
# about 图标底色 #0E1A2B 是固定的产品色，**不随主题变**；其余随主题取。
# 这些只是默认值，真机截图若有偏差可用 --*-color 覆盖。
ABOUT_BOX = (0x0E, 0x1A, 0x2B)  # AboutMetrics.iconBackground，主题无关

THEME_COLORS = {
    # 亮色：surface #FFFFFF / onSurface #1A1C1A / primaryContainer #DFF5D2 /
    #        outlineVariant #DDE3DB / surfaceContainer #F4F6F3
    "light": {
        "bubble_mine": (0xDF, 0xF5, 0xD2),     # 我方气泡 = primaryContainer
        "bubble_theirs": (0xDD, 0xE3, 0xDB),   # 对方气泡 = outlineVariant
        "on_surface": (0x1A, 0x1C, 0x1A),      # 气泡正文
        "on_surface_variant": (0x5C, 0x61, 0x5C),  # = Android 输入框描边（outline 角色）
        "surface": (0xFF, 0xFF, 0xFF),         # 表面
        "surface_container": (0xF4, 0xF6, 0xF3),  # 输入框透明容器透出的底色
        "outline": (0xDD, 0xE3, 0xDB),         # Mac 输入框描边 = outlineVariant
    },
    # 暗色：surface #111311 / onSurface #E2E3E0 / primaryContainer #2C4A24 /
    #        outlineVariant #2E332E / surfaceContainer #1B1E1B
    "dark": {
        "bubble_mine": (0x2C, 0x4A, 0x24),
        "bubble_theirs": (0x2E, 0x33, 0x2E),
        "on_surface": (0xE2, 0xE3, 0xE0),
        "on_surface_variant": (0xC0, 0xC6, 0xBF),  # Android 输入框描边（outline 角色）
        "surface": (0x11, 0x13, 0x11),
        "surface_container": (0x1B, 0x1E, 0x1B),
        "outline": (0x2E, 0x33, 0x2E),         # Mac 输入框描边 = outlineVariant
    },
}

# 关于页图标底色的已知坑：暗色下它 #0E1A2B(14,26,43) 与页面底 (40,44,52) 很接近
# （欧氏距离 ≈33）。阈值 3–5 时方框会因抗锯齿边缘被排掉而缩到 70，阈值 ≥8 才稳定在
# 72。v2 用「最大连通分量 + 平台扫描」：方框是唯一一个连成闭环的大块，单像素噪声
# 与抗锯齿缩边都不再能左右读数。


def parse_hex(s: str) -> tuple[int, int, int]:
    s = s.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        raise SystemExit(f"颜色必须是 #RRGGBB：{s!r}")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def detect_theme(rgb: np.ndarray) -> str:
    """按全图平均亮度判主题：>128 亮，否则暗。只作 --theme auto 的兜底；
    门禁应先读 OS 主题（mac defaults / android uimode night）再用 --theme 显式传，
    不要让一张深色聊天截图把亮色主题误判成暗。"""
    lum = float(rgb.mean())
    return "dark" if lum < 128 else "light"


# --------------------------------------------------------------------------
# 像素原语
# --------------------------------------------------------------------------


def _region_box(rgb: np.ndarray, region: tuple[int, int, int, int]):
    """把 (x, y, w, h) 像素区域夹进图内，返回 (子数组, 原点 x, 原点 y)。"""
    h, w = rgb.shape[:2]
    x, y, rw, rh = region
    x = max(0, min(w - 1, int(x)))
    y = max(0, min(h - 1, int(y)))
    x1 = min(w, int(x + rw))
    y1 = min(h, int(y + rh))
    return rgb[y:y1, x:x1], x, y


def _dist(sub: np.ndarray, target: tuple[int, int, int]) -> np.ndarray:
    """子数组每个像素到目标色的欧氏距离（H×W float）。"""
    t = np.asarray(target, dtype=np.int32)
    d = sub.astype(np.int32) - t
    return np.sqrt((d * d).sum(axis=2).astype(np.float64))


def _components(mask: np.ndarray, min_area: int) -> list[tuple[int, int, int, int, int]]:
    """mask（H×W bool）的 4-连通分量，返回按面积降序的 (area, minx, miny, maxx, maxy)。

    min_area：面积低于它的分量直接丢弃（滤掉 1~2 像素的噪声，别让它把 bbox 拉大）。
    只遍历前景像素做 BFS，前景小（目标色块只有几千像素）时很快；所以调用方必须先把
    区域收窄、把 min_area 设到足够大，避免对整页白底做 BFS。
    """
    h, w = mask.shape
    ys, xs = np.where(mask)
    if len(ys) < min_area:
        return []
    label = np.full((h, w), -1, dtype=np.int32)
    comps: list[tuple[int, int, int, int, int]] = []
    for i in range(len(ys)):
        y0 = int(ys[i])
        x0 = int(xs[i])
        if label[y0, x0] >= 0:
            continue
        cid = len(comps)
        q = deque([(y0, x0)])
        label[y0, x0] = cid
        minx = maxx = x0
        miny = maxy = y0
        area = 0
        while q:
            cy, cx = q.popleft()
            area += 1
            if cx < minx:
                minx = cx
            if cx > maxx:
                maxx = cx
            if cy < miny:
                miny = cy
            if cy > maxy:
                maxy = cy
            if cy > 0 and mask[cy - 1, cx] and label[cy - 1, cx] < 0:
                label[cy - 1, cx] = cid
                q.append((cy - 1, cx))
            if cy < h - 1 and mask[cy + 1, cx] and label[cy + 1, cx] < 0:
                label[cy + 1, cx] = cid
                q.append((cy + 1, cx))
            if cx > 0 and mask[cy, cx - 1] and label[cy, cx - 1] < 0:
                label[cy, cx - 1] = cid
                q.append((cy, cx - 1))
            if cx < w - 1 and mask[cy, cx + 1] and label[cy, cx + 1] < 0:
                label[cy, cx + 1] = cid
                q.append((cy, cx + 1))
        comps.append((area, minx, miny, maxx, maxy))
    comps = [c for c in comps if c[0] >= min_area]
    comps.sort(reverse=True)
    return comps


def _plateau(sizes: list[tuple[int, int]]) -> tuple[int, int, float]:
    """从 (w, h) 序列里取众数作为稳定读数，uncertainty = 相对众数的最大漂移。"""
    if not sizes:
        raise ValueError("empty sizes")
    cnt = Counter(sizes)
    (mw, mh), _ = cnt.most_common(1)[0]
    unc = max(max(abs(w - mw), abs(h - mh)) for w, h in sizes)
    return mw, mh, float(unc)


def measure_rect(rgb: np.ndarray, target: tuple[int, int, int],
                 region: tuple[int, int, int, int],
                 tol_min: int = 2, tol_max: int = 30, min_area: int = 200,
                 aspect_square: bool = False,
                 min_side: int = 0, max_side: int = 0) -> dict | None:
    """在区域内量「目标色」最大连通分量的轴对齐包围盒，附阈值扫幅不确定度。

    与 v1 的区别：**不是整区域 bbox，而是最大连通分量**。单像素噪声（距离碰巧够近的
    一个点）在 bbox 里会把左右拉到图边缘；连通分量 + min_area 直接把它滤掉。

    返回 {"left","top","right","bottom","w","h","uncertainty"}；区域里没有足够大的
    目标色块则 None。uncertainty = 各阈值下分量 bbox 相对众数的最大漂移。
    aspect_square=True 时额外要求分量接近正方形（|w-h| ≤ 2），用于关于页图标这类
    必须是方块的场景，避免把一条横线/竖线当成方块。
    min_side / max_side（px）：分量边长必须落在 [min_side, max_side]，把「碰巧同色但
    尺寸不对」的别的控件排掉（聊天页的深色头像不会冒充 72pt 的关于页图标）。
    """
    sub, ox, oy = _region_box(rgb, region)
    if sub.size == 0:
        return None
    dist = _dist(sub, target)
    results: list[tuple[int, int, int, int, int, int]] = []
    for tol in range(tol_min, tol_max + 1):
        comps = _components(dist <= tol, min_area)
        if not comps:
            continue
        area, minx, miny, maxx, maxy = comps[0]
        w = maxx - minx + 1
        h = maxy - miny + 1
        if aspect_square and abs(w - h) > 2:
            continue
        if min_side and (w < min_side or h < min_side):
            continue
        if max_side and (w > max_side or h > max_side):
            continue
        results.append((w, h, ox + minx, oy + miny, ox + maxx + 1, oy + maxy + 1))
    if not results:
        return None
    mw, mh, unc = _plateau([(r[0], r[1]) for r in results])
    ref = next(r for r in results if r[0] == mw and r[1] == mh)
    return {"left": ref[2], "top": ref[3], "right": ref[4], "bottom": ref[5],
            "w": mw, "h": mh, "uncertainty": unc}


# --------------------------------------------------------------------------
# 结构锚点（区域是相对比例；为什么在暗/亮下都成立写在注释里）
# --------------------------------------------------------------------------


def _about_region(rgb: np.ndarray) -> tuple[int, int, int, int]:
    """关于页图标：页面上部 70%、整宽。图标底色 #0E1A2B 是主题无关的固定色，只在
    关于页顶部出现一次；暗/亮下页面其余部分都不会出现这个色（暗底 (40,44,52) 距离 33，
    亮底白距离更大）。留 70% 是因为 Android 的状态栏 + 顶栏把内容推到 ~40% 处才开始，
    图标不在「上部 45%」里；连通分量 + min_area 再滤掉噪声。"""
    h, w = rgb.shape[:2]
    return (0, 0, w, int(h * 0.70))


def _composer_region(rgb: np.ndarray) -> tuple[int, int, int, int]:
    """输入条：窗口底部 25%、右半（排除最左的导航栏/会话列表，它们有自己近似的底色，
    会污染输入框底色的连通分量）。输入框恒钉在聊天窗底，且被 12pt 外边距包着；暗/亮下
    它都在最下面这一条，与上方消息滚动区天然分开。"""
    h, w = rgb.shape[:2]
    return (int(w * 0.35), int(h * 0.75), int(w * 0.65), int(h * 0.25))


def _bubble_region(rgb: np.ndarray) -> tuple[int, int, int, int]:
    """气泡：中部 12%–80% 高度、整宽。顶部 12% 排掉标题栏/横幅，底部 20% 排掉输入条。
    我方气泡底色（primaryContainer）只出现在消息滚动区；左侧会话栏若有个别同色小点
    （状态点/头像），会被 measure_rect 的 min_area 滤掉，最大连通分量仍是消息区里那个
    气泡（我方气泡右对齐，整宽区域不会把它的左缘裁掉）。"""
    h, w = rgb.shape[:2]
    return (0, int(h * 0.12), w, int(h * 0.68))


# --------------------------------------------------------------------------
# 四项读数
# --------------------------------------------------------------------------


def measure_bubble_padding(rgb: np.ndarray, fill: tuple[int, int, int],
                           text: tuple[int, int, int]) -> dict | None:
    """气泡内边距 = 气泡底色左边缘 − 气泡内文字左边缘。

    锚点：中部消息区（_bubble_region），按我方气泡底色找最大连通分量（一个气泡），再在
    气泡 bbox 内找正文色（onSurface）的最左像素。两条色带在暗/亮下都成立：primaryContainer
    与 onSurface 是独立 token，一个管底、一个管字，不随主题互换。
    """
    bubble = measure_rect(rgb, fill, _bubble_region(rgb), tol_min=2, tol_max=20, min_area=300)
    if bubble is None:
        return None
    sub, ox, oy = _region_box(rgb, (bubble["left"], bubble["top"],
                                    bubble["right"] - bubble["left"],
                                    bubble["bottom"] - bubble["top"]))
    dist_text = _dist(sub, text)
    dist_fill = _dist(sub, fill)
    # 正文 = 「离文字色比离气泡底更近」的像素，不是「离文字色 ≤ 固定阈值」。抗锯齿的字迹边缘
    # 是文字色与气泡底的混合，离纯文字色还差很远（771 真机截图左缘那点距离 ~140），固定阈值
    # 会把它漏掉、把左缘量偏 1px。用「离谁更近」把 50% 覆盖点当几何左缘，k 扫幅如实给不确定度。
    lefts = []
    for k in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.5, 2.0):
        mask = dist_text < dist_fill * k
        if mask.any():
            lefts.append(int(np.where(mask)[1].min()))
    if not lefts:
        return None
    mode = Counter(lefts).most_common(1)[0][0]
    t_unc = max(abs(l - mode) for l in lefts)
    pad_px = (ox + mode) - bubble["left"]
    unc = max(bubble["uncertainty"], float(t_unc))
    return {"px": float(pad_px), "uncertainty_px": unc}


def measure_composer_height(rgb: np.ndarray, fill: tuple[int, int, int],
                            outline: tuple[int, int, int] | None,
                            platform: str = "mac",
                            scale: float = 1.0) -> dict | None:
    """输入框高度 = 输入条里那个圆角矩形的**外框**高（含描边），不是填色、不是整区 bbox。

    Mac：输入框是 `.background(surface)` + `.overlay(stroke(outlineVariant))`，fill 是
    实心色、描边 1px 包在外圈。窄阈量 fill 只有 54（描边上下各吃 1px），外框才是 56。
    所以先量 fill，再把「fill+描边」这层稳定外框（阈值扫幅里吞掉页面底之前最外一层）
    取作读数，见 `_mac_field_frame`。

    Android：OutlinedTextField 容器透明，fill 透出的是父层 surfaceContainer（= 整个
    页面底，不是输入框），量 fill 会得到整页 bbox；所以 Android 量**描边**（outline =
    onSurfaceVariant），描边是一条闭合圆角矩形，它的外框高就是字段高（56dp ≈ 174px @496）。

    两端字段描边 token 本就不一样：Mac 用 outlineVariant、Android 用 onSurfaceVariant
    （DesignTokens.swift / ui/DesignTokens.kt），调用方按平台传对色。
    """
    region = _composer_region(rgb)
    if platform == "android":
        if outline is None:
            return None
        rect = measure_rect(rgb, outline, region, tol_min=2, tol_max=8, min_area=500)
        if rect is None:
            return None
        return {"px": float(rect["h"]), "uncertainty_px": rect["uncertainty"]}
    # fill 色铺满整个区域 = 这是页面底色本身，不是输入框（纯白图/纯底色图会走到这里）。
    sub, _, _ = _region_box(rgb, region)
    if float((_dist(sub, fill) <= 8).mean()) >= 0.90:
        return None
    rect = measure_rect(rgb, fill, region, tol_min=2, tol_max=8, min_area=500)
    if rect is None:
        return None
    h, unc = _mac_field_frame(rgb, fill, region)
    return {"px": float(h), "uncertainty_px": unc}


def _mac_field_frame(rgb: np.ndarray, fill: tuple[int, int, int],
                     region: tuple[int, int, int, int]) -> tuple[int, float]:
    """mac 输入框的外框高（含 1px 描边）与不确定度。

    fill 的连通分量在窄阈下只有填色（54），略宽一点会把外圈 1px 描边一并收进来（56），
    再宽就与页面底连成一片（面积突增）。这里扫「到 fill 的色距」阈值，把「面积突增
    那一刻之前最外层稳定高度」当作外框：外框在扫幅里是连续一大段稳定的 56，随后面积
    突然翻倍（吞掉页面底）即停。返回 (外框高, 最外层平台内的最大漂移)。
    """
    sub, ox, oy = _region_box(rgb, region)
    dist = _dist(sub, fill)
    seq: list[tuple[int, int, int]] = []  # (tol, area, height)
    for tol in range(2, 70):
        comps = _components(dist <= tol, 400)
        if not comps:
            continue
        area, mnx, mny, mxx, mxy = comps[0]
        seq.append((tol, area, mxy - mny + 1))
    if not seq:
        return 0, 0.0
    cut = len(seq)
    for i in range(1, len(seq)):
        # 面积在一步里暴涨（>1.3 倍）= 分量吞掉了页面底。描边纳入只增 ~4% 面积，
        # 页面底并入则近翻倍（实测 1.57x~2.06x），1.3 倍把它们稳稳分开。
        if seq[i][1] >= seq[i - 1][1] * 1.3:
            cut = i
            break
    frame = seq[:cut]
    h = frame[-1][2]
    j = len(frame) - 1
    while j > 0 and frame[j - 1][2] == h:
        j -= 1
    unc = max(abs(f[2] - h) for f in frame[j:])
    return h, float(unc)


def measure_about_icon(rgb: np.ndarray, box_color: tuple[int, int, int],
                       glyph_color: tuple[int, int, int] | None,
                       scale: float = 1.0) -> tuple[dict | None, dict | None]:
    """关于页图标：返回 (box 读数, glyph 读数)。

    box = 上部区域里 box_color（#0E1A2B）最大连通分量的边长（方块的描边/底色是一个闭环，
    连成一块；单像素噪声被 min_area 滤掉，尺寸不对的同色控件被 min_side/max_side 滤掉——
    图标是 72pt/dp，所以按 72*scale 锁尺寸）。glyph = box 内「与底色差异足够大」的像素
    包围盒边长（前景图标是打包的 AppIcon.icns，颜色多、没法用单一色；glyph 定义为
    「box 内非底色的像素」，暗/亮下都成立，因为底色固定 #0E1A2B）。"""
    # 图标是 72pt/dp（AboutMetrics.iconBox / Android AboutHeader 同值），按 scale 换算成 px，
    # 留 ±30% 余量吸收抗锯齿与真机四舍五入。
    box_side = int(round(72 * scale))
    lo, hi = int(box_side * 0.7), int(box_side * 1.35)
    box = measure_rect(rgb, box_color, _about_region(rgb),
                       tol_min=2, tol_max=30, min_area=300, aspect_square=True,
                       min_side=lo, max_side=hi)
    if box is None:
        return None, None
    glyph = None
    sub, ox, oy = _region_box(rgb, (box["left"], box["top"],
                                    box["right"] - box["left"],
                                    box["bottom"] - box["top"]))
    d = _dist(sub, box_color)
    # glyph = box 内「非底色」像素的最大连通分量。底色的描边/填充是一个闭环，把前景图标
    # 与外面的页面底隔开；所以在 box 内做「离底色 > 8」的连通分量，最大那一块就是图标
    # （圆角外露出的页面底是四个小角，面积远小于 56×56 的图标）。
    if glyph_color is None:
        gcomps = _components(d > 8, min_area=100)
        if gcomps:
            _, gminx, gminy, gmaxx, gmaxy = gcomps[0]
            glyph = {"px": float((gmaxx - gminx + 1)), "uncertainty_px": box["uncertainty"]}
    elif glyph_color is not None:
        g = measure_rect(rgb, glyph_color, (box["left"], box["top"],
                                            box["right"] - box["left"],
                                            box["bottom"] - box["top"]),
                         tol_min=2, tol_max=20, min_area=50)
        if g is not None:
            glyph = {"px": float(g["w"]), "uncertainty_px": g["uncertainty"]}
    box_out = {"px": float(box["w"]), "uncertainty_px": box["uncertainty"]}
    return box_out, glyph


# --------------------------------------------------------------------------
# 组装与输出
# --------------------------------------------------------------------------


def _unit_val(px: float, scale: float) -> float:
    return px / scale


def run(args) -> dict:
    rgb = np.asarray(Image.open(args.image).convert("RGB"), dtype=np.uint8)
    theme = args.theme if args.theme != "auto" else detect_theme(rgb)
    scale = args.scale if args.platform == "mac" else (args.density / 160.0)
    unit = "pt" if args.platform == "mac" else "dp"
    tc = THEME_COLORS[theme]

    bubble_fill = parse_hex(args.bubble_fill) if args.bubble_fill else tc["bubble_mine"]
    bubble_text = parse_hex(args.bubble_text) if args.bubble_text else tc["on_surface"]
    # 输入框底色 = surface（Mac 显式 `.background(surface)`）。Android 的 OutlinedTextField
    # 容器透明，量的是描边不是底色，所以这里只按 Mac 语义取 surface；Android 分支不会用它。
    composer_fill = parse_hex(args.composer_color) if args.composer_color else tc["surface"]
    composer_outline = parse_hex(args.composer_outline) if args.composer_outline else (
        tc["on_surface_variant"] if args.platform == "android" else tc["outline"])
    about_box = parse_hex(args.about_box_color) if args.about_box_color else ABOUT_BOX
    about_glyph = parse_hex(args.about_glyph_color) if args.about_glyph_color else None

    out: dict = {"platform": args.platform, "theme": theme,
                 "px_per_unit": scale, "unit": unit}

    def put(name: str, m: dict | None):
        if m is None:
            out[name] = None
            return
        out[name] = {"px": round(m["px"], 2),
                     unit: round(_unit_val(m["px"], scale), 2),
                     "uncertainty_px": round(m["uncertainty_px"], 2)}

    measures = args.measure.split(",")
    if "bubble-pad" in measures:
        put("bubble_padding", measure_bubble_padding(rgb, bubble_fill, bubble_text))
    if "composer" in measures:
        put("composer_height", measure_composer_height(rgb, composer_fill, composer_outline,
                                                      args.platform, scale))
    if "about-box" in measures or "about-glyph" in measures:
        box, glyph = measure_about_icon(rgb, about_box, about_glyph, scale)
        if "about-box" in measures:
            put("about_icon_box", box)
        if "about-glyph" in measures:
            put("about_icon_glyph", glyph)

    # 期望比较（--expect-*）：只在探针层面做红/绿证据，真正的跨端 ≤2 判据在 pixel_parity.sh。
    compares = []
    expect_map = {
        "bubble_padding": args.expect_bubble_pad,
        "composer_height": args.expect_composer,
        "about_icon_box": args.expect_about_box,
        "about_icon_glyph": args.expect_about_glyph,
    }
    for name, exp in expect_map.items():
        if exp is None:
            continue
        got = out.get(name)
        if got is None:
            compares.append({"metric": name, "expected": exp, "measured": None,
                             "delta": None, "status": "MISSING"})
            continue
        measured = got[unit]
        delta = measured - exp
        status = "PASS" if abs(delta) <= args.tolerance else "FAIL"
        compares.append({"metric": name, "expected": exp, "measured": measured,
                         "delta": round(delta, 2), "status": status})
    if compares:
        out["comparison"] = compares
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从截图里读 Mac/Android 三项几何读数")
    ap.add_argument("--image", required=True, help="截图 PNG 路径")
    ap.add_argument("--platform", required=True, choices=("mac", "android"))
    ap.add_argument("--scale", type=float, default=1.0, help="mac 的 px/pt（默认 1.0）")
    ap.add_argument("--density", type=float, default=160.0, help="android 的 dpi（scale=density/160）")
    ap.add_argument("--theme", choices=("auto", "light", "dark"), default="auto")
    ap.add_argument("--measure", default="bubble-pad,composer,about-box,about-glyph",
                    help="逗号分隔：bubble-pad,composer,about-box,about-glyph")
    ap.add_argument("--tolerance", type=float, default=2.0, help="比较允许的最大差额（pt/dp）")
    ap.add_argument("--expect-bubble-pad", type=float)
    ap.add_argument("--expect-composer", type=float)
    ap.add_argument("--expect-about-box", type=float)
    ap.add_argument("--expect-about-glyph", type=float)
    ap.add_argument("--bubble-fill", help="我方气泡底色 #RRGGBB（默认按主题）")
    ap.add_argument("--bubble-text", help="气泡正文色 #RRGGBB（默认按主题）")
    ap.add_argument("--composer-color", help="输入框底色 #RRGGBB（默认按主题）")
    ap.add_argument("--composer-outline", help="输入框描边色 #RRGGBB（默认按主题）")
    ap.add_argument("--about-box-color", help="图标底色 #RRGGBB（默认 #0E1A2B）")
    ap.add_argument("--about-glyph-color", help="图标前景色 #RRGGBB（默认自动=非底色）")
    args = ap.parse_args(argv)

    try:
        out = run(args)
    except (OSError, ValueError) as e:
        print(f"pixel_probe 硬错误：{e}", file=sys.stderr)
        return 2

    print(json.dumps(out, ensure_ascii=False, indent=2))
    any_fail = False
    for c in out.get("comparison", []):
        if c["status"] == "FAIL":
            any_fail = True
            print(f"FAIL {c['metric']} — 实测 {c['measured']} vs 期望 {c['expected']}"
                  f"（Δ{c['delta']:+}）", file=sys.stderr)
        elif c["status"] == "PASS":
            print(f"PASS {c['metric']} — 实测 {c['measured']} vs 期望 {c['expected']}"
                  f"（Δ{c['delta']:+}）", file=sys.stderr)
        else:
            print(f"MISSING {c['metric']} — 未量到（缺测）", file=sys.stderr)
    return 1 if any_fail else 0


if __name__ == "__main__":
    sys.exit(main())
