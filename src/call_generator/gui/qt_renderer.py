from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEventLoop,
    QIODevice,
    QMarginsF,
    QSize,
    QSizeF,
    QTimer,
)
from PySide6.QtGui import QImageWriter, QPageLayout, QPageSize
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
)
from PySide6.QtWidgets import QApplication

from call_generator.gui.emoji_font_adapter import path_to_base_url

_CHECK_FONTS_READY_JS = """
(() => {
    if (!document.fonts || document.fonts.status === 'loaded') {
        return true;
    }
    if (!window.__cgFontsReadyHooked) {
        window.__cgFontsReadyHooked = true;
        window.__cgFontsReady = false;
        document.fonts.ready.then(() => { window.__cgFontsReady = true; });
    }
    return !!window.__cgFontsReady;
})();
"""

_PREPARE_AND_MEASURE_JS = """
(() => {
    const card = document.querySelector('.card');
    if (!card) return null;
    const maxW = getComputedStyle(card).maxWidth;
    document.documentElement.style.margin = '0';
    document.documentElement.style.padding = '0';
    document.body.style.padding = '0';
    document.body.style.margin = '0';
    document.body.style.minHeight = 'auto';
    document.body.style.display = 'block';
    if (maxW && maxW !== 'none') {
        card.style.width = maxW;
    }
    card.style.boxShadow = 'none';
    const r = card.getBoundingClientRect();
    return JSON.stringify({
        width: r.width,
        height: r.height,
    });
})();
"""

_CSS_PX_TO_PT = 72.0 / 96.0


@dataclass(frozen=True)
class _CardSize:
    width: float
    height: float


class QtWebEngineRenderer:
    """PySide6 内蔵 Chromium (QWebEnginePage.printToPdf) + QPdfDocument による PNG レンダラー。

    画面表示や画面外ウィンドウのハックを使わず、ベクターPDF経由で任意の縦長コール表を高解像度描画する。
    """

    def __init__(
        self,
        scale_factor: float = 1.5,
        timeout_ms: int = 30000,
        base_dir: Path | None = None,
    ) -> None:
        self.scale_factor = scale_factor
        self.timeout_ms = timeout_ms
        self._base_dir = base_dir

    def _wait_for_fonts_ready(self, page: QWebEnginePage) -> None:
        """document.fonts.ready の完了を待機する（タイムアウト時はそのまま続行）"""
        max_wait_ms = min(self.timeout_ms, 5000)
        loop = QEventLoop()
        done = False

        deadline_timer = QTimer()
        deadline_timer.setSingleShot(True)
        deadline_timer.timeout.connect(loop.quit)

        poll_timer = QTimer()
        poll_timer.setSingleShot(True)

        def _probe() -> None:
            if done or not deadline_timer.isActive():
                return
            page.runJavaScript(_CHECK_FONTS_READY_JS, 0, _on_probe_result)

        def _on_probe_result(val: object) -> None:
            nonlocal done
            if val is True:
                done = True
                loop.quit()
                return
            if deadline_timer.isActive():
                poll_timer.start(20)

        poll_timer.timeout.connect(_probe)
        deadline_timer.start(max_wait_ms)
        _probe()
        if not done:
            loop.exec()
        poll_timer.stop()
        deadline_timer.stop()

    def _measure_card_size(self, page: QWebEnginePage) -> _CardSize | None:
        raw_holder: list[object] = []
        loop = QEventLoop()

        def _on_result(val: object) -> None:
            raw_holder.append(val)
            loop.quit()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(self.timeout_ms)

        page.runJavaScript(_PREPARE_AND_MEASURE_JS, 0, _on_result)
        if not raw_holder:
            loop.exec()
        timer.stop()

        if not raw_holder or not isinstance(raw_holder[0], str):
            return None

        parsed = json.loads(raw_holder[0])
        return _CardSize(
            width=float(parsed["width"]),
            height=float(parsed["height"]),
        )

    def _print_page_to_pdf(
        self,
        page: QWebEnginePage,
        card_size: _CardSize,
    ) -> bytes:
        # 端数による 2 ページ目溢れを防ぐため高さにわずかな余裕を加える
        width_pt = card_size.width * _CSS_PX_TO_PT
        height_pt = (card_size.height + 2.0) * _CSS_PX_TO_PT
        layout = QPageLayout(
            QPageSize(QSizeF(width_pt, height_pt), QPageSize.Unit.Point),
            QPageLayout.Orientation.Portrait,
            QMarginsF(0.0, 0.0, 0.0, 0.0),
        )

        pdf_holder: list[bytes] = []
        loop = QEventLoop()

        def _on_pdf_ready(data: QByteArray) -> None:
            pdf_holder.append(bytes(data.data()))
            loop.quit()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(self.timeout_ms)

        page.printToPdf(_on_pdf_ready, layout)
        if not pdf_holder:
            loop.exec()
        timer.stop()

        if not pdf_holder or not pdf_holder[0]:
            raise RuntimeError("PDF レンダリングに失敗しました。")
        return pdf_holder[0]

    def _rasterize_pdf_to_png(
        self,
        pdf_bytes: bytes,
        card_size: _CardSize,
    ) -> bytes:
        # QByteArray / QBuffer を doc 使用中ずっと参照保持する（GC 回避）
        pdf_qbytes = QByteArray(pdf_bytes)
        pdf_buffer = QBuffer(pdf_qbytes)
        pdf_buffer.open(QIODevice.OpenModeFlag.ReadOnly)

        doc = QPdfDocument()
        try:
            doc.load(pdf_buffer)
            if doc.pageCount() <= 0:
                raise RuntimeError("PDF ドキュメントの読み込みに失敗しました。")

            target_size = QSize(
                max(1, round(card_size.width * self.scale_factor)),
                max(1, round(card_size.height * self.scale_factor)),
            )
            image = doc.render(0, target_size)
            if image.isNull():
                raise RuntimeError("PDF から画像へのラスタライズに失敗しました。")

            out_bytes = QByteArray()
            out_buffer = QBuffer(out_bytes)
            out_buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            writer = QImageWriter(out_buffer, QByteArray(b"PNG"))
            if not writer.write(image):
                raise RuntimeError("PNG エンコードに失敗しました。")
            out_buffer.close()
            return bytes(out_bytes.data())
        finally:
            doc.close()
            pdf_buffer.close()

    def render_to_png_bytes(
        self,
        html_content: str,
        clip_card: bool = True,
    ) -> bytes:
        """HTML 文字列をオフスクリーン描画して PNG バイナリを返す"""
        _ = clip_card
        app = QApplication.instance()
        if app is None:
            raise RuntimeError(
                "QtWebEngineRenderer の実行には QApplication が初期化されている必要があります。"
            )

        # オフザレコード（ディスクキャッシュ非使用）プロファイルで別プロセスとの競合を回避
        profile = QWebEngineProfile()
        page = QWebEnginePage(profile)
        settings = page.settings()
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.PrintElementBackgrounds, True
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
        )

        try:
            load_loop = QEventLoop()
            load_ok: list[bool] = []

            def _on_load_finished(ok: bool) -> None:
                load_ok.append(ok)
                load_loop.quit()

            timeout_timer = QTimer()
            timeout_timer.setSingleShot(True)
            timeout_timer.timeout.connect(load_loop.quit)
            timeout_timer.start(self.timeout_ms)

            page.loadFinished.connect(_on_load_finished)
            page.setHtml(html_content, path_to_base_url(self._base_dir))
            if not load_ok:
                load_loop.exec()
            timeout_timer.stop()

            if not load_ok or not load_ok[0]:
                raise RuntimeError("HTML のレンダリング読み込みに失敗しました。")

            self._wait_for_fonts_ready(page)

            card_size = self._measure_card_size(page)
            if card_size is None or card_size.width <= 0 or card_size.height <= 0:
                raise RuntimeError("レンダリング対象の .card 要素が見つかりません。")

            pdf_bytes = self._print_page_to_pdf(page, card_size)
            return self._rasterize_pdf_to_png(pdf_bytes, card_size)
        finally:
            page.deleteLater()
            profile.deleteLater()
