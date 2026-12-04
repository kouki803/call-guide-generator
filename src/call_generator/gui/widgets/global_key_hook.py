from __future__ import annotations

from pynput import keyboard
from PySide6.QtCore import QObject, Signal


class GlobalKeyHook(QObject):
    """pynput のグローバルキー監視を Qt Signal でスレッドセーフに通知するラッパー"""

    space_pressed = Signal()
    escape_pressed = Signal()
    backspace_pressed = Signal()
    char_pressed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._listener: keyboard.Listener | None = None

    @property
    def is_active(self) -> bool:
        return self._listener is not None

    def start(self) -> None:
        if self._listener is not None:
            return
        self._listener = keyboard.Listener(on_press=self._on_press)
        self._listener.start()

    def stop(self) -> None:
        if self._listener is None:
            return
        listener = self._listener
        self._listener = None
        listener.stop()

    def _on_press(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        if key is None:
            return
        if key == keyboard.Key.space:
            self.space_pressed.emit()
            return
        if key == keyboard.Key.esc:
            self.escape_pressed.emit()
            return
        if key == keyboard.Key.backspace:
            self.backspace_pressed.emit()
            return
        if isinstance(key, keyboard.KeyCode) and key.char:
            self.char_pressed.emit(key.char)
