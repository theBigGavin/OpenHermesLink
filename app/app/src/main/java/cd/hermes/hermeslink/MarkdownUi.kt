package cd.hermes.hermeslink

import androidx.compose.foundation.clickable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.res.stringResource
import cd.hermes.hermeslink.R
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.Dp

private val CodeFont = FontFamily.Monospace

/**
 * Renders the Markdown subset parsed by [parseMarkdown]. Agents answer in Markdown by default, so
 * without this the chat showed literal `**`, `|---|` tables and `##` headings.
 */
@Composable
fun MarkdownText(
    text: String,
    style: TextStyle = MaterialTheme.typography.bodyMedium,
    color: Color = MaterialTheme.colorScheme.onSurface,
    /**
     * Tapping a block copies its own Markdown source. Code blocks also get a visible copy button,
     * because "copy the code" is the thing people actually want out of a chat.
     */
    onCopy: (String) -> Unit = {},
    /** Long-press anywhere in the bubble copies the whole message, not just the tapped block. */
    onCopyAll: (() -> Unit)? = null,
    /**
     * False while the bubble is in text-selection mode: the block-level gesture detector would
     * otherwise swallow the long-press that SelectionContainer needs to start a selection.
     */
    interactionsEnabled: Boolean = true,
) {
    val blocks = androidx.compose.runtime.remember(text) { parseMarkdown(text) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        blocks.forEach { block ->
            // combinedClickable rather than clickable: the long-press must reach the whole-bubble
            // copy even when it lands on a block, otherwise it only works on the bubble's padding.
            val copyable = if (!interactionsEnabled) {
                Modifier
            } else {
                Modifier.combinedClickable(
                    onClickLabel = stringResource(R.string.copy),
                    onLongClickLabel = stringResource(R.string.copy_message),
                    onLongClick = { onCopyAll?.invoke() },
                    onClick = { onCopy(block.rawText()) },
                )
            }
            when (block) {
                is MdBlock.Heading -> LinkableText(
                    block.text,
                    onCopyBlock = { onCopy(block.rawText()) },
                    onMenu = { onCopyAll?.invoke() },
                    interactionsEnabled = interactionsEnabled,
                    style = when (block.level) {
                        1 -> MaterialTheme.typography.titleLarge
                        2 -> MaterialTheme.typography.titleMedium
                        else -> MaterialTheme.typography.titleSmall
                    },
                    color = color,
                )

                is MdBlock.Paragraph -> LinkableText(
                    block.text,
                    style = style,
                    onCopyBlock = { onCopy(block.rawText()) },
                    onMenu = { onCopyAll?.invoke() },
                    interactionsEnabled = interactionsEnabled,
                    color = color,
                )

                is MdBlock.Bullet -> Column(
                    copyable,
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    block.items.forEach { item ->
                        Row {
                            Text("•", style = style, color = color)
                            Spacer(Modifier.width(6.dp))
                            LinkableText(
                                item, style, color,
                                onCopyBlock = { onCopy(block.rawText()) },
                                onMenu = { onCopyAll?.invoke() },
                                interactionsEnabled = interactionsEnabled,
                            )
                        }
                    }
                }

                is MdBlock.Numbered -> Column(
                    copyable,
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    block.items.forEachIndexed { index, item ->
                        Row {
                            Text("${index + 1}.", style = style, color = color)
                            Spacer(Modifier.width(6.dp))
                            LinkableText(
                                item, style, color,
                                onCopyBlock = { onCopy(block.rawText()) },
                                onMenu = { onCopyAll?.invoke() },
                                interactionsEnabled = interactionsEnabled,
                            )
                        }
                    }
                }

                is MdBlock.Quote -> Row(copyable.height(IntrinsicSize.Min)) {
                    Box(
                        Modifier
                            .width(3.dp)
                            .fillMaxHeight()
                            .background(color.copy(alpha = 0.35f))
                    )
                    Spacer(Modifier.width(Ux.spaceXs))
                    LinkableText(
                        block.text,
                        style = style,
                        color = color.copy(alpha = 0.8f),
                        onCopyBlock = { onCopy(block.rawText()) },
                        onMenu = { onCopyAll?.invoke() },
                        interactionsEnabled = interactionsEnabled,
                    )
                }

                is MdBlock.Code -> CodeBlock(
                    block = block,
                    style = style,
                    color = color,
                    onCopy = onCopy,
                    onCopyAll = onCopyAll,
                    interactionsEnabled = interactionsEnabled,
                )

                is MdBlock.Task -> Column(
                    copyable,
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    block.items.forEach { item ->
                        Row(verticalAlignment = Alignment.Top) {
                            Text(
                                if (item.done) "☑" else "☐",
                                style = style,
                                color = if (item.done) color.copy(alpha = 0.6f) else color,
                            )
                            Spacer(Modifier.width(6.dp))
                            LinkableText(
                                item.text, style,
                                color = if (item.done) color.copy(alpha = 0.6f) else color,
                                onCopyBlock = { onCopy(block.rawText()) },
                                onMenu = { onCopyAll?.invoke() },
                                interactionsEnabled = interactionsEnabled,
                            )
                        }
                    }
                }

                is MdBlock.Image -> cd.hermes.hermeslink.ui.RetryableAsyncImage(
                    url = block.url,
                    contentDescription = block.alt.ifBlank { null },
                    modifier = copyable.fillMaxWidth().heightIn(max = 220.dp),
                    contentScale = androidx.compose.ui.layout.ContentScale.Fit,
                )

                is MdBlock.Table -> Box(copyable) {
                    TableBlock(block, style, color, onCopy, onCopyAll, interactionsEnabled)
                }

                MdBlock.Rule -> HorizontalDivider(color = color.copy(alpha = 0.2f))
            }
        }
    }
}

/**
 * Pipe tables. A table is the one block that does not fit a phone-width bubble, so it keeps its
 * own natural column widths and scrolls sideways instead of squeezing every cell:
 * `| 指标 | 说明 |` with a sentence per cell used to wrap into six lines each, which reads as a
 * wall of text (owner, 2026-10-27). Column width follows the longest cell, clamped, and the whole
 * grid lives in a horizontal scroller, so a narrow table still fits and a wide one is readable.
 */
@Composable
private fun TableBlock(
    block: MdBlock.Table,
    style: TextStyle,
    color: Color,
    onCopy: (String) -> Unit = {},
    onCopyAll: (() -> Unit)? = null,
    interactionsEnabled: Boolean = true,
) {
    val columns = maxOf(block.header.size, block.rows.maxOfOrNull { it.size } ?: 0)
    if (columns == 0) return
    val widths = tableColumnWidths(block.header, block.rows, columns)
    val gridWidth = widths.fold(0.dp) { acc, w -> acc + w }
    val scroll = androidx.compose.foundation.rememberScrollState()
    val cellStyle = style
    Box(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(MaterialTheme.colorScheme.surfaceContainerHigh),
    ) {
        Column(
            Modifier
                .horizontalScroll(scroll)
                .padding(horizontal = Ux.spaceXs, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(Ux.space2xs),
        ) {
            Row(Modifier.width(gridWidth)) {
                repeat(columns) { c ->
                    val cell = block.header.getOrNull(c)
                    if (cell != null) {
                        LinkableText(
                            cell, cellStyle, color,
                            onCopyBlock = { onCopy(block.rawText()) },
                            onMenu = { onCopyAll?.invoke() },
                            interactionsEnabled = interactionsEnabled,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.width(widths[c]).padding(end = 6.dp),
                        )
                    } else {
                        Text(
                            AnnotatedString(""),
                            style = cellStyle,
                            fontWeight = FontWeight.SemiBold,
                            color = color,
                            modifier = Modifier.width(widths[c]).padding(end = 6.dp),
                        )
                    }
                }
            }
            HorizontalDivider(color = color.copy(alpha = 0.2f))
            block.rows.forEach { row ->
                Row(Modifier.width(gridWidth)) {
                    repeat(columns) { c ->
                        val cell = row.getOrNull(c)
                        if (cell != null) {
                            LinkableText(
                                cell, cellStyle, color,
                                onCopyBlock = { onCopy(block.rawText()) },
                                onMenu = { onCopyAll?.invoke() },
                                interactionsEnabled = interactionsEnabled,
                                modifier = Modifier.width(widths[c]).padding(end = 6.dp),
                            )
                        } else {
                            Text(
                                AnnotatedString(""),
                                style = cellStyle,
                                color = color,
                                modifier = Modifier.width(widths[c]).padding(end = 6.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}

/**
 * Natural width per column: the longest cell in the whole table, with a CJK glyph counted twice
 * (it is about twice as wide), clamped so a one-word column does not collapse and a paragraph cell
 * does not push the rest off the scroller.
 *
 * 口径本体是 [MdTableWidth]（跨端单一真源，M-427）：渲染与夹具断言同调一份，列宽漂移会同时红。
 * 这里只把「十分之一点」换成 Compose 的 Dp。
 */
private fun tableColumnWidths(
    header: List<String>,
    rows: List<List<String>>,
    columns: Int,
): List<Dp> = MdTableWidth.widthsTenths(header, rows, columns).map { (it / 10f).dp }

/** Inline spans turned into one AnnotatedString, using the bubble's own colour for body text. */
@Composable
private fun inlineOf(text: String, style: TextStyle, color: Color): AnnotatedString {
    val codeColor = MaterialTheme.colorScheme.tertiary
    val linkColor = MaterialTheme.colorScheme.primary
    return remember(text, color, codeColor, linkColor) {
        inlineAnnotatedString(text, color, codeColor, linkColor)
    }
}

/**
 * M-439 ②: the inline-code span carries **no background fill**, in every state.
 *
 * The old chip was a [SpanStyle.background]; Compose paints span backgrounds with the text, on top
 * of the selection highlight it draws first, so an opaque chip hid the highlight exactly on the
 * code spans ("选中含代码段时看不到高亮"). A fill toggled by selection mode would hide the highlight
 * in one state only — the same defect, just parked on the other state. So the fill is gone
 * altogether and the code run is set apart by its monospaced face and a distinct foreground, which
 * is what macOS does (Foundation's `.code` intent is a font change, no fill) — the selection
 * highlight therefore shows identically over code and over plain text.
 *
 * Kept non-composable (colours passed in) so the "no background in any state" rule is unit-tested
 * off-device — see `InlineCodeStyleTest`.
 */
internal fun inlineAnnotatedString(
    text: String,
    bodyColor: Color,
    codeColor: Color,
    linkColor: Color,
): AnnotatedString {
    val spans = parseInline(text)
    return buildAnnotatedString {
        spans.forEach { span ->
            val spanStyle = SpanStyle(
                fontWeight = if (span.bold) FontWeight.SemiBold else null,
                fontStyle = if (span.italic) FontStyle.Italic else null,
                fontFamily = if (span.code) CodeFont else null,
                // Deliberately no `background`: a fill would cover the selection highlight on code
                // spans. The code run is distinguished by font + colour instead.
                textDecoration = when {
                    span.strike -> TextDecoration.LineThrough
                    span.link != null -> TextDecoration.Underline
                    else -> null
                },
                color = when {
                    span.link != null -> linkColor
                    span.code -> codeColor
                    else -> bodyColor
                },
            )
            val url = span.link
            if (url != null) {
                // A plain string annotation, not LinkAnnotation: the Text composable's internal
                // link handler swallows the long-press and fires the click on release (measured
                // on device: holding a link opened the browser instead of the message menu).
                // LinkableText resolves the gesture itself.
                pushStringAnnotation(URL_TAG, url)
                withStyle(spanStyle) { append(span.text) }
                pop()
            } else {
                withStyle(spanStyle) { append(span.text) }
            }
        }
    }
}

private const val URL_TAG = "url"

/**
 * Body text whose links are tappable without fighting the bubble's copy/menu gestures.
 *
 * Gesture contract (report §13-②): tap a link → open the browser; tap anywhere else → copy the
 * block (the old combinedClickable behaviour). A link is a link: holding it does nothing — the
 * message menu lives on the non-link area. With `LinkAnnotation` the long-press never reached
 * the menu AND the link's internal clickable fired on release (measured on device: holding a
 * link opened the browser). Here one [detectTapGestures] owns the whole text, maps the offset
 * through the layout, and only navigates when the tap actually lands on a link span.
 */
@Composable
private fun LinkableText(
    text: String,
    style: TextStyle,
    color: Color,
    modifier: Modifier = Modifier,
    interactionsEnabled: Boolean = true,
    onCopyBlock: () -> Unit = {},
    onMenu: () -> Unit = {},
    fontWeight: FontWeight? = null,
) {
    val content = inlineOf(text, style, color)
    if (!interactionsEnabled) {
        Text(content, style = style, color = color, fontWeight = fontWeight, modifier = modifier)
        return
    }
    val uriHandler = androidx.compose.ui.platform.LocalUriHandler.current
    var layout by remember { mutableStateOf<androidx.compose.ui.text.TextLayoutResult?>(null) }
    Text(
        content,
        style = style,
        color = color,
        fontWeight = fontWeight,
        onTextLayout = { layout = it },
        modifier = modifier.pointerInput(content) {
            // Resolve a hit only when the position lands on a laid-out line's actual extent.
            // getOffsetForPosition clamps positions outside the text (below the last line, on a
            // trailing empty line, in the phantom area a tall line box leaves over the timestamp
            // row) to the nearest offset — which used to read as "on the link" and opened the
            // browser / swallowed the long-press menu from a few pixels below the text (measured
            // on device: tap (100,575) opened Chrome, long-press (570,580) did nothing).
            fun linkHit(pos: androidx.compose.ui.geometry.Offset): String? {
                val l = layout ?: return null
                if (pos.x < 0 || pos.y < 0 || pos.x > l.size.width || pos.y > l.size.height) return null
                val offset = l.getOffsetForPosition(pos)
                val line = l.getLineForOffset(offset)
                if (pos.y < l.getLineTop(line) || pos.y > l.getLineBottom(line)) return null
                if (pos.x < l.getLineLeft(line) || pos.x > l.getLineRight(line)) return null
                return content.getStringAnnotations(URL_TAG, offset, offset).firstOrNull()?.item
            }
            detectTapGestures(
                onTap = { pos ->
                    val hit = linkHit(pos)
                    if (hit != null) {
                        runCatching { uriHandler.openUri(hit) }
                    } else {
                        onCopyBlock()
                    }
                },
                onLongPress = { pos ->
                    // Holding a link is not a message action — the link owns its area.
                    if (linkHit(pos) == null) {
                        onMenu()
                    }
                },
            )
        },
    )
}

/**
 * Code block laid out the way Telegram does it: a header strip with the language on the left and a
 * copy button on the right, the body in monospace, and anything long collapsed to a preview with an
 * 展开 control so one pasted file cannot take over the screen.
 */
@Composable
private fun CodeBlock(
    block: MdBlock.Code,
    style: TextStyle,
    color: Color,
    onCopy: (String) -> Unit,
    onCopyAll: (() -> Unit)?,
    interactionsEnabled: Boolean = true,
) {
    // Agents often wrap a whole markdown answer in a ```markdown fence. Rendering that as code hides
    // the formatting the user asked for, so its body is rendered as markdown instead.
    if (block.lang.lowercase() in setOf("markdown", "md")) {
        MarkdownText(
            text = block.code,
            style = style,
            color = color,
            onCopy = onCopy,
            onCopyAll = onCopyAll,
            interactionsEnabled = interactionsEnabled,
        )
        return
    }
    val lines = block.code.lines()
    val collapsedLines = 8
    var expanded by remember(block.code) { mutableStateOf(lines.size <= collapsedLines) }
    val shown = if (expanded) block.code else lines.take(collapsedLines).joinToString("\n")

    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(MaterialTheme.colorScheme.surfaceContainerHighest)
            .then(
                if (!interactionsEnabled) {
                    Modifier
                } else {
                    Modifier.combinedClickable(
                        onLongClick = { onCopyAll?.invoke() },
                        onClick = { onCopy(block.code) },
                    )
                }
            )
    ) {
        Row(
            Modifier
                .fillMaxWidth()
                .background(color.copy(alpha = 0.06f))
                .padding(start = Ux.spaceXs, end = Ux.space2xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = block.lang.ifBlank { "code" },
                style = MaterialTheme.typography.labelSmall,
                color = color.copy(alpha = 0.6f),
                modifier = Modifier.weight(1f),
            )
            IconButton(
                onClick = { onCopy(block.code) },
                modifier = Modifier.size(32.dp),
            ) {
                Icon(
                    Icons.Filled.ContentCopy,
                    contentDescription = stringResource(R.string.copy_code),
                    tint = color.copy(alpha = 0.7f),
                    modifier = Modifier.size(15.dp),
                )
            }
        }
        Text(
            shown + if (expanded || lines.size <= collapsedLines) "" else "\n…",
            style = style.copy(fontFamily = CodeFont),
            color = color,
            softWrap = false,
            modifier = Modifier
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = Ux.spaceXs, vertical = Ux.spaceXs),
        )
        if (lines.size > collapsedLines) {
            Text(
                text = if (expanded) {
                    stringResource(R.string.code_collapse)
                } else {
                    stringResource(R.string.code_expand, lines.size)
                },
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary,
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { expanded = !expanded }
                    .padding(horizontal = Ux.spaceXs, vertical = 6.dp),
            )
        }
    }
}
