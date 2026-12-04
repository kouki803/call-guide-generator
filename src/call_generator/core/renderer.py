from __future__ import annotations

from typing import Protocol


class HtmlToPngRenderer(Protocol):
    """HTML 文字列を PNG バイナリへレンダリングする抽象インターフェース"""

    def render_to_png_bytes(
        self,
        html_content: str,
        clip_card: bool = True,
    ) -> bytes: ...
