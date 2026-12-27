import SwiftUI
import AppKit

/// 可滚动、光标可控的输入框：`NSTextView` 套在 `NSScrollView` 里（M-432）。
///
/// 为什么不用 `TextField(axis: .vertical)`：它 `.lineLimit(1...4)` 只是**显示**封顶 4 行，
/// 自身没有滚动容器 —— 粘 40 行文本后第 4 行以下既看不到也改不了；而且它的回车由 SwiftUI
/// 追加到末尾，光标停在中间敲回车也落到末尾。这两个症状同源：没有真正的文本视图。
///
/// 换成 AppKit 原生文本系统后（M-436 收口）：
///   * 回车/Shift/Option+Return 在**光标处**插入换行、选区可替换（复用 `ComposerInput.apply`）；
///   * ⌘Return 发送、不改文本；
///   * **容器高度只由行数上限决定**：外层高度由 `sizeThatFits`（`ComposerLayout.fieldHeight`）封顶在
///     `maxLines`（= 4，与 Android `OutlinedTextField(maxLines = 4)` 同口径），超出部分由
///     `NSScrollView` 滚动；文档视图的宽高交给 AppKit 文本系统按自动调整
///     （`isVerticallyResizable` / `widthTracksTextView` / `autoresizingMask`）自己算；
///   * 光标跟随插入点（`scrollRangeToVisible`），滚到光标可见而不是第一行。
///
/// M-436 崩溃根因（SIGABRT）：M-432 在 `draw(_:)` / `layout()` 里改文档 frame。在 SwiftUI
/// 宿主里这等于「绘制期改布局」：`NSTextView.drawRect → _resizeTextViewForTextContainer: →
/// setFrameSize:` → `NSHostingView.beginTransaction() → _postWindowNeedsUpdateConstraints →
/// NSException → abort`。**任何 draw / layout 路径都不许改 frame** —— 本实现不再覆写
/// `layout()`、不在 `draw(_:)` 里 `setFrame`/改约束，文档高度完全交给 AppKit 滚动文本系统。
struct ComposerTextView: NSViewRepresentable {
    @Binding var text: String
    var placeholder: String
    var font: NSFont
    /// ⌘Return：发送（不改文本）。
    var onSend: () -> Void
    /// 粘贴板含图片/文件 URL：交给附件上传，不把二进制塞进正文。
    var onPasteFiles: () -> Void
    /// 纯文本粘贴超过上限被截断时回调（参数 = 丢弃的字符数）——调用方提示用户，不静默丢（M-1108）。
    var onPasteTruncated: (Int) -> Void = { _ in }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> ComposerScrollView {
        let scroll = ComposerScrollView()
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = false
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay

        let textView = ComposerNSTextView()
        textView.delegate = context.coordinator
        textView.onSend = onSend
        textView.onPasteFiles = onPasteFiles
        textView.onPasteTruncated = onPasteTruncated
        textView.isRichText = false
        textView.isEditable = true
        textView.isSelectable = true
        textView.allowsUndo = true
        textView.drawsBackground = false
        textView.font = font
        textView.textColor = .labelColor
        textView.placeholderText = placeholder
        textView.textContainerInset = ComposerLayout.textInsets
        // 宽度跟随视口、高度随内容长高，全部交给 AppKit 文本系统自己算
        // （标准 NSTextView 套 NSScrollView 组合）：**我们的 draw/layout 不碰 frame**
        // （M-436：绘制期改 frame 会在 NSHostingView 里抛 NSException → abort）。
        // 外层容器高度另由 `sizeThatFits` 封顶 4 行。
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.minSize = NSSize(width: 0, height: 0)
        textView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.heightTracksTextView = false
        textView.textContainer?.containerSize = NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude)
        textView.textContainer?.lineFragmentPadding = 0
        textView.string = text
        textView.setSelectedRange(ComposerInput.endSelection(in: text))

        scroll.documentView = textView
        return scroll
    }

    func updateNSView(_ scroll: ComposerScrollView, context: Context) {
        context.coordinator.parent = self
        guard let textView = scroll.documentView as? ComposerNSTextView else { return }
        textView.onSend = onSend
        textView.onPasteFiles = onPasteFiles
        textView.onPasteTruncated = onPasteTruncated
        textView.placeholderText = placeholder
        if textView.font != font { textView.font = font }
        textView.textContainerInset = ComposerLayout.textInsets
        // 只在外部改过草稿（切换会话 / 发送后清空 / 失败还原）时回灌；正在打字时字符串已相等，
        // 不会把光标弹回末尾（那也是 M-432 要防的"跳末尾"的一种）。
        // M-1047：**组合输入（IME）期间绝不回灌** —— `hasMarkedText()` 为真时视图里的 marked 文本
        // 才是唯一真源，用绑定覆盖会拆掉组合串并把光标弹到末尾（决策见 `ComposerInput.externalSync`）。
        let sync = ComposerInput.externalSync(
            view: textView.string,
            binding: text,
            hasMarkedText: textView.hasMarkedText(),
            currentSelection: textView.selectedRange())
        if sync.apply {
            textView.string = text
            textView.setSelectedRange(sync.selection)
            // 回灌后让光标/滚动跟着插入点（M-436 症状：多行时看不见最后一行）。
            textView.scrollRangeToVisible(textView.selectedRange())
        }
    }

    /// 高度由实测正文高度决定（软换行也计入），默认 56、封顶 `maxLines` 行。
    func sizeThatFits(_ proposal: ProposedViewSize, nsView: ComposerScrollView, context: Context) -> CGSize? {
        guard let width = proposal.width, width > 0 else { return nil }
        let textHeight = ComposerTextMeasure.height(
            text: text, width: width - ComposerLayout.textInsets.width * 2, font: font)
        return CGSize(width: width,
                      height: ComposerLayout.fieldHeight(measuredTextHeight: textHeight))
    }

    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: ComposerTextView
        init(_ parent: ComposerTextView) { self.parent = parent }

        func textDidChange(_ notification: Notification) {
            guard let textView = notification.object as? ComposerNSTextView else { return }
            if parent.text != textView.string { parent.text = textView.string }
        }

        /// 光标/选区变化（输入、粘贴、方向键、Home/End）后把插入点滚进可见区 ——
        /// M-436 症状「多行时无法聚焦/看见最后一行」。
        func textViewDidChangeSelection(_ notification: Notification) {
            guard let textView = notification.object as? ComposerNSTextView else { return }
            textView.scrollCaretToVisible()
        }
    }
}

/// `NSScrollView` 子类：输入框的滚动容器。
///
/// **不要再 override `layout()` 去改文档视图的 frame**（M-436 的崩溃根因）：`layout()` 在
/// SwiftUI 的 `NSHostingView` 布局/绘制事务里被调用，一旦在这里 `setFrame`，就会触发
/// `NSHostingView.beginTransaction → _postWindowNeedsUpdateConstraints → NSException → abort`。
/// 文档视图的宽高交给 AppKit 文本系统按自动调整（`isVerticallyResizable` / `widthTracksTextView`
/// / `autoresizingMask`）自己算，本类只提供滚动容器。
final class ComposerScrollView: NSScrollView {}

/// 输入框用的 `NSTextView`：把回车族交给 `ComposerInput`（光标处插入），⌘Return 发送，
/// 图片/文件粘贴转交附件，内容比视口高时让 `NSScrollView` 滚动。
final class ComposerNSTextView: NSTextView {
    var onSend: (() -> Void)?
    var onPasteFiles: (() -> Void)?
    /// 纯文本粘贴超上限被截断时回调（参数 = 丢弃字符数），提示用户（M-1108）。
    var onPasteTruncated: ((Int) -> Void)?
    /// 占位文案。`NSTextView` 没有 `placeholderString`（那是 `NSTextField` 的），自己画。
    var placeholderText: String = ""

    /// 空文本时在正文起点画灰色占位（跟随主题的 `placeholderTextColor`）。
    ///
    /// M-436：这里**只画字**，绝不 `setFrame`/改约束（绘制期改布局会 abort）。
    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard string.isEmpty, !placeholderText.isEmpty else { return }
        let attrs: [NSAttributedString.Key: Any] = [
            .font: font ?? NSFont.preferredFont(forTextStyle: .body),
            .foregroundColor: NSColor.placeholderTextColor,
        ]
        (placeholderText as NSString).draw(
            at: NSPoint(x: textContainerInset.width, y: textContainerInset.height),
            withAttributes: attrs)
    }

    override func keyDown(with event: NSEvent) {
        // 返回键 keyCode=36、小键盘回车=76。带 Command → 发送，不改文本。
        // M-1047：组合输入（IME）中不得把 Return 当成发送 —— 交给输入法处理（选候选/上屏）。
        if (event.keyCode == 36 || event.keyCode == 76), !hasMarkedText() {
            let mods = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
            if mods.contains(.command) {
                onSend?()
                return
            }
        }
        super.keyDown(with: event)
    }

    /// 裸 Return → 光标处换行（不是追加到末尾）。组合输入（IME）中交给输入法（选候选/上屏）。
    override func insertNewline(_ sender: Any?) {
        if hasMarkedText() { super.insertNewline(sender); return }
        insertNewlineViaComposer(.return)
    }

    /// Shift / Option / 小键盘 Return → 光标处换行，与裸 Return 同义。
    /// M-1047：组合输入中同样交给输入法，不得按「光标处换行」处理（会拆掉组合串）。
    override func insertNewlineIgnoringFieldEditor(_ sender: Any?) {
        if hasMarkedText() { super.insertNewlineIgnoringFieldEditor(sender); return }
        insertNewlineViaComposer(.newline)
    }

    private func insertNewlineViaComposer(_ key: ComposerKey) {
        let result = ComposerInput.apply(key, to: string, selection: selectedRange())
        if result.send { onSend?(); return }
        applyEdit(result)
    }

    /// 把纯函数的 `(新文本, 新光标)` 落到文本系统：走 `shouldChangeText`/`didChangeText`，
    /// 既触发 delegate（同步 binding），也进 undo 栈。
    private func applyEdit(_ result: (text: String, selection: NSRange, send: Bool)) {
        let whole = NSRange(location: 0, length: (string as NSString).length)
        guard shouldChangeText(in: whole, replacementString: result.text) else { return }
        textStorage?.replaceCharacters(in: whole, with: result.text)
        didChangeText()
        setSelectedRange(result.selection)
    }

    /// 粘贴板含图片 / 文件 URL → 走附件上传（与旧 `TextField.onPasteCommand` 同一口径）；
    /// 纯文本走 `ComposerPaste` 策略：**按上限截断 + 分块插入**（M-1108）—— 不再把无界的整段文本
    /// 一次塞进文本系统（那会在每次内容变化时对整段重排/量高，反复粘贴即卡死）。
    override func paste(_ sender: Any?) {
        let pb = NSPasteboard.general
        let fileURLs = pb.readObjects(forClasses: [NSURL.self],
                                      options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        if pb.types?.contains(.png) == true || pb.types?.contains(.tiff) == true || !fileURLs.isEmpty {
            onPasteFiles?()
            return
        }
        // 纯文本：按上限/分块插入；取不到纯文本时退回系统默认（保持旧行为）。
        guard let pasted = pb.string(forType: .string), !pasted.isEmpty else {
            super.paste(sender)
            return
        }
        let plan = ComposerPaste.plan(pasted, into: string, selection: selectedRange())
        if plan.truncated { onPasteTruncated?(plan.dropped) }
        // 已到上限（无块可插）：不落任何改动 —— 于是「反复粘贴」到顶后每次都是廉价空操作。
        guard !plan.chunks.isEmpty else { return }
        applyPasteChunks(plan.chunks)
    }

    /// 把分块插进**同一个编辑事务**：`beginEditing/endEditing` 只产生一次布局失效 / 一次
    /// `didChangeText` / 一条 undo —— 分块让每次 `textStorage` 改动有界，事务让它们不各自重排。
    /// 第一块替换选区（要连带走选区里的旧文本），其余块依次插在游标后。
    private func applyPasteChunks(_ chunks: [String]) {
        let sel = selectedRange()
        let ns = string as NSString
        let loc = min(max(0, sel.location == NSNotFound ? ns.length : sel.location), ns.length)
        let len = min(sel.length, ns.length - loc)
        let base = NSRange(location: loc, length: len)
        guard shouldChangeText(in: base, replacementString: chunks.joined()) else { return }
        textStorage?.beginEditing()
        var cursor = loc
        var first = true
        for chunk in chunks {
            textStorage?.replaceCharacters(in: first ? base : NSRange(location: cursor, length: 0),
                                           with: chunk)
            cursor += (chunk as NSString).length
            first = false
        }
        textStorage?.endEditing()
        didChangeText()
        setSelectedRange(NSRange(location: cursor, length: 0))
    }

    /// 每次文本变化后把光标（插入点）滚进可见区 —— M-436 症状「多行时无法聚焦/看见最后一行」。
    ///
    /// 这是"滚动跟插入点走"的**唯一落点**：`scrollRangeToVisible` 只让 `NSScrollView` 移动
    /// clip 原点，**不改任何 view 的 frame**（改 frame 才是崩溃根因，见 `ComposerScrollView`）。
    override func didChangeText() {
        super.didChangeText()
        scrollCaretToVisible()
    }

    /// 把光标（插入点）滚进可见区（同上，供选区变化等路径复用）。
    func scrollCaretToVisible() {
        guard enclosingScrollView != nil else { return }
        let caret = selectedRange()
        guard caret.location != NSNotFound else { return }
        scrollRangeToVisible(caret)
    }
}

/// 纯测量：给定文本与可用宽度，用 `NSLayoutManager` 量出（含软换行的）正文高度。
/// 抽出来是为了单测能在 macOS 上直接断言"多行/软换行高度"，不依赖视图层级。
enum ComposerTextMeasure {
    /// 量高只需判断「是否超过 `maxLines`」—— 超过之后的高度会被 `ComposerLayout.fieldHeight` 封顶，
    /// 再量整段**毫无意义、纯浪费**（M-1108：粘贴大段文本时逐帧量整段 → 卡死）。
    /// 只量前 `measurementPrefixLimit` 个字符：这个前缀在聊天窗口任何实际宽度下都 ≥ `maxLines` 行
    /// （要让它不足 4 行，行宽得容下 2000+ 字符/行，约 >14000pt 宽，聊天输入框不可能）。
    static let measurementPrefixLimit = 8192

    static func height(text: String, width: CGFloat, font: NSFont) -> CGFloat {
        let sample = text.count > measurementPrefixLimit ? String(text.prefix(measurementPrefixLimit)) : text
        let storage = NSTextStorage(string: sample.isEmpty ? " " : sample)
        let layoutManager = NSLayoutManager()
        let container = NSTextContainer(
            size: NSSize(width: max(1, width), height: CGFloat.greatestFiniteMagnitude))
        container.lineFragmentPadding = 0
        layoutManager.addTextContainer(container)
        storage.addLayoutManager(layoutManager)
        storage.addAttribute(.font, value: font,
                             range: NSRange(location: 0, length: storage.length))
        layoutManager.ensureLayout(for: container)
        return layoutManager.usedRect(for: container).height
    }
}

extension ComposerLayout {
    /// 文本视图的内边距：水平与原本 `Ux.spaceSm / 2` 一致，垂直沿用 `fieldVerticalPadding`。
    static var textInsets: NSSize {
        NSSize(width: Ux.spaceSm / 2, height: fieldVerticalPadding)
    }
}
