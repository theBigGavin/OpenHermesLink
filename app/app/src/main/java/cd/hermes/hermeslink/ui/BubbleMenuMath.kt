package cd.hermes.hermeslink.ui

/**
 * M-439: menu placement math for the chat bubble's long-press menu, with no Compose dependency so it
 * can be unit-tested off-device.
 *
 * `combinedClickable` never reports the press position and the old `DropdownMenu` had no offset, so
 * the menu anchored to the bubble and opened over it instead of under the finger. Two rules now:
 * the menu's top-left lands on the press point, and near an edge it is pulled back inside the
 * viewport. Both are plain arithmetic, which is exactly what was missing.
 */
internal data class MenuPoint(val x: Float, val y: Float)

/**
 * Offset to add to the DropdownMenu's anchor so its top-left lands on the press point.
 *
 * Material3 places the menu's top-left at `(anchor.left + offset.x, anchor.bottom + offset.y)`, so
 * the offset is simply the press point minus the anchor's bottom-left corner, in one coordinate
 * space.
 */
internal fun menuOffsetPx(press: MenuPoint, anchorBottomLeft: MenuPoint): MenuPoint =
    MenuPoint(press.x - anchorBottomLeft.x, press.y - anchorBottomLeft.y)

/**
 * Clamp a desired menu top-left so a menu of `menuWidth` x `menuHeight` stays inside a
 * `viewportWidth` x `viewportHeight` window, at least [margin] px from every edge.
 *
 * A size of 0 (the menu is not measured yet on the first frame) clamps only to the margin — the
 * safe direction: Material3's own position provider re-clamps once the real size is known, so a
 * stale 0 must not push the menu to a corner.
 */
internal fun clampMenuTopLeft(
    desired: MenuPoint,
    menuWidth: Float,
    menuHeight: Float,
    viewportWidth: Float,
    viewportHeight: Float,
    margin: Float,
): MenuPoint {
    val maxX = (viewportWidth - menuWidth - margin).coerceAtLeast(margin)
    val maxY = (viewportHeight - menuHeight - margin).coerceAtLeast(margin)
    return MenuPoint(
        desired.x.coerceIn(margin, maxX),
        desired.y.coerceIn(margin, maxY),
    )
}
