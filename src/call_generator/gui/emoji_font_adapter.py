from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import (
    QFont,
    QFontDatabase,
    QFontMetrics,
    QGuiApplication,
    QTextCharFormat,
)
from PySide6.QtWidgets import QWidget

from call_generator.core.emoji_font import (
    DEFAULT_EMOJI_FONT,
    EmojiFontSpec,
    normalize_emoji_font_chars,
)
from call_generator.type.html_rendar_config import RenderConfig

_TEXT_PRESENTATION_SELECTOR = "\uFE0E"
_EMOJI_PRESENTATION_SELECTOR = "\uFE0F"

_registered_families_by_path: dict[Path, str | None] = {}
_shared_adapter: QtEmojiFontAdapter | None = None


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _utf16_span(text: str, start: int, end: int) -> tuple[int, int]:
    return _utf16_len(text[:start]), _utf16_len(text[start:end])


def path_to_base_url(base_dir: Path | None) -> QUrl:
    """ローカルディレクトリを QWebEnginePage.setHtml() 用の baseUrl へ変換する"""
    if base_dir is not None and base_dir.is_dir():
        return QUrl.fromLocalFile(str(base_dir.resolve()) + "/")
    return QUrl()


def _ensure_spec_font_loaded(
    spec: EmojiFontSpec,
    fonts_dir: Path | None = None,
) -> str | None:
    """EmojiFontSpec に対応するフォントを Qt へ冪等登録し、利用可能なファミリー名を返す"""
    if QGuiApplication.instance() is None:
        return None

    bundled_path = spec.resolve_bundled_path(fonts_dir)
    if bundled_path is not None:
        resolved = bundled_path.resolve()
        if resolved in _registered_families_by_path:
            cached = _registered_families_by_path[resolved]
            if cached is not None:
                return cached
        else:
            family: str | None = None
            font_id = QFontDatabase.addApplicationFont(str(resolved))
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if spec.family in families:
                    family = spec.family
                elif families:
                    family = families[0]
            _registered_families_by_path[resolved] = family
            if family is not None:
                return family

    if spec.family and spec.family in QFontDatabase.families():
        return spec.family
    return None


def _filter_supported_chars(chars: str, family: str, force_monochrome: bool) -> str:
    """指定フォントが実際にグリフを保持する文字のみを抽出する"""
    normalized = normalize_emoji_font_chars(chars)
    if not normalized or not family or QGuiApplication.instance() is None:
        return ""

    probe = QFont(family, 11)
    if force_monochrome:
        probe.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
    fm = QFontMetrics(probe)
    return "".join(ch for ch in normalized if fm.inFontUcs4(ord(ch)))


class QtEmojiFontAdapter(QObject):
    """EmojiFontSpec と対象文字を Qt ウィジェット群へ統一適用するアダプタ。

    フォント登録・グリフ存在検証・NoFontMerging / U+FE0E 制御・変更通知シグナルを
    このクラスへ隠蔽し、各画面・ウィジェットから絵文字フォント固有の例外処理を排除する。
    """

    changed = Signal()

    def __init__(
        self,
        target_chars: str = "",
        spec: EmojiFontSpec = DEFAULT_EMOJI_FONT,
        *,
        fonts_dir: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._spec = spec
        self._fonts_dir = fonts_dir
        self._target_chars = ""
        self._loaded_family: str | None = None
        self._supported_chars = ""
        self._supported_set: set[str] = set()
        self._char_pattern: re.Pattern[str] | None = None
        self.update_target_chars(target_chars, emit_signal=False)

    @classmethod
    def from_render_config(
        cls,
        config: RenderConfig,
        spec: EmojiFontSpec = DEFAULT_EMOJI_FONT,
        *,
        fonts_dir: Path | None = None,
        parent: QObject | None = None,
    ) -> QtEmojiFontAdapter:
        return cls(
            target_chars=config.emoji_font_chars,
            spec=spec,
            fonts_dir=fonts_dir,
            parent=parent,
        )

    @property
    def spec(self) -> EmojiFontSpec:
        return self._spec

    @property
    def target_chars(self) -> str:
        return self._target_chars

    @property
    def loaded_family(self) -> str | None:
        return self._loaded_family

    @property
    def supported_chars(self) -> str:
        return self._supported_chars

    @property
    def is_active(self) -> bool:
        return bool(self._loaded_family and self._supported_chars)

    def update_target_chars(
        self,
        target_chars: str,
        *,
        emit_signal: bool = True,
    ) -> None:
        """対象文字を更新し、必要ならフォントをロードして購読ウィジェットへ変更通知する"""
        prev_state = (self._target_chars, self._loaded_family, self._supported_chars)

        self._target_chars = normalize_emoji_font_chars(target_chars)
        if self._loaded_family is None:
            self._loaded_family = _ensure_spec_font_loaded(
                self._spec, self._fonts_dir
            )

        if self._loaded_family and self._target_chars:
            self._supported_chars = _filter_supported_chars(
                self._target_chars,
                self._loaded_family,
                self._spec.force_monochrome,
            )
        else:
            self._supported_chars = ""

        self._supported_set = set(self._supported_chars)
        self._char_pattern = (
            re.compile(f"[{re.escape(self._supported_chars)}]")
            if self._supported_chars
            else None
        )

        new_state = (self._target_chars, self._loaded_family, self._supported_chars)
        if emit_signal and new_state != prev_state:
            self.changed.emit()

    def apply_to_highlighter(
        self,
        text: str,
        get_format: Callable[[int], QTextCharFormat],
        set_format: Callable[[int, int, QTextCharFormat], None],
    ) -> None:
        """QSyntaxHighlighter.highlightBlock() 内で対象文字のみに絵文字フォント書式をマージ適用する"""
        if self._char_pattern is None or self._loaded_family is None:
            return

        for match in self._char_pattern.finditer(text):
            u16_start, u16_len = _utf16_span(text, match.start(), match.end())
            merged = QTextCharFormat(get_format(u16_start))
            merged.setFontFamilies([self._loaded_family])
            if self._spec.force_monochrome:
                merged.setFontStyleStrategy(QFont.StyleStrategy.NoFontMerging)
            set_format(u16_start, u16_len, merged)

    def configure_widget_font(self, widget: QWidget) -> None:
        """ウィジェットのフォントへフォールバックとして絵文字フォントを追加する"""
        if not self._loaded_family:
            return
        font = QFont(widget.font())
        families = list(font.families()) or [font.family()]
        if self._loaded_family not in families:
            families.append(self._loaded_family)
            font.setFamilies(families)
            widget.setFont(font)

    def format_display_text(self, text: str) -> str:
        """表示専用文字列の対象文字へ必要に応じて U+FE0E を付与する（元データには使わないこと）"""
        if (
            not text
            or not self._supported_set
            or not self._spec.force_monochrome
        ):
            return text

        out: list[str] = []
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            out.append(ch)
            if ch in self._supported_set:
                if i + 1 < n and text[i + 1] in (
                    _TEXT_PRESENTATION_SELECTOR,
                    _EMOJI_PRESENTATION_SELECTOR,
                ):
                    out.append(_TEXT_PRESENTATION_SELECTOR)
                    i += 2
                    continue
                out.append(_TEXT_PRESENTATION_SELECTOR)
            i += 1
        return "".join(out)


def get_shared_emoji_font_adapter() -> QtEmojiFontAdapter:
    """アプリ全体で共有する QtEmojiFontAdapter シングルトンを返す"""
    global _shared_adapter
    if _shared_adapter is None:
        _shared_adapter = QtEmojiFontAdapter.from_render_config(RenderConfig())
    return _shared_adapter
