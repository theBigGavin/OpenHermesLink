package cd.hermes.hermeslink

/**
 * The full-screen image viewer's pan geometry (A-386), kept out of the composable so a unit test can
 * pin it: "can a tall picture be dragged to its top and bottom edge?" is arithmetic, not something
 * to eyeball on a device.
 *
 * The picture is drawn aspect-fitted (`ContentScale.Fit`), so the visible content is
 * `min(viewW / imageW, viewH / imageH) * scale` of the original on each axis. The old code used
 * `viewW * (scale - 1) / 2` for BOTH axes, which is only right for a picture whose fitted width
 * fills the viewport: a tall (portrait) picture then could not reach its top/bottom edge, and a wide
 * one could be dragged sideways past its own edge. This is the same arithmetic as the mac
 * `PreviewPannable` (macos/Sources/HermesLink/ImagePreview.swift) so both ends agree.
 */

/** How far the picture can be dragged from centre, per axis, in px; 0 = that axis fully fits. */
data class ZoomBounds(val x: Float, val y: Float)

/**
 * Half the overflow of the aspect-fitted content over the viewport, per axis.
 *
 * `imageW`/`imageH` are the decoded picture's pixel size; `viewW`/`viewH` the on-screen box; `scale`
 * the zoom factor. A degenerate size (bytes not loaded yet) is not pannable — (0, 0) — rather than a
 * divide-by-zero.
 */
fun zoomBounds(imageW: Float, imageH: Float, viewW: Float, viewH: Float, scale: Float): ZoomBounds {
    if (imageW <= 0f || imageH <= 0f || viewW <= 0f || viewH <= 0f) return ZoomBounds(0f, 0f)
    val fit = minOf(viewW / imageW, viewH / imageH)
    val contentW = imageW * fit * scale
    val contentH = imageH * fit * scale
    return ZoomBounds(
        x = maxOf(0f, (contentW - viewW) / 2f),
        y = maxOf(0f, (contentH - viewH) / 2f),
    )
}
