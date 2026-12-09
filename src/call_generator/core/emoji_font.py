from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from call_generator.core.paths import get_fonts_dir
from call_generator.type.html_rendar_config import RenderConfig

_VARIATION_SELECTORS = ("\uFE0E", "\uFE0F")

_FONT_FORMAT_BY_SUFFIX: dict[str, str] = {
    ".ttf": "truetype",
    ".otf": "opentype",
    ".woff": "woff",
    ".woff2": "woff2",
}


def normalize_emoji_font_chars(chars: str) -> str:
    """対象文字から空白・異体字セレクタを除き、順序を保って重複除去する"""
    seen: set[str] = set()
    result: list[str] = []
    for ch in chars:
        if ch.isspace() or ch in _VARIATION_SELECTORS or ch in seen:
            continue
        seen.add(ch)
        result.append(ch)
    return "".join(result)


@dataclass(frozen=True)
class EmojiFontSpec:
    """特殊文字（絵文字等）を着色可能に描画するためのフォント仕様。

    使用する絵文字フォントを変更したい場合は、この仕様（既定は DEFAULT_EMOJI_FONT）を
    差し替えるだけで HTML 出力・プレビュー・GUI エディタ・キーパッドのすべてに反映される。
    """

    family: str
    bundled_filename: str | None = None
    weight_range: str = "300 700"
    google_fonts_family: str | None = None
    force_monochrome: bool = True

    def resolve_bundled_path(self, fonts_dir: Path | None = None) -> Path | None:
        """同梱フォントが存在する場合はその Path を返す"""
        if not self.bundled_filename:
            return None
        base_dir = fonts_dir if fonts_dir is not None else get_fonts_dir()
        candidate = base_dir / self.bundled_filename
        return candidate if candidate.is_file() else None

    def css_format(self) -> str:
        """@font-face の format(...) に渡すフォーマット名を拡張子から推定する"""
        if not self.bundled_filename:
            return "truetype"
        suffix = Path(self.bundled_filename).suffix.lower()
        return _FONT_FORMAT_BY_SUFFIX.get(suffix, "truetype")


DEFAULT_EMOJI_FONT = EmojiFontSpec(
    family="Noto Emoji",
    bundled_filename="NotoEmoji-VariableFont_wght.ttf",
    weight_range="300 700",
    google_fonts_family="Noto+Emoji:wght@300..700",
    force_monochrome=True,
)


class EmojiFontPolicy:
    """EmojiFontSpec と対象文字から HTML ヘッダ・CSS font-family・ローカル参照先を解決する"""

    def __init__(
        self,
        target_chars: str = "",
        spec: EmojiFontSpec = DEFAULT_EMOJI_FONT,
        *,
        prefer_local: bool = False,
        fonts_dir: Path | None = None,
    ) -> None:
        self._chars = normalize_emoji_font_chars(target_chars)
        self._spec = spec
        self._prefer_local = prefer_local
        self._fonts_dir = fonts_dir

    @classmethod
    def from_render_config(
        cls,
        config: RenderConfig,
        spec: EmojiFontSpec = DEFAULT_EMOJI_FONT,
        *,
        prefer_local: bool = False,
        fonts_dir: Path | None = None,
    ) -> EmojiFontPolicy:
        return cls(
            target_chars=config.emoji_font_chars,
            spec=spec,
            prefer_local=prefer_local,
            fonts_dir=fonts_dir,
        )

    @property
    def spec(self) -> EmojiFontSpec:
        return self._spec

    @property
    def chars(self) -> str:
        return self._chars

    @property
    def is_active(self) -> bool:
        return bool(self._chars and self._spec.family)

    @property
    def local_font_path(self) -> Path | None:
        if not self.is_active:
            return None
        return self._spec.resolve_bundled_path(self._fonts_dir)

    @property
    def local_base_dir(self) -> Path | None:
        """ローカル同梱フォントを参照する場合の基準ディレクトリ（WebEngine の baseUrl 用）"""
        if not self._prefer_local:
            return None
        font_path = self.local_font_path
        return font_path.parent if font_path is not None else None

    def build_font_family(self, base_font_family: str) -> str:
        """実効 CSS font-family 文字列を返す"""
        if not self.is_active:
            return base_font_family
        return f'"{self._spec.family}", {base_font_family}'

    def build_html_head(self) -> str:
        """<head> 内に挿入するフォント読み込みタグ（@font-face または Google Fonts link）を生成"""
        if not self.is_active:
            return ""

        if self._prefer_local:
            font_path = self.local_font_path
            if font_path is not None:
                unicode_range = ", ".join(f"U+{ord(ch):04X}" for ch in self._chars)
                safe_url = font_path.name.replace('"', "%22")
                return (
                    "\n    <style>\n"
                    "        @font-face {\n"
                    f'            font-family: "{self._spec.family}";\n'
                    f'            src: url("{safe_url}") format("{self._spec.css_format()}");\n'
                    f"            font-weight: {self._spec.weight_range};\n"
                    "            font-display: block;\n"
                    f"            unicode-range: {unicode_range};\n"
                    "        }\n"
                    "    </style>"
                )

        if self._spec.google_fonts_family:
            encoded_text = quote(self._chars, safe="")
            return (
                '\n    <link rel="preconnect" href="https://fonts.googleapis.com">'
                '\n    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
                f'\n    <link href="https://fonts.googleapis.com/css2?family={self._spec.google_fonts_family}&text={encoded_text}&display=swap" rel="stylesheet">'
            )

        return ""
