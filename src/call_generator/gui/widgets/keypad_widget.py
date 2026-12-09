from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QPushButton, QWidget

from call_generator.gui.emoji_font_adapter import QtEmojiFontAdapter
from call_generator.gui.widgets.emoji_font_widgets import EmojiFontPushButton
from call_generator.type.configs import UserProfile

_IDLE_BUTTON_STYLE = (
    "QPushButton { background-color: #f8fafc; color: #1e293b; "
    "border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px 6px; "
    "font-weight: 600; text-align: center; }"
    "QPushButton:hover { background-color: #e2e8f0; }"
)

_ACTIVE_BUTTON_STYLE = (
    "QPushButton { background-color: #1a73e8; color: #ffffff; "
    "border: 2px solid #1557b0; border-radius: 6px; padding: 8px 6px; "
    "font-weight: 700; text-align: center; }"
)


class CallKeypadWidget(QWidget):
    """UserProfile のキーバインドをグリッド表示し、打鍵時に発光フィードバックするウィジェット"""

    key_triggered = Signal(str)

    def __init__(
        self,
        profile: UserProfile | None = None,
        columns: int = 3,
        parent: QWidget | None = None,
        *,
        emoji_font: QtEmojiFontAdapter | None = None,
    ) -> None:
        super().__init__(parent)
        self._columns = max(1, columns)
        self._emoji_font = emoji_font
        self._buttons: dict[str, QPushButton] = {}
        self._timers: dict[str, QTimer] = {}
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(6)
        self.set_profile(profile or UserProfile.default())

    def set_profile(self, profile: UserProfile) -> None:
        """UserProfile に合わせてキーパッドボタンを再構築する"""
        for timer in self._timers.values():
            timer.stop()
        self._timers.clear()
        self._buttons.clear()

        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

        for idx, (key_char, event) in enumerate(profile):
            short_label = (
                event.label if len(event.label) <= 10 else f"{event.label[:9]}…"
            )
            btn = EmojiFontPushButton(
                f"[{key_char}]\n{short_label}",
                emoji_font=self._emoji_font,
            )
            btn.setToolTip(f"キー [{key_char}] : {event.label} (MIDI {event.midi_note})")
            btn.setMinimumHeight(52)
            btn.setStyleSheet(_IDLE_BUTTON_STYLE)
            btn.clicked.connect(
                lambda _checked=False, k=key_char: self._on_button_clicked(k)
            )

            row, col = divmod(idx, self._columns)
            self._grid.addWidget(btn, row, col)
            self._buttons[key_char] = btn

            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(180)
            timer.timeout.connect(lambda k=key_char: self._reset_style(k))
            self._timers[key_char] = timer

    def _on_button_clicked(self, key_char: str) -> None:
        self.flash_key(key_char)
        self.key_triggered.emit(key_char)

    def flash_key(self, key_char: str) -> None:
        """指定キーのボタンを一定時間ハイライト発光させる"""
        btn = self._buttons.get(key_char)
        timer = self._timers.get(key_char)
        if btn is None or timer is None:
            return
        btn.setStyleSheet(_ACTIVE_BUTTON_STYLE)
        timer.start()

    def _reset_style(self, key_char: str) -> None:
        btn = self._buttons.get(key_char)
        if btn is not None:
            btn.setStyleSheet(_IDLE_BUTTON_STYLE)
