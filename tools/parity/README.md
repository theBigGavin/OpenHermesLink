# tools/parity —— Mac ↔ Android 版式/几何对照

这一目录装的是「两端几何到底差多少」的可复跑读数，不靠肉眼量、不靠源码常量猜。

| 文件 | 作用 | 数据来源 |
|---|---|---|
| `compare_layout.py` | 版式并排对照（栏宽/行高/气泡/内边距） | AX 树 + `uiautomator dump`（运行时读数） |
| `pixel_probe.py` | 三项真机几何的**像素**读数（见下） | 截图 PNG（颜色过渡找边界） |
| `tests/test_pixel_probe.py` | 探针单测（合成 PNG，不依赖真机/网络） | — |

## pixel_probe.py —— 三项几何的像素读数（M-1 / M-2m）

### 口径

读四项，全部走「颜色过渡找边界」，不写死坐标：

| 读数 | 含义 | Mac（pt） | Android（dp） |
|---|---|---|---|
| `bubble_padding` | 气泡文字到气泡左边缘的水平留白 | 12 | 11.9 |
| `composer_height` | 输入条输入框高度 | 56 | 56.1 |
| `about_icon_box` | 关于页图标底色圆角方块边长 | 72 | 71.9 |
| `about_icon_glyph` | 方块内前景图标边长 | 56 | 56.1 |

像素/点比：mac 由 `--scale`（m1 截图 1:1，默认 1.0），android 由 `--density`（scale = density/160）。

每个读数带 `uncertainty_px`：找边界用的色差阈值从窄到宽扫一遍，包围盒随阈值漂移的幅度就是
不确定度。纯色硬边 ≈0；真机截图有抗锯齿边缘，±1px 量级。关于页图标在暗色下是个已知坑——
底色 `#0E1A2B` 与页面底 `(40,44,52)` 接近，阈值 3–5 时方框缩到 70×70、≥8 才稳定 72×72，
所以它的 `uncertainty_px` 会如实写成 2，不是把阈值调低去"凑"成 0。

### 怎么跑

```bash
# 单张截图（聊天页量气泡+输入框，关于页量图标）
python3 tools/parity/pixel_probe.py --image shot.png --platform mac
python3 tools/parity/pixel_probe.py --image a.png --platform android --density 478

# 带期望（红/绿证据）：期望写错必须 FAIL、退出码 1
python3 tools/parity/pixel_probe.py --image shot.png --platform mac \
    --measure bubble-pad --expect-bubble-pad 20     # FAIL（实测 12 vs 20）
python3 tools/parity/pixel_probe.py --image shot.png --platform mac \
    --measure bubble-pad --expect-bubble-pad 12     # PASS

# 单测（合成 PNG，不碰真机）
python3 -m pytest tools/parity/tests -q
```

输出是 JSON（stdout）：每项 `{px, pt|dp, uncertainty_px}`，找不到对象时该项为 `null`。

### 缺测语义

「找不到可量对象」输出 `null` 且**退出码仍是 0**——缺测不是失败，别把缺测当绿。绿/红由调用方
（`hermeslink-infra/ops/checks/pixel_parity.sh`）按 ≤2 差额判，且缺测在那里是**失败**（退出码 2）。

### 主题判据

探针自带亮/暗两套色表（`DesignTokens.swift` / `MacMetrics.swift` / Kotlin 同值），`--theme` 默认
`auto`（按全图平均亮度猜），但**门禁必须显式传**：auto 会被一张深色聊天截图带偏。门禁先读两端
OS 主题（mac `defaults read -g AppleInterfaceStyle`、android `adb shell cmd uimode night`），
两端不一致时输出 `theme_pair=dark/light` 并记 `not_comparable`（颜色语境不可比），几何仍照常比
——几何不随主题变，只是色表不同。

## 依赖

`pixel_probe.py` 依赖 Pillow + numpy（本仓门禁环境已装）。
