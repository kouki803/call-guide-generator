from __future__ import annotations

from typing import overload

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QPushButton, QWidget

from call_generator.gui.emoji_font_adapter import (
    QtEmojiFontAdapter,
    get_shared_emoji_font_adapter,
)


class EmojiFontPushButton(QPushButton):
    """絵文字フォント適用・表示変換・設定変更時の自動再描画を内包する QPushButton"""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        emoji_font: QtEmojiFontAdapter | None = None,
    ) -> None:
        super().__init__(parent)
        self._emoji_font = emoji_font or get_shared_emoji_font_adapter()
        self._raw_text = ""
        self._emoji_font.configure_widget_font(self)
        self._emoji_font.changed.connect(self._refresh_emoji_display)
        self.setText(text)

    @property
    def raw_text(self) -> str:
        return self._raw_text

    def setText(self, text: str) -> None:
        self._raw_text = text
        super().setText(self._emoji_font.format_display_text(text))

    @Slot()
    def _refresh_emoji_display(self) -> None:
        self._emoji_font.configure_widget_font(self)
        super().setText(self._emoji_font.format_display_text(self._raw_text))


class EmojiFontListWidget(QListWidget):
    """絵文字フォント適用・表示変換・設定変更時の自動再描画を内包する QListWidget"""

    _RAW_TEXT_ROLE = int(Qt.ItemDataRole.UserRole) + 101

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        emoji_font: QtEmojiFontAdapter | None = None,
    ) -> None:
        super().__init__(parent)
        self._emoji_font = emoji_font or get_shared_emoji_font_adapter()
        self._emoji_font.configure_widget_font(self)
        self._emoji_font.changed.connect(self._refresh_emoji_items)

    @overload
    def addItem(self, item: QListWidgetItem, /) -> None: ...

    @overload
    def addItem(self, label: str, /) -> None: ...

    def addItem(self, item_or_label: str | QListWidgetItem, /) -> None:
        if isinstance(item_or_label, str):
            item = QListWidgetItem(
                self._emoji_font.format_display_text(item_or_label)
            )
            item.setData(self._RAW_TEXT_ROLE, item_or_label)
            super().addItem(item)
        else:
            raw = item_or_label.text()
            item_or_label.setData(self._RAW_TEXT_ROLE, raw)
            item_or_label.setText(self._emoji_font.format_display_text(raw))
            super().addItem(item_or_label)

    @Slot()
    def _refresh_emoji_items(self) -> None:
        self._emoji_font.configure_widget_font(self)
        for row in range(self.count()):
            item = self.item(row)
            if item is None:
                continue
            raw = item.data(self._RAW_TEXT_ROLE)
            if isinstance(raw, str):
                item.setText(self._emoji_font.format_display_text(raw))
