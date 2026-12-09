from __future__ import annotations

import re

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QSyntaxHighlighter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QTextEdit, QWidget

from call_generator.gui.emoji_font_adapter import QtEmojiFontAdapter
from call_generator.type.html_rendar_config import RenderConfig

_STAR_PREFIX_PATTERN = re.compile(r"^([ \u3000]*)([*＊]+)")
_MASK_PREFIX_PATTERN = re.compile(r"^([_＿]+)")


def _preferred_monospace_font(point_size: int = 11) -> QFont:
    """等幅フォントを優先順位に従って選択し、絵文字フォールバック (Segoe UI Emoji 等) を併設する"""
    available = set(QFontDatabase.families())
    preferred_mono = [
        family
        for family in (
            "BIZ UDGothic",
            "MS Gothic",
            "Osaka-mono",
            "Consolas",
            "Courier New",
        )
        if family in available
    ]
    emoji_fallbacks = [
        family
        for family in (
            "Segoe UI Emoji",
            "Segoe UI Symbol",
            "Apple Color Emoji",
            "Noto Color Emoji",
        )
        if family in available
    ]

    if preferred_mono:
        font = QFont(preferred_mono[0], point_size)
        font.setFamilies(preferred_mono + emoji_fallbacks)
        font.setStyleHint(QFont.StyleHint.Monospace)
        return font

    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSize(point_size)
    if emoji_fallbacks:
        font.setFamilies([font.family(), *emoji_fallbacks])
    return font


def _utf16_len(text: str) -> int:
    """Qt (QString / UTF-16) におけるコードユニット長を返す（サロゲートペア対応）"""
    return len(text.encode("utf-16-le")) // 2


def _utf16_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Python 文字インデックス範囲 (start, end) を UTF-16 の (offset, length) へ変換する"""
    return _utf16_len(text[:start]), _utf16_len(text[start:end])


class CallGuideHighlighter(QSyntaxHighlighter):
    """コール表テキストの歌詞行・コール行・マーカー記号を色分けするハイライター"""

    def __init__(self, document: QTextDocument, config: RenderConfig) -> None:
        super().__init__(document)
        self._config = config
        self._emoji_font = QtEmojiFontAdapter.from_render_config(config)
        self._build_formats()

    def set_render_config(self, config: RenderConfig) -> None:
        self._config = config
        self._emoji_font.update_target_chars(config.emoji_font_chars)
        self._build_formats()
        self.rehighlight()

    def _build_formats(self) -> None:
        self._call_format = QTextCharFormat()
        self._call_format.setForeground(QColor(self._config.call_color))

        self._muted_format = QTextCharFormat()
        self._muted_format.setForeground(QColor("#9ca3af"))

        self._marker_formats: dict[str, QTextCharFormat] = {}
        for rule in self._config.marker_rules:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(rule.color))
            fmt.setFontWeight(QFont.Weight.Bold)
            self._marker_formats[rule.marker] = fmt

        if self._config.marker_rules:
            escaped = "|".join(re.escape(r.marker) for r in self._config.marker_rules)
            self._marker_pattern: re.Pattern[str] | None = re.compile(
                rf"(\([^)]+\)(?:x\d+)?)({escaped})"
            )
        else:
            self._marker_pattern = None

    def highlightBlock(self, text: str) -> None:
        if not text:
            return

        star_match = _STAR_PREFIX_PATTERN.match(text)
        is_call = text.startswith((" ", "\u3000")) or star_match is not None

        if is_call:
            self.setFormat(0, _utf16_len(text), self._call_format)
            if star_match:
                start, end = star_match.span(2)
                u16_start, u16_len = _utf16_span(text, start, end)
                self.setFormat(u16_start, u16_len, self._muted_format)

            if self._marker_pattern is not None:
                for m in self._marker_pattern.finditer(text):
                    marker = m.group(2)
                    fmt = self._marker_formats.get(marker)
                    if fmt is not None:
                        u16_start, u16_len = _utf16_span(text, m.start(), m.end())
                        self.setFormat(u16_start, u16_len, fmt)
        else:
            mask_match = _MASK_PREFIX_PATTERN.match(text)
            if mask_match:
                start, end = mask_match.span(1)
                u16_start, u16_len = _utf16_span(text, start, end)
                self.setFormat(u16_start, u16_len, self._muted_format)

        self._emoji_font.apply_to_highlighter(text, self.format, self.setFormat)


class _LineNumberArea(QWidget):
    def __init__(self, editor: CallGuideEditor) -> None:
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._editor.paint_line_numbers(event)


class CallGuideEditor(QTextEdit):
    """行番号・等幅フォント・コールハイライト・'*'ぶら下げ位置合わせ付き専用エディタ"""

    def __init__(
        self,
        config: RenderConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config or RenderConfig()
        self._is_syncing_margins = False
        self._placeholder_text = ""

        self.setAcceptRichText(False)
        self.setFont(_preferred_monospace_font(11))
        self.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)

        self._base_margin_px: float = self._min_hanging_margin_px()

        self._highlighter = CallGuideHighlighter(self.document(), self._config)
        self._line_number_area = _LineNumberArea(self)

        self.document().blockCountChanged.connect(self._update_line_number_area_width)
        self.verticalScrollBar().valueChanged.connect(
            lambda _v: self._line_number_area.update()
        )
        self.horizontalScrollBar().valueChanged.connect(
            lambda _v: self.viewport().update()
        )
        self.textChanged.connect(self._on_text_changed_sync_margins)

        self._update_line_number_area_width(0)
        self._sync_hanging_margins(join_undo=False)

    def _min_hanging_margin_px(self) -> float:
        """既定のぶら下げ余白（全角1文字分 / 半角 '**' 分）を返す"""
        fm = self.fontMetrics()
        return float(max(fm.horizontalAdvance("＊"), fm.horizontalAdvance("**")))

    def _compute_base_margin_px(self) -> float:
        """ドキュメント内の先頭 '*' 群が収まる基準マージン幅を算出する"""
        fm = self.fontMetrics()
        base = self._min_hanging_margin_px()
        block = self.document().begin()
        while block.isValid():
            match = _STAR_PREFIX_PATTERN.match(block.text())
            if match:
                star_w = float(fm.horizontalAdvance(match.group(2)))
                base = max(base, star_w)
            block = block.next()
        return base

    def _sync_hanging_margins(self, *, join_undo: bool) -> None:
        """各行の leftMargin を調整し、'*' 除去後の縦位置を 0 文字目ラインに揃える"""
        if self._is_syncing_margins:
            return
        self._is_syncing_margins = True
        was_blocked = self.blockSignals(True)
        try:
            fm = self.fontMetrics()
            base_margin = self._compute_base_margin_px()
            margin_changed = abs(base_margin - self._base_margin_px) > 0.1
            self._base_margin_px = base_margin

            updates: list[tuple[int, float]] = []
            block = self.document().begin()
            while block.isValid():
                match = _STAR_PREFIX_PATTERN.match(block.text())
                if match:
                    star_w = float(fm.horizontalAdvance(match.group(2)))
                    target = max(0.0, base_margin - star_w)
                else:
                    target = base_margin

                if abs(block.blockFormat().leftMargin() - target) > 0.1:
                    updates.append((block.position(), target))
                block = block.next()

            if updates:
                cursor = QTextCursor(self.document())
                if join_undo:
                    cursor.joinPreviousEditBlock()
                else:
                    cursor.beginEditBlock()
                for pos, target in updates:
                    cursor.setPosition(pos)
                    fmt = QTextBlockFormat(cursor.blockFormat())
                    fmt.setLeftMargin(target)
                    cursor.setBlockFormat(fmt)
                cursor.endEditBlock()

            if updates or margin_changed:
                self.viewport().update()
                self._line_number_area.update()
        finally:
            self.blockSignals(was_blocked)
            self._is_syncing_margins = False

    def _on_text_changed_sync_margins(self) -> None:
        self._sync_hanging_margins(join_undo=True)
        self._line_number_area.update()

    def setPlaceholderText(self, placeholder_text: str) -> None:
        self._placeholder_text = placeholder_text
        # QTextEdit 標準描画は leftMargin を無視するため自前描画に切り替える
        super().setPlaceholderText("")
        self.viewport().update()

    def placeholderText(self) -> str:
        return self._placeholder_text

    def setPlainText(self, text: str) -> None:
        super().setPlainText(text)
        self._sync_hanging_margins(join_undo=False)
        self.document().clearUndoRedoStacks()

    def set_render_config(self, config: RenderConfig) -> None:
        self._config = config
        was_blocked = self.blockSignals(True)
        try:
            self._highlighter.set_render_config(config)
        finally:
            self.blockSignals(was_blocked)

    def line_number_area_width(self) -> int:
        digits = max(2, len(str(max(1, self.document().blockCount()))))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_line_number_area_width(self, _new_block_count: int) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)
        self._line_number_area.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_number_area.setGeometry(
            QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height())
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        # テキスト描画前に、'*' ぶら下げ領域の薄い背景帯と 0 文字目ガイド線を描く
        guide_x = round(
            self.document().documentMargin()
            + self._base_margin_px
            - self.horizontalScrollBar().value()
        )
        painter = QPainter(self.viewport())
        if guide_x > 0:
            gutter_rect = QRect(0, 0, guide_x, self.viewport().height())
            painter.fillRect(gutter_rect, QColor("#f8fafc"))
            painter.setPen(QColor("#cbd5e1"))
            painter.drawLine(guide_x, 0, guide_x, self.viewport().height())

        # 空のときはガイド線より右（0 文字目開始位置）にプレースホルダーを描画する
        if self._placeholder_text and self.document().isEmpty():
            top = round(self.document().documentMargin())
            left = max(0, guide_x + 2)
            avail_w = max(0, self.viewport().width() - left - 8)
            avail_h = max(0, self.viewport().height() - top)
            if avail_w > 0 and avail_h > 0:
                painter.setFont(self.font())
                painter.setPen(QColor("#94a3b8"))
                painter.drawText(
                    QRect(left, top, avail_w, avail_h),
                    int(
                        Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignTop
                        | Qt.TextFlag.TextWordWrap
                    ),
                    self._placeholder_text,
                )
        painter.end()

        super().paintEvent(event)

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        painter = QPainter(self._line_number_area)
        painter.fillRect(event.rect(), QColor("#f1f5f9"))

        doc_layout = self.document().documentLayout()
        scroll_y = self.verticalScrollBar().value()
        viewport_h = self.viewport().height()

        painter.setPen(QColor("#64748b"))
        block = self.document().begin()
        line_no = 1
        while block.isValid():
            rect = doc_layout.blockBoundingRect(block)
            top = round(rect.top() - scroll_y)
            bottom = round(rect.bottom() - scroll_y)
            if bottom >= 0 and top <= viewport_h:
                painter.drawText(
                    0,
                    top,
                    self._line_number_area.width() - 6,
                    max(self.fontMetrics().height(), round(rect.height())),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                    str(line_no),
                )
            elif top > viewport_h:
                break
            block = block.next()
            line_no += 1

    def insert_text_at_cursor(self, text: str) -> None:
        """カーソル位置にテキストを挿入してエディタへフォーカスを戻す"""
        cursor = self.textCursor()
        cursor.insertText(text)
        self.setTextCursor(cursor)
        self.setFocus()

    def prepend_to_current_line(self, prefix: str) -> None:
        """現在行の先頭に指定文字列を挿入する"""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfLine)
        cursor.insertText(prefix)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.setFocus()
