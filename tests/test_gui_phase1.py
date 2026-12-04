from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.core.song_project import SongRepository
from call_generator.gui.main_window import MainWindow
from call_generator.gui.qt_renderer import QtWebEngineRenderer
from call_generator.gui.widgets.code_editor import CallGuideEditor
from call_generator.guide_txt_formatter import GuideTxtFormatter
from call_generator.type.html_rendar_config import RenderConfig


def test_qt_webengine_renderer_produces_valid_non_blank_png(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    renderer = QtWebEngineRenderer(scale_factor=1.5)
    formatter = GuideTxtFormatter(config=RenderConfig(), renderer=renderer)

    # 縦に長いコール表でも見切れず描画されることを確認
    sample_lines = ["響き合う 願いが今、目醒めてく", "　　　　　　　　(fufuu!)☆"] * 18
    sample_text = "\n".join(sample_lines)

    out_png = formatter.render_png_from_text(
        sample_text,
        title="レンダリング検証曲",
        out_file=tmp_path / "レンダリング検証曲.png",
    )
    assert out_png.exists()

    raw = out_png.read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        assert im.format == "PNG"
        assert im.width >= 400
        assert im.height >= 500
        # 真っ白/単色ではなく文字・装飾が描画されていること
        colors = im.convert("RGB").getcolors(maxcolors=100000)
        assert colors is not None
        assert len(colors) > 5
        assert "Creation Time" in im.text


def test_call_guide_editor_helper_operations(qapp: QApplication) -> None:
    _ = qapp
    editor = CallGuideEditor()
    editor.setPlainText("歌詞行\n　　(fu)")
    editor.prepend_to_current_line("_")
    assert editor.toPlainText().startswith("_歌詞行")

    editor.insert_text_at_cursor("☆")
    assert "☆" in editor.toPlainText()


def test_call_guide_editor_handles_surrogate_pair_emoji_without_corruption(
    qapp: QApplication,
) -> None:
    _ = qapp
    editor = CallGuideEditor()
    sample = "歌詞行\n　(👏)☆　(👏)x4△　(fufuu!)◆\n"
    editor.setPlainText(sample)
    assert editor.toPlainText() == sample
    # 絵文字フォールバックを含め、クラッシュやサロゲート分断なくハイライトが通ること
    block = editor.document().findBlockByNumber(1)
    assert block.text() == "　(👏)☆　(👏)x4△　(fufuu!)◆"


def test_call_guide_editor_aligns_star_prefix_lines_vertically(
    qapp: QApplication,
) -> None:
    editor = CallGuideEditor()
    editor.resize(600, 300)
    editor.setPlainText(
        "響き合う 願い\n"
        "*(fu)\n"
        "**(fwfw)\n"
        "＊(hi)\n"
    )
    editor.show()
    qapp.processEvents()

    try:
        doc = editor.document()

        def _char_x(line_idx: int, col: int) -> int:
            block = doc.findBlockByNumber(line_idx)
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + col)
            return editor.cursorRect(cursor).x()

        # 歌詞行の 0 文字目 '響' と、'*' / '**' / '＊' の直後の '(' が縦方向に完全一致すること
        lyric_x = _char_x(0, 0)
        star1_call_x = _char_x(1, 1)
        star2_call_x = _char_x(2, 2)
        full_star_call_x = _char_x(3, 1)

        assert star1_call_x == lyric_x
        assert star2_call_x == lyric_x
        assert full_star_call_x == lyric_x
        # '*' 自体は 0 文字目ラインより左側のぶら下げ領域に配置されていること
        assert _char_x(1, 0) < lyric_x
        assert _char_x(2, 0) < _char_x(1, 0)
    finally:
        editor.close()


def test_main_window_loads_project_and_saves_changes(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    export_root = tmp_path / "export"
    repo = SongRepository(export_root=export_root)
    project = repo.create("テスト楽曲", bpm=165.0)
    project.call_guide_path.write_text("元の歌詞\n　　(hi)\n", encoding="utf-8")

    store = ConfigStore(tmp_path / "config.json")
    settings = AppSettings(export_root=export_root)
    window = MainWindow(config_store=store, settings=settings)

    try:
        # 楽曲一覧に 1 件表示され、エディタにロード・保存できること
        window._editor_view.load_project(project)
        assert "元の歌詞" in window._editor_view._editor.toPlainText()

        window._editor_view._editor.setPlainText("更新後の歌詞\n　　(fufuu!)☆\n")
        window._editor_view._width_spin.setValue(620)
        window._editor_view._title_size_spin.setValue(20)
        assert window._editor_view.save_current_text() is True

        reloaded = repo.get("テスト楽曲")
        assert "更新後の歌詞" in reloaded.call_guide_path.read_text(encoding="utf-8")
        assert reloaded.metadata.card_max_width == "620px"
        assert reloaded.metadata.title_font_size == "20px"
    finally:
        window.close()


def test_editor_preview_card_width_updates_html_zoom_and_png_width(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    from dataclasses import replace

    renderer = QtWebEngineRenderer(scale_factor=1.0)
    base_cfg = RenderConfig()
    sample = "長い歌詞テスト文字列が折り返されるか確認するテスト行\n　　(fufuu!)☆\n"

    narrow_png = GuideTxtFormatter(
        config=replace(base_cfg, card_max_width="360px"),
        renderer=renderer,
    ).render_png_from_text(sample, title="幅テスト", out_file=tmp_path / "narrow.png")
    wide_png = GuideTxtFormatter(
        config=replace(base_cfg, card_max_width="720px"),
        renderer=renderer,
    ).render_png_from_text(sample, title="幅テスト", out_file=tmp_path / "wide.png")

    with Image.open(narrow_png) as im_narrow, Image.open(wide_png) as im_wide:
        assert im_narrow.width == 360
        assert im_wide.width == 720
        assert im_wide.width > im_narrow.width

    # EditorPreviewView 側のプレビュー HTML & フィットズームが幅変更に連動すること
    from call_generator.gui.views.editor_view import EditorPreviewView

    view = EditorPreviewView()
    view.resize(1200, 600)
    view.show()
    qapp.processEvents()
    try:
        view._width_spin.setValue(760)
        preview_html = view._build_preview_html()
        assert "width: 760px !important;" in preview_html
        view._update_preview_zoom()
        assert view._preview.zoomFactor() < 1.0

        view._width_spin.setValue(360)
        view._update_preview_zoom()
        assert view._preview.zoomFactor() == pytest.approx(1.0, abs=1e-6)
    finally:
        view.close()
