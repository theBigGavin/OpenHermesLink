package cd.hermes.hermeslink

/**
 * 表格列宽口径 —— 跨端单一真源（M-427）。
 *
 * 列宽单位：UTF-16 码元 > 0x2E80（CJK/全角）记 2，其余记 1。列宽 = clamp(units × 6.2, 56, 260)。
 * 以「十分之一点」（整数）表达，便于三端逐列精确相等——浮点在 Kotlin/Swift/Python 里表示不同，
 * 比较小数会假红；整数 tenths 是同值比较。
 *
 * 与 macOS `MdTableLayout`、网关 `markdown.table_column_units` / `table_column_widths_tenths`
 * 同口径。渲染（[MarkdownUi.TableBlock]）与夹具断言（[MarkdownConstructFixtureTest]）共用本对象，
 * 所以断言的就是渲染器用的那份。
 */
internal object MdTableWidth {
    const val UNIT_TENTHS = 62   // 6.2 × 10
    const val MIN_TENTHS = 560   // 56 × 10
    const val MAX_TENTHS = 2600  // 260 × 10

    /** 列数 = 表头与所有行里最宽的一行。 */
    fun columnCount(header: List<String>, rows: List<List<String>>): Int =
        maxOf(header.size, rows.maxOfOrNull { it.size } ?: 0)

    /** 每列取全表（表头 + 所有行）该列最长单元格的单位数。 */
    fun units(header: List<String>, rows: List<List<String>>, columns: Int = columnCount(header, rows)): List<Int> {
        if (columns <= 0) return emptyList()
        val widest = IntArray(columns) { 1 }
        (listOf(header) + rows).forEach { cells ->
            for (c in 0 until columns) {
                val u = cells.getOrNull(c)?.let { cellUnits(it) } ?: 0
                if (u > widest[c]) widest[c] = u
            }
        }
        return widest.toList()
    }

    /** 列宽（十分之一点，已钳位）。 */
    fun widthsTenths(header: List<String>, rows: List<List<String>>, columns: Int = columnCount(header, rows)): List<Int> =
        units(header, rows, columns).map { (it * UNIT_TENTHS).coerceIn(MIN_TENTHS, MAX_TENTHS) }

    /** 列宽（一位小数字符串，如 "56.0"/"68.2"/"260.0"）—— 夹具并排读数用。 */
    fun widthStrings(header: List<String>, rows: List<List<String>>): List<String> =
        widthsTenths(header, rows).map { "${it / 10}.${it % 10}" }

    /** 单元格字宽单位：UTF-16 码元 > 0x2E80 记 2，其余记 1。 */
    fun cellUnits(cell: String): Int {
        var units = 0
        for (ch in cell) units += if (ch.code > 0x2E80) 2 else 1
        return units
    }
}
